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
from db.continuous_funding import metadata as carry_metadata
from db.paper_schema_v1 import metadata, quotes, trades, transfers
from db.phoenix_state_v2 import metadata as phoenix_metadata
from db.session import get_db
from engine import paper
from engine.paper_hedge import hedge_loop, reconcile
from exchange.phoenix_gateway import PHOENIX_MAINNET_GENESIS, PhoenixBook, PhoenixMarketData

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
            await conn.run_sync(phoenix_metadata.create_all)
            await conn.run_sync(carry_metadata.create_all)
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
        if request.url.path == "/v1/markets/SOL/book":
            return httpx.Response(
                200, headers={"X-Solana-Genesis": PHOENIX_MAINNET_GENESIS}, json=dict(symbol="SOL", slot=10, bids=[[74.9, 200]], asks=[[75.1, 200]])
            )
        assert request.url.path == "/v1/markets/SOL"
        return httpx.Response(
            200,
            headers={"X-Solana-Genesis": PHOENIX_MAINNET_GENESIS},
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
            app.state.sol_venue = PhoenixMarketData(gateway)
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
async def test_accrued_funding_reserves_cash_before_another_purchase(database, monkeypatch):
    async with app_client(database) as (client, _):
        ticket = await issue(client, BUY)
        premium = ticket["ask_micro"] * BUY["quantity"]
        monkeypatch.setattr(paper, "CUSTOMER_CAPITAL", 2 * premium)
        assert (await client.post(f"quotes/{ticket['id']}/execute")).status_code == 200
        later = ticket["issued_ms"] + 3_600_000
        monkeypatch.setattr(paper, "clock_ms", lambda: later)
        monkeypatch.setattr(
            "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: later * 1_000_000)
        )
        account = (await client.get("portfolio")).json()
        assert account["available_to_buy_micro"] < premium == account["cash_micro"]
        next_ticket = await issue(client, BUY)
        result = await client.post(f"quotes/{next_ticket['id']}/execute")
        assert result.status_code == 409 and result.json()["detail"] == "insufficient_paper_cash"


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


@requires_pg
async def test_portfolio_at_close_bid_after_partial_close_and_venue_outage(database, monkeypatch):
    now = paper.clock_ms()
    monkeypatch.setattr(paper, "clock_ms", lambda: now)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: now * 1_000_000)
    )
    path = "portfolio?marked=true"
    async with app_client(database) as (client, _):
        buy = await issue(client, BUY)
        assert (await client.post(f"quotes/{buy['id']}/execute")).status_code == 200
        now += 3_600_000
        close = await issue(client, dict(BUY, action="close", position_id=buy["id"], quantity=1))
        before = (await client.get(path)).json()
        before_mark = before["valuation"]["marks"][buy["id"]]
        assert before_mark["bid_micro"] == close["bid_micro"]
        assert before_mark["gross_value_micro"] == 2 * close["bid_micro"]

        receipt = (await client.post(f"quotes/{close['id']}/execute")).json()
        after = (await client.get(path)).json()
        assert after["trades"][0]["quantity"] == 1
        lot = after["positions"][0]
        assert lot["held"] == 1 and lot["accrued_funding_micro"] > 0
        mark = after["valuation"]["marks"][buy["id"]]
        assert mark["gross_value_micro"] == close["bid_micro"]
        assert mark["unrealized_pnl_micro"] == (
            close["bid_micro"] - buy["ask_micro"] - lot["accrued_funding_micro"]
        )
        assert after["valuation"]["equity_micro"] == (
            paper.CUSTOMER_CAPITAL + receipt["realized_pnl_micro"] + mark["unrealized_pnl_micro"]
        )
        assert after["valuation"]["market_timestamp_ms"] == now

        async def stale(_):
            raise routes.VenueDataError("stale_market_data")

        monkeypatch.setattr(PhoenixMarketData, "snapshot", stale)
        degraded = (await client.get(path)).json()
        assert degraded["valuation"] is None and degraded["valuation_error"] == "stale_market_data"
        assert degraded["cash_micro"] == after["cash_micro"]
        assert degraded["trades"] == after["trades"]
        async with app_client(database, "another-owner") as (other, _):
            empty = (await other.get(path)).json()
            assert empty["positions"] == empty["trades"] == []
            assert empty["valuation"] == dict(
                equity_micro=paper.CUSTOMER_CAPITAL,
                estimated_operator_absorption_micro=0,
                marks={},
                market_timestamp_ms=None,
            )


@requires_pg
async def test_index_rate_change_rebalance_restart_and_replica_replay(database, monkeypatch):
    from core.types import OptionType
    from engine import paper_hedge
    from exchange.phoenix_gateway import PhoenixSnapshot

    start = paper.clock_ms()
    now = start
    monkeypatch.setattr(paper, "clock_ms", lambda: now)
    monkeypatch.setattr(paper_hedge, "clock_ms", lambda: now)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: now * 1_000_000)
    )
    async with app_client(database) as (client, factory):
        ticket = await issue(client, BUY)
        assert (await client.post(f"quotes/{ticket['id']}/execute")).status_code == 200
        async with factory() as db:
            await reconcile(db, book(10, [[75, 10]], [[76, 10]]))

    now += 3_600_000
    market = PhoenixSnapshot(
        venue="phoenix", symbol="SOL", timestamp_ms=now, oracle_price_usd=74.5, mark_price_usd=74.6
    )
    async with app_client(database) as (client, factory):

        async def tick():
            async with factory() as db:
                await paper_hedge.remark(db, market)
            async with factory() as db:
                await reconcile(db, book(11, [[74.4, 10]], [[74.6, 10]]))

        await asyncio.gather(tick(), tick())
        async with factory() as db:
            risk = await paper.marked_risk(db, market)
            assert abs(risk["residual_sol"]) < 1e-8
            assert abs(risk["filled_sol"] - 2 * float(ticket["delta"])) > 0.1
        now += 3_600_000
        state = (await client.get("portfolio")).json()
        updated = paper.sol_quote_engine().quote(
            "SOL", 75, 74.5, OptionType.PUT, round_prices=False
        )
        expected = (ticket["hourly_rate"] + updated.funding_rate_hourly) * 2e6
        assert state["positions"][0]["accrued_funding_micro"] == pytest.approx(expected, abs=0.5)


@requires_pg
async def test_outbox_and_ledger_page_after_replay(database, monkeypatch):
    async with app_client(database) as (client, factory):
        ticket = await issue(client, BUY)
        path = f"quotes/{ticket['id']}/execute"
        await client.post(path)
        await client.post(path)
        async with factory() as db:
            await reconcile(db, book(48, [[75, 5]], []))
        feed = (await client.get("events")).json()
        assert [row["kind"] for row in feed["events"]] == ["trade", "hedge_fill"]
        assert (await client.get("events", params={"after": feed["cursor"]})).json()["events"] == []
        page = (await client.get("ledger?limit=1")).json()
        first = page["entries"][0]
        assert first["amount_micro"] == -ticket["ask_micro"] * BUY["quantity"]
        prior = (await client.get("ledger", params={"before": page["next_before"]})).json()
        assert [r["amount_micro"] for r in prior["entries"]] == [paper.CUSTOMER_CAPITAL]
        async with app_client(database, "bob") as (other, _):
            assert (await other.get("events")).json()["events"] == []
            assert (await other.get("ledger")).json()["entries"] == []

        async def shallow(_):
            return book(50, [[75, 0.001], [70, 100]], [])

        monkeypatch.setattr(PhoenixMarketData, "book", shallow)
        assert (await client.post("quotes", json=BUY)).json()[
            "detail"
        ] == "insufficient_hedge_depth"


@requires_pg
async def test_legacy_and_continuous_lots_keep_separate_terms(database, monkeypatch):
    from decimal import Decimal

    from engine.phoenix_pricing import CONTINUOUS, HOURLY
    from exchange.phoenix_gateway import PhoenixSnapshot

    now = paper.clock_ms()
    monkeypatch.setattr(paper, "clock_ms", lambda: now)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: now * 1_000_000)
    )
    async with app_client(database) as (client, factory):
        market = PhoenixSnapshot(
            venue="phoenix", symbol="SOL", timestamp_ms=now, oracle_price_usd=75, mark_price_usd=76
        )
        old = paper.price_ticket("alice", "buy", 75, "put", 2, None, market, HOURLY)
        async with factory.begin() as db:
            await db.execute(quotes.insert().values(**old))
        new = await issue(client, BUY)
        for t in (old, new):
            (await client.post(f"quotes/{t['id']}/execute")).raise_for_status()
        assert new["inputs"]["model"] == CONTINUOUS
        assert float(old["hourly_rate"]) != pytest.approx(new["hourly_rate"])
        now += 1_800_000
        lots = (await client.get("portfolio")).json()["positions"]
        for t in (old, new):
            lot = next(row for row in lots if row["id"] == t["id"])
            assert lot["accrued_funding_micro"] == round(Decimal(str(t["hourly_rate"])) * 1_000_000)
            close = await issue(client, dict(BUY, action="close", position_id=t["id"]))
            assert close["inputs"]["model"] == t["inputs"]["model"]
            sale = await client.post(f"quotes/{close['id']}/execute")
            assert sale.json()["funding_micro"] == lot["accrued_funding_micro"]


@requires_pg
async def test_final_lot_funding_shortfall_is_absorbed_once(database, monkeypatch):
    now = paper.clock_ms()
    monkeypatch.setattr(paper, "clock_ms", lambda: now)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: now * 1_000_000)
    )
    async with app_client(database) as (client, _):
        ticket = await issue(client, BUY)
        monkeypatch.setattr(paper, "CUSTOMER_CAPITAL", ticket["ask_micro"] * BUY["quantity"])
        (await client.post(f"quotes/{ticket['id']}/execute")).raise_for_status()
        now += 24 * 3_600_000
        account = (await client.get("portfolio?marked=true")).json()
        assert account["available_to_buy_micro"] == account["cash_micro"] == 0
        assert (
            account["funding_cash_shortfall_micro"]
            == account["positions"][0]["accrued_funding_micro"]
            > 0
        )
        assert account["valuation"]["equity_micro"] == 0
        shortfall = account["valuation"]["estimated_operator_absorption_micro"]
        assert shortfall > 0
        close = await issue(client, dict(BUY, action="close", position_id=ticket["id"]))
        path = f"quotes/{close['id']}/execute"
        first, retry = await asyncio.gather(client.post(path), client.post(path))
        first.raise_for_status()
        assert first.json() == retry.json()
        assert first.json()["operator_absorbed_micro"] == shortfall
        assert first.json()["realized_pnl_micro"] == -paper.CUSTOMER_CAPITAL
        account = (await client.get("portfolio")).json()
        assert account["cash_micro"] == account["positions"][0]["held"] == 0
        assert len(account["trades"]) == 2


@requires_pg
async def test_funding_depletion_nets_all_lots_under_lock(database, monkeypatch):
    from engine import paper_hedge
    from exchange.phoenix_gateway import PhoenixSnapshot

    now = paper.clock_ms()
    monkeypatch.setattr(paper, "clock_ms", lambda: now)
    monkeypatch.setattr(paper_hedge, "clock_ms", lambda: now)
    monkeypatch.setattr(
        "exchange.phoenix_gateway.time", SimpleNamespace(time_ns=lambda: now * 1_000_000)
    )
    async with app_client(database) as (client, factory):
        tickets = [await issue(client, dict(BUY, strike=k)) for k in (75, 80)]
        capital = sum(t["ask_micro"] * t["quantity"] for t in tickets)
        monkeypatch.setattr(paper, "CUSTOMER_CAPITAL", capital)
        for t in tickets:
            (await client.post(f"quotes/{t['id']}/execute")).raise_for_status()
        now += 7 * 24 * 3_600_000
        partial = await issue(
            client, dict(BUY, action="close", quantity=1, position_id=tickets[0]["id"])
        )
        assert (await client.post(f"quotes/{partial['id']}/execute")).status_code == 409
        before = (await client.get("portfolio?marked=true")).json()
        expected = before["valuation"]["estimated_operator_absorption_micro"]
        assert expected > 0
        assert any(
            m["gross_value_micro"] > lot["accrued_funding_micro"]
            for lot in before["positions"]
            for m in [before["valuation"]["marks"][lot["id"]]]
        )

        async def tick(timestamp):
            market = PhoenixSnapshot(
                venue="phoenix",
                symbol="SOL",
                timestamp_ms=timestamp,
                oracle_price_usd=75,
                mark_price_usd=76,
            )
            async with factory() as db:
                await paper_hedge.remark(db, market)

        await tick(now - 61_000)
        assert len((await client.get("portfolio")).json()["trades"]) == 2
        await asyncio.gather(tick(now), tick(now))
        after = (await client.get("portfolio")).json()
        forced = [
            trade for trade in after["trades"] if trade["close_reason"] == "funding_depletion"
        ]
        assert len(forced) == 2
        assert all(lot["held"] == 0 for lot in after["positions"])
        assert sum(t["operator_absorbed_micro"] for t in forced) == expected
        assert sum(t["realized_pnl_micro"] for t in forced) == -capital
        assert after["cash_micro"] == 0
        assert float(after["operator_risk"]["target_sol"]) == 0
        async with factory() as db:
            assert await paper.balance(db, paper.OPERATOR) == paper.OPERATOR_CAPITAL + capital
        entries = (await client.get("ledger")).json()["entries"]
        assert sum(e["amount_micro"] for e in entries) == 0
        assert (
            sum(e["amount_micro"] for e in entries if e["purpose"] == "operator_funding_relief")
            == expected
        )
