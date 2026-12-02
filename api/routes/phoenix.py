from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from core.types import OptionType
from engine.phoenix_pricing import CONTINUOUS, SOL_STRIKES, sol_quote_engine
from exchange.venue import SolMarketData, VenueDataError

router = APIRouter()


def _indicative_quotes(spot: float) -> list[dict]:
    # Use the baseline SOL surface until a Phoenix volatility history is available.
    engine = sol_quote_engine()
    quotes = []
    for strike in SOL_STRIKES:
        for side in OptionType:
            quote = engine.quote("SOL", strike, spot, side, round_prices=False)
            quotes.append(
                {
                    "strike": strike,
                    "option_type": side.value,
                    "bid": quote.bid,
                    "ask": quote.ask,
                    "mid": quote.mid,
                    "delta": quote.greeks.delta,
                    "iv": quote.iv,
                    "hourly_funding_usdc": quote.funding_rate_hourly,
                }
            )
    return quotes


@router.get("/phoenix/markets/SOL/chain")
async def sol_chain(request: Request) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    venue: SolMarketData = request.app.state.sol_venue
    try:
        snapshot = await venue.snapshot()
    except VenueDataError as exc:
        return JSONResponse({"code": str(exc)}, status_code=503, headers=headers)

    quotes = await run_in_threadpool(_indicative_quotes, snapshot.oracle_price_usd)
    return JSONResponse(
        {
            "market": snapshot.model_dump(),
            "quote_type": "indicative",
            "model": CONTINUOUS,
            "volatility_source": "baseline_model",
            "quotes": quotes,
        },
        headers=headers,
    )
