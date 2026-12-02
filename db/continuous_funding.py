"""Funding streams for new contracts, independent of the historical hourly series."""

from sqlalchemy import MetaData

from db.phoenix_state_v2 import funding

metadata = MetaData()
continuous_index = funding.to_metadata(metadata, name="phoenix_continuous_funding_index")
