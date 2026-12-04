import { lazy, Suspense, type ComponentProps } from "react";
import { currency, entryBreakeven, price, type Row } from "./model";
import type { Point } from "./Plot";

const Chart = lazy(() => import("./Plot"));
export function Plot(props: ComponentProps<typeof Chart>) {
  return (
    <Suspense fallback={<div className="chart-empty">Loading chart…</div>}>
      <Chart {...props} />
    </Suspense>
  );
}

const Candles = lazy(() => import("./PhoenixChart"));
export function PriceChart({ symbol }: { symbol: string }) {
  return (
    <Suspense fallback={<div className="chart-empty">Loading chart…</div>}>
      <Candles symbol={symbol} />
    </Suspense>
  );
}

export function PayoffPreview({
  row,
  quantity,
}: {
  row: Row;
  quantity: number;
}) {
  const strike = row.strike / 1e6;
  const ceiling = row.cap / 1e6;
  const premium = row.ask / 1e6;
  const size = Number.isSafeInteger(quantity) && quantity > 0 ? quantity : 0;
  if (!size || !row.observed || !row.revision)
    return (
      <p className="empty">
        {size
          ? "Awaiting an observed premium."
          : "Enter a positive whole quantity."}
      </p>
    );
  const maxPayout = row.inverse ? Infinity : row.cap ? ceiling - strike : strike;
  const breakeven = entryBreakeven(row);
  const spot = row.spot / 1e6;
  const spots = new Set([
    0,
    strike,
    spot,
    Math.max(ceiling, strike * 1.25, spot) * 1.1,
  ]);
  if (row.cap) spots.add(ceiling);
  if (breakeven !== undefined) spots.add(breakeven);
  const points = [...spots]
    .sort((a, b) => a - b)
    .map((x) => {
      const intrinsic = row.inverse || row.cap
        ? Math.min(Math.max(x - strike, 0), maxPayout)
        : Math.max(strike - x, 0);
      const value = x === breakeven ? 0 : (intrinsic - premium) * size;
      return {
        x,
        value,
        profit: value >= 0 ? value : null,
        loss: value <= 0 ? value : null,
      };
    });
  return (
    <>
      <div className="payoff-stats">
        <div>
          <small>Max profit</small>
          <strong className={maxPayout >= premium ? "gain" : "loss"}>
            {row.inverse ? "Uncapped" : "$" + price((maxPayout - premium) * size)}
          </strong>
        </div>
        <div>
          <small>Breakeven spot</small>
          <strong>
            {breakeven === undefined ? "—" : "$" + price(breakeven)}
          </strong>
        </div>
        <div>
          <small>Max loss</small>
          <strong className="loss">−${price(premium * size)}</strong>
        </div>
      </div>
      <Plot
        payoff
        points={points}
        spot={spot}
        breakeven={breakeven}
        label={
          row.symbol +
          " intrinsic payoff less entry premium, by underlying price"
        }
      />
      <div className="chart-foot">
        <span>Underlying price (USD)</span>
        <span>Last reference ${price(spot)}</span>
      </div>
      <p className="note">
        {row.inverse && `USD P&L values the ${currency(row)} premium at the quoted spot. `}At the last quoted premium for {size}{" "}
        {size === 1 ? "contract" : "contracts"}, before funding and fees.
      </p>
    </>
  );
}
