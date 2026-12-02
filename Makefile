.PHONY: dev test test-options demo lint

# install deps
install:
	uv sync --all-extras

# run API server
dev:
	PYTHONPATH=. uv run --python 3.11 python -m uvicorn api.phoenix_app:app --reload --host 0.0.0.0 --port 8080

# run tests
test:
	PYTHONPATH=. uv run --python 3.11 python -m pytest tests/ -v

# Execute the deployed program's instruction paths in a local Solana VM.
test-options:
	cargo build-sbf --manifest-path programs/aevra-options/Cargo.toml -- --locked
	PYTHONPATH=. uv run --python 3.11 --extra dev python -m pytest -q programs/aevra-options/tests

# run demo scenario (offline, shows pricing + strategies)
demo:
	PYTHONPATH=. uv run --python 3.11 python -m scripts.demo_scenario

# lint
lint:
	uv run --python 3.11 ruff check .
	uv run --python 3.11 --all-extras python -m mypy core/ --ignore-missing-imports

# format
fmt:
	uv run --python 3.11 ruff format .
