"""Check the bounded model against the continuous funding equation and SBF state layout."""

import math
import statistics
import struct

import pytest
from solders.pubkey import Pubkey

from engine.capped_pricing import (
    HOUR_MS,
    Series,
    bounded_greeks,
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


@pytest.mark.parametrize("cap", [0, 155 * USDC])
def test_contract_greeks_match_mark_bumps_in_display_units(cap):
    spot, strike, sigma = 149 * USDC, 150 * USDC, 0.8
    values = bounded_greeks(spot, strike, cap, sigma)

    # Scale input prices together to avoid micro-USDC rounding in second derivatives.
    def mark(s, vol):
        amount, _ = bounded_mark(s * 10000, strike * 10000, cap * 10000, vol)
        return amount / (USDC * 10000)

    h = 0.001
    up, mid, down = mark(spot, sigma + h), mark(spot, sigma), mark(spot, sigma - h)
    assert values["vega"] == pytest.approx((up - down) / (2 * h) * 0.01, abs=1e-7)
    assert values["volga"] == pytest.approx((up - 2 * mid + down) / h**2 * 0.01**2, abs=1e-7)
    bump = USDC // 100

    def delta(vol):
        return (mark(spot + bump, vol) - mark(spot - bump, vol)) / 0.02

    assert values["vanna"] == pytest.approx(
        (delta(sigma + h) - delta(sigma - h)) / (2 * h) * 0.01, abs=1e-7
    )
    assert values["gamma"] == pytest.approx(
        (mark(spot + bump, sigma) - 2 * mid + mark(spot - bump, sigma)) / 0.01**2, abs=2e-6
    )
    assert values["theta"] == 0


def test_greeks_at_redeemable_call_ceiling():
    assert all(v == 0 for v in bounded_greeks(300 * USDC, 150 * USDC, 300 * USDC, 0.8).values())


def test_analytics_separates_quote_and_hourly_greeks(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from api.routes import capped

    epoch = 900 * 100
    row = Series(
        "call",
        "SOL",
        72 * USDC,
        108 * USDC,
        70 * USDC,
        USDC,
        epoch + 3,
        epoch + 3,
        0,
        False,
        1,
        USDC,
        1,
        epoch + 60,
    )
    stale = replace(row, address="stale", observed=epoch - 1)
    touched = replace(stale, address="redeem", touched=True)
    rows = [row, stale, touched, replace(row, symbol="BTC", address="btc")]
    monkeypatch.setattr(capped, "market", lambda: SimpleNamespace(snapshot=lambda: (0, 0, 0, rows)))
    monkeypatch.setattr(capped.time, "time", lambda: epoch + 10)

    def missing_oracle(symbol):
        raise ValueError("Stale Phoenix snapshot")

    monkeypatch.setattr(capped, "phoenix", missing_oracle)
    monkeypatch.setattr(capped, "chart_inputs", lambda *_: ([dict(time=epoch, price=68)], 0.55))
    result = capped.analytics("SOL")
    assert result["model_source"] == "hourly_close"
    assert result["series_models"]["stale"]["ask"] > result["series_models"]["stale"]["close"]
    assert set(result["greeks"]) == {"call", "redeem"}
    assert (
        result["greeks"]["call"]["vega"]
        == bounded_greeks(row.spot, row.strike, row.cap, 0.55)["vega"]
    )
    assert result["greeks"]["redeem"]["delta"] == 0
    assert result["indicative_greeks"] == {
        "stale": bounded_greeks(68 * USDC, row.strike, row.cap, 0.55)
    }
    monkeypatch.setattr(capped, "chart_inputs", lambda *_: ([], None))
    unavailable = capped.analytics("SOL")
    assert set(unavailable["greeks"]) == {"redeem"}
    assert not unavailable["indicative_greeks"]

    monkeypatch.setattr(capped, "phoenix", lambda symbol: (75 * USDC, epoch + 10))
    monkeypatch.setattr(capped, "chart_inputs", lambda *_: ([dict(time=epoch, price=68)], 0.55))
    oracle = capped.analytics("SOL")
    assert (oracle["model_source"], oracle["model_time"], oracle["model_spot"]) == (
        "oracle",
        epoch + 10,
        75 * USDC,
    )
    assert (
        oracle["series_models"]["stale"]["mark"]
        == bounded_mark(75 * USDC, row.strike, row.cap, 0.55)[0]
    )


def test_indicative_covered_calls_match_maker_at_large_rally():
    from api.routes.capped import chain_model
    from engine.covered_maker import mark_for
    from exchange.covered_options import SOL

    spot, strike = 7200 * USDC, 72 * USDC
    call = chain_model(spot, strike, 0, 0.55, "call")
    assert call["mark"] == mark_for("call", spot, strike, 0.55) * spot // SOL
    assert call["close"] > strike
    assert call["ask"] > call["close"]
    assert call["greeks"]["delta"] == pytest.approx(1)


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


def test_strike_expansion_preserves_listings_and_batches_quotes(tmp_path, monkeypatch):
    import json

    from solders.keypair import Keypair
    from solders.message import Message
    from solders.transaction import Transaction

    from engine.capped_maker import quote_batches, save_listings
    from engine.capped_pricing import strike_ladder
    from exchange.capped_options import CappedOptions

    strikes = strike_ladder(72 * USDC)
    assert len(set(strikes)) == 40
    assert strikes[19] == 72 * USDC and strikes[20] == 72 * USDC + USDC // 2
    assert min(strike_ladder(1)) == 1
    manifest = tmp_path / "devnet.json"
    monkeypatch.setenv("AEVRA_DEVNET_MANIFEST", str(manifest))
    deployment = dict(
        program="program", genesis="devnet", mint="mint", vault="vault", series=["original"]
    )
    save_listings(deployment, ["second"])
    save_listings(deployment, ["second", "third"])
    assert json.loads(manifest.read_text())["series"] == ["original", "second", "third"]

    c = CappedOptions(*[Pubkey.new_unique() for _ in range(3)])
    keys = [Keypair() for _ in range(3)]
    payer, maker, publisher = [k.pubkey() for k in keys]
    ixs = []
    for i in range(80):
        series = Pubkey.new_unique()
        if i % 3:
            ixs.append(c.observe(series, publisher, 72 * USDC, USDC, 1))
        ixs.append(c.quote(series, maker, USDC, 3, 61))
    batches = list(quote_batches(ixs))
    assert [ix for batch in batches for ix in batch] == ixs
    for i, batch in enumerate(batches):
        assert len(bytes(Transaction.new_unsigned(Message(batch, payer)))) <= 1232
        if i:
            assert batch[0].accounts[0].pubkey != batches[i - 1][-1].accounts[0].pubkey
