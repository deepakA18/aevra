import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
} from "react";
import { ArrowDownRight, ArrowUpRight, Crosshair } from "lucide-react";
import { fmt, grossClosePrice, valid, type Row, type Analytics } from "./model";

const book = ["Bid / close", "Mark", "Ask"] as const;
const details = [
  "Size",
  "Delta",
  "Funding / h",
  "Gamma",
  "Max payout",
] as const;
const putMetrics = [...book, ...details];
const callMetrics = [...[...details].reverse(), ...book];
type Metric = (typeof book)[number] | (typeof details)[number];
const bidHelp =
  "Gross close value per contract before accrued funding. Available to existing holders.";

function QuoteCell({
  side,
  value,
  label,
  selected,
  onSelect,
}: {
  side: "bid" | "ask";
  value?: number;
  label: string;
  selected?: boolean;
  onSelect?: () => void;
}) {
  const node = useRef<HTMLSpanElement>(null);
  const previous = useRef(value);
  useEffect(() => {
    const last = previous.current;
    previous.current = value;
    if (
      last == null ||
      value == null ||
      last === value ||
      !node.current?.getClientRects().length ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    )
      return;
    const direction = value > last ? "--desk-gain" : "--desk-loss";
    const animation = node.current.animate(
      [
        { backgroundColor: `color-mix(in srgb, var(${direction}) 30%, transparent)` },
        { backgroundColor: "transparent" },
      ],
      { duration: 480, easing: "ease-out" },
    );
    return () => animation.cancel();
  }, [side, value]);
  const text = value == null ? "—" : fmt(value);
  const content = (
    <span className="quote-price" ref={node}>
      {text}
    </span>
  );
  return onSelect ? (
    <button
      className="book-quote quote-ask chain-select"
      data-available={value != null}
      aria-pressed={selected}
      aria-label={label}
      title={value == null ? label : label + " · Ask " + text + " USDC"}
      onClick={onSelect}
    >
      {content}
    </button>
  ) : (
    <span
      className={"book-quote quote-" + side}
      data-available={value != null}
      title={value == null ? label : label + " " + text + " USDC."}
    >
      {content}
    </span>
  );
}

export function OptionChainPanel({
  rows,
  planned = [],
  referenceSpot,
  row,
  select,
  analytics,
}: {
  rows: Row[];
  planned?: number[];
  referenceSpot?: number;
  row: Row;
  select: (s: string) => void;
  analytics: Analytics | null;
}) {
  const ladder = useRef<HTMLDivElement>(null);
  const centeredMarket = useRef("");
  const drag = useRef<{
    x: number;
    y: number;
    left: number;
    top: number;
    active: boolean;
  } | null>(null);
  const [count, setCount] = useState<number | "all">(20);
  const allStrikes = [
    ...new Set([...planned, ...rows.map((r) => r.strike)]),
  ].sort((a, b) => a - b);
  const reference = referenceSpot || row.strike;
  const atm = allStrikes.reduce(
    (best, k) =>
      Math.abs(k - reference) < Math.abs(best - reference) ? k : best,
    allStrikes[0],
  );
  const size =
    count === "all" ? allStrikes.length : Math.min(count, allStrikes.length);
  const start = Math.max(
    0,
    Math.min(
      allStrikes.length - size,
      allStrikes.indexOf(atm) - Math.floor(size / 2),
    ),
  );
  const strikes = allStrikes.slice(start, start + size);
  const centerKey = row.symbol + "/" + count;
  const levels = strikes.flatMap((strike) => {
    const calls = rows
      .filter((r) => r.strike === strike && r.cap)
      .sort((a, b) => a.cap - b.cap);
    const puts = rows.filter((r) => r.strike === strike && !r.cap);
    return Array.from(
      { length: Math.max(1, calls.length, puts.length) },
      (_, i) => ({
        strike,
        call: calls[i],
        put: puts[i],
        key: calls[i]?.address ?? puts[i]?.address ?? String(strike),
      }),
    );
  });

  function centerStrike() {
    const pane = ladder.current?.querySelector<HTMLElement>(".strike-rail");
    const target = pane?.querySelector<HTMLElement>("[data-atm=true]");
    if (!pane || !target || !pane.clientHeight) return false;
    const heading = pane.querySelector("thead")!.getBoundingClientRect().height;
    const top =
      pane.scrollTop +
      target.getBoundingClientRect().top -
      pane.getBoundingClientRect().top -
      (pane.clientHeight + heading - target.offsetHeight) / 2;
    for (const other of ladder.current!.querySelectorAll<HTMLElement>(
      ".ladder-pane",
    ))
      other.scrollTop = top;
    return true;
  }
  useLayoutEffect(() => {
    const el = ladder.current!;
    function initialize() {
      if (
        atm == null ||
        centeredMarket.current === centerKey ||
        !centerStrike()
      )
        return;
      centeredMarket.current = centerKey;
      el.querySelectorAll<HTMLElement>(".chain-wing").forEach((pane) => {
        pane.scrollLeft = 0;
      });
    }
    initialize();
    const observer = new ResizeObserver(initialize);
    observer.observe(el);
    return () => observer.disconnect();
  }, [centerKey, atm]);

  function syncStrikeRows(source: HTMLDivElement) {
    for (const pane of ladder.current!.querySelectorAll<HTMLElement>(
      ".ladder-pane",
    )) {
      if (pane === source) continue;
      if (Math.abs(pane.scrollTop - source.scrollTop) > 1)
        pane.scrollTop = source.scrollTop;
    }
  }

  function startDrag(e: PointerEvent<HTMLDivElement>) {
    if (
      e.pointerType !== "mouse" ||
      e.button !== 0 ||
      (e.target as HTMLElement).closest("button")
    )
      return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = {
      x: e.clientX,
      y: e.clientY,
      left: e.currentTarget.scrollLeft,
      top: e.currentTarget.scrollTop,
      active: false,
    };
  }
  function pan(e: PointerEvent<HTMLDivElement>) {
    const origin = drag.current;
    if (!origin || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    const dx = e.clientX - origin.x,
      dy = e.clientY - origin.y;
    if (!origin.active && Math.abs(dx) + Math.abs(dy) < 4) return;
    origin.active = true;
    e.currentTarget.scrollLeft = origin.left - dx;
    e.currentTarget.scrollTop = origin.top - dy;
  }
  function cell(contract: Row, metric: Metric) {
    const live = valid(contract);
    switch (metric) {
      case "Bid / close": {
        const age = Math.floor(Date.now() / 1000) - contract.observed;
        const closeable =
          contract.touched || (contract.observed > 0 && age >= 0 && age <= 60);
        return (
          <QuoteCell
            key={contract.address}
            side="bid"
            value={closeable ? grossClosePrice(contract) : undefined}
            label={bidHelp}
          />
        );
      }
      case "Ask":
        return (
          <QuoteCell
            key={contract.address}
            side="ask"
            value={live && contract.capacity > 0 ? contract.ask : undefined}
            selected={contract.address === row.address}
            onSelect={() => select(contract.address)}
            label={`Select ${contract.symbol} $${fmt(contract.strike)} ${contract.cap ? "call capped at $" + fmt(contract.cap) : "put"}`}
          />
        );
      case "Mark":
        return contract.observed
          ? fmt(contract.mark, 2)
          : plannedCell(contract.strike, contract.cap ? "call" : "put", metric);
      case "Size":
        return live ? contract.capacity : 0;
      case "Funding / h":
        return live ? fmt(contract.daily_funding / 24) : "—";
      case "Max payout":
        return fmt(
          contract.cap ? contract.cap - contract.strike : contract.strike,
        );
      default: {
        const greek = analytics?.greeks[contract.address];
        const age = greek ? Date.now() / 1000 - greek.observed : Infinity;
        return greek && age >= 0 && age <= 60
          ? greek[metric === "Delta" ? "delta" : "gamma"].toPrecision(4)
          : "—";
      }
    }
  }
  function plannedCell(strike: number, side: "call" | "put", metric: Metric) {
    const model = analytics?.ladder_models?.[strike]?.[side];
    if (metric === "Ask" || metric === "Bid / close")
      return (
        <QuoteCell
          side={metric === "Ask" ? "ask" : "bid"}
          label="Unlisted strike"
        />
      );
    if (metric === "Max payout") return fmt(strike);
    if (model && metric === "Mark")
      return <span title="Indicative model value">{fmt(model.mark, 2)}</span>;
    if (model && metric === "Delta") return model.delta.toPrecision(4);
    return "—";
  }
  const interaction = {
    tabIndex: 0,
    onScroll: (e: React.UIEvent<HTMLDivElement>) =>
      syncStrikeRows(e.currentTarget),
    onPointerDown: startDrag,
    onPointerMove: pan,
    onLostPointerCapture: () => {
      drag.current = null;
    },
  };
  function wing(side: "call" | "put") {
    const columns = side === "call" ? callMetrics : putMetrics;
    const name = side === "call" ? "Calls" : "Puts";
    return (
      <div
        className={"ladder-pane chain-wing " + side + "-wing"}
        dir={side === "call" ? "rtl" : "ltr"}
        role="region"
        aria-label={name + " columns"}
        {...interaction}
      >
        <table dir="ltr" aria-label={name}>
          <thead>
            <tr>
              {columns.map((m) => (
                <th
                  key={m}
                  scope="col"
                  title={m === "Bid / close" ? bidHelp : undefined}
                >
                  {m}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {levels.map((level) => (
              <tr
                key={level.key}
                data-selected={level[side]?.address === row.address}
                data-itm={
                  !!referenceSpot &&
                  (side === "call"
                    ? level.strike < reference
                    : level.strike > reference)
                }
              >
                {columns.map((m) => (
                  <td key={m}>
                    {level[side]
                      ? cell(level[side], m)
                      : plannedCell(level.strike, side, m)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <div className="chain-view">
      <div className="chain-context">
        <label className="strike-count">
          Strikes{" "}
          <select
            aria-label="Strikes"
            value={count}
            onChange={(e) =>
              setCount(
                e.target.value === "all" ? "all" : Number(e.target.value),
              )
            }
          >
            {[10, 15, 20, 30, 40, "all"].map((n) => (
              <option key={n} value={n}>
                {n === "all" ? "All" : n}
              </option>
            ))}
          </select>
        </label>
        <button
          className="center-strike"
          disabled={atm == null}
          onClick={centerStrike}
          title="Center the nearest strike"
        >
          <Crosshair size={14} />
          Center ATM
        </button>
        <small>
          Model vol{" "}
          <b>
            {analytics?.model_vol != null
              ? (analytics.model_vol * 100).toFixed(1) + "%"
              : "—"}
          </b>
        </small>
      </div>
      <div className="ladder-titles">
        <b>
          Calls <ArrowUpRight size={14} aria-hidden="true" />
        </b>
        <b>Strike</b>
        <b>
          Puts <ArrowDownRight size={14} aria-hidden="true" />
        </b>
      </div>
      <div className="chain-ladder" ref={ladder}>
        {wing("call")}
        <div
          className="ladder-pane strike-rail"
          role="region"
          aria-label="Strike ladder"
          {...interaction}
        >
          <table aria-label="Strikes in USD">
            <thead>
              <tr>
                <th scope="col">USD</th>
              </tr>
            </thead>
            <tbody>
              {levels.map((level) => (
                <tr
                  key={level.key}
                  data-atm={level.strike === atm}
                  data-selected={level.strike === row.strike}
                >
                  <th scope="row">
                    {fmt(level.strike)}
                    {referenceSpot && level.strike === atm ? (
                      <small
                        title={
                          "Nearest to observed spot $" + fmt(referenceSpot)
                        }
                      >
                        ATM
                      </small>
                    ) : null}
                  </th>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {wing("put")}
      </div>
    </div>
  );
}
