"""Public devnet state and unsigned buyer transactions. All custody stays in the wallet/program."""

import base64
from functools import lru_cache

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from spl.token.instructions import get_associated_token_address as ata

from engine.capped_maker import allocate
from engine.capped_pricing import Position
from exchange.capped_market import PROGRAM, Market, owned
from exchange.capped_options import POSITION_SPACE

router = APIRouter(prefix="/devnet")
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
    for s in rows:
        result.append(
            {
                "address": s.address,
                "symbol": s.symbol,
                "strike": s.strike,
                "cap": s.cap,
                "spot": s.spot,
                "mark": s.mark,
                "ask": s.ask,
                "revision": s.revision,
                "observed": s.observed,
                "expiry": s.expiry,
                "touched": s.touched,
                "capacity": s.capacity(now, free),
                "daily_funding": max(0, s.mark - s.intrinsic()) if not s.touched else 0,
            }
        )
    return {
        "mint": str(m.client.mint),
        "program": str(PROGRAM),
        "vault": str(m.client.vault),
        "now": now,
        "free": free,
        "locked": locked,
        "series": result,
    }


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
    return {
        "wallet": wallet,
        "lamports": b.lamports if b else 0,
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
    now, free, _, rows = view_rows(m)
    s = next((s for s in rows if s.address == t.series), None)
    if not s:
        raise HTTPException(404, "Unknown series")
    c = m.client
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
        if t.revision != s.revision or t.quantity > s.capacity(now, free):
            raise HTTPException(409, "Quote expired or insufficient maker capacity")
        pair = Keypair()
        pk = pair.pubkey()
        ixs = [
            allocate(m.rpc, buyer, pk, POSITION_SPACE, PROGRAM),
            ensure_ata(buyer, c.custody(pk)[0], c.mint),
            c.open(key, pk, buyer, s.revision, t.quantity),
        ]
    block = m.rpc.get_latest_blockhash().value
    tx = Transaction.new_unsigned(Message.new_with_blockhash(ixs, buyer, block.blockhash))
    if pair:
        tx.partial_sign([pair], block.blockhash)
    return {
        "transaction": base64.b64encode(bytes(tx)).decode(),
        "position": str(pk),
        "last_valid_height": block.last_valid_block_height,
    }


@router.get("/history/{wallet}")
async def history(wallet: str):
    from db.capped_index import wallet_history
    from db.session import get_session_factory

    buyer = public_key(wallet)
    async with get_session_factory()() as db:
        return await wallet_history(db, str(market().client.vault), str(buyer))


@router.get("/risk")
async def risk():
    import time

    from sqlalchemy import select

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
                        venue_state.c.healthy,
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
        filled = (
            venue["position_nanos"] / 1e9
            if venue and venue["healthy"] and 0 <= now - venue["observed_ms"] <= 60000
            else None
        )
        result.append(
            dict(
                symbol=r["symbol"],
                contracts=r["contracts"],
                maker_delta=-target if target is not None else None,
                external_hedge_configured=venue is not None,
                target=target,
                filled=filled,
                residual=target - filled if target is not None and filled is not None else None,
                slot=r["slot"],
            )
        )
    return result
