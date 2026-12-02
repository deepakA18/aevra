"""Execute the release SBF and classic SPL Token programs inside LiteSVM."""

import struct
from pathlib import Path

import pytest
from solders.clock import Clock
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, create_account
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from spl.token.constants import TOKEN_PROGRAM_ID
from spl.token.instructions import (
    InitializeMintParams,
    MintToParams,
    create_associated_token_account,
    initialize_mint,
    mint_to,
)
from spl.token.instructions import (
    get_associated_token_address as ata,
)

from exchange.capped_options import (
    POSITION_SPACE,
    SERIES_SPACE,
    USDC,
    VAULT_SPACE,
    CappedOptions,
    quote_capacity,
)


class Market:
    def __init__(self):
        self.vm = LiteSVM()
        self.program = Pubkey.new_unique()
        self.vm.add_program_from_file(
            self.program, Path(__file__).resolve().parents[1] / "target/deploy/aevra_options.so"
        )
        self.payer, self.maker, self.publisher, self.buyer = (Keypair() for _ in range(4))
        self.vm.airdrop(self.payer.pubkey(), 10**10)
        self.time(1000)
        mint, vault = Keypair(), Keypair()
        self.c = CappedOptions(self.program, vault.pubkey(), mint.pubkey())
        self.send(
            [
                self.allocate(mint, 82, TOKEN_PROGRAM_ID),
                initialize_mint(
                    InitializeMintParams(
                        6, TOKEN_PROGRAM_ID, self.c.mint, self.payer.pubkey(), None
                    )
                ),
            ],
            mint,
        )
        for owner in [self.maker.pubkey(), self.buyer.pubkey(), self.c.custody(self.c.vault)[0]]:
            self.send([self.make_ata(owner)])
        for signer in [self.maker, self.buyer]:
            self.send(
                [
                    mint_to(
                        MintToParams(
                            TOKEN_PROGRAM_ID,
                            self.c.mint,
                            self.wallet(signer),
                            self.payer.pubkey(),
                            2000 * USDC,
                            [],
                        )
                    )
                ]
            )
        self.send(
            [
                self.allocate(vault, VAULT_SPACE),
                self.c.initialize(self.maker.pubkey(), self.publisher.pubkey()),
            ],
            vault,
            self.maker,
        )
        self.send([self.c.move_capital(self.maker.pubkey(), 200 * USDC)], self.maker)

    def time(self, seconds):
        self.vm.set_clock(Clock(seconds, 0, 0, 0, seconds))

    def allocate(self, signer, space, owner=None):
        return create_account(
            CreateAccountParams(
                from_pubkey=self.payer.pubkey(),
                to_pubkey=signer.pubkey(),
                lamports=self.vm.minimum_balance_for_rent_exemption(space),
                space=space,
                owner=owner or self.program,
            )
        )

    def wallet(self, signer):
        return ata(signer.pubkey(), self.c.mint)

    def make_ata(self, owner):
        return create_associated_token_account(self.payer.pubkey(), owner, self.c.mint)

    def send(self, ixs, *signers, fail=False):
        self.vm.expire_blockhash()
        tx = Transaction.new_signed_with_payer(
            ixs, self.payer.pubkey(), [self.payer, *signers], self.vm.latest_blockhash()
        )
        result = self.vm.send_transaction(tx)
        assert isinstance(result, FailedTransactionMetadata) == fail, str(result)

    def tokens(self, key):
        account = self.vm.get_account(key)
        return struct.unpack_from("<Q", account.data, 64)[0] if account else 0

    def balances(self):
        return struct.unpack_from("<QQ", self.vm.get_account(self.c.vault).data, 104)

    def series(self, *, put=False, symbol="SOL"):
        account = Keypair()
        self.send(
            [
                self.allocate(account, SERIES_SPACE),
                self.c.create_series(
                    account.pubkey(), self.maker.pubkey(), symbol, 150 * USDC, put=put
                ),
            ],
            account,
            self.maker,
        )
        return account.pubkey()

    def observe(self, s, spot, mark, t=1000, fail=False):
        self.time(t)
        self.send(
            [self.c.observe(s, self.publisher.pubkey(), spot * USDC, mark * USDC, t)],
            self.publisher,
            fail=fail,
        )

    def quote(self, s, premium=12, size=3, expiry=1200):
        self.send([self.c.quote(s, self.maker.pubkey(), premium * USDC, size, expiry)], self.maker)

    def open(self, s, qty=1, rev=1, fail=False):
        pos = Keypair()
        authority, escrow = self.c.custody(pos.pubkey())
        self.send(
            [
                self.allocate(pos, POSITION_SPACE),
                self.make_ata(authority),
                self.c.open(s, pos.pubkey(), self.buyer.pubkey(), rev, qty),
            ],
            pos,
            self.buyer,
            fail=fail,
        )
        if fail:
            assert self.vm.get_account(pos.pubkey()) is None and self.vm.get_account(escrow) is None
        return pos.pubkey(), escrow


@pytest.fixture
def market():
    return Market()


def test_ceiling_pays_from_segregated_cash_even_after_publisher_stops(market):
    m = market
    s = m.series()
    m.observe(s, 150, 12)
    m.quote(s)
    p, escrow = m.open(s)
    assert m.tokens(escrow) == 150 * USDC
    assert m.balances() == (62 * USDC, 138 * USDC)
    m.send([m.c.move_capital(m.maker.pubkey(), 62 * USDC + 1, withdraw=True)], m.maker, fail=True)
    m.open(s, fail=True)
    other = m.series(put=True, symbol="BTC")
    m.observe(other, 150, 12)
    m.quote(other)
    m.open(other, fail=True)
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)], fail=True)
    m.send([m.c.close(other, p, m.buyer.pubkey())], m.buyer, fail=True)
    m.observe(s, 10000, 150, 1060)
    assert m.tokens(escrow) == 150 * USDC
    from engine.capped_pricing import Position, Series

    position = Position.decode(p, m.vm.get_account(p).data)
    series = Series.decode(s, m.vm.get_account(s).data, m.c.vault)
    projected_net, projected_fee = series.proceeds(position.quantity, position.entry_index, 9000)
    m.time(9000)
    m.open(s, fail=True)
    m.send([m.c.close(s, p, m.maker.pubkey(), keeper=True)], fail=True)
    before = m.tokens(m.wallet(m.buyer))
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)])
    funding = 12 * USDC * 60 // 86400
    assert m.tokens(m.wallet(m.buyer)) - before == 150 * USDC - funding
    assert (projected_net, projected_fee) == (m.tokens(m.wallet(m.buyer)) - before, funding)
    assert m.balances() == (62 * USDC + funding, 0)
    assert m.vm.get_account(p) is None and m.vm.get_account(escrow) is None
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)], fail=True)


def test_put_revisions_expiry_and_zero_spot(market):
    m = market
    s = m.series(put=True)
    m.observe(s, 150, 0)
    m.quote(s)
    m.quote(s, premium=10)
    m.open(s, rev=1, fail=True)
    m.open(s, qty=2, rev=2, fail=True)
    p, escrow = m.open(s, rev=2)
    assert m.tokens(escrow) == 150 * USDC and m.balances() == (60 * USDC, 140 * USDC)
    m.time(1100)
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer, fail=True)
    m.observe(s, 0, 150, 1101)
    m.send([m.c.close(s, p, m.buyer.pubkey(), 150 * USDC + 1)], m.buyer, fail=True)
    m.send([m.c.close(s, p, m.buyer.pubkey(), 150 * USDC)], m.buyer)
    assert m.balances() == (60 * USDC, 0)


def test_zero_lock_and_invalid_quote(market):
    m = market
    s = m.series()
    m.observe(s, 150, 0)
    m.send([m.c.quote(s, m.maker.pubkey(), 151 * USDC, 1, 1200)], m.maker, fail=True)
    m.quote(s, premium=150, size=2)
    p, escrow = m.open(s, qty=2)
    assert m.tokens(escrow) == 300 * USDC and m.balances() == (200 * USDC, 0)
    m.open(s, fail=True)
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer)
    assert m.balances() == (500 * USDC, 0)
    assert quote_capacity(150, 300, 150, 0, 3) == 3
    assert quote_capacity(150, 300, 12, 275, 3) == 1


def test_open_rechecks_cash_after_quote_and_rejects_atomically(market):
    m = market
    s = m.series()
    m.observe(s, 150, 12)
    m.quote(s, size=1)
    m.send([m.c.move_capital(m.maker.pubkey(), 62 * USDC + 1, withdraw=True)], m.maker)
    before = m.tokens(m.wallet(m.buyer))
    m.open(s, fail=True)
    assert m.balances() == (138 * USDC - 1, 0) and m.tokens(m.wallet(m.buyer)) == before
    m.send([m.c.move_capital(m.maker.pubkey(), 1)], m.maker)
    _, escrow = m.open(s)
    assert m.tokens(escrow) == 150 * USDC and m.balances() == (0, 138 * USDC)


def test_observation_authority_expiry_and_funding_limited_to_proceeds(market):
    m = market
    s = m.series(put=True)
    m.send([m.c.observe(s, m.maker.pubkey(), 150 * USDC, 150 * USDC, 1000)], m.maker, fail=True)
    m.observe(s, 150, 150)
    m.observe(s, 150, 150, fail=True)
    m.quote(s, expiry=1000)
    m.time(1001)
    m.open(s, fail=True)
    m.quote(s)
    p, escrow = m.open(s, rev=2)
    m.observe(s, 150, 0, 1100)
    assert m.tokens(escrow) == 150 * USDC
    before = m.tokens(m.wallet(m.buyer))
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer)
    assert m.tokens(m.wallet(m.buyer)) == before and m.balances() == (212 * USDC, 0)


def test_mint_binding_and_exact_ceiling(market):
    m = market
    s = m.series()
    m.observe(s, 150, 12)
    m.quote(s)
    p, escrow = m.open(s)
    other_mint = CappedOptions(m.program, m.c.vault, Pubkey.new_unique())
    m.send([other_mint.close(s, p, m.buyer.pubkey())], m.buyer, fail=True)
    assert m.tokens(escrow) == 150 * USDC
    m.observe(s, 300, 150, 1001)
    m.observe(s, 299, 149, 1002, fail=True)
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)])
    assert m.vm.get_account(p) is None


def test_keeper_recovers_touched_call_after_feed_stops(market, monkeypatch):
    from types import SimpleNamespace

    from engine import capped_maker
    from engine.capped_pricing import Position, Series

    m = market
    s = m.series()
    m.observe(s, 150, 12)
    m.quote(s)
    p, escrow = m.open(s)
    m.observe(s, 300, 150, 1010)
    m.time(2010)
    row = Series.decode(s, m.vm.get_account(s).data, m.c.vault)
    position = Position.decode(p, m.vm.get_account(p).data)

    def send_in_vm(rpc, payer, instructions):
        m.send(instructions)
        return "settled"

    monkeypatch.setattr(capped_maker, "send", send_in_vm)
    view = SimpleNamespace(rpc=m.vm, client=m.c)
    assert list(capped_maker.settle_touched(view, m.payer, [row], [position])) == ["settled"]
    assert m.vm.get_account(escrow) is None and m.vm.get_account(p) is None
