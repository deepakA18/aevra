# Aevra pilot acceptance report

**Release decision — public trading is blocked on mark freshness.** At 01:19:28 IST on 5 December 2026, finalized devnet slot 529494037 showed 0/8 positions in each of the ten pools, free inventory matching each SPL treasury balance, and 5 native SOL in the worker account. The first listed strike sampled from each pool had a Phoenix observation aged 4,498–4,525 seconds. The program requires a mark at most 60 seconds old. A second snapshot six minutes after the first showed the same observations aging in all ten pools. Check publisher health and its Phoenix input before inviting traders. The snapshots identify the symptom. Worker logs are needed to locate the failure.

The local run applied 16,088 signed transactions, including 165 expected rejections, and closed 270 positions. Each close conserved collateral to the smallest token unit. The public checks performed reads only. All transactions in the [ledger](transactions.csv) are local signatures. Genesis balance credits and local bank fixture edits have no protocol transaction entry. [Run configuration and public pool balances](summary.json)

## Local verification after the concurrent quote fix

A follow-up run exercised both quote formats. For each pool, ten separate wallets prepared maker-signed buys for the same strike before the first fill. With instruction 16, eight filled and two returned the pilot limit (6004). The series account stayed byte-for-byte identical. The old two-instruction path still produced one fill and nine revision conflicts. Across the expanded run, all 350 closes had a zero base-unit delta, and all ten pools finished at zero open positions. [Follow-up summary](atomic-rfq-summary.json) and [16,378 signed VM transactions](atomic-rfq-transactions.csv.gz).

A separate loopback Agave 4.0.0 validator loaded the new SBPF v3 release and confirmed a publisher observation, a buyer-and-maker-signed BTC put open, and a buyer-signed close. The program, pricing, indexer decoding, and worker regression suite passed 50 tests with a temporary PostgreSQL instance. The Phoenix gateway passed 21 tests and typechecking. The wallet-signature suite passed four tests.

Each publisher loads its signer inside its own retry loop. In a failure test, GOLD returned a simulated Phoenix 429 and NVDA lacked its signer. BTC, SOL, and ETH continued publishing. Direct reads using the gateway’s Phoenix reader separately returned fresh prices for all five symbols. The public deployment remains on its earlier release. Aevra’s publisher has yet to be hosted.

## Acceptance checklist

| Scenario | Executed check | Outcome |
| --- | --- | --- |
| Concurrent wallets and slots | Twelve wallets claimed each configured mint, each wrapped native SOL, and ten wallets signed opens per pool against the same slot and blockhash. The local bank serialized conflicting writes. All other pools’ counters remained unchanged. | Each standing-quote test filled eight and returned 6004 twice. No partial positions or escrows survived the rejected transactions. Each same-revision RFQ test filled one and rejected nine with InvalidArgument. |
| Utilization | Fund a known pool balance, measure 84.9%, try a second open targeting 85.1%, fill exactly 85%, then close and open again. | All ten pools accepted 84.9% and 85.0%, rejected 85.1% with 6005, and reused released collateral. |
| Decimal precision | Compared token transfers with independent Python integer arithmetic in 6, 8 and 9 decimals. Tested ATM, a 0.01× crash, 100× rally, one atomic price unit, maximum u64 spot and six seeded random spots per pool. | All tested settlements matched. All five inverse call pools rejected zero spot and recovered on the next valid observation. The sampled cases do not prove arithmetic correctness over the entire input domain. |
| Funding and long holds | Held two positions per pool across 1,440 minutes of fresh marks. Measured a positive payout one second before the funding charge reached gross proceeds, and a zero payout exactly at one day. | Free and locked pool counters stayed constant during accrual. Settlement applied funding up to gross proceeds. Both positions closed and their escrows were released. |
| Outages and low SOL | Advanced the VM clock 61 seconds without publishing. Tried an open and a close, refreshed the observation while retaining the expired quote, then re-quoted. Exercised the worker warning with a mocked 499,999,999-lamport balance. | Stale open and close returned 6000. The old quote with a fresh observation returned 6001. A fresh quote filled and the held positions closed. The warning fired before a submission. Live refills and external alert delivery were outside this run. |
| Daily faucet cap and UTC rollover | Each of five mints issued twelve ordinary claims. Set that mint’s local quota counter to 99 grants for a boundary fixture, then submitted claims 100 and 101, crossed UTC midnight, and repeated a same-wallet claim. Checked pool balances throughout. | Grant 100 succeeded, 101 returned 6006 and minted zero. The first eligible next-day claim succeeded. Its immediate repeat returned 6003. All five public mint configs independently read back as 100 grants/day. Native SOL was wrapped for wSOL. |

## Escrow invariant audit

Every value below is an integer in that row’s token base units. Funding is already reflected in the trader payout. Delta equals escrow minus trader payout minus maker refund. Each individual settlement also checked token account deltas and closure of its position and escrow accounts.

| Pool | Decimals | Closes | Initial escrow | Funding collected | Trader payout | Maker refund | Delta |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC:call | 8 | 27 | 2,700,000,000 | 20,076,674 | 751,020,912 | 1,948,979,088 | 0 |
| BTC:put | 6 | 27 | 2,700,000,000 | 20,024,304 | 268,975,695 | 2,431,024,305 | 0 |
| SOL:call | 9 | 27 | 27,000,000,000 | 200,871,524 | 8,598,064,462 | 18,401,935,538 | 0 |
| SOL:put | 6 | 27 | 2,700,000,000 | 20,024,304 | 268,975,695 | 2,431,024,305 | 0 |
| ETH:call | 8 | 27 | 2,700,000,000 | 20,087,148 | 849,781,604 | 1,850,218,396 | 0 |
| ETH:put | 6 | 27 | 2,700,000,000 | 20,024,304 | 268,975,695 | 2,431,024,305 | 0 |
| GOLD:call | 6 | 27 | 27,000,000 | 200,864 | 8,518,442 | 18,481,558 | 0 |
| GOLD:put | 6 | 27 | 2,700,000,000 | 20,024,304 | 268,975,695 | 2,431,024,305 | 0 |
| NVDA:call | 6 | 27 | 27,000,000 | 200,760 | 7,576,927 | 19,423,073 | 0 |
| NVDA:put | 6 | 27 | 2,700,000,000 | 20,024,304 | 268,975,695 | 2,431,024,305 | 0 |

The maker’s locked amount equals the sum of its contributions. Gross position escrow equals those contributions **plus buyer premiums**. Closing frees slots, and the maker’s ending inventory reflects trader payouts and earned premiums. The stress fixtures used a $100 strike and normalized balances so every pool could reach both guards independently. The public snapshot records actual pilot balances. With approximately 2 tBTC in the public call pool, capital can run out before eight one-BTC contracts fit under the utilization ceiling.

## Bottlenecks and user-visible failures

- **Quote contention.** A standing quote with enough remaining size can serve several buyers. Just-in-time transactions independently prepared at the same revision compete for a single update to that strike. After the winner lands, the other buyers need fresh reviewed quotes. The ten-wallet test reproduces this using normally constructed orders. It measures serialized state transitions, not validator admission or public transactions per second.
- **Mark publication.** Fresh inventory and a funded worker do not make a stale strike executable. On an observation gap, funding accrual stops at the freshness cutoff. The public devnet snapshot cannot attribute stale marks to an RPC limit, feeder, calibration, or hosting problem.
- **Ticket errors.** The ordinary order panel already showed the full-pool message. Selecting a strike in the strategy ticket instead showed a generic size message. The fix displays “Pool at pilot capacity (8/8 slots)” in that ticket as well. Desktop and mobile Chromium checks connected a fixture wallet, selected a full pool and verified Review order was disabled. The API now also translates stale mark and expired quote simulation failures from the Aevra instruction to distinct 409 messages.
- **RPC measurements.** The final genesis check and one batched finalized account read took 493 ms combined, with no 429 response. This is a single public read sample. Public submission latency, throughput, account-lock retries, priority fees and rate-limit thresholds remain unmeasured.
- **Compute.** These are whole-transaction LiteSVM measurements, including account creation where applicable. PDA and associated-account creation costs vary with generated addresses. Public priority fees and validator scheduling require separate measurements.

| Transaction and outcome | Count | Median CU | Max CU |
| --- | ---: | ---: | ---: |
| same-slot open (filled) | 80 | 52,109 | 74,329 |
| same-slot open (rejected) | 20 | 54,576 | 66,543 |
| same-revision RFQ (success) | 10 | 53,248 | 61,432 |
| same-revision RFQ (rejected) | 90 | 27,438 | 33,471 |
| price scenario open (filled) | 110 | 52,822 | 71,321 |
| price scenario close (success) | 110 | 34,899 | 51,580 |
| publish mark (success) | 15,005 | 815 | 1,202 |
| claim USDA (success) | 12 | 37,294 | 46,294 |

## Reproduce

From the repository root, with the project dependencies installed, use a new output directory for each run.

```sh
cargo build-sbf --manifest-path programs/aevra-options/Cargo.toml
PYTHONPATH=. .venv/bin/python programs/aevra-options/tests/pilot_stress.py   --rpc local --market all --concurrency 12 --cleanup --out /tmp/aevra-pilot-run
.venv/bin/pytest -q programs/aevra-options/tests tests/test_quote_workers.py tests/test_capped_pricing.py
```

Use `--market BTC` to select a single underlying, `--seed` to vary the price samples, or `--rpc https://api.devnet.solana.com` to include the public snapshot. Worker threads prepare signed orders in parallel. All local pool writes execute in the same bank with deterministic ordering. Successful runs close every position. `--cleanup` additionally attempts teardown after an assertion failure, and the runner writes the ledger in its finalization path.

```sh
cd frontend
VITE_PRIVY_APP_ID='' bun run build --outDir /tmp/aevra-capacity-qa
node scripts/pilot-capacity.cjs /tmp/aevra-capacity-qa
```

The frontend built successfully and both Chromium checks passed. The program, pricing, worker and error-mapping regression command reported **46 passed, 2 skipped**. The skipped PostgreSQL worker tests need `AEVRA_WORKER_TEST_DB`. The local warning test exercised the publisher path without a database.

## Program provenance

The downloaded devnet program at `G4H1ekzParx1SZHQdrnb6CangJzpeLQ2BoZvYJjgrTfx` contained an exact byte-for-byte copy of the locally built SBPF v3 release (79,736 bytes), followed by 4,480 zero padding bytes. The release SHA-256 was `d684626e681d9a95d905639f342a6eaace6b6b7621fe943f130aa7d773a89f91`. The padded download SHA-256 was `62d42a6124e360207ab9aecb0a26fc9f07c2624d899cbfef659ed1069d317418`.

The pinned LiteSVM rejected the deployed v3 image on load. The transaction suite executed the same sources compiled for the supported local SBPF target. Its hash is recorded in the run summary. This distinction matters when interpreting CU results and claims about live execution.
