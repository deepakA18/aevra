"""Reconcile durable paper hedge intents against successive Phoenix L2 snapshots."""

import asyncio
import logging
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from db.paper_schema_v1 import cursor, fills, trades
from engine.paper import lock_book

logger = logging.getLogger(__name__)
PENDING = trades.c.hedge_target != trades.c.hedge_filled
SOL_PRECISION = Decimal("0.000000001")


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
        if not pending:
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
        for row in pending:
            remainder = row.hedge_target - row.hedge_filled
            side = 1 if remainder > 0 else -1
            levels = sides[side]
            filled = row.hedge_filled
            while levels and remainder:
                level = levels[-1]
                qty = min(abs(remainder), level[1])
                if qty:
                    signed = side * qty
                    await db.execute(
                        insert(fills).values(
                            trade_id=row.id,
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
            if filled != row.hedge_filled:
                await db.execute(
                    update(trades).where(trades.c.id == row.id).values(hedge_filled=filled)
                )
        await db.execute(
            pg_insert(cursor)
            .values(symbol="SOL", slot=book.slot)
            .on_conflict_do_update(index_elements=["symbol"], set_={"slot": book.slot})
        )


async def hedge_loop(factory, read_book, wakeup: asyncio.Event):
    while True:
        # Clear before scanning so a commit during a scan or fill triggers
        # another pass. The timeout recovers missed signals and partial fills.
        wakeup.clear()
        try:
            async with factory() as db:
                pending = await db.scalar(select(trades.c.id).where(PENDING).limit(1))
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
