from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from core.types import OptionType
from core.vol_surface import vol_surface_for_symbol
from engine.quote_engine import QuoteEngine
from exchange.phoenix_gateway import PhoenixDataError, read_sol_snapshot

router = APIRouter()
SOL_STRIKES = (70.0, 75.0, 80.0)


def _indicative_quotes(spot: float) -> list[dict]:
    # Use the baseline SOL surface until a Phoenix volatility history is available.
    engine = QuoteEngine(vol_surface_for_symbol("SOL"))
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
                }
            )
    return quotes


@router.get("/phoenix/markets/SOL/chain")
async def sol_chain(request: Request) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    try:
        snapshot = await read_sol_snapshot(request.app.state.phoenix_gateway)
    except PhoenixDataError as exc:
        return JSONResponse({"code": str(exc)}, status_code=503, headers=headers)

    quotes = await run_in_threadpool(_indicative_quotes, snapshot.oracle_price_usd)
    return JSONResponse(
        {
            "market": snapshot.model_dump(),
            "quote_type": "indicative",
            "volatility_source": "baseline_model",
            "quotes": quotes,
        },
        headers=headers,
    )
