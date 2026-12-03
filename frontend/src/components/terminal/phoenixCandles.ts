export const resolutions = {
  "1": ["1m", 1],
  "5": ["5m", 5],
  "15": ["15m", 15],
  "60": ["1h", 60],
  "240": ["4h", 240],
  "1D": ["1d", 1440],
} as const;

export type Resolution = keyof typeof resolutions;
export type PriceSource = "mark" | "last";
export type PhoenixBar = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
  turnover?: number;
};

// All timestamps here are milliseconds. Phoenix's endTime is inclusive.
export async function fetchBars(
  symbol: string,
  source: PriceSource,
  resolution: Resolution,
  start: number,
  endExclusive: number,
  limit: number,
  signal: AbortSignal,
): Promise<PhoenixBar[]> {
  const url = new URL(
    "https://perp-api.phoenix.trade/v1/candles/" + encodeURIComponent(symbol),
  );
  url.search = new URLSearchParams({
    timeframe: resolutions[resolution][0],
    startTime: String(start),
    endTime: String(endExclusive - 1),
    limit: String(limit),
  }).toString();
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error("Phoenix unavailable");
  const raw: unknown = await response.json();
  if (!Array.isArray(raw)) throw new Error("Invalid candle response");
  const rows = new Map<number, PhoenixBar>();
  for (const r of raw) {
    if (
      !r ||
      !Number.isSafeInteger(r.time) ||
      r.time < start ||
      r.time >= endExclusive
    )
      continue;
    const [open, high, low, close] =
      source === "mark"
        ? [r.markOpen, r.markHigh, r.markLow, r.markClose]
        : [r.open, r.high, r.low, r.close];
    if (
      ![open, high, low, close].every((n) => Number.isFinite(n) && n > 0) ||
      low > Math.min(open, close) ||
      high < Math.max(open, close)
    )
      continue;
    rows.set(r.time, {
      time: r.time,
      open,
      high,
      low,
      close,
      turnover:
        Number.isFinite(r.volumeQuote) && r.volumeQuote >= 0
          ? r.volumeQuote
          : undefined,
      volume: Number.isFinite(r.volume) && r.volume >= 0 ? r.volume : undefined,
    });
  }
  return [...rows.values()].sort((a, b) => a.time - b.time);
}
