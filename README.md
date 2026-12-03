# Aevra

Aevra reads ten underlying prices and SOL order-book depth from **Phoenix Perps on mainnet**. Signed orders and token transfers are restricted to **Solana devnet**. The paper desk simulates fills using the mainnet book. The private option ledger currently lives in PostgreSQL. The funded devnet desk adjusts entry asks to the maker’s net option delta per underlying. The SOL pilot escrows one wrapped SOL per call and the strike in mock USDA per put. Legacy series escrow their contractual maximum in USDA. Running the separate perp hedge pilot requires a compatible venue and liquidity. The inherited trading terminal uses Pacifica. Its imported baseline is [Perennia at 086715a](https://github.com/deepakA18/perennia-local/commit/086715af25cbd3215f00f76d261b6c1ad824af5a).

## Trade on Solana devnet

Open `/app` or `/app/devnet` for the funded options desk. Trade and Portfolio share the connected wallet. It reads Phoenix references for ten underlyings. New SOL calls have uncapped dollar upside and settle in wrapped SOL. SOL puts settle in USDA. Liquidity providers can deposit and queue withdrawals at `/app/devnet/vaults`. Visit `/app/devnet/faucet` for devnet SOL and a 1,000 USDA claim per wallet every 24 hours. The maker must be running for fresh quotes. A browser SOL buy and close and forty trades across all twenty series finalized on public devnet. The standalone paper desk is at `/app/paper`. [Vercel and Railway setup, contract terms and public receipts](programs/aevra-options/DEVNET.md)

## Phoenix SOL snapshot

Run the gateway locally with Bun 1.4.4 or newer.

```sh
cd services/phoenix-gateway
bun install --frozen-lockfile
bun run typecheck
bun test
bun start
```

Read `GET http://127.0.0.1:8091/v1/markets/SOL` for the Phoenix SOL perp mark, oracle price, and venue timestamp in milliseconds. The gateway uses the Rise market-stats stream and shares a REST request after five seconds without a fresh update. Missing, invalid, future-dated, or older-than-60-second data produces HTTP 503. Public reads use the official Phoenix API without a wallet or devnet RPC. The private pilot reads executable depth from `/v1/devnet/markets/SOL/book`. Only that route requires `PHOENIX_DEVNET_API_URL` and a verified devnet RPC. The Rise program was absent on public devnet when checked on December 2, 2026. [Phoenix API](https://docs.phoenix.trade/api)

The internal gateway exposes `GET /health` with the source price timestamp and book slot. It returns HTTP 503 if either read fails.

### Phoenix options chain

With the gateway and FastAPI running, `GET /api/phoenix/markets/SOL/chain` returns indicative calls and puts at fixed strikes of 70, 75 and 80 USD per SOL. FastAPI resolves the gateway through `PHOENIX_GATEWAY_URL` (default `http://127.0.0.1:8091`). The option model uses the Phoenix oracle price and the baseline SOL volatility surface. The response includes the separate Phoenix perpetual mark, venue timestamp and volatility source. HTTP 503 means a usable snapshot is unavailable.

### Devnet everlasting option design

Phoenix Perps supplies the SOL oracle reference, perpetual mark and order book on mainnet. The SOL oracle reference supplies the underlying price for Aevra's payoffs. Aevra derives indicative option prices using a volatility assumption. Phoenix does not quote these option series. Mainnet depth supports paper hedge simulation. A private hedge requires executable liquidity on its own network.

For a fixed-strike put covering one SOL, intrinsic payoff is `max(strike − SOL price, 0)`. Under Paradigm’s design, each full funding period exchanges the option mark less that payoff. With 24 equal hourly fixings per daily period, each fixing exchanges one twenty-fourth of the contemporaneous difference. A negative difference pays the long. The paper values the contract using a rolling basket of expiring options whose weights depend on the funding schedule. Quotes crossing a discrete fixing must account for who earns or owes the payment. The current v3 contract instead accrues model-derived hourly carry from theta. Adopting the paper’s schedule would require a new contract version and pricing tests. Existing lots retain their original terms. [Paradigm, Everlasting Options](https://www.paradigm.xyz/writing/everlasting-options)

Aevra’s Pinocchio program is deployed on Solana devnet. It executes whole contracts against funded quotes. New SOL series use the LP pools. Legacy positions each have a separate USDA escrow. The first published legacy call ceiling touch fixes the gross payout and anyone can submit settlement to the buyer. The program trusts the vault’s designated publisher for spot and the bounded option mark. The public devnet acceptance run uses signed synthetic observations. The devnet browser desk prepares wallet transactions for this program. The paper and private pilot screens use their own PostgreSQL ledgers. [Program, settlement terms and verification](programs/aevra-options/README.md)

### Trade a paper SOL option

Use the existing PostgreSQL and Privy setup, install dependencies in the root, frontend and gateway, then run `bun run dev` from the root. Open **Launch app** or go to `/app/paper`. The release entry point is `api.phoenix_app:app`. For deployments with `DB_AUTO_CREATE=false`, apply `DATABASE_URL=… .venv/bin/alembic -c db/alembic/alembic.ini upgrade head` before starting FastAPI.

1. Sign in and request a buy quote. Each authenticated paper account starts with 10,000 simulated USDC. The shared operator starts with 1,000,000 simulated USDC.
2. Review and confirm the ticket. Each contract covers one SOL. The ticket fixes the bid, ask, size and pricing inputs for up to 15 seconds. Retrying the same ticket returns its original receipt even after expiry.
3. Check the portfolio for entry premium and accrued funding. New lots accrue the cost of continuously maintaining the quoted portfolio of Black–Scholes tenors. Under the quoted volatility and interest rate, hourly carry in USDC per contract equals the negative of the portfolio’s hourly calendar theta. This rate uses the same pricing inputs and Greeks as the option mark. The index prorates the latest observed rate until the next observation, including through feed outages. Earlier indexed lots retain their half mark-minus-intrinsic hourly rate on a separate index. The oldest lots retain their fixed entry rate. Selling part or all of the lot settles the funding on the closed quantity. Realized P&L equals proceeds less its entry premium and funding.
4. The operator worker simulates hedges at visible Phoenix bid or ask levels. A transaction records fills and the consumed book slot together. Unfilled size carries forward to a newer snapshot. Slippage measures cost against the best price on the same side. The risk view reprices open option deltas and subtracts filled SOL. Trades create initial hedge intents. The worker also reprices aggregate exposure and journals additional fills for delta drift. The simulator uses fractional SOL and excludes venue fees, on-chain perp margin and queue position. New buys check delta against visible depth within 50 basis points and estimated operator short-option margin against its simulated cash.

The authenticated API accepts `POST /api/paper/quotes` with `action`, `kind`, `strike` and integer `quantity`. A close also requires the purchase's `position_id`. Execute the returned ticket with `POST /api/paper/quotes/{id}/execute`. Read balances and fills from `GET /api/paper/portfolio`, and marked operator exposure from `GET /api/paper/risk`. Cash fields ending in `_micro` represent millionths of a paper USDC. PostgreSQL stores each cash transfer with a debit and matching credit.

The gateway shares one Phoenix SOL order-book subscription across hedge reads. During startup or after five seconds without a fresh venue update, concurrent reads share a REST snapshot request. A successful trade commit wakes the local hedge worker. Each worker also scans PostgreSQL at startup and every five seconds while idle to recover pending and partial fills.

To run the retry, restart, partial-fill and settlement tests, set `PHOENIX_PAPER_TEST_DATABASE_URL` to a test PostgreSQL URL using the `postgresql+asyncpg` driver, then run `.venv/bin/python -m pytest tests/test_phoenix_paper.py`. The tests create and remove their own schema.

### Account and risk views

- `/app/paper/portfolio` shows cash, lots at indicative bids, signed ledger transfers and trade history. It includes funding accrued on the remaining contracts.
- `/app/paper/analysis` compares hypothetical option legs, the bid/ask crossing cost, delta and projected funding at current rates.
- `GET /api/paper/ledger` pages signed customer cash movements using `before`. `GET /api/paper/events` resumes after a durable event ID. Trade and fill notifications are committed with the underlying changes. Both endpoints use the verified Privy identity.

Customers hold simulated options and USDC on the PostgreSQL ledger. Signing in proves account identity. Paper trading never transfers wallet SOL or deposits USDC into a Phoenix account. The inherited Pacifica deposit, withdrawal, wallet-registration and order routes are excluded from the Aevra release API.

### Operator hedge pilot

The operator pilot runs as a separate process. It can follow aggregate delta from the private option ledger or process an explicitly queued SOL hedge. The public desk uses simulated balances. The private pilot trades against deposited cash. Phoenix holds the operator's devnet perp collateral in a separately provisioned trader subaccount. The pilot can place a price-limited, full-size immediate-or-cancel order and read account state. Funding the account, moving customer assets, and custody withdrawals are separate operations.

The pilot starts only with explicit configuration. Use the same `PHOENIX_DEVNET_API_URL` as the private execution-depth route. Prefix each setting in the table with `PHOENIX_PILOT_`. Use a migrated PostgreSQL database for the journal. All replicas managing the same subaccount must share that journal. Reserve the subaccount for this writer.

| Setting | Value |
| --- | --- |
| `ENABLED` | `true` activates the operator process |
| `RPC_URL`, `GENESIS_HASH` | Devnet RPC URL. The optional genesis setting must equal `EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG`. |
| `AUTHORITY`, `PDA_INDEX`, `SUBACCOUNT_INDEX` | Provisioned Phoenix owner and selected account indexes |
| `SIGNER`, `SIGNER_SOCKET` | Public key of the position authority and absolute path to its sign-only Unix socket |
| `DATABASE_URL` | Operator journal connection, using a PostgreSQL URL supported by Bun |
| `MAX_ORDER_SOL` | Defaults to 0.25 SOL in any single hedge |
| `MAX_NET_SOL` | Defaults to 1 SOL absolute net after a fill |
| `MAX_COLLATERAL_USDC` | Defaults to 160 USDC held in the dedicated Phoenix subaccount |
| `SLIPPAGE_BPS` | Defaults to 10 basis points from the observed SOL oracle. Use the same value in the private API. |

The December 1, 2026 calibration used eight distinct Phoenix book slots between 18:19:00 and 18:19:17 UTC. The oracle ranged from $73.17 to $73.19, the quoted spread was about 1.37 bps, and the greatest adverse distance from the oracle to either best quote was 8.20 bps. Across these snapshots, the thinner side still showed at least 505.85 SOL within 10 bps of the oracle. The 0.25 SOL order is 25 venue lots and less than 0.05% of that minimum. The 10 bps limit leaves roughly one $0.01 tick beyond the largest sampled deviation. The market listed a 3.5 bps base taker fee, separate from the price limit. Short-lived displayed liquidity cannot guarantee a fill. [SOL market settings](https://perp-api.phoenix.trade/v1/view/exchange/market/SOL) · [Phoenix order book](https://perp-api.phoenix.trade/v1/view/orderbook/SOL) · [Oracle and mark](https://perp-api.phoenix.trade/v1/market/SOL/stats/latest)

One SOL matches a single option contract’s maximum absolute delta. In 2,161 consecutive closed hourly SOL candles ending December 1 at 18:00 UTC, the highest trade was $125.01 and the largest within-hour high-to-low ratio was 1.0616. A 25% allowance above that observed high gives $156.26, rounded up to a 160 USDC Phoenix cap. Risk-increasing hedge orders must also fit within effective collateral at approximately one-times notional. The separate 250 USDC custody cap is an operator loss-budget choice. An illustrative allocation is 200 USDC operator capital and 50 USDC customer deposits. The cap limits deposited backing, while the operator also bears option settlement and unpaid funding. Explicit environment settings override these defaults. [Phoenix hourly SOL candles](https://perp-api.phoenix.trade/v1/candles/SOL?timeframe=1h&limit=2161)

The gateway simulates one Phoenix SOL market order against the configured cluster before requesting its signature. The signer accepts `POST /sign-phoenix-order` over the Unix socket, with `scope`, order `id`, `side`, `quantity`, signer public key and `message_base64`. It returns a detached Ed25519 `signature_base64`. Provision a signer that authorizes only the approved venue program, instruction, trader account, size and fee payer, and never broadcasts. Private keys stay with that service.

From `services/phoenix-gateway`, `bun run pilot risk` reads venue margin and positions. `bun run pilot queue UUID buy|sell SOL` records an operator instruction. `bun run pilot work` reconciles outstanding instructions, and `bun run pilot status UUID` returns the recorded signature and fills. An unsigned queued instruction can be cancelled with `bun run pilot cancel UUID`.

The worker commits signed bytes before broadcast. Retries submit identical bytes. Success requires both Solana finality and matching indexed taker fills for the selected trader, signature, slot and size. An ambiguous or expired signature reserves the account until authoritative evidence arrives. Replacing the UUID while an outcome is unknown cannot create a second order.

### Private option book

The public paper desk runs at `api.phoenix_app:app`. A separately deployed `api.pilot_app:app` serves approved Privy users at `/api/pilot`. Its PostgreSQL schema is `phoenix_pilot_book`. Customer and operator cash both start at zero. A verified, finalized USDC deposit credits the named account. Option sales transfer premiums to the operator, which pays close proceeds from its ledger balance. Each customer has a dedicated Privy server wallet for deposits. A separate operator-funded Privy wallet supplies withdrawal liquidity. The operator separately supplies Phoenix perp collateral. The paper ledger cannot produce a pilot hedge target.

Apply Alembic through revision `20261201_0007` before starting the private processes. The API and gateway must point to the same database. Give the public application a database role without access to the private schema or order journal. Use the same genesis, authority, PDA and subaccount configuration for both private processes. The book binds to that account on first startup. Configure the private API with the following settings in addition to the existing Privy verification keys and `PHOENIX_GATEWAY_URL`.

| Setting | Meaning |
| --- | --- |
| `PHOENIX_PILOT_BOOK_ENABLED` | Set to `true` to start the private API |
| `PHOENIX_PILOT_BOOK_DATABASE_URL` | SQLAlchemy PostgreSQL connection for the private book |
| `PHOENIX_PILOT_USERS` | Comma-separated verified Privy subject IDs admitted to this pilot |
| `PHOENIX_PILOT_BOOK_CAP_MICRO` | Defaults to 250,000,000 micro-USDC (250 USDC outstanding across the operator and customers) |
| `PHOENIX_PILOT_CUSTODY` | Set to `privy` for the Privy deployment. The attestation fixture uses `attested`. The ledger binds to its first custody mode. |

Run `bun run pilot follow-book` with the pilot settings above to continuously size hedges from aggregate marked option delta and the observed SOL position. `bun run pilot sync-book` samples venue risk and queues at most one order. Both round toward zero in Phoenix base lots and apply the order and net limits. A superseded queued target is cancelled before signing. A confirmed fill must be reflected in a subsequent trader snapshot before the worker sizes another order. New buys require a recent healthy venue observation, customer cash, operator margin, executable depth and room within the maximum directional SOL exposure of the outstanding contracts. The worker reprices the book after a close and reduces its hedge accordingly.

Build the private frontend with `VITE_PHOENIX_PILOT=true` and the pilot Privy app ID. Serve the private API under the same origin at `/api/pilot`. Under `/app/pilot`, use the ticket, `analysis` and `portfolio` screens. Strategy analysis prices hypothetical legs. The portfolio accepts a withdrawal reservation and shows its custodian status.

#### Privy deposits and operator payouts

The API uses the configured Solana RPC and its expected genesis hash to verify deposits. Run the separate custody worker with `python -m engine.privy_payouts run`. It creates one Solana server wallet per allowlisted Privy subject and binds each address in PostgreSQL. The operator supplies a separate payout wallet and keeps it funded with USDC for withdrawals and SOL for fees and recipient token accounts. Customer deposit balances stay at their receiving addresses. The worker does not sweep them. The operator must maintain payout liquidity independently of option-book equity.

The worker uses the following settings in addition to the private book configuration.

| Setting | Value |
| --- | --- |
| `PHOENIX_PILOT_USDC_MINT` | Accepted six-decimal test USDC mint on devnet |
| `PHOENIX_PILOT_PAYOUT_WALLET_ID` | Dedicated operator payout wallet in the private Privy app |
| `PHOENIX_PILOT_CUSTODY_OWNER_ID` | Server-controlled Privy owner quorum for custody wallets |
| `PHOENIX_PILOT_PAYOUT_AUTH_KEYS` | Secret JSON array of base64 DER authorization keys for Privy transaction signing |
| `PRIVY_APP_ID`, `PRIVY_APP_SECRET` | Private app credentials supplied to the worker |

The portfolio displays the customer’s deposit address, accepted mint, and network. After sending USDC, the customer submits the transaction signature. The API verifies one external SPL transfer and matches source and destination balance changes at finalized commitment. Replaying a deposit signature credits it once. To credit operator capital transferred from an external wallet to the payout wallet, use `python -m engine.privy_payouts credit-operator SIGNATURE`. Confirm the accepted USDC mint against the issuer’s list when provisioning. [Circle USDC addresses](https://developers.circle.com/stablecoins/usdc-contract-addresses)

Payouts use the reserved amount and destination, embed the withdrawal UUID in the transaction and simulate before requesting a Privy signature. The worker verifies the signed message, commits its bytes, then broadcasts. An RPC timeout leaves the reservation in place. Only a finalized successful transaction settles it. A finalized execution error returns the reservation to the customer. An expired signature without a conclusive history entry stays reserved for reconciliation. The API process requires neither the Privy app secret nor the payout authorization keys. [Privy wallet authorization](https://docs.privy.io/security/wallet-infrastructure/policy-and-controls)

#### Attestation fixture

In attested mode, `PHOENIX_PILOT_CUSTODIAN_PUBLIC_KEY` holds the base64 raw Ed25519 verification key. The service accepts an envelope containing `receipt` and `signature_base64`. The custodian signs the UTF-8 bytes of the receipt encoded as compact JSON with sorted keys and ASCII escapes. Use whole integer micro-USDC. The scope is `genesis/authority/PDA_index/subaccount_index`.

- Submit a finalized deposit to `POST /api/pilot/custody/deposits`. The receipt fields are `type=settled_deposit`, `asset=USDC`, `scope`, a unique `receipt_id`, `amount_micro`, and `account` (`operator` or `customer/<Privy subject>`). The custodian verifies the actual mint, amount, network and beneficiary before attesting. Replaying a receipt credits it once.
- An authenticated customer reserves cash with `POST /api/pilot/withdrawals` using a `withdrawal_id` UUID, `destination`, and `amount_micro`. A provider adapter reads the reserved rows in `phoenix_pilot_book.withdrawal`, pays the registered destination using the withdrawal ID as its idempotency key, and reconciles ambiguous transfers before issuing a final result.
- The custodian sends `POST /api/pilot/custody/withdrawal-results` with `type=withdrawal_result`, `asset=USDC`, `scope`, `account`, the original request fields, `outcome` (`paid` or definitively `failed`) and a unique transfer `reference`. Paid receipts settle reserved cash. Definitive failure releases it back to the account. Customers can read their result with `GET /api/pilot/withdrawals/{id}`.

When accrued funding exceeds cash, the portfolio reports the shortfall and the ledger restricts purchases and withdrawals. A close can settle using the lot’s proceeds and available cash. On a fresh SOL mark, if cash and the bid value of all remaining options together are exhausted by funding, the worker closes every remaining lot in one transaction. The operator absorbs unpaid funding beyond those proceeds and cash. A manual close of the final lot applies the same limit. Each close records its bid, the net funding charged and a separate double-entry credit for any funding the operator absorbed. The hedge target updates with the close. Customer losses are limited to the funded balance.

The private pilot is scoped to devnet test USDC, devnet SOL and a dedicated devnet Phoenix subaccount.

### Reproduce the execution checks

1. Apply the Alembic migrations to a **test** PostgreSQL database. Set `PHOENIX_PAPER_TEST_DATABASE_URL` for pytest (asyncpg URL) and `PHOENIX_PILOT_TEST_DATABASE_URL` for Bun (PostgreSQL URL).
2. Run `.venv/bin/python -m pytest tests/test_phoenix_chain.py tests/test_phoenix_paper.py` from the root. For new lots, a numerical test integrates discounted future sale proceeds less funding over fractional holding periods under a fixed implied volatility. The older hourly-fixing contract has its own continuation-value check. The suite also verifies balanced transfers, funding-index replay, depth limits, partial fills, and owner-scoped history.
3. Run `bun test` and `bun run typecheck` from the gateway directory. The journal regression recreates a database client after a lost RPC reply.
4. With the Solana test validator installed, run the command below from the root. Supply Phoenix Eternal and Ember SBF binaries matching the installed SDK fixture. Public executables can be read with `solana program dump` using the program addresses in Rise's `test-fixtures/default-localnet.json`. Use a disposable PostgreSQL instance whose test role can create databases. The script creates and removes an isolated database and validator, emulates the devnet genesis response on loopback, supplies a fixture signer and custodian, and buys and closes an option. It verifies a capped 0.25 SOL opening hedge, delayed indexing and the matching closing hedge. The stock local book is about 33 bps from its oracle on each side. The harness checks that the 10 bps pilot band rejects this book, then uses an explicit fixture-only 80 bps band for the execution demonstration. [Phoenix local integration testing](https://docs.phoenix.trade/sdk/litesvm-testing)

```sh
.venv/bin/python scripts/verify_phoenix_pilot.py \
  --privy-custody \
  --phoenix-program /path/to/phoenix-eternal.so \
  --ember-program /path/to/ember.so
```

## Imported Perennia application

**Institutional-grade everlasting options infrastructure built on Pacifica.**

Perennia is a full-stack perpetual options system that offers call and put exposure without expiry. The protocol continuously prices options using the Paradigm everlasting framework, manages inventory risk through automated delta hedging on Pacifica perpetual futures, and performs hourly funding settlement to anchor mark prices to intrinsic payoff.

Designed as production-grade infrastructure with explicit risk controls, wallet delegation, and exchange-native execution primitives.

## Executive Summary

- **Product:** non-expiring (everlasting) options venue with strategy support.
- **Venue integration:** Pacifica powers market data, account surfaces, and perp hedging execution.
- **Risk design:** SPAN-like margin, 5-second hedge/risk loops, hourly funding settlement.
- **Wallet architecture:** Privy-backed master/agent model for delegated execution without exposing user master keys.

---

## How It Works

### Everlasting Option Pricing

An everlasting option is a geometric series over Black-Scholes prices at fractional time horizons:

$$V = \sum_{n=1}^{N} \left(\frac{1}{2}\right)^{n} \cdot V_{\text{BS}}\!\left(S,\, K,\, \sigma,\, r,\, T = n \cdot f\right)$$

where $f = \tfrac{1}{8760}$ (one-hour funding period) and $N = 50$ terms. The weight at $n = 50$ is $\approx 8.9 \times 10^{-16}$.

### Greeks

Greeks are weighted sums of their Black-Scholes equivalents at each tenor:

$$\Delta = \sum_{n=1}^{N} \left(\tfrac{1}{2}\right)^{n} \Delta_{\text{BS}}(T\!=\!nf) \qquad \Gamma = \sum_{n=1}^{N} \left(\tfrac{1}{2}\right)^{n} \Gamma_{\text{BS}}(T\!=\!nf)$$

Each valuation uses the same set of tenors. Gamma changes as inputs such as spot or volatility change.

### Hourly Funding

Every hour, the protocol settles a funding payment that ties the perpetual mark price back to its intrinsic payoff:

$$\text{funding} = \frac{\overline{\text{mark}} - \text{payoff}(S)}{24} \quad \text{per hour}$$

$$\text{payoff}_{\text{call}} = \max(S - K,\; 0) \qquad \text{payoff}_{\text{put}} = \max(K - S,\; 0)$$

In the imported Perennia engine, a positive rate transfers cash from longs to shorts. The absolute hourly cap per contract is the strike multiplied by `MAX_FUNDING_RATE_BPS_PER_HOUR / 10000`. Aevra paper lots use the indexed funding model described above.

### Vol Surface

The implied vol surface is oracle-free, built from real trading activity on Pacifica:

$$\sigma(K) = \underbrace{\sigma_{\text{base}}}_{\text{30-min EWMA}} + \underbrace{\alpha_s \cdot r_f \cdot \ln\!\tfrac{K}{S}}_{\text{skew}} + \underbrace{\alpha_m \cdot \ln^2\!\tfrac{K}{S} \cdot \left(1 + \rho \cdot \ln\!\tfrac{K}{S}\right)}_{\text{OI smile}}$$

### Margin

SPAN-style: 12 scenarios across spot shocks $\lbrace -20\%,\, -10\%,\, +10\%,\, +20\% \rbrace$ × vol shocks $\lbrace 0.8\sigma,\, 1.0\sigma,\, 1.2\sigma \rbrace$. Required margin = worst-case scenario PnL. Defined-risk spreads use `max_loss` instead of the naked scenario result.

### Gamma Scalping Break-Even

$$\text{break-even:} \quad \sigma_{\text{realized}} = \sigma_{\text{implied}}$$

$$\text{gamma PnL/hr} = \tfrac{1}{2} \cdot \Gamma \cdot \sigma_r^2 \cdot S^2 \cdot \Delta t \qquad \text{funding cost/hr} = \frac{\overline{\text{mark}} - \text{payoff}}{24}$$

---

## Architecture

```mermaid
flowchart LR
    USER(["User"])

    subgraph FE["Frontend — React + TypeScript"]
        FN["Options Chain  ·  Orders  ·  Strategy Builder\nuseAuth  ·  useWebSocket  ·  useOptions"]
    end

    subgraph API["API — FastAPI"]
        AP["REST /api/*  ·  WebSocket /ws\nJWT auth  ·  Rate limiter"]
    end

    subgraph ENG["Engine — Python Async"]
        EN["QuoteEngine  ·  HedgeEngine ×5s\nFundingEngine ×1h  ·  RiskEngine  ·  OptionsBook"]
    end

    subgraph MATH["Core Math"]
        MA["Everlasting Options  ·  Black-Scholes Δ Γ Θ V\nVol Surface EWMA  ·  SPAN Margin"]
    end

    subgraph EXCH["Exchange Adapter"]
        EX["Ed25519 Signer  ·  REST Client \nMarket WS Feed"]
    end

    PG[("PostgreSQL")]
    RD[("Redis")]
    PRIVY(["Privy"])
    PAC(["Pacifica DEX\nPerp Futures · Spot Feed"])
    SOL(["Solana RPC"])

    USER  -->                               FE
    FE   <-->|"REST + WS"                  | API
    API   -->|"verify JWT"                 | PRIVY
    API   -->                               ENG
    ENG   -->                               MATH
    ENG   -->                               EXCH
    ENG   -->                               PG
    ENG   -->                               RD
    EXCH  -->|"delta-hedge perp orders"    | PAC
    PAC   -->|"spot prices "               | EXCH
    PRIVY -->|"agent wallet key"           | EXCH
    FE    -->|"USDC deposit"              | SOL

    classDef fe   fill:#1e3a5f,stroke:#4a9eff,color:#d0e8ff
    classDef api  fill:#1a3a1a,stroke:#4caf50,color:#d0f0d0
    classDef eng  fill:#3a2a10,stroke:#ff9800,color:#fde8c0
    classDef math fill:#2a1a3a,stroke:#9c27b0,color:#ead0f0
    classDef exc  fill:#0d2a30,stroke:#00bcd4,color:#c0eef5
    classDef db   fill:#2a1a1a,stroke:#ef5350,color:#f5d0d0
    classDef ext  fill:#222236,stroke:#90a4ae,color:#dde4ee

    class FE,FN fe
    class API,AP api
    class ENG,EN eng
    class MATH,MA math
    class EXCH,EX exc
    class PG,RD db
    class PRIVY,PAC,SOL ext
```

### Repository Layout

```
core/        Pure math — BS pricing, everlasting series, vol surface, margin, strategies
exchange/    Pacifica adapter — Ed25519 signer, REST client, WebSocket feed, builder code
engine/      Protocol brain — quote, hedge, funding, risk engines + options book
api/         FastAPI backend — REST routes, WebSocket streaming, auth, rate limiting
frontend/    React + TypeScript — options chain, greeks, payoff charts, strategy builder
db/          SQLAlchemy 2.0 models + Alembic migrations
scripts/     Testnet seeding, demo scenarios
tests/       Pytest suite — BS validation, everlasting convergence, strategy payoffs
docs/        Architecture, protocol deep dive, skill references
```

### Dependency Rule

```
core/     →  (nothing)
exchange/ →  (nothing)
db/       →  (nothing)
engine/   →  core/  +  db/
api/      →  engine/  +  db/  +  exchange/
frontend/ →  api/  (HTTP + WS only)
```

Circular imports are forbidden. `engine/` never imports from `api/`. `core/` has no side effects.

---

## Rust math kernel (optional)

Perennia ships a Rust kernel (`perennia_math`) that implements Black-Scholes,
everlasting pricing, SPAN margin, and liquidation calculations. It's a drop-in
replacement for `core/black_scholes.py`, `core/everlasting.py`, `core/margin.py`
gated by an env var.

**Build:**

    maturin develop --release -m perennia_math/Cargo.toml

**Enable:**

    PERENNIA_USE_RUST_MATH=1 uvicorn api.main:app

**Verify:**

    curl http://localhost:8000/health | jq .kernel    # → "rust"

See [docs/rust-kernel-rollout.md](docs/rust-kernel-rollout.md) for the
staged rollout procedure.

---

## Pacifica Integration (Detailed)

Pacifica is deeply embedded in Perennia’s runtime and is not treated as a thin order-routing plugin.

### 1) Market Data (Pacifica WS + REST)

- Perennia subscribes to Pacifica market channels (`trades.*`, `prices`) for near-real-time spot updates.
- Data is normalized into internal spot state and consumed by Quote, Hedge, Funding, and Risk engines.
- When its stale-price watcher detects an overdue exchange price, Perennia arms the stale-data halt. Fresh updates let the halt clear after its cooldown.

### 2) Execution Plane (Perp Hedges)

- The options book’s net delta is hedged on Pacifica perpetuals every ~5 seconds.
- Hedge size is thresholded by static + USD notional constraints and tightened dynamically under high gamma.
- Orders are submitted through the Pacifica client with fill verification and persisted hedge audit records.

### 3) Signing and Canonical Payload Compliance

- Perennia implements Pacifica’s canonical signing flow: recursive key sorting, compact JSON encoding, Ed25519 signing, base58 signature transport.
- Payload fields are flattened exactly as expected by Pacifica API endpoints.
- Both direct mode (protocol signer) and delegated mode (agent wallet signing for master account) are supported.

### 4) Delegated Wallet Model (Master + Agent)

- `account` identifies the user/master settlement account on Pacifica.
- `agent_wallet` identifies the delegated signer used for execution.
- This enables server-side automation (hedging, operational actions) while keeping master-key custody with the user.

### 5) Builder Code Lifecycle

- Builder code is injected into trading payloads for attribution and fee semantics.
- On startup, Perennia attempts protocol-level builder approval and fee-recipient registration (non-fatal if unavailable).
- User-level builder flows are also supported via Privy-backed delegated signing paths.

### 6) Account, Position, and Drift Reconciliation

- Perennia reads Pacifica account and position surfaces to reconcile local hedge state against venue truth.
- This protects against state drift after partial fills, transient network failures, or restart boundaries.

### 7) Collateral + Wallet Coupling

- Perennia’s collateral routes (deposit/verify/withdraw) are Solana-native, but operationally tied to the same wallet mappings used for Pacifica execution.
- Deposit and withdrawal paths preserve a clear separation between user-owned master identity and delegated operational wallet.

### 8) Reliability Controls Around Pacifica Dependency

- Retry logic on transient REST failures.
- Wrapped response compatibility handling (`{ success, data }` vs direct payloads).
- Graceful degradation for optional startup operations.
- Continuous loop isolation so one failed action does not halt the full protocol runtime.

---

## Runtime Loops

| Loop | Cadence | Responsibility |
|------|---------|----------------|
| **HedgeEngine** | 5 s | Aggregate net delta across all open positions → submit perp order to Pacifica if `\|deficit\|` exceeds dynamic threshold |
| **RiskEngine** | 5 s | Reprice all positions, record mark samples, check margin ratios, trigger close-only or liquidation |
| **OrderEngine** | 5 s | Evaluate resting limit / stop / stop-limit orders; fill from QuoteEngine on trigger |
| **FundingEngine** | 1 h | Compute mark TWAP over the past hour, calculate funding rate, debit longs / credit shorts, record `FundingEvent` |

---

## API Reference

### Options Orders

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/option/order` | Submit a new options order |
| `GET` | `/api/option/orders` | List open orders for the authenticated user |
| `DELETE` | `/api/option/order/{id}` | Cancel a resting order |

**Request body — `POST /api/option/order`**

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `user` | string | Yes | Solana wallet address |
| `asset` | string | Yes | `BTC` · `ETH` · `SOL` · `HYPE` |
| `strike` | number | Yes | Strike price in USD |
| `option_type` | string | Yes | `call` or `put` |
| `is_long` | boolean | Yes | `true` = buy, `false` = sell |
| `size` | number | Yes | Contract size |
| `order_type` | string | Yes | `market` · `limit` · `stop` · `stop_limit` |
| `duration` | string | Yes | `EV` · `1D` · `7D` · `30D` |
| `limit_price` | number | Conditional | Required for `limit` and `stop_limit` |
| `stop_price` | number | Conditional | Required for `stop` and `stop_limit` |

**Error envelope**

```json
{
  "code": "invalid_request | stale_market_data | trading_halted | insufficient_margin | ...",
  "message": "Human-readable description"
}
```

### Other Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/positions` | Open positions for the authenticated user |
| `DELETE` | `/api/position/{id}` | Close a position at market |
| `GET` | `/api/funding/rates` | Current funding rates + time to next settlement |
| `GET` | `/api/funding/history` | Historical funding events for a position |
| `GET` | `/api/market/chain` | Full options chain with quotes, greeks, and margin |
| `GET` | `/api/market/spot` | Current spot prices for all supported assets |
| `POST` | `/api/strategies/analyze` | Multi-leg payoff analysis (greeks, max loss, breakevens) |
| `GET/POST` | `/api/collateral` | Collateral balance, deposit, withdraw |
| `GET` | `/health` | Liveness probe |
| `GET` | `/ready` | Readiness probe — checks Postgres, Redis, pricing |

**WebSocket — `ws://host/ws`**

Broadcasts on every engine tick:

```jsonc
{
  "type": "update",
  "timestamp": 1713000000,
  "spot": { "BTC": 68420.5, "ETH": 3210.0 },
  "quotes": [ /* options chain with bid/ask/greeks */ ],
  "portfolio_greeks": { "delta": 0.42, "gamma": 0.003, "theta": -12.4, "vega": 85.0 },
  "hedge": { "status": "hedged", "deficit": 0.001 },
  "funding_countdown": 1847,
  "positions": [ /* open positions */ ],
  "orders": [ /* resting orders */ ]
}
```

---

## Local Setup

### Prerequisites

- Python 3.11+
- Node.js 18+
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) — Python package manager
- PostgreSQL + Redis

### 1. Install dependencies

```bash
git clone <repo-url> && cd perennia
uv sync --all-extras          # creates .venv, installs runtime + dev deps
cd frontend && npm install && cd ..
```

### 2. Configure environment

```bash
cp .env.example .env
```

| Variable | Required | Description |
|----------|----------|-------------|
| `PACIFICA_PRIVATE_KEY` | Live trading | Base58-encoded Ed25519 private key for the agent wallet |
| `PRIVY_APP_ID` | Wallet integration | Privy application ID |
| `PRIVY_APP_SECRET` | Wallet integration | Privy application secret |
| `PRIVY_JWT_VERIFICATION_KEY` | Auth | PEM key for verifying Privy access tokens on the backend |
| `DATABASE_URL` | Yes | External Postgres (Azure Flexible Server). Include `?sslmode=require` and URL-encode any special chars in the password |
| `REDIS_URL` | Yes | External Redis. Format: `redis://:<password>@<host>:6379/0` |
| `BUILDER_CODE` | Pre-filled | `EVRLST` — protocol builder code on Pacifica |
| `PACIFICA_API_URL` | Pre-filled | Testnet REST endpoint |
| `PACIFICA_WS_URL` | Pre-filled | Testnet WebSocket endpoint |
| `CORS_ALLOWED_ORIGINS` | Production | Comma-separated browser origin allowlist |
| `RATE_LIMIT_MAX_REQUESTS` | Production | Fixed-window request ceiling per IP per method |
| `BODY_LIMIT_BYTES` | Optional | Maximum accepted request body size |

### 3. Verify

```bash
make test                    # pytest suite
cd frontend && npm run build  # TypeScript + Vite build check
make demo                    # offline pricing demo — no keys required
```

---

## Running

### Local (hot reload)

```bash
make dev                     # FastAPI backend on :8080
cd frontend && npm run dev   # Vite dev server on :3000
```

### Available Commands

| Command | Description |
|---------|-------------|
| `make dev` | Start backend with hot reload |
| `make demo` | Offline demo — pricing, greeks, multi-leg strategies |
| `make test` | Run pytest suite |
| `make lint` | `ruff check` + `mypy` |
| `make fmt` | Auto-format with `ruff` |

---

## Privy Integration

Perennia uses Privy for both user authentication and wallet infrastructure, following the **master / agent wallet split** pattern.

### Wallet Architecture

```
┌──────────────────────────────────────────────────────────┐
│  MASTER WALLET  (Privy embedded, user-owned, Solana)     │
│  • Created on first login (email / social / web3)        │
│  • User retains full custody — server never holds key    │
│  • Signs deposits to the customer’s agent wallet         │
│  • Default destination for withdrawals                   │
├──────────────────────────────────────────────────────────┤
│  AGENT WALLET  (Privy server wallet, server-controlled)  │
│  • Created by the backend through the Privy wallet API   │
│  • Registered as Pacifica agent_wallet for the master    │
│  • Holds the customer’s deposited SPL collateral         │
│  • Signs withdrawals requested by the backend            │
└──────────────────────────────────────────────────────────┘
```

### How Delegation Works on Pacifica

Every signed request to Pacifica carries both wallet identities:

```json
{
  "account":      "MASTER_WALLET_PUBKEY",
  "agent_wallet": "AGENT_WALLET_PUBKEY",
  "signature":    "...(Ed25519, signed by agent wallet)..."
}
```

For delegated Pacifica orders, the agent signs for the master’s venue account. Perennia’s separate collateral route sends deposits to the customer’s agent wallet. The backend verifies the configured token mint and credits its PostgreSQL ledger once per deposit signature. For a withdrawal the backend checks the available balance and asks Privy to transfer tokens from that agent wallet to the destination. The default destination is the registered master wallet. [Collateral routes](api/routes/collateral.py) and [transfer implementation](exchange/vault.py).

### Per-User Onboarding Flow

```
1. User logs in via Privy (email / social / existing wallet)
   └─ Privy creates embedded Solana wallet  →  MASTER wallet

2. Backend calls the Privy wallet API to create a server wallet
   └─ Privy returns agent wallet ID + pubkey  →  AGENT wallet

3. Backend stores:  privy_user_id → master_pubkey + agent_wallet_id
   (UserWalletMapping table in PostgreSQL)

4. User approves builder code EVRLST from master wallet (one-time)
   └─ POST /account/builder_codes/approve, signed by master

5. All subsequent delta hedges:
   └─ HedgeEngine calls Privy to sign payload with agent wallet
   └─ Order submitted to Pacifica with account=master, agent=agent
```

### Frontend Setup

```typescript
// App.tsx
<PrivyProvider
  appId={process.env.PRIVY_APP_ID}
  config={{
    loginMethods: ['email', 'wallet', 'google'],
    embeddedWallets: {
      createOnLogin: 'users-without-wallets',
      chains: ['solana'],
    },
  }}
>
  <App />
</PrivyProvider>

// useAuth.ts
const { login, authenticated, user } = usePrivy();
// user.wallet.address  →  master wallet pubkey
// stored as Bearer JWT on every API request
```

### Backend Agent Signing

```python
# exchange/signer.py  —  signs Pacifica hedge orders via Privy
payload = build_pacifica_payload(order, master_pubkey, agent_pubkey)
compact  = json.dumps(sort_keys_recursive(payload), separators=(',', ':'))

# Privy Node SDK call (via httpx to Privy REST)
response = privy_client.sign_message(
    wallet_id=agent_wallet_id,
    message=compact.encode(),
)
signature_b58 = base58.b58encode(response.signature).decode()
```

### SDK Packages

| Package | Where used | Purpose |
|---------|-----------|---------|
| `@privy-io/react-auth` | Frontend | Auth, embedded wallet creation, JWT |
| `@privy-io/node` | Backend (Node layer) | Create agent wallets, sign messages |
| Privy REST API | Backend (Python) | `httpx` calls for agent wallet signing |

### Security Properties

- The master wallet private key is **never sent to the server**. Privy holds it in a distributed MPC system accessible only to the user.
- The collateral withdrawal path requires the agent wallet to allow `signAndSendTransaction`. The repository does not record which signing policies were deployed in a particular Privy account.
- JWT verification uses ES256 with Privy's PEM public key (`PRIVY_JWT_VERIFICATION_KEY`) — validated on every authenticated API request.

---

## Margin & Risk

| Threshold | Ratio | Action |
|-----------|-------|--------|
| Maintenance margin | 50 % of initial | Warning |
| Close-only | 30 % | No new positions allowed |
| Liquidation | 15 % | Partial or full liquidation |

**Circuit breakers**

- Max portfolio delta: 10 BTC equivalent — new orders rejected if exceeded
- Max total open interest: 100 BTC equivalent
- Vol spike: 3× baseline IV → new orders halted for 5 minutes

---

## Multi-Leg Strategies

The strategy builder supports:

| Strategy | Legs |
|----------|------|
| Straddle | Long call + long put, same strike |
| Strangle | Long OTM call + long OTM put |
| Bull call spread | Long lower call + short upper call |
| Bear put spread | Long upper put + short lower put |
| Iron condor | Short strangle + long wider strangle |
| Butterfly | Long lower call + 2× short ATM call + long upper call |

Each strategy analysis returns: net greeks, payoff curve, max loss, max profit, breakeven prices, and required margin.

---

## References

- [Paradigm — Everlasting Options](https://www.paradigm.xyz/2021/05/everlasting-options)
- [Paradigm — Power Perpetuals](https://www.paradigm.xyz/2021/08/power-perpetuals)
- [Panoptic Whitepaper](https://arxiv.org/html/2204.14232)
- [Block Scholes × Panoptic](https://www.blockscholes.com/research/block-scholes-x-panoptic-perpetual-option)
- [Pacifica API Docs](https://pacifica.gitbook.io/docs/api-documentation/api)

### TradingView on the Trade screen

The Trade chart opens on Phoenix last-trade hourly candles. Switch to Mark Price in the same toolbar. Indicators, drawing tools and comparisons all use the selected Phoenix feed. Compare shows percentage changes from the first shared candle in the loaded history. The candle readout shows USDC turnover when Phoenix supplies it. The volume histogram uses units of the underlying. The bottom controls change the visible date range and price scale.

To use TradingView’s built-in studies, drawing toolbar and Compare directly on Phoenix for all ten markets, supply Aevra’s authorized Advanced Charts distribution. Place its complete `charting_library/` directory in `frontend/public/` before starting Vite or building for deployment. Aevra detects it automatically. For a hosted distribution, set `VITE_TRADINGVIEW_LIBRARY_PATH` to its HTTPS directory with CORS enabled. The directory must serve `charting_library.esm.js` and its matching assets. The Phoenix adapter supplies mark and last OHLC plus base-asset volume. [TradingView access and setup](https://www.tradingview.com/charting-library-docs/latest/quick-start/)
