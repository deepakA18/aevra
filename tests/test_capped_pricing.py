"""Check the bounded model against the continuous funding equation and SBF state layout."""

import math
import statistics
import struct

import pytest
from solders.pubkey import Pubkey

from engine.capped_pricing import (
    HOUR_MS,
    Series,
    bounded_mark,
    model_volatility,
    realized_volatility,
)
from exchange.capped_options import USDC


@pytest.mark.parametrize("sign", [1, -1])
def test_skew_bounds_and_discrete_offset_size(sign):
    from engine.capped_maker import inventory_quote

    def quote(delta, inventory, held=0):
        return inventory_quote(10000, 11000, sign * delta, sign * inventory, held)

    assert quote(1, 0) == (10100, 3)
    assert quote(1, 3, 3) == (10500, 0)
    assert quote(-1, 3) == (10025, 3)
    assert quote(-1, 1)[1] == 1
    assert quote(-1, 0.2)[0] >= 10100  # Even one fill crosses flat and adds exposure.
    assert quote(0, 2) == (10100, 3)
    assert inventory_quote(11000, 11000, sign, 3 * sign, 0) == (11000, 0)


@pytest.mark.parametrize("cap", [0, 300 * USDC])
@pytest.mark.parametrize("spot", [148 * USDC, 152 * USDC])
def test_funding_equation_and_delta(cap, spot):
    k = 150 * USDC
    sigma = 0.8
    h = 50000
    center, delta = bounded_mark(spot, k, cap, sigma)
    lo, _ = bounded_mark(spot - h, k, cap, sigma)
    hi, _ = bounded_mark(spot + h, k, cap, sigma)
    intrinsic = max(0, spot - k if cap else k - spot)
    assert (hi - lo) / (2 * h) == pytest.approx(delta, abs=2e-5)
    assert 0.5 * sigma**2 * spot**2 * (hi + lo - 2 * center) / h**2 == pytest.approx(
        365 * (center - intrinsic), rel=0.07
    )
    assert bounded_mark(300 * USDC, k, 300 * USDC, sigma) == (150 * USDC, 0)
    assert bounded_mark(0, k, 0, sigma) == (k, -1)


def test_public_state_matches_micro_settlement():
    key = Pubkey.new_unique()
    raw = (
        struct.pack(
            "<Q32s7Q", 2, bytes(key), 2, 150 * USDC, 300 * USDC, 150 * USDC, 12 * USDC, 1000, 1000
        )
        + (0).to_bytes(16, "little")
        + struct.pack("<5Q", 0, 7, 12 * USDC, 1, 1060)
    )
    s = Series.decode(key, raw, key)
    assert s.proceeds(2, 0, 1200) == (24 * USDC - 16666, 16666)
    from dataclasses import replace

    ceiling = replace(s, touched=True, accrued=s.index(1060), spot=300 * USDC, mark=150 * USDC)
    assert ceiling.proceeds(1, 0, 9000) == (150 * USDC - 8333, 8333)


def test_elapsed_time_normalization_and_completed_window():
    now = 100 * 3600 + 500
    # Candle starts 27..99 span the latest 72 close-to-close hours. Four hours
    # elapse between the two observations straddling a missing block.
    hours = [h for h in range(27, 100) if h not in (37, 38, 39)]
    prices = {h: (120 if h >= 40 else 100) for h in hours}
    rows = [{"time": h * HOUR_MS, "markClose": price} for h, price in prices.items()]
    rows.extend([{"time": h * HOUR_MS, "markClose": 1000} for h in (26, 100, 101)])
    rows.append(rows[0].copy())
    expected_returns = [0] * (len(hours) - 2) + [math.log(1.2) / 2]
    expected = statistics.stdev(expected_returns) * math.sqrt(24 * 365)
    assert realized_volatility(rows[::-1], now) == pytest.approx(expected)


def test_flat_history_earns_floor_only_with_usable_data():
    now = 100 * 3600
    rows = [{"time": h * HOUR_MS, "markClose": 150} for h in range(27, 100)]
    raw = realized_volatility(rows, now)
    assert raw == 0
    assert model_volatility("SOL", raw) == 0.40
    assert model_volatility("GOLD", raw) == 0.35
    assert model_volatility("SOL", 0.60) == pytest.approx(0.71)
    with pytest.raises(ValueError, match="Insufficient"):
        realized_volatility(rows[-12:], now)
    with pytest.raises(ValueError, match="Stale"):
        realized_volatility(rows[:-3], now)
    with pytest.raises(ValueError, match="Conflicting"):
        realized_volatility(rows + [dict(rows[-1], markClose=200)], now)
    for invalid in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="Invalid"):
            realized_volatility([*rows[:-1], dict(rows[-1], markClose=invalid)], now)


def test_volatility_query_and_cache_follow_the_fixing(monkeypatch):
    import httpx

    from engine import capped_maker

    calls = []

    def candles(url, params, timeout):
        calls.append((url.rsplit("/", 1)[-1], params))
        times = range(params["startTime"], params["endTime"] + 1, HOUR_MS)
        return httpx.Response(
            200,
            json=[{"time": t, "markClose": 100} for t in times],
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(capped_maker.httpx, "get", candles)
    cache = {}
    end = 100 * 3600
    for offset in (0, 899, 900):
        assert capped_maker.cached_model_volatility("SOL", end + offset, cache) == 0.40
    assert len(calls) == 2
    assert (
        calls[0]
        == calls[1]
        == (
            "SOL",
            {
                "timeframe": "1h",
                "startTime": 27 * HOUR_MS,
                "endTime": 100 * HOUR_MS - 1,
                "limit": 73,
            },
        )
    )
    assert capped_maker.cached_model_volatility("ETH", end + 900, cache) == 0.35
    assert capped_maker.cached_model_volatility("SOL", end + 3600, cache) == 0.40
    assert calls[-1][1]["endTime"] == 101 * HOUR_MS - 1
