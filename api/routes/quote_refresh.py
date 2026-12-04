"""Record public quote demand. Signing keys live exclusively with the workers."""

import json
import os

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from db.session import get_session_factory
from exchange.capped_market import manifest_path

router = APIRouter()


@router.post("/quote/refresh", status_code=202)
async def request_refresh(market: str):
    pools = json.loads(manifest_path().read_text()).get("prop_pools", {})
    if market not in {spec["market"] for spec in pools.values()}:
        raise HTTPException(404, "No maker pool for this market")
    if os.getenv("AEVRA_RFQ_URL"):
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
