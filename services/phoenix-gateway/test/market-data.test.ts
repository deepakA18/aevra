import { afterAll, beforeEach, expect, test } from "bun:test";
import { createBookReader, createSnapshotReader } from "../src/market-data";
import { createHandler } from "../src/server";

const now = 1_800_000_000_000;
const stats = {
  symbol: "SOL",
  timestamp_ms: String(now - 1_000),
  mark_price: 150.01,
  oracle_price: 150,
  prev_day_mark_price: 148,
  open_interest: 1000,
  day_volume_usd: 100000,
  day_volume_base: 668,
  current_funding_rate: 0,
  eight_hour_funding_rate: 0,
  annualized_funding_rate: 0,
};
let upstream: Response;
const venue = Bun.serve({
  hostname: "127.0.0.1",
  port: 0,
  fetch(request) {
    if (!["/v1/market/SOL/stats/latest", "/v1/market/GOLD/stats/latest", "/v1/view/orderbook/SOL"].includes(new URL(request.url).pathname)) {
      return new Response(null, { status: 404 });
    }
    return upstream.clone();
  },
});
const handler = createHandler(createSnapshotReader(venue.url.origin, () => now), createBookReader(venue.url.origin));
const request = new Request("http://gateway/v1/markets/SOL");
beforeEach(() => { upstream = Response.json(stats); });
afterAll(() => { venue.stop(true); });

test("retains slot and base size for paper hedging and rejects a crossed book", async () => {
  const book = {symbol: "SOL", slot: 40, bids: [[71, 2]], asks: [[72, 1.5]]};
  const path = new Request("http://gateway/v1/markets/SOL/book");
  upstream = Response.json(book);
  expect(await (await handler(path)).json()).toEqual(book);
  upstream = Response.json({...book, bids: [[74, 2]]});
  expect((await handler(path)).status).toBe(503);
});

test("reads through Rise and keeps venue time, oracle and mark distinct", async () => {
  const response = await handler(request);
  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(await response.json()).toEqual({
    venue: "phoenix", symbol: "SOL", timestamp_ms: now - 1_000,
    oracle_price_usd: 150, mark_price_usd: 150.01,
  });
});

test.each([
  [{ timestamp_ms: String(now - 60_001) }, "stale_market_data"],
  [{ timestamp_ms: String(now + 1) }, "invalid_market_data"],
  [{ symbol: "BTC" }, "invalid_market_data"],
  [{ oracle_price: 0 }, "invalid_market_data"],
  [{ mark_price: -1 }, "invalid_market_data"],
  [{ mark_price: null }, "venue_unavailable"],
] as const)("rejects unusable stats %j", async (changes, error) => {
  upstream = Response.json({ ...stats, ...changes });
  const response = await handler(request);
  expect(response.status).toBe(503);
  expect(await response.json()).toEqual({ error });
});

test("propagates venue downtime as unavailable", async () => {
  upstream = new Response(null, { status: 503 });
  expect((await handler(request)).status).toBe(503);
});

test("only serves GET requests for supported symbols", async () => {
  expect((await handler(new Request(request, { method: "POST" }))).status).toBe(405);
  expect((await handler(new Request("http://gateway/v1/markets/UNKNOWN"))).status).toBe(404);
});

test("readiness reports the observed price timestamp and depth slot", async () => {
  const ready = createHandler(
    async () => ({ venue: "phoenix", symbol: "SOL", timestamp_ms: now, oracle_price_usd: 75, mark_price_usd: 75 }),
    async () => ({symbol: "SOL", slot: 12, bids: [], asks: []}),
  );
  const health = new Request("http://gateway/health");
  expect(await (await ready(health)).json()).toEqual({ venue: "phoenix", symbol: "SOL", timestamp_ms: now, book_slot: 12 });
  upstream = new Response(null, { status: 503 });
  expect((await handler(health)).status).toBe(503);
});

test("mainnet pricing remains available when devnet execution depth is unavailable", async () => {
  const { SnapshotError } = await import("../src/market-data");
  const handler = createHandler(createSnapshotReader(venue.url.origin, () => now),
    createBookReader(venue.url.origin), async () => { throw new SnapshotError("devnet_market_unavailable"); });
  const snapshot = await handler(request);
  expect(snapshot.status).toBe(200);
  expect(snapshot.headers.get("X-Solana-Genesis")).toBe("5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d");
  const response = await handler(new Request("http://gateway/v1/devnet/markets/SOL/book"));
  expect(response.status).toBe(503);
  expect(await response.json()).toEqual({ error: "devnet_market_unavailable" });
});

test("rejects the public Phoenix API and an RPC serving another cluster", async () => {
  const { devnetApiUrl, verifyDevnetRpc } = await import("../src/devnet");
  const { createSolanaRpc } = await import("@solana/kit");
  expect(() => devnetApiUrl("https://PERP-API.PHOENIX.TRADE./")).toThrow();
  const methods: string[] = [];
  const rpc = Bun.serve({ hostname: "127.0.0.1", port: 0, async fetch(request) {
    const { id, method } = await request.json();
    methods.push(method);
    return Response.json({ jsonrpc: "2.0", id, result: "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d" });
  }});
  try {
    await expect(verifyDevnetRpc(createSolanaRpc(rpc.url.href))).rejects.toThrow("devnet");
    expect(methods).toEqual(["getGenesisHash"]);
  } finally {
    rpc.stop(true);
  }
});

test("secondary markets validate the returned symbol and venue timestamp", async () => {
  const handler=createHandler(createSnapshotReader(venue.url.origin,()=>now),createBookReader(venue.url.origin),
    undefined,symbol=>createSnapshotReader(venue.url.origin,()=>now,symbol)());
  const path=new Request("http://gateway/v1/markets/GOLD");
  upstream=Response.json({...stats,symbol:"GOLD"});
  expect((await (await handler(path)).json()).symbol).toBe("GOLD");
  upstream=Response.json({...stats,symbol:"SOL"});
  expect((await handler(path)).status).toBe(503);
});
