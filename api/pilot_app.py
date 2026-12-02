"""Private, separately deployed option book for a capped Phoenix operator account."""

import asyncio
import base64
import os
import time
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Literal

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from api.auth import AuthError
from api.routes import paper as routes
from db.pilot_book import SCHEMA, deposits
from db.privy_custody import payouts, profile, wallets
from db.session import close_engine, get_session_factory, init_engine
from engine import paper
from engine.pilot_book import (
    bind_scope,
    book_cap_micro,
    credit,
    mark_loop,
    reserve_withdrawal,
    settle_withdrawal,
)
from exchange.devnet import pilot_scope
from exchange.phoenix_gateway import PhoenixMarketData
from exchange.privy_custody import CustodyRPC, claim_deposit


@asynccontextmanager
async def lifespan(app):
    if os.environ.get("PHOENIX_PILOT_BOOK_ENABLED") != "true":
        raise RuntimeError("Private pilot book disabled")
    prefix = "PHOENIX_PILOT_"
    scope = pilot_scope()
    users = frozenset(filter(None, (x.strip() for x in os.environ[prefix + "USERS"].split(","))))
    cap = book_cap_micro()
    app.state.slippage_bps = int(os.getenv(prefix + "SLIPPAGE_BPS", "10"))
    if not 0 < app.state.slippage_bps < 10_000:
        raise RuntimeError("Invalid pilot oracle slippage band")
    if not users or not 0 < cap < 2**63:
        raise RuntimeError("Pilot requires approved users and a USDC book cap")
    app.state.privy_app_id = os.environ["PRIVY_APP_ID"]
    app.state.pilot = True
    app.state.pilot_scope = scope
    app.state.approved_users = users
    app.state.capital_cap = cap
    mode = app.state.custody_mode = os.getenv(prefix + "CUSTODY", "attested")
    if mode not in ("attested", "privy"):
        raise RuntimeError("Unknown custody provider")
    if mode == "attested":
        app.state.custodian = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(os.environ[prefix + "CUSTODIAN_PUBLIC_KEY"], validate=True)
        )
    init_engine(os.environ[prefix + "BOOK_DATABASE_URL"], schema=SCHEMA)
    try:
        factory = get_session_factory()
        async with httpx.AsyncClient(
            base_url=os.environ["PHOENIX_GATEWAY_URL"], timeout=7
        ) as gateway:
            if mode == "privy":
                app.state.custody_rpc = CustodyRPC(
                    gateway, os.environ[prefix + "RPC_URL"]
                )
                await app.state.custody_rpc.check_network()
            async with factory() as db:
                await bind_scope(db, scope)
                async with db.begin():
                    await paper.lock_book(db)
                    bound = await db.scalar(select(profile.c.mode).where(profile.c.symbol == "SOL"))
                    if bound is None:
                        if mode == "privy" and await db.scalar(select(deposits.c.receipt_id).limit(1)):
                            raise RuntimeError(
                                "Existing custody balances require reconciliation before switching providers"
                            )
                        await db.execute(pg_insert(profile).values(symbol="SOL", mode=mode))
                    elif bound != mode:
                        raise RuntimeError("Private ledger belongs to a different custody provider")
            venue = app.state.sol_venue = PhoenixMarketData(gateway, execution_depth=True)
            wakeup = app.state.paper_hedge_wakeup = asyncio.Event()
            worker = asyncio.create_task(mark_loop(factory, venue.snapshot, wakeup, scope))
            try:
                yield
            finally:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
    finally:
        await close_engine()


async def principal(request: Request, response: Response):
    owner = await routes.principal(request, response)
    claims = request.state.auth_identity.claims
    if (
        claims.get("iss") != "privy.io"
        or claims.get("aud") != request.app.state.privy_app_id
        or type(claims.get("exp")) not in (int, float)
        or not claims["exp"] > time.time()
    ):
        raise HTTPException(401, "Invalid pilot session")
    if owner not in request.app.state.approved_users:
        raise HTTPException(403, "Account is outside the private pilot")
    return owner


class Deposit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: Literal["settled_deposit"]
    scope: Annotated[str, Field(min_length=1, max_length=200)]
    asset: Literal["USDC"]
    receipt_id: Annotated[str, Field(min_length=1, max_length=160)]
    account: Annotated[str, Field(min_length=1, max_length=200)]
    amount_micro: Annotated[int, Field(gt=0, lt=2**63)]


class AttestedDeposit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: Deposit
    signature_base64: Annotated[str, Field(min_length=88, max_length=88)]


app = FastAPI(title="Aevra private option pilot", lifespan=lifespan)
app.dependency_overrides[routes.principal] = principal
app.include_router(routes.contracts, prefix="/api/pilot")


@app.exception_handler(AuthError)
async def auth_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


@app.post("/api/pilot/custody/deposits")
async def deposit(body: AttestedDeposit, request: Request, db: routes.DB):
    if request.app.state.custody_mode != "attested":
        raise HTTPException(404, "External deposit callbacks disabled")
    if body.receipt.account != paper.OPERATOR and body.receipt.account not in {
        paper.customer(owner) for owner in request.app.state.approved_users
    }:
        raise HTTPException(403, "Deposit beneficiary mismatch")
    try:
        await credit(
            db,
            body.receipt.model_dump(),
            body.signature_base64,
            request.app.state.custodian,
            request.app.state.pilot_scope,
            request.app.state.capital_cap,
        )
    except paper.PaperError as exc:
        raise HTTPException(exc.status, exc.code) from exc
    return {"receipt_id": body.receipt.receipt_id}


class Withdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    withdrawal_id: Annotated[str, Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]
    amount_micro: Annotated[int, Field(gt=0, lt=2**63)]
    destination: Annotated[str, Field(min_length=32, max_length=44)]


class WithdrawalReceipt(Withdrawal):
    type: Literal["withdrawal_result"]
    asset: Literal["USDC"]
    scope: str
    account: str
    outcome: Literal["paid", "failed"]
    reference: Annotated[str, Field(min_length=1, max_length=160)]


class AttestedWithdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: WithdrawalReceipt
    signature_base64: Annotated[str, Field(min_length=88, max_length=88)]


@app.exception_handler(paper.PaperError)
async def book_error(request, exc):
    return JSONResponse({"detail": exc.code}, status_code=exc.status)


@app.post("/api/pilot/withdrawals")
async def request_payout(body: Withdrawal, request: Request, owner: routes.Owner, db: routes.DB):
    from solders.pubkey import Pubkey

    try:
        Pubkey.from_string(body.destination)
    except ValueError as exc:
        raise HTTPException(422, "Invalid Solana destination") from exc
    if request.app.state.custody_mode == "privy":
        own = await db.scalar(
            select(wallets.c.address).where(wallets.c.account == paper.customer(owner))
        )
        internal = await db.scalar(
            select(wallets.c.account).where(wallets.c.address == body.destination)
        )
        await db.rollback()
        if own is None:
            raise HTTPException(503, "Private custody wallet unavailable")
        if internal:
            raise HTTPException(422, "Choose a destination outside the pilot custody wallets")
    status = await reserve_withdrawal(
        db, owner, body.withdrawal_id, body.amount_micro, body.destination
    )
    return {"id": body.withdrawal_id, "state": status}


@app.get("/api/pilot/withdrawals/{request_id}")
async def withdrawal_status(request_id: str, owner: routes.Owner, db: routes.DB):
    from sqlalchemy import select

    from db.pilot_book import withdrawals

    item = (
        (
            await db.execute(
                select(withdrawals).where(
                    withdrawals.c.id == request_id, withdrawals.c.account == paper.customer(owner)
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if not item:
        raise HTTPException(404, "Unknown withdrawal")
    result = {key: item[key] for key in ("id", "amount_micro", "destination", "state", "reference")}
    if result["reference"] is None:
        result["reference"] = await db.scalar(
            select(payouts.c.signature).where(payouts.c.withdrawal_id == request_id)
        )
    return result


@app.post("/api/pilot/custody/withdrawal-results")
async def custody_payout_callback(body: AttestedWithdrawal, request: Request, db: routes.DB):
    # The verified custodian signature authorizes this callback after the user logs out.

    if request.app.state.custody_mode != "attested":
        raise HTTPException(404, "External payout callbacks disabled")
    status = await settle_withdrawal(
        db,
        body.receipt.model_dump(),
        body.signature_base64,
        request.app.state.custodian,
        request.app.state.pilot_scope,
    )
    return {"id": body.receipt.withdrawal_id, "state": status}


@app.get("/health")
async def health():
    return {"service": "private-pilot", "status": "ok"}


@app.get("/api/pilot/custody/wallet")
async def deposit_wallet(request: Request, owner: routes.Owner, db: routes.DB):
    if request.app.state.custody_mode != "privy":
        return {"provider": "attested"}
    row = (
        (await db.execute(select(wallets).where(wallets.c.account == paper.customer(owner))))
        .mappings()
        .one_or_none()
    )
    if not row:
        raise HTTPException(503, "Private custody wallet unavailable")
    return {
        "provider": "privy",
        "address": row.address,
        "mint": row.mint,
        "genesis": request.app.state.pilot_scope.split("/")[0],
    }


class DepositSignature(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    signature: Annotated[str, Field(min_length=64, max_length=88)]


@app.post("/api/pilot/custody/verify")
async def verify_customer_deposit(
    body: DepositSignature, request: Request, owner: routes.Owner, db: routes.DB
):
    if request.app.state.custody_mode != "privy":
        raise HTTPException(404, "Private Privy custody disabled")
    try:
        return await claim_deposit(
            db,
            request.app.state.custody_rpc,
            paper.customer(owner),
            body.signature,
            request.app.state.pilot_scope,
            request.app.state.capital_cap,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Custody RPC unavailable") from exc
