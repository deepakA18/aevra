"""Verify the deployed capped call and put with isolated actors, test mint and test observations.

Run as python -m scripts.verify_capped_devnet --payer PATH. The payer pays only devnet fees/rent.
"""

import argparse
import hashlib
import json
import os
import struct
import tempfile
import time
from pathlib import Path

import httpx
from solana.exceptions import SolanaRpcException
from solana.rpc.api import Client
from solana.rpc.types import TxOpts
from solders.clock import Clock
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import CreateAccountParams, create_account
from solders.sysvar import CLOCK
from solders.transaction import Transaction
from solders.transaction_status import TransactionConfirmationStatus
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

from exchange.capped_options import POSITION_SPACE, SERIES_SPACE, USDC, VAULT_SPACE, CappedOptions
from exchange.devnet import DEVNET_GENESIS

PROGRAM = Pubkey.from_string("G4H1ekzParx1SZHQdrnb6CangJzpeLQ2BoZvYJjgrTfx")
RPC = "https://api.devnet.solana.com"
LOADER = Pubkey.from_string("BPFLoaderUpgradeab1e11111111111111111111111")
RELEASE = (
    Path(__file__).resolve().parents[1] / "programs/aevra-options/target/deploy/aevra_options.so"
)


def request(method, *args, **kwargs):
    for attempt in range(6):
        try:
            return method(*args, **kwargs)
        except SolanaRpcException as exc:
            cause = exc.__cause__
            if not isinstance(cause, httpx.HTTPError) or attempt == 5:
                raise
            delay = 2**attempt
            if isinstance(cause, httpx.HTTPStatusError):
                if cause.response.status_code not in (429, 502, 503, 504):
                    raise
                retry_after = cause.response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = max(delay, int(retry_after))
            time.sleep(min(delay, 30))


def run(payer_file, resume=None):
    rpc = Client(RPC, commitment="confirmed", timeout=30)

    def verify_cluster():
        if str(request(rpc.get_genesis_hash).value) != DEVNET_GENESIS:
            raise RuntimeError("Devnet required")

    verify_cluster()
    program = request(rpc.get_account_info, PROGRAM).value
    if (
        not program
        or not program.executable
        or program.owner != LOADER
        or program.data[:4] != struct.pack("<I", 2)
    ):
        raise RuntimeError("Expected deployed devnet program")
    program_data = request(rpc.get_account_info, Pubkey.from_bytes(program.data[4:36])).value
    if (
        not program_data
        or program_data.owner != LOADER
        or program_data.data[:4] != struct.pack("<I", 3)
    ):
        raise RuntimeError("Expected upgradeable program data")
    release = RELEASE.read_bytes()
    deployed = program_data.data[45:]
    if not release or not deployed.startswith(release) or any(deployed[len(release) :]):
        raise RuntimeError("Deployed program differs from the locally compiled release")
    payer = Keypair.from_json(payer_file.read_text())
    root = Path(__file__).resolve().parents[1] / ".keys"
    root.mkdir(mode=0o700, exist_ok=True)
    directory = (
        resume.resolve() if resume else Path(tempfile.mkdtemp(prefix="capped-devnet-", dir=root))
    )
    if directory.parent != root or not directory.name.startswith("capped-devnet-"):
        raise ValueError("Expected the demo directory under .keys")
    print(f"Test actors and transaction journal in {directory}", flush=True)

    def actor(name):
        path = directory / (name + ".json")
        if resume and path.exists():
            return Keypair.from_json(path.read_text())
        key = Keypair()
        with os.fdopen(
            os.open(directory / (name + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as out:
            out.write(key.to_json())
        return key

    maker, buyer, publisher, mint, vault = (
        actor(n) for n in ["maker", "buyer", "publisher", "mint", "vault"]
    )
    c = CappedOptions(PROGRAM, vault.pubkey(), mint.pubkey())
    journal = {
        "program": str(PROGRAM),
        "release_sha256": hashlib.sha256(release).hexdigest(),
        "mint": str(c.mint),
        "vault": str(c.vault),
        "buyer": str(buyer.pubkey()),
        "maker": str(maker.pubkey()),
        "transactions": {},
    }

    receipt = directory / "receipt.json"
    if resume:
        previous = json.loads(receipt.read_text())
        if any(previous[k] != v for k, v in journal.items() if k != "transactions"):
            raise ValueError("Journal does not match local actors and release")
        journal = previous

    def save():
        temp = receipt.with_suffix(".tmp")
        temp.write_text(json.dumps(journal, indent=2))
        temp.replace(receipt)

    def submit(name, instructions, *signers):
        verify_cluster()
        if recorded := journal["transactions"].get(name):
            status = request(
                rpc.get_signature_statuses,
                [Signature.from_string(recorded)],
                search_transaction_history=True,
            ).value[0]
            if (
                not status
                or status.err
                or status.confirmation_status
                not in (
                    TransactionConfirmationStatus.Confirmed,
                    TransactionConfirmationStatus.Finalized,
                )
            ):
                raise RuntimeError(f"{name} failed or unconfirmed: {recorded}")
            return Signature.from_string(recorded)
        block = request(rpc.get_latest_blockhash).value
        tx = Transaction.new_signed_with_payer(
            instructions, payer.pubkey(), [payer, *signers], block.blockhash
        )
        signature = tx.signatures[0]
        journal["transactions"][name] = str(signature)
        save()
        sent = request(
            rpc.send_raw_transaction,
            bytes(tx),
            opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed"),
        ).value
        assert sent == signature
        status = request(
            rpc.confirm_transaction,
            signature,
            commitment="confirmed",
            last_valid_block_height=block.last_valid_block_height,
        ).value[0]
        assert status and status.err is None, status
        print(name, signature, flush=True)
        return signature

    def allocate(pair, space, owner=PROGRAM):
        rent = request(rpc.get_minimum_balance_for_rent_exemption, space).value
        return create_account(
            CreateAccountParams(
                from_pubkey=payer.pubkey(),
                to_pubkey=pair.pubkey(),
                lamports=rent,
                space=space,
                owner=owner,
            )
        )

    def make_ata(owner):
        return create_associated_token_account(payer.pubkey(), owner, c.mint)

    def clock():
        return Clock.from_bytes(request(rpc.get_account_info, CLOCK).value.data).unix_timestamp

    def token_changes(signature):
        confirmed = request(
            rpc.get_transaction, signature, encoding="json", commitment="confirmed"
        ).value
        assert confirmed and confirmed.transaction.meta and not confirmed.transaction.meta.err
        record = json.loads(confirmed.transaction.to_json())
        keys = record["transaction"]["message"]["accountKeys"]

        def amounts(items):
            return {
                keys[item["accountIndex"]]: int(item["uiTokenAmount"]["amount"])
                for item in items
                if item["mint"] == str(c.mint)
            }

        meta = record["meta"]
        before, after = amounts(meta["preTokenBalances"]), amounts(meta["postTokenBalances"])
        return {key: after.get(key, 0) - before.get(key, 0) for key in before.keys() | after.keys()}

    submit(
        "initialize",
        [
            allocate(mint, 82, TOKEN_PROGRAM_ID),
            initialize_mint(
                InitializeMintParams(6, TOKEN_PROGRAM_ID, c.mint, maker.pubkey(), None)
            ),
            allocate(vault, VAULT_SPACE),
            c.initialize(maker.pubkey(), publisher.pubkey()),
        ],
        mint,
        vault,
        maker,
    )
    b_wallet, m_wallet = ata(buyer.pubkey(), c.mint), ata(maker.pubkey(), c.mint)
    va, treasury = c.custody(c.vault)
    submit(
        "fund",
        [
            make_ata(maker.pubkey()),
            make_ata(buyer.pubkey()),
            make_ata(va),
            mint_to(
                MintToParams(TOKEN_PROGRAM_ID, c.mint, m_wallet, maker.pubkey(), 400 * USDC, [])
            ),
            mint_to(
                MintToParams(TOKEN_PROGRAM_ID, c.mint, b_wallet, maker.pubkey(), 40 * USDC, [])
            ),
            c.move_capital(maker.pubkey(), 400 * USDC),
        ],
        maker,
    )

    for name in ["call", "put"]:
        series, position = actor(name + "-series"), actor(name + "-position")
        s, p = series.pubkey(), position.pubkey()
        pa, escrow = c.custody(p)
        journal[name] = {"series": str(s), "position": str(p), "escrow": str(escrow)}
        submit(
            name + "-series",
            [
                allocate(series, SERIES_SPACE),
                c.create_series(s, maker.pubkey(), "SOL", 150 * USDC, put=name == "put"),
            ],
            series,
            maker,
        )
        timestamp = clock()
        submit(
            name + "-quote",
            [
                c.observe(s, publisher.pubkey(), 150 * USDC, 12 * USDC, timestamp),
                c.quote(s, maker.pubkey(), 12 * USDC, 1, timestamp + 300),
            ],
            publisher,
            maker,
        )
        opened = submit(
            name + "-open",
            [allocate(position, POSITION_SPACE), make_ata(pa), c.open(s, p, buyer.pubkey(), 1, 1)],
            position,
            buyer,
        )
        opening = token_changes(opened)
        assert opening[str(escrow)] == 150 * USDC and opening[str(treasury)] == -138 * USDC
        assert opening[str(b_wallet)] == -12 * USDC
        spot, mark = (10000, 150) if name == "call" else (0, 150)
        submit(
            name + "-fixing",
            [c.observe(s, publisher.pubkey(), spot * USDC, mark * USDC, clock())],
            publisher,
        )
        keeper = name == "call"
        settled = submit(
            name + "-settle",
            [c.close(s, p, buyer.pubkey(), minimum_net=149 * USDC, keeper=keeper)],
            *([] if keeper else [buyer]),
        )
        closing = token_changes(settled)
        net = closing[str(b_wallet)]
        assert 149 * USDC <= net <= 150 * USDC and closing[str(escrow)] == -150 * USDC
        assert closing[str(treasury)] == 150 * USDC - net
        assert not any(request(rpc.get_multiple_accounts, [p, escrow]).value)
        journal[name].update(
            reserve_micro=150 * USDC,
            maker_lock_micro=138 * USDC,
            premium_micro=12 * USDC,
            net_micro=net,
            funding_micro=150 * USDC - net,
        )

    state, tokens = request(rpc.get_multiple_accounts, [c.vault, treasury]).value
    free, locked = struct.unpack_from("<QQ", state.data, 104)
    assert locked == 0 and free == struct.unpack_from("<Q", tokens.data, 64)[0]
    signatures = [Signature.from_string(sig) for sig in journal["transactions"].values()]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        statuses = request(
            rpc.get_signature_statuses, signatures, search_transaction_history=True
        ).value
        assert all(not status or not status.err for status in statuses)
        if all(
            status and status.confirmation_status == TransactionConfirmationStatus.Finalized
            for status in statuses
        ):
            break
        time.sleep(2)
    else:
        raise RuntimeError("Timed out waiting for devnet finality")
    save()
    print(json.dumps(journal, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payer", type=Path, required=True)
    parser.add_argument("--resume", type=Path, help="Existing demo directory under .keys")
    args = parser.parse_args()
    run(args.payer, args.resume)
