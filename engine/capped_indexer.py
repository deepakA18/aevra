"""Backfill and follow finalized trades by the maker treasury, which every fill must touch."""

import argparse
import asyncio
import json
import logging
import os
import struct
from collections import Counter

from base58 import b58decode
from solders.commitment_config import CommitmentLevel
from solders.rpc.config import RpcBlockConfig
from solders.rpc.requests import GetBlock
from solders.rpc.responses import GetBlockResp
from solders.signature import Signature
from solders.transaction_status import TransactionDetails
from spl.token.constants import TOKEN_PROGRAM_ID
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from db.capped_index import cursor, fills
from db.session import close_engine, get_session_factory, init_engine
from engine.capped_risk import update_targets
from exchange.capped_market import PROGRAM, Market
from exchange.covered_market import listings, pool_client


def decode_fills(record, c, allowed, signature, slot):
    meta = record["meta"]
    if meta["err"]:
        return []
    msg = record["transaction"]["message"]
    lookup = meta.get("loadedAddresses") or {}
    keys = msg["accountKeys"] + lookup.get("writable", []) + lookup.get("readonly", [])
    inner = {item["index"]: item["instructions"] for item in meta["innerInstructions"] or []}
    trades = []
    for idx, ix in enumerate(msg["instructions"]):
        if keys[ix["programIdIndex"]] != str(PROGRAM):
            continue
        data = b58decode(ix["data"])
        if data[:1] not in (b"\x06", b"\x07", b"\x10"):
            continue
        vault, series, pos, buyer, wallet, mint, _, _, _, escrow, _ = [
            keys[i] for i in ix["accounts"][:11]
        ]
        if vault != str(c.vault) or mint != str(c.mint) or series not in allowed:
            continue
        cash = 0
        for child in inner.get(idx, []):
            if keys[child["programIdIndex"]] != str(TOKEN_PROGRAM_ID):
                continue
            payload = b58decode(child["data"])
            if len(payload) != 10 or payload[0] != 12:
                continue
            src, token, dst = [keys[i] for i in child["accounts"][:3]]
            if token == mint:
                amount = int.from_bytes(payload[1:9], "little")
                if (src, dst) == (wallet, escrow):
                    cash -= amount
                if (src, dst) == (escrow, wallet):
                    cash += amount
        opening = data[0] in (6, 16)
        trades.append(
            dict(
                vault=vault,
                signature=signature,
                ix=idx,
                slot=slot,
                buyer=buyer,
                series=series,
                position=pos,
                action="buy" if opening else "close",
                quantity=struct.unpack_from("<Q", data, 9)[0] if opening else 0,
                cash_change=cash,
            )
        )
    return trades


async def sync(m, client=None, series=None):
    client = client or m.client
    vault = str(client.vault)
    treasury = client.custody(client.vault)[1]
    async with get_session_factory()() as db, db.begin():
        if not (
            await db.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:v,0))"), {"v": vault}
            )
        ).scalar():
            return
        prior = (
            await db.execute(select(cursor.c.signature).where(cursor.c.vault == vault))
        ).scalar()
        page_start = None
        entries = []
        while True:
            batch = (
                await asyncio.to_thread(
                    m.rpc.get_signatures_for_address,
                    treasury,
                    before=page_start,
                    until=Signature.from_string(prior) if prior else None,
                    limit=100,
                    commitment="finalized",
                )
            ).value
            entries.extend(batch)
            if len(batch) < 100:
                break
            page_start = batch[-1].signature
        if not entries:
            return
        allowed = set(map(str, m.addresses if series is None else series))
        counts = Counter(item.slot for item in entries)
        block_orders = {}
        for item in reversed(entries):
            if item.err:
                continue
            result = (
                await asyncio.to_thread(
                    m.rpc.get_transaction,
                    item.signature,
                    encoding="json",
                    commitment="finalized",
                    max_supported_transaction_version=0,
                )
            ).value
            if result is None:
                raise RuntimeError(f"Missing finalized receipt {item.signature}")
            trades = decode_fills(
                json.loads(result.transaction.to_json()),
                client,
                allowed,
                str(item.signature),
                result.slot,
            )
            if trades and counts[item.slot] > 1:
                if item.slot not in block_orders:
                    config = RpcBlockConfig(
                        transaction_details=TransactionDetails.Signatures,
                        rewards=False,
                        commitment=CommitmentLevel.Finalized,
                        max_supported_transaction_version=0,
                    )
                    block = (
                        await asyncio.to_thread(
                            m.rpc._provider.make_request, GetBlock(item.slot, config), GetBlockResp
                        )
                    ).value
                    block_orders[item.slot] = {
                        str(sig): n for n, sig in enumerate(block.signatures)
                    }
                for trade in trades:
                    trade["tx_order"] = block_orders[item.slot][str(item.signature)]
            if trades:
                await db.execute(insert(fills).values(trades).on_conflict_do_nothing())
        head = str(entries[0].signature)
        await db.execute(
            insert(cursor)
            .values(vault=vault, signature=head)
            .on_conflict_do_update(index_elements=["vault"], set_={"signature": head})
        )


async def main(once):
    init_engine(os.environ["DATABASE_URL"], schema="public")
    try:
        m = Market()
        cache = {}
        while True:
            try:
                await sync(m)
                for side, spec in listings(m).items():
                    await sync(m, pool_client(m, side), spec["series"])
                await update_targets(m, cache)
            except Exception:
                if once:
                    raise
                logging.exception("Finalized fill sync interrupted")
            if once:
                return
            await asyncio.sleep(5)
    finally:
        await close_engine()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true")
    asyncio.run(main(p.parse_args().once))
