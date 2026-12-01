"""Authenticated SOL paper trading. A quote ID also serves as its execution retry key."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import authenticate_request
from core.types import OptionType
from db.paper_schema_v1 import quotes
from db.session import get_db
from engine import paper
from engine.phoenix_pricing import SOL_STRIKES
from exchange.phoenix_gateway import PhoenixDataError, read_sol_snapshot

router = APIRouter(prefix="/paper")


async def principal(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    identity = await authenticate_request(request)
    if identity is None:
        raise HTTPException(401, "Sign in to trade paper USDC.")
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


@router.post("/quotes")
async def issue(body: QuoteRequest, request: Request, owner: Owner, db: DB):
    if body.strike not in SOL_STRIKES:
        raise HTTPException(422, "Choose a listed SOL strike.")
    if (body.action == "close") != (body.position_id is not None):
        raise HTTPException(422, "A close requires a position ID. A buy opens a new lot.")
    position_id = str(body.position_id) if body.position_id else None
    if position_id:
        lots = await paper.positions(db, owner, position_id)
        if not lots or lots[0].held < body.quantity:
            raise HTTPException(409, "Insufficient held quantity.")
        if (lots[0].strike, lots[0].kind) != (body.strike, body.kind):
            raise HTTPException(409, "Position contract mismatch.")
    try:
        market = await read_sol_snapshot(request.app.state.phoenix_gateway)
        ticket = paper.price_ticket(
            owner, body.action, body.strike, body.kind.value, body.quantity, position_id, market
        )
    except PhoenixDataError as exc:
        raise HTTPException(503, str(exc)) from exc
    except paper.PaperError as exc:
        raise HTTPException(exc.status, exc.code) from exc
    await db.execute(insert(quotes).values(**ticket))
    await db.commit()
    return {k: v for k, v in ticket.items() if k != "owner"}


@router.post("/quotes/{quote_id}/execute")
async def execute(quote_id: UUID, request: Request, owner: Owner, db: DB):
    try:
        receipt = await paper.execute(db, owner, str(quote_id))
    except paper.PaperError as exc:
        raise HTTPException(exc.status, exc.code) from exc
    # execute() has exited its transaction. A replay can safely wake a worker
    # that missed the first notification because it scans only pending intents.
    request.app.state.paper_hedge_wakeup.set()
    return receipt


@router.get("/portfolio")
async def portfolio(owner: Owner, db: DB):
    return await paper.portfolio(db, owner)


@router.get("/risk")
async def risk(request: Request, owner: Owner, db: DB):
    try:
        market = await read_sol_snapshot(request.app.state.phoenix_gateway)
    except PhoenixDataError as exc:
        raise HTTPException(503, str(exc)) from exc
    return await paper.marked_risk(db, market)
