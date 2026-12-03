# Aevra options on Solana devnet

Program ID `G4H1ekzParx1SZHQdrnb6CangJzpeLQ2BoZvYJjgrTfx`. The configured CLI wallet `39P9EFhgC1dFyovm6LcErh1g2hcWrse55PEjGHmUUWtu` paid for deployment and holds upgrade authority. [Devnet program](https://explorer.solana.com/address/G4H1ekzParx1SZHQdrnb6CangJzpeLQ2BoZvYJjgrTfx?cluster=devnet)

## SOL LP pools

New SOL calls reserve one wrapped SOL and settle premiums, funding and payouts in lamports. New SOL puts reserve the strike in micro-USDA. LPs own shares of their respective pool. The pool type uses tag 4 (152 bytes) and wallet share balances use tag 5 (96 bytes). Series use asset id 10 for inverse SOL calls and asset id 2 for SOL puts. [Contract terms, deployment and operators](DEVNET.md#sol-covered-call-and-cash-secured-put-pilot)

## Legacy contract terms

Each whole contract covers one unit of its underlying. All prices and cash amounts are integer micro-USDC. A series fixes its vault, asset, strike and optional upper strike at creation. A vault fixes its maker, publisher and six-decimal classic SPL test mint. Clients should pin the vault, mint and series they intend to trade. Anyone can create a distinct vault with their own mint and publisher.

| Series | Intrinsic at published spot S | Maximum gross per contract |
| --- | --- | --- |
| Call, lower strike K and upper strike U | min(max(S − K, 0), U − K) | U − K |
| Put, strike K | max(K − S, 0) | K |

For a maximum of C and a maker ask of A per contract, the buyer contributes A and the maker contributes C − A. Both amounts move into the escrow at open. A 150/300 call bought for 12 locks 138 from the maker. The maker can withdraw free capital while that position is open. Its 150 stays in the escrow until settlement.

The client defaults U to 2K. Calls terminate on the first accepted spot observation at or above U. A keeper can then close each position at C per contract, less accrued funding, even if the publisher goes offline. A subsequent price reversal cannot undo the fixing. A price crossing between observations can go unrecorded.

At an ordinary close the buyer signs and can specify minimum net proceeds. Gross per contract is the greater of intrinsic and the published option mark, which must be between zero and C. The program accrues positive mark minus intrinsic per 24 hours over the valid seconds of each observation. It rounds funding down once per position at close, to a micro-USDC. Funding stops accruing 60 seconds after the source timestamp, and ordinary opens and closes require a fresh observation. The buyer pays funding from gross proceeds up to the full gross amount. The maker receives the remainder of the escrow. The contract never draws additional cash from the buyer at close.

## Accounts and orders

The maker posts a versioned standing ask with a quantity and expiry. Posting clamps the size to available collateral. Taking the quote checks the revision, remaining quantity, expiry, price freshness and current free funds across all the vault's series. Fills and closes are whole-position, all-or-nothing instructions. Hedge execution has no role in the settlement calculation.

Vault, series and position state occupy 120, 152 and 104 bytes respectively. Initialize each from a fresh program-owned, signing account. The vault and each position use a custody PDA derived from `["custody", state_pubkey]`. The canonical associated token account of that PDA holds the selected mint. Settlement transfers net proceeds to the recorded buyer's associated token account, returns the remainder to the maker vault and closes the position and escrow accounts. Their SOL rent goes to the buyer. Vault `locked_usdc` counts only maker contributions. The actual position escrow also contains the premium.

Instruction data begins with a one-byte opcode, followed by little-endian u64 fields. The Python builders supply the ordered account metas and signer flags. Series accept BTC, ETH, SOL, HYPE, ZEC, GOLD, SILVER, ANT, SPCX and NVDA. Public verification below exercises SOL. [Instruction builders](../../exchange/capped_options.py)

| Opcode | Instruction | Data after opcode |
| --- | --- | --- |
| 0 | Initialize vault | None |
| 1 / 2 | Deposit / withdraw maker capital | amount |
| 3 | Initialize series | asset ordinal, K, U (zero for puts) |
| 4 | Publish observation | spot, option mark, source Unix seconds |
| 5 | Post maker quote | premium per unit, size, expiry in Unix seconds |
| 6 | Open position | expected quote revision, quantity |
| 7 | Close position | minimum net proceeds |
| 8 | Claim 1,000 mock USDA for the signing wallet | none |
| 9 | Initialize a SOL covered-call or USDA put pool | none |
| 10 | Initialize a wallet share balance | none |
| 11 | Deposit collateral | amount, minimum shares |
| 12 | Queue a share withdrawal, or cancel at the head | shares (zero to cancel) |
| 13 | Redeem the head request to its owner | none |

## Runtime verification

On December 3, 2026, the executable retrieved from public devnet had SHA-256 `7f7a84dd3972c49e6a3794c4a03d59abccc53b4ea3347aa198b243c330a6800c`. The revised local SBF had SHA-256 `f76e877eaf03edbe702fef63f5b291e12f6f6d42ed3a3e71845f19d1ac6e0852`. Both binaries ran in LiteSVM with the classic SPL Token program. A read-only program download identified the public version. [Runtime tests](tests/test_escrow.py)

| Condition | Verified behavior |
| --- | --- |
| Source delay and recovery | Devnet Clock checks the publisher-attested Phoenix market-stat timestamp in Unix seconds. At 60 seconds the fixing is usable. At 61 seconds ordinary entry and redemption pause and funding stops accruing. Recovery accrues only the valid portion of the gap. The revised program caps the standing quote’s original expiry at fixing time + 60 seconds. A later observation cannot extend it. |
| Skew or a mark change between quote and fill | The revised program requires a live ask at least one micro-USDC above both current intrinsic and current mark, at posting and at fill. When the payout cap leaves no room for that tick, the maker offers zero contracts. |
| Rejections in the revised program | Custom error 6000 means stale or future observation, 6001 means expired quote and 6002 means ask below the entry floor. Clients can fetch fresh terms before preparing another order. |
| Five funding periods | Two contracts each kept 150 test USDC in escrow through 7,200 one-minute fixings. Each accrued 30 in funding against a 7 premium. The first closed at a gross value of 6 and paid zero net. The second later hit its ceiling and paid 150 less its accrued funding. Exhausting current proceeds caps collection on close. The position stays open until settled. |
| Ceiling and floor | A call freezes on its first accepted ceiling observation. A keeper can redeem it after the feed stops. The revised worker can publish this fixing from a fresh spot snapshot during a candle outage. A put remains buyer-closeable at a fresh near-zero price. The gateway requires positive oracle prices. Exact-zero put redemption is tested with a synthetic signed fixing. |
| Same-slot orders and rent | Two fills consumed the last 200 of free maker collateral in one slot. Additional orders left both 150 escrows intact. Delta is recomputed by the worker. The program enforces quote quantity and free collateral on each fill. Ordinary and keeper closes removed both accounts, transferred the tokens and refunded their lamports to the recorded buyer, who funds the accounts in the browser flow. |

The gateway carries the venue’s market-stat timestamp. On-chain verification trusts the configured publisher for that observation. It cannot independently establish the age of the underlying oracle sample inside a fresh Phoenix message or detect a ceiling crossing between accepted observations.

## Public devnet settlement evidence

On December 2, 2026 the verifier checked the deployed release against SHA-256 `7f7a84dd3972c49e6a3794c4a03d59abccc53b4ea3347aa198b243c330a6800c` and confirmed all twelve demo transactions at finalized commitment. The maker deposited 400 test USDC. For each trade the buyer paid 12 and the maker contributed 138, putting 150 in the position escrow. Both positions settled at their maximum gross payout without any hedge order. [Program upgrade](https://explorer.solana.com/tx/5iexGd16QGd6H9JovQQZ3Mq6PDpB1EYeEQus913hCaW5mf2kRwBdTXt2WJUkp4tbmaDeNXRkp6YTAJUbRkXKLias?cluster=devnet) · [Test mint](https://explorer.solana.com/address/2mHsczPpSixz1sqFwnf7GsPiW3nP76FJuoW3t87sAznD?cluster=devnet) · [Maker deposit](https://explorer.solana.com/tx/XgmA52n7LopLVmkwrZUQVYXkHGU1aDMkWFz3r9xgyGgVdGRZBVjp3WTCsAVcGC6hAiWMU5qdWLvWfysmCPSuww4?cluster=devnet)

| SOL contract | Signed test spot at close | Funding collected | Buyer received | Finalized transactions |
| --- | ---: | ---: | ---: | --- |
| 150/300 capped call | 10,000 | 0.008055 | 149.991945 | [Open](https://explorer.solana.com/tx/623SesUBrzJuBxwhwUpBoGKfV1YjpNM4H4FwdFUXhzX52RiT8gtfpJBrFuWx6JEVVXdCBs7Xf7a5CyA9G4q2oeQR?cluster=devnet) · [Settle](https://explorer.solana.com/tx/EuVpKY467RCXzvGRzLjq4HJNmepKW5REWo11d9ULGdgjp9tPuvt6Tng2xG3GNzc3Bz2gV2A4QxCANRwWZq1Rtt7?cluster=devnet) |
| 150 put | 0 | 0.000138 | 149.999862 | [Open](https://explorer.solana.com/tx/3BjwuHqBWEZmy5SLmEP8yxD9YztZePmvkPqyyEecnr2E6bG5TPcTiKt8cWV8vTzJpYcN5mM974QTW7V8rFbxrBZ2?cluster=devnet) · [Settle](https://explorer.solana.com/tx/3mCfUiwf5ToHFfmwk8ieVKy2rK6R6T9M4uf6VB5BhJZMJstGJXSAA5TSG2akF4zfmDkUAjzBWri4m3rXSEMPju7g?cluster=devnet) |

The call settlement required only the keeper's transaction signature. The buyer authorized the put close. The verifier reconciled each position's SPL balance changes, checked that its state and escrow were closed, and matched the maker's final free balance to its token account with zero maker collateral locked.

## Reproduce verification

From the repository root with project Python dependencies and the Solana SBF tools installed, run

```sh
cargo build-sbf --manifest-path programs/aevra-options/Cargo.toml
PYTHONPATH=. .venv/bin/python -m pytest -q programs/aevra-options/tests
```

The pinned Python LiteSVM runs the default v0 test build. Build the public devnet release with `cargo build-sbf --arch v3 --manifest-path programs/aevra-options/Cargo.toml`. The claim uses a wallet-funded receipt and the desk’s existing collateral mint. [Faucet setup](DEVNET.md#usda-faucet)

To run a separate public devnet demonstration, pass a funded devnet fee payer. The script creates an isolated test mint, maker, buyer, publisher and two SOL series. Its signed observations deliberately exercise the call ceiling and the put's zero-spot boundary. The script verifies the devnet genesis, checks post-trade token balances and waits for finality. It keeps test actors and a transaction journal beneath the ignored `.keys/` directory. [Devnet verification script](../../scripts/verify_capped_devnet.py)

```sh
.venv/bin/python -m scripts.verify_capped_devnet --payer ~/.config/solana/id.json
```

After an interrupted run, pass the printed demo directory with `--resume` to reconcile already confirmed transactions for the same actors.
