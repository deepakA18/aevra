"""One SOL per contract. Paper USDC is stored and transferred in micro-units."""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from time import time_ns
from uuid import uuid4

from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.everlasting import funding_rate
from core.types import DEFAULT_N_TERMS, OptionType
from db.paper_schema_v1 import quotes, trades, transfers
from engine.phoenix_pricing import sol_quote_engine

MICRO = 1_000_000
OPERATOR = "operator"
ISSUER = "issuer"
OPERATOR_CAPITAL = 1_000_000 * MICRO
CUSTOMER_CAPITAL = 10_000 * MICRO
# One operator hedge account for this paper market. All cash writers and the
# depth simulator share a PostgreSQL transaction lock, including across replicas.
BOOK_LOCK = 1837379001
QUOTE_TTL_MS = 15_000


class PaperError(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.status = status
        self.code = code


def clock_ms():
    return time_ns() // 1_000_000


def customer(owner: str) -> str:
    return f"customer/{owner}"


async def lock_book(db: AsyncSession):
    await db.execute(select(func.pg_advisory_xact_lock(BOOK_LOCK)))


def price_ticket(owner, action, strike, kind, quantity, position_id, market):
    engine = sol_quote_engine()
    quote = engine.quote(
        "SOL", strike, market.oracle_price_usd, OptionType(kind), round_prices=False
    )
    now = clock_ms()
    ticket_id = str(uuid4())
    expires = min(now + QUOTE_TTL_MS, market.timestamp_ms + 60_000)
    if expires <= now:
        raise PaperError("stale_market_data", 503)
    if action == "buy" and quote.ask <= 0:
        raise PaperError("no_offer")
    return dict(
        id=ticket_id,
        owner=owner,
        action=action,
        strike=strike,
        kind=kind,
        quantity=quantity,
        position_id=position_id if action == "close" else ticket_id,
        bid_micro=int((Decimal(str(quote.bid)) * MICRO).to_integral_value(rounding=ROUND_FLOOR)),
        ask_micro=int((Decimal(str(quote.ask)) * MICRO).to_integral_value(rounding=ROUND_CEILING)),
        delta=Decimal(str(quote.greeks.delta)).quantize(Decimal("0.000000001")),
        hourly_rate=Decimal(
            str(funding_rate(quote.mid, market.oracle_price_usd, strike, OptionType(kind)))
        ).quantize(Decimal("0.000000000001")),
        inputs=dict(
            **market.model_dump(),
            iv=engine.vol_surface.get_vol(strike, market.oracle_price_usd),
            mid=quote.mid,
            risk_free_rate=engine.r,
            tenor_years=engine.f,
            terms=DEFAULT_N_TERMS,
            model="sol-baseline-v1",
        ),
        issued_ms=now,
        expires_ms=expires,
    )


async def transfer(db, debit, credit, amount, purpose, trade_id=None):
    if amount < 0:
        debit, credit, amount = credit, debit, -amount
    if amount:
        await db.execute(
            insert(transfers).values(
                debit=debit, credit=credit, amount_micro=amount, purpose=purpose, trade_id=trade_id
            )
        )


async def balance(db, account):
    return int(
        await db.scalar(
            text("""
        SELECT COALESCE(SUM(CASE WHEN credit=:a THEN amount_micro ELSE -amount_micro END), 0)
        FROM paper_transfer WHERE debit=:a OR credit=:a
    """),
            {"a": account},
        )
    )


async def capitalize(db, owner):
    for account, amount in ((OPERATOR, OPERATOR_CAPITAL), (customer(owner), CUSTOMER_CAPITAL)):
        funded = await db.scalar(
            select(transfers.c.id)
            .where(transfers.c.credit == account, transfers.c.purpose == "capital")
            .limit(1)
        )
        if funded is None:
            await transfer(db, ISSUER, account, amount, "capital")


async def positions(db, owner, position_id=None):
    # A purchase opens one lot. Closing trades reference that lot and never
    # overwrite it, so both remaining size and realized P&L are replayable.
    sql = """
        SELECT q.id, q.strike, q.kind, q.quantity AS bought, o.time_ms AS opened_ms,
               q.ask_micro AS entry_unit_micro, q.delta, q.hourly_rate,
               q.quantity - COALESCE(SUM(s.quantity),0) AS held,
               COALESCE(SUM(c.funding_micro),0) AS settled_funding_micro,
               COALESCE(SUM(c.premium_micro),0) AS close_proceeds_micro,
               COALESCE(SUM(c.realized_pnl_micro),0) AS realized_pnl_micro
        FROM paper_quote q JOIN paper_trade o ON o.id=q.id
        LEFT JOIN (paper_trade c JOIN paper_quote s ON s.id=c.id AND s.action='close')
          ON c.position_id=q.id
        WHERE q.owner=:owner AND q.action='buy'
    """
    params = {"owner": owner}
    if position_id is not None:
        sql += " AND q.id=:id"
        params["id"] = position_id
    sql += " GROUP BY q.id, o.time_ms ORDER BY o.time_ms, q.id"
    return (await db.execute(text(sql), params)).mappings().all()


def accrued_micro(lot, quantity, now):
    elapsed = max(0, now - lot["opened_ms"])
    return int(
        (lot["hourly_rate"] * quantity * elapsed * MICRO / 3_600_000).to_integral_value(
            rounding=ROUND_HALF_EVEN
        )
    )


def receipt(row):
    return {
        k: row[k]
        for k in (
            "id",
            "position_id",
            "time_ms",
            "premium_micro",
            "funding_micro",
            "realized_pnl_micro",
            "hedge_target",
        )
    }


async def execute(db, owner, quote_id):
    async with db.begin():
        await lock_book(db)
        q = (
            (
                await db.execute(
                    select(quotes).where(quotes.c.id == quote_id, quotes.c.owner == owner)
                )
            )
            .mappings()
            .one_or_none()
        )
        if q is None:
            raise PaperError("quote_not_found", 404)
        prior = (
            (await db.execute(select(trades).where(trades.c.id == quote_id)))
            .mappings()
            .one_or_none()
        )
        if prior:
            return receipt(prior)
        now = clock_ms()
        if now >= q.expires_ms:
            raise PaperError("quote_expired")
        await capitalize(db, owner)
        account = customer(owner)
        funding = pnl = 0
        if q.action == "buy":
            premium = q.ask_micro * q.quantity
            if premium > await balance(db, account):
                raise PaperError("insufficient_paper_cash")
            debit, credit = account, OPERATOR
            target = q.delta * q.quantity
        else:
            lots = await positions(db, owner, q.position_id)
            if not lots or lots[0].held < q.quantity:
                raise PaperError("insufficient_position")
            lot = lots[0]
            if (lot.strike, lot.kind) != (q.strike, q.kind):
                raise PaperError("contract_mismatch")
            premium = q.bid_micro * q.quantity
            funding = accrued_micro(lot, q.quantity, now)
            pnl = premium - lot.entry_unit_micro * q.quantity - funding
            if premium - funding > await balance(db, OPERATOR):
                raise PaperError("insufficient_operator_cash")
            if funding - premium > await balance(db, account):
                raise PaperError("insufficient_paper_cash")
            debit, credit = OPERATOR, account
            target = -lot.delta * q.quantity
        trade = dict(
            id=q.id,
            position_id=q.position_id,
            time_ms=now,
            premium_micro=premium,
            funding_micro=funding,
            realized_pnl_micro=pnl,
            hedge_target=target,
        )
        await db.execute(insert(trades).values(**trade))
        await transfer(db, debit, credit, premium, q.action, q.id)
        await transfer(db, account, OPERATOR, funding, "funding", q.id)
        return receipt(trade)


async def portfolio(db, owner):
    async with db.begin():
        await lock_book(db)
        await capitalize(db, owner)
        now = clock_ms()
        lots = [
            dict(
                r,
                accrued_funding_micro=accrued_micro(r, r.held, now),
                entry_premium_micro=r.bought * r.entry_unit_micro,
            )
            for r in await positions(db, owner)
        ]
        history = (
            (
                await db.execute(
                    text("""
            SELECT t.id, t.position_id, q.action, t.hedge_target, t.hedge_filled,
                   t.hedge_target-t.hedge_filled AS residual_sol,
                   t.time_ms, t.premium_micro, t.funding_micro, t.realized_pnl_micro
            FROM paper_trade t JOIN paper_quote q ON q.id=t.id
            WHERE q.owner=:owner ORDER BY t.time_ms DESC,t.id
        """),
                    {"owner": owner},
                )
            )
            .mappings()
            .all()
        )
        fills = (
            (
                await db.execute(
                    text("""
            SELECT f.trade_id, f.slot, f.quantity_sol, f.price_usd, f.best_price_usd,
                   (f.price_usd-f.best_price_usd)*f.quantity_sol AS slippage_usd
            FROM paper_hedge_fill f JOIN paper_quote q ON q.id=f.trade_id
            WHERE q.owner=:owner ORDER BY f.id
        """),
                    {"owner": owner},
                )
            )
            .mappings()
            .all()
        )
        risk = (
            (
                await db.execute(
                    text("""
            SELECT COALESCE(SUM(hedge_target),0) AS target_sol,
                   COALESCE(SUM(hedge_filled),0) AS filled_sol,
                   COALESCE(SUM(hedge_target-hedge_filled),0) AS residual_sol
            FROM paper_trade
        """)
                )
            )
            .mappings()
            .one()
        )
        return dict(
            as_of_ms=now,
            cash_micro=await balance(db, customer(owner)),
            positions=lots,
            trades=history,
            hedge_fills=fills,
            operator_risk=risk,
        )


async def marked_risk(db, market):
    """Reprice the operator's short option inventory against actually filled paper perps."""
    async with db.begin():
        await lock_book(db)
        holdings = (
            (
                await db.execute(
                    text("""
            SELECT q.strike, q.kind, SUM(CASE WHEN q.action='buy' THEN q.quantity
                                                  ELSE -q.quantity END) AS held
            FROM paper_trade t JOIN paper_quote q ON q.id=t.id
            GROUP BY q.strike, q.kind HAVING SUM(CASE WHEN q.action='buy' THEN q.quantity
                                                      ELSE -q.quantity END) > 0
        """)
                )
            )
            .mappings()
            .all()
        )
        filled = await db.scalar(select(func.coalesce(func.sum(trades.c.hedge_filled), 0)))
    engine = sol_quote_engine()
    target = sum(
        float(r.held)
        * engine.quote(
            "SOL", r.strike, market.oracle_price_usd, OptionType(r.kind), round_prices=False
        ).greeks.delta
        for r in holdings
    )
    return dict(
        timestamp_ms=market.timestamp_ms,
        target_sol=target,
        filled_sol=float(filled),
        residual_sol=target - float(filled),
    )
