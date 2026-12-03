import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fetchJSON } from "../../lib/api";

type Side = "call" | "put";
type Action = "deposit" | "request" | "cancel" | "redeem";
export type LiquidityOrder = {side: Side; action: Action; amount: number; minimum: number};
type Vault = {
  side: Side; free: string; locked: string; equity: string | null; supply: string;
  shares: string; queued: string; head: boolean; live: number;
};

function units(raw: string, decimals: number) {
  const text = raw.padStart(decimals + 1, "0");
  return text.slice(0, -decimals) + ("." + text.slice(-decimals)).replace(/0+$/, "").replace(/^\.$/, "");
}

function Card({v, owner, busy, submit, connect}: {
  v: Vault; owner?: string; busy: boolean; submit: (order: LiquidityOrder) => void; connect: () => void;
}) {
  const [action, setAction] = useState<"deposit" | "request">("deposit");
  const [input, setInput] = useState("");
  const decimals = v.side === "call" ? 9 : 6;
  const currency = v.side === "call" ? "SOL" : "USDA";
  const parts = input.split(".");
  const isAmount = /^\d+(\.\d*)?$/.test(input) && (parts[1]?.length ?? 0) <= decimals;
  const amount = isAmount ? BigInt(parts[0] + (parts[1] ?? "").padEnd(decimals, "0")) : 0n;
  const nav = v.equity === null ? null : BigInt(v.equity);
  const supply = BigInt(v.supply);
  const estimate = action === "request" ? (nav !== null && supply ? amount * nav / supply : null)
    : (!supply ? amount : nav ? amount * supply / nav : null);
  const minimum = estimate === null ? 0n : estimate - estimate / 100n;
  const invalid = amount <= 0n || amount > BigInt(Number.MAX_SAFE_INTEGER) ||
    (action === "deposit" ? nav === null || !minimum || minimum > BigInt(Number.MAX_SAFE_INTEGER)
                          : amount > BigInt(v.shares) || v.queued !== "0");
  function send(op: Action) {
    submit({side: v.side, action: op, amount: op === "request" || op === "deposit" ? Number(amount) : 0,
            minimum: op === "deposit" ? Number(minimum) : 0});
  }
  return <section className="panel lp-card">
    <h2>{v.side === "call" ? "SOL covered calls" : "USDA cash-secured puts"}</h2>
    <dl className="ledger">
      <div><dt>Equity after open claims</dt><dd>{v.equity === null ? "Awaiting fresh prices" : units(v.equity, decimals) + " " + currency}</dd></div>
      <div><dt>Available capital</dt><dd>{units(v.free, decimals)} {currency}</dd></div>
      <div><dt>LP capital in escrow</dt><dd>{units(v.locked, decimals)} {currency}</dd></div>
      {owner && <div><dt>Your shares</dt><dd>{units(v.shares, decimals)}</dd></div>}
    </dl>
    {v.side === "call" && <p className="note">Deposits wrap SOL as needed. Withdrawals return wrapped SOL to your wallet.</p>}
    {!owner ? <Button className="primary" onClick={connect}>Connect wallet</Button> : <>
      <div className="switch">
        <Button variant="ghost" aria-pressed={action === "deposit"} onClick={() => {setAction("deposit"); setInput("");}}>Deposit</Button>
        <Button variant="ghost" aria-pressed={action === "request"} onClick={() => {setAction("request"); setInput("");}}>Withdraw</Button>
      </div>
      <label className="ticket-field">
        <span>{action === "deposit" ? currency : "Shares"}</span>
        <input aria-label={action === "deposit" ? currency + " to deposit" : "Shares to withdraw"} inputMode="decimal"
          type="text" value={input} maxLength={24} placeholder="0" onChange={e => setInput(e.target.value)} />
      </label>
      {amount > 0n && estimate !== null && <p className="note">{action === "deposit"
        ? "Minimum shares (1% tolerance) " + units(minimum.toString(), decimals)
        : "Estimated redemption " + units(estimate.toString(), decimals) + " " + currency}</p>}
      <Button className="primary" disabled={busy || invalid} onClick={() => send(action)}>
        {action === "deposit" ? "Deposit " + currency : "Queue withdrawal"}
      </Button>
      {v.queued !== "0" && <div>
        <p className="note">{units(v.queued, decimals)} shares queued · {v.head ? "First in queue" : "Waiting in queue"}</p>
        {v.head && <>
          <Button disabled={busy || nav === null || !supply || (BigInt(v.queued)*nav/supply > BigInt(v.free)) || (v.queued === v.supply && v.live > 0)}
            onClick={() => send("redeem")}>Redeem shares</Button>
          <Button variant="ghost" disabled={busy} onClick={() => send("cancel")}>Cancel request</Button>
        </>}
      </div>}
    </>}
  </section>;
}

export function LiquidityVaults({owner, busy, submit, connect}: {
  owner?: string; busy: boolean; submit: (order: LiquidityOrder) => void; connect: () => void;
}) {
  const [data, setData] = useState<Vault[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const result = await fetchJSON<Vault[]>("/api/devnet/vaults" + (owner ? "?wallet=" + owner : ""), {signal: ctl.signal});
        if (!ctl.signal.aborted) {setData(result); setError(false);}
      } catch {
        if (!ctl.signal.aborted) {setData(null); setError(true);}
      }
      if (!ctl.signal.aborted) timer = setTimeout(refresh, 6000);
    }
    void refresh();
    return () => {ctl.abort(); clearTimeout(timer);};
  }, [owner, busy]);
  return <div className="lp-page"><h1>Liquidity vaults</h1>
    {data?.length ? <>
      <p className="note">Deposits back SOL options. Open claims reduce share value. Queued withdrawals settle from available capital.</p>
      <div className="lp-grid">{data.map(v => <Card key={v.side} {...{v, owner, busy, submit, connect}} />)}</div>
    </> : <p className="empty">{error ? "Vault data unavailable. Retrying…" : data ? "SOL pilot vaults have not been activated on this desk." : "Loading vaults…"}</p>}
  </div>;
}
