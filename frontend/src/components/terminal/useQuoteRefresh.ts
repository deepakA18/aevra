import { useEffect, useRef, useState } from "react";
import { fetchJSON } from "../../lib/api";
import { type Row, valid } from "./model";

export function needsQuote(row: Row, now: number) {
  return !row.rfq && row.prop && !row.touched && row.pool_live !== 8 &&
    (!row.revision || !valid(row, now) || Math.min(row.expiry, row.observed + 60) - now < 15);
}

export function reviewableAsk(row: Row, now: number) {
  return row.revision > 0 && row.capacity > 0 && row.pool_live !== 8 &&
    valid(row, now) && Math.min(row.expiry, row.observed + 60) > now + 3;
}

export function unavailableAsk(row: Row, now: number, refreshStatus: string) {
  if (row.touched) return "Payout boundary reached.";
  if (row.pool_live === 8) return "Pool at pilot capacity (8/8 slots)";
  if (needsQuote(row, now) && refreshStatus) return refreshStatus;
  if (row.rfq && !valid(row, now)) return "Settlement mark is stale.";
  return `No live ask for ${row.symbol} at this strike.`;
}

export function useQuoteRefresh(rows: Row[], now: number, reloadChain: () => Promise<void>) {
  const needsStandingQuote = rows.some(row => needsQuote(row, now));
  const markets = [...new Set(rows.filter(row => row.rfq || needsQuote(row, now)).map(row => row.symbol))].sort().join(",");
  const lastRequest = useRef(new Map<string, number>());
  const [failed, setFailed] = useState(false);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setFailed(false);
    setSlow(false);
    if (!markets) return;
    let active = true;
    let pending = false;
    const controller = new AbortController();
    async function wake() {
      if (pending || document.visibilityState !== "visible") return;
      const time = Date.now();
      const due = markets.split(",").filter(s => time - (lastRequest.current.get(s) ?? 0) >= 5000);
      if (!due.length) return;
      pending = true;
      const results = await Promise.allSettled(due.map(s => {
        lastRequest.current.set(s, time);
        return fetchJSON("/api/quote/refresh?market=" + encodeURIComponent(s), {
          method: "POST", signal: controller.signal,
        });
      }));
      pending = false;
      if (active) setFailed(results.some(r => r.status === "rejected"));
    }
    void wake();
    // One wake keeps worker demand alive for 75s. Normal chain polling picks up recovery.
    const timer = window.setInterval(wake, 30000);
    const poll = window.setTimeout(() => {
      if (document.visibilityState === "visible") void reloadChain().catch(() => {});
    }, 2000);
    const timeout = window.setTimeout(() => setSlow(true), 6000);
    document.addEventListener("visibilitychange", wake);
    return () => {
      active = false;
      controller.abort();
      clearInterval(timer);
      clearTimeout(poll);
      clearTimeout(timeout);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [markets, reloadChain]);
  return needsStandingQuote ? (failed ? "Quote service unavailable." :
    slow ? "No executable ask at this strike." : "Refreshing live market quote…") : "";
}
