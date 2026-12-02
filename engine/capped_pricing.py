"""Contract v1. All settlement quantities and index arithmetic use integer micro-USDC."""

import math
import statistics
import struct
from dataclasses import dataclass

from solders.pubkey import Pubkey

from exchange.capped_options import ASSETS


@dataclass(frozen=True)
class Series:
    address: str
    symbol: str
    strike: int
    cap: int
    spot: int
    mark: int
    observed: int
    updated_at: int
    accrued: int
    touched: bool
    revision: int
    ask: int
    remaining: int
    expiry: int

    @classmethod
    def decode(cls, address, data, vault):
        if (
            len(data) != 152
            or int.from_bytes(data[:8], "little") != 2
            or data[8:40] != bytes(vault)
        ):
            raise ValueError("Invalid series account")
        asset, *terms = struct.unpack_from("<7Q", data, 40)
        accrued = int.from_bytes(data[96:112], "little")
        touched, *quote = struct.unpack_from("<5Q", data, 112)
        return cls(str(address), ASSETS[asset], *terms, accrued, bool(touched), *quote)

    @property
    def maximum(self):
        return self.cap - self.strike if self.cap else self.strike

    def intrinsic(self):
        return min(
            self.maximum, max(0, self.spot - self.strike if self.cap else self.strike - self.spot)
        )

    def index(self, now):
        elapsed = max(0, min(now, self.observed + 60) - self.updated_at)
        return (
            self.accrued
            if self.touched
            else self.accrued + elapsed * max(0, self.mark - self.intrinsic())
        )

    def proceeds(self, quantity, entry_index, now):
        gross = quantity * (self.maximum if self.touched else max(self.mark, self.intrinsic()))
        fee = min(gross, (self.index(now) - entry_index) * quantity // 86400)
        return gross - fee, fee


@dataclass(frozen=True)
class Position:
    address: str
    series: str
    buyer: str
    quantity: int
    locked: int
    entry_index: int

    @classmethod
    def decode(cls, address, data):
        if len(data) != 104 or int.from_bytes(data[:8], "little") != 3:
            raise ValueError("Invalid position account")
        return cls(
            str(address),
            str(Pubkey.from_bytes(data[8:40])),
            str(Pubkey.from_bytes(data[40:72])),
            *struct.unpack_from("<2Q", data, 72),
            int.from_bytes(data[88:], "little"),
        )


def bounded_mark(spot, strike, cap, sigma):
    """Zero-drift lognormal spot, exponential one-day funding horizon, immediate cap redemption.

    The continuation equation is sigma² S² V'' / 2 = 365 (V - intrinsic).
    Match value and slope at K and enforce V(U)=U-K at the call ceiling.
    Return integer fair mark and delta per underlying unit.
    """
    if spot < 0 or strike <= 0 or (cap and cap <= strike) or not math.isfinite(sigma) or sigma <= 0:
        raise ValueError("Invalid option terms")
    if not spot:
        return (0, 0.0) if cap else (strike, -1.0)
    if cap and spot >= cap:
        return cap - strike, 0.0
    beta = (1 + math.sqrt(1 + 8 * 365 / sigma**2)) / 2
    alpha = 1 - beta
    exponent = beta if spot < strike else alpha
    time_value = strike / (beta - alpha) * (spot / strike) ** exponent
    intrinsic = max(0, spot - strike if cap else strike - spot)
    delta = (int(spot >= strike) if cap else -int(spot < strike)) + exponent * time_value / spot
    if cap:
        at_cap = strike / (beta - alpha) * (cap / strike) ** alpha
        correction = at_cap * (spot / cap) ** beta
        time_value -= correction
        delta -= beta * correction / spot
    return min(
        cap - strike if cap else strike, max(intrinsic, round(intrinsic + time_value))
    ), delta


def realized_volatility(candles, now):
    """Annualize hourly mark returns, excluding incomplete hours and overnight gaps."""
    hour = 3_600_000
    closes = {
        int(row["time"]): float(row["markClose"])
        for row in candles
        if int(row["time"]) + hour <= now * 1000 and float(row["markClose"]) > 0
    }
    if not closes or now * 1000 - max(closes) > 3 * hour:
        raise ValueError("Stale volatility history")
    returns = [
        math.log(value / closes[t - hour]) for t, value in closes.items() if t - hour in closes
    ]
    if len(returns) < 12:
        raise ValueError("Insufficient hourly history")
    sigma = statistics.stdev(returns) * math.sqrt(24 * 365)
    if not math.isfinite(sigma) or sigma <= 0:
        raise ValueError("Unusable realized volatility")
    return sigma
