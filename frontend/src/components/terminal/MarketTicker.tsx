import { memo, useEffect, useState } from "react";
import { assets, price, type Chain } from "./model";

export const MarketTicker = memo(function MarketTicker({
  chain,
}: {
  chain: Chain | null;
}) {
  type Tick = { observed: number; spot: number; direction?: "up" | "down" };
  const [latest, setLatest] = useState<Map<string, Tick>>(() => new Map());
  useEffect(() => {
    const readings = new Map<string, Tick>();
    for (const row of chain?.series ?? []) {
      if (Number.isFinite(row.spot) && row.spot > 0 && row.observed > (readings.get(row.symbol)?.observed ?? 0)) {
        readings.set(row.symbol, { observed: row.observed, spot: row.spot });
      }
    }
    setLatest(previous => {
      const next = new Map(readings);
      for (const [symbol, tick] of readings) {
        const prior = previous.get(symbol);
        if (!prior) continue;
        if (tick.observed <= prior.observed) next.set(symbol, prior);
        else next.set(symbol, { ...tick, direction: price(tick.spot / 1e6) === price(prior.spot / 1e6)
          ? prior.direction : tick.spot > prior.spot ? "up" : "down" });
      }
      return next;
    });
  }, [chain]);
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
        <span data-direction={row?.direction}>{row?.direction && <span className="sr-only">{row.direction} </span>}{row ? "$" + price(row.spot / 1e6) : "—"}</span>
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
