import { SQL } from "bun";

export type HedgeAccount = {
  slot: number;
  positionLots: bigint;
  lotNanos: bigint;
  maxNet: bigint;
  maxOrder: bigint;
  collateral: bigint;
  healthy: boolean;
};

// Quantize toward zero, so the order never overshoots the marked option delta.
export function hedgeSize(target: bigint, acct: HedgeAccount) {
  const capped = target > acct.maxNet ? acct.maxNet : target < -acct.maxNet ? -acct.maxNet : target;
  const gap = capped / acct.lotNanos - acct.positionLots;
  const maxLots = acct.maxOrder / acct.lotNanos;
  const lots = gap > maxLots ? maxLots : gap < -maxLots ? -maxLots : gap;
  const nanos = (lots < 0n ? -lots : lots) * acct.lotNanos;
  return {
    side: lots < 0n ? "sell" : "buy",
    quantity:
      (nanos / 1000000000n).toString() +
      ("." + (nanos % 1000000000n).toString().padStart(9, "0"))
        .replace(/0+$/, "")
        .replace(/\.$/, ""),
  };
}

export function currentMark(source: number) {
  const age = Date.now() - source;
  return age >= 0 && age <= 60_000;
}

// A single bound SOL book supplies targets. No public paper table is read.
export async function queueBookHedge(db: SQL, scope: string, account: HedgeAccount, cappedVault?: string, asset = "SOL") {
  return db.begin(async (tx) => {
    await tx`SELECT pg_advisory_xact_lock(hashtextextended(${scope}, 0))`;
    if (cappedVault) {
      const privateBook = await tx`SELECT 1 FROM phoenix_pilot_book.book WHERE scope=${scope}`;
      if (privateBook.length) throw new Error("Use a dedicated subaccount for the on-chain maker");
      await tx`INSERT INTO aevra_devnet_hedge_binding(scope,vault,symbol) VALUES(${scope},${cappedVault},${asset}) ON CONFLICT(scope) DO NOTHING`;
    }
    const [binding] = await tx`SELECT vault,symbol FROM aevra_devnet_hedge_binding WHERE scope=${scope}`;
    if ((binding?.vault ?? undefined) !== cappedVault || (binding && binding.symbol !== asset)) throw new Error("Hedge subaccount bound to another inventory source");
    const [book] = cappedVault
      ? await tx`SELECT source_ms,target AS target_sol,(target*1000000000)::bigint::text AS nanos
                FROM aevra_devnet_targets WHERE vault=${cappedVault} AND symbol=${asset} AND target IS NOT NULL FOR UPDATE`
      : await tx`SELECT source_ms,target_sol,(target_sol*1000000000)::bigint::text AS nanos FROM phoenix_pilot_book.book
                WHERE symbol='SOL' AND scope=${scope} FOR UPDATE`;
    if (!book) throw new Error("No usable option inventory target");
    const [prior] =
      await tx`SELECT (execution->>'slot')::bigint AS slot, signed->>'resultingLots' AS position
        FROM phoenix_pilot_order WHERE scope=${scope} AND state='confirmed' ORDER BY slot DESC LIMIT 1`;
    if (
      prior &&
      (account.slot <= Number(prior.slot) ||
        (prior.position != null && BigInt(prior.position) !== account.positionLots))
    )
      return null;
    const state = await tx`INSERT INTO phoenix_pilot_book.venue_state
        (scope,observed_ms,slot,position_nanos,max_net_nanos,collateral_micro,healthy)
        VALUES (${scope},${Date.now()},${account.slot},${account.positionLots * account.lotNanos},
           ${account.maxNet},${account.collateral},${account.healthy})
        ON CONFLICT (scope) DO UPDATE SET observed_ms=excluded.observed_ms, slot=excluded.slot,
           position_nanos=excluded.position_nanos,max_net_nanos=excluded.max_net_nanos,
           collateral_micro=excluded.collateral_micro,healthy=excluded.healthy
           WHERE venue_state.slot <= excluded.slot RETURNING slot`;
    if (!state.length || !account.healthy || !currentMark(Number(book.source_ms))) return null;
    const [open] = await tx`SELECT id FROM phoenix_pilot_order
        WHERE scope=${scope} AND state IN ('queued','signed','unknown')`;
    if (open) return open.id as string;
    const size = hedgeSize(BigInt(book.nanos), account);
    if (size.quantity === "0") return null;
    const id = crypto.randomUUID();
    await tx`INSERT INTO phoenix_pilot_order (id,scope,side,quantity,state)
       VALUES(${id},${scope},${size.side},${size.quantity},'queued')`;
    await tx`INSERT INTO phoenix_pilot_book.hedge_plan(id,source_ms,target_sol,position_lots,lot_nanos)
       VALUES(${id},${book.source_ms},${book.target_sol},${account.positionLots.toString()},${account.lotNanos})`;
    return id;
  });
}
