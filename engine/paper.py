"""One SOL per contract. Paper USDC is stored and transferred in micro-units."""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from time import time_ns
from uuid import uuid4

from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.types import DEFAULT_N_TERMS, OptionType
from db.continuous_funding import continuous_index
from db.paper_schema_v1 import quotes, trades, transfers
from db.phoenix_state_v2 import basis, events, rebalance, rebalance_fills
from db.phoenix_state_v2 import funding as hourly_index
from engine.phoenix_funding import advance_index
from engine.phoenix_pricing import CONTINUOUS, FIXED, HOURLY, sol_quote_engine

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


def bid_micro(bid):
    return int((Decimal(str(bid)) * MICRO).to_integral_value(rounding=ROUND_FLOOR))


def price_ticket(owner, action, strike, kind, quantity, position_id, market, model=CONTINUOUS):
    engine = sol_quote_engine(model)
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
        bid_micro=bid_micro(quote.bid),
        ask_micro=int((Decimal(str(quote.ask)) * MICRO).to_integral_value(rounding=ROUND_CEILING)),
        delta=Decimal(str(quote.greeks.delta)).quantize(Decimal("0.000000001")),
        hourly_rate=Decimal(str(quote.funding_rate_hourly)).quantize(Decimal("0.000000000001")),
        inputs=dict(
            **market.model_dump(),
            iv=engine.vol_surface.get_vol(strike, market.oracle_price_usd),
            mid=quote.mid,
            risk_free_rate=engine.r,
            tenor_years=engine.f,
            terms=DEFAULT_N_TERMS,
            model=model,
            short_margin_micro=int(
                (Decimal(str(quote.margin_required_short)) * MICRO).to_integral_value(
                    rounding=ROUND_CEILING
                )
            ),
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


async def absorbed_funding(db):
    return int(
        await db.scalar(
            select(func.coalesce(func.sum(transfers.c.amount_micro), 0)).where(
                transfers.c.purpose == "operator_funding_relief"
            )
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
        WITH indexes AS (
            SELECT *, :continuous AS model FROM phoenix_continuous_funding_index
            UNION ALL SELECT *, :hourly AS model FROM phoenix_funding_index
        )
        SELECT q.id, q.strike, q.kind, COALESCE(q.inputs->>'model', :fixed) AS model, q.quantity AS bought, o.time_ms AS opened_ms,
               q.ask_micro AS entry_unit_micro, q.delta, q.hourly_rate,
               b.index_rate_ms AS entry_index, i.index_rate_ms AS latest_index,
               i.updated_ms AS index_time, i.rate AS index_rate,
               q.quantity - COALESCE(SUM(s.quantity),0) AS held,
               COALESCE(SUM(c.funding_micro),0) AS settled_funding_micro,
               COALESCE(SUM(c.premium_micro),0) AS close_proceeds_micro,
               COALESCE(SUM(c.realized_pnl_micro),0) AS realized_pnl_micro
        FROM paper_quote q JOIN paper_trade o ON o.id=q.id
        LEFT JOIN (paper_trade c JOIN paper_quote s ON s.id=c.id AND s.action='close')
          ON c.position_id=q.id
        LEFT JOIN phoenix_lot_funding_basis b ON b.position_id=q.id
        LEFT JOIN indexes i ON i.strike=q.strike AND i.kind=q.kind AND i.model=q.inputs->>'model'
        WHERE q.owner=:owner AND q.action='buy'
    """
    params = {"owner": owner, "fixed": FIXED, "hourly": HOURLY, "continuous": CONTINUOUS}
    if position_id is not None:
        sql += " AND q.id=:id"
        params["id"] = position_id
    sql += " GROUP BY q.id, o.time_ms, b.position_id, i.index_rate_ms, i.updated_ms, i.rate ORDER BY o.time_ms, q.id"
    return (await db.execute(text(sql), params)).mappings().all()


def accrued_micro(lot, quantity, now):
    if lot["entry_index"] is not None:
        integral = lot["latest_index"] - lot["entry_index"]
        integral += lot["index_rate"] * max(0, now - lot["index_time"])
    else:
        # Lots purchased before hourly indexes keep their original contract.
        integral = lot["hourly_rate"] * max(0, now - lot["opened_ms"])
    return int(
        (integral * quantity * MICRO / 3_600_000).to_integral_value(rounding=ROUND_HALF_EVEN)
    )


def receipt(row, absorbed=0):
    result = {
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
    result["operator_absorbed_micro"] = absorbed
    return result


async def record_trade(db, owner, trade, action, absorbed=0):
    """Post both cash legs, operator relief and the hedge intent in one transaction."""
    account = customer(owner)
    debit, credit = (account, OPERATOR) if action == "buy" else (OPERATOR, account)
    await db.execute(insert(trades).values(**trade))
    await transfer(db, debit, credit, trade["premium_micro"], action, trade["id"])
    await transfer(db, account, OPERATOR, trade["funding_micro"] + absorbed, "funding", trade["id"])
    await transfer(db, OPERATOR, account, absorbed, "operator_funding_relief", trade["id"])
    await db.execute(insert(events).values(owner=owner, kind="trade", trade_id=trade["id"]))


def close_trade(quote_id, lot, quantity, now, proceeds, funding, absorbed=0):
    charged = funding - absorbed
    return dict(
        id=quote_id,
        position_id=lot.id,
        time_ms=now,
        premium_micro=proceeds,
        funding_micro=charged,
        realized_pnl_micro=proceeds - lot.entry_unit_micro * quantity - charged,
        hedge_target=-lot.delta * quantity,
    )


async def settle_depleted_accounts(db, market, now):
    """Called under the writer lock, after advancing funding and before marking the hedge."""
    owners = await db.scalars(
        text("""
        SELECT DISTINCT owner FROM (
            SELECT q.owner, t.position_id FROM paper_trade t JOIN paper_quote q ON q.id=t.id
            GROUP BY q.owner, t.position_id
            HAVING SUM(CASE WHEN q.action='buy' THEN q.quantity ELSE -q.quantity END)>0
        ) open_lots ORDER BY owner
    """)
    )
    closed = False
    for owner in owners:
        lots = [lot for lot in await positions(db, owner) if lot.held]
        funding = [accrued_micro(lot, lot.held, now) for lot in lots]
        cash = await balance(db, customer(owner))
        if sum(funding) <= cash:
            continue
        tickets = [
            price_ticket(owner, "close", lot.strike, lot.kind, lot.held, lot.id, market, lot.model)
            for lot in lots
        ]
        proceeds = [ticket["bid_micro"] * lot.held for ticket, lot in zip(tickets, lots)]
        if cash + sum(proceeds) > sum(funding):
            continue
        # All positive close proceeds are available before allocating an unpaid loss.
        available = cash + sum(max(0, sale - fee) for sale, fee in zip(proceeds, funding))
        for lot, ticket, sale, fee in zip(lots, tickets, proceeds, funding):
            unpaid = max(0, fee - sale)
            absorbed = max(0, unpaid - available)
            available = max(0, available - unpaid)
            ticket["inputs"]["close_reason"] = "funding_depletion"
            if lot.model == FIXED:
                ticket["hourly_rate"] = lot.hourly_rate
            await db.execute(insert(quotes).values(**ticket))
            trade = close_trade(ticket["id"], lot, lot.held, now, sale, fee, absorbed)
            await record_trade(db, owner, trade, "close", absorbed)
        closed = True
    return closed


async def execute(db, owner, quote_id, *, pilot=False):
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
            absorbed = await db.scalar(
                select(transfers.c.amount_micro).where(
                    transfers.c.trade_id == quote_id,
                    transfers.c.purpose == "operator_funding_relief",
                )
            )
            return receipt(prior, absorbed or 0)
        now = clock_ms()
        if now >= q.expires_ms:
            raise PaperError("quote_expired")
        if not pilot:
            await capitalize(db, owner)
        account = customer(owner)
        absorbed = 0
        opening_index = None
        model = q.inputs.get("model", FIXED)
        if model in (CONTINUOUS, HOURLY):
            opening_index = await advance_index(
                db,
                q.strike,
                q.kind,
                q.hourly_rate,
                q.inputs["timestamp_ms"],
                now,
                stream=continuous_index if model == CONTINUOUS else hourly_index,
            )
        if q.action == "buy":
            if pilot:
                from engine.pilot_book import admit_buy

                await admit_buy(db, q.quantity, q.kind, q.inputs["oracle_price_usd"])
            premium = q.ask_micro * q.quantity
            cash = await balance(db, account)
            owed = sum(accrued_micro(lot, lot.held, now) for lot in await positions(db, owner))
            if premium > cash - max(0, owed):
                raise PaperError(
                    "insufficient_customer_cash" if pilot else "insufficient_paper_cash"
                )
            if "book_slot" in q.inputs:
                committed = await db.scalar(
                    text("""
                    SELECT COALESCE(SUM(ABS(b.delta)*b.quantity),0)
                    FROM paper_quote b JOIN paper_trade t ON t.id=b.id
                    WHERE b.action='buy' AND (b.inputs->>'book_slot')::bigint=:slot
                      AND sign(b.delta)=:direction
                """),
                    {"slot": q.inputs["book_slot"], "direction": 1 if q.delta > 0 else -1},
                )
                if committed + abs(q.delta) * q.quantity > Decimal(
                    str(q.inputs["available_hedge_sol"])
                ):
                    raise PaperError("insufficient_hedge_depth")
            if "short_margin_micro" in q.inputs:
                reserved = await db.scalar(
                    text("""
                    SELECT COALESCE(SUM((b.quantity-COALESCE(c.closed,0)) *
                        COALESCE((b.inputs->>'short_margin_micro')::bigint, b.strike*1000000)),0)
                    FROM paper_trade t JOIN paper_quote b ON b.id=t.id AND b.action='buy'
                    LEFT JOIN (
                        SELECT t.position_id, SUM(q.quantity) closed FROM paper_trade t
                        JOIN paper_quote q ON q.id=t.id WHERE q.action='close' GROUP BY t.position_id
                    ) c ON c.position_id=b.id
                """)
                )
                if reserved + q.inputs["short_margin_micro"] * q.quantity > await balance(
                    db, OPERATOR
                ):
                    raise PaperError("insufficient_operator_margin")
            trade = dict(
                id=q.id,
                position_id=q.position_id,
                time_ms=now,
                premium_micro=premium,
                funding_micro=0,
                realized_pnl_micro=0,
                hedge_target=q.delta * q.quantity,
            )
        else:
            lots = await positions(db, owner, q.position_id)
            if not lots or lots[0].held < q.quantity:
                raise PaperError("insufficient_position")
            lot = lots[0]
            if (lot.strike, lot.kind) != (q.strike, q.kind):
                raise PaperError("contract_mismatch")
            premium = q.bid_micro * q.quantity
            funding = accrued_micro(lot, q.quantity, now)
            if premium - funding > await balance(db, OPERATOR):
                raise PaperError("insufficient_operator_cash")
            absorbed = max(0, funding - premium - await balance(db, account))
            if absorbed:
                # Relief applies only after the entire account has used its realizable collateral.
                if q.quantity != lot.held or any(
                    other.held and other.id != lot.id for other in await positions(db, owner)
                ):
                    raise PaperError("insufficient_cash_for_partial_close")
            trade = close_trade(q.id, lot, q.quantity, now, premium, funding, absorbed)
        await record_trade(db, owner, trade, q.action, absorbed)
        if q.action == "buy" and opening_index is not None:
            await db.execute(insert(basis).values(position_id=q.id, index_rate_ms=opening_index))
        if pilot:
            # Invalidate the old mark atomically with every inventory change.
            from db.pilot_book import book

            await db.execute(book.update().where(book.c.symbol == "SOL").values(source_ms=0))
        return receipt(trade, absorbed)


async def ledger(db, owner, before=None, limit=50):
    account = customer(owner)
    query = select(transfers).where(
        (transfers.c.credit == account) | (transfers.c.debit == account)
    )
    if before is not None:
        query = query.where(transfers.c.id < before)
    rows = (
        (await db.execute(query.order_by(transfers.c.id.desc()).limit(limit + 1))).mappings().all()
    )
    return {
        "entries": [
            {
                "id": row.id,
                "trade_id": row.trade_id,
                "purpose": row.purpose,
                "amount_micro": row.amount_micro if row.credit == account else -row.amount_micro,
            }
            for row in rows[:limit]
        ],
        "next_before": rows[limit - 1].id if len(rows) > limit else None,
    }


async def portfolio(db, owner, *, pilot=False):
    async with db.begin():
        await lock_book(db)
        if not pilot:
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
            SELECT t.id, t.position_id, q.action, q.quantity, t.hedge_target, t.hedge_filled,
                   t.hedge_target-t.hedge_filled AS residual_sol,
                   t.time_ms, t.premium_micro, t.funding_micro, t.realized_pnl_micro,
                   COALESCE(relief.amount_micro, 0) AS operator_absorbed_micro,
                   q.inputs->>'close_reason' AS close_reason
            FROM paper_trade t JOIN paper_quote q ON q.id=t.id
            LEFT JOIN paper_transfer relief ON relief.trade_id=t.id AND relief.purpose='operator_funding_relief'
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
        overlay = (await db.execute(select(rebalance))).mappings().one_or_none()
        if overlay:
            risk = {
                "target_sol": risk.target_sol + overlay.target,
                "filled_sol": risk.filled_sol + overlay.filled,
                "residual_sol": risk.residual_sol + overlay.target - overlay.filled,
            }
        cash = await balance(db, customer(owner))
        owed = sum(lot["accrued_funding_micro"] for lot in lots)
        return dict(
            as_of_ms=now,
            event_cursor=await db.scalar(
                select(func.coalesce(func.max(events.c.id), 0)).where(events.c.owner == owner)
            ),
            cash_micro=cash,
            available_to_buy_micro=max(0, cash - max(0, owed)),
            funding_cash_shortfall_micro=max(0, owed - cash),
            positions=lots,
            trades=history,
            hedge_fills=fills,
            operator_risk=risk,
        )


def portfolio_valuation(account, market):
    """Value open contracts at the same rounded unit bid used for a paper close."""
    bids = {}
    marks = {}
    equity = account["cash_micro"]
    for lot in account["positions"]:
        if not lot["held"]:
            continue
        model = lot.get("model", FIXED)
        key = (lot["strike"], lot["kind"], model)
        if key not in bids:
            quote = sol_quote_engine(model).quote(
                "SOL",
                lot["strike"],
                market.oracle_price_usd,
                OptionType(lot["kind"]),
                round_prices=False,
            )
            bids[key] = bid_micro(quote.bid)
        gross = bids[key] * lot["held"]
        net = gross - lot["accrued_funding_micro"]
        equity += net
        marks[lot["id"]] = {
            "bid_micro": bids[key],
            "gross_value_micro": gross,
            "unrealized_pnl_micro": net - lot["entry_unit_micro"] * lot["held"],
        }
    return {
        "market_timestamp_ms": market.timestamp_ms if market else None,
        "equity_micro": max(0, equity),
        "estimated_operator_absorption_micro": max(0, -equity),
        "marks": marks,
    }


async def open_interest(db):
    return (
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


async def marked_risk(db, market):
    """Reprice aggregate paper short inventory against simulated perp holdings."""
    async with db.begin():
        await lock_book(db)
        holdings = await open_interest(db)
        overlay = await db.scalar(select(rebalance.c.filled).where(rebalance.c.symbol == "SOL"))
        operator_cash = await balance(db, OPERATOR)
        absorbed = await absorbed_funding(db)
        recent = (
            (
                await db.execute(
                    select(rebalance_fills).order_by(rebalance_fills.c.id.desc()).limit(25)
                )
            )
            .mappings()
            .all()
        )
        filled = await db.scalar(select(func.coalesce(func.sum(trades.c.hedge_filled), 0)))
    filled += overlay or 0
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
        oracle_price_usd=market.oracle_price_usd,
        operator_cash_micro=operator_cash,
        operator_absorbed_micro=absorbed,
        contracts=[dict(row) for row in holdings],
        rebalances=[dict(row) for row in recent],
        target_sol=target,
        filled_sol=float(filled),
        residual_sol=target - float(filled),
    )
