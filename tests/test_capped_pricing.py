"""Check the bounded model against the continuous funding equation and SBF state layout."""

import struct

import pytest
from solders.pubkey import Pubkey

from engine.capped_pricing import Series, bounded_mark
from exchange.capped_options import USDC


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
