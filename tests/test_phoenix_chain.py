import time

import httpx
import pytest
from fastapi import FastAPI

from api.routes.phoenix import router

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
        app.state.phoenix_gateway = gateway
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
        return httpx.Response(200, json=market)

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
    response = await request_chain(lambda _: httpx.Response(200, json=snapshot(**changes)))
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
