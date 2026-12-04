"""Exercise restart and concurrency guarantees against an isolated PostgreSQL schema."""

import asyncio
import importlib
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import text

from api.routes.quote_refresh import request_refresh
from db.session import close_engine, get_session_factory, init_engine
from engine import covered_workers, fee_refill


@pytest.fixture
async def workers_db():
    url = os.getenv("AEVRA_WORKER_TEST_DB")
    if not url:
        pytest.skip("Set AEVRA_WORKER_TEST_DB for PostgreSQL integration tests")
    schema = "worker_test_" + uuid4().hex
    init_engine(url, schema=schema)
    factory = get_session_factory()
    async with factory.begin() as db:
        await db.execute(text(f"CREATE SCHEMA {schema}"))

        def migrate(connection):
            module = importlib.import_module("db.alembic.versions.20261204_0011_quote_workers")
            with Operations.context(MigrationContext.configure(connection)):
                module.upgrade()

        await (await db.connection()).run_sync(migrate)
    try:
        yield factory
    finally:
        async with factory.begin() as db:
            await db.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await close_engine()


@pytest.mark.asyncio
async def test_market_wake_and_idle(workers_db, monkeypatch):
    ticks = []
    monkeypatch.setattr(covered_workers, "volatility", lambda *_: 0.75)
    monkeypatch.setattr(covered_workers, "post_quotes", lambda *args: ticks.append(args) or True)

    async def work():
        await covered_workers.quote_if_requested(None, "BTC", [], None, None)

    await covered_workers.calibrate("BTC")
    await work()
    assert not ticks
    with pytest.raises(HTTPException):
        await request_refresh("XYZ")
    await asyncio.gather(*(request_refresh("BTC") for _ in range(12)))
    async with workers_db() as db:
        first = await db.scalar(
            text("SELECT requested_at FROM aevra_quote_market WHERE symbol='BTC'")
        )
    await request_refresh("BTC")
    async with workers_db() as db:
        assert first == await db.scalar(
            text("SELECT requested_at FROM aevra_quote_market WHERE symbol='BTC'")
        )
    await asyncio.gather(*(work() for _ in range(5)))
    assert len(ticks) == 1
    async with workers_db.begin() as db:
        await db.execute(
            text(
                "UPDATE aevra_quote_market SET requested_at=now()-interval '2 minutes', attempted_at=NULL"
            )
        )
    await work()
    assert len(ticks) == 1
    assert await covered_workers.calibrated_exponent("BTC") == covered_workers.pricing_exponent(
        0.75
    )


@pytest.mark.asyncio
async def test_refill_replays_after_lost_reply_and_debounces_airdrop(workers_db, monkeypatch):
    balance = 1000
    drops = []
    rpc = SimpleNamespace(
        get_balance=lambda *a, **kw: SimpleNamespace(value=balance),
        request_airdrop=lambda *a: drops.append(a),
    )
    packets, sends = [], []

    def prepare(rpc, treasury, payer, amount):
        packets.append(amount)
        return b"signed packet", 200

    def deliver(rpc, wire, height):
        sends.append(wire)
        if len(sends) == 1:
            raise TimeoutError("lost broadcast reply")
        return True

    monkeypatch.setattr(fee_refill, "make_refill", prepare)
    monkeypatch.setattr(fee_refill, "deliver", deliver)
    with pytest.raises(TimeoutError):
        await fee_refill.refill_once(rpc, object(), fee_refill.WORKER)
    await fee_refill.refill_once(rpc, object(), fee_refill.WORKER)
    balance += fee_refill.SOL
    await fee_refill.refill_once(rpc, object(), fee_refill.WORKER)
    assert packets == [fee_refill.SOL] and sends == [b"signed packet"] * 2
    async with workers_db.begin() as db:
        await db.execute(
            text("UPDATE aevra_fee_refill SET attempted_at=now()-interval '11 minutes'")
        )
    balance = 0
    await asyncio.gather(*(fee_refill.refill_once(rpc, None, fee_refill.WORKER) for _ in range(5)))
    assert drops == [(fee_refill.WORKER, fee_refill.SOL)]
    # A delayed airdrop must not race a newly available treasury transfer.
    await fee_refill.refill_once(rpc, object(), fee_refill.WORKER)
    assert packets == [fee_refill.SOL]


@pytest.mark.asyncio
async def test_publishers_survive_sibling_startup_and_feed_errors(monkeypatch):
    from solders.keypair import Keypair

    specs = {symbol: {"market": symbol} for symbol in ["SOL", "BTC", "ETH", "GOLD", "NVDA"]}
    desk = SimpleNamespace(config={"prop_pools": specs, "covered": {"call": {}}})
    payer = Keypair()
    monkeypatch.setenv("AEVRA_FEE_PAYER_ADDRESS", str(payer.pubkey()))
    monkeypatch.setattr(covered_workers, "Market", lambda: desk)
    missing = set()
    published = set()

    def key(role, path):
        if role in ("PUBLISHER_NVDA", "PUBLISHER"):
            missing.add(role)
            raise ValueError("fixture missing signer")
        return payer if role == "PAYER" else Keypair()

    def publish(m, symbol, sides, payer, signer, exponent, legacy=False):
        if symbol == "GOLD":
            raise RuntimeError("fixture Phoenix 429")
        published.add(symbol)

    async def calibration(symbol):
        return 2.0

    monkeypatch.setattr(covered_workers, "worker_key", key)
    monkeypatch.setattr(covered_workers, "publish_marks", publish)
    monkeypatch.setattr(covered_workers, "calibrate", calibration)
    monkeypatch.setattr(covered_workers, "calibrated_exponent", calibration)
    running = asyncio.create_task(covered_workers.start("mark-publisher"))
    try:
        async with asyncio.timeout(3):
            while len(published) != 3 or len(missing) != 2:
                if running.done():
                    await running
                await asyncio.sleep(0.01)
        assert published == {"BTC", "SOL", "ETH"}
        assert not running.done()
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
