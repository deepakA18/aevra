import { expect, test } from "bun:test";
import { SQL } from "bun";
import { queueBookHedge } from "../src/pilot-book";
import {
  registerOrder,
  processOrder,
  type PilotVenue,
  type SignedOrder,
} from "../src/pilot";
import { createPilotVenue, pilotLimits } from "../src/pilot-venue";

test("live operator pilot is disabled by default", () => {
  const enabled = process.env.PHOENIX_PILOT_ENABLED;
  try {
    delete process.env.PHOENIX_PILOT_ENABLED;
    expect(createPilotVenue).toThrow("disabled");
  } finally {
    if (enabled !== undefined) process.env.PHOENIX_PILOT_ENABLED = enabled;
  }
});

test.skipIf(!process.env.PHOENIX_PILOT_TEST_DATABASE_URL)(
  "lost send response, restart and uncertain finality retain the original signed order",
  async () => {
    const url = process.env.PHOENIX_PILOT_TEST_DATABASE_URL!;
    const scope = "fixture/" + crypto.randomUUID();
    const order = {
      id: crypto.randomUUID(),
      side: "buy" as const,
      quantity: "0.25",
    };
    const second = { ...order, id: crypto.randomUUID() };
    const signed: SignedOrder = {
      signature: "test-only",
      wire: "test-only",
      lots: "25",
      trader: "fixture",
      expiresHeight: "100",
    };
    let sends = 0,
      preparations = 0;
    let outcome: Awaited<ReturnType<PilotVenue["inspect"]>> = "pending";
    const venue: PilotVenue = {
      async prepare() {
        preparations++;
        return signed;
      },
      async broadcast(s) {
        expect(s).toEqual(signed);
        sends++;
        throw new Error("lost RPC reply");
      },
      async inspect() {
        return outcome;
      },
    };
    let db = new SQL(url);
    try {
      await registerOrder(db, scope, order);
      await registerOrder(db, scope, order);
      await expect(
        registerOrder(db, scope, { ...order, side: "sell" }),
      ).rejects.toThrow("different request");
      await expect(processOrder(db, scope, order.id, venue)).rejects.toThrow(
        "lost RPC reply",
      );
      await db.close();
      db = new SQL(url);
      outcome = "unknown";
      expect(await processOrder(db, scope, order.id, venue)).toBe("unknown");
      await expect(registerOrder(db, scope, second)).rejects.toThrow();
      outcome = {
        slot: 91,
        fills: [{ id: "91/0/0/1", lots: "25", fee: "0.0001", price: "75" }],
      };
      expect(await processOrder(db, scope, order.id, venue)).toBe("confirmed");
      expect(await processOrder(db, scope, order.id, venue)).toBe("confirmed");
      await registerOrder(db, scope, second);
      expect(sends).toBe(1);
      expect(preparations).toBe(1);
      const [row] =
        await db`SELECT execution FROM phoenix_pilot_order WHERE id=${order.id}`;
      expect(row.execution).toEqual(outcome);
    } finally {
      await db`DELETE FROM phoenix_pilot_order WHERE scope=${scope}`;
      await db.close();
    }
  },
);

test.skipIf(!process.env.PHOENIX_PILOT_TEST_DATABASE_URL)(
  "two book workers size one capped order from the venue position and discard a superseded target",
  async () => {
    const db = new SQL(process.env.PHOENIX_PILOT_TEST_DATABASE_URL!);
    const scope = "fixture/" + crypto.randomUUID();
    const account = {
      slot: 123,
      positionLots: -25n,
      lotNanos: 10000000n,
      maxNet: 1000000000n,
      maxOrder: 250000000n,
      collateral: 1000000n,
      healthy: true,
    };
    try {
      await db`INSERT INTO phoenix_pilot_book.book(symbol,scope,source_ms,target_sol)
        VALUES('SOL',${scope},${Date.now()},0.55)`;
      const [a, b] = await Promise.all([
        queueBookHedge(db, scope, account),
        queueBookHedge(db, scope, account),
      ]);
      expect(a).toBeTruthy();
      expect(a).toBe(b);
      const [order] =
        await db`SELECT side,quantity FROM phoenix_pilot_order WHERE id=${a}`;
      expect(order).toMatchObject({ side: "buy", quantity: "0.25" });
      await db`UPDATE phoenix_pilot_book.book SET target_sol=-0.26 WHERE scope=${scope}`;
      const unavailable = () => {
        throw new Error("Superseded order reached venue");
      };
      expect(
        await processOrder(db, scope, a!, {
          prepare: unavailable,
          broadcast: unavailable,
          inspect: unavailable,
        }),
      ).toBe("cancelled");
      const id = await queueBookHedge(db, scope, account);
      const [sell] =
        await db`SELECT side,quantity FROM phoenix_pilot_order WHERE id=${id}`;
      expect(sell).toMatchObject({ side: "sell", quantity: "0.01" });
    } finally {
      await db`DELETE FROM phoenix_pilot_book.hedge_plan WHERE id IN (SELECT id FROM phoenix_pilot_order WHERE scope=${scope})`;
      await db`DELETE FROM phoenix_pilot_order WHERE scope=${scope}`;
      await db`DELETE FROM phoenix_pilot_book.venue_state WHERE scope=${scope}`;
      await db`DELETE FROM phoenix_pilot_book.book WHERE scope=${scope}`;
      await db.close();
    }
  },
);

test("researched SOL caps apply before enabling a venue or supplying a signer", () => {
  const names = [
    "MAX_ORDER_SOL",
    "MAX_NET_SOL",
    "MAX_COLLATERAL_USDC",
    "SLIPPAGE_BPS",
  ].map((name) => "PHOENIX_PILOT_" + name);
  const previous = names.map((name) => process.env[name]);
  try {
    for (const name of names) delete process.env[name];
    expect(pilotLimits()).toEqual({
      maxOrder: 250000000n,
      maxNet: 1000000000n,
      maxCash: 160000000n,
      slippage: 10,
    });
    process.env[names[0]] = "1.01";
    expect(pilotLimits).toThrow();
  } finally {
    names.forEach((name, i) => {
      if (previous[i] === undefined) delete process.env[name];
      else process.env[name] = previous[i];
    });
  }
});

test.skipIf(!process.env.PHOENIX_PILOT_TEST_DATABASE_URL)("finalized non-SOL inventory sizes a hedge and a changed target cancels it before signing", async () => {
  const db = new SQL(process.env.PHOENIX_PILOT_TEST_DATABASE_URL!);
  const scope=crypto.randomUUID(), vault=crypto.randomUUID();
  try {
    await db`INSERT INTO aevra_devnet_targets(vault,symbol,slot,contracts,source_ms,target)
          VALUES(${vault},'ETH',123,1,${Date.now()},-0.48)`;
    const account={slot:125,positionLots:0n,lotNanos:10000000n,maxNet:1000000000n,maxOrder:250000000n,collateral:160000000n,healthy:true};
    const id=await queueBookHedge(db,scope,account,vault,"ETH");
    const [order]=await db`SELECT side,quantity FROM phoenix_pilot_order WHERE id=${id}`;
    expect(order).toMatchObject({side:"sell",quantity:"0.25"});
    await db`UPDATE aevra_devnet_targets SET target=0 WHERE vault=${vault}`;
    const unused=async()=>{throw new Error("unexpected venue call")};
    expect(await processOrder(db,scope,id!,{prepare:unused,broadcast:unused,inspect:unused})).toBe("cancelled");
  } finally {
    await db`DELETE FROM phoenix_pilot_book.hedge_plan WHERE id IN (SELECT id FROM phoenix_pilot_order WHERE scope=${scope})`;
    await db`DELETE FROM phoenix_pilot_order WHERE scope=${scope}`;
    await db`DELETE FROM phoenix_pilot_book.venue_state WHERE scope=${scope}`;
    await db`DELETE FROM aevra_devnet_hedge_binding WHERE scope=${scope}`;
    await db`DELETE FROM aevra_devnet_targets WHERE vault=${vault}`;
    await db.close();
  }
});
