import { test, expect } from "bun:test";
import { createPhoenixWsClient, toWebSocketUrl } from "@ellipsis-labs/rise";
import { startPriceStream } from "../src/price-stream";

test("one Rise subscription prices SOL from venue time and recovers from REST", async () => {
  let now = 1_800_000_000_000,
    reads = 0,
    subscriptions = 0;
  let socket: Bun.ServerWebSocket<undefined> | undefined;
  const venue = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch(req, server) {
      if (new URL(req.url).pathname === "/v1/ws" && server.upgrade(req)) return;
      reads++;
      return Response.json({
        symbol: "SOL",
        timestamp_ms: String(now),
        mark_price: 76,
        oracle_price: 75,
        prev_day_mark_price: 72,
        open_interest: 0,
        day_volume_usd: 0,
        day_volume_base: 0,
        current_funding_rate: 0,
        eight_hour_funding_rate: 0,
        annualized_funding_rate: 0,
      });
    },
    websocket: {
      message(peer, raw) {
        const message = JSON.parse(String(raw));
        if (message.type === "subscribe" && message.subscription.channel === "marketStatsV2") {
          subscriptions++;
          socket = peer;
        }
      },
    },
  });
  const ws = createPhoenixWsClient({ url: toWebSocketUrl(venue.url.origin), connectMode: "lazy" });
  const feed = startPriceStream(venue.url.origin, ws, () => now);
  try {
    await Promise.all([feed.read(), feed.read()]);
    expect(reads).toBe(1);
    const deadline = Date.now() + 3000;
    while (!socket && Date.now() < deadline) await Bun.sleep(10);
    now += 1000;
    socket!.send(
      JSON.stringify({
        channel: "marketStatsV2",
        symbols: ["SOL"],
        stats: [
          {
            symbol: "SOL",
            timestamp: now / 1000,
            markPrice: 84,
            oraclePrice: 83,
            prevDayMarkPrice: 70,
            openInterest: 0,
            dayVolumeUsd: 0,
            dayVolumeBase: 0,
            currentFundingRate: 0,
            eightHourFundingRate: 0,
            annualizedFundingRate: 0,
          },
        ],
      }),
    );
    while ((await feed.read()).oracle_price_usd !== 83 && Date.now() < deadline)
      await Bun.sleep(10);
    expect((await feed.read()).oracle_price_usd).toBe(83);
    expect(reads).toBe(1);
    now += 6000;
    expect((await feed.read()).oracle_price_usd).toBe(75);
    expect(reads).toBe(2);
    expect(subscriptions).toBe(1);
  } finally {
    feed.close();
    ws.close();
    await venue.stop(true);
  }
});
