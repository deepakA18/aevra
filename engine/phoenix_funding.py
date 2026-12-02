"""Cumulative USDC-per-contract funding under the paper book's transaction lock."""

from decimal import Decimal

from sqlalchemy import insert, select, update

from db.phoenix_state_v2 import funding as hourly_index


async def advance_index(db, strike, kind, rate, source_ms, now, *, stream=hourly_index):
    key = (stream.c.strike == strike) & (stream.c.kind == kind)
    row = (await db.execute(select(stream).where(key))).mappings().one_or_none()
    if row is None:
        await db.execute(
            insert(stream).values(
                strike=strike,
                kind=kind,
                index_rate_ms=0,
                rate=rate,
                updated_ms=now,
                source_ms=source_ms,
            )
        )
        return Decimal(0)
    index = row.index_rate_ms + row.rate * max(0, now - row.updated_ms)
    if now >= row.updated_ms:
        changes = {"index_rate_ms": index, "updated_ms": now}
        if source_ms > row.source_ms:
            changes.update(rate=rate, source_ms=source_ms)
        if now > row.updated_ms or source_ms > row.source_ms:
            await db.execute(update(stream).where(key).values(**changes))
    return index
