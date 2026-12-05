"""Public devnet state and unsigned buyer transactions. All custody stays in the wallet/program."""

import base64
import math
import os
import time
from functools import lru_cache

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from solders.clock import Clock
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK
from solders.transaction import Transaction
from solders.transaction_status import (
    TransactionErrorFieldless,
    TransactionErrorInsufficientFundsForRent,
)
from spl.token.constants import WRAPPED_SOL_MINT
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from spl.token.instructions import get_associated_token_address as ata

from api.routes import covered
from engine.capped_maker import allocate, hourly_candles, inventory_quote, phoenix
from engine.capped_pricing import (
    HOUR_MS,
    Position,
    bounded_greeks,
    bounded_mark,
    candle_window,
    model_volatility,
    realized_volatility,
    strike_ladder,
)
from engine.covered_maker import covered_ask, mark_for
from exchange import usda_faucet as faucet
from exchange.capped_market import PROGRAM, Market, owned
from exchange.capped_options import ASSETS, POSITION_SPACE, CappedOptions
from exchange.covered_market import covered_side, listings, pool_client, read_pool, read_pools
from exchange.covered_options import SOL

router = APIRouter(prefix="/devnet")
router.include_router(covered.router)
MAX_SAFE = (1 << 53) - 1


def public_key(value):
    try:
        return Pubkey.from_string(value)
    except ValueError as exc:
        raise HTTPException(422, "Invalid Solana address") from exc


@lru_cache(maxsize=1)
def market():
    return Market()


def view_rows(m):
    now, free, locked, rows = m.snapshot()
    return now, free, locked, rows


@router.get("/markets")
def markets(background_tasks: BackgroundTasks = None):
    if background_tasks is not None:
        from api.routes.quote_refresh import warm_hosted_maker
        background_tasks.add_task(warm_hosted_maker)
    m = market()
    now, free, locked, rows = view_rows(m)
    result = []
    anchors = {}
    for s in rows:
        anchors.setdefault(s.symbol, s.strike)
        result.append(
            {
                "address": s.address,
                "symbol": s.symbol,
                "strike": s.strike,
                "cap": s.cap,
                "spot": s.spot,
                "mark": s.mark,
                "ask": s.ask,
                "gross_close_price": s.gross_close_price,
                "revision": s.revision,
                "observed": s.observed,
                "expiry": s.expiry,
                "touched": s.touched,
                "capacity": s.capacity(now, free),
                "daily_funding": max(0, s.mark - s.intrinsic()) if not s.touched else 0,
            }
        )
    rfq = bool(os.getenv("AEVRA_RFQ_URL"))
    for pool in read_pools(m, listings(m)):
        result.extend(covered.market_row(pool, s, rfq=rfq) for s in pool.series.values())
    return {
        "mint": str(m.client.mint),
        "program": str(PROGRAM),
        "vault": str(m.client.vault),
        "now": now,
        "free": free,
        "locked": locked,
        "series": result,
        "strike_ladders": {symbol: strike_ladder(k) for symbol, k in anchors.items()},
    }


@lru_cache(maxsize=32)
def chart_inputs(symbol, epoch):
    start, end = candle_window(epoch)
    candles = hourly_candles(symbol, epoch)
    closes = {}
    for row in candles:
        t, mark = row["time"], row.get("markClose")
        if start <= t < end and mark is not None and math.isfinite(float(mark)) and float(mark) > 0:
            closes[(t + HOUR_MS) // 1000] = float(mark)
    try:
        sigma = model_volatility(symbol, realized_volatility(candles, epoch))
    except ValueError:
        sigma = None
    return [dict(time=t, price=p) for t, p in sorted(closes.items())], sigma


@router.get("/analytics/{symbol}")
def analytics(symbol: str):
    if symbol not in ASSETS:
        raise HTTPException(404, "Unknown underlying")
    now = int(time.time())
    epoch = now // 900 * 900
    try:
        candles, sigma = chart_inputs(symbol, epoch)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        candles, sigma = [], None
    m = market()
    prop = any(
        spec["market"] == symbol for spec in getattr(m, "config", {}).get("prop_pools", {}).values()
    )
    try:
        fixing, model_time = phoenix(symbol, mark=True) if prop else phoenix(symbol)
        source = "mark" if prop else "oracle"
    except (httpx.HTTPError, ArithmeticError, ValueError, KeyError, TypeError):
        fixing = round(candles[-1]["price"] * 1_000_000) if candles else None
        model_time = candles[-1]["time"] if candles else None
        source = "hourly_close" if candles else None

    rows = [s for s in m.snapshot()[3] if s.symbol == symbol]
    contracts = [(s, None) for s in rows]
    pools = {}
    units = {}
    for pool_key, spec in listings(m).items():
        if spec.get("market", "SOL") == symbol:
            side = spec.get("side", pool_key)
            pools[side] = pool_key
            pool = read_pool(m, pool_key)
            for s in pool.series.values():
                contracts.append((s, side))
                units[s.address] = 10**pool.client.decimals

    greeks, indicative_greeks, series_models = {}, {}, {}
    for s, side in contracts:
        if s.touched:
            greeks[s.address] = dict(
                delta=0.0, gamma=0.0, vega=0.0, volga=0.0, vanna=0.0, theta=0.0, observed=s.observed
            )
            continue
        if sigma is None:
            continue
        if fixing:
            model = chain_model(fixing, s.strike, s.cap, sigma, side, units.get(s.address, SOL))
            series_models[s.address] = model
        if s.spot > 0 and epoch <= s.observed <= now and now - s.observed <= 60:
            sample = bounded_greeks(s.spot, s.strike, s.cap, sigma)
            if side == "call":
                sample["delta"] += 1
            greeks[s.address] = dict(**sample, observed=s.observed)
        elif fixing:
            indicative_greeks[s.address] = model["greeks"]

    models = {}
    if rows and fixing and sigma is not None:
        for strike in strike_ladder(rows[0].strike):
            models[strike] = {}
            for side, cap in (("call", 2 * strike), ("put", 0)):
                model = chain_model(
                    fixing,
                    strike,
                    0 if side in pools else cap,
                    sigma,
                    side if side in pools else None,
                    10 ** listings(m)[pools[side]].get("decimals", 9) if side in pools else SOL,
                )
                models[strike][side] = dict(
                    mark=model["mark"],
                    delta=model["greeks"]["delta"],
                    gamma=model["greeks"]["gamma"],
                )
    return dict(
        symbol=symbol,
        candles=candles,
        model_vol=sigma,
        as_of=epoch,
        greeks=greeks,
        indicative_greeks=indicative_greeks,
        ladder_models=models,
        series_models=series_models,
        model_time=model_time,
        model_source=source,
        model_spot=fixing,
    )


def chain_model(spot, strike, cap, sigma, pool_side, unit=SOL):
    """Indicative one-contract values in micro-USD. No inventory or executable size."""
    greeks = bounded_greeks(spot, strike, cap, sigma)
    if pool_side == "call":
        greeks["delta"] += 1
        mark = mark_for("call", spot, strike, sigma, unit)
        close = max(mark, max(0, spot - strike) * unit // spot)
        ask = covered_ask(mark, close, unit)
        return dict(
            mark=mark * spot // unit,
            close=close * spot // unit,
            ask=ask * spot // unit if ask > close else None,
            greeks=greeks,
        )
    mark, delta = bounded_mark(spot, strike, cap, sigma)
    maximum = cap - strike if cap else strike
    # The bounded model already floors its mark at gross intrinsic.
    ask = (
        covered_ask(mark, mark, maximum)
        if pool_side == "put"
        else inventory_quote(mark, maximum, delta, 0, 0)[0]
    )
    return dict(mark=mark, close=mark, ask=ask if ask > mark else None, greeks=greeks)


@router.get("/portfolio/{wallet}")
def portfolio(wallet: str):
    buyer = public_key(wallet)
    m = market()
    pools = listings(m)
    legacy = set(map(str, m.addresses))
    known_series = legacy.union(*(spec["series"] for spec in pools.values()))
    held = m.positions(buyer, series_keys=known_series)
    held_series = {p.series for p in held}
    positions = []
    mints = {"USDA": m.client.mint}
    if pools:
        mints["SOL"] = WRAPPED_SOL_MINT
    for side in pools:
        client = pool_client(m, side)
        if client.inverse:
            mints[client.token_label] = client.mint
    wallet_account, *tokens = m.rpc.get_multiple_accounts(
        [buyer, *(ata(buyer, mint) for mint in mints.values())]
    ).value
    balances = {
        symbol: covered.wallet_token_amount(account, buyer, mint)
        for (symbol, mint), account in zip(mints.items(), tokens, strict=True)
    }
    if held_series & legacy:
        now, _, _, rows = view_rows(m)
        series = {s.address: s for s in rows}
    for p in held:
        if p.series not in legacy:
            continue
        s = series[p.series]
        net, fee = s.proceeds(p.quantity, p.entry_index, now)
        positions.append(
            {
                "address": p.address,
                "series": p.series,
                "quantity": p.quantity,
                "premium": s.maximum * p.quantity - p.locked,
                "net": net,
                "funding": fee,
                "closeable": s.touched or 0 <= now - s.observed <= 60,
            }
        )
    active_pools = [
        side for side, spec in pools.items() if not held_series.isdisjoint(spec["series"])
    ]
    for pool in read_pools(m, active_pools):
        for p in held:
            if p.series not in pool.series:
                continue
            s = pool.series[p.series]
            net, fee = s.proceeds(p.quantity, p.entry_index, pool.now)
            positions.append(
                dict(
                    address=p.address,
                    series=p.series,
                    quantity=p.quantity,
                    premium=s.maximum * p.quantity - p.locked,
                    net=net,
                    funding=fee,
                    inverse=pool.client.inverse,
                    settlement_token=pool.client.token_label,
                    collateral_decimals=pool.client.decimals,
                    closeable=0 < s.observed <= pool.now <= s.observed + 60,
                )
            )
    return {
        "wallet": wallet,
        "lamports": wallet_account.lamports if wallet_account else 0,
        "token_balances": {k: v for k, v in balances.items() if k not in ("SOL", "USDA")},
        "wrapped_sol": balances.get("SOL", 0),
        "cash": balances["USDA"],
        "positions": positions,
    }


class TradeLeg(BaseModel):
    series: str
    revision: int = Field(default=0, ge=0, le=MAX_SAFE)
    quantity: int = Field(default=1, ge=1, le=MAX_SAFE)
    position: str | None = None
    minimum_net: int = Field(default=0, ge=0, le=MAX_SAFE)
    max_unit_premium: int | None = Field(default=None, gt=0, le=MAX_SAFE)
    lock_premium: bool = False


class Ticket(TradeLeg):
    wallet: str


class StrategyTicket(BaseModel):
    wallet: str
    legs: list[TradeLeg] = Field(min_length=2, max_length=8)


def prepare_trades(wallet, legs, *, rfq_maker=None):
    m = market()
    buyer = public_key(wallet)
    if not buyer.is_on_curve():
        raise HTTPException(422, "Wallet must sign the trade")
    if rfq_maker and buyer == rfq_maker.pubkey():
        raise HTTPException(422, "Maker authority cannot be the buyer")
    if len({leg.series for leg in legs}) != len(legs):
        raise HTTPException(422, "Combine quantities for the same series")

    @lru_cache(maxsize=None)
    def pools_snapshot(side):
        return read_pool(m, side)

    @lru_cache(maxsize=None)
    def snapshot(side):
        if side:
            pool = pools_snapshot(side)
            return pool.client, pool.series, pool.now, pool.capacity
        now, free, _, rows = view_rows(m)
        return m.client, {s.address: s for s in rows}, now, lambda s: s.capacity(now, free)

    prop_pools = getattr(m, "config", {}).get("prop_pools", {})
    opens, closes, signers, positions = [], [], [], []
    deadlines, unit_premiums = [], {}
    wrap_required = 0
    sol_close_minimum = 0
    close_mints = set()
    call_client = None
    for leg in legs:
        side = covered_side(m, leg.series)
        c, rows, now, capacity = snapshot(side)
        s = rows.get(leg.series)
        if not s:
            raise HTTPException(404, "Unknown series")
        key = public_key(s.address)
        deadline = now + 30
        if not s.touched:
            deadline = min(deadline, s.observed + 60)
        if leg.position:
            pk = public_key(leg.position)
            account = m.rpc.get_account_info(pk).value
            if not account or account.owner != PROGRAM:
                raise HTTPException(404, "Position unavailable")
            p = Position.decode(pk, owned(account))
            if p.buyer != wallet or p.series != s.address:
                raise HTTPException(409, "Position does not match buyer and series")
            net, _ = s.proceeds(p.quantity, p.entry_index, now)
            if net < leg.minimum_net or not (s.touched or 0 <= now - s.observed <= 60):
                raise HTTPException(409, "Close price unavailable or below minimum")
            if c.mint not in close_mints:
                closes.append(ensure_ata(buyer, buyer, c.mint))
                close_mints.add(c.mint)
            closes.append(c.close(key, pk, buyer, leg.minimum_net))
            if c.mint == WRAPPED_SOL_MINT:
                sol_close_minimum += leg.minimum_net
        else:
            ask, revision = s.ask, s.revision
            if not side and s.symbol == "SOL" and listings(m):
                raise HTTPException(409, "Select a series backed by the SOL pilot vaults")
            pool = pools_snapshot(side) if side in prop_pools else None
            if pool and pool.state.live >= 8:
                raise HTTPException(409, "Pool at pilot capacity (8/8 slots)")
            if not pool and any(spec["market"] == s.symbol for spec in prop_pools.values()):
                raise HTTPException(409, "Select a maker inventory series")
            atomic_rfq = rfq_maker and pool and os.getenv("AEVRA_ATOMIC_RFQ") == "1"
            if rfq_maker and pool:
                ask, size, expiry = covered.rfq_terms(pool, s)
                if leg.quantity > size:
                    raise HTTPException(409, "Fresh mark or maker inventory unavailable for this size.")
                if leg.max_unit_premium is None or ask > leg.max_unit_premium:
                    raise HTTPException(409, "Premium changed. Review the updated ask.")
                if leg.lock_premium:
                    if leg.max_unit_premium > s.maximum:
                        raise HTTPException(422, "Premium exceeds the contract maximum")
                    ask = leg.max_unit_premium
                expiry = min(expiry, deadline)
                if rfq_maker not in signers:
                    signers.append(rfq_maker)
                if not atomic_rfq:
                    revision += 1
                    opens.append(c.quote(key, rfq_maker.pubkey(), ask, leg.quantity, expiry))
            elif (
                leg.max_unit_premium is not None
                or leg.revision != s.revision
                or leg.quantity > capacity(s)
            ):
                raise HTTPException(409, "Quote expired or insufficient maker capacity")
            if not (rfq_maker and pool):
                deadline = min(deadline, s.expiry)
            unit_premiums[s.address] = ask
            pair = Keypair()
            pk = pair.pubkey()
            signers.append(pair)
            opens.extend(
                [
                    allocate(m.rpc, buyer, pk, POSITION_SPACE, PROGRAM),
                    ensure_ata(buyer, c.custody(pk)[0], c.mint),
                    (
                        c.open_rfq(
                            key, pk, buyer, rfq_maker.pubkey(), ask, leg.quantity, now, min(now + 30, expiry)
                        )
                        if atomic_rfq
                        else c.open(key, pk, buyer, revision, leg.quantity)
                    ),
                ]
            )
            if c.mint == WRAPPED_SOL_MINT:
                call_client = c
                wrap_required += leg.quantity * ask
        positions.append(str(pk))
        deadlines.append(deadline)

    funding = []
    if call_client:
        wrapped = covered.token_balance(m, buyer, call_client.mint)
        funding = call_client.fund_wallet(buyer, wrap_required, wrapped + sol_close_minimum)
    packet = covered.pack(
        m.rpc,
        buyer,
        closes + funding + opens,
        signers=signers,
        simulate=len(legs) > 1 or bool(covered_side(m, legs[0].series)),
    )
    return {**packet, "quote_expires_at": min(deadlines), "unit_premiums": unit_premiums}, positions


def prepare_order(wallet, legs):
    url = os.getenv("AEVRA_RFQ_URL")
    desk = market()
    pools = getattr(desk, "config", {}).get("prop_pools", {})
    if url and any(not leg.position and covered_side(desk, leg.series) in pools for leg in legs):
        token = os.getenv("AEVRA_RFQ_SHARED_TOKEN")
        if token and not url.startswith("https://"):
            raise HTTPException(503, "Hosted maker requires HTTPS")
        try:
            response = httpx.post(
                url.rstrip("/") + "/prepare",
                json={"wallet": wallet, "legs": [leg.model_dump() for leg in legs]},
                headers={"Authorization": "Bearer " + token} if token else {},
                timeout=15,
            )
        except httpx.RequestError as exc:
            raise HTTPException(503, "Maker temporarily unavailable. Try again.") from exc
        if response.status_code in (404, 409, 422, 503):
            try:
                detail = response.json()["detail"]
            except (KeyError, ValueError, TypeError):
                detail = "Maker temporarily unavailable. Try again."
            raise HTTPException(response.status_code, detail)
        if response.status_code != 200:
            raise HTTPException(503, "Maker temporarily unavailable. Try again.")
        packet = response.json()
        positions = packet.pop("positions")
        return packet, positions
    return prepare_trades(wallet, legs)


@router.post("/prepare")
def prepare(t: Ticket):
    packet, positions = prepare_order(t.wallet, [t])
    return {**packet, "position": positions[0]}


@router.post("/strategy/prepare")
def prepare_strategy(t: StrategyTicket):
    packet, positions = prepare_order(t.wallet, t.legs)
    return {**packet, "positions": positions}


def faucet_assets(m):
    return {
        "USDA": dict(mint=str(m.client.mint), decimals=6, amount=1_000_000_000),
        **getattr(m, "config", {}).get("faucets", {}),
    }


@router.get("/faucet-assets")
def available_faucets():
    return faucet_assets(market())


def faucet_state(wallet, asset="USDA"):
    owner = public_key(wallet)
    if not owner.is_on_curve():
        raise HTTPException(422, "A signing wallet is required")
    m = market()
    spec = faucet_assets(m).get(asset)
    if not spec:
        raise HTTPException(404, "Unknown faucet asset")
    c = CappedOptions(PROGRAM, m.client.vault, public_key(spec["mint"]))
    legacy = asset == "USDA"
    mint, receipt, clock, quota = m.rpc.get_multiple_accounts(
        [c.mint, faucet.receipt_address(c, owner, legacy=legacy), CLOCK, faucet.quota_address(c)]
    ).value
    authority = faucet.mint_authority(mint, spec["decimals"])
    ready = faucet.enabled(c, m.rpc.get_account_info(authority).value)
    now = Clock.from_bytes(clock.data).unix_timestamp
    next_time = faucet.next_claim_at(c, receipt)
    if quota:
        import struct

        data = owned(quota)
        if len(data) != 80 or data[:8] != (7).to_bytes(8, "little") or data[8:40] != bytes(c.mint):
            raise HTTPException(503, "Invalid faucet configuration")
        amount, cap, day, issued, old_seed = struct.unpack_from("<5Q", data, 40)
        ready = ready and amount == spec["amount"] and bool(old_seed) == legacy
        if day == now // 86400 and issued + amount > cap:
            next_time = max(next_time, (day + 1) * 86400)
    elif not legacy or "USDA" in m.config.get("faucets", {}):
        ready = False
    return (
        m,
        c,
        owner,
        authority,
        receipt,
        quota is not None,
        dict(enabled=ready, now=now, next_claim_at=next_time),
    )


@router.get("/faucet/{wallet}")
def faucet_status(wallet: str, asset: str = "USDA"):
    return faucet_state(wallet, asset)[-1]


@router.post("/faucet/{wallet}")
def prepare_claim(wallet: str, asset: str = "USDA"):
    m, c, owner, authority, receipt, capped, status = faucet_state(wallet, asset)
    if not status["enabled"]:
        raise HTTPException(503, f"{asset} faucet is unavailable")
    if status["now"] < status["next_claim_at"]:
        next_claim = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(status["next_claim_at"]))
        raise HTTPException(429, f"{asset} claim limit reached. Next claim at {next_claim}.")
    rent = m.rpc.get_minimum_balance_for_rent_exemption(faucet.RECEIPT_SIZE).value
    ixs = faucet.claim_instructions(
        c, owner, authority, receipt, rent, legacy=asset == "USDA", capped=capped
    )
    block = m.rpc.get_latest_blockhash().value
    tx = Transaction.new_unsigned(Message.new_with_blockhash(ixs, owner, block.blockhash))
    simulation = m.rpc.simulate_transaction(tx, sig_verify=False, commitment="confirmed").value
    if simulation.err:
        logs = simulation.logs or []
        if "Transfer: `from` must not carry data" in logs:
            detail = (
                "This wallet stores on-chain data and cannot pay faucet account rent. "
                "Connect a regular devnet wallet to claim."
            )
        elif simulation.err == TransactionErrorFieldless.AccountNotFound:
            detail = "Devnet could not find an account for this claim. If this is a new wallet, fund it with devnet SOL first."
        elif simulation.err == TransactionErrorFieldless.InsufficientFundsForFee:
            detail = "This wallet needs more devnet SOL for the claim transaction fee."
        elif isinstance(simulation.err, TransactionErrorInsufficientFundsForRent) or any(
            line.startswith("Transfer: insufficient lamports") for line in logs
        ):
            detail = "The claim needs more devnet SOL for account rent."
        else:
            detail = f"{asset} claim simulation failed ({simulation.err})."
        raise HTTPException(409, detail)
    return dict(
        transaction=base64.b64encode(bytes(tx)).decode(),
        last_valid_height=block.last_valid_block_height,
    )


@router.get("/history/{wallet}")
async def history(wallet: str):
    from db.capped_index import wallet_history
    from db.session import get_session_factory

    buyer = public_key(wallet)
    async with get_session_factory()() as db:
        m = market()
        vaults = [str(m.client.vault), *(v["vault"] for v in listings(m).values())]
        history = []
        clients = {spec["vault"]: pool_client(m, key) for key, spec in listings(m).items()}
        for vault in vaults:
            records = await wallet_history(db, vault, str(buyer))
            client = clients.get(vault)
            history.extend(
                dict(
                    record,
                    inverse=bool(client and client.inverse),
                    settlement_token=client.token_label if client else "USDA",
                    collateral_decimals=client.decimals if client else 6,
                )
                for record in records
            )
        return sorted(history, key=lambda r: (r["slot"], r["tx_order"], r["ix"]), reverse=True)


@router.get("/risk")
async def risk():

    from sqlalchemy import select, text

    from db.capped_risk import binding, targets
    from db.pilot_book import venue_state
    from db.session import get_session_factory

    vault = str(market().client.vault)
    async with get_session_factory()() as db:
        rows = (await db.execute(select(targets).where(targets.c.vault == vault))).mappings().all()
        venues = (
            (
                await db.execute(
                    select(
                        binding.c.symbol,
                        binding.c.scope,
                        venue_state.c.healthy,
                        venue_state.c.collateral_micro,
                        venue_state.c.observed_ms,
                        venue_state.c.position_nanos,
                    )
                    .select_from(
                        binding.outerjoin(venue_state, binding.c.scope == venue_state.c.scope)
                    )
                    .where(binding.c.vault == vault)
                )
            )
            .mappings()
            .all()
        )
        recent = {}
        for venue in venues:
            orders = await db.execute(
                text("""
                SELECT side, quantity, state, signed->>'signature' AS signature,
                       execution->>'slot' AS slot
                FROM public.phoenix_pilot_order WHERE scope=:scope
                ORDER BY (state IN ('queued','signed','unknown')) DESC,
                         (execution->>'slot')::bigint DESC NULLS LAST, id DESC LIMIT 10
            """),
                {"scope": venue["scope"]},
            )
            recent[venue["symbol"]] = [dict(order) for order in orders.mappings()]
    now = time.time() * 1000
    result = []
    by_symbol = {v["symbol"]: v for v in venues}
    for r in rows:
        venue = by_symbol.get(r["symbol"])
        target = (
            float(r["target"])
            if r["target"] is not None and 0 <= now - r["source_ms"] <= 60000
            else None
        )
        venue_fresh = bool(
            venue and venue["observed_ms"] and 0 <= now - venue["observed_ms"] <= 60000
        )
        confirmed_delta = venue["position_nanos"] / 1e9 if venue_fresh else None
        filled = confirmed_delta if venue_fresh and venue["healthy"] else None
        result.append(
            dict(
                symbol=r["symbol"],
                contracts=r["contracts"],
                maker_delta=-target if target is not None else None,
                external_hedge_configured=venue is not None,
                target=target,
                filled=filled,
                confirmed_delta=confirmed_delta,
                residual=target - filled if target is not None and filled is not None else None,
                slot=r["slot"],
                source_ms=r["source_ms"],
                venue_observed_ms=venue["observed_ms"] if venue else None,
                margin_healthy=venue["healthy"] if venue_fresh else None,
                collateral_micro=venue["collateral_micro"] if venue else None,
                orders=recent.get(r["symbol"], []),
            )
        )
    return result
