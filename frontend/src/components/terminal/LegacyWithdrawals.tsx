import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fetchJSON } from "../../lib/api";

type Side = "call" | "put";
export type WithdrawalOrder = { side: Side; action: "request" | "cancel" | "redeem"; amount: number };
type Holding = {
  mode?: "legacy" | "maker"; side: Side; free: string; equity: string | null;
  supply: string; shares: string; queued: string; head: boolean; live: number;
};
type Controls = { busy: boolean; submit: (order: WithdrawalOrder) => void };

function units(raw: string, decimals: number) {
  const text = raw.padStart(decimals + 1, "0");
  return text.slice(0, -decimals) + ("." + text.slice(-decimals)).replace(/0+$/, "").replace(/\.$/, "");
}

function WithdrawalCard({ holding, busy, submit }: Controls & { holding: Holding }) {
  const [input, setInput] = useState("");
  const { side, shares, head } = holding;
  const decimals = side === "call" ? 9 : 6;
  const currency = side === "call" ? "wSOL" : "USDA";
  const [whole, fraction = ""] = input.split(".");
  const amount = /^\d+(\.\d*)?$/.test(input) && fraction.length <= decimals
    ? BigInt(whole + fraction.padEnd(decimals, "0")) : 0n;
  const nav = holding.equity === null ? null : BigInt(holding.equity);
  const supply = BigInt(holding.supply);
  const queued = BigInt(holding.queued);
  const estimate = nav !== null && supply > 0n ? (queued || amount) * nav / supply : null;
  const canRedeem = head && estimate !== null && estimate <= BigInt(holding.free)
    && (queued < supply || holding.live === 0);
  return <article className="panel lp-card">
    <h3>{side === "call" ? "SOL covered calls" : "SOL cash-secured puts"}</h3>
    <dl className="ledger">
      <div><dt>Your shares</dt><dd>{units(shares, decimals)}</dd></div>
      {queued > 0n && <div><dt>Queued shares</dt><dd>{units(holding.queued, decimals)}</dd></div>}
      {estimate !== null && (queued || amount) > 0n && <div><dt>Estimated redemption</dt><dd>{units(estimate.toString(), decimals)} {currency}</dd></div>}
    </dl>
    {queued > 0n ? <>
      <p className="note">{head ? "First in the withdrawal queue." : "Waiting in the withdrawal queue."}</p>
      {head && <>
        <Button disabled={busy || !canRedeem} onClick={() => submit({ side, action: "redeem", amount: 0 })}>Redeem shares</Button>
        <Button variant="ghost" disabled={busy} onClick={() => submit({ side, action: "cancel", amount: 0 })}>Cancel request</Button>
      </>}
    </> : <>
      <label className="ticket-field">
        <span>Shares to withdraw</span>
        <input inputMode="decimal" type="text" value={input} maxLength={24} placeholder="0" onChange={e => setInput(e.target.value)} />
      </label>
      <Button className="primary" disabled={busy || amount <= 0n || amount > BigInt(shares) || amount > BigInt(Number.MAX_SAFE_INTEGER)}
        onClick={() => submit({ side, action: "request", amount: Number(amount) })}>Queue withdrawal</Button>
    </>}
  </article>;
}

export function LegacyWithdrawals({ owner, busy, submit }: Controls & { owner: string }) {
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const query = new URLSearchParams({ wallet: owner, withdrawals_only: "true" });
        const rows = await fetchJSON<Holding[]>("/api/devnet/vaults?" + query, { signal: ctl.signal });
        if (!ctl.signal.aborted) {
          setHoldings(rows.filter(v => v.mode !== "maker" && (BigInt(v.shares) > 0n || BigInt(v.queued) > 0n)));
          setFailed(false);
        }
      } catch {
        if (!ctl.signal.aborted) setFailed(true);
      }
      if (!ctl.signal.aborted) timer = setTimeout(refresh, 6000);
    }
    void refresh();
    return () => { ctl.abort(); clearTimeout(timer); };
  }, [owner, busy]);
  if (!holdings.length) return null;
  return <section aria-labelledby="legacy-withdrawals">
    <h2 id="legacy-withdrawals">Legacy pool withdrawals</h2>
    {failed && <p className="note" role="status">Refreshing withdrawal balances…</p>}
    <div className="lp-grid">{holdings.map(holding =>
      <WithdrawalCard key={holding.side} holding={holding} busy={busy || failed} submit={submit} />
    )}</div>
  </section>;
}
