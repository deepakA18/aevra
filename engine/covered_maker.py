"""Provision SOL LP pools and run independent Phoenix publisher and quoting processes."""

import argparse
import fcntl
import json
import logging
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from base58 import b58encode
from solana.rpc.types import MemcmpOpts
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata

from engine.capped_maker import (
    DEFAULT_KEYS,
    actor,
    allocate,
    cached_model_volatility,
    phoenix,
    quote_batches,
    send,
    worker_key,
)
from engine.capped_pricing import bounded_mark
from exchange.capped_market import PROGRAM, Market, manifest_path, owned
from exchange.capped_options import SERIES_SPACE
from exchange.covered_market import listings, read_pool
from exchange.covered_options import (
    MAX_POSITIONS,
    MEMBER_SPACE,
    POOL_SPACE,
    SOL,
    CoveredClient,
    CoveredSeries,
    PoolState,
)


def mark_for(side, spot, strike, vol):
    put, _ = bounded_mark(spot, strike, 0, vol)
    if side == "put":
        return put
    # Zero-rate USD call/put parity, converted to native units at this fixing.
    return min(SOL, max(0, put + spot - strike) * SOL // spot)


def covered_ask(mark, close, maximum):
    return min(maximum, close + max(1, (mark + 99) // 100))


def provision(m, payer, maker, publisher, root):
    path = manifest_path()
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_EX)
        config = json.loads(path.read_text())
        if config["vault"] != str(m.client.vault):
            raise ValueError("Legacy desk changed")
        strikes = sorted({s.strike for s in m.snapshot()[3] if s.symbol == "SOL"})
        if not strikes or len(strikes) > 90:
            raise ValueError("Expected an initialized SOL ladder of up to 90 strikes")
        covered = {}
        for side, mint in (("call", WRAPPED_SOL_MINT), ("put", m.client.mint)):
            vault = actor(root, f"covered-{side}-vault")
            c = CoveredClient(PROGRAM, vault.pubkey(), mint)
            existing = config.get("covered", {}).get(side)
            if existing and existing["vault"] != str(c.vault):
                raise ValueError("Pilot is already configured with different keys")
            account = m.rpc.get_account_info(c.vault).value
            if not account:
                send(
                    m.rpc,
                    payer,
                    [
                        allocate(m.rpc, payer.pubkey(), c.vault, POOL_SPACE, PROGRAM),
                        c.init_pool(m.client.vault, maker.pubkey(), publisher),
                        ensure_ata(payer.pubkey(), c.custody(c.vault)[0], mint),
                    ],
                    maker,
                    vault,
                )
            else:
                data = owned(account)
                PoolState.decode(c, data)
                if data[8:40] != bytes(maker.pubkey()) or data[72:104] != bytes(publisher):
                    raise ValueError("Pool authorities differ")
            series_keys = [actor(root, f"covered-{side}-{strike}") for strike in strikes]
            addresses = [k.pubkey() for k in series_keys]
            accounts = m.rpc.get_multiple_accounts(addresses).value
            missing = []
            for strike, series, account in zip(strikes, series_keys, accounts, strict=True):
                if account:
                    if CoveredSeries.read(c, series.pubkey(), owned(account)).strike != strike:
                        raise ValueError("Pilot strike changed")
                else:
                    missing.append((strike, series))
            for start in range(0, len(missing), 3):
                batch = missing[start : start + 3]
                ixs = []
                for strike, series in batch:
                    ixs.extend(
                        [
                            allocate(m.rpc, payer.pubkey(), series.pubkey(), SERIES_SPACE, PROGRAM),
                            c.list_strike(series.pubkey(), maker.pubkey(), strike),
                        ]
                    )
                signature = send(m.rpc, payer, ixs, maker, *(s for _, s in batch))
                print(
                    f"Confirmed {side} strikes {start + len(batch)}/{len(missing)}: {signature}",
                    flush=True,
                )
            covered[side] = dict(vault=str(c.vault), series=[str(key) for key in addresses])
        config["covered"] = covered
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
            json.dump(config, out, indent=2)
            out.write("\n")
            os.fchmod(out.fileno(), 0o644)
        os.replace(out.name, path)
    finally:
        os.close(dir_fd)


def tick(m, role, payer, signer, cache):
    if not listings(m):
        raise ValueError("Provision the SOL pilot first")
    if role == "publisher":
        spot, observed = phoenix("SOL")
        vol = cached_model_volatility("SOL", observed, cache)
    for side in listings(m):
        view = read_pool(m, side)
        instructions = []
        for s in view.series.values():
            key = Pubkey.from_string(s.address)
            if role == "publisher":
                if observed > s.observed:
                    instructions.append(
                        view.client.observe(
                            key,
                            signer.pubkey(),
                            spot,
                            mark_for(side, spot, s.strike, vol),
                            observed,
                        )
                    )
            elif 0 < s.observed <= view.now < s.observed + 55:
                ask = covered_ask(s.mark, s.gross_close_price, s.maximum)
                lock = s.maximum - ask
                size = min(3, view.state.free // lock if lock else 3)
                if (
                    ask <= s.gross_close_price
                    or not view.state.shares
                    or view.state.head != view.state.tail
                    or view.state.live >= MAX_POSITIONS
                ):
                    size = 0
                if (s.ask, s.remaining) != (ask, size) or (size and s.expiry <= view.now + 15):
                    instructions.append(
                        view.client.quote(key, signer.pubkey(), ask, size, s.observed + 60)
                    )
        for batch in quote_batches(instructions):
            send(m.rpc, payer, batch, signer)


def redeem_head(m, view, payer):
    state, c = view.state, view.client
    if state.head == state.tail:
        return
    filters = [
        MEMBER_SPACE,
        MemcmpOpts(offset=0, bytes=b58encode((5).to_bytes(8, "little")).decode()),
        MemcmpOpts(offset=8, bytes=str(c.vault)),
        MemcmpOpts(offset=88, bytes=b58encode(state.head.to_bytes(8, "little")).decode()),
    ]
    positions = m.positions(series_keys=view.series) if state.live else []
    nav = view.equity(positions)
    if nav is None:
        return
    for item in m.rpc.get_program_accounts(PROGRAM, filters=filters).value:
        owner = Pubkey.from_bytes(owned(item.account)[40:72])
        _, shares, _ = c.member_state(owner, item.account)
        if not shares or c.member(owner) != item.pubkey:
            continue
        if shares * nav // state.shares <= state.free and (shares < state.shares or not state.live):
            send(
                m.rpc,
                payer,
                [ensure_ata(payer.pubkey(), owner, c.mint), c.move_shares(owner, positions)],
            )
        return


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("role", choices=["init", "publisher", "maker", "keeper"])
    p.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    p.add_argument("--payer", type=Path)
    args = p.parse_args()
    payer = worker_key("PAYER", args.payer or args.keys / "worker-payer.json")
    m = Market()
    role = "publisher" if args.role == "publisher" else "maker"
    signer = (
        None if args.role == "keeper" else worker_key(role.upper(), args.keys / (role + ".json"))
    )
    if args.role == "init":
        # Reuse the independent publisher public key pinned in the original desk.
        data = owned(m.rpc.get_account_info(m.client.vault).value)
        return provision(m, payer, signer, Pubkey.from_bytes(data[72:104]), args.keys)
    cache = {}
    while True:
        try:
            if args.role == "keeper":
                for side in listings(m):
                    redeem_head(m, read_pool(m, side), payer)
            else:
                tick(m, role, payer, signer, cache)
        except Exception:
            logging.exception("SOL pilot %s update failed", role)
        time.sleep(5)


if __name__ == "__main__":
    main()
