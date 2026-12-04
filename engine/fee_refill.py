"""Devnet-only native fee replenishment, isolated from maker and price-feed keys."""

import asyncio
import logging
import os
from pathlib import Path

from solana.rpc.types import TxOpts
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction
from sqlalchemy import text

from db.session import get_session_factory
from engine.capped_maker import worker_key
from exchange.capped_market import Market, owned
from exchange.covered_options import SOL

TREASURY = Pubkey.from_string("39P9EFhgC1dFyovm6LcErh1g2hcWrse55PEjGHmUUWtu")
WORKER = Pubkey.from_string("C1SijVSmXoBMn81wRD5PRqwP7BE8EXcXggXa7v2PJArk")
RESERVE = SOL


def make_refill(rpc, treasury, payer, amount):
    block = rpc.get_latest_blockhash(commitment="finalized").value
    ix = transfer(TransferParams(from_pubkey=treasury.pubkey(), to_pubkey=payer, lamports=amount))
    tx = Transaction.new_signed_with_payer([ix], treasury.pubkey(), [treasury], block.blockhash)
    fee = rpc.get_fee_for_message(tx.message).value
    if fee is None:
        raise ValueError("No valid fee for refill transaction")
    if rpc.get_balance(treasury.pubkey(), commitment="finalized").value < RESERVE + amount + fee:
        return None
    if rpc.simulate_transaction(tx, sig_verify=True, commitment="confirmed").value.err:
        raise RuntimeError("Devnet fee refill simulation failed")
    return bytes(tx), block.last_valid_block_height


def deliver(rpc, wire, height):
    sig = Transaction.from_bytes(wire).signatures[0]
    state = rpc.get_signature_statuses([sig], search_transaction_history=True).value[0]
    if state and str(state.confirmation_status).endswith("Finalized"):
        if state.err:
            logging.error("Fee transfer %s finalized with error %s", sig, state.err)
        return True
    if rpc.get_block_height(commitment="finalized").value > height:
        # Start the next cycle with a fresh finalized balance before constructing a replacement.
        return not state
    if not state:
        rpc.send_raw_transaction(
            wire,
            opts=TxOpts(
                skip_preflight=False, skip_confirmation=True, preflight_commitment="confirmed"
            ),
        )
    return False


async def refill_once(rpc, treasury, payer, *, bootstrap=False):
    factory = get_session_factory()
    params = {"payer": str(payer)}
    # Persist the exact signed packet before broadcast. All replicas replay the same signature.
    async with factory.begin() as db:
        if not await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:payer, 91))"), params
        ):
            return
        row = (
            await db.execute(
                text("""
            SELECT wire, last_height, attempted_at > now() - interval '10 minutes' AS recent
            FROM aevra_fee_refill WHERE payer=:payer
        """),
                params,
            )
        ).first()
        if row and row.wire:
            done = await asyncio.to_thread(deliver, rpc, bytes(row.wire), row.last_height)
            if done:
                await db.execute(
                    text(
                        "UPDATE aevra_fee_refill SET wire=NULL, last_height=NULL WHERE payer=:payer"
                    ),
                    params,
                )
            return
        balance = (await asyncio.to_thread(rpc.get_balance, payer, commitment="finalized")).value
        target = 5 * SOL if bootstrap else SOL // 2
        if balance >= target or (row and row.recent and row.last_height == 0):
            return
        amount = target - balance if bootstrap else SOL
        packet = (
            await asyncio.to_thread(make_refill, rpc, treasury, payer, amount) if treasury else None
        )
        if not packet and row and row.recent:
            return
        # A zero last-valid height identifies an airdrop without a client-known signature.
        wire, height = packet or (None, 0)
        await db.execute(
            text("""
            INSERT INTO aevra_fee_refill (payer, wire, last_height, attempted_at)
            VALUES (:payer, :wire, :height, now()) ON CONFLICT(payer) DO UPDATE SET
            wire=excluded.wire, last_height=excluded.last_height, attempted_at=excluded.attempted_at
        """),
            {**params, "wire": wire, "height": height},
        )
    if wire:
        await asyncio.to_thread(deliver, rpc, wire, height)
    else:
        # A faucet may accept a request even if the response is lost. Persist backoff first.
        await asyncio.to_thread(rpc.request_airdrop, payer, SOL)
        logging.info("Requested 1 devnet SOL for %s", payer)


async def refill_service(*, bootstrap=False):
    market = await asyncio.to_thread(Market)  # validates the pinned genesis before any transfer
    payer = Pubkey.from_string(os.getenv("AEVRA_FEE_PAYER_ADDRESS", str(WORKER)))
    maker = Pubkey.from_bytes(owned(market.rpc.get_account_info(market.client.vault).value)[8:40])
    if payer in (maker, TREASURY) or maker == TREASURY or not payer.is_on_curve():
        raise ValueError("Fee payer, treasury and market authority must be distinct")
    treasury_path = os.getenv("AEVRA_TREASURY_KEYPAIR_PATH")
    treasury = (
        worker_key("TREASURY", Path(treasury_path) if treasury_path else None)
        if (treasury_path or os.getenv("AEVRA_TREASURY_KEYPAIR"))
        else None
    )
    if treasury and treasury.pubkey() != TREASURY:
        raise ValueError("Unexpected devnet reserve treasury")
    while True:
        try:
            await refill_once(market.rpc, treasury, payer, bootstrap=bootstrap)
            if bootstrap and market.rpc.get_balance(payer, commitment="finalized").value >= 5 * SOL:
                return
        except Exception:
            logging.exception("Devnet fee refill will retry")
        await asyncio.sleep(5 if bootstrap else 15)
