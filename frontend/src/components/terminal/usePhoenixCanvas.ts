import { useEffect, useRef, useState } from "react";
import {
  dispose,
  init,
  LineType,
  LoadDataType,
  registerIndicator,
  type Chart,
  type KLineData,
} from "klinecharts";
import {
  fetchBars,
  resolutions,
  type PriceSource,
  type Resolution,
} from "./phoenixCandles";
import { useThemeStore } from "../../ThemeContext";
import { deskThemes } from "../../theme";
import { price } from "./model";

export const comparisonId = "PHOENIX_COMPARE";
registerIndicator({
  name: comparisonId,
  shortName: "Change (%)",
  precision: 2,
  figures: [
    { key: "base", title: "Asset ", type: "line" },
    { key: "other", title: "Compare ", type: "line" },
  ],
  calc(data) {
    const anchor = data.find((b) => b.comparisonClose > 0);
    return data.map((b) =>
      !anchor || b.timestamp < anchor.timestamp
        ? {}
        : {
            base: 100 * (b.close / anchor.close - 1),
            other:
              b.comparisonClose > 0
                ? 100 * (b.comparisonClose / anchor.comparisonClose - 1)
                : undefined,
          },
    );
  },
});

export function usePhoenixCanvas(
  symbol: string,
  source: PriceSource,
  interval: Resolution,
  compare: string,
  rangeDays: number,
) {
  const mode = useThemeStore(s => s.mode);
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  const [status, setStatus] = useState("");
  useEffect(() => {
    const element = host.current!;
    const instance = init(element, { locale: "en-US", timezone: "Etc/UTC" });
    if (!instance) {
      setStatus("The chart could not start.");
      return;
    }
    instance.setOffsetRightDistance(24);
    const observer = new ResizeObserver(() => {
      if (element.clientWidth && element.clientHeight) instance.resize();
    });
    observer.observe(element);
    setChart(instance);
    return () => {
      observer.disconnect();
      dispose(instance);
    };
  }, []);

  useEffect(() => {
    if (!chart) return;
    const deskTheme = deskThemes[mode];
    chart.setStyles(mode);
    const changeColors = {
      upColor: deskTheme["--desk-gain"],
      downColor: deskTheme["--desk-loss"],
      noChangeColor: deskTheme["--desk-muted"],
    };
    const axis = {
      axisLine: { show: false },
      tickLine: { show: false },
      tickText: { color: deskTheme["--desk-muted"], size: 11 },
    };
    chart.setStyles({
      grid: {
        horizontal: { color: deskTheme["--desk-line"], style: LineType.Solid },
        vertical: { color: deskTheme["--desk-line"], style: LineType.Solid },
      },
      xAxis: axis,
      yAxis: axis,
      separator: { color: deskTheme["--desk-line"] },
      candle: {
        bar: {
          ...changeColors,
          upBorderColor: deskTheme["--desk-gain"],
          downBorderColor: deskTheme["--desk-loss"],
          upWickColor: deskTheme["--desk-gain"],
          downWickColor: deskTheme["--desk-loss"],
        },
        priceMark: {
          high: { show: false }, low: { show: false },
          last: { ...changeColors, text: { color: deskTheme["--desk-panel"] } },
        },
        tooltip: {
          text: { color: deskTheme["--desk-muted"], size: 12 },
          custom: ({ current }: { current: KLineData | null }) => {
            if (!current) return [];
            const color = current.close >= current.open ? deskTheme["--desk-gain"] : deskTheme["--desk-loss"];
            const legend = (["open", "high", "low", "close"] as const).map(
              (key) => ({
                title: key[0].toUpperCase() + " ",
                value: { text: price(current[key]), color },
              }),
            );
            if (current.turnover !== undefined)
              legend.push({
                title: "Vol (USDC) ",
                value: {
                  text: current.turnover.toLocaleString("en-US", {
                    maximumFractionDigits: 0,
                  }),
                  color,
                },
              });
            return legend;
          },
        },
      },
      indicator: { ohlc: changeColors, bars: [{ ...changeColors }] },
      overlay: { line: { color: deskTheme["--desk-chart"] }, point: { color: deskTheme["--desk-chart"] } },
    });
  }, [chart, mode]);

  useEffect(() => {
    if (!chart) return;
    const controller = new AbortController();
    const { signal } = controller;
    const step = resolutions[interval][1] * 60000;
    let timer: ReturnType<typeof setTimeout>;
    let lastTime = 0;
    chart.clearData();
    setStatus("Loading Phoenix candles…");
    async function page(start: number, end: number) {
      const [primary, comparison] = await Promise.all([
        fetchBars(symbol, source, interval, start, end, 200, signal),
        compare
          ? fetchBars(compare, source, interval, start, end, 200, signal).catch(
              () => [],
            )
          : Promise.resolve([]),
      ]);
      const closes = new Map(comparison.map((b) => [b.time, b.close]));
      return primary.map((b) => ({
        ...b,
        timestamp: b.time,
        comparisonClose: closes.get(b.time),
      }));
    }
    // History requests and updates use the same selected price and interval.
    chart.setLoadDataCallback(async ({ type, data, callback }) => {
      if (!data || type !== LoadDataType.Forward) {
        callback([], false);
        return;
      }
      try {
        const bars = await page(
          Math.max(0, data.timestamp - 200 * step),
          data.timestamp,
        );
        if (!signal.aborted) callback(bars, bars.length > 0);
      } catch {
        if (!signal.aborted) {
          callback([], false);
          setStatus("Earlier Phoenix candles unavailable");
        }
      }
    });
    async function refresh() {
      const end = Date.now() + 1;
      const latestBucket = Math.floor((end - 1) / step) * step;
      const count = rangeDays
        ? Math.ceil((rangeDays * 86400000) / step) + 1
        : 200;
      const start = lastTime
        ? Math.max(lastTime, latestBucket - 199 * step)
        : latestBucket - (count - 1) * step;
      try {
        const bars: KLineData[] = [];
        for (let from = start; from < end; from += 200 * step) {
          bars.push(...(await page(from, Math.min(end, from + 200 * step))));
        }
        if (signal.aborted) return;
        if (!bars.length) {
          setStatus(
            lastTime
              ? "Waiting for the next Phoenix candle"
              : "No Phoenix candles in this period",
          );
          return;
        }
        if (!lastTime || start > lastTime) {
          chart!.applyNewData(bars, true);
          chart!.setBarSpace(
            rangeDays
              ? Math.max(1, (host.current!.clientWidth - 85) / count)
              : 6,
          );
          chart!.scrollToRealTime();
        } else {
          for (const b of bars) chart!.updateData(b);
        }
        lastTime = bars[bars.length - 1].timestamp;
        chart!.setPriceVolumePrecision(
          bars[bars.length - 1].close < 1 ? 4 : 2,
          2,
        );
        setStatus(
          compare && bars.every((b) => b.comparisonClose === undefined)
            ? "Waiting for " + compare + " comparison candles"
            : "",
        );
      } catch {
        if (!signal.aborted)
          setStatus(
            lastTime
              ? "Showing the last candles while the Phoenix feed reconnects"
              : "Phoenix candle feed unavailable",
          );
      } finally {
        if (!signal.aborted) timer = setTimeout(refresh, 15000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [chart, symbol, source, interval, compare, rangeDays]);
  return { host, chart, status };
}
