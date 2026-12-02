"""Size the maker hedge from one finalized bank snapshot of series and position accounts."""

import time
from collections import defaultdict
from decimal import Decimal

import httpx
from solders.account_decoder import UiAccountEncoding
from solders.commitment_config import CommitmentLevel
from solders.rpc.config import RpcAccountInfoConfig, RpcProgramAccountsConfig
from solders.rpc.requests import GetProgramAccounts
from solders.rpc.responses import GetProgramAccountsWithContextResp
from sqlalchemy.dialects.postgresql import insert

from db.capped_risk import targets
from db.session import get_session_factory
from engine.capped_maker import volatility
from engine.capped_pricing import Position, Series, bounded_mark
from exchange.capped_market import PROGRAM, owned


def inventory(m, cache):
    config = RpcProgramAccountsConfig(
        RpcAccountInfoConfig(
            encoding=UiAccountEncoding.Base64, commitment=CommitmentLevel.Finalized
        ),
        with_context=True,
    )
    bank = m.rpc._provider.make_request(
        GetProgramAccounts(PROGRAM, config), GetProgramAccountsWithContextResp
    )
    slot = bank.context.slot
    stamp = m.rpc.get_block_time(slot).value
    if not stamp or abs(time.time() - stamp) > 60:
        raise ValueError("Finalized bank too old for a hedge target")
    series = {}
    held = defaultdict(int)
    keys = set(m.addresses)
    for item in bank.value:
        data = owned(item.account)
        if item.pubkey in keys:
            s = Series.decode(item.pubkey, data, m.client.vault)
            series[s.address] = s
        elif len(data) == 104 and data[:8] == (3).to_bytes(8, "little"):
            p = Position.decode(item.pubkey, data)
            held[p.series] += p.quantity
    if len(series) != len(keys):
        raise ValueError("Incomplete series snapshot")
    rows = {}
    for s in series.values():
        row = rows.setdefault(
            s.symbol,
            dict(
                vault=str(m.client.vault),
                symbol=s.symbol,
                slot=slot,
                contracts=0,
                source_ms=stamp * 1000,
                target=Decimal(0),
            ),
        )
        q = held[s.address]
        row["contracts"] += q
        if not q or s.touched or row["target"] is None:
            continue
        row["source_ms"] = min(row["source_ms"], s.observed * 1000)
        if stamp - s.observed > 60 or s.spot == 0:
            row["target"] = None
            continue
        try:
            if s.symbol not in cache or cache[s.symbol][0] < time.time():
                cache[s.symbol] = (time.time() + 900, volatility(s.symbol))
            _, delta = bounded_mark(s.spot, s.strike, s.cap, cache[s.symbol][1])
            # Maker sold the option. The signed long delta is its required underlying hedge.
            row["target"] += Decimal(str(round(q * delta, 9)))
        except (ValueError, ArithmeticError, httpx.HTTPError):
            row["target"] = None
    return list(rows.values())


async def update_targets(m, cache):
    import asyncio

    rows = await asyncio.to_thread(inventory, m, cache)
    async with get_session_factory()() as db, db.begin():
        stmt = insert(targets).values(rows)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=["vault", "symbol"],
                set_={k: stmt.excluded[k] for k in ("source_ms", "slot", "contracts", "target")},
                where=targets.c.slot <= stmt.excluded.slot,
            )
        )
