"""Execute the release SBF and classic SPL Token programs inside LiteSVM."""

import os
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
            self.program,
            Path(os.environ["AEVRA_TEST_SBF"])
            if "AEVRA_TEST_SBF" in os.environ
            else Path(__file__).resolve().parents[1] / "target/deploy/aevra_options.so",
        )
        self.payer, self.maker, self.publisher, self.buyer = (Keypair() for _ in range(4))
        self.vm.airdrop(self.payer.pubkey(), 10**10)
        self.vm.airdrop(self.buyer.pubkey(), 10**9)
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

    def allocate(self, signer, space, owner=None, funder=None):
        return create_account(
            CreateAccountParams(
                from_pubkey=(funder or self.payer).pubkey(),
                to_pubkey=signer.pubkey(),
                lamports=self.vm.minimum_balance_for_rent_exemption(space),
                space=space,
                owner=owner or self.program,
            )
        )

    def wallet(self, signer):
        return ata(signer.pubkey(), self.c.mint)

    def make_ata(self, owner, funder=None):
        return create_associated_token_account((funder or self.payer).pubkey(), owner, self.c.mint)

    def send(self, ixs, *signers, fail=False, error=None):
        self.vm.expire_blockhash()
        tx = Transaction.new_signed_with_payer(
            ixs, self.payer.pubkey(), [self.payer, *signers], self.vm.latest_blockhash()
        )
        result = self.vm.send_transaction(tx)
        assert isinstance(result, FailedTransactionMetadata) == fail, str(result)
        if error is not None:
            assert result.err().err.code == error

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

    def open(self, s, qty=1, rev=1, fail=False, error=None):
        pos = Keypair()
        authority, escrow = self.c.custody(pos.pubkey())
        self.send(
            [
                self.allocate(pos, POSITION_SPACE, funder=self.buyer),
                self.make_ata(authority, self.buyer),
                self.c.open(s, pos.pubkey(), self.buyer.pubkey(), rev, qty),
            ],
            pos,
            self.buyer,
            fail=fail,
            error=error,
        )
        if fail:
            assert self.vm.get_account(pos.pubkey()) is None and self.vm.get_account(escrow) is None
        return pos.pubkey(), escrow


@pytest.fixture
def market():
    return Market()


def test_inventory_moves_entry_quotes_without_changing_mark_or_using_hedges(market, monkeypatch):
    from types import SimpleNamespace

    import httpx

    from engine import capped_maker
    from engine.capped_pricing import HOUR_MS, Position, Series, bounded_mark

    m = market
    now = 100 * 3600
    m.time(now)
    m.send([m.c.move_capital(m.maker.pubkey(), 1000 * USDC)], m.maker)
    call, put, other = m.series(), m.series(put=True), m.series(symbol="ETH")
    positions = []

    def series(key):
        return Series.decode(key, m.vm.get_account(key).data, m.c.vault)

    desk = SimpleNamespace(
        client=m.c,
        rpc=m.vm,
        snapshot=lambda: (now, *m.balances(), [series(key) for key in (call, put, other)]),
        positions=lambda: [Position.decode(key, m.vm.get_account(key).data) for key in positions],
    )
    monkeypatch.setattr(capped_maker, "phoenix", lambda symbol: (150 * USDC, now))
    candles = [{"time": h * HOUR_MS, "markClose": 150} for h in range(27, 100)]
    monkeypatch.setattr(
        capped_maker.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(200, json=candles, request=httpx.Request("GET", url)),
    )
    monkeypatch.setattr(
        capped_maker, "send", lambda rpc, payer, ixs, *signers: m.send(ixs, *signers)
    )
    cache = {}

    def tick():
        return capped_maker.tick(desk, m.payer, m.maker, m.publisher, cache, ["SOL", "ETH"])

    assert set(tick()) == {"SOL", "ETH"}
    initial_call, initial_put, initial_other = map(series, (call, put, other))
    for row in (initial_call, initial_put, initial_other):
        expected, _ = bounded_mark(
            row.spot, row.strike, row.cap, 0.40 if row.symbol == "SOL" else 0.35
        )
        assert row.mark == expected
        assert row.index(now + 10) - row.index(now) == 10 * (expected - row.intrinsic())
    position, escrow = m.open(call)
    positions.append(position)
    assert set(tick()) == {"SOL"}  # Same oracle fixing. Only the maker signs the revised quotes.
    assert series(call).ask > initial_call.ask
    assert initial_put.mark <= series(put).ask < initial_put.ask
    assert series(put).remaining == 1
    assert series(other) == initial_other
    assert (series(call).mark, series(put).mark) == (initial_call.mark, initial_put.mark)
    assert m.tokens(escrow) == 150 * USDC
    cash = m.tokens(m.wallet(m.buyer))
    m.send([m.c.close(call, position, m.buyer.pubkey())], m.buyer)
    assert m.tokens(m.wallet(m.buyer)) == cash + initial_call.mark
    positions.clear()
    assert set(tick()) == {"SOL"}
    assert (series(call).ask, series(put).ask) == (initial_call.ask, initial_put.ask)


def test_ceiling_pays_from_segregated_cash_even_after_publisher_stops(market):
    m = market
    s = m.series()
    m.observe(s, 150, 11)
    m.quote(s)
    p, escrow = m.open(s)
    assert m.tokens(escrow) == 150 * USDC
    assert m.balances() == (62 * USDC, 138 * USDC)
    m.send([m.c.move_capital(m.maker.pubkey(), 62 * USDC + 1, withdraw=True)], m.maker, fail=True)
    m.open(s, fail=True)
    other = m.series(put=True, symbol="BTC")
    m.observe(other, 150, 11)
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
    buyer_lamports = m.vm.get_balance(m.buyer.pubkey())
    rent = m.vm.get_balance(p) + m.vm.get_balance(escrow)
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)])
    assert m.vm.get_balance(m.buyer.pubkey()) == buyer_lamports + rent
    funding = 11 * USDC * 60 // 86400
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
    m.observe(s, 150, 11)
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
    m.observe(s, 150, 11)
    m.observe(s, 150, 11, fail=True)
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
    m.observe(s, 150, 11)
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
    m.observe(s, 150, 11)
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


def test_source_clock_quote_deadline_and_recovery(market):
    from engine.capped_pricing import Series

    m = market
    s = m.series()
    m.observe(s, 150, 10)
    m.quote(s, expiry=1700)

    def read():
        return Series.decode(s, m.vm.get_account(s).data, m.c.vault)

    original = read()
    assert original.expiry == 1060
    assert original.capacity(999, 200 * USDC) == 0
    m.time(1060)
    p, escrow = m.open(s)
    # At +61 a delayed update and an update ahead of devnet Clock both fail closed.
    m.time(1061)
    for source in (1000, 1062):
        m.send(
            [m.c.observe(s, m.publisher.pubkey(), 150 * USDC, 10 * USDC, source)],
            m.publisher,
            fail=True,
            error=6000,
        )
    m.open(s, fail=True, error=6000)
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer, fail=True, error=6000)
    assert m.tokens(escrow) == 150 * USDC
    # Freshness returns for closing. New data cannot extend the old standing quote.
    m.observe(s, 150, 10, 1661)
    assert read().expiry == original.expiry and read().accrued == 10 * USDC * 60
    m.open(s, fail=True, error=6001)
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer)
    m.quote(s, expiry=1721)
    m.open(s, rev=2)


@pytest.mark.parametrize("spot,mark", [(150, 12), (164, 9)])
def test_entry_floor_tracks_current_close_value(market, spot, mark):
    from engine.capped_pricing import Series

    m = market
    s = m.series()
    m.observe(s, 150, 10)
    m.quote(s)
    m.observe(s, spot, mark, 1001)
    row = Series.decode(s, m.vm.get_account(s).data, m.c.vault)
    assert row.capacity(1001, 200 * USDC) == 0
    m.open(s, fail=True, error=6002)
    gross = max(row.mark, row.intrinsic())
    m.send([m.c.quote(s, m.maker.pubkey(), gross, 1, 1061)], m.maker, fail=True, error=6002)
    m.send([m.c.quote(s, m.maker.pubkey(), gross + 1, 1, 1061)], m.maker)
    before = m.tokens(m.wallet(m.buyer))
    p, _ = m.open(s, rev=2)
    m.send([m.c.close(s, p, m.buyer.pubkey())], m.buyer)
    assert m.tokens(m.wallet(m.buyer)) == before - 1


def test_put_redemption_near_zero_remains_owner_initiated(market):
    m = market
    s = m.series(put=True)
    m.observe(s, 150, 0)
    m.quote(s)
    p, escrow = m.open(s)
    # One micro-USDC is a positive oracle price, even though the low price rounds
    # to zero when displayed in cents.
    gross = 150 * USDC - 1
    m.time(1010)
    m.send([m.c.observe(s, m.publisher.pubkey(), 1, gross, 1010)], m.publisher)
    m.send([m.c.close(s, p, m.buyer.pubkey(), keeper=True)], fail=True)
    before = m.tokens(m.wallet(m.buyer))
    m.send([m.c.close(s, p, m.buyer.pubkey(), gross)], m.buyer)
    assert m.tokens(m.wallet(m.buyer)) - before == gross
    assert m.vm.get_account(escrow) is None


def test_five_days_funding_escrow_and_zero_net(market):
    from engine.capped_pricing import Position, Series

    m = market
    s = m.series()
    m.send([m.c.move_capital(m.maker.pubkey(), 200 * USDC)], m.maker)
    m.observe(s, 150, 6)
    m.quote(s, premium=7, size=2)
    p1, escrow1 = m.open(s)
    p2, escrow2 = m.open(s)
    # Valid 60-second observations across five whole 24-hour funding periods.
    for minute in range(1, 5 * 1440 + 1):
        m.observe(s, 150, 6, 1000 + minute * 60)
        if minute % 1440 == 0:
            assert m.balances() == (114 * USDC, 286 * USDC)
            assert m.tokens(escrow1) == m.tokens(escrow2) == 150 * USDC
    end = 1000 + 5 * 86400
    row = Series.decode(s, m.vm.get_account(s).data, m.c.vault)
    pos = Position.decode(p1, m.vm.get_account(p1).data)
    assert row.accrued - pos.entry_index == 30 * USDC * 86400
    assert row.proceeds(1, pos.entry_index, end) == (0, 6 * USDC)
    cash = m.tokens(m.wallet(m.buyer))
    m.send([m.c.close(s, p1, m.buyer.pubkey())], m.buyer)
    assert m.tokens(m.wallet(m.buyer)) == cash and m.balances() == (264 * USDC, 143 * USDC)
    assert m.tokens(escrow2) == 150 * USDC
    # The other position remains open. A cap touch freezes the fee already earned.
    m.observe(s, 305, 150, end + 1)
    m.time(end + 86400)
    net = 150 * USDC - (30 * USDC + 6 * USDC // 86400)
    m.send([m.c.close(s, p2, m.buyer.pubkey(), minimum_net=net, keeper=True)])
    assert m.tokens(m.wallet(m.buyer)) == cash + net
    assert m.balances() == (414 * USDC - net, 0)
    assert all(m.vm.get_account(k) is None for k in (p1, p2, escrow1, escrow2))


def test_same_slot_fills_zero_free_and_exact_rent_return(market):
    m = market
    a, b = m.series(), m.series(put=True)
    for series in (a, b):
        m.observe(series, 150, 45)
        m.quote(series, premium=50, size=3)
    lamports = m.vm.get_balance(m.buyer.pubkey())
    p1, e1 = m.open(a)
    p2, e2 = m.open(a)
    assert m.vm.get_clock().slot == 1000
    assert m.balances() == (0, 200 * USDC)
    buyer_cash = m.tokens(m.wallet(m.buyer))
    m.open(a, fail=True)
    m.open(b, fail=True)
    assert m.tokens(m.wallet(m.buyer)) == buyer_cash
    assert m.tokens(e1) == m.tokens(e2) == 150 * USDC
    treasury = m.c.custody(m.c.vault)[1]
    for p, escrow, free, locked in [(p1, e1, 105, 100), (p2, e2, 210, 0)]:
        rent = sum(m.vm.get_balance(k) for k in (p, escrow))
        before = m.vm.get_balance(m.buyer.pubkey())
        m.send([m.c.close(a, p, m.buyer.pubkey())], m.buyer)
        assert m.vm.get_balance(m.buyer.pubkey()) == before + rent
        assert m.vm.get_account(p) is None and m.vm.get_account(escrow) is None
        assert m.balances() == (free * USDC, locked * USDC)
        assert m.tokens(treasury) == free * USDC
    assert m.vm.get_balance(m.buyer.pubkey()) == lamports


def test_fresh_ceiling_still_published_during_candle_outage(market, monkeypatch):
    from types import SimpleNamespace

    import httpx

    from engine import capped_maker
    from engine.capped_pricing import Series

    m = market
    call, put = m.series(), m.series(put=True)
    m.observe(call, 150, 10)
    m.quote(call)
    p, escrow = m.open(call)
    m.time(1061)

    def rows():
        return [Series.decode(k, m.vm.get_account(k).data, m.c.vault) for k in (call, put)]

    desk = SimpleNamespace(
        client=m.c, rpc=m.vm, snapshot=lambda: (1061, *m.balances(), rows()), positions=lambda: []
    )
    monkeypatch.setattr(capped_maker, "phoenix", lambda symbol: (305 * USDC, 1061))

    def candle_outage(symbol, as_of):
        raise httpx.ReadTimeout("Candle endpoint unavailable")

    monkeypatch.setattr(capped_maker, "volatility", candle_outage)
    monkeypatch.setattr(
        capped_maker, "send", lambda rpc, payer, ixs, *signers: m.send(ixs, *signers)
    )
    assert set(capped_maker.tick(desk, m.payer, m.maker, m.publisher, {}, ["SOL"])) == {"SOL"}
    assert rows()[0].touched and rows()[1].observed == 0
    m.time(100000)
    m.send(
        [m.c.close(call, p, m.buyer.pubkey(), 150 * USDC - 10 * USDC * 60 // 86400, keeper=True)]
    )
    assert m.vm.get_account(escrow) is None


def test_usda_faucet_rolling_wallet_limit(market):
    from solders.instruction import Instruction
    from spl.token.constants import MULTISIG_LEN
    from spl.token.instructions import (
        AuthorityType,
        InitializeMultisigParams,
        SetAuthorityParams,
        initialize_multisig,
        set_authority,
    )

    from exchange import usda_faucet as faucet

    m = market
    c = m.c
    multisig = Keypair()
    m.send(
        [
            m.allocate(multisig, MULTISIG_LEN, TOKEN_PROGRAM_ID),
            initialize_multisig(
                InitializeMultisigParams(
                    TOKEN_PROGRAM_ID,
                    multisig.pubkey(),
                    1,
                    [m.payer.pubkey(), faucet.faucet_signer(c)],
                )
            ),
            set_authority(
                SetAuthorityParams(
                    TOKEN_PROGRAM_ID,
                    c.mint,
                    AuthorityType.MINT_TOKENS,
                    m.payer.pubkey(),
                    [],
                    multisig.pubkey(),
                )
            ),
        ],
        multisig,
    )
    from solders.system_program import transfer, TransferParams
    m.send([transfer(TransferParams(from_pubkey=m.payer.pubkey(), to_pubkey=faucet.quota_address(c), lamports=m.vm.minimum_balance_for_rent_exemption(80))), faucet.configure(c, multisig.pubkey(), m.payer.pubkey(), m.payer.pubkey(), 1000 * USDC, 2000 * USDC, legacy=True)])
    assert faucet.mint_authority(m.vm.get_account(c.mint)) == multisig.pubkey()
    assert faucet.enabled(c, m.vm.get_account(multisig.pubkey()))

    def instructions(w):
        return faucet.claim_instructions(
            c,
            w,
            multisig.pubkey(),
            m.vm.get_account(faucet.receipt_address(c, w)),
            m.vm.minimum_balance_for_rent_exemption(8),
        )

    buyer = m.buyer.pubkey()
    claim = instructions(buyer)
    bad = list(claim[-1].accounts)
    bad[3] = type(bad[3])(m.wallet(m.maker), False, True)
    m.send([*claim[:-1], Instruction(c.program, bytes([8]), bad)], m.buyer, fail=True)
    assert m.vm.get_account(faucet.receipt_address(c, buyer)) is None

    def balance(w):
        return int.from_bytes(m.vm.get_account(ata(w, c.mint)).data[64:72], "little")

    before = balance(buyer)
    m.send(claim, m.buyer)
    assert balance(buyer) == before + 1000 * USDC
    assert faucet.next_claim_at(c, m.vm.get_account(faucet.receipt_address(c, buyer))) == 87400
    m.send(instructions(buyer), m.buyer, fail=True, error=6003)
    # A second wallet with no token account can claim during the first wallet's cooldown.
    other = Keypair()
    m.vm.airdrop(other.pubkey(), 10**8)
    m.send(instructions(other.pubkey()), other)
    assert balance(other.pubkey()) == 1000 * USDC
    third = Keypair()
    m.vm.airdrop(third.pubkey(), 10**8)
    m.send(instructions(third.pubkey()), third, fail=True, error=6006)
    m.time(87399)
    m.send(instructions(buyer), m.buyer, fail=True, error=6003)
    m.time(87400)
    m.send(instructions(buyer), m.buyer)
    assert balance(buyer) == before + 2000 * USDC
