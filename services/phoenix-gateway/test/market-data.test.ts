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
    if (!["/v1/market/SOL/stats/latest", "/v1/view/orderbook/SOL"].includes(new URL(request.url).pathname)) {
      return new Response(null, { status: 404 });
    }
    return upstream;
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

test("only serves GET requests for SOL", async () => {
  expect((await handler(new Request(request, { method: "POST" }))).status).toBe(405);
  expect((await handler(new Request("http://gateway/v1/markets/BTC"))).status).toBe(404);
});
