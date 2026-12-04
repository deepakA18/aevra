"""Exercise isolated maker inventory with real token CPIs and the compiled SBF."""

import pytest
from solders.account import Account
from solders.keypair import Keypair
from solders.system_program import TransferParams, transfer
from spl.token.constants import MULTISIG_LEN, TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import (
    InitializeMintParams,
    InitializeMultisigParams,
    MintToParams,
    initialize_mint,
    initialize_multisig,
    mint_to,
)
from spl.token.instructions import (
    create_idempotent_associated_token_account as ensure_ata,
)
from spl.token.instructions import (
    get_associated_token_address as ata,
)
from test_escrow import Market

from exchange import usda_faucet as faucet
from exchange.capped_options import POSITION_SPACE, SERIES_SPACE, USDC, CappedOptions
from exchange.covered_options import CoveredSeries, Inventory, PropClient


@pytest.mark.parametrize(
    "symbol,call,decimals",
    [("SOL", True, 9), ("BTC", True, 8), ("BTC", False, 6), ("SOL", False, 6)],
)
def test_full_inventory_cycle(symbol, call, decimals, monkeypatch):
    m = Market()
    payer, maker, buyer, feed = [k.pubkey() for k in (m.payer, m.maker, m.buyer, m.publisher)]
    mint = m.c.mint
    unit = 10**decimals
    if call and symbol == "SOL":
        mint = WRAPPED_SOL_MINT
        m.vm.set_account(
            mint, Account(10**9, bytes(44) + bytes([9, 1]) + bytes(36), TOKEN_PROGRAM_ID)
        )
        m.vm.airdrop(maker, 16 * unit)
        m.vm.airdrop(buyer, 2 * unit)
    elif call:
        mint_key, auth = Keypair(), Keypair()
        mint = mint_key.pubkey()
        client = CappedOptions(m.program, m.c.vault, mint)
        m.send(
            [
                m.allocate(auth, MULTISIG_LEN, TOKEN_PROGRAM_ID),
                initialize_multisig(
                    InitializeMultisigParams(
                        TOKEN_PROGRAM_ID, auth.pubkey(), 1, [maker, faucet.faucet_signer(client)]
                    )
                ),
                m.allocate(mint_key, 82, TOKEN_PROGRAM_ID),
                initialize_mint(
                    InitializeMintParams(decimals, TOKEN_PROGRAM_ID, mint, auth.pubkey(), None)
                ),
            ],
            auth,
            mint_key,
        )
        m.send(
            [
                ensure_ata(payer, maker, mint),
                mint_to(
                    MintToParams(
                        TOKEN_PROGRAM_ID, mint, ata(maker, mint), auth.pubkey(), 10 * unit, [maker]
                    )
                ),
            ],
            m.maker,
        )
        m.send(
            [
                transfer(
                    TransferParams(
                        from_pubkey=payer,
                        to_pubkey=faucet.quota_address(client),
                        lamports=m.vm.minimum_balance_for_rent_exemption(80),
                    )
                ),
                faucet.configure(client, auth.pubkey(), maker, payer, unit, unit),
            ],
            m.maker,
        )
        m.send(
            faucet.claim_instructions(
                client,
                buyer,
                auth.pubkey(),
                None,
                m.vm.minimum_balance_for_rent_exemption(8),
                legacy=False,
            ),
            m.buyer,
        )
    c = PropClient(m.program, m.c.vault, mint, symbol, call, decimals, feed)

    def state():
        return Inventory.decode(c, m.vm.get_account(c.vault).data)

    m.send(
        [
            transfer(
                TransferParams(
                    from_pubkey=payer,
                    to_pubkey=c.vault,
                    lamports=m.vm.minimum_balance_for_rent_exemption(176),
                )
            ),
            c.initialize_inventory(maker, payer),
            ensure_ata(payer, c.custody(c.vault)[0], mint),
        ],
        m.maker,
    )
    strike = 100 * USDC
    reserve = unit if call else strike
    cash = 10 * reserve
    m.send([*c.fund_wallet(maker, cash), c.move_capital(maker, cash)], m.maker)
    assert state().free == cash
    series = Keypair()
    key = series.pubkey()
    m.send([m.allocate(series, SERIES_SPACE), c.list_strike(key, maker, strike)], series, m.maker)
    mark, ask = reserve // 20, reserve // 10
    m.send([c.observe(key, feed, strike, mark, 1000)], m.publisher)
    m.send([c.quote(key, maker, ask, 12, 1060)], m.maker)

    def open_ix(position, qty):
        return [
            *c.fund_wallet(buyer, ask * qty, m.tokens(ata(buyer, mint))),
            m.allocate(position, POSITION_SPACE),
            ensure_ata(payer, c.custody(position.pubkey())[0], mint),
            c.open(key, position.pubkey(), buyer, 1, qty),
        ]

    if call and symbol == "SOL":
        m.send(c.fund_wallet(buyer, ask * 9), m.buyer)
    probe = Keypair()
    m.send(open_ix(probe, 10), probe, m.buyer, fail=True, error=6005)
    positions = [Keypair() for _ in range(8)]
    for position in positions:
        m.send(open_ix(position, 1), position, m.buyer)
        assert m.tokens(c.custody(position.pubkey())[1]) == reserve
    assert state().live == 8
    m.send(open_ix(probe, 1), probe, m.buyer, fail=True, error=6004)
    m.time(1060)
    spot = strike * 100 if call else strike // 100
    intrinsic = (spot - strike) * unit // spot if call else strike - spot
    m.send([c.observe(key, feed, spot, intrinsic, 1060)], m.publisher)
    s = CoveredSeries.read(c, key, m.vm.get_account(key).data)
    assert s.intrinsic() == intrinsic
    net = intrinsic - mark * 60 // 86400
    for position in positions:
        previous = state()
        before = m.tokens(ata(buyer, mint))
        m.send([c.close(key, position.pubkey(), buyer, net)], m.buyer)
        assert m.tokens(ata(buyer, mint)) == before + net
        assert state().free == previous.free + reserve - net
    assert state().live == state().locked == 0
    assert state().free == m.tokens(c.custody(c.vault)[1])

    # Exercise both independent services against the deployed instruction layouts.
    from types import SimpleNamespace

    from engine import covered_workers
    from exchange.covered_market import PoolView

    clock = 1200

    def views(*_):
        series = CoveredSeries.read(c, key, m.vm.get_account(key).data)
        return [PoolView(c, state(), clock, {series.address: series})]

    monkeypatch.setattr(covered_workers, "read_pools", views)
    monkeypatch.setattr(covered_workers, "phoenix", lambda symbol, mark: (strike, clock))

    def submit(rpc, fee_payer, authority, instructions):
        if instructions:
            m.send(instructions, authority)

    monkeypatch.setattr(covered_workers, "send_batches", submit)
    desk = SimpleNamespace(rpc=None)
    m.time(clock)
    assert not covered_workers.post_quotes(desk, [], m.payer, m.maker)
    covered_workers.publish_marks(
        desk, symbol, [], m.payer, m.publisher, covered_workers.pricing_exponent(0.8)
    )
    assert covered_workers.post_quotes(desk, [], m.payer, m.maker)
    quote = views()[0].series[str(key)]
    position = Keypair()
    m.send(
        [
            *c.fund_wallet(buyer, quote.ask, m.tokens(ata(buyer, mint))),
            m.allocate(position, POSITION_SPACE),
            ensure_ata(payer, c.custody(position.pubkey())[0], mint),
            c.open(key, position.pubkey(), buyer, quote.revision, 1),
        ],
        position,
        m.buyer,
    )
    clock += 65
    m.time(clock)
    covered_workers.publish_marks(
        desk, symbol, [], m.payer, m.publisher, covered_workers.pricing_exponent(0.8)
    )
    settlement = views()[0].series[str(key)]
    assert settlement.expiry < clock and settlement.revision == quote.revision
    m.send([c.close(key, position.pubkey(), buyer, 0)], m.buyer)
    assert state().locked == 0 and state().free == m.tokens(c.custody(c.vault)[1])
