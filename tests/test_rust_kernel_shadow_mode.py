"""The quote shadow compares price, delta and continuous funding without global mutation."""

import logging
import os
from dataclasses import replace

from core.types import OptionType
from core.vol_surface import VolSurface
from engine import quote_engine


def test_shadow_mode_logs_no_disagreement_for_identical_inputs(monkeypatch, caplog):
    monkeypatch.setenv("PERENNIA_QUOTE_SHADOW", "1")
    monkeypatch.setenv("PERENNIA_USE_RUST_MATH", "1")
    with caplog.at_level(logging.WARNING, logger="engine.quote_engine"):
        quote_engine.QuoteEngine(VolSurface()).quote("BTC", 50000.0, 50000.0, OptionType.CALL)
    assert not any("shadow_" in r.message for r in caplog.records)


def test_shadow_detects_hourly_carry_drift_with_kernel_setting_intact(monkeypatch, caplog):
    monkeypatch.setenv("PERENNIA_QUOTE_SHADOW", "1")
    monkeypatch.setenv("PERENNIA_USE_RUST_MATH", "1")
    reference = quote_engine.python_everlasting_price_and_greeks

    def changed_theta(**inputs):
        assert os.environ["PERENNIA_USE_RUST_MATH"] == "1"
        price, greeks = reference(**inputs)
        return price, replace(greeks, theta=greeks.theta + 0.01)

    monkeypatch.setattr(quote_engine, "python_everlasting_price_and_greeks", changed_theta)
    quote_engine.QuoteEngine(VolSurface()).quote("SOL", 75.0, 75.0, OptionType.PUT)
    assert "shadow_disagreement" in caplog.text
    assert "theta_diff=1.000e-02" in caplog.text
