"""Versioned SOL pilot. SOL amounts are lamports and USDA amounts use six decimals."""

import struct
from dataclasses import dataclass

from solders.pubkey import Pubkey
from solders.system_program import (
    ID as SYSTEM,
)
from solders.system_program import (
    AllocateWithSeedParams,
    TransferParams,
    allocate_with_seed,
    transfer,
)
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import (
    SyncNativeParams,
    sync_native,
)
from spl.token.instructions import (
    create_idempotent_associated_token_account as ensure_ata,
)
from spl.token.instructions import (
    get_associated_token_address as ata,
)

from engine.capped_pricing import Series
from exchange.capped_options import ASSETS, CappedOptions, _account

SOL = 10**9
POOL_SPACE, MEMBER_SPACE = 152, 96
MAX_POSITIONS = 8


@dataclass(frozen=True)
class PoolState:
    free: int
    locked: int
    shares: int
    live: int
    head: int
    tail: int

    @classmethod
    def decode(cls, client, data):
        if (
            len(data) != POOL_SPACE
            or data[:8] != (4).to_bytes(8, "little")
            or data[40:72] != bytes(client.mint)
        ):
            raise ValueError("Invalid covered pool")
        return cls(*struct.unpack_from("<6Q", data, 104))


class CoveredSeries(Series):
    @classmethod
    def read(cls, client, key, data):
        if len(data) != 152 or data[8:40] != bytes(client.vault):
            raise ValueError("Invalid covered series")
        (tag,) = struct.unpack_from("<Q", data)
        asset, strike, cap, spot, mark, observed, updated = struct.unpack_from("<7Q", data, 40)
        if tag != 2 or asset != client.series_code or cap or not strike:
            raise ValueError("Invalid SOL pilot terms")
        accrued = int.from_bytes(data[96:112], "little")
        touched, *quote = struct.unpack_from("<5Q", data, 112)
        if touched:
            raise ValueError("Invalid perpetual series")
        # The versioned client exposes the side explicitly. Legacy cap always stays zero.
        typ = InverseCall if client.inverse else cls
        return typ(
            str(key),
            client.symbol,
            strike,
            0,
            spot,
            mark,
            observed,
            updated,
            accrued,
            False,
            *quote,
            **({"unit": 10**client.decimals} if client.inverse else {}),
        )


@dataclass(frozen=True)
class InverseCall(CoveredSeries):
    unit: int = SOL

    @property
    def maximum(self):
        return self.unit

    def intrinsic(self):
        return (self.spot - self.strike) * self.unit // self.spot if self.spot > self.strike else 0

    def capacity(self, now, free):
        if not (
            self.revision
            and 0 < self.observed <= now <= min(self.expiry, self.observed + 60)
            and self.gross_close_price < self.ask <= self.unit
        ):
            return 0
        return (
            min(self.remaining, free // (self.unit - self.ask))
            if self.ask < self.unit
            else self.remaining
        )


class CoveredClient(CappedOptions):
    symbol = "SOL"

    @property
    def decimals(self):
        return 9 if self.inverse else 6

    @property
    def series_code(self):
        return 10 if self.inverse else 2

    @property
    def inverse(self):
        return self.mint == WRAPPED_SOL_MINT

    @property
    def token_label(self):
        if not self.inverse:
            return "USDA"
        if self.mint == WRAPPED_SOL_MINT:
            return "SOL"
        return ("t" if self.symbol == "BTC" else "m") + self.symbol

    def init_pool(self, desk, maker, publisher):
        return self.ix(
            9,
            [
                _account(self.vault, True, True),
                _account(desk),
                _account(maker, signer=True),
                _account(self.mint),
                _account(publisher),
            ],
        )

    def list_strike(self, key, maker, strike):
        return self.ix(
            3,
            [_account(key, True, True), _account(self.vault), _account(maker, signer=True)],
            self.series_code,
            strike,
            0,
        )

    def member(self, owner):
        return Pubkey.create_with_seed(owner, bytes(self.vault)[:16].hex(), self.program)

    def member_state(self, owner, account):
        if not account or (account.owner == SYSTEM and not account.data):
            return (0, 0, 0)
        data = account.data
        if (
            account.owner != self.program
            or len(data) != MEMBER_SPACE
            or data[:8] != (5).to_bytes(8, "little")
            or data[8:40] != bytes(self.vault)
            or data[40:72] != bytes(owner)
        ):
            raise ValueError("Invalid LP share account")
        return struct.unpack_from("<3Q", data, 72)

    def init_member(self, owner, account, rent):
        self.member_state(owner, account)
        if account and account.owner == self.program:
            return []
        member = self.member(owner)
        missing = rent - (account.lamports if account else 0)
        ixs = (
            [transfer(TransferParams(from_pubkey=owner, to_pubkey=member, lamports=missing))]
            if missing > 0
            else []
        )
        return [
            *ixs,
            allocate_with_seed(
                AllocateWithSeedParams(
                    address=member,
                    base=owner,
                    seed=bytes(self.vault)[:16].hex(),
                    space=MEMBER_SPACE,
                    owner=self.program,
                )
            ),
            self.ix(
                10, [_account(self.vault), _account(member, True), _account(owner, signer=True)]
            ),
        ]

    def withdrawal_request(self, owner, shares):
        return self.ix(
            12,
            [
                _account(self.vault, True),
                _account(self.member(owner), True),
                _account(owner, signer=True),
            ],
            shares,
        )

    def move_shares(self, owner, positions, *, deposit=None, minimum=0):
        authority, treasury = self.custody(self.vault)
        accounts = [
            _account(self.vault, True),
            _account(self.member(owner), True),
            _account(owner, signer=deposit is not None),
            _account(self.mint),
            _account(ata(owner, self.mint), True),
            _account(authority),
            _account(treasury, True),
            _account(TOKEN_PROGRAM_ID),
        ]
        for p in positions:
            accounts.extend(
                [_account(Pubkey.from_string(p.address)), _account(Pubkey.from_string(p.series))]
            )
        return self.ix(13, accounts) if deposit is None else self.ix(11, accounts, deposit, minimum)

    def fund_wallet(self, owner, amount, wrapped_balance=0):
        destination = ata(owner, self.mint)
        ixs = [ensure_ata(owner, owner, self.mint)]
        if self.mint == WRAPPED_SOL_MINT and amount > wrapped_balance:
            ixs.extend(
                [
                    transfer(
                        TransferParams(
                            from_pubkey=owner,
                            to_pubkey=destination,
                            lamports=amount - wrapped_balance,
                        )
                    ),
                    sync_native(SyncNativeParams(TOKEN_PROGRAM_ID, destination)),
                ]
            )
        return ixs


class PropClient(CoveredClient):
    def __init__(self, program, desk, mint, symbol, is_call, decimals, feed):
        market_id = Pubkey.find_program_address(
            [b"market", bytes(desk), bytes([ASSETS.index(symbol)])], program
        )[0]
        pool = Pubkey.find_program_address(
            [b"pool", bytes(market_id), bytes(mint), bytes([is_call])], program
        )[0]
        super().__init__(program, pool, mint)
        self.desk = desk
        self.market_id = market_id
        self.symbol = symbol
        self.is_call = is_call
        self.precision = decimals
        self.feed = feed

    @property
    def decimals(self):
        return self.precision

    @property
    def inverse(self):
        return self.is_call

    @property
    def series_code(self):
        return 32 + self.precision if self.inverse else ASSETS.index(self.symbol)

    def open_rfq(self, series, position, buyer, maker, ask, quantity, issued_at, expiry):
        accounts = self.trade_accounts(series, position, buyer, opening=True)
        accounts[1] = _account(series)
        return self.ix(
            16, [*accounts, _account(maker, signer=True)], ask, quantity, issued_at, expiry
        )

    def initialize_inventory(self, maker, payer):
        return self.ix(
            14,
            [
                _account(self.vault, True),
                _account(self.desk),
                _account(maker, signer=True),
                _account(self.mint),
                _account(self.feed),
                _account(payer, True, True),
                _account(SYSTEM),
            ],
            ASSETS.index(self.symbol),
            int(self.inverse),
        )


@dataclass(frozen=True)
class Inventory:
    free: int
    locked: int
    live: int

    @classmethod
    def decode(cls, client, data):
        if (
            len(data) != 176
            or int.from_bytes(data[:8], "little") != 6
            or data[40:72] != bytes(client.mint)
            or data[72:104] != bytes(client.feed)
            or data[120:152] != bytes(client.market_id)
            or struct.unpack_from("<QBB", data, 160)
            != (ASSETS.index(client.symbol), client.decimals, int(client.inverse))
        ):
            raise ValueError("Unexpected maker pool configuration")
        free, locked = struct.unpack_from("<2Q", data, 104)
        return cls(free, locked, int.from_bytes(data[152:160], "little"))

    @property
    def available(self):
        return max(0, (self.free + self.locked) * 85 // 100 - self.locked)
