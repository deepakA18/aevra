"""Public devnet state and unsigned buyer transactions. All custody stays in the wallet/program."""

import base64
import math
import time
from functools import lru_cache

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from solders.clock import Clock
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK
from solders.transaction import Transaction
from spl.token.constants import WRAPPED_SOL_MINT
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from spl.token.instructions import get_associated_token_address as ata

from api.routes import covered
from engine.capped_maker import allocate, hourly_candles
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
from exchange import usda_faucet as faucet
from exchange.capped_market import PROGRAM, Market, owned
from exchange.capped_options import ASSETS, POSITION_SPACE
from exchange.covered_market import covered_side, listings, read_pool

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
def markets():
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
    for side in listings(m):
        pool = read_pool(m, side)
        result.extend(covered.market_row(pool, s) for s in pool.series.values())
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
    epoch = int(time.time()) // 900 * 900
    try:
        candles, sigma = chart_inputs(symbol, epoch)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, "Phoenix candle history unavailable") from exc
    rows = market().snapshot()[3]
    greeks = {}
    indicative_greeks = {}
    fixing = round(candles[-1]["price"] * 1_000_000) if candles else None
    for s in rows:
        if s.symbol != symbol:
            continue
        if s.touched:
            # Redemption is fixed even if the reference subsequently reverses.
            greeks[s.address] = dict(
                delta=0.0, gamma=0.0, vega=0.0, volga=0.0, vanna=0.0, theta=0.0, observed=s.observed
            )
        elif sigma is None:
            continue
        elif s.spot > 0 and s.observed // 900 * 900 == epoch:
            greeks[s.address] = dict(
                **bounded_greeks(s.spot, s.strike, s.cap, sigma), observed=s.observed
            )
        elif fixing is not None and fixing > 0:
            indicative_greeks[s.address] = bounded_greeks(fixing, s.strike, s.cap, sigma)
    anchor = next((s.strike for s in rows if s.symbol == symbol), None)
    models = {}
    if anchor and fixing is not None and sigma is not None:
        for strike in strike_ladder(anchor):
            models[strike] = {}
            for side, cap in (("call", 2 * strike), ("put", 0)):
                mark, delta = bounded_mark(fixing, strike, cap, sigma)
                models[strike][side] = {"mark": mark, "delta": delta}
    if symbol == "SOL" and sigma is not None:
        for side in listings(market()):
            for s in read_pool(market(), side).series.values():
                same_epoch = s.spot > 0 and s.observed // 900 * 900 == epoch
                spot = s.spot if same_epoch else fixing
                if not spot:
                    continue
                sample = bounded_greeks(spot, s.strike, 0, sigma)
                if side == "call":
                    sample["delta"] += 1
                if same_epoch:
                    greeks[s.address] = dict(**sample, observed=s.observed)
                else:
                    indicative_greeks[s.address] = sample
    return dict(
        symbol=symbol,
        candles=candles,
        model_vol=sigma,
        as_of=epoch,
        greeks=greeks,
        indicative_greeks=indicative_greeks,
        ladder_models=models,
        model_time=candles[-1]["time"] if candles else None,
    )


@router.get("/portfolio/{wallet}")
def portfolio(wallet: str):
    buyer = public_key(wallet)
    m = market()
    now, _, _, rows = view_rows(m)
    series = {s.address: s for s in rows}
    positions = []
    b, t = m.rpc.get_multiple_accounts([buyer, ata(buyer, m.client.mint)]).value
    for p in m.positions(buyer):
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
    for side in listings(m):
        pool = read_pool(m, side)
        for p in m.positions(buyer, series_keys=pool.series):
            s = pool.series[p.series]
            net, fee = s.proceeds(p.quantity, p.entry_index, pool.now)
            positions.append(dict(address=p.address, series=p.series, quantity=p.quantity,
                                  premium=s.maximum*p.quantity-p.locked, net=net, funding=fee,
                                  inverse=pool.client.inverse, closeable=0 < s.observed <= pool.now <= s.observed+60))
    return {
        "wallet": wallet,
        "lamports": b.lamports if b else 0,
        "wrapped_sol": covered.token_balance(m, buyer, WRAPPED_SOL_MINT) if listings(m) else 0,
        "cash": int.from_bytes(t.data[64:72], "little") if t else 0,
        "positions": positions,
    }


class Ticket(BaseModel):
    wallet: str
    series: str
    revision: int = Field(default=0, ge=0, le=MAX_SAFE)
    quantity: int = Field(default=1, ge=1, le=MAX_SAFE)
    position: str | None = None
    minimum_net: int = Field(default=0, ge=0, le=MAX_SAFE)


@router.post("/prepare")
def prepare(t: Ticket):
    m = market()
    buyer = public_key(t.wallet)
    if not buyer.is_on_curve():
        raise HTTPException(422, "Wallet must sign the trade")
    side = covered_side(m, t.series)
    if side:
        pool = read_pool(m, side)
        now, free, s, c = pool.now, pool.state.free, pool.series[t.series], pool.client
    else:
        now, free, _, rows = view_rows(m)
        s = next((s for s in rows if s.address == t.series), None)
        c = m.client
    if not s:
        raise HTTPException(404, "Unknown series")
    if not side and not t.position and s.symbol == "SOL" and listings(m):
        raise HTTPException(409, "Select a series backed by the SOL pilot vaults")
    key = public_key(s.address)
    pair = None
    if t.position:
        pk = public_key(t.position)
        account = m.rpc.get_account_info(pk).value
        if not account or account.owner != PROGRAM:
            raise HTTPException(404, "Position unavailable")
        p = Position.decode(pk, owned(account))
        if p.buyer != t.wallet or p.series != s.address:
            raise HTTPException(409, "Position does not match buyer and series")
        net, _ = s.proceeds(p.quantity, p.entry_index, now)
        if net < t.minimum_net or not (s.touched or 0 <= now - s.observed <= 60):
            raise HTTPException(409, "Close price unavailable or below minimum")
        ixs = [ensure_ata(buyer, buyer, c.mint), c.close(key, pk, buyer, t.minimum_net)]
    else:
        if t.revision != s.revision or t.quantity > (pool.capacity(s) if side else s.capacity(now, free)):
            raise HTTPException(409, "Quote expired or insufficient maker capacity")
        pair = Keypair()
        pk = pair.pubkey()
        ixs = [
            allocate(m.rpc, buyer, pk, POSITION_SPACE, PROGRAM),
            ensure_ata(buyer, c.custody(pk)[0], c.mint),
            c.open(key, pk, buyer, s.revision, t.quantity),
        ]
        if side and c.inverse:
            ixs = c.fund_wallet(
                buyer, t.quantity * s.ask, covered.token_balance(m, buyer, c.mint)
            ) + ixs
    return {**covered.pack(m.rpc, buyer, ixs, pair, simulate=bool(side)), "position": str(pk)}


def faucet_state(wallet):
    owner = public_key(wallet)
    if not owner.is_on_curve():
        raise HTTPException(422, "A signing wallet is required")
    m = market()
    c = m.client
    mint, receipt, clock = m.rpc.get_multiple_accounts(
        [c.mint, faucet.receipt_address(c, owner), CLOCK]
    ).value
    authority = faucet.mint_authority(mint)
    ready = faucet.enabled(c, m.rpc.get_account_info(authority).value)
    now = Clock.from_bytes(clock.data).unix_timestamp
    status = dict(enabled=ready, now=now, next_claim_at=faucet.next_claim_at(c, receipt))
    return m, owner, authority, receipt, status


@router.get("/faucet/{wallet}")
def faucet_status(wallet: str):
    return faucet_state(wallet)[-1]


@router.post("/faucet/{wallet}")
def prepare_claim(wallet: str):
    m, owner, authority, receipt, status = faucet_state(wallet)
    if not status["enabled"]:
        raise HTTPException(503, "USDA faucet is unavailable")
    if status["now"] < status["next_claim_at"]:
        raise HTTPException(429, "This wallet has already claimed USDA in the last 24 hours")
    rent = m.rpc.get_minimum_balance_for_rent_exemption(faucet.RECEIPT_SIZE).value
    ixs = faucet.claim_instructions(m.client, owner, authority, receipt, rent)
    block = m.rpc.get_latest_blockhash().value
    tx = Transaction.new_unsigned(Message.new_with_blockhash(ixs, owner, block.blockhash))
    simulation = m.rpc.simulate_transaction(tx, sig_verify=False, commitment="confirmed").value
    if simulation.err:
        raise HTTPException(
            409, "Claim simulation failed. Check your devnet SOL for fees and account rent."
        )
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
        call_vault = listings(m).get("call", {}).get("vault")
        for vault in vaults:
            records = await wallet_history(db, vault, str(buyer))
            history.extend(dict(record, inverse=vault == call_vault) for record in records)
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
