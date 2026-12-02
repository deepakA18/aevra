// The operator pilot runs as a separate process and has no public HTTP routes.
import { SQL } from "bun";
import { currentMark } from "./pilot-book";

export type PilotOrder = {
  id: string;
  side: "buy" | "sell";
  quantity: string;
  expectedLots?: string;
};
export type SignedOrder = {
  signature: string;
  wire: string;
  expiresHeight: string;
  resultingLots?: string;
  lots: string;
  trader: string;
};
export type Execution = {
  slot: number;
  fills: { id: string; lots: string; price: string; fee: string }[];
};
export class SupersededHedge extends Error {}

export interface PilotVenue {
  prepare(order: PilotOrder, lastFillSlot: number): Promise<SignedOrder>;
  broadcast(signed: SignedOrder): Promise<void>;
  inspect(
    order: PilotOrder,
    signed: SignedOrder,
  ): Promise<"pending" | "unknown" | "failed" | Execution>;
}

export async function registerOrder(db: SQL, scope: string, order: PilotOrder) {
  if (
    !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(order.id) ||
    !["buy", "sell"].includes(order.side) ||
    !/^(0|[1-9]\d{0,8})(\.\d{1,9})?$/.test(order.quantity) ||
    Number(order.quantity) <= 0
  )
    throw new Error("Invalid order ID, side or SOL quantity");
  // Only one unresolved order per signer/subaccount. Concurrent operators
  // cannot size two orders from the same pre-fill account snapshot.
  const [row] = await db`INSERT INTO phoenix_pilot_order(id,scope,side,quantity,state)
    VALUES(${order.id},${scope},${order.side},${order.quantity},'queued')
    ON CONFLICT(id) DO UPDATE SET id=excluded.id
    RETURNING scope,side,quantity`;
  if (row.scope !== scope || row.side !== order.side || row.quantity !== order.quantity)
    throw new Error("Order ID already belongs to a different request");
}

export async function processOrder(db: SQL, scope: string, id: string, venue: PilotVenue) {
  const row = await db.begin(async (tx) => {
    const [order] =
      await tx`SELECT * FROM phoenix_pilot_order WHERE id=${id} AND scope=${scope} FOR UPDATE`;
    if (!order) throw new Error("Unknown pilot order");
    if (order.state === "queued") {
      const [prior] = await tx`SELECT COALESCE(MAX((execution->>'slot')::bigint),0) AS slot
        FROM phoenix_pilot_order WHERE scope=${scope} AND state='confirmed'`;
      const [plan] =
        await tx`SELECT position_lots,target_sol FROM phoenix_pilot_book.hedge_plan WHERE id=${id}`;
      if (plan) {
        const [binding] = await tx`SELECT vault,symbol FROM aevra_devnet_hedge_binding WHERE scope=${scope}`;
        const [mark] = binding
          ? await tx`SELECT source_ms,target AS target_sol FROM aevra_devnet_targets
                WHERE symbol=${binding.symbol} AND vault=${binding.vault} AND target IS NOT NULL FOR UPDATE`
          : await tx`SELECT source_ms, target_sol FROM phoenix_pilot_book.book
           WHERE symbol='SOL' AND scope=${scope} FOR UPDATE`;
        if (!mark || !currentMark(Number(mark.source_ms)) || plan.target_sol !== mark.target_sol) {
          await tx`UPDATE phoenix_pilot_order SET state='cancelled' WHERE id=${id}`;
          return { ...order, state: "cancelled" };
        }
        order.expectedLots = plan.position_lots;
      }
      let signed: SignedOrder;
      try {
        signed = await venue.prepare(order, Number(prior.slot));
      } catch (error) {
        if (!(error instanceof SupersededHedge)) throw error;
        await tx`UPDATE phoenix_pilot_order SET state='cancelled' WHERE id=${id}`;
        return { ...order, state: "cancelled" };
      }
      // A sign-only signer cannot submit. Commit the exact bytes and the
      // signature before the first RPC send, including across a process crash.
      await tx`UPDATE phoenix_pilot_order SET signed=${tx.json(signed)}, state='signed' WHERE id=${id}`;
      return { ...order, state: "signed", signed };
    }
    return order;
  });
  if (row.state === "confirmed" || row.state === "failed" || row.state === "cancelled")
    return row.state as string;
  const status = await venue.inspect(row, row.signed);
  if (status === "pending") {
    if (row.state === "signed") await venue.broadcast(row.signed);
    return row.state as string;
  }
  const state = typeof status === "object" ? "confirmed" : status;
  const updated =
    await db`UPDATE phoenix_pilot_order SET state=${state}, execution=${typeof status === "object" ? db.json(status) : null}
    WHERE id=${id} AND state IN ('signed','unknown') RETURNING state`;
  if (updated.length) return state;
  const [terminal] =
    await db`SELECT state FROM phoenix_pilot_order WHERE id=${id} AND scope=${scope}`;
  return terminal.state as string;
}
