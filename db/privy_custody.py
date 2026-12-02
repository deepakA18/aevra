"""Private pilot bindings and the durable, sign-before-broadcast payout journal."""

from sqlalchemy import Column, LargeBinary, MetaData, String, Table

from db.pilot_book import SCHEMA

metadata = MetaData(schema=SCHEMA)
wallets = Table(
    "privy_custody_wallet",
    metadata,
    Column("account", String, primary_key=True),
    Column("wallet_id", String, nullable=False, unique=True),
    Column("address", String, nullable=False, unique=True),
    Column("mint", String, nullable=False),
    Column("app_id", String, nullable=False),
)
payouts = Table(
    "privy_payout_transaction",
    metadata,
    Column("withdrawal_id", String, primary_key=True),
    Column("wire", LargeBinary, nullable=False),
    Column("signature", String, nullable=False, unique=True),
)

profile = Table(
    "custody_mode",
    metadata,
    Column("symbol", String, primary_key=True),
    Column("mode", String, nullable=False),
)
