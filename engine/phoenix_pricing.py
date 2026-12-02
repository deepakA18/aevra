"""Versioned SOL option terms. Each contract represents one SOL."""

from core.black_scholes import intrinsic
from core.vol_surface import vol_surface_for_symbol
from engine.quote_engine import QuoteEngine

SOL_STRIKES = (70, 75, 80)
FIXED = "sol-baseline-v1"
HOURLY = "sol-hourly-index-v2"
CONTINUOUS = "sol-continuous-carry-v3"


def hourly_funding(mark, spot, strike, kind):
    """Funding per discrete fixing on the previous hourly contract."""
    return (mark - intrinsic(spot, strike, kind)) / 2


def continuous_carry(mark, spot, strike, kind, greeks):
    """USDC/hour. The continuously rolled portfolio replenishes each term's time decay."""
    return -greeks.theta


def sol_quote_engine(model=CONTINUOUS) -> QuoteEngine:
    surface = vol_surface_for_symbol("SOL")
    if model == CONTINUOUS:
        return QuoteEngine(surface, funding_model=continuous_carry)
    if model == HOURLY:
        return QuoteEngine(
            surface, funding_model=lambda p, s, k, side, _: hourly_funding(p, s, k, side)
        )
    if model == FIXED:
        return QuoteEngine(surface)
    raise ValueError(f"Unknown SOL option model {model}")
