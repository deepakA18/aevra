"""Demand-driven Phoenix settlement marks for the hosted devnet pilot."""

import asyncio
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from db.session import close_engine, init_engine
from engine.capped_maker import worker_key
from engine.covered_workers import PERIOD, calibrate, calibrated_exponent, publish_marks
from engine.fee_refill import WORKER
from exchange.capped_market import Market

LEASE_SECONDS = 75


async def publish_while_active(app, symbol):
    state = app.state
    while time.monotonic() < state.until[symbol]:
        start = time.monotonic()
        try:
            await calibrate(symbol)
            exponent = await calibrated_exponent(symbol)
            if exponent is None:
                raise RuntimeError("Missing market calibration")
            if time.monotonic() >= state.until[symbol]:
                break
            await asyncio.to_thread(
                publish_marks, state.market, symbol, state.sides[symbol], state.payer,
                state.signers[symbol], exponent,
            )
        except Exception:
            logging.exception("%s mark publication failed", symbol)
        await asyncio.sleep(max(1, PERIOD - (time.monotonic() - start)))


@asynccontextmanager
async def lifespan(app):
    state = app.state
    state.token = os.environ["AEVRA_PUBLISHER_SHARED_TOKEN"]
    if not state.token:
        raise ValueError("Missing publisher authentication")
    state.payer = worker_key("PAYER")
    if state.payer.pubkey() != WORKER:
        raise ValueError("Expected the dedicated devnet fee payer")
    state.market = await asyncio.to_thread(Market)
    state.sides = {}
    state.signers = {}
    for side, spec in state.market.config["prop_pools"].items():
        symbol = spec["market"]
        signer = worker_key("PUBLISHER_" + symbol)
        if str(signer.pubkey()) != spec["feed"] or signer.pubkey() == WORKER:
            raise ValueError(f"Incorrect publisher for {symbol}")
        state.sides.setdefault(symbol, []).append(side)
        state.signers[symbol] = signer
    state.tasks = {}
    state.until = {}
    init_engine(os.environ["DATABASE_URL"], schema="public")
    try:
        yield
    finally:
        for job in state.tasks.values():
            job.cancel()
        await asyncio.gather(*state.tasks.values(), return_exceptions=True)
        await close_engine()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/wake/{symbol}", status_code=202)
async def wake(symbol: str, authorization: str = Header(default="")):
    state = app.state
    if not secrets.compare_digest(authorization.encode(), ("Bearer " + state.token).encode()):
        raise HTTPException(401, "Publisher authentication required")
    if symbol not in state.sides:
        raise HTTPException(404, "Unknown publisher market")
    state.until[symbol] = time.monotonic() + LEASE_SECONDS
    task = state.tasks.get(symbol)
    if task is None or task.done():
        state.tasks[symbol] = asyncio.create_task(publish_while_active(app, symbol))
    return {"market": symbol, "status": "requested"}
