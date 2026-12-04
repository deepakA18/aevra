"""Provision and operate the Phoenix-priced Aevra devnet maker and ceiling keeper."""

import argparse
import fcntl
import json
import logging
import os
import time
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from solana.rpc.types import TxOpts
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, create_account
from solders.transaction import Transaction
from spl.token.constants import MULTISIG_LEN, TOKEN_PROGRAM_ID
from spl.token.instructions import (
    AuthorityType,
    InitializeMintParams,
    InitializeMultisigParams,
    MintToParams,
    SetAuthorityParams,
    create_idempotent_associated_token_account,
    initialize_mint,
    initialize_multisig,
    mint_to,
    set_authority,
)
from spl.token.instructions import get_associated_token_address as ata

from engine.capped_pricing import (
    RETURN_HOURS,
    Series,
    bounded_mark,
    candle_window,
    model_volatility,
    realized_volatility,
    strike_ladder,
)
from exchange import usda_faucet as faucet
from exchange.capped_market import PROGRAM, Market, devnet_rpc, manifest_path, owned
from exchange.capped_options import (
    ASSETS,
    SERIES_SPACE,
    USDC,
    VAULT_SPACE,
    CappedOptions,
    quote_capacity,
)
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
        bytes(tx),
        opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed", skip_confirmation=True),
    ).value
    status = rpc.confirm_transaction(sig, commitment="confirmed", sleep_seconds=1.5).value[0]
    if not status or status.err:
        raise RuntimeError(f"Transaction {sig} failed")
    return str(sig)


def phoenix(symbol, *, mark=False):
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
    spot = round(snap["mark_price_usd" if mark else "oracle_price_usd"] * USDC)
    if spot <= 0:
        raise ValueError("Expected positive oracle")
    return spot, snap["timestamp_ms"] // 1000


def hourly_candles(symbol, as_of):
    start, end = candle_window(as_of)
    r = httpx.get(
        f"https://perp-api.phoenix.trade/v1/candles/{symbol}",
        params={
            "timeframe": "1h",
            "startTime": start,
            "endTime": end - 1,
            "limit": RETURN_HOURS + 1,
        },
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def volatility(symbol, as_of):
    return model_volatility(symbol, realized_volatility(hourly_candles(symbol, as_of), as_of))


def cached_model_volatility(symbol, observed, cache):
    # Anchor both workers to the fixing's UTC quarter-hour, including across restarts.
    epoch = observed // 900 * 900
    if symbol not in cache or cache[symbol][0] != epoch:
        cache[symbol] = (epoch, volatility(symbol, epoch))
    return cache[symbol][1]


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
    save_listings(config, addresses)


def save_listings(deployment, addresses):
    path = manifest_path()
    # Lock the persistent directory; the manifest inode changes on atomic replace.
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        current = json.loads(path.read_text()) if path.exists() else dict(deployment)
        if any(current[k] != deployment[k] for k in ("program", "genesis", "mint", "vault")):
            raise ValueError("Deployment changed during provisioning")
        current["series"] = list(dict.fromkeys([*current["series"], *addresses]))
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
            json.dump(current, out, indent=2)
            out.write("\n")
            os.fchmod(out.fileno(), 0o644)
        os.replace(out.name, path)
    finally:
        os.close(directory)


def expand(args):
    m = Market()
    payer = worker_key("PAYER", args.payer)
    maker = worker_key("MAKER", args.keys / "maker.json")
    rows = m.snapshot()[3]
    for symbol in args.symbols:
        listed = [s for s in rows if s.symbol == symbol]
        if not listed:
            raise ValueError(f"Initialize {symbol} before expanding")
        existing = {(s.strike, s.cap) for s in listed}
        for strike in strike_ladder(listed[0].strike):
            caps = [cap for cap in (2 * strike, 0) if (strike, cap) not in existing]
            if not caps:
                continue
            keys = [
                actor(args.keys, f"{symbol}-{strike}-{'call' if cap else 'put'}") for cap in caps
            ]
            accounts = m.rpc.get_multiple_accounts([k.pubkey() for k in keys]).value
            ixs, signers = [], []
            for key, cap, account in zip(keys, caps, accounts, strict=True):
                if account:
                    s = Series.decode(key.pubkey(), owned(account), m.client.vault)
                    if (s.symbol, s.strike, s.cap) != (symbol, strike, cap):
                        raise ValueError("Series account has different terms")
                else:
                    ixs.extend(
                        [
                            allocate(m.rpc, payer.pubkey(), key.pubkey(), SERIES_SPACE, PROGRAM),
                            m.client.create_series(
                                key.pubkey(), maker.pubkey(), symbol, strike, put=not cap
                            ),
                        ]
                    )
                    signers.append(key)
            if ixs:
                print(symbol, strike, send(m.rpc, payer, ixs, maker, *signers), flush=True)
            save_listings(m.config, [str(k.pubkey()) for k in keys])


def quote_batches(ixs):
    # Keep a contract's observation and quote atomic inside a legacy Solana packet.
    batch = []
    for _, group in groupby(ixs, key=lambda ix: ix.accounts[0].pubkey):
        pair = list(group)
        if len(batch) + len(pair) > 8:
            yield batch
            batch = []
        batch.extend(pair)
    if batch:
        yield batch


def enable_faucet(args):
    m = Market()
    c = m.client
    payer, maker = worker_key("PAYER", args.payer), worker_key("MAKER", args.keys / "maker.json")
    authority = faucet.mint_authority(m.rpc.get_account_info(c.mint).value)
    if faucet.enabled(c, m.rpc.get_account_info(authority).value):
        from engine.prop_inventory import ensure_quota

        ensure_quota(m, c, authority, maker, payer, 1000 * USDC, True)
        return f"USDA faucet enabled: {authority}"
    if authority != maker.pubkey():
        raise ValueError("Configured maker must be the current mint authority")
    multisig = Keypair()
    setup = [
        allocate(m.rpc, payer.pubkey(), multisig.pubkey(), MULTISIG_LEN, TOKEN_PROGRAM_ID),
        initialize_multisig(
            InitializeMultisigParams(
                TOKEN_PROGRAM_ID, multisig.pubkey(), 1, [maker.pubkey(), faucet.faucet_signer(c)]
            )
        ),
        set_authority(
            SetAuthorityParams(
                TOKEN_PROGRAM_ID,
                c.mint,
                AuthorityType.MINT_TOKENS,
                maker.pubkey(),
                [],
                multisig.pubkey(),
            )
        ),
    ]
    from engine.prop_inventory import prefund

    setup += prefund(m.rpc, payer.pubkey(), faucet.quota_address(c), 80)
    setup.append(
        faucet.configure(
            c,
            multisig.pubkey(),
            maker.pubkey(),
            payer.pubkey(),
            1000 * USDC,
            100000 * USDC,
            legacy=True,
        )
    )
    # Refuse to hand over authority unless the deployed code can actually claim.
    receipt = m.rpc.get_account_info(faucet.receipt_address(c, payer.pubkey())).value
    rent = m.rpc.get_minimum_balance_for_rent_exemption(faucet.RECEIPT_SIZE).value
    claim = faucet.claim_instructions(c, payer.pubkey(), multisig.pubkey(), receipt, rent)
    block = m.rpc.get_latest_blockhash().value
    probe = Transaction.new_signed_with_payer(
        setup + claim, payer.pubkey(), [payer, multisig, maker], block.blockhash
    )
    result = m.rpc.simulate_transaction(probe, sig_verify=True, commitment="confirmed").value
    if result.err:
        raise RuntimeError(f"USDA activation simulation failed: {result.err}")
    return send(m.rpc, payer, setup, multisig, maker)


def issue_test_cash(args):
    m = Market()
    payer, maker = worker_key("PAYER", args.payer), worker_key("MAKER", args.keys / "maker.json")
    buyer = Pubkey.from_string(args.wallet)
    mint = m.client.mint
    authority = faucet.mint_authority(m.rpc.get_account_info(mint).value)
    signers = [] if authority == maker.pubkey() else [maker.pubkey()]
    if not 0 < args.units <= 100000:
        raise ValueError("Test token allocation must be 1–100000 units")
    return send(
        m.rpc,
        payer,
        [
            create_idempotent_associated_token_account(payer.pubkey(), buyer, mint),
            mint_to(
                MintToParams(
                    TOKEN_PROGRAM_ID, mint, ata(buyer, mint), authority, args.units * USDC, signers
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


def inventory_quote(mark, maximum, delta, book_delta, held):
    """Price an entry by its effect on absolute book delta, measured in underlying units."""
    size = max(0, UNIT_SIZE - held)
    if mark >= maximum:
        return maximum, 0
    spread_bps = 100
    if book_delta and delta:
        change = abs(book_delta + delta) - abs(book_delta)
        if change < 0:
            # One standing ask can fill in lots. Discount only the risk-reducing lots.
            for n in range(2, size + 1):
                if abs(book_delta + n * delta) >= abs(book_delta + (n - 1) * delta):
                    size = n - 1
                    break
        weight = min(1.0, abs(book_delta) / UNIT_SIZE)
        spread_bps += round((75 if change < 0 else 400) * weight * max(-1.0, min(1.0, change)))
    ask = (mark * (10000 + spread_bps) + 9999) // 10000
    return min(maximum, max(1, ask)), size


def tick(m, payer, maker, publisher, cache, symbols):
    now, free, _, rows = m.snapshot()
    positions = m.positions()
    for signature in settle_touched(m, payer, [s for s in rows if s.symbol in symbols], positions):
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
            spot, observed = phoenix(symbol)
            if now > observed + 60:
                continue
            # Do not submit an observation ahead of the cluster clock.
            if observed > int(time.time()) - 1:
                time.sleep(1)
            live = [s for s in tick_rows if not s.touched]
            needs_model = [s for s in live if not s.cap or spot < s.cap]
            values = {s.address: (s.maximum, 0.0) for s in live if s.cap and spot >= s.cap}
            if needs_model:
                try:
                    sigma = cached_model_volatility(symbol, observed, cache)
                    modeled = {
                        s.address: bounded_mark(spot, s.strike, s.cap, sigma) for s in needs_model
                    }
                    values.update(modeled)
                except (httpx.HTTPError, ArithmeticError, ValueError, KeyError, TypeError) as exc:
                    log.warning("%s model inputs unavailable: %s", symbol, exc)
                    # Only terminal fixings can proceed without the whole book's model deltas.
            book_delta = sum(held[address] * delta for address, (_, delta) in values.items())
            ixs = []
            for s in tick_rows:
                if s.address not in values or observed < s.observed:
                    continue
                mark, delta = values[s.address]
                key = Pubkey.from_string(s.address)
                if observed > s.observed:
                    ixs.append(m.client.observe(key, publisher.pubkey(), spot, mark, observed))
                elif s.spot != spot:
                    continue
                else:
                    mark = max(s.mark, s.intrinsic())
                if not s.cap or spot < s.cap:
                    ask, size = inventory_quote(mark, s.maximum, delta, book_delta, held[s.address])
                    if (symbol == "SOL" and getattr(m, "config", {}).get("covered")) or any(
                        pool["market"] == symbol
                        for pool in getattr(m, "config", {}).get("prop_pools", {}).values()
                    ):
                        # Continue publishing for legacy holders while moving new fills to LP pools.
                        size = 0
                    capacity = quote_capacity(s.strike, s.cap, ask, free, size)
                    if (
                        s.revision
                        and (s.expiry - max(now, observed) > 15 or s.expiry == observed + 60)
                        and s.remaining == capacity
                        and (not capacity or s.ask > mark)
                        and abs(s.ask - ask) <= s.ask // 2000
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
            for batch in quote_batches(ixs):
                signers = [
                    signer
                    for tag, signer in ((4, publisher), (5, maker))
                    if any(ix.data[0] == tag for ix in batch)
                ]
                results[symbol] = send(m.rpc, payer, batch, *signers)
        except Exception as exc:
            log.warning("%s unavailable: %s", symbol, exc)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=["init", "expand", "tick", "run", "tokens", "keeper", "enable-faucet"]
    )
    parser.add_argument("--payer", type=Path)
    parser.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    parser.add_argument("--symbols", nargs="+", choices=ASSETS, default=list(ASSETS))
    parser.add_argument("--wallet")
    parser.add_argument("--units", type=int, default=100)
    args = parser.parse_args()
    if args.mode == "init":
        return init(args)
    if args.mode == "expand":
        return expand(args)
    if args.mode == "enable-faucet":
        return print(enable_faucet(args))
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
