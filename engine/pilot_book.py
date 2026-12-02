"""Mark the private operator book and credit settled custodian deposits."""

import asyncio
import base64
import json
import logging
import os

from cryptography.exceptions import InvalidSignature
from sqlalchemy import insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from db.pilot_book import SCHEMA, book, deposits, venue_state, withdrawals
from engine import paper
from engine.paper_hedge import remark

logger = logging.getLogger(__name__)


def book_cap_micro():
    value = int(os.getenv("PHOENIX_PILOT_BOOK_CAP_MICRO", "250000000"))
    if not 0 < value < 2**63:
        raise ValueError("Invalid USDC pilot book cap")
    return value


async def bind_scope(db, scope):
    async with db.begin():
        await paper.lock_book(db)
        if await db.scalar(text("SELECT current_schema()")) != SCHEMA:
            raise RuntimeError("Private pilot ledger schema unavailable")
        await db.execute(pg_insert(book).values(symbol="SOL", scope=scope).on_conflict_do_nothing())
        if await db.scalar(select(book.c.scope).where(book.c.symbol == "SOL")) != scope:
            raise RuntimeError("Pilot ledger already belongs to another Phoenix account")


def verify(receipt, attestation, public_key):
    # Fixed schema and canonical ASCII JSON are part of the custodian contract.
    payload = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    try:
        public_key.verify(base64.b64decode(attestation, validate=True), payload)
    except (ValueError, InvalidSignature) as exc:
        raise paper.PaperError("invalid_custodian_attestation", 403) from exc


async def credit(db, receipt, attestation, public_key, scope, capital_cap):
    verify(receipt, attestation, public_key)
    await record_deposit(db, receipt, attestation, scope, capital_cap)


async def record_deposit(db, receipt, attestation, scope, capital_cap):
    if (
        receipt["scope"] != scope
        or receipt["asset"] != "USDC"
        or receipt["type"] != "settled_deposit"
    ):
        raise paper.PaperError("custody_receipt_mismatch")
    async with db.begin():
        await paper.lock_book(db)
        item = (
            (
                await db.execute(
                    select(deposits).where(deposits.c.receipt_id == receipt["receipt_id"])
                )
            )
            .mappings()
            .one_or_none()
        )
        if item:
            if (item.attestation, item.account, item.amount_micro) != (
                attestation,
                receipt["account"],
                receipt["amount_micro"],
            ):
                raise paper.PaperError("custody_receipt_conflict")
            return
        total = -await paper.balance(db, "custodian")
        amount = receipt["amount_micro"]
        if total + amount > capital_cap:
            raise paper.PaperError("pilot_deposit_cap")
        await db.execute(
            insert(deposits).values(
                receipt_id=receipt["receipt_id"],
                account=receipt["account"],
                amount_micro=amount,
                attestation=attestation,
            )
        )
        await paper.transfer(db, "custodian", receipt["account"], amount, "deposit")


async def operator_risk(db, scope):
    mark = (await db.execute(select(book).where(book.c.scope == scope))).mappings().one()
    state = (
        (await db.execute(select(venue_state).where(venue_state.c.scope == scope)))
        .mappings()
        .one_or_none()
    )
    last = (
        (
            await db.execute(
                text("""
        SELECT id, side, quantity, state, signed->>'signature' AS signature, execution
        FROM public.phoenix_pilot_order WHERE scope=:scope
        ORDER BY (state IN ('queued','signed','unknown')) DESC,
                 (execution->>'slot')::bigint DESC NULLS LAST, id LIMIT 25
    """),
                {"scope": scope},
            )
        )
        .mappings()
        .all()
    )
    return {
        "scope": scope,
        "timestamp_ms": mark.source_ms,
        "target_sol": mark.target_sol,
        "operator_cash_micro": await paper.balance(db, paper.OPERATOR),
        "operator_absorbed_micro": await paper.absorbed_funding(db),
        "venue": dict(state) if state else None,
        "orders": [dict(row) for row in last],
    }


async def mark_loop(factory, read_market, wakeup, scope):
    while True:
        wakeup.clear()
        try:
            market = await read_market()
            async with factory() as db:
                await remark(db, market, pilot_scope=scope)
        except Exception:
            logger.exception("Pilot option book mark deferred")
        try:
            await asyncio.wait_for(wakeup.wait(), timeout=5)
        except TimeoutError:
            pass


async def admit_buy(db, quantity, kind, oracle):
    state = (
        (await db.execute(select(venue_state).join(book, book.c.scope == venue_state.c.scope)))
        .mappings()
        .one_or_none()
    )
    if not state or not state.healthy or not 0 <= paper.clock_ms() - state.observed_ms <= 30_000:
        raise paper.PaperError("pilot_margin_unavailable", 503)
    if await db.scalar(
        text("""
        SELECT 1 FROM public.phoenix_pilot_order WHERE scope=:scope
        AND state IN ('signed','unknown') LIMIT 1
    """),
        {"scope": state.scope},
    ):
        raise paper.PaperError("pilot_hedge_unconfirmed")
    # Each long call or put has absolute delta at most one SOL. Limit the
    # largest directional position the open book could require after a move.
    holdings = await paper.open_interest(db)
    contracts = quantity + sum(row.held for row in holdings if row.kind == kind)
    if contracts * oracle * paper.MICRO > state.collateral_micro:
        raise paper.PaperError("pilot_collateral_limit")
    if contracts * 1_000_000_000 > state.max_net_nanos:
        raise paper.PaperError("pilot_net_limit")


async def reserve_withdrawal(db, owner, request_id, amount, destination):
    account = paper.customer(owner)
    async with db.begin():
        await paper.lock_book(db)
        item = (
            (await db.execute(select(withdrawals).where(withdrawals.c.id == request_id)))
            .mappings()
            .one_or_none()
        )
        if item:
            if (item.account, item.amount_micro, item.destination) != (
                account,
                amount,
                destination,
            ):
                raise paper.PaperError("withdrawal_id_conflict")
            return item.state
        now = paper.clock_ms()
        owed = sum(
            paper.accrued_micro(lot, lot.held, now) for lot in await paper.positions(db, owner)
        )
        if amount > await paper.balance(db, account) - max(0, owed):
            raise paper.PaperError("insufficient_available_cash")
        await db.execute(
            insert(withdrawals).values(
                id=request_id,
                account=account,
                amount_micro=amount,
                destination=destination,
                state="reserved",
            )
        )
        await paper.transfer(db, account, "withdrawal/" + request_id, amount, "withdrawal_reserve")
        return "reserved"


async def settle_withdrawal(db, receipt, attestation, public_key, scope):
    verify(receipt, attestation, public_key)
    return await record_withdrawal_result(db, receipt, attestation, scope)


async def record_withdrawal_result(db, receipt, attestation, scope):
    if receipt["scope"] != scope:
        raise paper.PaperError("custody_receipt_mismatch")
    async with db.begin():
        await paper.lock_book(db)
        rid = receipt["withdrawal_id"]
        item = (
            (await db.execute(select(withdrawals).where(withdrawals.c.id == rid)))
            .mappings()
            .one_or_none()
        )
        if not item or (item.account, item.amount_micro, item.destination) != (
            receipt["account"],
            receipt["amount_micro"],
            receipt["destination"],
        ):
            raise paper.PaperError("custody_receipt_mismatch")
        if item.state != "reserved":
            if attestation != item.attestation:
                raise paper.PaperError("withdrawal_already_settled")
            return item.state
        if await db.scalar(
            select(withdrawals.c.id).where(withdrawals.c.reference == receipt["reference"])
        ):
            raise paper.PaperError("custody_reference_reused")
        state = receipt["outcome"]
        await db.execute(
            withdrawals.update()
            .where(withdrawals.c.id == rid)
            .values(state=state, attestation=attestation, reference=receipt["reference"])
        )
        await paper.transfer(
            db,
            "withdrawal/" + rid,
            "custodian" if state == "paid" else item.account,
            item.amount_micro,
            "withdrawal_" + state,
        )
        return state
