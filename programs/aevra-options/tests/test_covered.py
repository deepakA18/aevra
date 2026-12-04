"""Exercise both versioned pools and real token CPIs against the release SBF."""

from types import SimpleNamespace

import pytest
from solders.account import Account
from solders.keypair import Keypair
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from spl.token.instructions import get_associated_token_address as ata
from test_escrow import Market

from exchange.capped_options import POSITION_SPACE, SERIES_SPACE, USDC
from exchange.covered_options import (
    MEMBER_SPACE,
    POOL_SPACE,
    SOL,
    CoveredClient,
    CoveredSeries,
    PoolState,
)


@pytest.mark.parametrize("call", [True, False])
def test_covered_redemption_and_nav_under_withdrawal_pressure(call):
    m = Market()
    # LiteSVM omits the classic native mint that exists at genesis on devnet.
    m.vm.set_account(
        WRAPPED_SOL_MINT, Account(10**9, bytes(44) + bytes([9, 1]) + bytes(36), TOKEN_PROGRAM_ID)
    )
    pool, series, position = (Keypair() for _ in range(3))
    c = CoveredClient(m.program, pool.pubkey(), WRAPPED_SOL_MINT if call else m.c.mint)
    lp, buyer, maker, pub = [k.pubkey() for k in (m.maker, m.buyer, m.maker, m.publisher)]
    m.vm.airdrop(lp, 5 * SOL)
    m.vm.airdrop(buyer, 2 * SOL)
    payer = m.payer.pubkey()
    m.send(
        [
            m.allocate(pool, POOL_SPACE),
            c.init_pool(m.c.vault, maker, pub),
            ensure_ata(payer, c.custody(c.vault)[0], c.mint),
        ],
        pool,
        m.maker,
    )
    m.send(
        [m.allocate(series, SERIES_SPACE), c.list_strike(series.pubkey(), maker, 100 * USDC)],
        series,
        m.maker,
    )
    key = series.pubkey()

    def balances():
        return PoolState.decode(c, m.vm.get_account(c.vault).data)

    def receipt(owner):
        return c.init_member(owner, None, m.vm.minimum_balance_for_rent_exemption(MEMBER_SPACE))

    unit = SOL if call else 100 * USDC
    m.send(
        [*receipt(lp), *c.fund_wallet(lp, unit), c.move_shares(lp, [], deposit=unit, minimum=unit)],
        m.maker,
    )
    m.send([c.move_capital(maker, unit, withdraw=True)], m.maker, fail=True)
    mark, ask = unit // 20, unit // 10
    m.send([c.observe(key, pub, 100 * USDC, mark, 1000)], m.publisher)
    m.send([c.quote(key, maker, ask, 3, 1060)], m.maker)
    pos = position.pubkey()
    m.send(
        [
            *c.fund_wallet(buyer, ask),
            m.allocate(position, POSITION_SPACE),
            ensure_ata(payer, c.custody(pos)[0], c.mint),
            c.open(key, pos, buyer, 1, 1),
        ],
        position,
        m.buyer,
    )
    assert m.tokens(c.custody(pos)[1]) == unit
    active = [SimpleNamespace(address=str(pos), series=str(key))]
    assert balances().live == 1
    # LP share pricing includes both the segregated reserve and the holder liability.
    amount = unit // 20
    fair = amount * unit // (unit + ask - mark)
    m.send(
        [
            *receipt(buyer),
            *c.fund_wallet(buyer, amount),
            c.move_shares(buyer, [], deposit=amount, minimum=1),
        ],
        m.buyer,
        fail=True,
    )
    m.send(
        [
            *receipt(buyer),
            *c.fund_wallet(buyer, amount),
            c.move_shares(buyer, active, deposit=amount, minimum=fair + 1),
        ],
        m.buyer,
        fail=True,
    )
    m.send(
        [
            *receipt(buyer),
            *c.fund_wallet(buyer, amount),
            c.move_shares(buyer, active, deposit=amount, minimum=fair),
        ],
        m.buyer,
    )
    # An affordable standing quote still cannot consume liquidity ahead of a withdrawal.
    m.send([c.quote(key, maker, unit - 1, 1, 1060)], m.maker)
    m.send([c.withdrawal_request(lp, unit)], m.maker)
    another = Keypair()
    m.send(
        [
            *c.fund_wallet(buyer, unit - 1),
            m.allocate(another, POSITION_SPACE),
            ensure_ata(payer, c.custody(another.pubkey())[0], c.mint),
            c.open(key, another.pubkey(), buyer, 2, 1),
        ],
        another,
        m.buyer,
        fail=True,
    )
    assert balances().live == 1 and m.vm.get_account(another.pubkey()) is None
    m.send([c.withdrawal_request(buyer, fair)], m.buyer)
    m.send([c.move_shares(buyer, active)], fail=True)
    m.send([c.move_shares(lp, active)], fail=True)
    assert m.tokens(c.custody(pos)[1]) == unit
    # No maker or LP signature after this point.
    m.time(1080)
    m.send([c.close(key, pos, buyer)], m.buyer, fail=True)
    m.send([c.move_shares(lp, active)], fail=True)
    spot = 10_000 * USDC if call else USDC
    m.send([c.observe(key, pub, spot, unit + 1, 1080)], m.publisher, fail=True)
    m.send([c.observe(key, pub, spot, unit * 99 // 100, 1080)], m.publisher)
    observed = CoveredSeries.read(c, key, m.vm.get_account(key).data)
    assert observed.intrinsic() == unit * 99 // 100 and not observed.touched
    net = unit * 99 // 100 - mark * 60 // 86400
    before = m.tokens(ata(buyer, c.mint))
    m.send([c.close(key, pos, buyer, net + 1)], m.buyer, fail=True)
    m.send([c.close(key, pos, buyer, net)], m.buyer)
    assert m.tokens(ata(buyer, c.mint)) == before + net
    assert balances().live == 0 and m.vm.get_account(pos) is None
    m.send([c.move_shares(lp, [])])
    m.send([c.move_shares(buyer, [])])
    assert balances().free == balances().locked == balances().shares == 0
    assert balances().head == balances().tail == 2


def test_inverse_quote_units_and_worst_case_deposit_packet():
    from solders.hash import Hash
    from solders.message import Message
    from solders.pubkey import Pubkey
    from solders.transaction import Transaction

    from api.routes.covered import market_row
    from engine.covered_maker import mark_for
    from exchange.covered_market import PoolView
    from exchange.covered_options import MAX_POSITIONS, InverseCall

    key = Pubkey.new_unique
    c = CoveredClient(key(), key(), WRAPPED_SOL_MINT)
    owner = key()
    positions = [
        SimpleNamespace(address=str(key()), series=str(key())) for _ in range(MAX_POSITIONS)
    ]
    ixs = [
        *c.init_member(owner, None, 2_000_000),
        *c.fund_wallet(owner, SOL),
        c.move_shares(owner, positions, deposit=SOL, minimum=1),
    ]
    tx = Transaction.new_unsigned(Message.new_with_blockhash(ixs, owner, Hash.default()))
    assert len(bytes(tx)) <= 1232
    for spot in [1, 50 * USDC, 100 * USDC, 120 * USDC, 15000 * USDC]:
        mark = mark_for("call", spot, 100 * USDC, 0.4)
        s = InverseCall(
            str(key()),
            "SOL",
            100 * USDC,
            0,
            spot,
            mark,
            100,
            100,
            0,
            False,
            1,
            min(SOL, mark + 1),
            3,
            160,
        )
        v = PoolView(c, PoolState(2 * SOL, 0, 2 * SOL, 0, 0, 0), 110, {s.address: s})
        row = market_row(v, s)
        assert s.intrinsic() <= mark <= SOL
        assert row["inverse"] and row["native_ask"] == s.ask
        assert row["mark"] == mark * spot // SOL
        assert row["capacity"] == s.capacity(110, 2 * SOL)


def test_wallet_prepared_pool_deposit_open_and_close(monkeypatch):
    """Use the HTTP handlers' actual transaction bytes with a wallet and SPL Token in LiteSVM."""
    import base64

    from solders.pubkey import Pubkey
    from solders.transaction import Transaction
    from solders.transaction_metadata import FailedTransactionMetadata

    from api.routes import capped, covered
    from exchange import capped_market
    from exchange.covered_market import read_pool

    m = Market()
    m.vm.set_account(
        WRAPPED_SOL_MINT, Account(10**9, bytes(44) + bytes([9, 1]) + bytes(36), TOKEN_PROGRAM_ID)
    )
    pool, series = Keypair(), Keypair()
    c = CoveredClient(m.program, pool.pubkey(), WRAPPED_SOL_MINT)
    buyer = m.buyer.pubkey()
    m.vm.airdrop(buyer, 4 * SOL)
    m.send(
        [
            m.allocate(pool, POOL_SPACE),
            c.init_pool(m.c.vault, m.maker.pubkey(), m.publisher.pubkey()),
            ensure_ata(m.payer.pubkey(), c.custody(c.vault)[0], c.mint),
        ],
        pool,
        m.maker,
    )
    m.send(
        [
            m.allocate(series, SERIES_SPACE),
            c.list_strike(series.pubkey(), m.maker.pubkey(), 100 * USDC),
        ],
        series,
        m.maker,
    )

    def response(value):
        return SimpleNamespace(value=value)

    def wallet_simulation(unsigned, **_):
        tx = Transaction.from_bytes(bytes(unsigned))
        tx.partial_sign([m.buyer], tx.message.recent_blockhash)
        simulated = m.vm.simulate_transaction(tx)
        return response(
            SimpleNamespace(
                err=simulated.err() if isinstance(simulated, FailedTransactionMetadata) else None
            )
        )

    def execute(bundle):
        tx = Transaction.from_bytes(base64.b64decode(bundle["transaction"]))
        tx.partial_sign([m.buyer], tx.message.recent_blockhash)
        result = m.vm.send_transaction(tx)
        assert not isinstance(result, FailedTransactionMetadata), str(result)
        m.vm.expire_blockhash()

    rpc = SimpleNamespace(
        get_account_info=lambda k: response(m.vm.get_account(k)),
        get_multiple_accounts=lambda keys: response([m.vm.get_account(k) for k in keys]),
        get_minimum_balance_for_rent_exemption=lambda n: response(
            m.vm.minimum_balance_for_rent_exemption(n)
        ),
        get_latest_blockhash=lambda: response(
            SimpleNamespace(blockhash=m.vm.latest_blockhash(), last_valid_block_height=100)
        ),
        simulate_transaction=wallet_simulation,
    )
    desk = SimpleNamespace(
        client=m.c,
        rpc=rpc,
        config={"covered": {"call": {"vault": str(c.vault), "series": [str(series.pubkey())]}}},
    )
    monkeypatch.setattr(capped, "market", lambda: desk)
    monkeypatch.setattr(capped_market, "PROGRAM", m.program)
    monkeypatch.setattr(capped, "PROGRAM", m.program)
    deposit = covered.LiquidityTicket(
        wallet=str(buyer), side="call", action="deposit", amount=SOL, minimum=SOL
    )
    execute(covered.prepare_lp(deposit))
    assert covered.vaults(str(buyer))[0]["equity"] == str(SOL)
    m.send(
        [c.observe(series.pubkey(), m.publisher.pubkey(), 100 * USDC, SOL // 20, 1000)], m.publisher
    )
    m.send([c.quote(series.pubkey(), m.maker.pubkey(), SOL // 10, 2, 1060)], m.maker)
    ticket = capped.Ticket(wallet=str(buyer), series=str(series.pubkey()), revision=1)
    opened = capped.prepare(ticket)
    execute(opened)
    pos = Pubkey.from_string(opened["position"])
    assert m.tokens(c.custody(pos)[1]) == SOL
    assert read_pool(desk, "call").state.live == 1
    desk.addresses = []
    scans = []

    def wallet_positions(owner, *, series_keys):
        assert owner == buyer and str(series.pubkey()) in series_keys
        scans.append(owner)
        account = m.vm.get_account(pos)
        return [capped.Position.decode(pos, account.data)] if account else []

    desk.positions = wallet_positions
    account = capped.portfolio(str(buyer))
    assert account["cash"] == m.tokens(m.wallet(m.buyer))
    assert [p["address"] for p in account["positions"]] == [str(pos)]
    assert account["positions"][0]["settlement_token"] == "SOL"
    assert scans == [buyer]
    execute(
        capped.prepare(ticket.model_copy(update={"position": str(pos), "minimum_net": SOL // 20}))
    )
    assert m.vm.get_account(pos) is None
    assert capped.portfolio(str(buyer))["positions"] == []
    execute(covered.prepare_lp(deposit.model_copy(update={"action": "request"})))
    execute(covered.prepare_lp(deposit.model_copy(update={"action": "redeem"})))
    assert read_pool(desk, "call").state.shares == 0
