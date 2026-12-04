"""Independent devnet settlement publisher and demand-driven maker services."""

import argparse
import asyncio
import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from solana.rpc.types import TxOpts
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from sqlalchemy import text

from db.session import close_engine, get_session_factory, init_engine
from engine.capped_maker import DEFAULT_KEYS, phoenix, quote_batches, volatility, worker_key
from engine.capped_pricing import pricing_exponent
from engine.covered_maker import inventory_quote, settlement_mark
from exchange.capped_market import Market
from exchange.covered_market import listings, read_pools
from exchange.covered_options import SOL

PERIOD = 18


def send_batches(rpc, payer, authority, instructions):
    if not instructions:
        return
    if payer.pubkey() == authority.pubkey():
        raise ValueError("Configure a separate devnet fee payer")
    balance = rpc.get_balance(payer.pubkey(), commitment="confirmed").value
    if balance < SOL // 2:
        logging.warning("Dedicated devnet fee payer below refill threshold (%d lamports)", balance)
    if balance == 0:
        raise RuntimeError("Waiting for native devnet fee refill")
    # Use a rooted blockhash across load-balanced RPC nodes. No priority fee instruction.
    block = rpc.get_latest_blockhash(commitment="finalized").value
    sigs = []
    for batch in quote_batches(instructions):
        tx = Transaction.new_signed_with_payer(
            batch, payer.pubkey(), [payer, authority], block.blockhash
        )
        sigs.append(
            rpc.send_raw_transaction(
                bytes(tx),
                opts=TxOpts(
                    skip_confirmation=True, skip_preflight=False, preflight_commitment="confirmed"
                ),
            ).value
        )
    for _ in range(20):
        statuses = rpc.get_signature_statuses(sigs).value
        if any(s and s.err for s in statuses):
            raise RuntimeError("Devnet rejected a market update")
        if all(
            s and str(s.confirmation_status).endswith(("Confirmed", "Finalized")) for s in statuses
        ):
            return
        time.sleep(0.5)
    raise TimeoutError("Waiting for devnet confirmation")


def publish_marks(m, symbol, sides, payer, authority, exponent, *, legacy=False):
    # Instruction 4 requires both dollar spot and the per-contract settlement mark.
    spot, observed = phoenix(symbol) if legacy else phoenix(symbol, mark=True)
    views = list(read_pools(m, sides))
    chain_now = max(v.now for v in views)
    if observed > chain_now + 12 or chain_now - observed >= 50:
        raise ValueError("Phoenix fixing outside the devnet freshness window")
    if observed > chain_now:
        time.sleep(observed - chain_now + 1)
    instructions = []
    for view in views:
        c = view.client
        if not legacy and c.feed != authority.pubkey():
            raise ValueError("Wrong market publisher")
        if legacy and not view.state.live:
            continue
        for s in view.series.values():
            if observed > s.observed:
                mark = settlement_mark(
                    "call" if c.inverse else "put", spot, s.strike, exponent, 10**c.decimals
                )
                instructions.append(
                    c.observe(
                        Pubkey.from_string(s.address), authority.pubkey(), spot, mark, observed
                    )
                )
    send_batches(m.rpc, payer, authority, instructions)


def post_quotes(m, sides, payer, maker):
    instructions = []
    ready = True
    for view in read_pools(m, sides):
        for s in view.series.values():
            expires = s.observed + 60
            if not s.observed or s.observed > view.now or expires <= view.now + 15:
                ready = False
                continue
            ask, size = inventory_quote(s, view.state)
            if (ask, size) == (s.ask, s.remaining) and (not size or s.expiry >= expires):
                continue
            instructions.append(
                view.client.quote(Pubkey.from_string(s.address), maker.pubkey(), ask, size, expires)
            )
    send_batches(m.rpc, payer, maker, instructions)
    return ready


async def calibrated_exponent(symbol):
    async with get_session_factory()() as db:
        return await db.scalar(
            text("SELECT exponent FROM aevra_quote_market WHERE symbol=:s"), {"s": symbol}
        )


async def calibrate(symbol):
    epoch = int(time.time()) // 900 * 900
    async with get_session_factory().begin() as db:
        last = await db.scalar(
            text("SELECT calibration_epoch FROM aevra_quote_market WHERE symbol=:s"), {"s": symbol}
        )
        if last is not None and last >= epoch:
            return
        sigma = await asyncio.to_thread(volatility, symbol, epoch)
        await db.execute(
            text("""
            INSERT INTO aevra_quote_market AS m (symbol, calibration_epoch, exponent) VALUES (:s,:e,:v)
            ON CONFLICT (symbol) DO UPDATE SET calibration_epoch=:e, exponent=:v
            WHERE m.calibration_epoch IS NULL OR m.calibration_epoch < :e
        """),
            {"s": symbol, "e": epoch, "v": pricing_exponent(sigma)},
        )


async def quote_if_requested(m, symbol, sides, payer, maker):
    # The advisory lock spans submission but never locks the public request row during RPC.
    async with get_session_factory().begin() as db:
        if not await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:s, 47))"), {"s": symbol}
        ):
            return
        due = await db.scalar(
            text("""
            SELECT clock_timestamp() FROM aevra_quote_market
            WHERE symbol=:s AND calibration_epoch >= floor(extract(epoch FROM now()) / 900) * 900 - 900
            AND requested_at > clock_timestamp() - interval '75 seconds'
            AND (attempted_at IS NULL OR
                 (attempted_at <= clock_timestamp() - interval '5 seconds' AND (requested_at > attempted_at OR retry))
                 OR attempted_at <= clock_timestamp() - interval '18 seconds')
        """),
            {"s": symbol},
        )
        if due is None:
            return
        try:
            ready = await asyncio.to_thread(post_quotes, m, sides, payer, maker)
        except Exception:
            logging.exception("%s quote submission failed", symbol)
            ready = False
        # If a stale mark prevented quoting, allow a retry in five seconds.
        await db.execute(
            text("""
            UPDATE aevra_quote_market SET attempted_at=:due, retry=:retry WHERE symbol=:s
        """),
            {"s": symbol, "due": due, "retry": not ready},
        )


async def periodic(label, interval, job):
    while True:
        start = time.monotonic()
        try:
            await job()
        except Exception:
            logging.exception("%s failed; retrying", label)
        await asyncio.sleep(max(1, interval - (time.monotonic() - start)))


async def run(role):
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise SystemExit("Set DATABASE_URL in the project .env or your shell before starting the worker.")
    init_engine(database_url, schema="public")
    try:
        await start(role)
    finally:
        await close_engine()


async def start(role):
    if role in ("fee-refill", "seed-fees"):
        from engine.fee_refill import refill_service

        return await refill_service(bootstrap=role == "seed-fees")
    m = await asyncio.to_thread(Market)
    payer = worker_key("PAYER", DEFAULT_KEYS / "worker-payer.json")
    from engine.fee_refill import TREASURY, WORKER

    if (
        payer.pubkey() != Pubkey.from_string(os.getenv("AEVRA_FEE_PAYER_ADDRESS", str(WORKER)))
        or payer.pubkey() == TREASURY
    ):
        raise ValueError("Worker key must match the dedicated devnet refill destination")
    specs = listings(m)
    symbols = sorted({v["market"] for v in specs.values() if "market" in v})
    if not symbols:
        raise ValueError("Missing devnet maker pools")

    async def publisher(symbol, sides, legacy=False):
        exponent = None
        signer = None

        async def update():
            nonlocal exponent, signer
            if signer is None:
                role = "PUBLISHER" if legacy else "PUBLISHER_" + symbol
                keyfile = "publisher.json" if legacy else f"feed-{symbol}.json"
                signer = worker_key(role, DEFAULT_KEYS / keyfile)
            try:
                fresh = await asyncio.wait_for(calibrated_exponent(symbol), timeout=2)
                if fresh is not None:
                    exponent = fresh
            except Exception:
                if exponent is None:
                    raise
                logging.warning("%s using cached calibration during database outage", symbol)
            if exponent is None:
                raise RuntimeError("Waiting for first market calibration")
            await asyncio.to_thread(
                publish_marks, m, symbol, sides, payer, signer, exponent, legacy=legacy
            )

        await periodic(symbol + (" legacy publisher" if legacy else " publisher"), PERIOD, update)

    jobs = []
    if role == "covered-maker":
        maker = worker_key("MAKER", DEFAULT_KEYS / "maker.json")
        if maker.pubkey() in (payer.pubkey(), TREASURY):
            raise ValueError("Maker and fee payer must be separate")
    for symbol in symbols:
        sides = [k for k, v in specs.items() if v.get("market") == symbol]
        if role == "mark-publisher":
            jobs.append(periodic(symbol + " calibration", 30, lambda s=symbol: calibrate(s)))
            jobs.append(publisher(symbol, sides))
        else:
            jobs.append(
                periodic(
                    symbol + " maker",
                    1,
                    lambda s=symbol, k=sides: quote_if_requested(m, s, k, payer, maker),
                )
            )
    if role == "mark-publisher" and m.config.get("covered"):
        jobs.append(publisher("SOL", list(m.config["covered"]), legacy=True))
    await asyncio.gather(*jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "role", choices=["mark-publisher", "covered-maker", "fee-refill", "seed-fees"]
    )
    asyncio.run(run(parser.parse_args().role))
