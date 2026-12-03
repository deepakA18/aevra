import { useEffect, useRef } from "react";
import { createPhoenixFeed, ticker } from "./phoenixChartFeed";
import type { PriceSource } from "./phoenixCandles";

const library = import.meta.env.VITE_TRADINGVIEW_LIBRARY_PATH?.trim();
export const libraryPath: string | undefined = library
  ? library.replace(/\/?$/, "/")
  : undefined;
type ChartWidget = {
  remove(): void;
  onChartReady(callback: () => void): void;
  activeChart(): { setSymbol(symbol: string): void };
};

export function PhoenixAdvanced({
  symbol,
  source,
  onFailure,
}: {
  symbol: string;
  source: PriceSource;
  onFailure: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const active = useRef<ChartWidget>();
  const desired = ticker(symbol, source);
  const symbolRef = useRef(desired);
  useEffect(() => {
    symbolRef.current = desired;
    active.current?.activeChart().setSymbol(desired);
  }, [desired]);
  useEffect(() => {
    let disposed = false;
    let widget: ChartWidget | undefined;
    const feed = createPhoenixFeed();
    const base = new URL(libraryPath!, document.baseURI).href;
    const initialSymbol = symbolRef.current;
    import(/* @vite-ignore */ base + "charting_library.esm.js")
      .then(({ widget: Widget }) => {
        if (disposed) return;
        const chart: ChartWidget = new Widget({
          container: host.current,
          library_path: base,
          datafeed: feed.datafeed,
          symbol: initialSymbol,
          interval: "60",
          autosize: true,
          locale: "en",
          theme: "dark",
          timezone: "Etc/UTC",
          // The desk's market picker owns the primary symbol. Compare still searches the feed.
          disabled_features: ["header_symbol_search", "symbol_search_hot_key"],
          favorites: { intervals: ["1", "5", "15", "60", "240", "1D"] },
        });
        widget = chart;
        chart.onChartReady(() => {
          if (disposed) return;
          active.current = chart;
          if (symbolRef.current !== initialSymbol)
            chart.activeChart().setSymbol(symbolRef.current);
        });
      })
      .catch(() => {
        if (!disposed) onFailure();
      });
    return () => {
      disposed = true;
      active.current = undefined;
      feed.dispose();
      widget?.remove();
    };
  }, [onFailure]);
  return (
    <div
      ref={host}
      className="advanced-chart-host"
      aria-label="Phoenix Advanced Chart"
    />
  );
}
