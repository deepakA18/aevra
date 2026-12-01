"""Read the normalized market snapshot from Aevra's internal Phoenix gateway."""

import time
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError


class PhoenixSnapshot(BaseModel):
    venue: Literal["phoenix"]
    symbol: Literal["SOL"]
    timestamp_ms: Annotated[int, Field(strict=True, gt=0)]
    mark_price_usd: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
    oracle_price_usd: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]


class PhoenixDataError(Exception):
    """A public error code suitable for returning to market-data consumers."""


async def read_sol_snapshot(client: httpx.AsyncClient) -> PhoenixSnapshot:
    try:
        response = await client.get("v1/markets/SOL")
        if response.status_code == 503:
            payload = response.json()
            code = payload.get("error") if isinstance(payload, dict) else None
            if code in ("stale_market_data", "invalid_market_data"):
                raise PhoenixDataError(code)
        response.raise_for_status()
        snapshot = PhoenixSnapshot.model_validate_json(response.content)
    except httpx.HTTPError as exc:
        raise PhoenixDataError("venue_unavailable") from exc
    except (ValidationError, ValueError) as exc:
        raise PhoenixDataError("invalid_market_data") from exc

    age_ms = time.time_ns() // 1_000_000 - snapshot.timestamp_ms
    if age_ms < 0:
        raise PhoenixDataError("invalid_market_data")
    if age_ms > 60_000:
        raise PhoenixDataError("stale_market_data")
    return snapshot
