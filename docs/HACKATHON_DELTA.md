# Aevra contributions since the Perennia import

Aevra adds a Rise gateway for Phoenix SOL, a separate FastAPI release entry point, fixed-strike long options, and a durable paper execution ledger. Each simulated fill consumes visible Phoenix book depth. The operator reconciles outstanding trades and rebalances when marked delta changes.

The paper desk, guided protection flow, portfolio, strategy analysis and risk screen use verified Privy subjects and simulated USDC. New contracts use the continuous carrying cost of the rolling option portfolio. An independent quadrature test integrates future funding and discounted sale proceeds across fractional holding periods. Older contracts retain their hourly-fixing index or fixed entry rate. The private pilot also offers guided put purchases and hypothetical strategy analysis.

The market-data, execution and accounting test suites cover stale or unavailable inputs, partial fills, repeated submissions, multi-worker replay, funding changes, partial closes, automatic closeout with operator-funded shortfall relief, and retrieval of owner-scoped ledger entries. The existing Python/Rust Black–Scholes and geometric-series kernels and original Pacifica implementation belong to the imported baseline. See [provenance](PROVENANCE.md).

A separately enabled operator pilot builds SOL IOC instructions through Rise, checks the selected account and operator caps, requests a detached signature, persists signed bytes, and reconciles finalized signatures with indexed fills. The local acceptance fixture runs the Phoenix program on a private validator. A funded live deployment requires an operator account, collateral, policy settings and signer.

The private pilot has an isolated option ledger, allowlisted Privy users, dedicated customer deposit wallets, and a separate operator-funded Privy payout wallet. Deposits require finalized SPL balance changes. Payout retries use a durable signed transaction. Its worker sizes real Phoenix instructions from marked aggregate exposure and the trader position. The local validator fixture exercises an option purchase, a close, two finalized hedges, and replay-safe deposit and payout accounting. The public paper app uses its own ledger and simulated fills.

Aevra's Pinocchio program executed fully funded capped SOL calls and puts on public Solana devnet. The program holds each buyer premium and maker contribution in a separate position escrow. A keeper settled a capped call and the buyer closed a put using signed test observations. The verification script reconciled both payouts from finalized token transfers. [Program and public receipts](../programs/aevra-options/README.md#public-devnet-settlement-evidence)

The release now reads Phoenix market data for ten assets, publishes bounded option marks to devnet, posts funded maker quotes, and settles wallet-signed browser orders. Finalized fills populate a separate PostgreSQL index. Forty cross-market trades and the browser lost-response recovery test are recorded in the [devnet release evidence](../programs/aevra-options/DEVNET.md).

The published main-track rules accept new features on existing projects and judge work built during the event. The submission should credit the Perennia baseline and identify the Aevra additions above. [Official event rules](https://hackathons.solana.com/hackathons/perps-and-prediction-markets)
