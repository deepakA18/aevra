export type Row = {
  address: string;
  symbol: string;
  strike: number;
  cap: number;
  mark: number;
  spot: number;
  ask: number;
  gross_close_price?: number;
  capacity: number;
  revision: number;
  observed: number;
  expiry: number;
  daily_funding: number;
  touched: boolean;
};
export type Chain = {
  strike_ladders?: Record<string, number[]>;
  series: Row[];
  mint: string;
  free: number;
  locked: number;
};
export type Pos = {
  address: string;
  series: string;
  quantity: number;
  net: number;
  premium: number;
  funding: number;
  closeable: boolean;
};
export type Account = {
  wallet: string;
  cash: number;
  lamports: number;
  positions: Pos[];
};
export type Fill = {
  signature: string;
  action: string;
  quantity: number;
  cash_change: number;
  position: string;
  series: string;
  slot: number;
  realized_pnl: number | null;
};
export type ModelGreeks = {
  delta: number;
  gamma: number;
  vega?: number;
  theta?: number;
  volga?: number;
  vanna?: number;
};

export type Analytics = {
  ladder_models?: Record<
    number,
    Record<"call" | "put", { mark: number; delta: number }>
  >;
  indicative_greeks?: Record<string, ModelGreeks>;
  model_time?: number | null;
  symbol: string;
  as_of: number;
  model_vol: number | null;
  candles: { time: number; price: number }[];
  greeks: Record<string, ModelGreeks & { observed: number }>;
};
export const fmt = (micro: number, maximumFractionDigits = 6) =>
  (micro / 1e6).toLocaleString("en-US", { maximumFractionDigits });
export const price = (usd: number) =>
  usd.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: usd < 1 ? 4 : 2,
  });
export const explorer = (sig: string) =>
  "https://explorer.solana.com/tx/" + sig + "?cluster=devnet";
export const valid = (r: Row, now = Math.floor(Date.now() / 1000)) =>
  !r.touched &&
  r.observed > 0 &&
  r.observed <= now &&
  now <= Math.min(r.expiry, r.observed + 60);
export const title = (r: Row) =>
  r.symbol + " $" + fmt(r.strike) + " " + (r.cap ? "Call" : "Put");
// Older market snapshots carry the settlement inputs but omit the gross close price.
export function grossClosePrice(r: Row) {
  if (r.gross_close_price != null) return r.gross_close_price;
  const maximum = r.cap ? r.cap - r.strike : r.strike;
  if (r.touched) return maximum;
  const intrinsic = Math.min(
    maximum,
    Math.max(0, r.cap ? r.spot - r.strike : r.strike - r.spot),
  );
  return Math.max(r.mark, intrinsic);
}
// Spot in USD where intrinsic covers the quoted premium, before funding and fees.
export function entryBreakeven(row: Row) {
  const maximum = row.cap ? row.cap - row.strike : row.strike;
  if (!row.observed || !row.revision || row.ask > maximum) return undefined;
  return (row.strike + (row.cap ? row.ask : -row.ask)) / 1e6;
}
export const floorNet = (p: Pos) => Math.floor(p.net * 0.99);
export const assets = [
  "SOL",
  "BTC",
  "ETH",
  "HYPE",
  "ZEC",
  "GOLD",
  "SILVER",
  "ANT",
  "SPCX",
  "NVDA",
];
