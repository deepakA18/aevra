"""Loopback Privy API fixture exercising the locked SDK with real local SPL transfers."""

import base64
import json
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

from privy import PrivyClient, generate_p256_key_pair
from solana.rpc.types import TxOpts
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import Transaction

from db.session import get_session_factory
from engine.privy_payouts import reconcile_payout
from exchange.privy_custody import (
    PrivyWalletProvider,
    bind_wallets,
    claim_deposit,
    payout_transaction,
)
from exchange.vault import TOKEN_PROGRAM, _create_ata_idempotent_ix, get_ata


def exercise_custody(customer, rpc, keys, mint, owner, scope):
    payer, treasury, receiving = keys["payer"], Keypair(), Keypair()
    minted = Pubkey.from_string(mint)
    api = "/api/pilot/"
    signed = []
    created = []

    def submit(tx):
        sig = rpc.send_raw_transaction(
            bytes(tx), opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed")
        ).value
        assert rpc.confirm_transaction(sig, commitment="finalized").value[0].err is None
        return str(sig)

    def signed_transfer(to, amount=125_000_000):
        tx = payout_transaction(
            str(payer.pubkey()),
            str(to),
            mint,
            amount,
            str(uuid4()),
            str(rpc.get_latest_blockhash().value.blockhash),
        )
        tx.sign([payer], tx.message.recent_blockhash)
        return submit(tx)

    # Mint fixture USDC into the external funding wallet.
    source = get_ata(payer.pubkey(), minted)
    mint_info = rpc.get_account_info_json_parsed(minted).value.data.parsed["info"]
    authority = next(
        key for key in keys.values() if str(key.pubkey()) == mint_info["mintAuthority"]
    )
    mint_to = Instruction(
        TOKEN_PROGRAM,
        struct.pack("<BQ", 7, 250_000_001),
        [
            AccountMeta(minted, False, True),
            AccountMeta(source, False, True),
            AccountMeta(authority.pubkey(), True, False),
        ],
    )
    submit(
        Transaction.new_signed_with_payer(
            [_create_ata_idempotent_ix(payer.pubkey(), source, payer.pubkey(), minted), mint_to],
            payer.pubkey(),
            list({payer.pubkey(): payer, authority.pubkey(): authority}.values()),
            rpc.get_latest_blockhash().value.blockhash,
        )
    )
    gas = rpc.request_airdrop(treasury.pubkey(), 10_000_000).value
    rpc.confirm_transaction(gas, commitment="finalized")

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, code=200):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def wallet(self, key, wallet_id):
            self.reply(
                dict(
                    id=wallet_id,
                    address=str(key.pubkey()),
                    owner_id="fixture-quorum",
                    created_at=1,
                    chain_type="solana",
                    policy_ids=[],
                    additional_signers=[],
                )
            )

        def do_GET(self):
            if self.path == "/v1/wallets/treasury":
                return self.wallet(treasury, "treasury")
            if created and self.path == "/v1/wallets/ext_wal_" + created[0]:
                return self.wallet(receiving, "customer")
            self.reply({"error": "wallet not found"}, 404)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/wallets":
                assert data["owner_id"] == "fixture-quorum" and not created
                created.append(data["external_id"])
                return self.wallet(receiving, "customer")
            assert self.path == "/v1/wallets/treasury/rpc" and data["method"] == "signTransaction"
            assert self.headers.get("privy-authorization-signature")
            tx = Transaction.from_bytes(base64.b64decode(data["params"]["transaction"]))
            tx.sign([treasury], tx.message.recent_blockhash)
            signed.append(str(tx.signatures[0]))
            self.reply(
                dict(
                    method="signTransaction",
                    data=dict(
                        encoding="base64", signed_transaction=base64.b64encode(bytes(tx)).decode()
                    ),
                )
            )

    scope_rpc = customer.app.state.custody_rpc
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = PrivyClient(
            app_id="local-pilot",
            app_secret="fixture",
            base_url=f"http://127.0.0.1:{server.server_port}",
        )
        with patch("privy.PrivyClient", return_value=client):
            provider = PrivyWalletProvider(
                "local-pilot", "fixture", [generate_p256_key_pair().private_key], "fixture-quorum"
            )

        async def bind():
            async with get_session_factory()() as db:
                await bind_wallets(
                    db,
                    provider,
                    scope,
                    {owner},
                    "treasury",
                    "local-pilot",
                    mint,
                    scope.split("/")[1],
                )

        for _ in range(2):
            customer.portal.call(bind)
        assert len(created) == 1
        assert customer.get(api + "custody/wallet").json()["address"] == str(receiving.pubkey())
        operator_deposit = signed_transfer(treasury.pubkey())
        deposit = signed_transfer(receiving.pubkey())

        async def operator_credit():
            async with get_session_factory()() as db:
                return await claim_deposit(
                    db,
                    scope_rpc,
                    "operator",
                    operator_deposit,
                    scope,
                    customer.app.state.capital_cap,
                )

        customer.portal.call(operator_credit)
        assert (
            customer.post(api + "custody/verify", json={"signature": operator_deposit}).status_code
            == 422
        )
        for _ in range(2):
            result = customer.post(api + "custody/verify", json={"signature": deposit})
            assert result.status_code == 200, result.text
        assert customer.get(api + "portfolio").json()["cash_micro"] == 125_000_000
        excess = signed_transfer(receiving.pubkey(), 1)
        refusal = customer.post(api + "custody/verify", json={"signature": excess})
        assert refusal.status_code == 409 and refusal.json()["detail"] == "pilot_deposit_cap"
        rid = str(uuid4())
        params = dict(withdrawal_id=rid, amount_micro=125_000, destination=str(payer.pubkey()))
        assert (
            customer.post(
                api + "withdrawals", json=dict(params, destination=str(receiving.pubkey()))
            ).status_code
            == 422
        )
        for _ in range(2):
            assert customer.post(api + "withdrawals", json=params).json()["state"] == "reserved"
        original = scope_rpc.call

        async def lost(method, *args):
            result = await original(method, *args)
            if method == "sendTransaction":
                raise TimeoutError("lost broadcast acknowledgement")
            return result

        async def reconcile():
            return await reconcile_payout(get_session_factory(), scope_rpc, provider, scope, rid)

        with patch.object(scope_rpc, "call", lost):
            try:
                customer.portal.call(reconcile)
            except TimeoutError:
                pass
            else:
                raise AssertionError("Expected a lost acknowledgement")
        assert len(signed) == 1
        sig = Signature.from_string(signed[0])
        assert rpc.confirm_transaction(sig, commitment="finalized").value[0].err is None
        for _ in range(2):
            assert customer.portal.call(reconcile) == "paid"
        assert len(signed) == 1 and customer.get(api + "withdrawals/" + rid).json()[
            "reference"
        ] == str(sig)
        assert (
            int(rpc.get_token_account_balance(source, commitment="finalized").value.amount)
            >= 125_000
        )
        client.close()
    print(
        "Verified finalized SPL deposits and one separate operator-wallet payout after losing the RPC acknowledgement."
    )
