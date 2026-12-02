import { PhoenixHttpClient } from "@ellipsis-labs/rise";

const maxSnapshotAgeMs = 60_000;

export class SnapshotError extends Error {
  constructor(readonly code: "devnet_market_unavailable" | "invalid_market_data" | "stale_market_data") {
    super(code);
  }
}

export function validateBook({ symbol, slot, bids, asks }: {
  symbol: string; slot: number; bids: [number, number][]; asks: [number, number][];
}) {
  for (const [levels, direction] of [[bids, -1], [asks, 1]] as const) {
    if (levels.some(([price, size], i) => !Number.isFinite(price) || price <= 0 ||
        !Number.isFinite(size) || size <= 0 ||
        (i > 0 && direction * (price - levels[i - 1][0]) <= 0))) {
      throw new SnapshotError("invalid_market_data");
    }
  }
  if (symbol !== "SOL" || !Number.isSafeInteger(slot) || slot <= 0 ||
      (bids.length && asks.length && bids[0][0] >= asks[0][0])) {
    throw new SnapshotError("invalid_market_data");
  }
  return { symbol, slot, bids, asks };
}

export function createBookReader(apiUrl: string) {
  const api = new PhoenixHttpClient({ apiUrl, timeout: 5_000, rateLimitRetry: false });
  return async () => validateBook(await api.orderbook().getOrderbook("SOL"));
}

export function createSnapshotReader(apiUrl: string, now = Date.now, expectedSymbol = "SOL") {
  const markets = new PhoenixHttpClient({
    apiUrl,
    timeout: 5_000,
    rateLimitRetry: false,
  }).markets();

  return async () => {
    const stats = await markets.getLatestMarketStats(expectedSymbol);
    return normalizeSnapshot(stats.symbol, Number(stats.timestamp_ms), stats.mark_price, stats.oracle_price, now(), expectedSymbol);
  };
}

export function normalizeSnapshot(symbol: string, timestampMs: number, mark: number, oracle: number, now: number, expectedSymbol = "SOL") {
  const ageMs = now - timestampMs;
  if (symbol !== expectedSymbol || !Number.isSafeInteger(timestampMs) || timestampMs <= 0 || ageMs < 0 ||
      !Number.isFinite(mark) || mark <= 0 || !Number.isFinite(oracle) || oracle <= 0) {
    throw new SnapshotError("invalid_market_data");
  }
  if (ageMs > maxSnapshotAgeMs) throw new SnapshotError("stale_market_data");
  return {venue: "phoenix", symbol, timestamp_ms: timestampMs, mark_price_usd: mark, oracle_price_usd: oracle};
}
