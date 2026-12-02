"""Read the normalized market snapshot from Aevra's internal Phoenix gateway."""

import time
from typing import Literal

import httpx
from pydantic import ValidationError

from exchange.devnet import DEVNET_GENESIS
from exchange.venue import SolMarketSnapshot
from exchange.venue import SolOrderBook as PhoenixBook
from exchange.venue import VenueDataError as PhoenixDataError


PHOENIX_MAINNET_GENESIS = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"


class PhoenixSnapshot(SolMarketSnapshot):
    venue: Literal["phoenix"]


async def read_sol_snapshot(client: httpx.AsyncClient) -> PhoenixSnapshot:
    try:
        response = await client.get("v1/markets/SOL")
        if response.status_code == 503:
            payload = response.json()
            code = payload.get("error") if isinstance(payload, dict) else None
            if code in ("stale_market_data", "invalid_market_data"):
                raise PhoenixDataError(code)
        response.raise_for_status()
        if response.headers.get("X-Solana-Genesis") != PHOENIX_MAINNET_GENESIS:
            raise PhoenixDataError("unexpected_market_network")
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


async def read_sol_book(client: httpx.AsyncClient, *, execution_depth: bool = False) -> PhoenixBook:
    try:
        path = "v1/devnet/markets/SOL/book" if execution_depth else "v1/markets/SOL/book"
        response = await client.get(path)
        if execution_depth and response.status_code == 503:
            raise PhoenixDataError("devnet_market_unavailable")
        response.raise_for_status()
        if response.headers.get("X-Solana-Genesis") != (DEVNET_GENESIS if execution_depth else PHOENIX_MAINNET_GENESIS):
            raise PhoenixDataError("unexpected_market_network")
        book = PhoenixBook.model_validate_json(response.content)
    except (httpx.HTTPError, ValueError) as exc:
        raise PhoenixDataError("book_unavailable") from exc
    for levels, direction in ((book.bids, -1), (book.asks, 1)):
        if any(direction * (b[0] - a[0]) <= 0 for a, b in zip(levels, levels[1:])):
            raise PhoenixDataError("invalid_order_book")
    if book.bids and book.asks and book.bids[0][0] >= book.asks[0][0]:
        raise PhoenixDataError("invalid_order_book")
    return book


class PhoenixMarketData:
    def __init__(self, client: httpx.AsyncClient, *, execution_depth: bool = False):
        self.client = client
        self.execution_depth = execution_depth

    async def snapshot(self) -> PhoenixSnapshot:
        return await read_sol_snapshot(self.client)

    async def book(self) -> PhoenixBook:
        return await read_sol_book(self.client, execution_depth=self.execution_depth)
