"""Provision isolated devnet maker inventory using the desk's existing strikes."""

import fcntl
import json
import os
import struct
from contextlib import ExitStack
from tempfile import NamedTemporaryFile

from solders.system_program import ID as SYSTEM
from solders.system_program import TransferParams, transfer
from spl.token.constants import MINT_LEN, MULTISIG_LEN, TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import (
    InitializeMintParams,
    InitializeMultisigParams,
    MintToParams,
    SyncNativeParams,
    initialize_mint,
    initialize_multisig,
    mint_to,
    sync_native,
)
from spl.token.instructions import (
    create_idempotent_associated_token_account as ensure_ata,
)
from spl.token.instructions import (
    get_associated_token_address as ata,
)

from engine.capped_maker import actor, allocate, send
from engine.capped_pricing import strike_ladder
from exchange import usda_faucet as faucet
from exchange.capped_market import PROGRAM, manifest_path, owned
from exchange.capped_options import SERIES_SPACE, CappedOptions
from exchange.covered_options import CoveredSeries, Inventory, PropClient


def prefund(rpc, payer, key, space):
    account = rpc.get_account_info(key).value
    if account and (account.owner != SYSTEM or account.data):
        raise ValueError(f"Account already initialized: {key}")
    rent = rpc.get_minimum_balance_for_rent_exemption(space).value
    needed = rent - (account.lamports if account else 0)
    return (
        [transfer(TransferParams(from_pubkey=payer, to_pubkey=key, lamports=needed))]
        if needed > 0
        else []
    )


def ensure_quota(m, c, authority, maker, payer, amount, legacy):
    key = faucet.quota_address(c)
    account = m.rpc.get_account_info(key).value
    cap = amount * 100
    if not account or account.owner == SYSTEM:
        send(
            m.rpc,
            payer,
            [
                *prefund(m.rpc, payer.pubkey(), key, 80),
                faucet.configure(
                    c, authority, maker.pubkey(), payer.pubkey(), amount, cap, legacy=legacy
                ),
            ],
            maker,
        )
    else:
        data = owned(account)
        if (
            len(data) != 80
            or int.from_bytes(data[:8], "little") != 7
            or data[8:40] != bytes(c.mint)
            or struct.unpack_from("<2Q", data, 40) != (amount, cap)
            or int.from_bytes(data[72:80], "little") != legacy
        ):
            raise ValueError(f"Faucet configuration differs for {c.mint}")


def collateral(m, maker, payer, root, symbol):
    decimals = 8 if symbol in ("BTC", "ETH") else 6
    if symbol == "SOL":
        return WRAPPED_SOL_MINT, 9, None
    mint = actor(root, "prop-mint-" + symbol)
    auth = actor(root, "prop-mint-authority-" + symbol)
    c = CappedOptions(PROGRAM, m.client.vault, mint.pubkey())
    if not m.rpc.get_account_info(c.mint).value:
        send(
            m.rpc,
            payer,
            [
                allocate(m.rpc, payer.pubkey(), auth.pubkey(), MULTISIG_LEN, TOKEN_PROGRAM_ID),
                initialize_multisig(
                    InitializeMultisigParams(
                        TOKEN_PROGRAM_ID,
                        auth.pubkey(),
                        1,
                        [maker.pubkey(), faucet.faucet_signer(c)],
                    )
                ),
                allocate(m.rpc, payer.pubkey(), c.mint, MINT_LEN, TOKEN_PROGRAM_ID),
                initialize_mint(
                    InitializeMintParams(decimals, TOKEN_PROGRAM_ID, c.mint, auth.pubkey(), None)
                ),
            ],
            auth,
            mint,
        )
    if faucet.mint_authority(
        m.rpc.get_account_info(c.mint).value, decimals
    ) != auth.pubkey() or not faucet.enabled(c, m.rpc.get_account_info(auth.pubkey()).value):
        raise ValueError("Unexpected test mint authority")
    return c.mint, decimals, auth.pubkey()


def initialize_pool(m, c, payer, maker, authority, units):
    owner = maker.pubkey()
    account = m.rpc.get_account_info(c.vault).value
    if account and account.owner != SYSTEM:
        Inventory.decode(c, owned(account))
        return  # Creation and initial inventory transfer commit together.
    amount = units * 10**c.decimals
    treasury = ata(owner, c.mint)
    ixs = [
        *prefund(m.rpc, payer.pubkey(), c.vault, 176),
        c.initialize_inventory(owner, payer.pubkey()),
        ensure_ata(payer.pubkey(), c.custody(c.vault)[0], c.mint),
        ensure_ata(payer.pubkey(), owner, c.mint),
    ]
    balance_account = m.rpc.get_account_info(treasury).value
    balance = m.rpc.get_token_account_balance(treasury).value if balance_account else None
    deficit = max(0, amount - (int(balance.amount) if balance else 0))
    if deficit and c.mint == WRAPPED_SOL_MINT:
        ixs.extend(
            [
                transfer(
                    TransferParams(from_pubkey=payer.pubkey(), to_pubkey=treasury, lamports=deficit)
                ),
                sync_native(SyncNativeParams(TOKEN_PROGRAM_ID, treasury)),
            ]
        )
    elif deficit:
        ixs.append(
            mint_to(MintToParams(TOKEN_PROGRAM_ID, c.mint, treasury, authority, deficit, [owner]))
        )
    ixs.append(c.move_capital(owner, amount))
    send(m.rpc, payer, ixs, maker)


def provision(m, payer, maker, root, symbols, sol_units):
    path = manifest_path()
    with ExitStack() as cleanup:
        lock = os.open(path.parent, os.O_RDONLY)
        cleanup.callback(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        config = json.loads(path.read_text())
        if config["vault"] != str(m.client.vault):
            raise ValueError("Desk changed")
        rows = m.snapshot()[3]
        usda_auth = faucet.mint_authority(m.rpc.get_account_info(m.client.mint).value)
        if not faucet.enabled(m.client, m.rpc.get_account_info(usda_auth).value):
            raise ValueError("Enable the USDA mint faucet first")
        ensure_quota(m, m.client, usda_auth, maker, payer, 1000 * 10**6, True)
        faucets = config.setdefault("faucets", {})
        faucets["USDA"] = dict(mint=str(m.client.mint), amount=1000 * 10**6, decimals=6)
        pools = config.setdefault("prop_pools", {})
        for symbol in symbols:
            strikes = sorted({s.strike for s in rows if s.symbol == symbol})
            if not strikes or len(strikes) > 90:
                raise ValueError(f"Expected 1 to 90 listed strikes for {symbol}")
            if symbol == "BTC" and len(strikes) == 1:
                ladder = strike_ladder(strikes[0])
                strikes = sorted({ladder[0], ladder[3], strikes[0]})
            mint, decimals, authority = collateral(m, maker, payer, root, symbol)
            feed = actor(root, "feed-" + symbol).pubkey()
            for side in ("call", "put"):
                call = side == "call"
                c = PropClient(
                    PROGRAM,
                    m.client.vault,
                    mint if call else m.client.mint,
                    symbol,
                    call,
                    decimals if call else 6,
                    feed,
                )
                if call and authority:
                    grant = 10**decimals // 10 if symbol == "BTC" else 10**decimals
                    ensure_quota(m, c, authority, maker, payer, grant, False)
                    faucets[c.token_label] = dict(mint=str(mint), amount=grant, decimals=decimals)
                target = (
                    (sol_units if symbol == "SOL" else 2 if symbol == "BTC" else 10)
                    if call
                    else (1_000_000 if symbol == "BTC" else 50_000)
                )
                existing = pools.get(f"{symbol}:{side}")
                keys = [actor(root, f"prop-{symbol}-{side}-{strike}") for strike in strikes]
                spec = dict(
                    vault=str(c.vault),
                    mint=str(c.mint),
                    feed=str(feed),
                    market=symbol,
                    side=side,
                    decimals=c.decimals,
                    series=[str(k.pubkey()) for k in keys],
                )
                if existing and existing != spec:
                    raise ValueError(f"Existing {symbol} {side} configuration differs")
                initialize_pool(m, c, payer, maker, authority if call else usda_auth, target)
                accounts = m.rpc.get_multiple_accounts([k.pubkey() for k in keys]).value
                missing = []
                for key, strike, account in zip(keys, strikes, accounts, strict=True):
                    if account:
                        if CoveredSeries.read(c, key.pubkey(), owned(account)).strike != strike:
                            raise ValueError("Existing strike differs")
                    else:
                        missing.append((key, strike))
                for i in range(0, len(missing), 3):
                    batch = missing[i : i + 3]
                    ixs = []
                    for key, strike in batch:
                        ixs.extend(
                            [
                                allocate(
                                    m.rpc, payer.pubkey(), key.pubkey(), SERIES_SPACE, PROGRAM
                                ),
                                c.list_strike(key.pubkey(), maker.pubkey(), strike),
                            ]
                        )
                    send(m.rpc, payer, ixs, maker, *(k for k, _ in batch))
                pools[f"{symbol}:{side}"] = spec
            # Publish only a fully provisioned pair. A retry reuses the same accounts.
            with NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
                json.dump(config, out, indent=2)
                out.write("\n")
                os.fchmod(out.fileno(), 0o644)
            os.replace(out.name, path)
            print(f"Confirmed {symbol} call and put inventory", flush=True)
