"""Use PHOENIX_PAPER_TEST_DATABASE_URL for a real, isolated PostgreSQL schema per test."""

import asyncio
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.routes import paper as routes
from db.paper_schema_v1 import metadata, quotes, trades, transfers
from db.session import get_db
from engine import paper
from engine.paper_hedge import hedge_loop, reconcile
from exchange.phoenix_gateway import PhoenixBook

URL = os.environ.get("PHOENIX_PAPER_TEST_DATABASE_URL")
requires_pg = pytest.mark.skipif(not URL, reason="set PHOENIX_PAPER_TEST_DATABASE_URL")
BUY = dict(action="buy", kind="put", strike=75, quantity=2)


@pytest.fixture
async def database():
    schema = "test_paper_" + uuid4().hex
    admin = create_async_engine(URL)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    def connect():
        return create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})

    engine = connect()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(metadata.create_all)
        yield connect
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@asynccontextmanager
async def app_client(connect, owner="alice", wakeup=None):
    engine = connect()
    factory = async_sessionmaker(engine)
    app = FastAPI()
    app.state.paper_hedge_wakeup = wakeup or asyncio.Event()
    app.include_router(routes.router, prefix="/api")

    async def db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[routes.principal] = lambda: owner

    def venue(request):
        assert request.url.path == "/v1/markets/SOL"
        return httpx.Response(
            200,
            json=dict(
                venue="phoenix",
                symbol="SOL",
                timestamp_ms=paper.clock_ms(),
                oracle_price_usd=75,
                mark_price_usd=76,
            ),
        )

    try:
        async with httpx.AsyncClient(
            base_url="http://gateway", transport=httpx.MockTransport(venue)
        ) as gateway:
            app.state.phoenix_gateway = gateway
            async with httpx.AsyncClient(
                base_url="http://app/api/paper/", transport=httpx.ASGITransport(app=app)
            ) as client:
                yield client, factory
    finally:
        await engine.dispose()


def book(slot, bids, asks):
    return PhoenixBook(symbol="SOL", slot=slot, bids=bids, asks=asks)


async def issue(client, payload):
    response = await client.post("quotes", json=payload)
    response.raise_for_status()
    return response.json()


@requires_pg
async def test_retry_restart_depth_funding_close(database, monkeypatch):
    async with app_client(database) as (client, factory):
        ticket = await issue(client, BUY)
        path = f"quotes/{ticket['id']}/execute"
        first, retry = await asyncio.gather(client.post(path), client.post(path))
        assert first.status_code == retry.status_code == 200
        assert first.json() == retry.json()
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(trades)) == 1
        async with factory() as db:
            await reconcile(db, book(10, [[75, 0.1], [74.9, 0.1]], []))
        initial = (await client.get("portfolio")).json()
        assert len(initial["trades"]) == 1 and len(initial["hedge_fills"]) == 2
        assert float(initial["trades"][0]["hedge_filled"]) == pytest.approx(-0.2)
        assert float(initial["trades"][0]["residual_sol"]) < 0
        assert float(initial["hedge_fills"][1]["slippage_usd"]) == pytest.approx(0.01)

    # Rebuild the ASGI app, gateway client, session factory and SQL connection pool.
    later = ticket["issued_ms"] + 3_600_000
    monkeypatch.setattr(paper, "clock_ms", lambda: later)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: later * 1_000_000)
    )
    async with app_client(database) as (client, factory):
        assert (await client.post(path)).json() == first.json()
        async with factory() as db:
            await reconcile(db, book(10, [[75, 100]], []))
        interim = (await client.get("portfolio")).json()
        assert len(interim["hedge_fills"]) == 2
        assert interim["positions"][0]["accrued_funding_micro"] > 0
        async with factory() as db:
            await reconcile(db, book(11, [[75, 100]], []))
        for remaining in (1, 0):
            close = await issue(
                client, dict(BUY, action="close", position_id=ticket["id"], quantity=1)
            )
            sell = await client.post(f"quotes/{close['id']}/execute")
            assert sell.status_code == 200 and sell.json()["funding_micro"] > 0
            assert (await client.get("portfolio")).json()["positions"][0]["held"] == remaining
        async with factory() as db:
            await reconcile(db, book(12, [], [[75.1, 100]]))
        state = (await client.get("portfolio")).json()
        lot = state["positions"][0]
        assert lot["settled_funding_micro"] > 0
        assert (
            lot["realized_pnl_micro"]
            == lot["close_proceeds_micro"]
            - lot["entry_premium_micro"]
            - lot["settled_funding_micro"]
        )
        assert state["cash_micro"] == paper.CUSTOMER_CAPITAL + lot["realized_pnl_micro"]
        assert float(state["operator_risk"]["residual_sol"]) == 0
        assert (await client.get("risk")).json()["residual_sol"] == 0
        async with factory() as db:
            assert (
                await paper.balance(db, paper.OPERATOR)
                == paper.OPERATOR_CAPITAL - lot["realized_pnl_micro"]
            )
            assert (
                sum(
                    [
                        await paper.balance(db, a)
                        for a in (paper.customer("alice"), paper.OPERATOR, paper.ISSUER)
                    ]
                )
                == 0
            )


@requires_pg
async def test_expiry_ownership_and_concurrent_oversell(database):
    async with app_client(database) as (client, factory):
        ticket = await issue(client, BUY)
        async with factory.begin() as db:
            await db.execute(update(quotes).where(quotes.c.id == ticket["id"]).values(expires_ms=1))
        assert (await client.post(f"quotes/{ticket['id']}/execute")).status_code == 409
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(transfers)) == 0
        buy = await issue(client, BUY)
        path = f"quotes/{buy['id']}/execute"
        async with app_client(database, "bob") as (other, _):
            assert (await other.post(path)).status_code == 404
        assert (await client.post(path)).status_code == 200
        close = dict(BUY, action="close", position_id=buy["id"])
        a, b = await asyncio.gather(issue(client, close), issue(client, close))
        results = await asyncio.gather(*(client.post(f"quotes/{q['id']}/execute") for q in (a, b)))
        assert sorted(r.status_code for r in results) == [200, 409]
        assert (await client.post("quotes", json=close)).status_code == 409
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(trades)) == 2


@requires_pg
async def test_failed_cash_post_rolls_back_trade_and_hedge(database, monkeypatch):
    async with app_client(database) as (client, factory):
        ticket = await issue(client, BUY)
        original = paper.transfer

        async def fail_after_premium(db, debit, credit, amount, purpose, trade_id=None):
            await original(db, debit, credit, amount, purpose, trade_id)
            if purpose == "buy":
                raise RuntimeError("injected failure after cash transfer")

        monkeypatch.setattr(paper, "transfer", fail_after_premium)
        async with factory() as db:
            with pytest.raises(RuntimeError, match="injected failure"):
                await paper.execute(db, "alice", ticket["id"])
            assert await db.scalar(select(func.count()).select_from(transfers)) == 0
            assert await db.scalar(select(func.count()).select_from(trades)) == 0
        monkeypatch.setattr(paper, "transfer", original)
        assert (await client.post(f"quotes/{ticket['id']}/execute")).status_code == 200


@requires_pg
async def test_shared_depth_and_cash_limit(database, monkeypatch):
    async with app_client(database) as (client, factory):
        monkeypatch.setattr(paper, "CUSTOMER_CAPITAL", 1)
        ticket = await issue(client, BUY)
        path = f"quotes/{ticket['id']}/execute"
        assert (await client.post(path)).json()["detail"] == "insufficient_paper_cash"
        monkeypatch.setattr(paper, "CUSTOMER_CAPITAL", 10000 * paper.MICRO)
        assert (await client.post(path)).status_code == 200
        another = await issue(client, BUY)
        assert (await client.post(f"quotes/{another['id']}/execute")).status_code == 200
        async with factory() as db:
            await reconcile(db, book(1, [[75, 1.1]], []))
        state = (await client.get("portfolio")).json()
        assert sum(float(f["quantity_sol"]) for f in state["hedge_fills"]) == pytest.approx(-1.1)
        assert len({f["trade_id"] for f in state["hedge_fills"]}) == 2


async def test_paper_requires_sign_in():
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")

    async def unused_session():
        yield None

    app.dependency_overrides[get_db] = unused_session
    async with httpx.AsyncClient(
        base_url="http://app", transport=httpx.ASGITransport(app=app)
    ) as client:
        response = await client.get("/api/paper/portfolio?user=alice")
        assert response.status_code == 401


@requires_pg
async def test_committed_api_trade_wakes_idle_hedger(database):
    class ObservedWakeup(asyncio.Event):
        async def wait(self):
            idle.set()
            return await super().wait()

    idle = asyncio.Event()
    wakeup = ObservedWakeup()
    read = asyncio.Event()

    async def depth():
        read.set()
        return book(42, [[75, 100]], [])

    async with app_client(database, wakeup=wakeup) as (client, factory):
        ticket = await issue(client, BUY)
        worker = asyncio.create_task(hedge_loop(factory, depth, wakeup))
        try:
            await asyncio.wait_for(idle.wait(), timeout=2)
            idle.clear()
            response = await client.post(f"quotes/{ticket['id']}/execute")
            assert response.status_code == 200
            # Both the first read and the committed fill must precede the five-second rescan.
            async with asyncio.timeout(2):
                await read.wait()
                await idle.wait()
            state = (await client.get("portfolio")).json()
            assert len(state["hedge_fills"]) == 1
            assert state["trades"][0]["residual_sol"] == 0
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
