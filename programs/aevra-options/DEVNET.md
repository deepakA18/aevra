# Phoenix-priced devnet release

The public desk uses the program, SPL test mint, maker vault and listed series pinned in the [deployment manifest](devnet.json). The SOL, BTC, ETH, HYPE, ZEC, GOLD, SILVER, ANT, SPCX and NVDA series each cover one underlying unit. Strikes were set near the observed Phoenix price when the series opened. The original call ceiling is twice the strike. New SOL calls use the covered-call pilot described below. All wallet signatures and token transfers target Solana devnet.

## Chart and strike listings

The trading desk uses TradingView Lightweight Charts to display Phoenix **mark** candles and traded base volume. The browser reads the public candle endpoint every 15 seconds while the chart is mounted. Chart timeframes are independent of the hourly candles used by the volatility model.

Each underlying has a 40-strike planning grid anchored at its original listed strike. The chain opens with the nearest 20 strikes and supports 10, 15, 20, 30, 40, or All. Unlisted rows show indicative model marks from the latest completed hourly candle when available. An order requires a listed series account, a fresh funded maker quote, and wallet review.

After approving the devnet rent and fees, an operator can provision one market with `python -m engine.capped_maker expand --symbols SOL --payer <devnet-payer-keyfile>`. The command uses the original maker, creates missing call and put accounts, and updates the deployment manifest after each confirmed pair. Reuse the same keys directory on retry. Distribute the updated manifest and restart the API, maker, keeper, and indexer to load the new addresses. A listing becomes executable when the maker publishes a fresh quote with available capacity.

## Release evidence

On December 3, 2026 the maker expanded SOL to 40 strikes from $62.50 through $82.00 in $0.50 increments. Each strike has one capped call and one put. All 39 expansion transactions confirmed, and a devnet account read verified all 80 SOL series against the maker vault. The nine other markets retain one call and put each. A subsequent simulation exercised quotes for the full SOL ladder in 20 batches. [Final SOL listing transaction](https://explorer.solana.com/tx/4dVGNq6REBpvyDRHfTM2DFeA4dXCwb8YXN67BUA19NF2TNf6Q4YCPPwvVQDro8fJDirjd52q7kK3S21XNGVA3bf4?cluster=devnet)

On December 2, 2026 the maker deposited 1,000,000 units of its own six-decimal devnet test mint. The acceptance buyer opened and closed both option types on each market through the same instruction preparation code used by the browser. All forty signatures finalized. Signed Phoenix-derived observations supplied the prices throughout these trades. The browser additionally bought and closed a SOL put with a separate Wallet Standard test wallet, reconnecting after reload and reading finalized history. [Browser purchase](https://explorer.solana.com/tx/2X45fZDyAeGk12KN3yvJJbW4EQ7DKqDTLfx4PLeRrwjDN8mTYKbHAhHkoyHDRNSsJtnvFLEdHm6yCiSEfUZt3fBf?cluster=devnet) · [Browser close](https://explorer.solana.com/tx/5RV1Ptm1yGgs7bDSyRDF26zz5D8EZow6JtCZsQUWJqH6jR5r6DoVnman58AnbtSdhxoeT39Vo9ukoG7oUMekhkwk?cluster=devnet)

| Market | Capped call | Put |
| --- | --- | --- |
| BTC | [Open](https://explorer.solana.com/tx/5r9Jj13otAgZQ1YsnQmZYeSBPPDrUG9scDuDZD8AbT1ZxCEij4JAF6X3rnYvPMX1MzneqD4ZNbyvqHAVjnv4bdhG?cluster=devnet) · [Close](https://explorer.solana.com/tx/228n6JD9cnHZh4cxnFHSTZT24pqt2UCkeyiG7HcCQ2U9h9gfBJdpzby54eoCNAXVmhw6pe8cyDU747L1AzgK8KAV?cluster=devnet) | [Open](https://explorer.solana.com/tx/53sQ6sx5rFLXvcCYRczffYmUVJsHAWkjpBdtSrqvFghHLTU9jCsRtSDKwh6cXm9wodztJVpE6HywVMNYMGjkUFYa?cluster=devnet) · [Close](https://explorer.solana.com/tx/sH6mAYKetNo5jW4MusqAd7ozi7N5AoN31vWoKoSqMJ9Eq6AZ4bT8xdsFY9oRjEeG7TZRyssdCNaVt6qHz27HYqK?cluster=devnet) |
| ETH | [Open](https://explorer.solana.com/tx/4TFj8pZaHGmqg5JpbP8VCvZ8QuRVYFKTZ1h5CykFpyS3rYcPF7ho7KG5NczCTKBUhmwYEGqfQ87CJXmgUGDRgsT?cluster=devnet) · [Close](https://explorer.solana.com/tx/u1YokhGyE5vBpRELPyGP9mufTkpEqPoz3J6hqJKrrVHcTL68RS6zTd7U7n7VvzZ8yTGV2DWVCH3Taokw98sA6BZ?cluster=devnet) | [Open](https://explorer.solana.com/tx/5UxivQ213yFBYnPVd8zRJzrbQF4FEVpQLBSGuNnUjj5wtQH4repAbKTq2cBavzhtH8G8GFAfKsfFU5ZCKjHrpsYM?cluster=devnet) · [Close](https://explorer.solana.com/tx/2KYDY1rkpHpxtxNapESGupuRdR1MGV12nXz7DRXDjauSggRvhLBSwvNS78ZrbYRcHgRcKjRPf4cgTHT6HcGUnys2?cluster=devnet) |
| SOL | [Open](https://explorer.solana.com/tx/goGb186bKU5mJQ9NZzKENEkR74gm6jHDZwuYbwxM6T663gAEqT9idMmStYYJyvDirps8CC1KAuH117r7Beushb7?cluster=devnet) · [Close](https://explorer.solana.com/tx/2QqorVnamoSNL4uDWqxp9svLX1KkqsTJKyybyfsYFrTK4BYqumT4NmRPbxzA1YwRWLwHyAotvLk3PNojbdttL7AY?cluster=devnet) | [Open](https://explorer.solana.com/tx/4dU5FEP3LLd1SWdXyVtwvDYPEhbYLnFQMrMwMkUfoM98jGtSx1YHmN5XqT6xJF8txxEaFW6TggBp43oB5JsZETfw?cluster=devnet) · [Close](https://explorer.solana.com/tx/33GgbCRt6BnNNbLX3garkRLtcgAHA97Zh7Md36pZtnnfRsRWEyD5EytvEeiK45XHLJtA91k9UgsRghyTLqBXb5Vn?cluster=devnet) |
| HYPE | [Open](https://explorer.solana.com/tx/2rDmQALPXJCFdd9dTqGC1WBYS3vt6LdHo1WMp57SYkVzYdBtZ36t7SeAvETBAGhortJCgx5QdagpZ9SnVXdxbDW9?cluster=devnet) · [Close](https://explorer.solana.com/tx/4o2skZm8fbct24TcTFSUWpcThgy5PURYfAmknEyxFnSZBYPkspfh8EoBvGHEgNsGXT9HfiEGY1d4jvoNT6etsgKS?cluster=devnet) | [Open](https://explorer.solana.com/tx/5fP8AHSGvyeuHCvoA3NkRsMH7Si8f7if8S7V8Qqv8KZu3rz9QM2Dd64Xpz7JfQ4VQcf51mHJT2JY14f54vcDmL1b?cluster=devnet) · [Close](https://explorer.solana.com/tx/4HtiXUj4UgnnVKpjMPw48rqKo6VeZHTo9zVbptewGiMvnHjruN3L5QF46QNvVv6pgQ4Kf4pihwWGZQ2QTjKSJekV?cluster=devnet) |
| ZEC | [Open](https://explorer.solana.com/tx/oX872mRBaphZJdmeZkF4PpqbUmZxEE9tjHiuNJ5GcJ6342Qknj6VfMLybqfggM2QFHR5zikRcgSUY88afkX35sT?cluster=devnet) · [Close](https://explorer.solana.com/tx/481SBBE345tStX5VWTzYhUjtTmHpQax94fCNThAGCkYNFgiVoYtSpjsbJcYe9TLyUerq7FfcDdFw6PMfPSLJR4jg?cluster=devnet) | [Open](https://explorer.solana.com/tx/32Eh53EV9ov8CR1X7FDqmFLmQX2haEscCDfBHEGviPhNmo5XYfeuS9R9asSUvUCpS9q56JrSmtfpUuNdYE5vdCB3?cluster=devnet) · [Close](https://explorer.solana.com/tx/3oDfiZCmELsvM4zUwiQE6QyJBMnH2kJGtYtccqE7buoZ72AKwLjLEkV1NsR13mABjmB22kCCBn5sBDXB4ffEnPUw?cluster=devnet) |
| GOLD | [Open](https://explorer.solana.com/tx/2KTRssnfht1yrJ7PLyGwdd3vkGwygtxAUhmqT4tuCTt7zHDrwPQHe7snyKGmALS555i7TfsLud3h9UVy1f3Noe3c?cluster=devnet) · [Close](https://explorer.solana.com/tx/2Hdvk4cwbP4FUaxgeQ3szLe18rmaaQdhEKRo2KYARFCBroLvd3yFT2Jd9oGbGFSciQ3ygzgsjwzks1ZDcArdJp1k?cluster=devnet) | [Open](https://explorer.solana.com/tx/3yMw786FshdE5unPgzY4HCWwtskjRTHXm9MPmPQfYE5Di52LXjWUYPCH2ws38fbeEDq7rZu9E2ZhLU5iaPrbAg7A?cluster=devnet) · [Close](https://explorer.solana.com/tx/2AKS8Gj9NGsHLSpXZogYgYbDgzFjW6kUibVov3EeimuRCGEdu9GwPY9SoQMmhELKFefHpgsQCT5k6WrUkX7bhuoj?cluster=devnet) |
| SILVER | [Open](https://explorer.solana.com/tx/45ok6tYvs2LGGECWstD11BDP7tHZsoSTVTUfDNcqHKZk9fup2qbsGxYSciVBeyYSQA17ULH2LSioapADCEpZ5ZDF?cluster=devnet) · [Close](https://explorer.solana.com/tx/PaLt7cBn9pcPAsYLMke2GxjmdukWG5V617DmA55xiBEvfjiWc3uRmg5qp35D4aieoU9qbEx2gPwz5n8XyMTaXRU?cluster=devnet) | [Open](https://explorer.solana.com/tx/4p6U1tJhuXzb3tNWwzZqpNsgTqpR1aC3kXxdgZyBtpsWCtus7WUXQaVG5LmmMjqQhyeQBuJuewERwuA6P8kyrYuc?cluster=devnet) · [Close](https://explorer.solana.com/tx/5LtUc5TYPWW1rR9YDwBFodWmBVAoA3wJYk9AumoytiWqHLFywsaLDZaSEoAcdqjQE4v9HU9VMLw38BTK753SNQWa?cluster=devnet) |
| ANT | [Open](https://explorer.solana.com/tx/kVpm6oYRDHbjngPp8cHnPtrxKSf7Z8Ep9WxrgSPoCXDwLLYzVh6ScwL5iSk1WbRdtSJx6qeWcsCvuDk6VfufrHG?cluster=devnet) · [Close](https://explorer.solana.com/tx/2mU7skujTxqfr7HZtjQkF4NQZpZsvW6Us13ejdkVihaFgu5gG893aVBMHUQT94XkPgq4dcjn1hcpvD6m7rZ7uZDF?cluster=devnet) | [Open](https://explorer.solana.com/tx/5BUsz58PLTU2RCT8HPdHXLKxXJkZ1j2JjT2xqgs7Ka4Xh7Hsu7LkfhPANAcF4bpGjtw3NJECnMtibaSksTeDCff3?cluster=devnet) · [Close](https://explorer.solana.com/tx/5XA9gJEdzAHqugk2nJ3aRaRMraYtvR16wxH6iZyZs51Kjam1bv4f77amZtkfabF4gYY7YoUJwJ2AspkbX3AwxKeB?cluster=devnet) |
| SPCX | [Open](https://explorer.solana.com/tx/WPNghZWZ3sJ7nNwfBU8YhsdGMivqbqVGRUxe1FKcY6NJ6Z1GyCq9SHeG1962RkA3gZB2B2Dqiv7rA4H4qhxmSjk?cluster=devnet) · [Close](https://explorer.solana.com/tx/216YTo37YLKGFtND3fWxgM9S5imv9ihcuSAzjZMzTe8z3h4yvp1VS2aCeYBBLjUtVZL4XEqVNQkoa4DVyBLutT4Z?cluster=devnet) | [Open](https://explorer.solana.com/tx/21EcP6qu1vrY6L9QY6ZiZqK31XMcm8MQEVcNYJfYvxmtZN4PyDjTB8fLWuyaLnJVEDgB7HK35Ak25RNLpW49mmbe?cluster=devnet) · [Close](https://explorer.solana.com/tx/MLX5iMVTDVQT5QaezxXMAkq6oqTBgwDHEQDV2yeWT6bGgwBCmr5FukZcDVDyKkutp6XMkTaUH3sTHGSPQSoaVfD?cluster=devnet) |
| NVDA | [Open](https://explorer.solana.com/tx/2Uv2NFKCfSwWykq2xSGmnVjeuZs1aUot5x8YRpWC2Epm6oiFQ7fk1UWi6vgWfeHtN9jMisG4pZ9yPwjUEfdBSvxR?cluster=devnet) · [Close](https://explorer.solana.com/tx/3uix6k487jZ44swyDVATtEg2vYvC2Z1hjNf73iZn71Sp4gC9aEFoUK5JUjt7Dfc1dVe3ipjWbLSaCT63KERXJwCj?cluster=devnet) | [Open](https://explorer.solana.com/tx/5hJpVcv4fHLGtHkCgmYDtpksmQPARBNMhsCt5Hs9bA67DwVGKWPrKo5perudPFccFb314FXWdiVcpjDRJqNjPxWG?cluster=devnet) · [Close](https://explorer.solana.com/tx/2JSm1hsDZQjSDvjyz5BsRiRBuwDMJLM1vByKkaCwEFZD14YVLmtuxHmBpxoXF7goC7He3nyhiiNadeeiFfZdm7jE?cluster=devnet) |

A second browser acceptance run used the production build of Protect my SOL. The harness interrupted the successful buy response, reloaded the page and recovered the original signature, then waited for finalized inventory to show a negative SOL hedge target before closing. The indexer reconciled forty trades to 99,987.038207 test USDC from 100,000 initially, and six browser-wallet trades to 49.989210 from 50. In both cases the change equaled indexed realized P&L. [Recovered purchase](https://explorer.solana.com/tx/4MwELLZKtULZNRQxFFrn1eHRERK93G3KhyxkUAzVNKXS5qeYEgYKoowRZ4h6aTE7SaKqJnWhXRS8v6SPpXzNam8m?cluster=devnet) · [Browser close](https://explorer.solana.com/tx/3AMUTvwjhA3ue89qizPyqVGgKHC74RnC2yW8gJHWsHprHCgncZGbLG4P9dW2pULdcib3BJZYnLvssjHGP98X6MhR?cluster=devnet)

The earlier boundary test covers zero-spot put redemption and permissionless call-ceiling redemption with signed synthetic observations. [Boundary receipts](README.md#public-devnet-settlement-evidence)

## Pricing and funding

The publisher reads the underlying oracle price and source timestamp from the Rise gateway. Aevra derives the option mark. The devnet model assumes zero drift, a constant annualized volatility over the pricing horizon, and a continuous one-day mark-minus-intrinsic funding period. The call value meets the redemption boundary at its upper strike. The publisher and inventory worker both select volatility using the Phoenix observation’s UTC quarter-hour. Each reads up to 73 completed hourly Phoenix mark closes, giving 72 hourly returns for a complete three-day window. For missing hours or a market closure, the estimator counts one log return across the gap, divided by the square root of the elapsed hours. It takes the sample standard deviation and annualizes with √8,760. A quote requires at least twelve usable returns and a latest candle start less than three hours old at the refresh. After a prolonged closure, ordinary pricing resumes when both the candle history and spot fixing are usable.

The devnet model uses `max(floor, 1.15 × realized volatility + 0.02)` in annualized fractional units. The floor is 0.40 for SOL and 0.35 for the other nine underlyings. These are demonstration parameters. The additive spread is two volatility percentage points. A flat, well-observed SOL market therefore uses 40% model volatility. The adjusted input sets the unskewed option mark and delta. Funding uses that published mark and inventory affects the entry markup separately. Existing positions accrue at the previous mark until the next accepted observation. These marks estimate option value using historical Phoenix data and a maker risk premium. The paper SOL chain labels its separate volatility input `baseline_model`.

The maker starts with a 100 basis point markup over the model mark when its book is flat. It reprices open quantities across calls and puts on the same underlying. A sale that increases absolute delta widens the markup and one that reduces it tightens the markup. Devnet parameters bound the markup to 25–500 basis points before rounding and the maximum payout cap. Each discounted lot in a standing quote must reduce absolute exposure at the sampled inventory. The maker targets at most three open contracts per series and the program checks free collateral at execution. The maker refreshes a quote when capacity changes, the ask falls below the mark, the premium moves more than five basis points, or the remaining validity falls to fifteen seconds and a newer fixing can extend it. Customer closes follow the program's bounded mark and funding rule. Fresh quotes require a fresh Phoenix observation, including for equities and metals. When a reference pauses, funding stops after the last observation's sixty-second validity window and ordinary trading waits for a new fixing. A recorded ceiling stays redeemable.

## Deploy on Railway

See the [runtime verification and program version](README.md#runtime-verification) for the checks that require the revised Pinocchio binary.

The Vite production build, both Railway Docker images, and the API image’s database migration command were verified locally. Use PostgreSQL and the services below. The API and workers use the root Dockerfile. Install the schema once per release with the API pre-deploy command `alembic -c db/alembic/alembic.ini upgrade head`. Set `DATABASE_URL` to Railway PostgreSQL and `DB_AUTO_CREATE=false`. The release does not require Redis for devnet option trades.

| Service | Root and command | Configuration |
| --- | --- | --- |
| Phoenix gateway | `services/phoenix-gateway` Dockerfile and its default command | Private network, port 8091. Set `PHOENIX_GATEWAY_HOST=::` for IPv6 private networking. |
| API | Repository root, `uvicorn api.phoenix_app:app --host 0.0.0.0 --port 8080` | Public HTTPS domain targeting port 8080. Set `CORS_ALLOWED_ORIGINS` to the exact Vercel origin, `DATABASE_URL`, and `PHOENIX_GATEWAY_URL=http://<gateway-private-domain>:8091`. Health path `/health`. |
| Maker and publisher | Repository root, `python -m engine.capped_maker run` | One replica, private gateway URL, devnet RPC and three service-specific keypair variables below. This process also submits ceiling settlements. |
| Finalized indexer and risk | Repository root, `python -m engine.capped_indexer` | PostgreSQL and devnet RPC. The indexer follows finalized SPL transfers through the vault treasury and resumes from its committed cursor. |
| Independent ceiling keeper | Repository root, `python -m engine.capped_maker keeper` | Optional second process for redemption during a maker outage. Only the devnet fee payer and RPC are needed. |

Give the API and workers an `AEVRA_DEVNET_RPC` URL on devnet. The public endpoint is the default. For worker-only services disable the root image's HTTP healthcheck in the host settings and monitor publisher timestamps and the index cursor. All services use the checked-in public manifest. Running `init` is for provisioning a *new* market.

For the maker service set the following Railway secret variables from the corresponding **local** JSON keypair files. These files are under `.keys/phoenix-maker/`, excluded from Git, Docker and Railway upload contexts. Configure the values inside the hosting account.

| Worker secret | Local file | Role |
| --- | --- | --- |
| `AEVRA_PAYER_KEYPAIR` | `worker-payer.json` | Worker fees. Initially funded with 0.1 devnet SOL, top up as needed. Public address `C1SijVSmXoBMn81wRD5PRqwP7BE8EXcXggXa7v2PJArk`. |
| `AEVRA_MAKER_KEYPAIR` | `maker.json` | Firm option quotes, maker capital and the test mint authority. |
| `AEVRA_PUBLISHER_KEYPAIR` | `publisher.json` | Authorized devnet price publications. |

Railway supports private service domains and release-time database migrations. [Private networking](https://docs.railway.com/guides/private-networking) · [Pre-deploy commands](https://docs.railway.com/guides/pre-deploy-command)

## Deploy on Vercel

Use one Vercel project with root directory `frontend/`, framework Vite, build command `bun run build`, and output directory `dist`. The same build serves the homepage at `https://aevra.fun` and opens Trade at `https://app.aevra.fun`. Development and preview deployments use `/` for the homepage and `/app/devnet` for Trade. [Vercel Vite configuration](https://vercel.com/docs/frameworks/frontend/vite)

1. In the Vercel project's **Settings → Domains**, assign both `aevra.fun` and `app.aevra.fun` directly to Production. At the authoritative DNS provider, set the apex (`@`) and subdomain (`app`) records to the exact types and targets Vercel displays for each domain. Check that Vercel verifies both. [Vercel custom domains](https://vercel.com/docs/domains/working-with-domains/add-domain)
2. In the frontend's Production build environment, set `VITE_API_URL` to the public HTTPS origin of the Railway API and `VITE_PRIVY_APP_ID` to the public Privy app ID. If providing `VITE_DEVNET_RPC`, use a browser-accessible devnet endpoint. Redeploy after changing build variables.
3. In Privy **App settings → Domains → Allowed Origins**, add `https://app.aevra.fun`. In the Railway API's `CORS_ALLOWED_ORIGINS`, include the same origin in the comma-separated list and restart the API. [Privy allowed domains](https://docs.privy.io/recipes/react/allowed-domains)

For Helius, set the secret `AEVRA_DEVNET_RPC` to the full devnet HTTPS RPC URL from your Helius dashboard on the Railway API and devnet workers. Locally, supply it in the backend process environment. Aevra already reads market state and prepares transactions through those services. Leave `VITE_DEVNET_RPC` unset to use public Solana devnet for the browser's transaction broadcasts and confirmation checks.

Privy's browser SDK uses the public App ID during wallet login. Restrict the production origin to `https://app.aevra.fun`. For an invite-only devnet, enable **Users → Access Control → Allowlist** in Privy and add approved Solana wallet addresses. Existing users retain access. For public signup, Privy offers CAPTCHA to reduce automated login attempts. [Privy allowlist](https://docs.privy.io/user-management/users/managing-users/allowlist) · [Privy CAPTCHA](https://docs.privy.io/authentication/user-authentication/captcha)

### USDA faucet

Open `/app/devnet/faucet` or choose **Faucet** in the trading desk navigation. Get fee SOL from the [Solana faucet](https://faucet.solana.com/), connect a wallet and mint 1,000 mock USDA. USDA is Aevra’s existing six-decimal devnet collateral mint listed in the manifest. The wallet’s associated token account is also its available trading balance.

The wallet pays transaction fees and first-claim rent for its token account and an eight-byte program-owned receipt. Instruction 8 checks the signing wallet, its canonical receipt and token account, and the Solana clock. The mint and next eligible timestamp update atomically. Another claim becomes valid 86,400 seconds later. The limit applies independently to each wallet.

The public faucet was activated on December 3, 2026. The verified SBPF v3 release has SHA-256 `acd04d1de14e7c081c914ff38db427cf4821236e584290aa7f0126b4d662bbd9`. A claim prepared through the API simulated a 1,000 USDA increase in the receiving wallet on devnet. Both setup transactions finalized. [Program upgrade](https://explorer.solana.com/tx/3dae24mKtnm4N85W4vswffHzgm3S35qfRGP5JPaZyyEY4MhJf1qKDREHuenwX5pXWezaeqH35oajv8GGmVwo1eKT?cluster=devnet) · [Faucet activation](https://explorer.solana.com/tx/2JeX7XFUefPppd23bCwo26tQkKnxtVknumQSG2ZvYHWVDqcT4h6FSHGf9SuAhD2byKue5eXxhH9FtumktbVFNAzr?cluster=devnet)

For a new devnet deployment, deploy the faucet-capable program first, then run the following command from the repository root with the configured maker and devnet fee payer. It simulates setup and a claim before activating issuance. Re-running it reports the active authority.

```sh
python -m engine.capped_maker enable-faucet --payer ~/.config/solana/id.json
```

Activation sets the existing mint authority to a classic SPL Token 1-of-2 multisig containing the original maker and the program’s faucet PDA. The maker retains its operator issuance and authority rotation capability. The API prepares and simulates unsigned claims without holding either signer’s key. The frontend and API must both include the faucet routes.

Confirm a fresh quote, sign the buy, reload, close and check the portfolio receipt. Before broadcast, the browser saves the signature and last valid block height for that wallet. It checks confirmation automatically, backs off when the RPC is busy, and resumes tracking after a reload and reconnect. The operator indexer reconciles finalized fills in PostgreSQL. The paper desk remains accessible at `/app/paper`.

## Terminal verification

The funded desk opens at `/app/devnet`. Portfolio opens at `/app/devnet/portfolio`. The chart shows completed Phoenix perp mark candles, while the reference price shows the latest oracle observation published on devnet. Each executable contract has a maker ask. The chain labels the volatility input as model vol. Open positions accrue funding until settlement.

The production build completed the guided SOL purchase, recovered after an interrupted broadcast reply, displayed finalized maker exposure and closed the position from Portfolio. [Protect purchase](https://explorer.solana.com/tx/BfbWKW9iNLcekGkUzQhRBAUypf5omFUM6YtfxqfuB3tXSvcEhG5Qx4qPnCBnMrKTD8EjTCHye1hanoT2FJnryqq?cluster=devnet) · [Portfolio redemption](https://explorer.solana.com/tx/2NyYL9xA7qG2HEBhtzUPizKVAqaVAtZ4WXV1TsDdzJUPMAxSLYaZfbLTnSWe974MRDVb1fdRLVHXEndmUm5Aspgt?cluster=devnet)

## Reproduce the browser acceptance

Run the migrated API, indexer, maker, and frontend locally. Prepare the dedicated test wallet from the root with `python -m scripts.accept_capped_markets --prepare-browser --payer .keys/phoenix-maker/worker-payer.json`. From `frontend/` run `bun install --frozen-lockfile` and `bun run test:devnet-browser http://127.0.0.1:3000/app/devnet` with Chrome installed. Set `CHECK_LOST_REPLY=1` to drop the first successful broadcast response in the browser harness and recover using the saved signature. The harness uses a local Wallet Standard test signer and expects the build to have no Privy app ID. Set the production Vercel origin for a separate Privy login check after deployment.

## Maker risk

The public desk runs with no external hedge worker. The risk view reports maker option delta in units of each underlying from finalized positions. A sold call normally gives the maker negative delta and a sold put positive delta. A touched call contributes zero. Stale inputs show as unavailable. Entry skew can attract offsetting flow. The maker bears losses if buyers remain on one side. Each position’s escrow covers its contractual maximum even then.

In a public devnet run with one SOL put open, the maker posted the following quotes. The flat-book comparison uses the same Phoenix fixing and option marks as the posted asks. The purchase and subsequent redemption both finalized without an external hedge. [Put purchase](https://explorer.solana.com/tx/gr6YXAsjSL1LbZzam8APhKmr4tFucF3cXw3NgipsKCiBjBvFprbCCRAEwYAFgNeQ2uPNc9kntWZEsWWykq8iQUL?cluster=devnet) · [Repriced maker quotes](https://explorer.solana.com/tx/4JTraa5CtMNb8V8RZ1Pt9PnUfonDzbK7y67Exn8iNgwUMb7icAmYMu7k7WFYPntSAQn8hfP4XDChZtncWTNahDkq?cluster=devnet) · [Redemption](https://explorer.solana.com/tx/511mfaG39i9B2QyRXRQdg6D8niZmpCYsupxSJtsfkRtFg7ZJ12nLmAspPrGFxK1rJ1SvcVAPgj1niqrfziay1LZx?cluster=devnet)

| SOL series | Mark (test USDC) | Flat-book ask | Posted ask | Available contracts |
| --- | ---: | ---: | ---: | ---: |
| Put | 0.689298 | 0.696191 | 0.698122 | 2 |
| Capped call | 0.789298 | 0.797191 | 0.796876 | 1 |

The production browser build also bought a SOL put, displayed the maker’s positive SOL option delta from finalized inventory, and closed the lot. [Browser purchase](https://explorer.solana.com/tx/MFKzac11Y12kc9nV8yfLH3neNmRVhqNqPoBwwZRUXD8u4Lkvx8uMUy1uzbKmudegSfXwaLvrmfATbxQ3Dr9ELAm?cluster=devnet) · [Browser redemption](https://explorer.solana.com/tx/23tTBEtUyXrqD33yhsq67AgdvSCPKYkgZvd9wmWrMtUVYMwAadUtJ3zYeWWHZTZoTr8icyu21oqBe7mW6CZHBbLc?cluster=devnet)

### Optional external hedge pilot

For a compatible **devnet** Phoenix deployment, provision the dedicated subaccount and signer described in the [operator pilot](../../README.md#operator-hedge-pilot). Point the gateway pilot at the same PostgreSQL database as the indexer, set `PHOENIX_PILOT_CAPPED_VAULT` to the manifest vault, and use `bun run pilot follow-book`. Set `PHOENIX_PILOT_SYMBOL` for each market worker (default SOL). For other assets set explicit `PHOENIX_PILOT_MAX_ORDER_UNITS` and `PHOENIX_PILOT_MAX_NET_UNITS` in underlying units. Give each (vault, symbol) its own subaccount. The adapter resolves market metadata, lot size, account exposure, order packet and finalized fill history for the selected symbol. It binds the subaccount to this on-chain inventory source and checks target freshness and previous fills before execution. The pinned Phoenix perp program was absent at its expected address on public devnet during verification. Public perp fills and verification of executable liquidity per market remain open.

The local Phoenix validator fixture finalized a 0.25 SOL opening hedge and an offsetting closing hedge, including fill replay. A separate PostgreSQL gateway test sized an ETH hedge from a finalized-inventory target and cancelled it when the target changed before signing.

## SOL covered-call and cash-secured put pilot

The pilot activated on public devnet on December 4, 2026 (India time). The finalized executable at slot 529117638 matches the SBPF v3 build with SHA-256 `7e6c6a72350a81431ef5bced2bfc016d761f65672116c3c86a6dd911de6b1581`. Each pool has 40 verified SOL strikes from $62.50 to $82.00. Both treasuries started empty. The fee payer spent a net 0.11467235 devnet SOL on the upgrade and provisioning. Unsigned wallet deposits simulated successfully for both assets. [Program upgrade](https://explorer.solana.com/tx/4fnAJpr96h6Pmi3dKiWLoa4VReeVwaDzy1xKHzi1uZ9HDD4VCtmTcMyp7rsoxXbKmq7ZKfof5D1u66GgKcReLBtF?cluster=devnet) · [SOL pool](https://explorer.solana.com/address/DxdwfkEYrMmVEmeXYMGiPaWMT6z1kJgNRouYhw8oQnzD?cluster=devnet) · [USDA pool](https://explorer.solana.com/address/74TJupcppb4GQTh9Tqrj23DfHrG7LvZttV8TfXSCh39Q?cluster=devnet)

The `covered` section of the deployment manifest identifies the original SOL listings and their two share pools. Legacy positions keep their original accounts, cap, funding rules and close instruction. The legacy worker continues to publish SOL observations and quotes zero new size once it loads this manifest.

One call covers one SOL. Strike and spot are micro-USD. Call premium, mark, funding and settlement use wrapped SOL lamports. Gross intrinsic in lamports is `floor(1_000_000_000 × max(spot − strike, 0) / spot)` for positive spot. The holder can redeem the greater of mark and intrinsic after a fresh observation. The program limits the call mark to one SOL and the put mark to the strike in micro-USDA. At purchase the wallet premium and the vault contribution together fund the entire reserve in the same token. The wallet flow wraps the required SOL shortfall. Call proceeds arrive in the wallet’s wrapped SOL token account.

The publisher uses the existing one-day model. Under the model’s zero-rate assumptions, the uncapped dollar call mark is the put mark plus spot minus strike. The publisher converts it into SOL at each fixing. Funding accrues the positive mark-minus-intrinsic spread in that series’ settlement currency, pauses on stale observations and is collected on close up to the gross payout. There are no negative funding credits or buyer debts. There is no expiry or cap touch for new calls. Redemption requires a fresh signed price from the independent publisher. An outage of that publisher delays settlement even though collateral remains escrowed.

LP shares are recorded on chain in nontransferable, wallet-owned balances for each pool. Equity is free collateral plus the sum of each position’s reserve less its current net payout. The deposit instruction checks every live position and its fresh series mark, rounds shares down, and enforces the wallet’s minimum share amount. The devnet pilot allows eight simultaneously open position accounts per pool, each of which can contain multiple contracts, so a full valuation and first-time deposit fit a single legacy transaction. Locked and free capital are tracked in the pool's own mint.

Withdrawals queue in shares and redeem at the share value when processed. Requests are FIFO. The head can cancel their request. Anyone can process the head, with proceeds going to the owner's canonical token account. New fills pause while withdrawals are queued. LPs remain exposed to open claims while queued and may wait indefinitely for collateral. The last share holder must wait until all positions close. Escrow-backed option redemption remains available during the queue.

### Operator entry points

Build the new program and run the LiteSVM tests before upgrading devnet. Build the public release with SBPF v3. After an authorized upgrade, run `python -m engine.covered_maker init --payer <devnet-fee-payer>` with the original desk maker and the same persistent keys directory on every retry. This provisions separate pool treasuries and copies the existing SOL strikes. The operator publishes the manifest only after both sets of listings exist. The original pilot used LP deposits for underwriting.

Distribute the updated manifest to the API, indexer and workers. Run these independent processes:

- `python -m engine.covered_maker publisher` publishes Phoenix-derived spot and mark with the existing publisher key. Give this worker its own funded fee payer so settlement can continue independently of the maker.
- `python -m engine.covered_maker maker` posts standing offers using the maker key. Every fill rechecks free inventory on chain.
- `python -m engine.covered_maker keeper` handles eligible LP redemptions using only a fee payer. Wallets with legacy shares or a queued request can manage withdrawals in Portfolio.
- The existing capped-market worker and finalized indexer continue to serve legacy positions. The indexer follows both additional treasuries when the pilot is active.

## Multi-market maker inventory

The `prop_pools` manifest entries identify the new maker-owned call and put pools. Each market has its own publisher signing key and USDA put reserve. Calls use the market’s underlying SPL mint. Only the desk maker can move free inventory. A position holds its entire payout reserve until close. New fills check the projected 85% utilization ceiling and eight-position limit on chain. Redemption still requires a fresh publisher observation.

Use `python -m engine.covered_maker init-prop --payer <devnet-fee-payer> --sol-inventory 10` to provision the five-market pilot. Reuse the original desk maker and persistent keys directory on every retry. Setup funds a new pool atomically and skips existing inventory on retry. The USDA faucet uses its original wallet receipt. Mock underlying faucets have independent receipts. Each allows one grant per wallet per rolling 24 hours and 100 grants per mint per UTC day.

### Always-on devnet workers

Apply `alembic -c db/alembic/alembic.ini upgrade head` on the API database before the rollout. Use the repository root for each Railway service. Select the matching config file under `/deploy/railway/`. The maker exposes private HTTP on port 8092. Leave its public domain unset. Give the API and workers the same release manifest and database. Set the private `AEVRA_DEVNET_RPC` on the API and workers. The program and genesis are pinned to devnet. Keep the gateway and finalized indexer running.

| Service | Role-specific configuration | Behavior |
| --- | --- | --- |
| mark-publisher | `AEVRA_PAYER_KEYPAIR`, `AEVRA_PUBLISHER_{SYMBOL}_KEYPAIR` for all five markets, legacy SOL `AEVRA_PUBLISHER_KEYPAIR`, `PHOENIX_GATEWAY_URL` | Calibrates from Phoenix candles each quarter hour and posts settlement observations on an 18-second schedule. Legacy pools with open positions continue to receive their original oracle fixing. |
| covered-maker | `AEVRA_MAKER_KEYPAIR` | Signs the quote and position open together when the buyer submits a reviewed order. The buyer pays the network fee. |
| fee-refill | Public `AEVRA_FEE_PAYER_ADDRESS` and service-only `AEVRA_TREASURY_KEYPAIR` or mounted `AEVRA_TREASURY_KEYPAIR_PATH` | Checks finalized native SOL every 15 seconds. Below 0.5 SOL it transfers 1 SOL. It keeps 1 SOL in treasury. With insufficient reserve or no treasury signer it requests a devnet airdrop, backing off for ten minutes. |

Use service-specific signer secrets. The default refill destination is `C1SijVSmXoBMn81wRD5PRqwP7BE8EXcXggXa7v2PJArk`. The treasury is pinned to `39P9EFhgC1dFyovm6LcErh1g2hcWrse55PEjGHmUUWtu`. The mark publisher checks that its payer matches the refill address. To seed the fee payer to 5 native SOL, run the one-time command `python -m engine.covered_workers seed-fees` with the refill service configuration. Orderly cutover matters. Stop the combined `covered_maker bot` and its old publisher/maker loops before enabling replacement signers or funding their payer. Keep the legacy withdrawal keeper and separate capped-market services as required.

Deploy the mark publisher and private maker first. On the public API, set `AEVRA_RFQ_URL=http://covered-maker.railway.internal:8092` using the maker service’s private hostname. Release the matching frontend so orders include the reviewed maximum premium. Browsing reads indicative asks from published marks and current reserves. Order preparation checks calibration, recomputes the ask and simulates the complete transaction. The maker and buyer sign the same transaction. On the existing public program, competing fills on the same strike revision can require a new review. An owned position can close through the public API while the maker is offline if its settlement mark is fresh.

The local release adds instruction 16 for concurrent maker-signed orders. Each transaction binds the buyer, maker, series, position, exact premium and quantity. The offer lasts up to 30 seconds and ends no later than its source observation’s freshness deadline. Execution rechecks the current settlement floor, pool inventory and position limits. The series is read-only for this instruction. After upgrading the program and updating the finalized indexer, set `AEVRA_ATOMIC_RFQ=1` on the private maker to use it. Leaving the flag unset selects the existing quote-and-open instructions.

To return to standing quotes, unset `AEVRA_RFQ_URL` and run `python -m engine.covered_workers covered-maker` with its dedicated fee payer and maker authority. In that mode the browser can request a refresh through `POST /api/quote/refresh`.

The deployed settlement instruction needs a Phoenix fixing and an option value per strike. Publication is batched and uses the normal base fee, with zero priority tip. Its cost depends on transaction and signature counts. The refill service journals signed transfers before broadcast so it can replay the same signature after a lost response. A finite reserve, a rate-limited faucet or an unavailable price feed can still interrupt service. Check confirmed observation age, executable size, fee-payer balance and refill logs during acceptance.

### Public devnet verification, December 4, 2026

The five-market release matched SHA-256 `d684626e681d9a95d905639f342a6eaace6b6b7621fe943f130aa7d773a89f91` on chain. The initial call inventories were 10 wSOL, 2 tBTC and 10 each of mETH, mGOLD and mNVDA. BTC puts started with 1,000,000 mock USDA. Each other put pool started with 50,000. The CLI fee payer used 10 devnet SOL for inventory and 0.143233025 devnet SOL net for deployment, rent and provisioning. [Program upgrade](https://explorer.solana.com/tx/FYQXboGPjJsobedK9XauJsGChoVEF2DmniaWEufzZdSo9y2V4cVndsZhK5JDHJdz3C9PwXWNTQk6jq5J6K297T2?cluster=devnet)

The separate tester wallet claimed USDA and tBTC, opened and closed all four positions, and accrued funding in each. Each row shows one contract. The buyer payout and the return to free inventory sum to the reserve in the same token.

| Contract | Reserve | Buyer payout | Returned to maker |
| --- | ---: | ---: | ---: |
| [BTC call](https://explorer.solana.com/tx/2CvdPPmMx8ouv4H7PWTqBwqMKmpPWdBaXhbx6NTRp7fR2Yo9NhYv953m2fKEdQD7G62WZo4j5Zjw7SMLC2SA7hsp?cluster=devnet) | 1.00000000 tBTC | 0.03431175 | 0.96568825 |
| [BTC put](https://explorer.solana.com/tx/3LtKjDXM4iKaGAR8HBYEvGMaxGUPYvVsZF6QMwCEn5MZHUpLNyVkDNNQKVnNptapKnSjz3LkkpRxiMvp2fcCeCva?cluster=devnet) | 51000.000000 USDA | 850.832998 | 50149.167002 |
| [SOL call](https://explorer.solana.com/tx/47F9hKdpHwX27C9kXFV6yvMnVgrS4jqPFawiTiqEcaCn9Zp7j1NZokda8ziLPAzbs1X9tsSVCUhAPAbYLxrMqCyk?cluster=devnet) | 1.000000000 wSOL | 0.009176316 | 0.990823684 |
| [SOL put](https://explorer.solana.com/tx/41sfPcV6yJmnF9tEy2ykNrTdbm2cXa9Js3VML5EbGcKF4H3sR2CXozYH9FA4xchJKrcU75z486esBRidAMTAr956?cluster=devnet) | 66.000000 USDA | 1.429183 | 64.570817 |
