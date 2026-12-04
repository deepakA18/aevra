"""Exercise an API-prepared strategy against the release program, including a quote race."""

import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from test_escrow import Market

from api.routes import capped
from engine import rfq_service
from engine.capped_pricing import Series
from exchange import capped_market
from exchange.capped_options import SERIES_SPACE, USDC
from exchange.covered_options import PropClient


def vm_rpc(market):
    vm = market.vm

    def reply(value):
        return SimpleNamespace(value=value)

    def simulate(tx, **kwargs):
        # LiteSVM requires the wallet signature even for simulation.
        copy = Transaction.from_bytes(bytes(tx))
        copy.partial_sign([market.buyer], tx.message.recent_blockhash)
        result = vm.simulate_transaction(copy)
        return reply(
            SimpleNamespace(
                err=result.err() if isinstance(result, FailedTransactionMetadata) else None
            )
        )

    return SimpleNamespace(
        get_latest_blockhash=lambda: reply(
            SimpleNamespace(blockhash=vm.latest_blockhash(), last_valid_block_height=150)
        ),
        get_minimum_balance_for_rent_exemption=lambda size: reply(
            vm.minimum_balance_for_rent_exemption(size)
        ),
        simulate_transaction=simulate,
        get_multiple_accounts=lambda keys: reply([vm.get_account(key) for key in keys]),
        get_account_info=lambda key: reply(vm.get_account(key)),
    )


def test_strategy_fills_or_rolls_back_every_leg(monkeypatch):
    market = Market()
    vm = market.vm
    buyer = market.buyer.pubkey()
    call = market.series(symbol="BTC")
    put = market.series(symbol="BTC", put=True)
    for key in (call, put):
        market.observe(key, 150, 10)
        market.quote(key)
    market.send([market.c.move_capital(market.maker.pubkey(), 1000 * USDC)], market.maker)

    desk = SimpleNamespace(
        client=market.c,
        rpc=vm_rpc(market),
        config={},
        snapshot=lambda: (
            1000,
            *market.balances(),
            [Series.decode(k, vm.get_account(k).data, market.c.vault) for k in (call, put)],
        ),
    )
    monkeypatch.setattr(capped, "market", lambda: desk)
    monkeypatch.setattr(capped, "PROGRAM", market.program)
    monkeypatch.setattr(capped_market, "PROGRAM", market.program)
    legs = [capped.TradeLeg(series=str(k), revision=1) for k in (call, put)]

    def prepare():
        result = capped.prepare_strategy(capped.StrategyTicket(wallet=str(buyer), legs=legs))
        tx = Transaction.from_bytes(base64.b64decode(result["transaction"]))
        tx.partial_sign([market.buyer], tx.message.recent_blockhash)
        tx.verify()
        return tx, [Pubkey.from_string(p) for p in result["positions"]]

    tx, positions = prepare()
    cash = market.tokens(market.wallet(market.buyer))
    vault = market.balances()
    market.quote(put, premium=14)
    assert isinstance(vm.send_transaction(tx), FailedTransactionMetadata)
    assert all(vm.get_account(p) is None for p in positions)
    assert market.balances() == vault
    assert market.tokens(market.wallet(market.buyer)) == cash

    with pytest.raises(HTTPException, match="Quote expired"):
        prepare()
    legs[1] = legs[1].model_copy(update={"revision": 2})
    tx, positions = prepare()
    assert not isinstance(vm.send_transaction(tx), FailedTransactionMetadata)
    assert all(vm.get_account(p) for p in positions)
    assert market.tokens(market.wallet(market.buyer)) == cash - 26 * USDC

    roll = [
        legs[0].model_copy(update={"position": str(positions[0]), "minimum_net": 10 * USDC}),
        legs[1],
    ]
    capped.prepare_strategy(capped.StrategyTicket(wallet=str(buyer), legs=roll))
    with pytest.raises(HTTPException, match="Combine quantities"):
        capped.prepare_strategy(capped.StrategyTicket(wallet=str(buyer), legs=[legs[0], legs[0]]))

    for leg, pos in zip(legs, positions, strict=True):
        leg.position = str(pos)
        leg.minimum_net = 10 * USDC
    tx, _ = prepare()
    assert not isinstance(vm.send_transaction(tx), FailedTransactionMetadata)
    assert all(vm.get_account(p) is None for p in positions)
    assert market.tokens(market.wallet(market.buyer)) == cash - 6 * USDC


def test_on_demand_maker_signs_exact_strategy(monkeypatch):
    market = Market()
    vm = market.vm
    maker, buyer, payer, feed = (
        k.pubkey() for k in (market.maker, market.buyer, market.payer, market.publisher)
    )
    client = PropClient(market.program, market.c.vault, market.c.mint, "BTC", False, 6, feed)
    market.send(
        [
            transfer(
                TransferParams(
                    from_pubkey=payer,
                    to_pubkey=client.vault,
                    lamports=vm.minimum_balance_for_rent_exemption(176),
                )
            ),
            client.initialize_inventory(maker, payer),
            ensure_ata(payer, client.custody(client.vault)[0], client.mint),
        ],
        market.maker,
    )
    market.send([client.move_capital(maker, 1000 * USDC)], market.maker)
    series = []
    for strike in (100, 105):
        pair = Keypair()
        key = pair.pubkey()
        series.append(str(key))
        market.send(
            [market.allocate(pair, SERIES_SPACE), client.list_strike(key, maker, strike * USDC)],
            pair,
            market.maker,
        )
        market.send([client.observe(key, feed, 100 * USDC, 6 * USDC, 1000)], market.publisher)

    spec = dict(
        mint=str(client.mint),
        market="BTC",
        side="put",
        decimals=6,
        feed=str(feed),
        vault=str(client.vault),
        series=series,
    )
    desk = SimpleNamespace(
        client=market.c, rpc=vm_rpc(market), config={"prop_pools": {"BTC:put": spec}}
    )
    monkeypatch.setattr(capped, "market", lambda: desk)
    monkeypatch.setattr(capped, "PROGRAM", market.program)
    monkeypatch.setattr(capped_market, "PROGRAM", market.program)

    def view():
        return capped.read_pool(desk, "BTC:put")

    pool = view()
    legs = []
    for s in pool.series.values():
        assert s.revision == 0 and pool.capacity(s) == 0
        row = capped.covered.market_row(pool, s, rfq=True)
        assert row["rfq"] and row["capacity"] >= 1
        legs.append(
            capped.TradeLeg(
                series=s.address, revision=row["revision"], max_unit_premium=row["native_ask"]
            )
        )

    # Route the public prepare endpoint to the private ASGI service in process.
    # The database fixture controls calibration independently of VM mark freshness.
    calibrated = set()

    async def scalars(query, params):
        assert params["markets"] == ["BTC"]
        return calibrated

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(scalars=scalars)

    monkeypatch.setattr(rfq_service, "get_session_factory", lambda: session)
    monkeypatch.setattr(rfq_service, "market", lambda: desk)
    monkeypatch.setattr(rfq_service.app.state, "maker", market.maker, raising=False)
    private = TestClient(rfq_service.app)
    monkeypatch.setattr(
        capped.httpx, "post", lambda url, json, timeout: private.post("/prepare", json=json)
    )
    monkeypatch.setenv("AEVRA_RFQ_URL", "http://private-maker")

    def prepare():
        packet = capped.prepare_strategy(capped.StrategyTicket(wallet=str(buyer), legs=legs))
        positions = packet["positions"]
        tx = Transaction.from_bytes(base64.b64decode(packet["transaction"]))
        assert tx.verify_with_results() == [False] + [True] * (len(tx.signatures) - 1)
        tx.partial_sign([market.buyer], tx.message.recent_blockhash)
        tx.verify()
        return tx, [Pubkey.from_string(p) for p in positions]

    with pytest.raises(HTTPException, match="calibration is stale"):
        prepare()
    calibrated.add("BTC")
    bad_price = legs[0].model_copy(update={"max_unit_premium": 1})
    with pytest.raises(HTTPException, match="Premium changed"):
        capped.prepare_trades(str(buyer), [bad_price], rfq_maker=market.maker)
    with pytest.raises(HTTPException, match="Maker authority"):
        capped.prepare_trades(str(maker), legs, rfq_maker=market.maker)

    winning, opened = prepare()
    competing, discarded = prepare()
    assert view().state.live == 0
    assert not isinstance(vm.send_transaction(winning), FailedTransactionMetadata)
    assert isinstance(vm.send_transaction(competing), FailedTransactionMetadata)
    assert all(vm.get_account(k) for k in opened)
    assert all(vm.get_account(k) is None for k in discarded)
    assert all(s.remaining == 0 and s.revision == 1 for s in view().series.values())
    assert view().state.live == 2
    closing = [
        leg.model_copy(update={"position": str(p), "minimum_net": 0, "max_unit_premium": None})
        for leg, p in zip(legs, opened, strict=True)
    ]
    packet, _ = capped.prepare_order(str(buyer), closing)
    tx = Transaction.from_bytes(base64.b64decode(packet["transaction"]))
    assert len(tx.signatures) == 1
    tx.partial_sign([market.buyer], tx.message.recent_blockhash)
    assert not isinstance(vm.send_transaction(tx), FailedTransactionMetadata)
    assert view().state.live == 0
    market.time(1061)
    with pytest.raises(HTTPException, match="Fresh mark"):
        prepare()
