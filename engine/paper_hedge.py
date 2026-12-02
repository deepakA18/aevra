"""Reconcile durable paper hedge intents against successive Phoenix L2 snapshots."""

import asyncio
import logging
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.types import OptionType
from db.continuous_funding import continuous_index
from db.paper_schema_v1 import cursor, fills, quotes, trades
from db.phoenix_state_v2 import events, rebalance, rebalance_fills
from engine.paper import clock_ms, lock_book, open_interest, settle_depleted_accounts
from engine.phoenix_funding import advance_index
from engine.phoenix_pricing import hourly_funding, sol_quote_engine

logger = logging.getLogger(__name__)
PENDING = trades.c.hedge_target != trades.c.hedge_filled
SOL_PRECISION = Decimal("0.000000001")


async def remark(db, market, *, pilot_scope=None):
    """Refresh funding and the outstanding aggregate delta under the book writer lock."""
    async with db.begin():
        await lock_book(db)
        now = clock_ms()
        if not 0 <= now - market.timestamp_ms < 60_000:
            return
        if pilot_scope is not None:
            from db.pilot_book import book

            last_mark = await db.scalar(select(book.c.source_ms).where(book.c.scope == pilot_scope))
            if last_mark is None or market.timestamp_ms < last_mark:
                return
        overlay = (await db.execute(select(rebalance))).mappings().one_or_none()
        if overlay and market.timestamp_ms < overlay.source_ms:
            return
        engine = sol_quote_engine()
        deltas = {}
        holdings = await open_interest(db)
        for lot in holdings:
            kind = OptionType(lot.kind)
            quote = engine.quote(
                "SOL", lot.strike, market.oracle_price_usd, kind, round_prices=False
            )
            deltas[lot.strike, lot.kind] = Decimal(str(quote.greeks.delta))
            await advance_index(
                db,
                lot.strike,
                lot.kind,
                Decimal(str(quote.funding_rate_hourly)).quantize(Decimal("0.000000000001")),
                market.timestamp_ms,
                now,
                stream=continuous_index,
            )
            rate = hourly_funding(quote.mid, market.oracle_price_usd, lot.strike, kind)
            await advance_index(
                db,
                lot.strike,
                lot.kind,
                Decimal(str(rate)).quantize(Decimal("0.000000000001")),
                market.timestamp_ms,
                now,
            )
        if holdings and await settle_depleted_accounts(db, market, now):
            holdings = await open_interest(db)
        net = sum((deltas[r.strike, r.kind] * r.held for r in holdings), Decimal(0))
        if pilot_scope is not None:
            await db.execute(
                update(book)
                .where(
                    book.c.symbol == "SOL",
                    book.c.scope == pilot_scope,
                    book.c.source_ms <= market.timestamp_ms,
                )
                .values(source_ms=market.timestamp_ms, target_sol=net.quantize(SOL_PRECISION))
            )
            return
        trade_target = await db.scalar(select(func.coalesce(func.sum(trades.c.hedge_target), 0)))
        target = (net - trade_target).quantize(SOL_PRECISION)
        if overlay is None and not holdings and not target:
            return
        await db.execute(
            pg_insert(rebalance)
            .values(symbol="SOL", source_ms=market.timestamp_ms, target=target, filled=0)
            .on_conflict_do_update(
                index_elements=["symbol"],
                set_={
                    "source_ms": market.timestamp_ms,
                    "target": target,
                },
            )
        )


async def reconcile(db, book):
    async with db.begin():
        await lock_book(db)
        previous = await db.scalar(select(cursor.c.slot).where(cursor.c.symbol == "SOL"))
        if previous is not None and book.slot <= previous:
            return
        pending = (
            (
                await db.execute(
                    select(trades).where(PENDING).order_by(trades.c.time_ms, trades.c.id)
                )
            )
            .mappings()
            .all()
        )
        overlay = (
            (await db.execute(select(rebalance).where(rebalance.c.target != rebalance.c.filled)))
            .mappings()
            .one_or_none()
        )
        if not pending and not overlay:
            return
        # Each side is shared by every intent in this slot. A replay consumes
        # zero additional liquidity, including after a crash or replica change.
        sides = {}
        for side, levels in ((1, book.asks), (-1, book.bids)):
            sides[side] = [
                [Decimal(str(p)), Decimal(str(q)).quantize(SOL_PRECISION, rounding=ROUND_DOWN)]
                for p, q in reversed(levels)
            ]
        best = {side: levels[-1][0] for side, levels in sides.items() if levels}
        intents = [(row.id, row.hedge_target, row.hedge_filled) for row in pending]
        if overlay:
            intents.append((None, overlay.target, overlay.filled))
        for trade_id, target, already_filled in intents:
            remainder = target - already_filled
            side = 1 if remainder > 0 else -1
            levels = sides[side]
            filled = already_filled
            while levels and remainder:
                level = levels[-1]
                qty = min(abs(remainder), level[1])
                if qty:
                    signed = side * qty
                    await db.execute(
                        insert(fills if trade_id else rebalance_fills).values(
                            **({"trade_id": trade_id} if trade_id else {}),
                            slot=book.slot,
                            quantity_sol=signed,
                            price_usd=level[0],
                            best_price_usd=best[side],
                        )
                    )
                    filled += signed
                    remainder -= signed
                    level[1] -= qty
                if level[1] == 0:
                    levels.pop()
            if filled != already_filled:
                change = (
                    update(trades).where(trades.c.id == trade_id).values(hedge_filled=filled)
                    if trade_id
                    else update(rebalance).where(rebalance.c.symbol == "SOL").values(filled=filled)
                )
                await db.execute(change)
                if trade_id:
                    owner = await db.scalar(select(quotes.c.owner).where(quotes.c.id == trade_id))
                    await db.execute(
                        insert(events).values(owner=owner, kind="hedge_fill", trade_id=trade_id)
                    )
        await db.execute(
            pg_insert(cursor)
            .values(symbol="SOL", slot=book.slot)
            .on_conflict_do_update(index_elements=["symbol"], set_={"slot": book.slot})
        )


async def hedge_loop(factory, read_book, wakeup: asyncio.Event, read_market=None):
    while True:
        # Clear before scanning so a commit during a scan or fill triggers
        # another pass. The timeout recovers missed signals and partial fills.
        wakeup.clear()
        if read_market is not None:
            try:
                market = await read_market()
                async with factory() as db:
                    await remark(db, market)
            except Exception:
                logger.exception("Paper funding and delta refresh deferred")
        try:
            async with factory() as db:
                pending = await db.scalar(select(trades.c.id).where(PENDING).limit(1))
                if not pending:
                    pending = await db.scalar(
                        select(rebalance.c.symbol).where(rebalance.c.target != rebalance.c.filled)
                    )
            if pending:
                book = await read_book()
                async with factory() as db:
                    await reconcile(db, book)
        except Exception:
            logger.exception("Paper hedge reconciliation deferred")
        try:
            await asyncio.wait_for(wakeup.wait(), timeout=5)
        except TimeoutError:
            pass
