"""Read the normalized market snapshot from Aevra's internal Phoenix gateway."""

import time
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

PositiveNumber = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
BookLevel = tuple[PositiveNumber, PositiveNumber]


class PhoenixSnapshot(BaseModel):
    venue: Literal["phoenix"]
    symbol: Literal["SOL"]
    timestamp_ms: Annotated[int, Field(strict=True, gt=0)]
    mark_price_usd: PositiveNumber
    oracle_price_usd: PositiveNumber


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


class PhoenixBook(BaseModel):
    symbol: Literal["SOL"]
    slot: Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]
    bids: list[BookLevel]
    asks: list[BookLevel]


async def read_sol_book(client: httpx.AsyncClient) -> PhoenixBook:
    try:
        response = await client.get("v1/markets/SOL/book")
        response.raise_for_status()
        book = PhoenixBook.model_validate_json(response.content)
    except (httpx.HTTPError, ValueError) as exc:
        raise PhoenixDataError("book_unavailable") from exc
    for levels, direction in ((book.bids, -1), (book.asks, 1)):
        if any(direction * (b[0] - a[0]) <= 0 for a, b in zip(levels, levels[1:])):
            raise PhoenixDataError("invalid_order_book")
    if book.bids and book.asks and book.bids[0][0] >= book.asks[0][0]:
        raise PhoenixDataError("invalid_order_book")
    return book
