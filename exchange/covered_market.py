"""Read covered pool state from the versioned entries in the devnet manifest."""

from dataclasses import dataclass

from solders.clock import Clock
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK
from spl.token.constants import WRAPPED_SOL_MINT

from exchange.capped_market import owned
from exchange.covered_options import (
    MAX_POSITIONS,
    CoveredClient,
    CoveredSeries,
    Inventory,
    PoolState,
    PropClient,
)


@dataclass
class PoolView:
    client: CoveredClient
    state: PoolState | Inventory
    now: int
    series: dict[str, CoveredSeries]

    def capacity(self, series):
        if isinstance(self.state, Inventory):
            return (
                0
                if self.state.live >= MAX_POSITIONS
                else series.capacity(self.now, self.state.available)
            )
        if (
            self.state.live >= MAX_POSITIONS
            or self.state.head != self.state.tail
            or not self.state.shares
        ):
            return 0
        return series.capacity(self.now, self.state.free)

    def equity(self, positions):
        if len(positions) != self.state.live:
            return None
        value = self.state.free
        for p in positions:
            s = self.series[p.series]
            if not 0 < s.observed <= self.now <= s.observed + 60:
                return None
            net, _ = s.proceeds(p.quantity, p.entry_index, self.now)
            value += s.maximum * p.quantity - net
        return value


def listings(market):
    config = getattr(market, "config", {})
    return {**config.get("covered", {}), **config.get("prop_pools", {})}


def pool_client(market, side):
    spec = listings(market)[side]
    if "market" in spec:
        client = PropClient(
            market.client.program,
            market.client.vault,
            Pubkey.from_string(spec["mint"]),
            spec["market"],
            spec["side"] == "call",
            spec["decimals"],
            Pubkey.from_string(spec["feed"]),
        )
        if str(client.vault) != spec["vault"]:
            raise ValueError("Unexpected maker pool PDA")
        return client
    return CoveredClient(
        market.client.program,
        Pubkey.from_string(spec["vault"]),
        WRAPPED_SOL_MINT if side == "call" else market.client.mint,
    )


def read_pool(market, side):
    return next(read_pools(market, [side]))


def read_pools(market, sides):
    """Read each pool and its strikes at the same slot, grouping small pools per RPC."""
    batch = []
    keys = [CLOCK]

    def fetch():
        accounts = market.rpc.get_multiple_accounts(keys).value
        now = Clock.from_bytes(accounts[0].data).unix_timestamp
        for client, start, strikes in batch:
            state_type = Inventory if isinstance(client, PropClient) else PoolState
            state = state_type.decode(client, owned(accounts[start]))
            rows = [
                CoveredSeries.read(client, key, owned(accounts[index]))
                for index, key in enumerate(strikes, start + 1)
            ]
            yield PoolView(client, state, now, {s.address: s for s in rows})

    for side in sides:
        client = pool_client(market, side)
        strikes = [Pubkey.from_string(key) for key in listings(market)[side]["series"]]
        if batch and len(keys) + 1 + len(strikes) > 100:
            yield from fetch()
            keys, batch = [CLOCK], []
        batch.append((client, len(keys), strikes))
        keys.extend([client.vault, *strikes])
    if batch:
        yield from fetch()


def covered_side(market, series):
    return next((side for side, spec in listings(market).items() if series in spec["series"]), None)
