"""Verify finalized deposit accounting against SPL parsed transactions."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from solders.keypair import Keypair

from engine.paper import PaperError
from exchange.privy_custody import received_amount
from exchange.vault import TOKEN_PROGRAM, get_ata


@pytest.fixture
def transfer():
    wallet, source, mint = (Keypair().pubkey() for _ in range(3))
    dest = str(get_ata(wallet, mint))
    origin = str(get_ata(source, mint))

    def balance(index, owner, amount):
        return dict(
            accountIndex=index,
            mint=str(mint),
            owner=str(owner),
            programId=str(TOKEN_PROGRAM),
            uiTokenAmount={"amount": str(amount), "decimals": 6},
        )

    move = dict(
        type="transferChecked",
        info=dict(
            source=origin,
            destination=dest,
            mint=str(mint),
            authority=str(source),
            tokenAmount={"amount": "1200000", "decimals": 6},
        ),
    )
    tx = dict(
        meta=dict(
            err=None,
            preTokenBalances=[balance(1, source, 1500000)],
            postTokenBalances=[balance(1, source, 300000), balance(2, wallet, 1200000)],
        ),
        transaction=dict(
            signatures=["sig"],
            message=dict(
                accountKeys=[
                    {"pubkey": str(source), "signer": True},
                    {"pubkey": origin, "signer": False},
                    {"pubkey": dest, "signer": False},
                ],
                instructions=[dict(programId=str(TOKEN_PROGRAM), parsed=move)],
            ),
        ),
    )
    return SimpleNamespace(tx=tx, source=str(source), wallet=str(wallet), mint=str(mint))


def test_deposit_requires_external_transfer_and_both_token_deltas(transfer):
    t = transfer
    assert received_amount(t.tx, "sig", t.wallet, t.mint, {t.wallet}) == 1200000
    for signature, wallet, mint, internal in [
        ("different", t.wallet, t.mint, set()),
        ("sig", t.source, t.mint, set()),
        ("sig", t.wallet, str(Keypair().pubkey()), set()),
        ("sig", t.wallet, t.mint, {t.source}),
    ]:
        with pytest.raises(PaperError, match="invalid_usdc_deposit"):
            received_amount(t.tx, signature, wallet, mint, internal)


@pytest.mark.parametrize(
    "invalid",
    [
        "failed",
        "other_program",
        "wrong_owner",
        "wrong_decimals",
        "missing_debit",
        "extra_transfer",
        "unsigned",
    ],
)
def test_invalid_or_unsettled_transfers_do_not_credit(transfer, invalid):
    t = transfer
    tx = deepcopy(t.tx)
    msg = tx["transaction"]["message"]
    balances = tx["meta"]["postTokenBalances"]
    if invalid == "failed":
        tx["meta"]["err"] = {"InstructionError": [0, "InsufficientFunds"]}
    elif invalid == "wrong_decimals":
        balances[1]["uiTokenAmount"]["decimals"] = 9
    elif invalid == "wrong_owner":
        balances[1]["owner"] = t.source
    elif invalid == "missing_debit":
        balances[0]["uiTokenAmount"]["amount"] = "1500000"
    elif invalid == "extra_transfer":
        msg["instructions"] *= 2
    elif invalid == "unsigned":
        msg["accountKeys"][0]["signer"] = False
    else:
        msg["instructions"][0]["programId"] = t.wallet
    with pytest.raises(PaperError, match="invalid_usdc_deposit"):
        received_amount(tx, "sig", t.wallet, t.mint, set())
    with pytest.raises(PaperError, match="deposit_not_finalized"):
        received_amount(None, "sig", t.wallet, t.mint, set())


def test_private_scope_rejects_other_clusters(monkeypatch):
    from exchange.devnet import DEVNET_GENESIS, pilot_scope

    for name, value in (("AUTHORITY", "operator"), ("PDA_INDEX", "0"), ("SUBACCOUNT_INDEX", "1")):
        monkeypatch.setenv("PHOENIX_PILOT_" + name, value)
    monkeypatch.delenv("PHOENIX_PILOT_GENESIS_HASH", raising=False)
    assert pilot_scope() == DEVNET_GENESIS + "/operator/0/1"
    monkeypatch.setenv("PHOENIX_PILOT_GENESIS_HASH", "different-cluster")
    with pytest.raises(RuntimeError, match="requires Solana devnet"):
        pilot_scope()


async def test_custody_refuses_rpc_on_another_cluster():
    import httpx

    from exchange.privy_custody import CustodyRPC

    def mainnet(_):
        return httpx.Response(200, json={"result": "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mainnet)) as client:
        with pytest.raises(PaperError, match="custody_network_mismatch"):
            await CustodyRPC(client, "https://rpc.example").check_network()
