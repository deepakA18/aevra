import { assets } from "./model";
import {
  fetchBars,
  resolutions,
  type PhoenixBar,
  type PriceSource,
  type Resolution,
} from "./phoenixCandles";

export const ticker = (symbol: string, source: PriceSource) =>
  "PHOENIX:" + symbol + "." + source.toUpperCase();
const instruments = assets.flatMap((symbol) =>
  (["mark", "last"] as const).map((source) => ({
    symbol,
    source,
    ticker: ticker(symbol, source),
    description: symbol + " perpetual · " + source + " price",
  })),
);
const supported = Object.keys(resolutions);
type SymbolInfo = { ticker: string };
type Fail = (message: string) => void;
type Subscription = {
  controller: AbortController;
  timer?: ReturnType<typeof setTimeout>;
};
const waitForLibrary = (fn: () => void) => setTimeout(fn, 0);

export function createPhoenixFeed() {
  const subscriptions = new Map<string, Subscription>();
  const history = new AbortController();
  function unsubscribeBars(id: string) {
    const sub = subscriptions.get(id);
    sub?.controller.abort();
    clearTimeout(sub?.timer);
    subscriptions.delete(id);
  }
  const configuration = {
    supported_resolutions: supported,
    supports_search: true,
    exchanges: [{ value: "PHOENIX", name: "Phoenix", desc: "Phoenix Perps" }],
    symbols_types: [{ name: "Perpetuals", value: "futures" }],
  };
  return {
    dispose() {
      history.abort();
      for (const id of subscriptions.keys()) unsubscribeBars(id);
    },
    datafeed: {
      onReady(done: (config: typeof configuration) => void) {
        waitForLibrary(() => done(configuration));
      },
      searchSymbols(
        query: string,
        _exchange: string,
        _type: string,
        done: (items: object[]) => void,
      ) {
        const matches = instruments
          .filter((i) => i.ticker.includes(query.toUpperCase()))
          .map((i) => ({
            symbol: i.ticker.split(":")[1],
            full_name: i.ticker,
            ticker: i.ticker,
            description: i.description,
            exchange: "PHOENIX",
            type: "futures",
          }));
        waitForLibrary(() => done(matches));
      },
      resolveSymbol(name: string, done: (info: object) => void, fail: Fail) {
        const i = instruments.find(
          (i) => i.ticker === name || i.ticker.split(":")[1] === name,
        );
        waitForLibrary(() =>
          i
            ? done({
                ticker: i.ticker,
                name: i.ticker.split(":")[1],
                description: i.description,
                type: "futures",
                session: "24x7",
                timezone: "Etc/UTC",
                exchange: "PHOENIX",
                listed_exchange: "PHOENIX",
                minmov: 1,
                pricescale: 10000,
                has_intraday: true,
                intraday_multipliers: ["1", "5", "15", "60", "240"],
                has_daily: true,
                supported_resolutions: supported,
                format: "price",
                volume_precision: 3,
                data_status: "streaming",
              })
            : fail("unknown_symbol"),
        );
      },
      async getBars(
        info: SymbolInfo,
        res: Resolution,
        period: { from: number; to: number; countBack: number },
        done: (bars: PhoenixBar[], meta: { noData: boolean }) => void,
        fail: Fail,
      ) {
        const i = instruments.find((i) => i.ticker === info.ticker);
        if (!i || !resolutions[res])
          return waitForLibrary(() =>
            fail("Unknown Phoenix instrument or interval"),
          );
        const step = resolutions[res][1] * 60000;
        let end = Math.min(period.to * 1000, Date.now() + 1);
        const start = Math.max(
          0,
          Math.min(
            period.from * 1000,
            Math.floor(end / step) * step - period.countBack * step,
          ),
        );
        let bars: PhoenixBar[] = [];
        try {
          // Bound each HTTP request and let TradingView page further back when needed.
          while (end > start && bars.length < period.countBack) {
            const from = Math.max(start, (Math.ceil(end / step) - 200) * step);
            const page = await fetchBars(
              i.symbol,
              i.source,
              res,
              from,
              end,
              200,
              history.signal,
            );
            bars = page.concat(bars);
            end = from;
          }
          if (!history.signal.aborted)
            done(bars, { noData: bars.length === 0 });
        } catch {
          if (!history.signal.aborted)
            fail("Phoenix candle history unavailable");
        }
      },
      subscribeBars(
        info: SymbolInfo,
        res: Resolution,
        update: (bar: PhoenixBar) => void,
        id: string,
        resetCache: () => void,
      ) {
        unsubscribeBars(id);
        const i = instruments.find((i) => i.ticker === info.ticker);
        if (!i || !resolutions[res]) return;
        const sub: Subscription = { controller: new AbortController() };
        subscriptions.set(id, sub);
        const step = resolutions[res][1] * 60000;
        let latest = 0;
        async function poll() {
          const now = Date.now();
          try {
            const start = Math.floor(now / step) * step - step;
            const bars = await fetchBars(
              i!.symbol,
              i!.source,
              res,
              start,
              now + 1,
              2,
              sub.controller.signal,
            );
            if (sub.controller.signal.aborted) return;
            if (latest && latest < start && bars.length) resetCache();
            for (const bar of bars) {
              // On first poll only the latest bar can amend the last history candle.
              if (latest ? bar.time < latest : bar !== bars[bars.length - 1])
                continue;
              update({ ...bar });
              latest = bar.time;
            }
          } catch {
            /* Retry a temporary feed outage with the last observed bar intact. */
          }
          if (!sub.controller.signal.aborted)
            sub.timer = setTimeout(poll, 15000);
        }
        void poll();
      },
      unsubscribeBars,
    },
  };
}
