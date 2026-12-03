import { memo } from "react";
import { assets, price, type Chain, type Row } from "./model";

export const MarketTicker = memo(function MarketTicker({
  chain,
}: {
  chain: Chain | null;
}) {
  const latest = new Map<string, Row>();
  for (const row of chain?.series ?? []) {
    if (
      row.observed > (latest.get(row.symbol)?.observed ?? 0) &&
      Number.isFinite(row.spot) &&
      row.spot > 0
    )
      latest.set(row.symbol, row);
  }
  const markets = assets.map((symbol) => {
    const row = latest.get(symbol);
    return (
      <li
        key={symbol}
        title={
          row
            ? "Reference observed " +
              new Date(row.observed * 1000).toLocaleString()
            : "Awaiting a reference price"
        }
      >
        <strong>{symbol}</strong>
        <span>{row ? "$" + price(row.spot / 1e6) : "—"}</span>
      </li>
    );
  });
  return (
    <section
      className="market-ticker"
      aria-label="Last observed market prices in USD"
    >
      {latest.size ? (
        <div
          className="ticker-window"
          tabIndex={0}
          aria-label="Market prices"
          role="group"
        >
          <ul className="ticker-run">{markets}</ul>
          <ul className="ticker-run" aria-hidden="true">
            {markets}
          </ul>
        </div>
      ) : (
        <small>Awaiting market prices</small>
      )}
    </section>
  );
});
