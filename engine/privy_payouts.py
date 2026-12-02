"""Reconcile funded pilot withdrawals using one separate Privy operator payout wallet."""

import argparse
import asyncio
import base64
import json
import logging
import os

import httpx
from solders.transaction import Transaction
from sqlalchemy import insert, select

from db.pilot_book import SCHEMA, withdrawals
from db.privy_custody import payouts, profile, wallets
from db.session import close_engine, get_session_factory, init_engine
from engine import paper
from engine.pilot_book import bind_scope, book_cap_micro, record_withdrawal_result
from exchange.devnet import pilot_scope
from exchange.privy_custody import (
    CustodyRPC,
    PrivyWalletProvider,
    bind_wallets,
    claim_deposit,
    payout_transaction,
)

logger = logging.getLogger(__name__)


async def reconcile_payout(factory, rpc, provider, scope, request_id):
    await rpc.check_network()
    async with factory.begin() as db:
        row = (
            (
                await db.execute(
                    select(withdrawals).where(withdrawals.c.id == request_id).with_for_update()
                )
            )
            .mappings()
            .one()
        )
        if row.state != "reserved":
            return row.state
        treasury = (
            (await db.execute(select(wallets).where(wallets.c.account == paper.OPERATOR)))
            .mappings()
            .one()
        )
        if await db.scalar(select(wallets.c.account).where(wallets.c.address == row.destination)):
            raise paper.PaperError("internal_payout_destination")
        journal = (
            (await db.execute(select(payouts).where(payouts.c.withdrawal_id == request_id)))
            .mappings()
            .one_or_none()
        )
        if journal is None:
            block = await rpc.call("getLatestBlockhash", {"commitment": "finalized"})
            tx = payout_transaction(
                treasury.address,
                row.destination,
                treasury.mint,
                row.amount_micro,
                request_id,
                block["value"]["blockhash"],
            )
            simulation = await rpc.call(
                "simulateTransaction",
                base64.b64encode(bytes(tx)).decode(),
                {"encoding": "base64", "sigVerify": False, "commitment": "confirmed"},
            )
            if simulation["value"]["err"] is not None:
                raise paper.PaperError("payout_simulation_failed", 409)
            wire = await provider.sign(treasury.wallet_id, tx)
            signed = Transaction.from_bytes(wire)
            signed.verify()
            if signed.message != tx.message or len(signed.signatures) != 1:
                raise RuntimeError("Privy returned a different payout transaction")
            signature = str(signed.signatures[0])
            await db.execute(
                insert(payouts).values(withdrawal_id=request_id, signature=signature, wire=wire)
            )
        else:
            signature, wire = journal.signature, journal.wire
    # A retry after timeout or process death uses these same signed bytes.
    response = await rpc.call(
        "getSignatureStatuses", [signature], {"searchTransactionHistory": True}
    )
    status = response["value"][0]
    if status is None:
        signature_sent = await rpc.call(
            "sendTransaction",
            base64.b64encode(wire).decode(),
            {"encoding": "base64", "preflightCommitment": "confirmed"},
        )
        if signature_sent != signature:
            raise RuntimeError("RPC returned a different payout signature")
        return "reserved"
    if status["confirmationStatus"] != "finalized":
        return "reserved"
    receipt = dict(
        type="withdrawal_result",
        asset="USDC",
        scope=scope,
        account=row.account,
        withdrawal_id=request_id,
        destination=row.destination,
        amount_micro=row.amount_micro,
        reference=signature,
        outcome="paid" if status["err"] is None else "failed",
    )
    async with factory() as db:
        return await record_withdrawal_result(db, receipt, "solana-finalized/" + signature, scope)


async def main(args):
    if (
        os.environ.get("PHOENIX_PILOT_BOOK_ENABLED") != "true"
        or os.environ.get("PHOENIX_PILOT_CUSTODY") != "privy"
    ):
        raise SystemExit("Private Privy custody is disabled")

    def setting(key):
        return os.environ["PHOENIX_PILOT_" + key]

    scope = pilot_scope()
    users = {s.strip() for s in setting("USERS").split(",") if s.strip()}
    if not users:
        raise SystemExit("Private pilot has no approved users")
    init_engine(setting("BOOK_DATABASE_URL"), schema=SCHEMA)
    try:
        factory = get_session_factory()
        async with httpx.AsyncClient(timeout=10) as http:
            rpc = CustodyRPC(http, setting("RPC_URL"))
            await rpc.check_network()
            async with factory() as db:
                await bind_scope(db, scope)
                if await db.scalar(select(profile.c.mode).where(profile.c.symbol == "SOL")) != "privy":
                    raise SystemExit("Start the private API with Privy custody first")
            if args.command == "credit-operator":
                cap = book_cap_micro()
                async with factory() as db:
                    print(await claim_deposit(db, rpc, paper.OPERATOR, args.signature, scope, cap))
                return
            provider = PrivyWalletProvider(
                os.environ["PRIVY_APP_ID"],
                os.environ["PRIVY_APP_SECRET"],
                json.loads(setting("PAYOUT_AUTH_KEYS")),
                setting("CUSTODY_OWNER_ID"),
            )
            try:
                mint = setting("USDC_MINT")
                info = (
                    await rpc.call(
                        "getAccountInfo",
                        mint,
                        {"encoding": "jsonParsed", "commitment": "finalized"},
                    )
                )["value"]
                from exchange.vault import TOKEN_PROGRAM

                if (
                    not info
                    or info["owner"] != str(TOKEN_PROGRAM)
                    or info["data"]["parsed"]["type"] != "mint"
                    or info["data"]["parsed"]["info"]["decimals"] != 6
                    or not info["data"]["parsed"]["info"]["isInitialized"]
                ):
                    raise SystemExit("Configured mint must be an initialized six-decimal SPL token")
                async with factory() as db:
                    await bind_wallets(
                        db,
                        provider,
                        scope,
                        users,
                        setting("PAYOUT_WALLET_ID"),
                        os.environ["PRIVY_APP_ID"],
                        mint,
                        setting("SIGNER"),
                    )
                while True:
                    async with factory() as db:
                        pending = list(
                            await db.scalars(
                                select(withdrawals.c.id).where(withdrawals.c.state == "reserved")
                            )
                        )
                    for request_id in pending:
                        try:
                            await reconcile_payout(factory, rpc, provider, scope, request_id)
                        except Exception as exc:
                            # SDK exception bodies can include wallet request details.
                            logger.warning(
                                "Payout %s remains reserved (%s)", request_id, type(exc).__name__
                            )
                    if args.command == "once":
                        break
                    await asyncio.sleep(5)
            finally:
                provider.client.close()
    finally:
        await close_engine()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("once")
    commands.add_parser("run")
    commands.add_parser("credit-operator").add_argument("signature")
    asyncio.run(main(parser.parse_args()))
