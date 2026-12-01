"""The SOL contract catalog and baseline model shared by indicative and paper quotes."""

from core.vol_surface import vol_surface_for_symbol
from engine.quote_engine import QuoteEngine

SOL_STRIKES = (70, 75, 80)


def sol_quote_engine() -> QuoteEngine:
    return QuoteEngine(vol_surface_for_symbol("SOL"))
