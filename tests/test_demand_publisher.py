import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from engine import publisher_service as service


@pytest.mark.asyncio
async def test_wake_requires_auth_and_coalesces_until_idle(monkeypatch):
    state = SimpleNamespace(
        token="fixture", market=object(), payer=object(), sides={"SOL": ["call", "put"]},
        signers={"SOL": object()}, tasks={}, until={},
    )
    monkeypatch.setattr(service.app, "state", state)
    for symbol, header, code in [("SOL", "", 401), ("OTHER", "Bearer fixture", 404)]:
        with pytest.raises(HTTPException) as err:
            await service.wake(symbol, header)
        assert err.value.status_code == code
    assert not state.tasks

    published = []
    async def calibrated(symbol):
        return 2
    monkeypatch.setattr(service, "calibrate", calibrated)
    monkeypatch.setattr(service, "calibrated_exponent", calibrated)
    monkeypatch.setattr(service, "publish_marks", lambda *args: published.append(args))
    monkeypatch.setattr(service, "LEASE_SECONDS", 0.3)
    monkeypatch.setattr(service, "PERIOD", 0.1)
    await service.wake("SOL", "Bearer fixture")
    first = state.tasks["SOL"]
    await service.wake("SOL", "Bearer fixture")
    assert state.tasks["SOL"] is first
    await asyncio.wait_for(first, timeout=3)
    assert len(published) == 1
    await service.wake("SOL", "Bearer fixture")
    await asyncio.wait_for(state.tasks["SOL"], timeout=3)
    assert len(published) == 2
