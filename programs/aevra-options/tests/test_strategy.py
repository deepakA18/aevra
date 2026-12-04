"""Exercise an API-prepared strategy against the release program, including a quote race."""

import base64
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from test_escrow import Market

from api.routes import capped
from engine.capped_pricing import Series
from exchange import capped_market
from exchange.capped_options import USDC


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

    rpc = SimpleNamespace(
        get_latest_blockhash=lambda: reply(
            SimpleNamespace(blockhash=vm.latest_blockhash(), last_valid_block_height=150)
        ),
        get_minimum_balance_for_rent_exemption=lambda size: reply(
            vm.minimum_balance_for_rent_exemption(size)
        ),
        simulate_transaction=simulate,
        get_account_info=lambda key: reply(vm.get_account(key)),
    )
    desk = SimpleNamespace(
        client=market.c,
        rpc=rpc,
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
