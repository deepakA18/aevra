"""Reference implementation of the Paradigm everlasting-options series.

DO NOT IMPORT FROM PRODUCTION CODE. This module exists only to serve as an
independent oracle for tests against core/everlasting.py.

Direct transcription of:
    P_∞ = Σ_{n=1}^{∞} (1/2)^n · BS(S, K, σ, r, T = n·f)

Uses mutating accumulators (`weight *= 0.5`, `T += f`) — a deliberately
different code shape from production's (`weight = 0.5**n`, `T = n*f`). If
either has an off-by-one or compounding-vs-direct error, the two impls will
disagree.
"""

from __future__ import annotations

from core.black_scholes import bs_greeks, bs_price
from core.types import Greeks, OptionType


def reference_everlasting_price(
    S: float,
    K: float,
    sigma: float,
    r: float,
    f: float,
    option_type: OptionType,
    N: int = 200,
) -> float:
    total = 0.0
    weight = 0.5
    T = f
    for _ in range(N):
        total += weight * bs_price(S, K, T, sigma, r, option_type)
        weight *= 0.5
        T += f
    return total


def reference_everlasting_greeks(
    S: float,
    K: float,
    sigma: float,
    r: float,
    f: float,
    option_type: OptionType,
    N: int = 200,
) -> Greeks:
    delta = gamma = theta = vega = rho = 0.0
    weight = 0.5
    T = f
    for _ in range(N):
        g = bs_greeks(S, K, T, sigma, r, option_type)
        delta += weight * g.delta
        gamma += weight * g.gamma
        theta += weight * g.theta
        vega += weight * g.vega
        rho += weight * g.rho
        weight *= 0.5
        T += f
    return Greeks(delta=delta, gamma=gamma, theta=theta, vega=vega, rho=rho)


def continuation_value(spot, strike, sigma, rate, period, kind, next_mark, next_payment):
    """Discount the continuing holder's next mark less one funding payment.

    Integrate over the next lognormal spot, splitting at the payoff kink. This
    verifies the economic fixed point without evaluating the pricing series here.
    """
    import math

    from scipy.integrate import quad

    drift = (rate - 0.5 * sigma**2) * period
    width = sigma * math.sqrt(period)
    kink = (math.log(strike / spot) - drift) / width

    def cashflow(z):
        underlying = spot * math.exp(drift + width * z)
        mark = next_mark(underlying)
        funding = next_payment(mark, underlying, strike, kind)
        return (mark - funding) * math.exp(-0.5 * z**2) / math.sqrt(2 * math.pi)

    # Omitted normal tails are below 4e-33 in the hourly test domain.
    breaks = [kink] if -12 < kink < 12 else []
    value, _ = quad(cashflow, -12, 12, points=breaks, epsabs=1e-12)
    return math.exp(-rate * period) * value


def continuous_holder_value(spot, sigma, rate, hours, value_and_carry):
    """Expected discounted sale value less the stream of funding through sale.

    Independently integrate over the future lognormal spot and elapsed time;
    no price derivatives or Black–Scholes replication formula enter the reference.
    """
    import math

    import numpy as np
    from scipy.special import roots_hermitenorm

    nodes, weights = roots_hermitenorm(40)

    def expectation(h, component):
        years = h / 8760
        drift = (rate - 0.5 * sigma**2) * years
        width = sigma * math.sqrt(years)
        total = sum(
            w * value_and_carry(spot * math.exp(drift + width * z))[component]
            for z, w in zip(nodes, weights)
        )
        return math.exp(-rate * years) * total / math.sqrt(2 * math.pi)

    times, weights_time = np.polynomial.legendre.leggauss(12)
    costs = (
        hours
        / 2
        * sum(w * expectation(hours * (1 + t) / 2, 1) for t, w in zip(times, weights_time))
    )
    return expectation(hours, 0) - costs
