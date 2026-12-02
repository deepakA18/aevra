"""Provision and operate the Phoenix-priced Aevra devnet maker and ceiling keeper."""

import argparse
import json
import logging
import os
import time
from collections import defaultdict
from pathlib import Path

import httpx
from solana.rpc.types import TxOpts
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, create_account
from solders.transaction import Transaction
from spl.token.constants import TOKEN_PROGRAM_ID
from spl.token.instructions import (
    InitializeMintParams,
    MintToParams,
    create_idempotent_associated_token_account,
    initialize_mint,
    mint_to,
)
from spl.token.instructions import get_associated_token_address as ata

from engine.capped_pricing import bounded_mark, realized_volatility
from exchange.capped_market import PROGRAM, Market, devnet_rpc, manifest_path
from exchange.capped_options import ASSETS, SERIES_SPACE, USDC, VAULT_SPACE, CappedOptions
from exchange.devnet import DEVNET_GENESIS
from exchange.phoenix_gateway import PHOENIX_MAINNET_GENESIS

log = logging.getLogger(__name__)
DEFAULT_KEYS = Path(".keys/phoenix-maker")
UNIT_SIZE = 3


def load_key(path):
    return Keypair.from_json(Path(path).read_text())


def worker_key(role, path=None):
    if value := os.getenv("AEVRA_" + role + "_KEYPAIR"):
        return Keypair.from_json(value)
    if path is None:
        raise ValueError(f"Configure AEVRA_{role}_KEYPAIR or supply its file")
    return load_key(path)


def actor(root, name):
    path = root / (name + ".json")
    if path.exists():
        return load_key(path)
    key = Keypair()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(key.to_json())
    return key


def allocate(rpc, payer, address, size, owner):
    return create_account(
        CreateAccountParams(
            from_pubkey=payer,
            to_pubkey=address,
            lamports=rpc.get_minimum_balance_for_rent_exemption(size).value,
            space=size,
            owner=owner,
        )
    )


def send(rpc, payer, ixs, *signers):
    if str(rpc.get_genesis_hash().value) != DEVNET_GENESIS:
        raise RuntimeError("Devnet required")
    block = rpc.get_latest_blockhash().value
    tx = Transaction.new_signed_with_payer(ixs, payer.pubkey(), [payer, *signers], block.blockhash)
    sig = rpc.send_raw_transaction(
        bytes(tx), opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed")
    ).value
    status = rpc.confirm_transaction(sig, commitment="confirmed", sleep_seconds=1.5).value[0]
    if not status or status.err:
        raise RuntimeError(f"Transaction {sig} failed")
    return str(sig)


def phoenix(symbol):
    gateway = os.getenv("PHOENIX_GATEWAY_URL", "http://127.0.0.1:8091").rstrip("/")
    r = httpx.get(f"{gateway}/v1/markets/{symbol}", timeout=6)
    r.raise_for_status()
    snap = r.json()
    if (
        r.headers.get("X-Solana-Genesis") != PHOENIX_MAINNET_GENESIS
        or snap["symbol"] != symbol
        or snap["venue"] != "phoenix"
        or not 0 <= time.time() * 1000 - snap["timestamp_ms"] <= 60000
    ):
        raise ValueError("Invalid or stale Phoenix snapshot")
    spot = round(snap["oracle_price_usd"] * USDC)
    if spot <= 0:
        raise ValueError("Expected positive oracle")
    return spot, snap["timestamp_ms"] // 1000


def volatility(symbol):
    r = httpx.get(
        f"https://perp-api.phoenix.trade/v1/candles/{symbol}",
        params={"timeframe": "1h", "limit": 73},
        timeout=10,
    )
    r.raise_for_status()
    return realized_volatility(r.json(), int(time.time()))


def init(args):
    root = args.keys
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    payer = worker_key("PAYER", args.payer)
    maker, publisher, mint, vault = [
        actor(root, n) for n in ("maker", "publisher", "mint", "vault")
    ]
    c = CappedOptions(PROGRAM, vault.pubkey(), mint.pubkey())
    if manifest_path().exists() and json.loads(manifest_path().read_text())["vault"] != str(
        c.vault
    ):
        raise ValueError("Existing manifest belongs to another maker")
    rpc = devnet_rpc()
    if not rpc.get_account_info(c.vault).value:
        ma = ata(maker.pubkey(), c.mint)
        ix = [
            allocate(rpc, payer.pubkey(), c.mint, 82, TOKEN_PROGRAM_ID),
            initialize_mint(
                InitializeMintParams(6, TOKEN_PROGRAM_ID, c.mint, maker.pubkey(), None)
            ),
            allocate(rpc, payer.pubkey(), c.vault, VAULT_SPACE, PROGRAM),
            c.initialize(maker.pubkey(), publisher.pubkey()),
            create_idempotent_associated_token_account(payer.pubkey(), maker.pubkey(), c.mint),
            create_idempotent_associated_token_account(
                payer.pubkey(), c.custody(c.vault)[0], c.mint
            ),
            mint_to(
                MintToParams(TOKEN_PROGRAM_ID, c.mint, ma, maker.pubkey(), 1_000_000 * USDC, [])
            ),
            c.move_capital(maker.pubkey(), 1_000_000 * USDC),
        ]
        print("maker deposit", send(rpc, payer, ix, mint, vault, maker), flush=True)
    addresses = []
    for symbol in ASSETS:
        pairs = [actor(root, symbol + k) for k in ("-call", "-put")]
        exists = rpc.get_multiple_accounts([p.pubkey() for p in pairs]).value
        if not all(exists):
            spot, _ = phoenix(symbol)
            # Strike rounded to two significant digits and fixed for the life of these series.
            step = 10 ** max(0, len(str(spot)) - 2)
            strike = max(step, round(spot / step) * step)
            ixs, signers = [], []
            for i, (pair, account) in enumerate(zip(pairs, exists)):
                if not account:
                    ixs += [
                        allocate(rpc, payer.pubkey(), pair.pubkey(), SERIES_SPACE, PROGRAM),
                        c.create_series(pair.pubkey(), maker.pubkey(), symbol, strike, put=bool(i)),
                    ]
                    signers.append(pair)
            print(symbol, send(rpc, payer, ixs, maker, *signers), flush=True)
        addresses.extend(str(p.pubkey()) for p in pairs)
    config = {
        "program": str(PROGRAM),
        "genesis": DEVNET_GENESIS,
        "vault": str(c.vault),
        "mint": str(c.mint),
        "series": addresses,
    }
    manifest_path().write_text(json.dumps(config, indent=2) + "\n")


def issue_test_cash(args):
    m = Market()
    payer, maker = worker_key("PAYER", args.payer), worker_key("MAKER", args.keys / "maker.json")
    buyer = Pubkey.from_string(args.wallet)
    mint = m.client.mint
    if not 0 < args.units <= 100000:
        raise ValueError("Test token allocation must be 1–100000 units")
    return send(
        m.rpc,
        payer,
        [
            create_idempotent_associated_token_account(payer.pubkey(), buyer, mint),
            mint_to(
                MintToParams(
                    TOKEN_PROGRAM_ID, mint, ata(buyer, mint), maker.pubkey(), args.units * USDC, []
                )
            ),
        ],
        maker,
    )


def settle_touched(m, payer, rows, positions):
    touched = {row.address for row in rows if row.touched}
    for p in positions:
        if p.series not in touched:
            continue
        owner = Pubkey.from_string(p.buyer)
        try:
            yield send(
                m.rpc,
                payer,
                [
                    create_idempotent_associated_token_account(
                        payer.pubkey(), owner, m.client.mint
                    ),
                    m.client.close(
                        Pubkey.from_string(p.series),
                        Pubkey.from_string(p.address),
                        owner,
                        keeper=True,
                    ),
                ],
            )
        except Exception:
            log.exception("Settlement deferred for %s", p.address)


def tick(m, payer, maker, publisher, cache, symbols):
    now, free, _, rows = m.snapshot()
    positions = m.positions()
    for signature in settle_touched(m, payer, rows, positions):
        log.info("Ceiling settled %s", signature)
    held = defaultdict(int)
    for p in positions:
        held[p.series] += p.quantity
    results = {}
    for symbol in symbols:
        try:
            tick_rows = [s for s in rows if s.symbol == symbol]
            if not any(not s.touched for s in tick_rows):
                continue
            if symbol not in cache or time.time() >= cache[symbol][0]:
                cache[symbol] = (time.time() + 900, volatility(symbol))
            sigma = cache[symbol][1]
            spot, observed = phoenix(symbol)
            # Do not submit an observation ahead of the cluster clock.
            if observed > int(time.time()) - 1:
                time.sleep(1)
            ixs = []
            for s in tick_rows:
                if s.touched or observed <= s.observed:
                    continue
                mark, _ = bounded_mark(spot, s.strike, s.cap, sigma)
                key = Pubkey.from_string(s.address)
                ixs.append(m.client.observe(key, publisher.pubkey(), spot, mark, observed))
                if not s.cap or spot < s.cap:
                    # Price inventory risk as outstanding maker collateral grows relative to free cash.
                    utilization = held[s.address] * s.maximum / max(1, free)
                    spread = 0.01 + min(0.04, utilization / 10)
                    ask = min(s.maximum, max(1, round(mark * (1 + spread))))
                    size = max(0, UNIT_SIZE - held[s.address])
                    # Preserve the signed quote revision while its short-lived terms remain usable.
                    # Refresh once its price moves 1%, its size changes or 15 seconds remain.
                    lock = s.maximum - ask
                    capacity = min(size, free // lock) if lock else size
                    if (
                        s.revision
                        and s.expiry - observed > 15
                        and s.remaining == capacity
                        and abs(s.ask - ask) <= max(1, s.ask // 100)
                    ):
                        continue
                    ixs.append(
                        m.client.quote(
                            key,
                            maker.pubkey(),
                            ask,
                            size,
                            observed + 60,
                        )
                    )
            if ixs:
                signers = [publisher] + ([maker] if any(ix.data[0] == 5 for ix in ixs) else [])
                results[symbol] = send(m.rpc, payer, ixs, *signers)
        except Exception as exc:
            log.warning("%s unavailable: %s", symbol, exc)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["init", "tick", "run", "tokens", "keeper"])
    parser.add_argument("--payer", type=Path)
    parser.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    parser.add_argument("--symbols", nargs="+", choices=ASSETS, default=list(ASSETS))
    parser.add_argument("--wallet")
    parser.add_argument("--units", type=int, default=100)
    args = parser.parse_args()
    if args.mode == "init":
        return init(args)
    if args.mode == "tokens":
        return print(issue_test_cash(args))
    m = Market()
    if args.mode == "keeper":
        payer = worker_key("PAYER", args.payer)
        while True:
            try:
                print(list(settle_touched(m, payer, m.snapshot()[3], m.positions())), flush=True)
            except Exception:
                log.exception("Keeper cycle interrupted")
            time.sleep(10)
    payer, maker, publisher = (
        worker_key("PAYER", args.payer),
        worker_key("MAKER", args.keys / "maker.json"),
        worker_key("PUBLISHER", args.keys / "publisher.json"),
    )
    cache = {}
    while True:
        try:
            print(json.dumps(tick(m, payer, maker, publisher, cache, args.symbols)), flush=True)
        except Exception:
            if args.mode == "tick":
                raise
            log.exception("Maker cycle interrupted")
        if args.mode == "tick":
            break
        time.sleep(5)


if __name__ == "__main__":
    main()
