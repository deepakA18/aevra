type Collateral = { inverse?: boolean; settlement_token?: string; collateral_decimals?: number };
export const currency = (contract?: Collateral) => contract?.settlement_token ?? (contract?.inverse ? "SOL" : "USDA");
export function availableBalance(account: Account, contract: Collateral) {
  const token = currency(contract);
  if (token === "SOL") return account.lamports + (account.wrapped_sol ?? 0);
  return token === "USDA" ? account.cash : account.token_balances?.[token] ?? 0;
}
export type Row = Collateral & {
  prop?: boolean;
  rfq?: boolean;
  pool_live?: number;
  covered?: boolean;
  inverse?: boolean;
  native_ask?: number;
  native_close?: number;
  native_funding?: number;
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
export type Pos = Collateral & {
  inverse?: boolean;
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
  token_balances?: Record<string, number>;
  wrapped_sol?: number;
  positions: Pos[];
};
export type Fill = Collateral & {
  inverse?: boolean;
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
    Record<"call" | "put", { mark: number; delta: number; gamma?: number }>
  >;
  series_models?: Record<string, { mark: number; close: number; ask: number | null; greeks: ModelGreeks }>;
  model_spot?: number | null;
  model_source?: "mark" | "oracle" | "hourly_close" | null;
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
  (r.rfq ? now < r.expiry - 10 : now <= r.expiry) && now <= r.observed + 60;
export function tradableSeries(chain: Chain | null, symbol: string) {
  const listings = chain?.series.filter(row => row.symbol === symbol) ?? [];
  if (listings.some(row => row.prop)) return listings.filter(row => row.prop);
  return listings.some(row => row.covered) ? listings.filter(row => row.covered) : listings;
}
export const isCall = (r: Row) => Boolean(r.inverse || r.cap);
const orderNumber = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
export function formatOrderNumber(amount: number) {
  if (!Number.isFinite(amount)) return "—";
  if (amount > 0 && amount < 0.01) return "<0.01";
  if (amount < 0 && amount > -0.01) return ">-0.01";
  return orderNumber.format(amount || 0);
}

export function settlement(value: number, contract?: Collateral, formatAmount?: (amount: number) => string) {
  const decimals = contract?.collateral_decimals ?? (contract?.inverse ? 9 : 6);
  const amount = value / 10 ** decimals;
  if (formatAmount) return formatAmount(amount) + " " + currency(contract);
  return amount.toLocaleString("en-US", { maximumFractionDigits: contract?.inverse ? decimals : 2 }) + " " + currency(contract);
}
export function orderSettlement(value: number, contract?: Collateral) {
  return settlement(value, contract, formatOrderNumber);
}

export const title = (r: Row, maximumFractionDigits = 6) =>
  r.symbol + " $" + fmt(r.strike, maximumFractionDigits) + " " + (isCall(r) ? "Call" : "Put");
// Older market snapshots carry the settlement inputs but omit the gross close price.
export function grossClosePrice(r: Row) {
  if (r.gross_close_price != null) return r.gross_close_price;
  if (r.inverse) return Math.max(r.mark, r.spot - r.strike, 0);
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
  // USD cost basis fixes the premium's USD equivalent at the quoted spot.
  if (row.inverse) return row.revision && row.observed ? (row.strike + row.ask) / 1e6 : undefined;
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
