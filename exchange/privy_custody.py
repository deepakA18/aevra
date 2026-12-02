"""Finalized SPL deposits and sign-only Privy payouts for the private option book."""

import asyncio
import base64
import hashlib

from solders.hash import Hash
from solders.instruction import Instruction
from solders.message import Message
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import Transaction
from sqlalchemy import insert, select

from db.privy_custody import wallets
from engine import paper
from engine.pilot_book import record_deposit
from exchange.devnet import DEVNET_GENESIS
from exchange.vault import (
    ASSOCIATED_TOKEN_PROGRAM,
    TOKEN_PROGRAM,
    _create_ata_idempotent_ix,
    _transfer_checked_ix,
    get_ata,
)

MEMO = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
COMPUTE = "ComputeBudget111111111111111111111111111111"


class CustodyRPC:
    def __init__(self, http, url):
        self.http = http
        self.url = url

    async def call(self, method, *params):
        response = await self.http.post(
            self.url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}
        )
        response.raise_for_status()
        result = response.json()
        if "result" not in result:
            raise paper.PaperError("custody_rpc_unavailable", 503)
        return result["result"]

    async def check_network(self):
        if await self.call("getGenesisHash") != DEVNET_GENESIS:
            raise paper.PaperError("custody_network_mismatch", 503)


def received_amount(tx, signature, wallet, mint, internal):
    """Accept one external SPL transfer to the bound ATA, with matching token deltas."""
    if tx is None:
        raise paper.PaperError("deposit_not_finalized", 409)
    invalid = paper.PaperError("invalid_usdc_deposit", 422)
    meta = tx["meta"]
    txn = tx["transaction"]
    if not meta or meta["err"] is not None or txn["signatures"][0] != signature:
        raise invalid
    msg = txn["message"]
    keys = [entry["pubkey"] for entry in msg["accountKeys"]]
    moves = []
    for ix in msg["instructions"]:
        program = ix["programId"]
        parsed = ix.get("parsed", {})
        if program == str(TOKEN_PROGRAM) and parsed.get("type") in ("transfer", "transferChecked"):
            moves.append(parsed["info"])
        elif program == str(ASSOCIATED_TOKEN_PROGRAM) and parsed.get("type") in (
            "create",
            "createIdempotent",
        ):
            continue
        elif program not in (str(MEMO), COMPUTE):
            raise invalid
    if len(moves) != 1:
        raise invalid
    move = moves[0]
    dest = str(get_ata(Pubkey.from_string(wallet), Pubkey.from_string(mint)))
    if move["destination"] != dest or move["source"] == dest or move.get("mint", mint) != mint:
        raise invalid
    source_idx, dest_idx = keys.index(move["source"]), keys.index(dest)
    before = {b["accountIndex"]: b for b in meta["preTokenBalances"]}
    after = {b["accountIndex"]: b for b in meta["postTokenBalances"]}

    def atoms(row, owner):
        if row is None:
            return 0
        if (
            row["owner"] != owner
            or row["mint"] != mint
            or row["programId"] != str(TOKEN_PROGRAM)
            or row["uiTokenAmount"]["decimals"] != 6
        ):
            raise invalid
        return int(row["uiTokenAmount"]["amount"])

    sender = move.get("authority")
    if (
        not sender
        or sender in internal
        or not any(k["pubkey"] == sender and k["signer"] for k in msg["accountKeys"])
    ):
        raise invalid
    amount = atoms(after.get(dest_idx), wallet) - atoms(before.get(dest_idx), wallet)
    sent = atoms(before.get(source_idx), sender) - atoms(after.get(source_idx), sender)
    stated = move.get("amount") if "amount" in move else move["tokenAmount"]["amount"]
    if not 0 < amount < 2**63 or amount != sent or amount != int(stated):
        raise invalid
    return amount


async def claim_deposit(db, rpc, account, signature, scope, cap):
    try:
        Signature.from_string(signature)
    except ValueError as exc:
        raise paper.PaperError("invalid_deposit_signature", 422) from exc
    bindings = (await db.execute(select(wallets))).mappings().all()
    await db.rollback()
    wallet = next((row for row in bindings if row.account == account), None)
    if wallet is None:
        raise paper.PaperError("custody_wallet_unavailable", 503)
    await rpc.check_network()
    tx = await rpc.call(
        "getTransaction",
        signature,
        {"encoding": "jsonParsed", "commitment": "finalized", "maxSupportedTransactionVersion": 0},
    )
    try:
        amount = received_amount(
            tx, signature, wallet.address, wallet.mint, {w.address for w in bindings}
        )
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        raise paper.PaperError("invalid_usdc_deposit", 422) from exc
    receipt = dict(
        scope=scope,
        asset="USDC",
        type="settled_deposit",
        receipt_id=signature,
        account=account,
        amount_micro=amount,
    )
    await record_deposit(db, receipt, "solana-finalized/" + signature, scope, cap)
    return {"signature": signature, "amount_micro": amount}


def payout_transaction(payer, destination, mint, amount, request_id, blockhash):
    sender, dest, token = map(Pubkey.from_string, (payer, destination, mint))
    ata = get_ata(dest, token)
    instructions = [
        _create_ata_idempotent_ix(sender, ata, dest, token),
        _transfer_checked_ix(get_ata(sender, token), token, ata, sender, amount, 6),
        Instruction(MEMO, request_id.encode("ascii"), []),
    ]
    return Transaction.new_unsigned(
        Message.new_with_blockhash(instructions, sender, Hash.from_string(blockhash))
    )


class PrivyWalletProvider:
    def __init__(self, app_id, secret, auth_keys, owner_id):
        from privy import AuthorizationContext, PrivyClient, PrivyRequestOptions

        self.client = PrivyClient(app_id=app_id, app_secret=secret)
        self.options = PrivyRequestOptions(
            authorization_context=AuthorizationContext(authorization_private_keys=auth_keys)
        )
        self.owner_id = owner_id

    async def lookup(self, wallet_id):
        return await asyncio.to_thread(self.client.wallets.get, wallet_id)

    async def customer_wallet(self, scope, account):
        from privy import ConflictError, NotFoundError

        external = hashlib.sha256((scope + "/" + account).encode()).hexdigest()
        try:
            return await self.lookup("ext_wal_" + external)
        except NotFoundError:
            try:
                return await asyncio.to_thread(
                    self.client.wallets.create,
                    chain_type="solana",
                    external_id=external,
                    owner_id=self.owner_id,
                    idempotency_key=external,
                )
            except ConflictError:
                return await self.lookup("ext_wal_" + external)

    async def sign(self, wallet_id, tx):
        result = await asyncio.to_thread(
            self.client.wallets.solana.sign_transaction,
            wallet_id,
            bytes(tx),
            request_options=self.options,
        )
        return base64.b64decode(result.signed_transaction, validate=True)


async def bind_wallets(db, provider, scope, owners, payout_id, app_id, mint, hedge_signer):
    Pubkey.from_string(mint)
    async with db.begin():
        await paper.lock_book(db)
        for account in [paper.OPERATOR, *(paper.customer(o) for o in sorted(owners))]:
            w = await (
                provider.lookup(payout_id)
                if account == paper.OPERATOR
                else provider.customer_wallet(scope, account)
            )
            if (
                w.chain_type != "solana"
                or w.owner_id != provider.owner_id
                or w.archived_at
                or w.exported_at
                or w.additional_signers
                or w.address in (scope.split("/")[1], hedge_signer)
            ):
                raise RuntimeError(
                    "Custody wallet must be a distinct, active server-controlled Solana wallet"
                )
            Pubkey.from_string(w.address)
            values = dict(
                account=account, wallet_id=w.id, address=w.address, mint=mint, app_id=app_id
            )
            prior = (
                (await db.execute(select(wallets).where(wallets.c.account == account)))
                .mappings()
                .one_or_none()
            )
            if prior is None:
                await db.execute(insert(wallets).values(**values))
            elif dict(prior) != values:
                raise RuntimeError("Custody wallet binding changed")
