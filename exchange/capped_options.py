"""Instruction builders for Aevra's Pinocchio devnet program. Amounts are micro-USDC."""

import struct
from dataclasses import dataclass

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from spl.token.constants import TOKEN_PROGRAM_ID
from spl.token.instructions import get_associated_token_address as ata

ASSETS = ("BTC", "ETH", "SOL", "HYPE", "ZEC", "GOLD", "SILVER", "ANT", "SPCX", "NVDA")
VAULT_SPACE, SERIES_SPACE, POSITION_SPACE = 120, 152, 104
USDC = 1_000_000


def quote_capacity(strike, cap, premium, free_usdc, quote_size):
    """Whole contracts. A zero maker contribution requires only buyer funding."""
    maximum = strike if cap == 0 else cap - strike
    if strike <= 0 or maximum <= 0 or not 0 <= premium <= maximum or min(free_usdc, quote_size) < 0:
        raise ValueError("Invalid reserve terms")
    lock = maximum - premium
    return min(quote_size, free_usdc // lock) if lock else quote_size


def _account(key, writable=False, signer=False):
    return AccountMeta(key, signer, writable)


@dataclass(frozen=True)
class CappedOptions:
    program: Pubkey
    vault: Pubkey
    mint: Pubkey

    def ix(self, opcode, accounts, *words):
        return Instruction(
            self.program, struct.pack("<B" + "Q" * len(words), opcode, *words), accounts
        )

    def custody(self, state):
        authority = Pubkey.find_program_address([b"custody", bytes(state)], self.program)[0]
        return authority, ata(authority, self.mint)

    def initialize(self, maker, publisher):
        return self.ix(
            0,
            [
                _account(self.vault, True, True),
                _account(maker, signer=True),
                _account(self.mint),
                _account(publisher),
            ],
        )

    def move_capital(self, maker, amount, *, withdraw=False):
        authority, treasury = self.custody(self.vault)
        return self.ix(
            2 if withdraw else 1,
            [
                _account(self.vault, True),
                _account(maker, signer=True),
                _account(self.mint),
                _account(ata(maker, self.mint), True),
                _account(authority),
                _account(treasury, True),
                _account(TOKEN_PROGRAM_ID),
            ],
            amount,
        )

    def create_series(self, series, maker, symbol, strike, *, put=False, cap=None):
        if put and cap is not None:
            raise ValueError("Puts have no upper call strike")
        upper = 0 if put else 2 * strike if cap is None else cap
        if strike <= 0 or (not put and upper <= strike):
            raise ValueError("A call requires an upper strike above its strike")
        return self.ix(
            3,
            [_account(series, True, True), _account(self.vault), _account(maker, signer=True)],
            ASSETS.index(symbol),
            strike,
            upper,
        )

    def observe(self, series, publisher, spot, mark, timestamp):
        return self.ix(
            4,
            [_account(series, True), _account(self.vault), _account(publisher, signer=True)],
            spot,
            mark,
            timestamp,
        )

    def quote(self, series, maker, premium, size, expiry):
        return self.ix(
            5,
            [_account(series, True), _account(self.vault), _account(maker, signer=True)],
            premium,
            size,
            expiry,
        )

    def trade_accounts(self, series, position, buyer, *, opening, keeper=False):
        va, treasury = self.custody(self.vault)
        pa, escrow = self.custody(position)
        return [
            _account(self.vault, True),
            _account(series, opening),
            _account(position, True, opening),
            _account(buyer, not opening, not keeper),
            _account(ata(buyer, self.mint), True),
            _account(self.mint),
            _account(va),
            _account(treasury, True),
            _account(pa),
            _account(escrow, True),
            _account(TOKEN_PROGRAM_ID),
        ]

    def open(self, series, position, buyer, revision, quantity):
        return self.ix(
            6, self.trade_accounts(series, position, buyer, opening=True), revision, quantity
        )

    def close(self, series, position, buyer, minimum_net=0, *, keeper=False):
        return self.ix(
            7,
            self.trade_accounts(series, position, buyer, opening=False, keeper=keeper),
            minimum_net,
        )
