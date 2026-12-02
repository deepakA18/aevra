"""Authenticated SOL paper trading. A quote ID also serves as its execution retry key."""

import asyncio
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.auth import authenticate_request
from api.routes.phoenix import sol_chain
from core.types import OptionType
from db.paper_schema_v1 import quotes
from db.phoenix_state_v2 import events
from db.session import get_db
from engine import paper
from engine.phoenix_pricing import CONTINUOUS, FIXED, SOL_STRIKES
from exchange.venue import SolMarketData, VenueDataError

contracts = APIRouter()


async def principal(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    identity = await authenticate_request(request)
    if identity is None:
        raise HTTPException(401, "Sign in to access your option account.")
    return identity.user_id


Owner = Annotated[str, Depends(principal)]
DB = Annotated[AsyncSession, Depends(get_db)]


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["buy", "close"]
    strike: Annotated[int, Field(strict=True)]
    kind: OptionType
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)]
    position_id: UUID | None = None


@contracts.post("/quotes")
async def issue(body: QuoteRequest, request: Request, owner: Owner, db: DB):
    if body.strike not in SOL_STRIKES:
        raise HTTPException(422, "Choose a listed SOL strike.")
    if (body.action == "close") != (body.position_id is not None):
        raise HTTPException(422, "A close requires a position ID. A buy opens a new lot.")
    position_id = str(body.position_id) if body.position_id else None
    model = CONTINUOUS
    if position_id:
        lots = await paper.positions(db, owner, position_id)
        if not lots or lots[0].held < body.quantity:
            raise HTTPException(409, "Insufficient held quantity.")
        if (lots[0].strike, lots[0].kind) != (body.strike, body.kind):
            raise HTTPException(409, "Position contract mismatch.")
        model = lots[0].model
    venue: SolMarketData = request.app.state.sol_venue
    try:
        market = await venue.snapshot()
        ticket = paper.price_ticket(
            owner,
            body.action,
            body.strike,
            body.kind.value,
            body.quantity,
            position_id,
            market,
            model,
        )
        if model == FIXED and position_id:
            ticket["hourly_rate"] = lots[0].hourly_rate
        if body.action == "buy" and ticket["delta"]:
            book = await venue.book()
            buying = ticket["delta"] > 0
            levels = book.asks if buying else book.bids
            band = getattr(request.app.state, "slippage_bps", 50)
            if getattr(request.app.state, "pilot", False):
                reference = market.oracle_price_usd
            else:
                reference = levels[0][0] if levels else market.oracle_price_usd
            limit = reference * (1 + (1 if buying else -1) * band / 10_000)
            depth = sum(
                size for price, size in levels if (price <= limit if buying else price >= limit)
            )
            ticket["inputs"].update(
                book_slot=book.slot,
                available_hedge_sol=depth,
                depth_band_bps=band,
                depth_reference_usd=reference,
            )
            if abs(ticket["delta"]) * body.quantity > depth:
                raise paper.PaperError("insufficient_hedge_depth")
    except VenueDataError as exc:
        raise HTTPException(503, str(exc)) from exc
    except paper.PaperError as exc:
        raise HTTPException(exc.status, exc.code) from exc
    await db.execute(insert(quotes).values(**ticket))
    await db.commit()
    return {k: v for k, v in ticket.items() if k != "owner"}


@contracts.post("/quotes/{quote_id}/execute")
async def execute(quote_id: UUID, request: Request, owner: Owner, db: DB):
    try:
        receipt = await paper.execute(
            db, owner, str(quote_id), pilot=getattr(request.app.state, "pilot", False)
        )
    except paper.PaperError as exc:
        raise HTTPException(exc.status, exc.code) from exc
    # execute() has exited its transaction. A replay can safely wake a worker
    # that missed the first notification because it scans only pending intents.
    request.app.state.paper_hedge_wakeup.set()
    return receipt


@contracts.get("/portfolio")
async def portfolio(request: Request, owner: Owner, db: DB, marked: bool = False):
    pilot = getattr(request.app.state, "pilot", False)
    account = await paper.portfolio(db, owner, pilot=pilot)
    if pilot:
        # Actual Phoenix fills belong to the aggregate operator account.
        account.pop("operator_risk")
        account.pop("hedge_fills")
        account["trades"] = [
            {k: v for k, v in trade.items() if k not in ("hedge_filled", "residual_sol")}
            for trade in account["trades"]
        ]
    if not marked:
        return account
    market = None
    if any(lot["held"] for lot in account["positions"]):
        try:
            market = await request.app.state.sol_venue.snapshot()
        except VenueDataError as exc:
            return dict(account, valuation=None, valuation_error=str(exc))
    valuation = await run_in_threadpool(paper.portfolio_valuation, account, market)
    return dict(account, valuation=valuation)


@contracts.get("/risk")
async def risk(request: Request, owner: Owner, db: DB):
    if getattr(request.app.state, "pilot", False):
        from engine.pilot_book import operator_risk

        result = await operator_risk(db, request.app.state.pilot_scope)
        return dict(
            result,
            book_cap_micro=request.app.state.capital_cap,
            oracle_slippage_bps=request.app.state.slippage_bps,
        )
    try:
        market = await request.app.state.sol_venue.snapshot()
    except VenueDataError as exc:
        raise HTTPException(503, str(exc)) from exc
    return await paper.marked_risk(db, market)


@contracts.get("/ledger")
async def ledger(
    owner: Owner,
    db: DB,
    before: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return await paper.ledger(db, owner, before, limit)


@contracts.get("/events")
async def event_feed(
    owner: Owner,
    db: DB,
    after: Annotated[int, Query(ge=0)] = 0,
    wait: Annotated[int, Query(ge=0, le=20)] = 0,
):
    deadline = monotonic() + wait
    while True:
        async with db.begin():
            rows = (
                (
                    await db.execute(
                        select(events.c.id, events.c.kind, events.c.trade_id)
                        .where(events.c.owner == owner, events.c.id > after)
                        .order_by(events.c.id)
                        .limit(100)
                    )
                )
                .mappings()
                .all()
            )
        if rows or monotonic() >= deadline:
            return {"events": rows, "cursor": rows[-1].id if rows else after}
        await asyncio.sleep(min(1, max(0, deadline - monotonic())))


contracts.add_api_route("/chain", sol_chain, methods=["GET"], dependencies=[Depends(principal)])
router = APIRouter(prefix="/paper")
router.include_router(contracts)
