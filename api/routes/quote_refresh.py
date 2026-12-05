"""Record public quote demand. Signing keys live exclusively with the workers."""

import asyncio
import json
import os
import time

import httpx

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from db.session import get_session_factory
from exchange.capped_market import manifest_path

router = APIRouter()
_last_warm = float("-inf")
_publisher_locks = {}
_publisher_last_wake = {}


async def wake_publisher(market):
    url = os.getenv("AEVRA_PUBLISHER_URL")
    if not url:
        return
    token = os.environ["AEVRA_PUBLISHER_SHARED_TOKEN"]
    async with _publisher_locks.setdefault(market, asyncio.Lock()):
        if time.monotonic() - _publisher_last_wake.get(market, float("-inf")) < 20:
            return
        try:
            async with httpx.AsyncClient(timeout=75) as client:
                response = await client.post(
                    f"{url.rstrip('/')}/wake/{market}",
                    headers={"Authorization": "Bearer " + token},
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(503, "Settlement publisher is unavailable.") from exc
        _publisher_last_wake[market] = time.monotonic()


async def warm_hosted_maker():
    """Warm a sleeping free signer while the visitor browses, outside the chain read."""
    global _last_warm
    url = os.getenv("AEVRA_RFQ_URL")
    now = time.monotonic()
    if not url or not os.getenv("AEVRA_RFQ_SHARED_TOKEN") or now - _last_warm < 120:
        return
    _last_warm = now
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url.rstrip("/") + "/health")
            response.raise_for_status()
    except httpx.HTTPError:
        # Allow a later page poll to retry after a short pause.
        _last_warm = now - 100


@router.post("/quote/refresh", status_code=202)
async def request_refresh(market: str):
    pools = json.loads(manifest_path().read_text()).get("prop_pools", {})
    if market not in {spec["market"] for spec in pools.values()}:
        raise HTTPException(404, "No maker pool for this market")
    if os.getenv("AEVRA_RFQ_URL"):
        await wake_publisher(market)
        return {"market": market, "status": "on_demand"}
    async with get_session_factory().begin() as db:
        await db.execute(
            text("""
            INSERT INTO aevra_quote_market AS m (symbol, requested_at)
            VALUES (:symbol, clock_timestamp())
            ON CONFLICT (symbol) DO UPDATE SET requested_at = excluded.requested_at
            WHERE m.requested_at IS NULL OR
                  m.requested_at <= excluded.requested_at - interval '5 seconds'
        """),
            {"symbol": market},
        )
    return {"market": market, "status": "requested"}
