"""Read covered pool state from the versioned entries in the devnet manifest."""

from dataclasses import dataclass

from solders.clock import Clock
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK
from spl.token.constants import WRAPPED_SOL_MINT

from exchange.capped_market import owned
from exchange.covered_options import MAX_POSITIONS, CoveredClient, CoveredSeries, PoolState


@dataclass
class PoolView:
    client: CoveredClient
    state: PoolState
    now: int
    series: dict[str, CoveredSeries]

    def capacity(self, series):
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
    return getattr(market, "config", {}).get("covered", {})


def pool_client(market, side):
    spec = listings(market)[side]
    return CoveredClient(
        market.client.program,
        Pubkey.from_string(spec["vault"]),
        WRAPPED_SOL_MINT if side == "call" else market.client.mint,
    )


def read_pool(market, side):
    c = pool_client(market, side)
    keys = [Pubkey.from_string(key) for key in listings(market)[side]["series"]]
    accounts = market.rpc.get_multiple_accounts([c.vault, CLOCK, *keys]).value
    state = PoolState.decode(c, owned(accounts[0]))
    rows = [CoveredSeries.read(c, key, owned(a)) for key, a in zip(keys, accounts[2:], strict=True)]
    return PoolView(
        c, state, Clock.from_bytes(accounts[1].data).unix_timestamp, {s.address: s for s in rows}
    )


def covered_side(market, series):
    return next((side for side, spec in listings(market).items() if series in spec["series"]), None)
