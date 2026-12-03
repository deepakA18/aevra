"""Read-only integration with the deployed Aevra options market."""

import json
import os
import struct
import time
from pathlib import Path

import httpx
from base58 import b58encode
from solana.rpc.api import Client
from solana.rpc.providers.http import HTTPProvider
from solana.rpc.types import MemcmpOpts
from solders.clock import Clock
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK

from engine.capped_pricing import Position, Series
from exchange.capped_options import CappedOptions
from exchange.devnet import DEVNET_GENESIS

PROGRAM = Pubkey.from_string("G4H1ekzParx1SZHQdrnb6CangJzpeLQ2BoZvYJjgrTfx")
DEFAULT_MANIFEST = Path(__file__).resolve().parents[1] / "programs/aevra-options/devnet.json"


def manifest_path():
    return Path(os.getenv("AEVRA_DEVNET_MANIFEST", str(DEFAULT_MANIFEST)))


class DevnetProvider(HTTPProvider):
    def make_request_unparsed(self, body):
        for attempt in range(5):
            try:
                return super().make_request_unparsed(body)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (429, 502, 503, 504) or attempt == 4:
                    raise
                delay = exc.response.headers.get("retry-after", "")
                time.sleep(min(30, max(2**attempt, int(delay) if delay.isdigit() else 0)))


def devnet_rpc():
    rpc = Client(
        os.getenv("AEVRA_DEVNET_RPC", "https://api.devnet.solana.com"),
        commitment="confirmed",
        timeout=15,
    )
    rpc._provider = DevnetProvider(rpc._provider.endpoint_uri, timeout=15)
    if str(rpc.get_genesis_hash().value) != DEVNET_GENESIS:
        raise ValueError("Devnet RPC required")
    return rpc


def owned(account):
    if not account or account.owner != PROGRAM or account.executable:
        raise ValueError("Expected Aevra state")
    return account.data


class Market:
    def __init__(self, manifest=None, rpc=None):
        config = json.loads((manifest or manifest_path()).read_text())
        if config["program"] != str(PROGRAM) or config["genesis"] != DEVNET_GENESIS:
            raise ValueError("Unexpected market deployment")
        self.rpc = rpc or devnet_rpc()
        self.client = CappedOptions(
            PROGRAM, Pubkey.from_string(config["vault"]), Pubkey.from_string(config["mint"])
        )
        self.addresses = [Pubkey.from_string(s) for s in config["series"]]
        self.config = config

    def snapshot(self):
        keys = [self.client.vault, CLOCK, *self.addresses]
        accounts = []
        for offset in range(0, len(keys), 100):
            accounts.extend(self.rpc.get_multiple_accounts(keys[offset : offset + 100]).value)
        vault = owned(accounts[0])
        if (
            len(vault) != 120
            or vault[:8] != (1).to_bytes(8, "little")
            or vault[40:72] != bytes(self.client.mint)
        ):
            raise ValueError("Invalid maker vault")
        series = [
            Series.decode(key, owned(account), self.client.vault)
            for key, account in zip(self.addresses, accounts[2:], strict=True)
        ]
        return (
            Clock.from_bytes(accounts[1].data).unix_timestamp,
            *struct.unpack_from("<QQ", vault, 104),
            series,
        )

    def positions(self, buyer=None, *, series_keys=None):
        filters = [104, MemcmpOpts(offset=0, bytes=b58encode((3).to_bytes(8, "little")).decode())]
        if buyer:
            filters.append(MemcmpOpts(offset=40, bytes=str(buyer)))
        series = set(map(str, self.addresses if series_keys is None else series_keys))
        items = self.rpc.get_program_accounts(PROGRAM, filters=filters).value
        positions = [Position.decode(item.pubkey, owned(item.account)) for item in items]
        return [p for p in positions if p.series in series]
