"""Provision devnet maker inventory and publish independent Phoenix prices and quotes."""

import argparse
import asyncio
import fcntl
import json
import logging
import os
import time
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from base58 import b58encode
from solana.rpc.types import MemcmpOpts, TxOpts
from solders.pubkey import Pubkey
from solders.transaction import Transaction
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
from engine.capped_pricing import bounded_mark_at_exponent, pricing_exponent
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
    Inventory,
    PoolState,
)


def mark_for(side, spot, strike, vol, unit=SOL):
    return settlement_mark(side, spot, strike, pricing_exponent(vol), unit)


def settlement_mark(side, spot, strike, beta, unit):
    put, _ = bounded_mark_at_exponent(spot, strike, 0, beta)
    if side == "put":
        return put
    # Zero-rate USD call/put parity, converted to native units at this fixing.
    return min(unit, max(0, put + spot - strike) * unit // spot)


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


def inventory_quote(s, state):
    total = state.free + state.locked
    utilization = 100 * state.locked // total if total else 100
    # Increase the markup from 1% to 5% as inventory or position slots fill.
    pressure = max(utilization, 100 * state.live // MAX_POSITIONS)
    spread_bps = 100 + min(400, max(0, pressure - 50) * 12)
    ask = min(s.maximum, s.gross_close_price + max(1, (s.mark * spread_bps + 9999) // 10000))
    if (
        state.live >= MAX_POSITIONS
        or not total
        or not state.available
        or ask <= s.gross_close_price
    ):
        return ask, 0
    contribution = s.maximum - ask
    return ask, min(3, state.available // contribution if contribution else 3)


def tick(m, role, payer, signer, cache, symbol="SOL", prop=False):
    if not listings(m):
        raise ValueError("Provision the SOL pilot first")
    if role == "publisher":
        spot, observed = phoenix(symbol, mark=True) if prop else phoenix(symbol)
        vol = cached_model_volatility(symbol, observed, cache)
    for pool_key, spec in listings(m).items():
        if spec.get("market", "SOL") != symbol or ("market" in spec) != prop:
            continue
        side = spec.get("side", pool_key)
        view = read_pool(m, pool_key)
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
                            mark_for(side, spot, s.strike, vol, 10**view.client.decimals),
                            observed,
                        )
                    )
            elif 0 < s.observed <= view.now < s.observed + 55:
                if isinstance(view.state, Inventory):
                    ask, size = inventory_quote(s, view.state)
                    if (s.ask, s.remaining) != (ask, size) or (size and s.expiry <= view.now + 15):
                        instructions.append(
                            view.client.quote(key, signer.pubkey(), ask, size, s.observed + 60)
                        )
                    continue
                ask = covered_ask(s.mark, s.gross_close_price, s.maximum)
                lock = s.maximum - ask
                size = min(3, view.state.free // lock if lock else 3)
                if (
                    ask <= s.gross_close_price
                    or f"SOL:{side}" in m.config.get("prop_pools", {})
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


def bot_tick(m, payer, maker, feed, cache, symbol):
    """Publish a fixing and its executable ask atomically for each updated strike."""
    views = [read_pool(m, f"{symbol}:{side}") for side in ("call", "put")]
    spot, observed = phoenix(symbol, mark=True)
    # Phoenix timestamps are wall time; devnet may reach the same second slightly later.
    ahead = observed - max(v.now for v in views)
    if ahead > 0:
        if ahead > 12:
            raise ValueError(f"{symbol} fixing leads the devnet clock by {ahead}s")
        time.sleep(ahead + 1)
    if max(v.now for v in views) - observed >= 50:
        return
    vol = cached_model_volatility(symbol, observed, cache)
    instructions = []
    for side, view in zip(("call", "put"), views, strict=True):
        c = view.client
        if c.feed != feed.pubkey():
            raise ValueError(f"Publisher does not match the {symbol} pool")
        for old in view.series.values():
            key = Pubkey.from_string(old.address)
            s = old
            if observed > old.observed:
                mark = mark_for(side, spot, old.strike, vol, 10**c.decimals)
                s = replace(old, spot=spot, mark=mark, observed=observed)
                instructions.append(c.observe(key, feed.pubkey(), spot, mark, observed))
            ask, size = inventory_quote(s, view.state)
            if s is not old or (
                (ask, size) != (s.ask, s.remaining) and s.observed <= view.now < s.observed + 55
            ):
                instructions.append(c.quote(key, maker.pubkey(), ask, size, s.observed + 60))
    if not instructions:
        return
    # One blockhash per fixing; confirmation is batched to keep the whole ladder fresh.
    block = m.rpc.get_latest_blockhash().value
    signatures = []
    for batch in quote_batches(instructions):
        signers = [payer, maker]
        if any(ix.data[0] == 4 for ix in batch):
            signers.append(feed)
        tx = Transaction.new_signed_with_payer(batch, payer.pubkey(), signers, block.blockhash)
        signatures.append(
            m.rpc.send_raw_transaction(
                bytes(tx),
                opts=TxOpts(
                    skip_confirmation=True, skip_preflight=False, preflight_commitment="confirmed"
                ),
            ).value
        )
    for _ in range(20):
        statuses = m.rpc.get_signature_statuses(signatures).value
        if any(s and s.err for s in statuses):
            raise RuntimeError(f"{symbol} quote transaction rejected")
        if all(
            s and str(s.confirmation_status).endswith(("Confirmed", "Finalized")) for s in statuses
        ):
            return
        time.sleep(1)
    raise RuntimeError(f"{symbol} quotes await confirmation")


async def market_worker(symbol, role, payer, signer, prop, feed=None):
    cache = {}
    market = await asyncio.to_thread(Market)
    while True:
        try:
            if role == "bot":
                await asyncio.to_thread(bot_tick, market, payer, signer, feed, cache, symbol)
            else:
                await asyncio.to_thread(tick, market, role, payer, signer, cache, symbol, prop)
        except Exception:
            logging.exception("%s %s update failed", symbol, role)
        await asyncio.sleep(20 if role == "bot" else 5)


async def run_workers(m, role, payer, signer, root):
    workers = []
    if role != "bot" and m.config.get("covered"):
        workers.append(market_worker("SOL", role, payer, signer, False))
    for symbol in sorted({s["market"] for s in m.config.get("prop_pools", {}).values()}):
        authority = (
            worker_key("PUBLISHER_" + symbol, root / f"feed-{symbol}.json")
            if role == "publisher"
            else signer
        )
        feed = (
            worker_key("PUBLISHER_" + symbol, root / f"feed-{symbol}.json")
            if role == "bot"
            else None
        )
        workers.append(market_worker(symbol, role, payer, authority, True, feed))
    if not workers:
        raise ValueError("No markets configured")
    await asyncio.gather(*workers)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("role", choices=["bot", "init-prop", "init", "publisher", "maker", "keeper"])
    p.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    p.add_argument("--payer", type=Path)
    from exchange.capped_options import ASSETS

    p.add_argument(
        "--markets", nargs="+", choices=ASSETS, default=["BTC", "SOL", "ETH", "GOLD", "NVDA"]
    )
    p.add_argument("--sol-inventory", type=int, help="Whole devnet SOL for the new call pool")
    args = p.parse_args()
    payer = worker_key("PAYER", args.payer or args.keys / "worker-payer.json")
    m = Market()
    role = "publisher" if args.role == "publisher" else "maker"
    signer = (
        None if args.role == "keeper" else worker_key(role.upper(), args.keys / (role + ".json"))
    )
    if args.role == "init-prop":
        from engine.prop_inventory import provision as provision_inventory

        if "SOL" in args.markets and (not args.sol_inventory or args.sol_inventory < 1):
            p.error("--sol-inventory must be positive when provisioning SOL")
        return provision_inventory(m, payer, signer, args.keys, args.markets, args.sol_inventory)
    if args.role == "init":
        # Reuse the independent publisher public key pinned in the original desk.
        data = owned(m.rpc.get_account_info(m.client.vault).value)
        return provision(m, payer, signer, Pubkey.from_bytes(data[72:104]), args.keys)
    if args.role != "keeper":
        return asyncio.run(run_workers(m, args.role, payer, signer, args.keys))
    while True:
        try:
            if args.role == "keeper":
                for side in m.config.get("covered", {}):
                    redeem_head(m, read_pool(m, side), payer)
        except Exception:
            logging.exception("SOL pilot %s update failed", role)
        time.sleep(5)


if __name__ == "__main__":
    main()
