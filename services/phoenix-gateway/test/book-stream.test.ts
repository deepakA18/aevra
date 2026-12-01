import { expect, test } from "bun:test";
import { startBookStream } from "../src/book-stream";

async function until(condition: () => boolean | Promise<boolean>) {
  const deadline = Date.now() + 4_000;
  while (!await condition()) {
    if (Date.now() >= deadline) throw new Error("book stream did not reach expected state");
    await Bun.sleep(10);
  }
}

test("shares live SOL depth, falls back after silence and resumes on reconnect", async () => {
  const start = Math.floor(Date.now() / 1000) * 1000;
  let now = start;
  let restReads = 0;
  let restSlot = 20;
  let subscriptions = 0;
  let socket: Bun.ServerWebSocket<undefined> | undefined;
  const venue = Bun.serve({
    hostname: "127.0.0.1", port: 0,
    fetch(req, server) {
      const path = new URL(req.url).pathname;
      if (path === "/v1/ws" && server.upgrade(req)) return;
      if (path !== "/v1/view/orderbook/SOL") return new Response(null, { status: 404 });
      restReads++;
      return Response.json({ symbol: "SOL", slot: restSlot, bids: [[70, 1]], asks: [[71, 1]] });
    },
    websocket: {
      message(peer, raw) {
        const msg = JSON.parse(String(raw));
        if (msg.type === "subscribe" && msg.subscription.channel === "l2Book") {
          socket = peer;
          subscriptions++;
        }
      },
    },
  });
  const feed = startBookStream(venue.url.origin, () => now);
  const send = (slot: number) => socket!.send(JSON.stringify({
    channel: "l2Book", coin: "SOL", timestamp: now / 1000, slot,
    bids: [[72, 4]], asks: [[73, 2]],
  }));
  try {
    const [cold, shared] = await Promise.all([feed.read(), feed.read()]);
    expect(cold.slot).toBe(20);
    expect(shared).toEqual(cold);
    expect(restReads).toBe(1);
    await until(() => subscriptions === 1);
    send(21);
    await until(async () => (await feed.read()).slot === 21);
    const before = restReads;
    send(19);
    expect((await feed.read()).bids).toEqual([[72, 4]]);
    expect(restReads).toBe(before);
    socket!.close();
    now += 10_000;
    await expect(feed.read()).rejects.toThrow("stale_market_data");
    restSlot = 22;
    expect((await feed.read()).slot).toBe(22);
    await until(() => subscriptions > 1);
    send(23);
    await until(async () => (await feed.read()).slot === 23);
  } finally {
    feed.close();
    await venue.stop(true);
  }
}, 10_000);
