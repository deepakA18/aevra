import {
  createPhoenixClient,
  PHOENIX_PROGRAM_ADDRESS,
  Side,
  symbol,
  type Authority,
} from "@ellipsis-labs/rise";
import {
  address,
  appendTransactionMessageInstruction,
  assertIsSignatureBytes,
  assertIsTransactionWithinSizeLimit,
  compileTransaction,
  createSolanaRpc,
  createTransactionMessage,
  getBase64EncodedWireTransaction,
  getPublicKeyFromAddress,
  getSignatureFromTransaction,
  pipe,
  setTransactionMessageFeePayer,
  setTransactionMessageLifetimeUsingBlockhash,
  signature,
  verifySignature,
} from "@solana/kit";
import { createSnapshotReader } from "./market-data";
import { DEVNET_GENESIS, devnetApiUrl, verifyDevnetRpc } from "./devnet";
import { SupersededHedge } from "./pilot";
import type { Execution, PilotOrder, PilotVenue, SignedOrder } from "./pilot";

function required(name: string) {
  const value = process.env["PHOENIX_PILOT_" + name];
  if (!value) throw new Error("Missing PHOENIX_PILOT_" + name);
  return value;
}
// Small SOL pilot defaults calibrated from the December 1 Phoenix market sample.
const defaultLimits = {
  MAX_ORDER_SOL: "0.25",
  MAX_NET_SOL: "1",
  MAX_COLLATERAL_USDC: "160",
  SLIPPAGE_BPS: "10",
} as const;

function limitValue(name: keyof typeof defaultLimits) {
  return process.env["PHOENIX_PILOT_" + name] ?? defaultLimits[name];
}
function positive(name: keyof typeof defaultLimits) {
  const value = Number(limitValue(name));
  if (!Number.isFinite(value) || value <= 0)
    throw new Error("Invalid pilot limit " + name);
  return value;
}
function units(value: string, decimals: number) {
  if (!/^\d+(?:\.\d+)?$/.test(value))
    throw new Error("Expected a decimal amount");
  const [whole, fraction = ""] = value.split(".");
  if (fraction.length > decimals || whole.length > 18)
    throw new Error("Amount exceeds precision");
  return BigInt(whole + fraction.padEnd(decimals, "0"));
}
function cap(name: keyof typeof defaultLimits, decimals: number) {
  const amount = units(limitValue(name), decimals);
  if (amount === 0n) throw new Error("Pilot cap must be positive: " + name);
  return amount;
}
function index(name: string) {
  const value = Number(required(name));
  if (!Number.isSafeInteger(value) || value < 0 || value > 255)
    throw new Error("Invalid " + name);
  return value;
}

export function pilotLimits(asset = "SOL") {
  const maxOrder = asset === "SOL" ? cap("MAX_ORDER_SOL", 9) : units(required("MAX_ORDER_UNITS"), 9),
    maxNet = asset === "SOL" ? cap("MAX_NET_SOL", 9) : units(required("MAX_NET_UNITS"), 9);
  const maxCash = cap("MAX_COLLATERAL_USDC", 6),
    slippage = positive("SLIPPAGE_BPS");
  if (!Number.isInteger(slippage) || slippage >= 10_000 || maxOrder <= 0n || maxOrder > maxNet)
    throw new Error("Invalid pilot configuration");
  return { maxOrder, maxNet, maxCash, slippage };
}

export function createPilotVenue() {
  if (process.env.PHOENIX_PILOT_ENABLED !== "true")
    throw new Error("Operator pilot is disabled");
  const apiUrl = devnetApiUrl(process.env.PHOENIX_DEVNET_API_URL ?? "");
  const rpcUrl = required("RPC_URL");
  const authority = address(required("AUTHORITY")) as Authority;
  const signer = address(required("SIGNER")) as Authority;
  const signerSocket = required("SIGNER_SOCKET");
  const genesis = DEVNET_GENESIS;
  if ((process.env.PHOENIX_PILOT_GENESIS_HASH ?? genesis) !== genesis)
    throw new Error("Aevra requires Solana devnet");
  const traderPdaIndex = index("PDA_INDEX"),
    traderSubaccountIndex = index("SUBACCOUNT_INDEX");
  const asset = process.env.PHOENIX_PILOT_SYMBOL ?? "SOL";
  if (!["BTC","ETH","SOL","HYPE","ZEC","GOLD","SILVER","ANT","SPCX","NVDA"].includes(asset) ||
      (asset !== "SOL" && !process.env.PHOENIX_PILOT_CAPPED_VAULT))
    throw new Error("Unsupported pilot market or missing capped vault");
  const { maxOrder, maxNet, maxCash, slippage } = pilotLimits(asset);
  if (!signerSocket.startsWith("/"))
    throw new Error("Invalid pilot signer socket");
  const scope = [
    genesis,
    authority,
    traderPdaIndex,
    traderSubaccountIndex,
  ].join("/");
  const client = createPhoenixClient({
    apiUrl,
    rpcUrl,
    ws: false,
    // Resolve instruction accounts from the very cluster whose genesis we check.
    exchangeMetadata: {
      priority: "rpc",
      api: { enabled: false },
      rpc: { enabled: true, url: rpcUrl },
    },
  });
  const rpc = createSolanaRpc(rpcUrl);
  const snapshot = createSnapshotReader(apiUrl, Date.now, asset);

  async function network() {
    await verifyDevnetRpc(rpc);
  }

  async function accountRisk() {
    await network();
    const [state, slot] = await Promise.all([
      client.api
        .traders()
        .getTraderStateSnapshot(authority, { traderPdaIndex }),
      rpc.getSlot({ commitment: "confirmed" }).send(),
    ]);
    const account = state.snapshot.subaccounts.find(
      (a) => a.subaccountIndex === traderSubaccountIndex,
    );
    if (
      !account ||
      state.authority !== authority ||
      state.traderPdaIndex !== traderPdaIndex ||
      Math.abs(Number(slot) - state.slot) > 32
    )
      throw new Error("Trader snapshot unavailable");
    return { account, slot: state.slot };
  }

  type Account = Awaited<ReturnType<typeof accountRisk>>["account"];
  function assetPosition(acct: Account) {
    return BigInt(
      acct.positions.find((p) => p.symbol === asset)?.basePositionLots ?? "0",
    );
  }
  function healthy(acct: Account) {
    const cash = BigInt(acct.collateral);
    return (
      cash > 0n &&
      cash <= maxCash &&
      acct.margin?.riskState === "healthy" &&
      acct.margin.riskTier === "safe" &&
      !acct.spotCollaterals?.some((c) => BigInt(c.balance) !== 0n) &&
      !acct.escrowRequests?.length &&
      !acct.orders.length &&
      !acct.triggers.length &&
      !acct.splines.length &&
      !acct.positions.some(
        (p) => p.symbol !== asset && BigInt(p.basePositionLots) !== 0n,
      )
    );
  }

  function lotNanos() {
    const decimals = client.exchange.market(asset)?.baseLotsDecimals;
    if (
      decimals === undefined ||
      !Number.isInteger(decimals) ||
      decimals < 0 ||
      decimals > 9
    )
      throw new Error("Unsupported market lot size");
    return 10n ** BigInt(9 - decimals);
  }

  async function prepare(
    order: PilotOrder,
    lastFillSlot: number,
  ): Promise<SignedOrder> {
    const qty = Number(order.quantity);
    const requested = units(order.quantity, 9);
    if (requested <= 0n || requested > maxOrder)
      throw new Error("Order size exceeds the pilot cap");
    const [market, { account: acct, slot }, lifetime] = await Promise.all([
      snapshot(),
      accountRisk(),
      rpc.getLatestBlockhash({ commitment: "confirmed" }).send(),
      client.exchange.ready(),
    ]);
    const listing = client.exchange.market(asset);
    if (!listing || slot <= lastFillSlot)
      throw new Error("Market or trader snapshot unavailable");
    if (!healthy(acct))
      throw new Error(
        "Dedicated healthy market account within pilot caps required",
      );
    const positionLots = assetPosition(acct);
    if (
      order.expectedLots !== undefined &&
      positionLots !== BigInt(order.expectedLots)
    )
      throw new SupersededHedge("Pilot position changed since hedge sizing");
    const direction = order.side === "buy" ? 1 : -1;
    const limit =
      market.oracle_price_usd * (1 + (direction * slippage) / 10_000);
    const packet = await client.orderPackets.buildMarketOrderPacket({
      symbol: asset,
      side: direction > 0 ? Side.Bid : Side.Ask,
      baseUnits: order.quantity,
      priceLimitUsd: limit.toFixed(9),
      clientOrderId: BigInt("0x" + order.id.replaceAll("-", "")),
    });
    const lotSize = lotNanos();
    const projectedNet =
      (positionLots + BigInt(direction) * packet.numBaseLots) * lotSize;
    if (
      packet.numBaseLots <= 0n ||
      packet.numBaseLots * lotSize !== requested ||
      projectedNet > maxNet ||
      projectedNet < -maxNet
    )
      throw new Error(
        "Quantity misses lot precision or exceeds the net position limit",
      );
    const previousSize = Math.abs(Number(positionLots * lotSize)) / 1e9;
    const resultingSize = Math.abs(Number(projectedNet)) / 1e9;
    const effectiveCollateral = Number(acct.margin?.effectiveCollateral.ui);
    if (
      resultingSize > previousSize &&
      !(
        resultingSize * Math.max(limit, market.oracle_price_usd) <=
        effectiveCollateral
      )
    )
      throw new Error("Net hedge notional exceeds effective collateral");
    if (
      resultingSize > previousSize &&
      !(Number(acct.margin?.withdrawableQuoteCollateral.ui) >= qty * limit)
    )
      throw new Error("Insufficient available collateral for pilot order");
    const trader = await client.pda.getTraderAddress({
      authority,
      traderPdaIndex,
      subaccountIndex: traderSubaccountIndex,
    });
    const ix = await client.ixs.placeMarketOrder({
      authority,
      positionAuthority: signer,
      symbol: symbol(asset),
      traderPdaIndex,
      traderSubaccountIndex,
      orderPacket: packet,
    });
    if (
      ix.programAddress !== PHOENIX_PROGRAM_ADDRESS ||
      !ix.accounts.some((a) => a.address === trader)
    )
      throw new Error("Unexpected Phoenix order instruction");
    // v0 matches the venue's transaction builders and permits local validator tests.
    const tx = compileTransaction(
      pipe(
        createTransactionMessage({ version: 0 }),
        (m) => setTransactionMessageFeePayer(signer, m),
        (m) => setTransactionMessageLifetimeUsingBlockhash(lifetime.value, m),
        (m) => appendTransactionMessageInstruction(ix, m),
      ),
    );
    assertIsTransactionWithinSizeLimit(tx);
    if (Object.keys(tx.signatures).length !== 1 || !(signer in tx.signatures))
      throw new Error("Unexpected transaction signer set");
    const simulated = await rpc
      .simulateTransaction(getBase64EncodedWireTransaction(tx), {
        encoding: "base64",
        commitment: "confirmed",
        sigVerify: false,
      })
      .send();
    if (simulated.value.err)
      throw new Error("Phoenix order simulation rejected");
    const response = await fetch("http://localhost/sign-phoenix-order", {
      unix: signerSocket,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      redirect: "error",
      signal: AbortSignal.timeout(5000),
      body: JSON.stringify({
        scope,
        id: order.id,
        side: order.side,
        quantity: order.quantity,
        signer,
        symbol: asset,
        message_base64: Buffer.from(tx.messageBytes).toString("base64"),
      }),
    });
    if (!response.ok) throw new Error("Restricted signer declined the order");
    const bytes = Buffer.from(
      (await response.json()).signature_base64,
      "base64",
    );
    assertIsSignatureBytes(bytes);
    if (
      !(await verifySignature(
        await getPublicKeyFromAddress(signer),
        bytes,
        tx.messageBytes,
      ))
    )
      throw new Error("Invalid signer response");
    const signed = { ...tx, signatures: { [signer]: bytes } };
    return {
      signature: getSignatureFromTransaction(signed),
      wire: getBase64EncodedWireTransaction(signed),
      resultingLots: (projectedNet / lotSize).toString(),
      expiresHeight: lifetime.value.lastValidBlockHeight.toString(),
      lots: packet.numBaseLots.toString(),
      trader,
    };
  }

  async function inspect(order: PilotOrder, signed: SignedOrder) {
    await network();
    const {
      value: [status],
    } = await rpc
      .getSignatureStatuses([signature(signed.signature)], {
        searchTransactionHistory: true,
      })
      .send();
    if (!status) {
      const height = await rpc
        .getBlockHeight({ commitment: "finalized" })
        .send();
      return height > BigInt(signed.expiresHeight)
        ? ("unknown" as const)
        : ("pending" as const);
    }
    if (status.confirmationStatus !== "finalized") return "unknown" as const;
    if (status.err) return "failed" as const;
    // Successful full-size IOC must match the exact signed transaction in the venue history.
    const fills = new Map<string, Execution["fills"][number]>();
    let cursor: string | undefined;
    for (;;) {
      const page = await client.api
        .trades()
        .getTraderTradeHistoryV2(signed.trader, {
          marketSymbol: asset,
          limit: 100,
          cursor,
        });
      for (const fill of page.data) {
        if (
          fill.signature !== signed.signature ||
          BigInt(fill.slot) !== status.slot ||
          fill.liquidity !== "taker" ||
          fill.tradeType !== "market" ||
          fill.traderPdaIndex !== traderPdaIndex ||
          fill.subaccountIndex !== traderSubaccountIndex ||
          fill.marketSymbol !== asset
        )
          continue;
        const id = [
          fill.slot,
          fill.slotIndex,
          fill.instructionIndex,
          fill.eventIndex,
        ].join("/");
        fills.set(id, {
          id,
          lots: fill.baseLotsDelta,
          price: fill.price,
          fee: fill.fees,
        });
      }
      if (
        !page.hasMore ||
        !page.nextCursor ||
        page.data.some((f) => BigInt(f.slot) < status.slot)
      )
        break;
      if (cursor === page.nextCursor)
        throw new Error("Venue history cursor did not advance");
      cursor = page.nextCursor;
    }
    const net = [...fills.values()].reduce(
      (sum, f) => sum + BigInt(f.lots),
      0n,
    );
    if (net !== BigInt(signed.lots) * (order.side === "buy" ? 1n : -1n))
      return "unknown" as const;
    return { slot: Number(status.slot), fills: [...fills.values()] };
  }
  const venue: PilotVenue = {
    prepare,
    inspect,
    async broadcast(signed) {
      await network();
      const observed = await rpc
        .sendTransaction(
          signed.wire as ReturnType<typeof getBase64EncodedWireTransaction>,
          {
            encoding: "base64",
            preflightCommitment: "confirmed",
            maxRetries: 0n,
          },
        )
        .send();
      if (observed !== signed.signature)
        throw new Error("RPC signature mismatch");
    },
  };
  return {
    venue,
    asset,
    scope,
    close: () => client.dispose(),
    async hedgeAccount() {
      const [{ account, slot }] = await Promise.all([
        accountRisk(),
        client.exchange.ready(),
      ]);
      return {
        slot,
        positionLots: assetPosition(account),
        lotNanos: lotNanos(),
        maxNet,
        maxOrder,
        collateral: BigInt(account.collateral),
        healthy: healthy(account),
      };
    },
    async risk() {
      const { account, slot } = await accountRisk();
      return {
        scope,
        slot,
        quote_collateral_micro: account.collateral,
        margin: account.margin ?? null,
        positions: account.positions.map((p) => ({
          symbol: p.symbol,
          base_lots: p.basePositionLots,
        })),
        max_order_lamports: maxOrder.toString(),
        max_net_lamports: maxNet.toString(),
        max_collateral_micro: maxCash.toString(),
        oracle_slippage_bps: slippage,
      };
    },
  };
}
