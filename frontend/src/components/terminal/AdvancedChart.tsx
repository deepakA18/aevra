import { useEffect, useRef } from "react";
import { useThemeStore, type ThemeMode } from "../../ThemeContext";
import { deskThemes } from "../../theme";
import { createPhoenixFeed, ticker } from "./phoenixChartFeed";
import type { PriceSource } from "./phoenixCandles";

const library = import.meta.env.VITE_TRADINGVIEW_LIBRARY_PATH?.trim();
export const libraryPath: string | undefined = library
  ? library.replace(/\/?$/, "/")
  : undefined;
type ChartWidget = {
  remove(): void;
  changeTheme(theme: ThemeMode): Promise<void>;
  applyOverrides(overrides: Record<string, string>): void;
  setCSSCustomProperty(property: string, color: string): void;
  onChartReady(callback: () => void): void;
  activeChart(): { setSymbol(symbol: string): void };
};

function chartColors(mode: ThemeMode) {
  const deskTheme = deskThemes[mode];
  return {
    "paneProperties.backgroundType": "solid",
    "paneProperties.background": deskTheme["--desk-panel"],
    "paneProperties.vertGridProperties.color": deskTheme["--desk-line"],
    "paneProperties.horzGridProperties.color": deskTheme["--desk-line"],
    "scalesProperties.textColor": deskTheme["--desk-muted"],
    "mainSeriesProperties.candleStyle.upColor": deskTheme["--desk-gain"],
    "mainSeriesProperties.candleStyle.downColor": deskTheme["--desk-loss"],
    "mainSeriesProperties.candleStyle.borderUpColor": deskTheme["--desk-gain"],
    "mainSeriesProperties.candleStyle.borderDownColor": deskTheme["--desk-loss"],
    "mainSeriesProperties.candleStyle.wickUpColor": deskTheme["--desk-gain"],
    "mainSeriesProperties.candleStyle.wickDownColor": deskTheme["--desk-loss"],
  };
}

function setToolbarColors(chart: ChartWidget, mode: ThemeMode) {
  const deskTheme = deskThemes[mode];
  const toolbarColors = {
    "pane-background": deskTheme["--desk-panel"],
    "platform-background": deskTheme["--desk-paper"],
    "toolbar-button-text": deskTheme["--desk-muted"],
    "toolbar-button-text-active": deskTheme["--desk-accent"],
    "toolbar-button-background-active": deskTheme["--desk-wash"],
    "toolbar-divider-background": deskTheme["--desk-line"],
    "popup-background": deskTheme["--desk-inset"],
  };
  for (const [property, color] of Object.entries(toolbarColors))
    chart.setCSSCustomProperty("--tv-color-" + property, color);
}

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
    let unsubscribe: (() => void) | undefined;
    const feed = createPhoenixFeed();
    const base = new URL(libraryPath!, document.baseURI).href;
    const initialSymbol = symbolRef.current;
    import(/* @vite-ignore */ base + "charting_library.esm.js")
      .then(({ widget: Widget }) => {
        if (disposed) return;
        const initialMode = useThemeStore.getState().mode;
        const chart: ChartWidget = new Widget({
          container: host.current,
          library_path: base,
          datafeed: feed.datafeed,
          symbol: initialSymbol,
          interval: "60",
          autosize: true,
          locale: "en",
          theme: initialMode,
          timezone: "Etc/UTC",
          loading_screen: { backgroundColor: deskThemes[initialMode]["--desk-panel"] },
          overrides: chartColors(initialMode),
          // The desk's market picker owns the primary symbol. Compare still searches the feed.
          disabled_features: ["header_symbol_search", "symbol_search_hot_key"],
          favorites: { intervals: ["1", "5", "15", "60", "240", "1D"] },
        });
        widget = chart;
        chart.onChartReady(() => {
          if (disposed) return;
          let applied = initialMode;
          let changing = false;
          async function syncTheme() {
            if (changing) return;
            changing = true;
            try {
              while (!disposed) {
                const mode = useThemeStore.getState().mode;
                if (applied !== mode) {
                  await chart.changeTheme(mode);
                  if (disposed) return;
                  applied = mode;
                  if (mode !== useThemeStore.getState().mode) continue;
                }
                chart.applyOverrides(chartColors(mode));
                setToolbarColors(chart, mode);
                break;
              }
            } catch {
              if (!disposed) onFailure();
            } finally {
              changing = false;
            }
          }
          unsubscribe = useThemeStore.subscribe(() => void syncTheme());
          void syncTheme();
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
      unsubscribe?.();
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
