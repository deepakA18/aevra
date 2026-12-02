"""Finalized Aevra SPL cash movements keyed by transaction and instruction."""

from sqlalchemy import BigInteger, Column, Integer, MetaData, String, Table, select

metadata = MetaData()
fills = Table(
    "aevra_devnet_fills",
    metadata,
    Column("vault", String, primary_key=True),
    Column("signature", String, primary_key=True),
    Column("ix", Integer, primary_key=True),
    Column("slot", BigInteger, nullable=False),
    Column("tx_order", Integer, nullable=False, server_default="0"),
    Column("buyer", String, index=True, nullable=False),
    Column("series", String, nullable=False),
    Column("position", String, index=True, nullable=False),
    Column("action", String, nullable=False),
    Column("quantity", BigInteger, nullable=False),
    Column("cash_change", BigInteger, nullable=False),
)
cursor = Table(
    "aevra_devnet_cursor",
    metadata,
    Column("vault", String, primary_key=True),
    Column("signature", String, nullable=False),
)


async def wallet_history(db, vault, buyer):
    data = (
        (
            await db.execute(
                select(fills)
                .where(fills.c.vault == vault, fills.c.buyer == buyer)
                .order_by(fills.c.slot, fills.c.tx_order, fills.c.ix)
            )
        )
        .mappings()
        .all()
    )
    opens = {}
    out = []
    for row in data:
        r = dict(row)
        if r["action"] == "buy":
            opens[r["position"]] = r
        entry = opens.pop(r["position"], None) if r["action"] == "close" else None
        r["realized_pnl"] = None
        if r["action"] == "close" and entry:
            r["quantity"] = entry["quantity"]
            r["realized_pnl"] = entry["cash_change"] + r["cash_change"]
        out.append(r)
    return list(reversed(out))
