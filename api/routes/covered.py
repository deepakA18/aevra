"""Unsigned user instructions and share accounting for the SOL devnet pilot."""

import base64
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from solders.message import Message
from solders.transaction import Transaction
from solders.transaction_status import InstructionErrorCustom, TransactionErrorInstructionError
from spl.token.instructions import get_associated_token_address as ata

from engine.covered_maker import inventory_quote
from exchange.capped_market import PROGRAM
from exchange.covered_market import listings, pool_client, read_pool
from exchange.covered_options import MEMBER_SPACE, PropClient

router = APIRouter()


def token_balance(market, owner, mint):
    account = market.rpc.get_account_info(ata(owner, mint)).value
    return wallet_token_amount(account, owner, mint)


def wallet_token_amount(account, owner, mint):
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


def rfq_terms(view, series):
    ask, size = inventory_quote(series, view.state)
    expiry = series.observed + 60
    if not (0 < series.observed <= view.now < expiry - 10):
        size = 0
    return ask, size, expiry


def market_row(view, s, *, rfq=False):
    inverse = view.client.inverse

    def dollars(value):
        return value * s.spot // 10**view.client.decimals if inverse else value

    use_rfq = rfq and isinstance(view.client, PropClient)
    ask, capacity, expiry = rfq_terms(view, s) if use_rfq else (s.ask, view.capacity(s), s.expiry)
    funding = max(0, s.mark - s.intrinsic())
    return dict(
        address=s.address,
        symbol=s.symbol,
        strike=s.strike,
        cap=0,
        covered=True,
        prop=isinstance(view.client, PropClient),
        settlement_token=view.client.token_label,
        collateral_decimals=view.client.decimals,
        pool_live=view.state.live,
        inverse=inverse,
        spot=s.spot,
        mark=dollars(s.mark),
        ask=dollars(ask),
        rfq=use_rfq,
        native_ask=ask,
        native_mark=s.mark,
        native_funding=funding,
        native_close=s.gross_close_price,
        gross_close_price=dollars(s.gross_close_price),
        daily_funding=dollars(funding),
        revision=s.revision + int(use_rfq),
        observed=s.observed,
        expiry=expiry,
        touched=False,
        capacity=capacity,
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
    if simulate:
        sim = rpc.simulate_transaction(tx, sig_verify=False, commitment="confirmed").value
        if sim.err:
            detail = "Simulation failed. Check your balance and current quote."
            if (
                isinstance(sim.err, TransactionErrorInstructionError)
                and isinstance(sim.err.err, InstructionErrorCustom)
                and sim.err.index < len(ixs)
                and ixs[sim.err.index].program_id == PROGRAM
            ):
                detail = {
                    6000: "Settlement mark is stale. Retry after the next publisher update.",
                    6001: "Quote expired. Review the current ask.",
                    6004: "Pool at pilot capacity (8/8 slots)",
                    6005: "Pool utilization limit reached",
                }.get(sim.err.err.code, detail)
            raise HTTPException(409, detail)
    return dict(
        transaction=base64.b64encode(bytes(tx)).decode(),
        last_valid_height=block.last_valid_block_height,
    )


@router.get("/vaults")
def vaults(wallet: str | None = None, withdrawals_only: bool = False):
    from api.routes.capped import market, public_key

    m = market()
    owner = public_key(wallet) if wallet else None
    result = []
    if withdrawals_only and owner is None:
        raise HTTPException(422, "A wallet is required for legacy withdrawals")
    maker_pools = {} if withdrawals_only else m.config.get("prop_pools", {})
    for key, spec in maker_pools.items():
        pool = read_pool(m, key)
        result.append(
            dict(
                mode="maker",
                market=spec["market"],
                side=spec["side"],
                currency=pool.client.token_label,
                decimals=pool.client.decimals,
                free=str(pool.state.free),
                locked=str(pool.state.locked),
                live=pool.state.live,
            )
        )
    for side in m.config.get("covered", {}):
        c = pool_client(m, side)
        shares, queued, ticket = (
            c.member_state(owner, m.rpc.get_account_info(c.member(owner)).value)
            if owner
            else (0, 0, 0)
        )
        retiring = f"SOL:{side}" in m.config.get("prop_pools", {})
        if (withdrawals_only or retiring) and not (shares or queued):
            continue
        v = read_pool(m, side)
        positions = m.positions(series_keys=v.series) if v.state.live else []
        nav = v.equity(positions)
        result.append(
            dict(
                mode="legacy",
                side=side,
                retiring=retiring,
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
    if t.action == "deposit" and f"SOL:{t.side}" in m.config.get("prop_pools", {}):
        raise HTTPException(409, "This legacy pool is accepting withdrawals only")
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
