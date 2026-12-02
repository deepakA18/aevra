"""Isolated private option ledger, sharing the contracts used by paper trading."""

from sqlalchemy import BigInteger, Boolean, Column, MetaData, Numeric, String, Table

from db.paper_schema_v1 import metadata as contract_metadata
from db.phoenix_state_v2 import basis, events, funding, rebalance, rebalance_fills

SCHEMA = "phoenix_pilot_book"
metadata = MetaData(schema=SCHEMA)
for table in (*contract_metadata.sorted_tables, basis, events, funding, rebalance, rebalance_fills):
    table.to_metadata(metadata, schema=SCHEMA)

book = Table(
    "book",
    metadata,
    Column("symbol", String, primary_key=True),
    Column("scope", String, nullable=False),
    Column("source_ms", BigInteger, nullable=False, server_default="0"),
    Column("target_sol", Numeric(24, 9), nullable=False, server_default="0"),
)
deposits = Table(
    "custody_deposit",
    metadata,
    Column("receipt_id", String, primary_key=True),
    Column("account", String, nullable=False),
    Column("amount_micro", BigInteger, nullable=False),
    Column("attestation", String, nullable=False),
)
plans = Table(
    "hedge_plan",
    metadata,
    Column("id", String, primary_key=True),
    Column("source_ms", BigInteger, nullable=False),
    Column("target_sol", Numeric(24, 9), nullable=False),
    Column("position_lots", String, nullable=False),
    Column("lot_nanos", BigInteger, nullable=False),
)
venue_state = Table(
    "venue_state",
    metadata,
    Column("scope", String, primary_key=True),
    Column("observed_ms", BigInteger, nullable=False),
    Column("slot", BigInteger, nullable=False),
    Column("position_nanos", BigInteger, nullable=False),
    Column("max_net_nanos", BigInteger, nullable=False),
    Column("collateral_micro", BigInteger, nullable=False),
    Column("healthy", Boolean, nullable=False),
)
withdrawals = Table(
    "withdrawal",
    metadata,
    Column("id", String, primary_key=True),
    Column("account", String, nullable=False),
    Column("amount_micro", BigInteger, nullable=False),
    Column("destination", String, nullable=False),
    Column("state", String, nullable=False),
    Column("reference", String, unique=True),
    Column("attestation", String),
)
