"""Exercise the operator pilot with Phoenix/Ember binaries and public Rise test actors.

Starts a fresh loopback validator. A local fixture provides the venue HTTP views
and signature service. Solana RPC executes and finalizes the actual instruction.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, utils
from fastapi.testclient import TestClient
from solana.exceptions import SolanaRpcException
from solana.rpc.api import Client
from solana.rpc.types import TxOpts
from solders.compute_budget import set_compute_unit_limit
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from sqlalchemy.engine import make_url

GATEWAY = Path(__file__).resolve().parents[1] / "services/phoenix-gateway"
FIXTURE = GATEWAY / "node_modules/@ellipsis-labs/rise/test-fixtures/default-localnet.json"


@contextmanager
def isolated_database(admin_url):
    """A new database isolates each validator genesis and every test receipt."""
    database_name = "aevra_fixture_" + uuid4().hex
    admin = make_url(admin_url).set(drivername="postgresql")

    async def ddl(command):
        conn = await asyncpg.connect(admin.render_as_string(hide_password=False))
        try:
            await conn.execute(command + ' DATABASE "' + database_name + '"')
        finally:
            await conn.close()

    asyncio.run(ddl("CREATE"))
    try:
        url = admin.set(database=database_name).render_as_string(hide_password=False)
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "db/alembic/alembic.ini", "upgrade", "head"],
            cwd=GATEWAY.parents[1],
            env={**os.environ, "DATABASE_URL": url},
            check=True,
        )
        yield url
    finally:
        asyncio.run(ddl("DROP"))


def test_identity_config(owner):
    key = ec.generate_private_key(ec.SECP256R1())

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=")

    head = encode(b'{"alg":"ES256"}')
    data = encode(
        json.dumps(
            dict(sub=owner, exp=int(time.time()) + 600, aud="local-pilot", iss="privy.io")
        ).encode()
    )
    message = head + b"." + data
    r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    token = (message + b"." + encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))).decode()
    return token, key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


def seed(rpc, fixture):
    keys = {}
    for actor in fixture["signers"]:
        seed = (fixture["keypairBaseSeed"] + "-" + actor["seed"]).encode()
        key = Keypair.from_seed(hashlib.sha256(seed).digest())
        assert str(key.pubkey()) == actor["pubkey"]
        keys[actor["seed"]] = key
        if actor["initialLamports"] and actor["seed"] != "payer":
            sig = rpc.request_airdrop(key.pubkey(), actor["initialLamports"]).value
            rpc.confirm_transaction(sig, commitment="confirmed")
    payer = keys["payer"]

    def send(ixs):
        needed = {m.pubkey for ix in ixs for m in ix.accounts if m.is_signer} | {payer.pubkey()}
        signers = [key for key in keys.values() if key.pubkey() in needed]
        tx = Transaction.new_signed_with_payer(
            [set_compute_unit_limit(1_400_000), *ixs],
            payer.pubkey(),
            signers,
            rpc.get_latest_blockhash().value.blockhash,
        )
        sig = rpc.send_raw_transaction(
            bytes(tx), opts=TxOpts(skip_preflight=False, preflight_commitment="confirmed")
        ).value
        assert rpc.confirm_transaction(sig, commitment="confirmed").value[0].err is None

    for tx in fixture["setupTransactions"]:
        instructions = [
            Instruction(
                Pubkey.from_string(ix["programId"]),
                base64.b64decode(ix["dataBase64"]),
                [
                    AccountMeta(Pubkey.from_string(m["pubkey"]), m["isSigner"], m["isWritable"])
                    for m in ix["accounts"]
                ],
            )
            for ix in tx["instructions"]
        ]
        # The fixture groups setup actions for a VM without UDP packet limits.
        if tx["name"] in {"createFakeUsdcMint", "initializeExchange"}:
            send(instructions)
        else:
            for ix in instructions:
                send([ix])
    return keys


def exercise(rpc, rpc_url, fixture, directory, database, privy_custody=False):
    sys.path.insert(0, str(GATEWAY.parents[1]))
    from exchange.devnet import DEVNET_GENESIS
    from exchange.phoenix_gateway import PHOENIX_MAINNET_GENESIS

    keys = seed(rpc, fixture)
    actor = next(a for a in fixture["actors"] if a["name"] == "taker0")
    order = None
    signatures = []
    fills = []
    market = next(m for m in fixture["markets"] if m["symbol"] == "SOL")

    class Views(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if self.path == "/v1/markets/SOL":
                self.send_header("X-Solana-Genesis", PHOENIX_MAINNET_GENESIS)
            elif self.path == "/v1/devnet/markets/SOL/book":
                self.send_header("X-Solana-Genesis", DEVNET_GENESIS)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            # Present the devnet identity to the application in this loopback-only fixture.
            # Every other RPC method runs on the disposable validator created by main().
            if self.path != "/rpc":
                self.send_error(404)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body["method"] == "getGenesisHash":
                self.reply(dict(jsonrpc="2.0", id=body["id"], result=DEVNET_GENESIS))
            else:
                self.reply(httpx.post(rpc_url, json=body, timeout=10).json())

        def do_GET(self):
            if self.path == "/v1/markets/SOL":
                self.reply(
                    dict(
                        symbol="SOL",
                        venue="phoenix",
                        timestamp_ms=time.time_ns() // 1_000_000,
                        oracle_price_usd=150,
                        mark_price_usd=150,
                    )
                )
            elif self.path == "/v1/devnet/markets/SOL/book":
                self.reply(
                    dict(
                        symbol="SOL",
                        slot=rpc.get_slot().value,
                        bids=[[149.5, 20]],
                        asks=[[150.5, 20]],
                    )
                )
            elif self.path == "/v1/market/SOL/stats/latest":
                self.reply(
                    dict(
                        symbol="SOL",
                        timestamp_ms=str(time.time_ns() // 1_000_000),
                        mark_price=150,
                        oracle_price=150,
                        prev_day_mark_price=150,
                        open_interest=0,
                        day_volume_usd=0,
                        day_volume_base=0,
                        current_funding_rate=0,
                        eight_hour_funding_rate=0,
                        annualized_funding_rate=0,
                    )
                )
            elif self.path.startswith("/v1/trader/state/" + actor["pubkey"]):
                fields = (
                    "effectiveCollateral effectiveCollateralForWithdrawals withdrawableQuoteCollateral "
                    "lockedDepositRemaining unrealizedPnl discountedUnrealizedPnl unsettledFundingOwed "
                    "accumulatedFunding portfolioValue maintenanceMargin cancelMargin initialMargin initialMarginForWithdrawals"
                )
                margin = {k: dict(value=0, decimals=6, ui="0") for k in fields.split()}
                cash = actor["phoenixDepositAtoms"]
                for k in ("effectiveCollateral", "withdrawableQuoteCollateral", "portfolioValue"):
                    margin[k] = dict(value=cash, decimals=6, ui=str(cash / 1e6))
                margin.update(riskState="healthy", riskTier="safe", positions={})
                sub = dict(subaccountIndex=0, sequence=1, collateral=str(cash), margin=margin)
                lots = sum(int(f["baseLotsDelta"]) for f in fills)
                if lots:
                    sub["positions"] = [
                        dict(
                            symbol="SOL",
                            positionSequenceNumber="1",
                            basePositionLots=str(lots),
                            entryPriceTicks="0",
                            virtualQuotePositionLots="0",
                            unsettledFundingQuoteLots="0",
                            accumulatedFundingQuoteLots="0",
                            takeProfitTriggers=[],
                            stopLossTriggers=[],
                            conditionalTakeProfitTriggers=[],
                            conditionalStopLossTriggers=[],
                        )
                    ]
                caps = {k: {"immediate": True} for k in actor["capabilities"]}
                self.reply(
                    dict(
                        authority=actor["pubkey"],
                        traderPdaIndex=0,
                        slot=rpc.get_slot().value,
                        slotIndex=0,
                        snapshot=dict(
                            version=1,
                            capabilities=dict(flags=1, state="active", capabilities=caps),
                            makerFeeOverrideMultiplier=1,
                            takerFeeOverrideMultiplier=1,
                            subaccounts=[sub],
                        ),
                    )
                )
            elif self.path.startswith("/v1/traders/" + actor["traderAccount"] + "/trades_v2"):
                self.reply(dict(data=fills, hasMore=False, nextCursor=None))
            else:
                self.send_error(404)

    class Signer(Views):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/sign-phoenix-order" and body["id"] == order
            assert body["signer"] == actor["pubkey"] and body["quantity"] == "0.25"
            sig = keys[actor["seed"]].sign_message(base64.b64decode(body["message_base64"]))
            signatures.append(sig)
            self.reply({"signature_base64": base64.b64encode(bytes(sig)).decode()})

    socket_path = str(directory / "sign")
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Views) as http,
        socketserver.UnixStreamServer(socket_path, Signer) as signer,
    ):
        for server in (http, signer):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        config = dict(
            ENABLED="true",
            RPC_URL=f"http://127.0.0.1:{http.server_port}/rpc",
            API_URL=f"http://127.0.0.1:{http.server_port}",
            AUTHORITY=actor["pubkey"],
            SIGNER=actor["pubkey"],
            SIGNER_SOCKET=socket_path,
            GENESIS_HASH=DEVNET_GENESIS,
            PDA_INDEX="0",
            SUBACCOUNT_INDEX="0",
            MAX_ORDER_SOL="0.25",
            MAX_NET_SOL="1",
            MAX_COLLATERAL_USDC=str(actor["phoenixDepositAtoms"] // 1_000_000),
            SLIPPAGE_BPS="80",
            DATABASE_URL=database,
        )
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        env["PHOENIX_DEVNET_API_URL"] = config["API_URL"]
        env.update({"PHOENIX_PILOT_" + k: v for k, v in config.items()})

        def pilot(*args):
            return subprocess.check_output(
                ["bun", "src/pilot-cli.ts", *args], cwd=GATEWAY, env=env, text=True, timeout=40
            ).strip()

        # The funded API and its worker use an isolated ledger. Only this fixture
        # holds the throwaway identity and custodian keys.
        from api.pilot_app import app

        owner = "did:privy:pilot-fixture"
        token, pem = test_identity_config(owner)
        custodian = ed25519.Ed25519PrivateKey.generate()
        scope = "/".join([config["GENESIS_HASH"], actor["pubkey"], "0", "0"])
        settings = dict(
            env,
            PHOENIX_PILOT_BOOK_ENABLED="true",
            PHOENIX_PILOT_CUSTODY="privy" if privy_custody else "attested",
            PHOENIX_PILOT_USERS=owner,
            PHOENIX_PILOT_BOOK_CAP_MICRO="250000000" if privy_custody else "10000000000",
            PHOENIX_PILOT_BOOK_DATABASE_URL=database,
            PHOENIX_PILOT_CUSTODIAN_PUBLIC_KEY=base64.b64encode(
                custodian.public_key().public_bytes_raw()
            ).decode(),
            PRIVY_APP_ID="local-pilot",
            PRIVY_JWT_VERIFICATION_KEY=pem,
            PHOENIX_GATEWAY_URL=config["API_URL"],
        )

        def attest(receipt):
            msg = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
            return dict(
                receipt=receipt, signature_base64=base64.b64encode(custodian.sign(msg)).decode()
            )

        with patch.dict(os.environ, settings), TestClient(app) as customer:
            path = "/api/pilot/"
            assert customer.get(path + "portfolio").status_code == 401
            customer.headers["Authorization"] = "Bearer " + token
            assert customer.get(path + "portfolio").json()["cash_micro"] == 0
            assert customer.get("/api/paper/portfolio").status_code == 404
            if privy_custody:
                from privy_custody_fixture import exercise_custody

                exercise_custody(customer, rpc, keys, fixture["mints"][0]["pubkey"], owner, scope)
            else:
                for account in ("operator", "customer/" + owner):
                    receipt = dict(
                        type="settled_deposit",
                        scope=scope,
                        asset="USDC",
                        receipt_id=str(uuid4()),
                        amount_micro=1_000_000_000,
                        account=account,
                    )
                    attest_deposit = attest(receipt)
                    forged = dict(attest_deposit, receipt=dict(receipt, amount_micro=1))
                    assert customer.post(path + "custody/deposits", json=forged).status_code == 403
                    for _ in range(2):
                        customer.post(
                            path + "custody/deposits", json=attest_deposit
                        ).raise_for_status()
                assert customer.get(path + "portfolio").json()["cash_micro"] == 1_000_000_000
                withdrawal = dict(
                    withdrawal_id=str(uuid4()), amount_micro=125_000, destination=actor["pubkey"]
                )
                for _ in range(2):
                    assert (
                        customer.post(path + "withdrawals", json=withdrawal).json()["state"]
                        == "reserved"
                    )
                outcome = attest(
                    dict(
                        **withdrawal,
                        type="withdrawal_result",
                        scope=scope,
                        asset="USDC",
                        account="customer/" + owner,
                        outcome="paid",
                        reference=str(uuid4()),
                    )
                )
                for _ in range(2):
                    assert (
                        customer.post(path + "custody/withdrawal-results", json=outcome).json()[
                            "state"
                        ]
                        == "paid"
                    )
            assert customer.get(path + "portfolio").json()["cash_micro"] == (
                124_875_000 if privy_custody else 999_875_000
            )
            # The stock local fixture quotes +/-33 bps; production's 10 bps band must decline.
            with patch.object(app.state, "slippage_bps", 10):
                rejected = customer.post(
                    path + "quotes", json=dict(action="buy", kind="call", strike=75, quantity=1)
                )
                assert (
                    rejected.status_code == 409
                    and rejected.json()["detail"] == "insufficient_hedge_depth"
                )
            assert pilot("sync-book") == "balanced"
            ticket = customer.post(
                path + "quotes", json=dict(action="buy", kind="call", strike=75, quantity=1)
            )
            ticket.raise_for_status()
            purchase = customer.post(path + "quotes/" + ticket.json()["id"] + "/execute")
            purchase.raise_for_status()
            for _ in range(20):
                candidate = pilot("sync-book")
                if candidate != "balanced":
                    order = candidate
                    break
                time.sleep(0.2)
            assert order is not None
            assert pilot("sync-book") == order
            close_ticket = customer.post(
                path + "quotes",
                json=dict(
                    action="close",
                    kind="call",
                    strike=75,
                    quantity=1,
                    position_id=ticket.json()["id"],
                ),
            )
            close_ticket.raise_for_status()
            assert pilot("reconcile", order) == "signed"
            assert len(signatures) == 1
            result = rpc.confirm_transaction(signatures[0], commitment="finalized").value[0]
            assert result.err is None
            assert pilot("reconcile", order) == "unknown"
            # Replay a venue-history fixture only after real local-chain finality.
            # Missing history must retain the reservation across process restarts.
            qty = int(0.25 * 10 ** market["baseLotDecimals"])
            fills.append(
                dict(
                    userId=1,
                    traderId=1,
                    traderPdaIndex=0,
                    subaccountIndex=0,
                    marketSymbol="SOL",
                    signature=str(signatures[0]),
                    timestamp=int(time.time()),
                    slot=result.slot,
                    slotIndex=0,
                    eventIndex=0,
                    instructionIndex=0,
                    instructionType="placeMarketOrder",
                    baseLotsBefore="0",
                    baseLotsAfter=str(qty),
                    baseLotsDelta=str(qty),
                    virtualQuoteLotsBefore="0",
                    virtualQuoteLotsAfter="0",
                    virtualQuoteLotsDelta="0",
                    price=market["liquidity"]["asks"][0]["priceUsd"],
                    realizedPnl="0",
                    fees="0",
                    liquidity="taker",
                    tradeType="market",
                )
            )
            assert pilot("reconcile", order) == "confirmed"
            receipt = json.loads(pilot("status", order))[0]
            assert receipt["execution"]["slot"] == result.slot
            assert receipt["execution"]["fills"][0]["lots"] == str(qty)
            print(
                f"Finalized a 0.25 SOL fixture hedge at local slot {result.slot}; replay matched the indexed fill."
            )
            closing = customer.post(path + "quotes/" + close_ticket.json()["id"] + "/execute")
            if closing.status_code == 409 and closing.json()["detail"] == "quote_expired":
                close_ticket = customer.post(
                    path + "quotes",
                    json=dict(
                        action="close",
                        kind="call",
                        strike=75,
                        quantity=1,
                        position_id=ticket.json()["id"],
                    ),
                )
                closing = customer.post(path + "quotes/" + close_ticket.json()["id"] + "/execute")
            closing.raise_for_status()
            assert customer.get(path + "portfolio").json()["positions"][0]["held"] == 0
            order = None
            for _ in range(20):
                candidate = pilot("sync-book")
                if candidate != "balanced":
                    order = candidate
                    break
                time.sleep(0.25)
            assert order and json.loads(pilot("status", order))[0]["side"] == "sell"
            assert pilot("reconcile", order) == "signed" and len(signatures) == 2
            unwind = rpc.confirm_transaction(signatures[1], commitment="finalized").value[0]
            assert unwind.err is None
            fills.append(
                dict(
                    fills[0],
                    signature=str(signatures[1]),
                    slot=unwind.slot,
                    baseLotsBefore=str(qty),
                    baseLotsAfter="0",
                    baseLotsDelta=str(-qty),
                    price=market["liquidity"]["bids"][0]["priceUsd"],
                )
            )
            assert pilot("reconcile", order) == "confirmed"
            assert pilot("sync-book") == "balanced"
            risk = customer.get(path + "risk").json()
            assert int(risk["venue"]["position_nanos"]) == 0 and float(risk["target_sol"]) == 0
            print(
                f"Closed the option and finalized the offsetting hedge at local slot {unwind.slot}."
            )

            # Fast-forward only the accrued funding in this throwaway database.
            # The running private worker must close the lot and update the hedge target.
            ticket = customer.post(
                path + "quotes", json=dict(action="buy", kind="call", strike=75, quantity=1)
            )
            ticket.raise_for_status()
            buy = customer.post(path + "quotes/" + ticket.json()["id"] + "/execute")
            buy.raise_for_status()

            async def accrue_fixture_funding():
                conn = await asyncpg.connect(database)
                try:
                    await conn.execute("""UPDATE phoenix_pilot_book.phoenix_continuous_funding_index
                        SET index_rate_ms = index_rate_ms + 1200 * 3600000::bigint
                        WHERE strike=75 AND kind='call'""")
                finally:
                    await conn.close()

            asyncio.run(accrue_fixture_funding())
            for _ in range(40):
                portfolio = customer.get(path + "portfolio").json()
                forced = [
                    t for t in portfolio["trades"] if t["close_reason"] == "funding_depletion"
                ]
                if forced:
                    break
                time.sleep(0.25)
            assert len(forced) == 1 and forced[0]["operator_absorbed_micro"] > 0
            assert portfolio["cash_micro"] == 0 and all(
                lot["held"] == 0 for lot in portfolio["positions"]
            )
            risk = customer.get(path + "risk").json()
            assert float(risk["target_sol"]) == 0
            assert risk["operator_absorbed_micro"] == forced[0]["operator_absorbed_micro"]
            print(
                "Settled a private pilot funding shortfall with zero customer debt and a flat hedge target."
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phoenix-program", required=True, type=Path)
    parser.add_argument("--ember-program", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18899)
    parser.add_argument(
        "--privy-custody",
        action="store_true",
        help="Exercise finalized SPL deposits and operator payouts using a local Privy API fixture",
    )
    args = parser.parse_args()
    database = os.environ["PHOENIX_PILOT_TEST_DATABASE_URL"]
    fixture = json.loads(FIXTURE.read_text())
    url = f"http://127.0.0.1:{args.port}"
    rpc = Client(url, commitment="confirmed", timeout=3)

    def ready():
        try:
            return rpc.is_connected()
        except SolanaRpcException:
            return False

    if ready():
        raise RuntimeError("Choose an unused validator port")
    with tempfile.TemporaryDirectory(prefix="aevra-vm-", dir="/tmp") as tmp, ExitStack() as cleanup:
        directory = Path(tmp)
        log = cleanup.enter_context((directory / "node.log").open("wb"))
        cmd = [
            "solana-test-validator",
            "--quiet",
            "--ledger",
            str(directory / "ledger"),
            "--bind-address",
            "127.0.0.1",
            "--rpc-port",
            str(args.port),
            "--gossip-port",
            str(args.port + 2),
            "--dynamic-port-range",
            f"{args.port + 5}-{args.port + 55}",
            "--faucet-port",
            str(args.port + 56),
            "--mint",
            next(k["pubkey"] for k in fixture["signers"] if k["seed"] == "payer"),
        ]
        for name, path in (("phoenixEternal", args.phoenix_program), ("ember", args.ember_program)):
            cmd.extend(["--bpf-program", fixture["programs"][name], str(path.resolve(strict=True))])
        node = subprocess.Popen(cmd, stdout=log, stderr=log)

        def stop():
            node.terminate()
            try:
                node.wait(timeout=10)
            except subprocess.TimeoutExpired:
                node.kill()
                node.wait()

        cleanup.callback(stop)
        for _ in range(100):
            if node.poll() is not None:
                raise RuntimeError("Local validator exited during startup")
            if ready():
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Local validator startup timed out")
        with isolated_database(database) as fresh_db:
            exercise(rpc, url, fixture, directory, fresh_db, args.privy_custody)


if __name__ == "__main__":
    main()
