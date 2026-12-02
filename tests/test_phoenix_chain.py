import time

import httpx
import pytest
from fastapi import FastAPI

from api.routes.phoenix import router
from exchange.phoenix_gateway import PHOENIX_MAINNET_GENESIS, PhoenixMarketData

PATH = "/api/phoenix/markets/SOL/chain"


async def request_chain(upstream):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    async with (
        httpx.AsyncClient(
            base_url="http://gateway", transport=httpx.MockTransport(upstream)
        ) as gateway,
        httpx.AsyncClient(base_url="http://test", transport=httpx.ASGITransport(app=app)) as client,
    ):
        app.state.sol_venue = PhoenixMarketData(gateway)
        return await client.get(PATH)


def snapshot(**changes):
    return {
        "venue": "phoenix",
        "symbol": "SOL",
        "timestamp_ms": time.time_ns() // 1_000_000,
        "mark_price_usd": 110,
        "oracle_price_usd": 75,
        **changes,
    }


async def test_sol_chain_prices_fixed_catalog_from_oracle():
    market = snapshot()

    def upstream(request):
        assert request.method == "GET" and request.url.path == "/v1/markets/SOL"
        return httpx.Response(200, headers={"X-Solana-Genesis": PHOENIX_MAINNET_GENESIS}, json=market)

    response = await request_chain(upstream)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["market"] == market and body["quote_type"] == "indicative"
    quotes = {(q["strike"], q["option_type"]): q for q in body["quotes"]}
    assert set(quotes) == {(k, side) for k in (70, 75, 80) for side in ("put", "call")}
    assert len(body["quotes"]) == 6
    # At the oracle's ATM strike, zero-rate put-call parity gives equal mids.
    call, put = quotes[75, "call"], quotes[75, "put"]
    assert call["mid"] == pytest.approx(put["mid"], abs=1e-8)
    assert call["bid"] < call["mid"] < call["ask"]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"symbol": "BTC"}, "invalid_market_data"),
        ({"venue": "pacifica"}, "invalid_market_data"),
        ({"timestamp_ms": 1}, "stale_market_data"),
        ({"timestamp_ms": 9_999_999_999_999}, "invalid_market_data"),
        ({"oracle_price_usd": 0}, "invalid_market_data"),
        ({"mark_price_usd": True}, "invalid_market_data"),
    ],
)
async def test_unusable_snapshot_has_no_quotes(changes, code):
    response = await request_chain(lambda _: httpx.Response(200, headers={"X-Solana-Genesis": PHOENIX_MAINNET_GENESIS}, json=snapshot(**changes)))
    assert response.status_code == 503 and response.json() == {"code": code}


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (503, {"error": "stale_market_data"}, "stale_market_data"),
        (503, {"error": "invalid_market_data"}, "invalid_market_data"),
        (502, {}, "venue_unavailable"),
    ],
)
async def test_gateway_error_is_propagated(status, body, code):
    response = await request_chain(lambda _: httpx.Response(status, json=body))
    assert response.status_code == 503 and response.json() == {"code": code}


async def test_gateway_timeout():
    def timeout(_):
        raise httpx.ReadTimeout("gateway timeout")

    response = await request_chain(timeout)
    assert response.status_code == 503 and response.json() == {"code": "venue_unavailable"}


@pytest.mark.parametrize("spot,strike,rate", [(75, 75, 0), (75, 74, 0.03), (74, 75, 0)])
@pytest.mark.parametrize("kind", ["call", "put"])
def test_phoenix_mark_prices_the_continuing_holders_cashflow(spot, strike, rate, kind):
    from core.everlasting import everlasting_price
    from core.everlasting_reference import continuation_value
    from core.types import OptionType
    from engine.phoenix_pricing import hourly_funding

    side = OptionType(kind)
    period = 1 / 8760

    def mark(underlying):
        return everlasting_price(underlying, strike, 0.7, rate, period, side)

    expected = continuation_value(spot, strike, 0.7, rate, period, side, mark, hourly_funding)
    assert mark(spot) == pytest.approx(expected, abs=2e-11)


@pytest.mark.parametrize("kind", ["call", "put"])
@pytest.mark.parametrize("spot,hours,rate", [(75, 0.25, 0), (74, 1, 0.04), (77, 2.5, 0)])
def test_discounted_sale_less_continuous_carry_recovers_entry(kind, spot, hours, rate):
    from core.everlasting import everlasting_price_and_greeks
    from core.everlasting_reference import continuous_holder_value
    from core.types import OptionType
    from engine.phoenix_pricing import continuous_carry, sol_quote_engine

    side = OptionType(kind)
    engine = sol_quote_engine()
    engine.r = rate
    entry = engine.quote("SOL", 75, spot, side, round_prices=False)
    sigma = engine.vol_surface.get_vol(75, spot)

    def value_and_carry(underlying):
        value, greeks = everlasting_price_and_greeks(underlying, 75, sigma, rate, engine.f, side)
        return value, continuous_carry(value, underlying, 75, side, greeks)

    assert value_and_carry(spot) == pytest.approx((entry.mid, entry.funding_rate_hourly), abs=1e-12)
    assert continuous_holder_value(spot, sigma, rate, hours, value_and_carry) == pytest.approx(
        entry.mid, abs=1e-10
    )

@pytest.mark.parametrize("headers", [{}, {"X-Solana-Genesis": "other-cluster"}])
async def test_rejects_market_data_from_an_unverified_gateway(headers):
    response = await request_chain(lambda _: httpx.Response(200, headers=headers, json=snapshot()))
    assert response.status_code == 503 and response.json() == {"code": "unexpected_market_network"}


async def test_private_depth_cannot_use_mainnet_liquidity():
    from exchange.phoenix_gateway import PhoenixDataError

    def upstream(request):
        assert request.url.path == "/v1/devnet/markets/SOL/book"
        return httpx.Response(
            200,
            headers={"X-Solana-Genesis": PHOENIX_MAINNET_GENESIS},
            json={"symbol": "SOL", "slot": 10, "bids": [[74, 5]], "asks": [[75, 5]]},
        )

    async with httpx.AsyncClient(base_url="http://gateway", transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(PhoenixDataError, match="unexpected_market_network"):
            await PhoenixMarketData(client, execution_depth=True).book()
