import { SQL } from "bun";
import { processOrder, registerOrder } from "./pilot";
import { queueBookHedge } from "./pilot-book";
import { createPilotVenue } from "./pilot-venue";

const [command, id, side, quantity] = process.argv.slice(2);
if (
  !(
    id ||
    command === "work" ||
    command === "follow-book" ||
    command === "sync-book" ||
    command === "risk"
  ) ||
  !["queue", "reconcile", "status", "cancel", "work", "follow-book", "sync-book", "risk"].includes(
    command,
  )
)
  throw new Error(
    "Usage: pilot queue UUID buy|sell SOL, pilot reconcile UUID, pilot cancel UUID, pilot status UUID, pilot work, pilot follow-book, pilot sync-book or pilot risk",
  );
const database = process.env.PHOENIX_PILOT_DATABASE_URL;
if (!database) throw new Error("Missing PHOENIX_PILOT_DATABASE_URL");
const pilot = createPilotVenue();
const db = new SQL(database);
try {
  const [binding] = await db`SELECT vault,symbol FROM aevra_devnet_hedge_binding WHERE scope=${pilot.scope}`;
  if (binding && (binding.vault !== process.env.PHOENIX_PILOT_CAPPED_VAULT || binding.symbol !== pilot.asset))
    throw new Error("This subaccount is bound to another maker or market");
  if (!binding && process.env.PHOENIX_PILOT_CAPPED_VAULT) {
    const pending=await db`SELECT 1 FROM phoenix_pilot_order WHERE scope=${pilot.scope} AND state IN ('queued','unknown','signed')`;
    if (pending.length || !["risk","sync-book","follow-book"].includes(command))
      throw new Error("Reconcile earlier orders before binding the dedicated market subaccount");
  }
  if (command === "risk") {
    console.log(JSON.stringify(await pilot.risk()));
  } else if (command === "sync-book") {
    console.log((await queueBookHedge(db, pilot.scope, await pilot.hedgeAccount(), process.env.PHOENIX_PILOT_CAPPED_VAULT, pilot.asset)) ?? "balanced");
  } else if (command === "queue") {
    if (side !== "buy" && side !== "sell") throw new Error("Choose buy or sell");
    await registerOrder(db, pilot.scope, { id, side, quantity });
  } else if (command === "work" || command === "follow-book") {
    let running = true;
    process.once("SIGTERM", () => {
      running = false;
    });
    process.once("SIGINT", () => {
      running = false;
    });
    while (running) {
      const [open] =
        await db`SELECT id FROM phoenix_pilot_order WHERE scope=${pilot.scope} AND state IN ('queued','signed','unknown')`;
      if (!open && command === "follow-book") {
        try {
          await queueBookHedge(db, pilot.scope, await pilot.hedgeAccount(), process.env.PHOENIX_PILOT_CAPPED_VAULT, pilot.asset);
        } catch (error) {
          console.warn(
            "Pilot book hedge deferred",
            error instanceof Error ? error.message : "error",
          );
        }
      }
      if (open) {
        try {
          await processOrder(db, pilot.scope, open.id, pilot.venue);
        } catch (error) {
          console.warn(
            "Pilot reconciliation deferred",
            open.id,
            error instanceof Error ? error.name : "error",
          );
        }
      }
      if (running) await Bun.sleep(2000);
    }
  } else if (command === "cancel") {
    const rows =
      await db`UPDATE phoenix_pilot_order SET state='cancelled' WHERE scope=${pilot.scope} AND id=${id} AND state='queued' RETURNING id`;
    if (!rows.length) throw new Error("Only an unsigned queued order can be cancelled");
  } else if (command === "reconcile") {
    console.log(await processOrder(db, pilot.scope, id, pilot.venue));
  } else {
    const rows = await db`SELECT id,side,quantity,state,signed->>'signature' AS signature,execution
      FROM phoenix_pilot_order WHERE scope=${pilot.scope} AND id=${id}`;
    console.log(JSON.stringify(rows));
  }
} finally {
  pilot.close();
  await db.close();
}
