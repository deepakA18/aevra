"""Local PropAMM acceptance runner. --rpc adds a finalized, read-only devnet snapshot."""

import argparse
import csv
import hashlib
import json
import os
import random
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from solders.account import Account
from solders.keypair import Keypair
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from solders.transaction_status import InstructionErrorFieldless
from spl.token.constants import MULTISIG_LEN, TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import (
    AuthorityType,
    InitializeMintParams,
    InitializeMultisigParams,
    MintToParams,
    SetAuthorityParams,
    initialize_mint,
    initialize_multisig,
    mint_to,
    set_authority,
)
from spl.token.instructions import (
    create_idempotent_associated_token_account as ensure_ata,
)
from spl.token.instructions import (
    get_associated_token_address as ata,
)
from test_escrow import Market

from engine.fee_refill import WORKER
from exchange import usda_faucet as faucet
from exchange.capped_market import DEFAULT_MANIFEST, PROGRAM
from exchange.capped_options import POSITION_SPACE, SERIES_SPACE, USDC, CappedOptions
from exchange.covered_options import Inventory, PropClient

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = json.loads(DEFAULT_MANIFEST.read_text())
DAY = 86400


class AuditVM(Market):
    def __init__(self):
        self.journal = []
        self.label = "genesis"
        self.pool = ""
        super().__init__()

    def time(self, seconds):
        super().time(seconds)
        self.now = seconds

    def signed(self, ixs, *signers):
        return Transaction.new_signed_with_payer(
            ixs, self.payer.pubkey(), [self.payer, *signers], self.vm.latest_blockhash()
        )

    def commit(self, tx, error=None):
        result = self.vm.send_transaction(tx)
        failed = isinstance(result, FailedTransactionMetadata)
        meta = result.meta() if failed else result
        entry = dict(
            pool=self.pool,
            action=self.label,
            time=self.now,
            signature=str(tx.signatures[0]),
            cu=meta.compute_units_consumed(),
            result=str(result.err()) if failed else "ok",
        )
        self.journal.append(entry)
        assert failed == (error is not None), entry
        if failed:
            detail = result.err().err
            assert getattr(detail, "code", detail) == error, entry
        return entry

    def send(self, ixs, *signers, error=None):
        self.vm.expire_blockhash()
        return self.commit(self.signed(ixs, *signers), error)

    def rent(self, key, space):
        return transfer(
            TransferParams(
                from_pubkey=self.payer.pubkey(),
                to_pubkey=key,
                lamports=self.vm.minimum_balance_for_rent_exemption(space),
            )
        )


class MintFixture:
    def __init__(self, m, label, spec):
        self.m, self.label, self.amount = m, label, spec["amount"]
        self.legacy = label == "USDA"
        owner = m.payer.pubkey()
        mint = None if self.legacy else Keypair()
        self.c = CappedOptions(m.program, m.c.vault, mint.pubkey() if mint else m.c.mint)
        authority = Keypair()
        self.authority = authority.pubkey()
        ixs = [
            m.allocate(authority, MULTISIG_LEN, TOKEN_PROGRAM_ID),
            initialize_multisig(
                InitializeMultisigParams(
                    TOKEN_PROGRAM_ID, self.authority, 1, [owner, faucet.faucet_signer(self.c)]
                )
            ),
        ]
        if mint:
            ixs += [
                m.allocate(mint, 82, TOKEN_PROGRAM_ID),
                initialize_mint(
                    InitializeMintParams(
                        spec["decimals"], TOKEN_PROGRAM_ID, self.c.mint, self.authority, None
                    )
                ),
            ]
        else:
            ixs.append(
                set_authority(
                    SetAuthorityParams(
                        TOKEN_PROGRAM_ID,
                        self.c.mint,
                        AuthorityType.MINT_TOKENS,
                        owner,
                        [],
                        self.authority,
                    )
                )
            )
        m.send(ixs, authority, *([mint] if mint else []))
        m.send(
            [
                m.rent(faucet.quota_address(self.c), 80),
                faucet.configure(
                    self.c,
                    self.authority,
                    owner,
                    owner,
                    self.amount,
                    100 * self.amount,
                    legacy=self.legacy,
                ),
            ]
        )

    def fund(self, user, amount):
        m, mint = self.m, self.c.mint
        m.send(
            [
                ensure_ata(m.payer.pubkey(), user, mint),
                mint_to(
                    MintToParams(
                        TOKEN_PROGRAM_ID,
                        mint,
                        ata(user, mint),
                        self.authority,
                        amount,
                        [m.payer.pubkey()],
                    )
                ),
            ]
        )

    def claim(self, wallet):
        m = self.m
        key = faucet.receipt_address(self.c, wallet.pubkey(), legacy=self.legacy)
        return faucet.claim_instructions(
            self.c,
            wallet.pubkey(),
            self.authority,
            m.vm.get_account(key),
            m.vm.minimum_balance_for_rent_exemption(8),
            legacy=self.legacy,
        )


class Pool:
    def __init__(self, m, symbol, call, spec, mint, wallets):
        self.m, self.name = m, symbol + (":call" if call else ":put")
        self.feed = Keypair()
        self.c = PropClient(
            m.program, m.c.vault, mint, symbol, call, spec["decimals"], self.feed.pubkey()
        )
        self.strike = 100 * USDC
        self.reserve = 10 ** spec["decimals"] if call else self.strike
        self.wallets, self.held = wallets, {}
        self.spot, self.mark, self.observed, self.index, self.revision = self.strike, 0, 0, 0, 0
        self.key = Keypair()
        payer, maker = m.payer.pubkey(), m.maker.pubkey()
        m.pool, m.label = self.name, "initialize pool"
        m.send(
            [
                m.rent(self.c.vault, 176),
                self.c.initialize_inventory(maker, payer),
                ensure_ata(payer, self.c.custody(self.c.vault)[0], mint),
            ],
            m.maker,
        )
        m.send([self.c.move_capital(maker, 10 * self.reserve)], m.maker)
        m.send(
            [
                m.allocate(self.key, SERIES_SPACE),
                self.c.list_strike(self.key.pubkey(), maker, self.strike),
            ],
            m.maker,
            self.key,
        )

    def state(self):
        return Inventory.decode(self.c, self.m.vm.get_account(self.c.vault).data)

    def intrinsic(self, spot):
        if self.c.inverse:
            return max(0, spot - self.strike) * self.reserve // spot
        return max(0, self.strike - spot)

    def index_at(self):
        elapsed = min(60, self.m.now - self.observed)
        return self.index + elapsed * max(0, self.mark - self.intrinsic(self.spot))

    def observe(self, spot, mark, step=1):
        m = self.m
        m.time(m.now + step)
        new_index = self.index_at()
        m.label = "publish mark"
        m.send(
            [self.c.observe(self.key.pubkey(), self.feed.pubkey(), spot, mark, m.now)], self.feed
        )
        self.index, self.spot, self.mark, self.observed = new_index, spot, mark, m.now

    def quote(self, ask):
        m = self.m
        m.label = "standing quote fixture"
        m.send(
            [self.c.quote(self.key.pubkey(), m.maker.pubkey(), ask, 100, self.observed + 60)],
            m.maker,
        )
        self.ask, self.revision = ask, self.revision + 1

    def order(self, wallet, *, rfq=False, atomic=False):
        m, c = self.m, self.c
        p = Keypair()
        signers = [wallet, p]
        ixs = [
            m.allocate(p, POSITION_SPACE, funder=wallet),
            ensure_ata(wallet.pubkey(), c.custody(p.pubkey())[0], c.mint),
            c.open(self.key.pubkey(), p.pubkey(), wallet.pubkey(), self.revision + int(rfq), 1),
        ]
        if atomic:
            ixs[-1] = c.open_rfq(
                self.key.pubkey(),
                p.pubkey(),
                wallet.pubkey(),
                m.maker.pubkey(),
                self.ask,
                1,
                m.now,
                min(m.now + 30, self.observed + 60),
            )
            signers.append(m.maker)
        elif rfq:
            ixs.insert(
                0, c.quote(self.key.pubkey(), m.maker.pubkey(), self.ask, 1, self.observed + 60)
            )
            signers.append(m.maker)
        tx = Transaction.new_signed_with_payer(
            ixs, wallet.pubkey(), signers, m.vm.latest_blockhash()
        )
        return wallet, p.pubkey(), tx

    def fill(self, order, error=None):
        m, c = self.m, self.c
        wallet, p, tx = order
        prev, series = self.state(), m.vm.get_account(self.key.pubkey()).data
        bal = m.tokens(ata(wallet.pubkey(), c.mint))
        entry = m.commit(tx, error)
        escrow = c.custody(p)[1]
        entry.update(position=str(p), wallet=str(wallet.pubkey()))
        if error:
            assert self.state() == prev and m.vm.get_account(self.key.pubkey()).data == series
            assert m.vm.get_account(p) is None and m.vm.get_account(escrow) is None
            assert m.tokens(ata(wallet.pubkey(), c.mint)) == bal
        else:
            self.held[p] = wallet, self.index_at(), self.ask
            assert (
                m.tokens(escrow) == self.reserve
                and bal - m.tokens(ata(wallet.pubkey(), c.mint)) == self.ask
            )
            entry.update(escrow=self.reserve, maker_lock=self.reserve - self.ask, premium=self.ask)
        self.check()

    def check(self):
        s = self.state()
        assert s.live == len(self.held) <= 8
        assert s.locked == sum(self.reserve - ask for _, _, ask in self.held.values())
        assert s.free == self.m.tokens(self.c.custody(self.c.vault)[1])
        assert 100 * s.locked <= 85 * (s.free + s.locked)
        assert sum(self.m.tokens(self.c.custody(k)[1]) for k in self.held) == self.reserve * s.live

    def close(self, p, error=None):
        m, c = self.m, self.c
        w, start, ask = self.held[p]
        cash, vault = ata(w.pubkey(), c.mint), c.custody(c.vault)[1]
        escrow = m.tokens(c.custody(p)[1])
        before, free = m.tokens(cash), m.tokens(vault)
        gross = max(self.mark, self.intrinsic(self.spot))
        fee = min(gross, (self.index_at() - start) // DAY)
        row = m.send([c.close(self.key.pubkey(), p, w.pubkey(), 0)], w, error=error)
        row.update(position=str(p), wallet=str(w.pubkey()))
        if error:
            assert m.tokens(cash) == before and m.tokens(vault) == free
        else:
            del self.held[p]
            payout, refund = m.tokens(cash) - before, m.tokens(vault) - free
            row.update(
                escrow=escrow,
                maker_lock=self.reserve - ask,
                premium=ask,
                funding=fee,
                trader_payout=payout,
                maker_refund=refund,
                delta=escrow - payout - refund,
            )
            assert payout == gross - fee and row["delta"] == 0, row
            assert m.vm.get_account(p) is None and m.vm.get_account(c.custody(p)[1]) is None
        self.check()
        return row

    def cleanup(self):
        if self.held and self.m.now - self.observed > 60:
            self.observe(self.spot, self.mark)
        for p in list(self.held):
            self.m.label = "cleanup close"
            self.close(p)
        self.check()


def exercise(pool, executor, rng):
    p, m, R = pool, pool.m, pool.reserve
    wallets = p.wallets
    p.observe(p.strike, R // 20)
    p.quote(R // 10)
    # Transactions share slot, pool and blockhash. Signature preparation runs in parallel.
    batch = list(executor.map(p.order, wallets[:10]))
    for i, order in enumerate(batch):
        m.label = "same-slot open"
        p.fill(order, None if i < 8 else 6004)
    assert p.state().live == 8
    p.cleanup()

    p.quote(R // 10)
    requests = list(executor.map(lambda w: p.order(w, rfq=True), wallets[:10]))
    for i, order in enumerate(requests):
        m.label = "same-revision RFQ"
        p.fill(order, InstructionErrorFieldless.InvalidArgument if i else None)
    p.revision += 1
    p.cleanup()

    series_before = m.vm.get_account(p.key.pubkey()).data
    requests = list(executor.map(lambda w: p.order(w, atomic=True), wallets[:10]))
    for i, order in enumerate(requests):
        m.label = "atomic concurrent RFQ"
        p.fill(order, None if i < 8 else 6004)
    assert p.state().live == 8 and m.vm.get_account(p.key.pubkey()).data == series_before
    p.cleanup()
    stale = p.order(wallets[0], atomic=True)
    m.time(m.now + 31)
    m.label = "expired atomic RFQ"
    p.fill(stale, 6001)
    p.observe(p.strike, R // 20)

    # Normalize free inventory in this isolated fixture to get exact rational boundaries.
    m.label = "size boundary fixture"
    m.send([p.c.move_capital(m.maker.pubkey(), p.state().free - R, withdraw=True)], m.maker)
    p.quote(151 * R // 1000)
    m.label = "84.9% open"
    p.fill(p.order(wallets[0]))
    assert p.state().locked * 1000 == 849 * R
    p.quote(998 * R // 1000)
    m.label = "85.1% rejected"
    p.fill(p.order(wallets[1]), 6005)
    p.quote(999 * R // 1000)
    m.label = "85.0% open"
    p.fill(p.order(wallets[1]))
    assert p.state().locked * 100 == 85 * R
    p.cleanup()
    p.quote(998 * R // 1000)
    m.label = "reuse freed capacity"
    p.fill(p.order(wallets[1]))
    p.cleanup()

    m.label = "restore scenario inventory"
    m.send([p.c.move_capital(m.maker.pubkey(), 10 * R)], m.maker)
    p.observe(p.strike, R // 20)
    p.quote(R // 10)
    m.label = "outage setup open"
    p.fill(p.order(wallets[0]))
    m.time(m.now + 61)
    m.label = "stale mark open"
    p.fill(p.order(wallets[1]), 6000)
    m.label = "stale mark close"
    p.close(next(iter(p.held)), 6000)
    p.observe(p.strike, R // 20)
    m.label = "expired offer fresh mark"
    p.fill(p.order(wallets[1]), 6001)
    p.quote(R // 10)
    m.label = "recovered open"
    p.fill(p.order(wallets[1]))
    p.cleanup()

    spots = [1, p.strike // 100, p.strike, p.strike * 100, 2**64 - 1]
    spots.extend(rng.randint(p.strike // 100, p.strike * 100) for _ in range(6))
    for spot in spots:
        p.observe(p.strike, R // 20)
        p.quote(R // 10)
        m.label = "price scenario open"
        p.fill(p.order(wallets[0]))
        state = p.state()
        for _ in range(3):
            p.observe(p.strike, R // 20, step=60)
            assert state == p.state()
        p.observe(spot, p.intrinsic(spot))
        m.label = "price scenario close"
        p.close(next(iter(p.held)))
    p.observe(p.strike, R // 10)
    if p.c.inverse:
        m.label = "zero inverse spot rejected"
        m.time(m.now + 1)
        m.send(
            [p.c.observe(p.key.pubkey(), p.feed.pubkey(), 0, 0, m.now)],
            p.feed,
            error=InstructionErrorFieldless.InvalidArgument,
        )
        p.observe(p.strike, R // 10)
    p.quote(R // 5)
    m.label = "hold open"
    p.fill(p.order(wallets[0]))
    p.fill(p.order(wallets[1]))
    locked = p.state()
    for _ in range(1439):
        p.observe(p.strike, R // 10, step=60)
        assert p.state() == locked
    p.observe(p.strike, R // 10, step=59)
    m.label = "one second before full funding"
    first = p.close(next(iter(p.held)))
    assert first["trader_payout"] > 0 and first["funding"] > 0
    p.observe(p.strike, R // 10, step=1)
    m.label = "one day full funding"
    row = p.close(next(iter(p.held)))
    assert row["funding"] == R // 10 and row["trader_payout"] == 0


def claim_batch(m, executor, asset, wallets):
    m.label = "claim " + asset.label
    # Build from the same snapshot, sign off thread, apply writable-account ordering in the VM.
    pending = [(asset.claim(w), w) for w in wallets]
    signed = list(
        executor.map(
            lambda item: Transaction.new_signed_with_payer(
                item[0], item[1].pubkey(), [item[1]], m.vm.latest_blockhash()
            ),
            pending,
        )
    )
    for w, tx in zip(wallets, signed, strict=True):
        dest = ata(w.pubkey(), asset.c.mint)
        before = m.tokens(dest)
        m.commit(tx)
        assert m.tokens(dest) - before == asset.amount


def quota_boundary(m, asset, wallets):
    # Seed a near-full day in the local bank. The actual program processes the last two claims.
    key = faucet.quota_address(asset.c)
    a = m.vm.get_account(key)
    data = bytearray(a.data)
    struct.pack_into("<QQ", data, 56, m.now // DAY, 99 * asset.amount)
    m.vm.set_account(key, Account(a.lamports, bytes(data), a.owner))
    for label, w, error in [("grant 100", wallets[0], None), ("grant 101", wallets[1], 6006)]:
        m.label = asset.label + " " + label
        before = m.tokens(ata(w.pubkey(), asset.c.mint))
        m.send(asset.claim(w), w, error=error)
        assert m.tokens(ata(w.pubkey(), asset.c.mint)) - before == (0 if error else asset.amount)
        assert struct.unpack_from("<Q", m.vm.get_account(key).data, 64)[0] == 100 * asset.amount
    m.label = "UTC rollover"
    m.time((m.now // DAY + 1) * DAY)
    m.send(asset.claim(wallets[1]), wallets[1])
    assert struct.unpack_from("<QQ", m.vm.get_account(key).data, 56) == (m.now // DAY, asset.amount)
    m.label = "rolling wallet cooldown"
    m.send(asset.claim(wallets[1]), wallets[1], error=6003)


def monitor_check(m):
    from unittest import TestCase

    from engine.covered_workers import send_batches

    class StopAfterCheck(Exception):
        pass

    def stop(**kwargs):
        raise StopAfterCheck()

    rpc = SimpleNamespace(
        get_balance=lambda *a, **kw: SimpleNamespace(value=499999999), get_latest_blockhash=stop
    )
    with TestCase().assertLogs(level="WARNING") as logs, TestCase().assertRaises(StopAfterCheck):
        send_batches(rpc, m.payer, m.publisher, [object()])
    assert any("below refill threshold" in line for line in logs.output)


def public_snapshot(url, markets):
    from solana.rpc.api import Client
    from solders.clock import Clock
    from solders.pubkey import Pubkey
    from solders.sysvar import CLOCK

    from exchange.covered_market import pool_client
    from exchange.covered_options import CoveredSeries

    start = time.monotonic()
    rpc = Client(url, commitment="finalized", timeout=15)
    assert str(rpc.get_genesis_hash().value) == MANIFEST["genesis"]
    desk = SimpleNamespace(
        config=MANIFEST,
        client=CappedOptions(
            PROGRAM, Pubkey.from_string(MANIFEST["vault"]), Pubkey.from_string(MANIFEST["mint"])
        ),
    )
    clients = {
        k: pool_client(desk, k) for k in MANIFEST["prop_pools"] if k.split(":")[0] in markets
    }
    quotas = [
        faucet.quota_address(
            CappedOptions(PROGRAM, desk.client.vault, Pubkey.from_string(v["mint"]))
        )
        for v in MANIFEST["faucets"].values()
    ]
    keys = [PROGRAM, WORKER, CLOCK, *quotas] + [
        key
        for side, c in clients.items()
        for key in (
            c.vault,
            c.custody(c.vault)[1],
            c.mint,
            Pubkey.from_string(MANIFEST["prop_pools"][side]["series"][0]),
        )
    ]
    batch = rpc.get_multiple_accounts(keys)
    program, payer, clock, *accounts = batch.value
    now = Clock.from_bytes(clock.data).unix_timestamp
    assert program and program.executable and payer
    result = dict(
        program=str(PROGRAM), slot=batch.context.slot, fee_payer_lamports=payer.lamports, pools={}
    )
    result["clock_unix"] = now
    result["faucet_grants_per_day"] = {}
    for (label, spec), account in zip(
        MANIFEST["faucets"].items(), accounts[: len(quotas)], strict=True
    ):
        assert account.owner == PROGRAM and account.data[8:40] == bytes(
            Pubkey.from_string(spec["mint"])
        )
        grant, cap = struct.unpack_from("<QQ", account.data, 40)
        assert grant == spec["amount"] and cap == 100 * grant
        result["faucet_grants_per_day"][label] = cap // grant
    accounts = accounts[len(quotas) :]
    for index, (side, c) in enumerate(clients.items()):
        a, treasury, mint, series = accounts[index * 4 : index * 4 + 4]
        assert series.owner == PROGRAM
        sample = CoveredSeries.read(
            c, Pubkey.from_string(MANIFEST["prop_pools"][side]["series"][0]), series.data
        )
        assert (
            a.owner == PROGRAM
            and treasury.owner == mint.owner == TOKEN_PROGRAM_ID
            and mint.data[44] == c.decimals
        )
        s = Inventory.decode(c, a.data)
        assert treasury.data[:32] == bytes(c.mint) and treasury.data[32:64] == bytes(
            c.custody(c.vault)[0]
        )
        balance = struct.unpack_from("<Q", treasury.data, 64)[0]
        result["pools"][side] = dict(
            live=s.live,
            free=s.free,
            locked=s.locked,
            treasury=balance,
            decimals=c.decimals,
            sample_mark_age_s=now - sample.observed,
        )
        assert balance >= s.free and s.live <= 8 and s.locked * 100 <= (s.locked + s.free) * 85
    result["read_duration_ms"] = round((time.monotonic() - start) * 1000)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rpc",
        default="local",
        help="local or a Solana devnet RPC URL for an additional read-only snapshot",
    )
    parser.add_argument(
        "--market", default="all", choices=["all", "BTC", "SOL", "ETH", "GOLD", "NVDA"]
    )
    parser.add_argument(
        "--concurrency", type=int, default=12, choices=range(1, 13), metavar="1..12"
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="also close this VM's remaining positions after a failed assertion",
    )
    parser.add_argument("--out", type=Path, required=True, help="new run directory")
    parser.add_argument("--seed", type=int, default=20261205)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run Python without -O so invariant checks execute.")
    args.out.mkdir(parents=True, exist_ok=False)
    markets = [s for s in ("BTC", "SOL", "ETH", "GOLD", "NVDA") if args.market in ("all", s)]
    rng = random.Random(args.seed)
    m = AuditVM()
    wallets = [Keypair() for _ in range(12)]
    reserves = [Keypair(), Keypair()]
    pools = []
    summary = dict(
        mode="LiteSVM",
        seed=args.seed,
        markets=markets,
        signing_threads=args.concurrency,
        sbf_sha256=hashlib.sha256(
            Path(
                os.environ.get(
                    "AEVRA_TEST_SBF", ROOT / "programs/aevra-options/target/deploy/aevra_options.so"
                )
            ).read_bytes()
        ).hexdigest(),
        status="incomplete",
    )
    try:
        if args.rpc != "local":
            summary["devnet"] = public_snapshot(args.rpc, markets)
        with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
            for w in [m.maker, *wallets, *reserves]:
                m.vm.airdrop(w.pubkey(), 30 * 10**9)
            m.vm.set_account(
                WRAPPED_SOL_MINT,
                Account(10**9, bytes(44) + bytes([9, 1]) + bytes(36), TOKEN_PROGRAM_ID),
            )
            assets = {
                k: MintFixture(m, k, spec)
                for k, spec in MANIFEST["faucets"].items()
                if k == "USDA" or k[1:] in markets
            }
            for asset in assets.values():
                claim_batch(m, executor, asset, wallets)
            for name, spec in MANIFEST["prop_pools"].items():
                symbol, side = name.split(":")
                if symbol not in markets:
                    continue
                m.pool = name
                call = side == "call"
                label = next(
                    (k for k, v in MANIFEST["faucets"].items() if v["mint"] == spec["mint"]), None
                )
                mint = assets[label].c.mint if label else WRAPPED_SOL_MINT
                R = 10 ** spec["decimals"] if call else 100 * USDC
                m.label = "fund local inventory and buyers"
                if label:
                    assets[label].fund(m.maker.pubkey(), 12 * R)
                    for index, w in enumerate(wallets):
                        assets[label].fund(w.pubkey(), 12 * R if index < 2 else R)
                else:
                    assert spec["mint"] == str(WRAPPED_SOL_MINT)
                    wrapper = PropClient(
                        m.program, m.c.vault, mint, symbol, True, 9, m.publisher.pubkey()
                    )
                    for w in [m.maker, *wallets]:
                        amount = (12 if w in (m.maker, *wallets[:2]) else 1) * R
                        m.send(wrapper.fund_wallet(w.pubkey(), amount), w)
                pools.append(Pool(m, symbol, call, spec, mint, wallets))
            for p in pools:
                m.pool = p.name
                others = {q.name: q.state() for q in pools if q != p}
                exercise(p, executor, rng)
                assert others == {q.name: q.state() for q in pools if q != p}
            balances = [p.state() for p in pools]
            m.pool = "faucet"
            for asset in assets.values():
                # Independent per-mint receipts allow the same wallets to test each boundary.
                quota_boundary(m, asset, reserves)
            assert balances == [p.state() for p in pools]
            monitor_check(m)
    except BaseException:
        summary["status"] = "failed"
        raise
    finally:
        try:
            if args.cleanup:
                for p in pools:
                    m.pool = p.name
                    p.cleanup()
            summary["final_slots"] = {p.name: p.state().live for p in pools}
            if summary["status"] == "incomplete":
                summary["status"] = "passed"
        except BaseException:
            summary["status"] = "failed"
            raise
        finally:
            fields = [
                "pool",
                "action",
                "time",
                "signature",
                "cu",
                "result",
                "wallet",
                "position",
                "escrow",
                "maker_lock",
                "premium",
                "funding",
                "trader_payout",
                "maker_refund",
                "delta",
            ]
            with (args.out / "transactions.csv").open("w", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(m.journal)
            summary["transactions"] = len(m.journal)
            (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
