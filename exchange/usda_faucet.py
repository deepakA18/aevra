"""Fixed devnet claim instructions for Aevra's existing six-decimal collateral mint."""

import struct

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM
from solders.system_program import (
    AllocateWithSeedParams,
    TransferParams,
    allocate_with_seed,
    transfer,
)
from spl.token._layouts import MINT_LAYOUT, MULTISIG_LAYOUT
from spl.token.constants import TOKEN_PROGRAM_ID
from spl.token.instructions import create_idempotent_associated_token_account as ensure_ata
from spl.token.instructions import get_associated_token_address as ata

SEED = "aevra-usda-v1"
RECEIPT_SIZE = 8


def faucet_signer(client):
    return Pubkey.find_program_address([b"usda-faucet", bytes(client.mint)], client.program)[0]


def quota_address(client):
    return Pubkey.find_program_address([b"faucet-quota", bytes(client.mint)], client.program)[0]


def configure(client, multisig, maker, payer, amount, daily_cap, *, legacy=False):
    return Instruction(
        client.program,
        struct.pack("<B3Q", 15, amount, daily_cap, int(legacy)),
        [
            AccountMeta(quota_address(client), False, True),
            AccountMeta(client.mint, False, False),
            AccountMeta(multisig, False, False),
            AccountMeta(maker, True, False),
            AccountMeta(payer, True, True),
            AccountMeta(SYSTEM, False, False),
        ],
    )


def receipt_address(client, wallet, *, legacy=True):
    return Pubkey.create_with_seed(
        wallet, SEED if legacy else bytes(client.mint)[:16].hex(), client.program
    )


def mint_authority(account, decimals=6):
    if (
        not account
        or account.owner != TOKEN_PROGRAM_ID
        or len(account.data) != MINT_LAYOUT.sizeof()
    ):
        raise ValueError("Invalid USDA mint")
    mint = MINT_LAYOUT.parse(account.data)
    if not mint.is_initialized or mint.decimals != decimals or mint.mint_authority_option != 1:
        raise ValueError("Invalid USDA mint authority")
    return Pubkey.from_bytes(mint.mint_authority)


def enabled(client, multisig):
    if (
        not multisig
        or multisig.owner != TOKEN_PROGRAM_ID
        or len(multisig.data) != MULTISIG_LAYOUT.sizeof()
    ):
        return False
    state = MULTISIG_LAYOUT.parse(multisig.data)
    return (
        state.is_initialized
        and state.m == 1
        and state.n == 2
        and bytes(faucet_signer(client)) in (state.signer1, state.signer2)
    )


def next_claim_at(client, account):
    if not account or (account.owner == SYSTEM and not account.data):
        return 0
    if account.owner != client.program or len(account.data) != RECEIPT_SIZE:
        raise ValueError("Invalid USDA claim receipt")
    return int.from_bytes(account.data, "little")


def claim_instructions(
    client, wallet, authority, receipt_account, rent, *, legacy=True, capped=True
):
    receipt = receipt_address(client, wallet, legacy=legacy)
    next_claim_at(client, receipt_account)
    ixs = []
    if not receipt_account or receipt_account.owner == SYSTEM:
        balance = receipt_account.lamports if receipt_account else 0
        if balance < rent:
            ixs.append(
                transfer(
                    TransferParams(from_pubkey=wallet, to_pubkey=receipt, lamports=rent - balance)
                )
            )
        ixs.append(
            allocate_with_seed(
                AllocateWithSeedParams(
                    address=receipt,
                    base=wallet,
                    seed=SEED if legacy else bytes(client.mint)[:16].hex(),
                    space=RECEIPT_SIZE,
                    owner=client.program,
                )
            )
        )
    ixs.append(ensure_ata(wallet, wallet, client.mint))
    ixs.append(
        Instruction(
            client.program,
            bytes([8]),
            [
                AccountMeta(wallet, True, False),
                AccountMeta(receipt, False, True),
                AccountMeta(client.mint, False, True),
                AccountMeta(ata(wallet, client.mint), False, True),
                AccountMeta(authority, False, False),
                AccountMeta(faucet_signer(client), False, False),
                AccountMeta(TOKEN_PROGRAM_ID, False, False),
                *([AccountMeta(quota_address(client), False, True)] if capped else []),
            ],
        )
    )
    return ixs
