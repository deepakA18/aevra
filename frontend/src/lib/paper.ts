export type Kind = 'call' | 'put';

interface Lot {
  id: string;
  strike: number;
  kind: Kind;
  held: number;
  bought: number;
  entry_premium_micro: number;
  accrued_funding_micro: number;
  settled_funding_micro: number;
  close_proceeds_micro: number;
  realized_pnl_micro: number;
}
export interface Portfolio {
  event_cursor: number;
  cash_micro: number;
  available_to_buy_micro: number;
  funding_cash_shortfall_micro: number;
  positions: Lot[];
  valuation?: {
    market_timestamp_ms: number | null;
    equity_micro: number;
    estimated_operator_absorption_micro: number;
    marks: Record<
      string,
      { bid_micro: number; gross_value_micro: number; unrealized_pnl_micro: number }
    >;
  } | null;
  trades: {
    id: string;
    action: string;
    position_id: string;
    time_ms: number;
    quantity: number;
    premium_micro: number;
    funding_micro: number;
    operator_absorbed_micro: number;
    close_reason?: string | null;
    realized_pnl_micro: number;
    hedge_target: number;
    hedge_filled: number;
    residual_sol: number;
  }[];
  hedge_fills: {
    trade_id: string;
    slot: number;
    quantity_sol: number;
    price_usd: number;
    slippage_usd: number;
  }[];
}
export const cash = (micro: number) =>
  (Number(micro) / 1e6).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  });

export interface SolChain {
  market: { oracle_price_usd: number; timestamp_ms: number };
  quotes: {
    strike: number;
    option_type: Kind;
    bid: number;
    ask: number;
    hourly_funding_usdc: number;
    delta: number;
  }[];
}
export type ReadChain = (signal: AbortSignal) => Promise<SolChain>;
