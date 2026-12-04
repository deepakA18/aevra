"""Unsigned user instructions and share accounting for the SOL devnet pilot."""

import base64
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from solders.message import Message
from solders.transaction import Transaction
from spl.token.instructions import get_associated_token_address as ata

from exchange.covered_market import listings, read_pool
from exchange.covered_options import MEMBER_SPACE, SOL

router = APIRouter()


def token_balance(market, owner, mint):
    account = market.rpc.get_account_info(ata(owner, mint)).value
    if account is None:
        return 0
    from spl.token.constants import TOKEN_PROGRAM_ID

    if (
        account.owner != TOKEN_PROGRAM_ID
        or len(account.data) != 165
        or account.data[:64] != bytes(mint) + bytes(owner)
    ):
        raise HTTPException(409, "Invalid wallet token account")
    return int.from_bytes(account.data[64:72], "little")


def market_row(view, s):
    inverse = view.client.inverse

    def dollars(value):
        return value * s.spot // SOL if inverse else value

    funding = max(0, s.mark - s.intrinsic())
    return dict(
        address=s.address,
        symbol=s.symbol,
        strike=s.strike,
        cap=0,
        covered=True,
        inverse=inverse,
        spot=s.spot,
        mark=dollars(s.mark),
        ask=dollars(s.ask),
        native_ask=s.ask,
        native_mark=s.mark,
        native_funding=funding,
        native_close=s.gross_close_price,
        gross_close_price=dollars(s.gross_close_price),
        daily_funding=dollars(funding),
        revision=s.revision,
        observed=s.observed,
        expiry=s.expiry,
        touched=False,
        capacity=view.capacity(s),
    )


class LiquidityTicket(BaseModel):
    wallet: str
    side: Literal["call", "put"]
    action: Literal["deposit", "request", "cancel", "redeem"]
    amount: int = Field(default=0, ge=0, le=2**53 - 1)
    minimum: int = Field(default=0, ge=0, le=2**53 - 1)


def pack(rpc, payer, ixs, *, signers=(), simulate=False):
    block = rpc.get_latest_blockhash().value
    tx = Transaction.new_unsigned(Message.new_with_blockhash(ixs, payer, block.blockhash))
    if len(bytes(tx)) > 1232:
        raise HTTPException(409, "Transaction exceeds the Solana packet limit")
    if signers:
        tx.partial_sign(signers, block.blockhash)
    if (
        simulate
        and rpc.simulate_transaction(tx, sig_verify=False, commitment="confirmed").value.err
    ):
        raise HTTPException(409, "Simulation failed. Check your balance, queue and current quote.")
    return dict(
        transaction=base64.b64encode(bytes(tx)).decode(),
        last_valid_height=block.last_valid_block_height,
    )


@router.get("/vaults")
def vaults(wallet: str | None = None):
    from api.routes.capped import market, public_key

    m = market()
    owner = public_key(wallet) if wallet else None
    result = []
    for side in listings(m):
        v = read_pool(m, side)
        c = v.client
        positions = m.positions(series_keys=v.series) if v.state.live else []
        nav = v.equity(positions)
        shares, queued, ticket = (
            c.member_state(owner, m.rpc.get_account_info(c.member(owner)).value)
            if owner
            else (0, 0, 0)
        )
        result.append(
            dict(
                side=side,
                free=str(v.state.free),
                locked=str(v.state.locked),
                equity=str(nav) if nav is not None else None,
                supply=str(v.state.shares),
                shares=str(shares),
                queued=str(queued),
                head=ticket == v.state.head and queued > 0,
                live=v.state.live,
            )
        )
    return result


@router.post("/vaults/prepare")
def prepare_lp(t: LiquidityTicket):
    from api.routes.capped import market, public_key

    m = market()
    owner = public_key(t.wallet)
    if t.side not in listings(m) or not owner.is_on_curve():
        raise HTTPException(409, "Unavailable vault or wallet")
    v = read_pool(m, t.side)
    c = v.client
    if t.action in ("request", "cancel"):
        if t.action == "request" and t.amount == 0:
            raise HTTPException(422, "Enter a positive share amount")
        ixs = [c.withdrawal_request(owner, t.amount if t.action == "request" else 0)]
    else:
        positions = m.positions(series_keys=v.series) if v.state.live else []
        if v.equity(positions) is None:
            raise HTTPException(409, "Waiting for fresh position values")
        if t.action == "redeem":
            ixs = [*c.fund_wallet(owner, 0), c.move_shares(owner, positions)]
        else:
            if not t.amount or not t.minimum:
                raise HTTPException(422, "Enter a deposit and minimum shares")
            member = m.rpc.get_account_info(c.member(owner)).value
            rent = m.rpc.get_minimum_balance_for_rent_exemption(MEMBER_SPACE).value
            ixs = [
                *c.init_member(owner, member, rent),
                *c.fund_wallet(owner, t.amount, token_balance(m, owner, c.mint)),
                c.move_shares(owner, positions, deposit=t.amount, minimum=t.minimum),
            ]
    return pack(m.rpc, owner, ixs, simulate=True)
