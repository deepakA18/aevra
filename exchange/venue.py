"""Normalized read interface consumed by SOL pricing and hedge workers."""

from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, Field

PositiveNumber = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
BookLevel = tuple[PositiveNumber, PositiveNumber]


class SolMarketSnapshot(BaseModel):
    venue: str
    symbol: Literal["SOL"]
    timestamp_ms: Annotated[int, Field(strict=True, gt=0)]
    mark_price_usd: PositiveNumber
    oracle_price_usd: PositiveNumber


class VenueDataError(Exception):
    """A public error code suitable for returning to market-data consumers."""


class SolOrderBook(BaseModel):
    symbol: Literal["SOL"]
    slot: Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]
    bids: list[BookLevel]
    asks: list[BookLevel]


class SolMarketData(Protocol):
    async def snapshot(self) -> SolMarketSnapshot: ...

    async def book(self) -> SolOrderBook: ...
