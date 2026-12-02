"""Aevra's private ledger and signed transactions are scoped to Solana devnet."""

import os

DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"


def pilot_scope():
    prefix = "PHOENIX_PILOT_"
    if os.getenv(prefix + "GENESIS_HASH", DEVNET_GENESIS) != DEVNET_GENESIS:
        raise RuntimeError("Aevra requires Solana devnet")
    account = (os.environ[prefix + k] for k in ("AUTHORITY", "PDA_INDEX", "SUBACCOUNT_INDEX"))
    return "/".join((DEVNET_GENESIS, *account))
