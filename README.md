# Aevra

**Options without expiry on Solana.** Buy a call or put at a fixed strike, review the premium and estimated funding, and close it from your wallet.

[Open the trading desk](https://app.aevra.fun/) · [Get devnet tokens](https://app.aevra.fun/faucet) · [Inspect a settled trade](#a-settled-sol-put) · [Run locally](#local-development)

[![Aevra trading desk showing the SOL price chart, order ticket and payoff preview](.github/assets/aevra-trading-desk.png)](https://app.aevra.fun/)

A put that expires on Friday cannot protect a SOL holder against a drop on Monday. An Aevra put keeps its strike across the weekend. The buyer pays a premium to open the position, accrues funding while holding it, and chooses when to close. A call works the same way for a trader seeking upside.

**Network and markets.** Phoenix Perps supplies market data from Solana mainnet. Aevra prices the options and settles wallet-signed trades on **Solana devnet** using test assets. The funded pilot covers **SOL, BTC, ETH, gold and NVIDIA**. Each market has its own call and put pools. [Deployment manifest](programs/aevra-options/devnet.json)

## Try a SOL put

1. **Fund a devnet wallet.** Connect your Solana wallet to the desk. Get devnet SOL for transaction fees and account rent, then claim USDA, Aevra’s test dollar token, in the **Faucet** tab.
2. **Choose a strike.** Open **Trade → SOL → Strikes** and select a put. The chain shows indicative prices. **Review order** requests a firm premium from the maker for the quantity you selected.
3. **Sign the order.** Check the premium in USDA and approve the transaction in your wallet. The program opens the position and funds its escrow in the same transaction.
4. **Close the position.** In **Portfolio**, review the payout after funding and sign for the minimum you will accept. The program settles to your wallet. Follow the transaction signature to inspect the transfers.

A trade needs a recent price observation. If the desk shows **Settlement mark is stale**, opening and closing must wait for the publisher to refresh that series. New orders also require a maker quote and available collateral.

## How the contracts work

Each contract covers one unit of the underlying asset. The buyer’s premium and the maker’s contribution fund the entire reserve at entry. The type of collateral determines how the program can cover the payout.

| One SOL contract | Collateral reserved at entry | Settlement |
| --- | --- | --- |
| **Call** | One wrapped SOL | Pays in wrapped SOL. As SOL rises, the collateral rises in dollar value with it, covering uncapped dollar upside. |
| **Put** | The strike amount in USDA | Pays in USDA. A $66 put reserves 66 USDA, enough to cover its intrinsic value even if SOL falls to zero. |

Aevra’s publisher uses the Phoenix underlying price and volatility estimated from hourly candles to publish an option mark for each strike. Intrinsic value is the amount the option would pay at the current underlying price. The contract accrues funding on the portion of the option mark above that value. Accrual pauses when the observation becomes stale. While the mark is fresh, the program calculates each position’s payout as follows, with all amounts in the contract’s settlement token.

```text
gross payout = quantity × max(option mark, intrinsic value)
buyer payout = max(0, gross payout − funding accrued since entry)
```

The buyer’s payout is the amount returned on close. Profit or loss also accounts for the premium paid at entry. The program enforces a 60-second freshness window, an eight-position limit per pilot pool and an 85% ceiling on inventory utilization for new fills. [Contract mechanics](programs/aevra-options/DEVNET.md#sol-covered-call-and-cash-secured-put-pilot) · [Pool limits and acceptance tests](programs/aevra-options/qa/pilot-2026-12-05/REPORT.md)

### A settled SOL put

On December 4, 2026, a $66 SOL put closed on public devnet. Both transfers can be checked in the same transaction.

| Escrow before close | Paid to the buyer | Returned to the maker |
| ---: | ---: | ---: |
| 66.000000 USDA | 1.429183 USDA | 64.570817 USDA |

[View the SOL put on Solana Explorer](https://explorer.solana.com/tx/41sfPcV6yJmnF9tEy2ykNrTdbm2cXa9Js3VML5EbGcKF4H3sR2CXozYH9FA4xchJKrcU75z486esBRidAMTAr956?cluster=devnet) · [BTC and SOL call and put receipts](programs/aevra-options/DEVNET.md#public-devnet-verification-december-4-2026)

## Architecture

```mermaid
flowchart LR
    Phoenix["Phoenix Perps · mainnet"] --> Gateway["Rise market-data gateway"]
    Gateway --> Publisher["Aevra mark publisher"]
    Publisher -->|Signed observations| Program["Options program · devnet"]
    Desk["Trading desk"] -->|Request a quote| API["FastAPI"]
    API --> Maker["Private quote service"]
    Maker -->|Maker-signed order| API
    API -->|Order for review| Desk
    Desk --> Wallet["Trader's wallet"]
    Wallet -->|Signed open or close| Program
    Program -->|SPL token transfers| Escrow["Position escrow and wallet"]
```

| Component | Responsibility |
| --- | --- |
| [Trading desk](frontend/src/) | React interface for the chart, options chain, order review, portfolio and faucet. |
| [Phoenix gateway](services/phoenix-gateway/) | Reads Phoenix market data through the pinned Rise SDK. Exposes underlying prices and SOL order-book depth. |
| [API](api/phoenix_app.py) | Serves market and portfolio views, prepares wallet transactions and forwards quote requests to the private maker. |
| [Publisher](engine/publisher_service.py) and [maker](engine/rfq_service.py) | The publisher signs fresh observations for active markets. The maker prices requested trades against its inventory and signs firm quotes. |
| [Options program](programs/aevra-options/) | Rust program built with Pinocchio. Checks signatures, quote terms, price freshness and pool limits. Holds collateral in SPL token accounts and settles each close. |
| [Index and database](db/) | PostgreSQL stores finalized trade history, market calibration and the separate paper-trading ledger. |

The paper desk at `/app/paper` uses simulated balances and models hedge fills against visible Phoenix SOL order-book depth. The private hedge pilot has its own custody, permissions and venue requirements. [Paper desk and operator guide](services/phoenix-gateway/OPERATIONS.md)

## Local development

Use Python 3.11 or newer, [uv](https://docs.astral.sh/uv/), Bun 1.4.4 or newer, and a running PostgreSQL instance. From the repository root, install the locked dependencies.

```sh
uv sync --frozen --extra dev
bun install --frozen-lockfile
(cd frontend && bun install --frozen-lockfile)
(cd services/phoenix-gateway && bun install --frozen-lockfile)
```

Create a local development database. This example uses the current PostgreSQL user on port 5432. Adjust the connection string if your local server requires credentials.

```sh
createdb -h localhost -p 5432 aevra_dev
export DATABASE_URL='postgresql://localhost:5432/aevra_dev'
.venv/bin/alembic -c db/alembic/alembic.ini upgrade head
bun run dev
```

Open the [local desk](http://localhost:3000/app/devnet). The root command starts Vite on port 3000, FastAPI on 8080 and the Phoenix gateway on 8091. From a second terminal, check that the API can reach PostgreSQL and the gateway can reach Phoenix. The gateway’s SOL endpoint returns the Phoenix mark, oracle price and observation timestamp.

```sh
curl -fsS http://localhost:8080/health
curl -fsS http://localhost:8091/v1/markets/SOL
```

Fresh settlement marks and executable quotes require the publisher and funded maker services. Set a private `AEVRA_DEVNET_RPC` on the API and workers if you use a dedicated devnet RPC provider. The browser uses the public devnet RPC by default. [Worker configuration and deployment](programs/aevra-options/DEVNET.md#always-on-devnet-workers)

### Verification

```sh
.venv/bin/python -m pytest -q tests/test_capped_pricing.py tests/test_demand_publisher.py
(cd services/phoenix-gateway && bun test && bun run typecheck)
```

To include the gateway’s database-backed hedge tests, set `PHOENIX_PILOT_TEST_DATABASE_URL` to a **separate, migrated test database** before running `bun test`. For program-level checks, the acceptance report covers concurrent fills, stale observations, inventory limits and collateral conservation. [Acceptance report and reproduction commands](programs/aevra-options/qa/pilot-2026-12-05/REPORT.md#reproduce)
