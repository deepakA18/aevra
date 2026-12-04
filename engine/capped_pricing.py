"""Contract v1. All settlement quantities and index arithmetic use integer micro-USDC."""

import math
import statistics
import struct
from dataclasses import dataclass

from solders.pubkey import Pubkey

from exchange.capped_options import ASSETS, quote_capacity

HOUR_MS = 3_600_000
RETURN_HOURS = 72
VRP_MULTIPLIER = 1.15
VRP_SPREAD = 0.02  # Two annualized volatility points.
SOL_VOL_FLOOR = 0.40
DEFAULT_VOL_FLOOR = 0.35


def strike_ladder(anchor):
    """Forty fixed micro-USDC strikes around the market's original listed strike."""
    if anchor <= 0:
        raise ValueError("Expected a positive strike")
    target_step = max(1, (anchor + 50) // 100)
    magnitude = 10 ** (len(str(target_step)) - 1)
    step = min((n * magnitude for n in (1, 2, 5, 10)), key=lambda n: abs(n - target_step))
    first = anchor - min(19, (anchor - 1) // step) * step
    return [first + i * step for i in range(40)]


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

    @property
    def gross_close_price(self):
        return self.maximum if self.touched else max(self.mark, self.intrinsic())

    def index(self, now):
        elapsed = max(0, min(now, self.observed + 60) - self.updated_at)
        return (
            self.accrued
            if self.touched
            else self.accrued + elapsed * max(0, self.mark - self.intrinsic())
        )

    def capacity(self, now, free):
        if (
            self.touched
            or self.revision == 0
            or not 0 < self.observed <= now <= min(self.expiry, self.observed + 60)
            or self.ask <= max(self.mark, self.intrinsic())
        ):
            return 0
        return quote_capacity(self.strike, self.cap, self.ask, free, self.remaining)

    def proceeds(self, quantity, entry_index, now):
        gross = quantity * self.gross_close_price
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


def _bounded_time_value(spot, strike, cap, sigma):
    """Zero-drift lognormal spot, exponential one-day funding horizon, immediate cap redemption.

    The continuation equation is sigma² S² V'' / 2 = 365 (V - intrinsic).
    Match value and slope at K and enforce V(U)=U-K at the call ceiling.
    Return the unrounded premium above intrinsic and delta per underlying unit.
    """
    return _time_value_at_exponent(spot, strike, cap, pricing_exponent(sigma))


def pricing_exponent(sigma):
    if not math.isfinite(sigma) or sigma <= 0:
        raise ValueError("Invalid volatility")
    return (1 + math.sqrt(1 + 8 * 365 / sigma**2)) / 2


def _time_value_at_exponent(spot, strike, cap, beta):
    if spot < 0 or strike <= 0 or (cap and cap <= strike) or not math.isfinite(beta) or beta <= 1:
        raise ValueError("Invalid option terms")
    if not spot:
        return (0, 0.0) if cap else (0, -1.0)
    if cap and spot >= cap:
        return 0, 0.0
    alpha = 1 - beta
    exponent = beta if spot < strike else alpha
    time_value = strike / (beta - alpha) * (spot / strike) ** exponent
    delta = (int(spot >= strike) if cap else -int(spot < strike)) + exponent * time_value / spot
    if cap:
        at_cap = strike / (beta - alpha) * (cap / strike) ** alpha
        correction = at_cap * (spot / cap) ** beta
        time_value -= correction
        delta -= beta * correction / spot
    return time_value, delta


def bounded_mark(spot, strike, cap, sigma):
    return bounded_mark_at_exponent(spot, strike, cap, pricing_exponent(sigma))


def bounded_mark_at_exponent(spot, strike, cap, beta):
    time_value, delta = _time_value_at_exponent(spot, strike, cap, beta)
    intrinsic = max(0, spot - strike if cap else strike - spot)
    maximum = cap - strike if cap else strike
    return min(maximum, max(intrinsic, round(intrinsic + time_value))), delta


def bounded_greeks(spot, strike, cap, sigma):
    """Long, per-contract sensitivities in USD and one-percentage-point vol units."""
    value, delta = _bounded_time_value(spot, strike, cap, sigma)
    # The funding equation gives gamma directly, including close to the call ceiling.
    gamma = 2 * 365 * value * 1e6 / (sigma * spot) ** 2 if spot else 0.0
    # Differentiate the unrounded time premium. Intrinsic is constant in volatility.
    h = sigma * 0.001
    low, low_delta = _bounded_time_value(spot, strike, cap, sigma - h)
    high, high_delta = _bounded_time_value(spot, strike, cap, sigma + h)
    return dict(
        delta=delta,
        gamma=gamma,
        vega=(high - low) / (2 * h) * 0.01 / 1e6,
        volga=((high - value) + (low - value)) / h**2 * 0.01**2 / 1e6,
        vanna=(high_delta - low_delta) / (2 * h) * 0.01,
        theta=0.0,  # Stationary mark at fixed spot and volatility, before funding.
    )


def candle_window(as_of):
    """Half-open range of hourly candle start timestamps, in milliseconds."""
    end = as_of * 1000 // HOUR_MS * HOUR_MS
    return end - (RETURN_HOURS + 1) * HOUR_MS, end


def realized_volatility(candles, now):
    """Annualized sample deviation of elapsed-time-normalized Phoenix mark returns."""
    start, end = candle_window(now)
    closes = {}
    for row in candles:
        t = row["time"]
        if not start <= t < end or row.get("markClose") is None:
            continue
        price = float(row["markClose"])
        if t % HOUR_MS or not math.isfinite(price) or price <= 0:
            raise ValueError("Invalid hourly mark candle")
        if t in closes and price != closes[t]:
            raise ValueError("Conflicting hourly mark candles")
        closes[t] = price
    if not closes or now * 1000 - max(closes) >= 3 * HOUR_MS:
        raise ValueError("Stale volatility history")
    ordered = sorted(closes.items())
    returns = [
        (math.log(price) - math.log(previous)) / math.sqrt((t - previous_t) / HOUR_MS)
        for (previous_t, previous), (t, price) in zip(ordered, ordered[1:])
    ]
    if len(returns) < 12:
        raise ValueError("Insufficient hourly history")
    return statistics.stdev(returns) * math.sqrt(24 * 365)


def model_volatility(symbol, realized):
    """Devnet pricing policy. All inputs and outputs are annualized fractions."""
    if symbol not in ASSETS or not math.isfinite(realized) or realized < 0:
        raise ValueError("Invalid model volatility input")
    floor = SOL_VOL_FLOOR if symbol == "SOL" else DEFAULT_VOL_FLOOR
    return max(floor, VRP_MULTIPLIER * realized + VRP_SPREAD)
