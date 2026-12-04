import { LoadingStatus } from "@/components/ui/spinner";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  CandleType,
  getSupportedIndicators,
  OverlayMode,
  YAxisType,
} from "klinecharts";
import {
  Check,
  ChevronDown,
  Crosshair,
  GitCompareArrows,
  Magnet,
  Maximize,
  Minimize,
  Minus,
  Search,
  Settings2,
  SlidersHorizontal,
  Spline,
  TrendingUp,
  Type,
  Undo2,
  ZoomIn,
} from "lucide-react";
import { assets } from "./model";
import {
  resolutions,
  type PriceSource,
  type Resolution,
} from "./phoenixCandles";
import { PhoenixAdvanced, libraryPath } from "./AdvancedChart";
import { comparisonId, usePhoenixCanvas } from "./usePhoenixCanvas";

const studies: Record<string, string> = {
  MA: "Simple moving average",
  EMA: "Exponential moving average",
  BOLL: "Bollinger bands",
  RSI: "Relative strength index",
  MACD: "Moving average convergence divergence",
  VOL: "Volume",
  SMA: "Smoothed moving average",
  KDJ: "Stochastic oscillator",
  AO: "Awesome oscillator",
  SAR: "Parabolic SAR",
  CCI: "Commodity channel index",
  OBV: "On-balance volume",
};
const onPrice = new Set(["MA", "EMA", "SMA", "BOLL", "SAR", "BBI", "AVP"]);
const indicators = getSupportedIndicators().filter(
  (name) => name !== comparisonId,
);
const periods = [
  ["1D", 1, "15"],
  ["5D", 5, "60"],
  ["1M", 30, "240"],
  ["3M", 90, "1D"],
  ["1Y", 365, "1D"],
] as const;
const tools = [
  ["segment", "Trend line", TrendingUp],
  ["horizontalStraightLine", "Horizontal line", Minus],
  ["fibonacciLine", "Fibonacci retracement", SlidersHorizontal],
  ["priceChannelLine", "Price channel", Spline],
] as const;

function PriceToggle({
  source,
  change,
}: {
  source: PriceSource;
  change: (v: PriceSource) => void;
}) {
  return (
    <div
      className="price-toggle"
      role="group"
      aria-label="Phoenix candle price"
    >
      {(["last", "mark"] as const).map((v) => (
        <button key={v} aria-pressed={source === v} onClick={() => change(v)}>
          {v === "last" ? "Last Price" : "Phoenix Perps Mark"}
        </button>
      ))}
    </div>
  );
}

function TerminalChart({
  symbol,
  source,
  setSource,
}: {
  symbol: string;
  source: PriceSource;
  setSource: (v: PriceSource) => void;
}) {
  const [interval, setInterval] = useState<Resolution>("60");
  const [range, setRange] = useState(0);
  const [compare, setCompare] = useState("");
  const [menu, setMenu] = useState("");
  const [search, setSearch] = useState("");
  const [enabled, setEnabled] = useState(["VOL"]);
  const [grid, setGrid] = useState(true);
  const [area, setArea] = useState(false);
  const [scale, setScale] = useState(YAxisType.Normal);
  const [magnet, setMagnet] = useState(false);
  const [drawing, setDrawing] = useState("");
  const [annotation, setAnnotation] = useState("");
  const [fullscreen, setFullscreen] = useState(false);
  const section = useRef<HTMLElement>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const drawn = useRef<string[]>([]);
  const pending = useRef<string | null>(null);
  const panes = useRef(new Map<string, string>());
  const { host, chart, status } = usePhoenixCanvas(
    symbol,
    source,
    interval,
    compare,
    range,
  );
  useEffect(() => {
    const changed = () =>
      setFullscreen(document.fullscreenElement === section.current);
    document.addEventListener("fullscreenchange", changed);
    return () => document.removeEventListener("fullscreenchange", changed);
  }, []);
  useEffect(() => {
    if (!menu) return;
    function outside(e: PointerEvent) {
      if (
        !(e.target instanceof Element) ||
        !section.current?.contains(e.target.closest("[data-chart-menu]"))
      )
        setMenu("");
    }
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setMenu("");
        trigger.current?.focus();
      }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", key);
    };
  }, [menu]);
  useEffect(() => {
    if (!chart) return;
    for (const [name, id] of panes.current)
      if (!enabled.includes(name)) {
        chart.removeIndicator(id, name);
        panes.current.delete(name);
      }
    for (const name of enabled)
      if (!panes.current.has(name)) {
        const pane = onPrice.has(name)
          ? { id: "candle_pane" }
          : { height: name === "VOL" ? 52 : 74, minHeight: 32 };
        const custom =
          name === "VOL"
            ? { name, shortName: "Volume (" + symbol + ")", calcParams: [] }
            : ["MA", "EMA"].includes(name)
              ? { name, calcParams: [20] }
              : name;
        const id = chart.createIndicator(custom, true, pane);
        if (id) panes.current.set(name, id);
      }
  }, [chart, enabled, symbol]);
  useEffect(() => {
    if (!chart || !compare) return;
    const pane = chart.createIndicator(
      { name: comparisonId, shortName: symbol + " / " + compare + " (%)" },
      false,
      { height: 76, minHeight: 40 },
    );
    return () => {
      if (pane) chart.removeIndicator(pane, comparisonId);
    };
  }, [chart, compare, symbol]);
  useEffect(() => {
    chart?.setStyles({
      grid: { show: grid },
      yAxis: { type: scale },
      candle: { type: area ? CandleType.Area : CandleType.CandleSolid },
    });
  }, [chart, grid, scale, area]);
  function cancelDrawing() {
    if (pending.current) chart?.removeOverlay(pending.current);
    pending.current = null;
    setDrawing("");
  }
  function draw(name: string, label?: string) {
    cancelDrawing();
    setMenu("");
    const id = chart?.createOverlay({
      name,
      extendData: label,
      mode: magnet ? OverlayMode.WeakMagnet : OverlayMode.Normal,
      onDrawEnd: ({ overlay }) => {
        drawn.current.push(overlay.id);
        pending.current = null;
        setDrawing("");
        return false;
      },
      onRemoved: ({ overlay }) => {
        drawn.current = drawn.current.filter((id) => id !== overlay.id);
        return false;
      },
    });
    if (typeof id === "string") {
      pending.current = id;
      setDrawing(name);
    }
  }
  function toggle(name: string) {
    setMenu(menu === name ? "" : name);
    setSearch("");
    trigger.current = document.activeElement as HTMLElement;
  }
  function pop(
    name: string,
    label: ReactNode,
    content: ReactNode,
    accessible?: string,
  ) {
    return (
      <div className="chart-menu-anchor" data-chart-menu>
        <button
          aria-label={accessible}
          title={accessible}
          aria-expanded={menu === name}
          onClick={() => toggle(name)}
        >
          {label}
        </button>
        {menu === name && (
          <div
            className="chart-popup"
            role="group"
            aria-label={accessible || name}
          >
            {content}
          </div>
        )}
      </div>
    );
  }
  function timeframe(v: Resolution) {
    setInterval(v);
    setRange(0);
    setMenu("");
  }
  function fullscreenClick() {
    void (
      fullscreen
        ? document.exitFullscreen()
        : section.current?.requestFullscreen()
    )?.catch(() => {});
  }
  return (
    <section
      ref={section}
      className="panel chart-panel phoenix-terminal"
      aria-label={symbol + " Phoenix price chart"}
      onKeyDown={(e) => {
        if (e.key === "Escape" && drawing) cancelDrawing();
      }}
    >
      <div className="chart-topline">
        <div
          className="chart-periods"
          role="group"
          aria-label="Candle interval"
        >
          {(["1", "5", "15", "60", "240"] as const).map((v) => (
            <button
              key={v}
              aria-pressed={interval === v}
              onClick={() => timeframe(v)}
            >
              {resolutions[v][0]}
            </button>
          ))}
          {pop(
            "Intervals",
            <>
              {interval === "1D" ? "1d" : null}
              <ChevronDown size={14} />
            </>,
            Object.entries(resolutions).map(([key, [label]]) => (
              <button
                key={key}
                aria-pressed={interval === key}
                onClick={() => timeframe(key as Resolution)}
              >
                {label}
              </button>
            )),
            "More intervals",
          )}
        </div>
        {pop(
          "Indicators",
          <>
            <i aria-hidden="true">ƒₓ</i> Indicators
          </>,
          <>
            <label className="chart-search">
              <Search size={14} />
              <input
                autoFocus
                placeholder="Find indicator"
                aria-label="Find indicator"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            <div className="study-list">
              {indicators
                .filter((n) =>
                  (n + " " + (studies[n] || ""))
                    .toLowerCase()
                    .includes(search.toLowerCase()),
                )
                .map((n) => (
                  <button
                    key={n}
                    aria-pressed={enabled.includes(n)}
                    onClick={() =>
                      setEnabled((prev) =>
                        prev.includes(n)
                          ? prev.filter((x) => x !== n)
                          : [...prev, n],
                      )
                    }
                  >
                    <span>{studies[n] || n}</span>
                    <small>
                      {enabled.includes(n) ? <Check size={14} /> : n}
                    </small>
                  </button>
                ))}
            </div>
          </>,
        )}
        <div className="chart-toolbar-end">
          {pop(
            "Compare",
            <>
              <GitCompareArrows size={15} />
              <span>{compare || "Compare"}</span>
            </>,
            <>
              <small>Change from first shared candle (%)</small>
              {["", ...assets.filter((a) => a !== symbol)].map((a) => (
                <button
                  key={a}
                  aria-pressed={a === compare}
                  onClick={() => {
                    setCompare(a);
                    setMenu("");
                  }}
                >
                  {a || "No comparison"}
                </button>
              ))}
            </>,
            "Compare markets",
          )}
          <PriceToggle source={source} change={setSource} />
          {pop(
            "Settings",
            <Settings2 size={17} />,
            <>
              <button aria-pressed={grid} onClick={() => setGrid(!grid)}>
                Grid lines {grid && <Check size={13} />}
              </button>
              <button aria-pressed={area} onClick={() => setArea(!area)}>
                Area chart {area && <Check size={13} />}
              </button>
            </>,
            "Chart settings",
          )}
          {document.fullscreenEnabled && (
            <button
              aria-label={
                fullscreen ? "Exit fullscreen chart" : "Fullscreen chart"
              }
              title="Fullscreen"
              onClick={fullscreenClick}
            >
              {fullscreen ? <Minimize size={16} /> : <Maximize size={16} />}
            </button>
          )}
        </div>
      </div>
      <div className="chart-body">
        <div className="drawing-rail" role="toolbar" aria-label="Drawing tools">
          <button
            aria-label="Crosshair"
            title="Crosshair"
            aria-pressed={!drawing}
            onClick={cancelDrawing}
          >
            <Crosshair />
          </button>
          {tools.map(([id, label, Icon]) => (
            <button
              key={id}
              aria-label={label}
              title={label}
              aria-pressed={drawing === id}
              onClick={() => draw(id)}
            >
              <Icon />
            </button>
          ))}
          {pop(
            "Annotation",
            <Type />,
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (annotation.trim())
                  draw("simpleAnnotation", annotation.trim());
              }}
            >
              <input
                autoFocus
                aria-label="Annotation text"
                placeholder="Annotation text"
                maxLength={80}
                value={annotation}
                onChange={(e) => setAnnotation(e.target.value)}
              />
              <button disabled={!annotation.trim()}>Place on chart</button>
            </form>,
            "Text annotation",
          )}
          <button
            aria-label="Magnet snap"
            title="Snap new drawings to candles"
            aria-pressed={magnet}
            onClick={() => setMagnet(!magnet)}
          >
            <Magnet />
          </button>
          <button
            aria-label="Zoom in"
            title="Zoom in"
            onClick={() => chart?.setBarSpace(chart.getBarSpace() * 1.4)}
          >
            <ZoomIn />
          </button>
          <button
            aria-label="Undo drawing"
            title="Undo last drawing"
            onClick={() => {
              if (pending.current) cancelDrawing();
              else {
                const id = drawn.current.pop();
                if (id) chart?.removeOverlay(id);
              }
            }}
          >
            <Undo2 />
          </button>
        </div>
        <div className="chart-surface">
          <div
            ref={host}
            className="phoenix-canvas"
            role="img"
            aria-label={
              symbol +
              " " +
              resolutions[interval][0] +
              " Phoenix " +
              source +
              " candlesticks and studies"
            }
          />
          {status && (
            <small role="status" className="candle-status">
              {status.startsWith("Loading") ? <LoadingStatus>{status}</LoadingStatus> : status}
            </small>
          )}
        </div>
      </div>
      <div className="chart-bottomline">
        <div role="group" aria-label="Visible date range">
          {periods.map(([label, days, res]) => (
            <button
              key={label}
              aria-pressed={range === days}
              onClick={() => {
                setInterval(res);
                setRange(days);
                chart?.scrollToRealTime();
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <small title="Phoenix Perps with UTC timestamps">{source === "mark" ? "Phoenix Perps Mark" : "Phoenix Perps Last"} (UTC)</small>
        <div role="group" aria-label="Price scale">
          {(
            [
              ["%", YAxisType.Percentage],
              ["log", YAxisType.Log],
            ] as const
          ).map(([label, mode]) => (
            <button
              key={label}
              aria-pressed={scale === mode}
              onClick={() => setScale(scale === mode ? YAxisType.Normal : mode)}
            >
              {label}
            </button>
          ))}
          <button
            aria-label="Fit candle history"
            onClick={() => {
              setScale(YAxisType.Normal);
              chart?.setBarSpace(
                Math.max(
                  1,
                  (host.current!.clientWidth - 85) /
                    Math.max(1, chart.getDataList().length),
                ),
              );
              chart?.scrollToRealTime();
            }}
          >
            Fit
          </button>
        </div>
      </div>
    </section>
  );
}

export default function PhoenixChart({ symbol }: { symbol: string }) {
  const [source, setSource] = useState<PriceSource>("mark");
  const [failed, setFailed] = useState(false);
  const fallback = useCallback(() => setFailed(true), []);
  if (libraryPath && !failed)
    return (
      <section
        className="panel chart-panel phoenix-terminal"
        aria-label="Phoenix price chart"
      >
        <div className="chart-topline licensed">
          <PriceToggle source={source} change={setSource} />
        </div>
        <PhoenixAdvanced symbol={symbol} source={source} onFailure={fallback} />
      </section>
    );
  return (
    <TerminalChart
      key={symbol}
      symbol={symbol}
      source={source}
      setSource={setSource}
    />
  );
}
