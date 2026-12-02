"""Aevra release entry point for SOL options on Phoenix."""
from api.main import create_app

app = create_app(phoenix_only=True)
