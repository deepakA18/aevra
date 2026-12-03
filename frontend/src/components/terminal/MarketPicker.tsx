import { useRef, useState } from "react";
import { Check, ChevronDown, Search, Star, X } from "lucide-react";
import { AssetIcon } from "./AssetIcon";
import { assets, price, valid, type Chain } from "./model";

const directory: Record<string, [string, string]> = {
  SOL: ["Solana", "Crypto"],
  BTC: ["Bitcoin", "Crypto"],
  ETH: ["Ethereum", "Crypto"],
  HYPE: ["Hyperliquid", "Crypto"],
  ZEC: ["Zcash", "Crypto"],
  GOLD: ["Gold", "Commodities"],
  SILVER: ["Silver", "Commodities"],
  ANT: ["Anthropic", "Equities"],
  SPCX: ["SpaceX", "Equities"],
  NVDA: ["NVIDIA", "Equities"],
};
const saveKey = "aevra.favorite-markets";
function readFavorites(): string[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(saveKey) ?? "[]");
    return Array.isArray(stored)
      ? stored.filter((s) => assets.includes(s))
      : [];
  } catch {
    return [];
  }
}

export function MarketPicker({
  symbol,
  chain,
  select,
}: {
  symbol: string;
  chain: Chain | null;
  select: (s: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState("All");
  const [favorites, setFavorites] = useState(readFavorites);
  const matches = assets.filter((s) => {
    const [name, category] = directory[s];
    return (
      (group === "All" ||
        category === group ||
        (group === "Favorites" && favorites.includes(s))) &&
      (s + " " + name).toLowerCase().includes(query.trim().toLowerCase())
    );
  });
  function choose(s: string) {
    if (s !== symbol) select(s);
    dialog.current?.close();
  }
  function toggle(s: string) {
    const next = favorites.includes(s)
      ? favorites.filter((v) => v !== s)
      : [...favorites, s];
    setFavorites(next);
    try {
      localStorage.setItem(saveKey, JSON.stringify(next));
    } catch {
      /* Storage can be disabled. */
    }
  }
  function show() {
    const box = trigger.current!.getBoundingClientRect();
    const picker = dialog.current!;
    picker.style.setProperty(
      "--picker-top",
      Math.max(8, Math.min(box.bottom + 6, window.innerHeight / 2)) + "px",
    );
    picker.style.setProperty(
      "--picker-left",
      Math.max(8, Math.min(box.left, window.innerWidth - 800)) + "px",
    );
    setGroup("All");
    setQuery("");
    setOpen(true);
    picker.showModal();
    search.current?.focus();
  }
  return (
    <>
      <button
        ref={trigger}
        className="market-trigger"
        aria-label={"Select market, " + symbol}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={show}
      >
        <AssetIcon symbol={symbol} />
        <span>
          <strong>
            {symbol} <em>/ USD</em>
          </strong>
        </span>
        <ChevronDown size={15} />
      </button>
      <dialog
        ref={dialog}
        aria-label="Select market"
        className="markets-dialog"
        onClose={() => {
          setOpen(false);
          trigger.current?.focus();
        }}
        onClick={(e) => {
          if (e.target === dialog.current) {
            const r = dialog.current!.getBoundingClientRect();
            if (
              e.clientX < r.left ||
              e.clientX > r.right ||
              e.clientY < r.top ||
              e.clientY > r.bottom
            )
              dialog.current?.close();
          }
        }}
      >
        <div className="market-search">
          <Search size={17} />
          <input
            ref={search}
            type="search"
            aria-label="Search markets"
            placeholder="Search markets"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                dialog.current
                  ?.querySelector<HTMLButtonElement>(".choose-market")
                  ?.focus();
              } else if (e.key === "Enter" && matches.length === 1) {
                e.preventDefault();
                choose(matches[0]);
              }
            }}
          />
          <button
            aria-label="Close market picker"
            onClick={() => dialog.current?.close()}
          >
            <X size={16} />
          </button>
        </div>
        <div className="market-categories" aria-label="Filter markets">
          {["All", "Favorites", "Crypto", "Commodities", "Equities"].map(
            (c) => (
              <button
                key={c}
                aria-pressed={c === group}
                onClick={() => setGroup(c)}
              >
                {c}
              </button>
            ),
          )}
        </div>
        <div className="market-results">
          <table>
            <thead>
              <tr>
                <th colSpan={2}>Market</th>
                <th>Last reference</th>
                <th>Series</th>
                <th>Quotes</th>
              </tr>
            </thead>
            <tbody>
              {matches.map((s) => {
                const rows = chain?.series.filter((r) => r.symbol === s) ?? [];
                const last = rows.reduce<(typeof rows)[number] | undefined>(
                  (a, b) => (!a || a.observed < b.observed ? b : a),
                  undefined,
                );
                const quoting = rows.some((r) => valid(r) && r.capacity > 0);
                return (
                  <tr
                    key={s}
                    onClick={() => choose(s)}
                    className={s === symbol ? "current-market" : ""}
                  >
                    <td>
                      <button
                        className="favorite"
                        aria-label={"Favorite " + s}
                        aria-pressed={favorites.includes(s)}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggle(s);
                        }}
                      >
                        <Star
                          size={15}
                          fill={favorites.includes(s) ? "currentColor" : "none"}
                        />
                      </button>
                    </td>
                    <td>
                      <button
                        className="choose-market"
                        aria-label={"Select " + s}
                        onClick={(e) => {
                          e.stopPropagation();
                          choose(s);
                        }}
                        onKeyDown={(e) => {
                          if (e.key !== "ArrowDown" && e.key !== "ArrowUp")
                            return;
                          e.preventDefault();
                          const buttons = Array.from(
                            dialog.current!.querySelectorAll<HTMLButtonElement>(
                              ".choose-market",
                            ),
                          );
                          buttons[
                            (buttons.indexOf(e.currentTarget) +
                              (e.key === "ArrowDown" ? 1 : -1) +
                              buttons.length) %
                              buttons.length
                          ]?.focus();
                        }}
                      >
                        <AssetIcon symbol={s} />
                        <span>
                          <b>{s}</b>
                          <small>{directory[s][0]}</small>
                        </span>
                        {s === symbol && <Check size={14} />}
                      </button>
                    </td>
                    <td>{last?.observed ? "$" + price(last.spot / 1e6) : "—"}</td>
                    <td>{chain ? rows.length : "—"}</td>
                    <td>
                      {!chain
                        ? "Unavailable"
                        : !rows.length
                          ? "Unlisted"
                          : quoting
                            ? "Quoting"
                            : "Paused"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!matches.length && (
            <p className="empty">
              {query
                ? "No matching markets."
                : "Star a market to add it to Favorites."}
            </p>
          )}
        </div>
      </dialog>
    </>
  );
}
