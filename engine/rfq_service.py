"""Private devnet maker. Sign server-built quote-and-open transactions only."""

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from api.routes.capped import TradeLeg, market, prepare_trades
from db.session import close_engine, get_session_factory, init_engine
from engine.capped_maker import worker_key
from exchange.covered_market import covered_side


@asynccontextmanager
async def lifespan(app):
    app.state.maker = worker_key("MAKER")
    init_engine(os.environ["DATABASE_URL"], schema="public")
    try:
        yield
    finally:
        await close_engine()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


class Request(BaseModel):
    wallet: str
    legs: list[TradeLeg] = Field(min_length=1, max_length=8)


@app.post("/prepare")
async def prepare(request: Request):
    desk = await asyncio.to_thread(market)
    pools = desk.config["prop_pools"]
    markets = {
        pools[side]["market"]
        for leg in request.legs
        if not leg.position and (side := covered_side(desk, leg.series)) in pools
    }
    if not markets:
        raise HTTPException(422, "Select a maker inventory contract")
    async with get_session_factory()() as db:
        calibrated = await db.scalars(
            text("""
            SELECT symbol FROM aevra_quote_market
            WHERE symbol = ANY(:markets) AND exponent IS NOT NULL
            AND calibration_epoch >= floor(extract(epoch FROM now()) / 900) * 900 - 900
        """),
            {"markets": list(markets)},
        )
        if set(calibrated) != markets:
            raise HTTPException(503, "Market volatility calibration is stale. Try again later.")
    packet, positions = await asyncio.to_thread(
        prepare_trades, request.wallet, request.legs, rfq_maker=app.state.maker
    )
    return {**packet, "positions": positions}
