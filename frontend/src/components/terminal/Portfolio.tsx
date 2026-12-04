import { LoadingStatus } from "@/components/ui/spinner";
import { useEffect, useRef, useState } from "react";
import { BriefcaseBusiness } from "lucide-react";
import { Modal } from "./Modal";
import {
  currency,
  fmt,
  isCall,
  settlement,
  title,
  floorNet,
  explorer,
  type Chain,
  type Account,
  type Pos,
  type Fill,
} from "./model";

function PositionPnl({ position }: { position: Pos }) {
  const value = position.net - position.premium;
  const text = settlement(value, position);
  const previous = useRef({ value, text });
  const node = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const last = previous.current;
    previous.current = { value, text };
    if (last.text === text || last.value === value || !node.current ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const color = value > last.value ? "var(--desk-gain)" : "var(--desk-loss)";
    const flash = node.current.animate([
      { backgroundColor: `color-mix(in srgb, ${color} 30%, transparent)` },
      { backgroundColor: "transparent" },
    ], { duration: 650, easing: "ease-out" });
    return () => flash.cancel();
  }, [value, text]);
  return <span ref={node} className={`position-pnl ${value > 0 ? "gain" : value < 0 ? "loss" : ""}`}>{text}</span>;
}

export function History({
  fills,
  chain,
  error,
  owner,
}: {
  fills: Fill[] | null;
  chain: Chain | null;
  error: string;
  owner?: string;
}) {
  return (
    <section className="panel">
      <div className="panel-heading">
        <h2>Recent activity</h2>
        <span className="unit">FINALIZED</span>
      </div>
      {error ? (
        <p className="note">{error}</p>
      ) : owner && !fills ? (
        <p className="empty"><LoadingStatus>Loading activity…</LoadingStatus></p>
      ) : !fills?.length ? (
        <p className="empty">
          {owner
            ? "No finalized trades yet."
            : "Connect your wallet to view trade receipts."}
        </p>
      ) : (
        <ul className="activity-list">
          {fills.slice(0, 20).map((f) => {
            const s = chain?.series.find((r) => r.address === f.series);
            const collateral = f.settlement_token || f.inverse !== undefined ? f : s;
            return (
              <li key={f.signature + f.position}>
                <span>
                  {f.action === "buy" ? "Bought" : "Closed"} {f.quantity}{" "}
                  {s ? s.symbol + (isCall(s) ? " call" : " put") : f.inverse ? currency(f) + " call" : "option"}
                  <small>Slot {f.slot}</small>
                </span>
                <span>
                  {settlement(f.cash_change, collateral)}{" "}
                  {f.action === "close" && f.realized_pnl != null && (
                    <small className={f.realized_pnl > 0 ? "gain" : f.realized_pnl < 0 ? "loss" : ""}>
                      Realized P&amp;L {settlement(f.realized_pnl, collateral)}
                    </small>
                  )}
                  <a
                    href={explorer(f.signature)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Receipt
                  </a>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
export function Portfolio({
  account,
  chain,
  fills,
  close,
  blocked,
  owner,
  compact = false,
  unavailable,
}: {
  account: Account | null;
  chain: Chain | null;
  fills: Fill[];
  close: (p: Pos) => void;
  blocked: boolean;
  owner?: string;
  compact?: boolean;
  unavailable: boolean;
}) {
  const [detail, setDetail] = useState("");
  const pos = account?.positions.find((p) => p.address === detail),
    series = chain?.series.find((r) => r.address === pos?.series);
  const total = account?.positions.filter(p => !p.inverse).reduce(
    (acc, p) => ({ net: acc.net + p.net, fee: acc.fee + p.funding }),
    { net: 0, fee: 0 },
  );
  return (
    <>
      {!compact && (
        <div className="metrics">
          {[
            ["Available cash", account?.cash],
            ["Option value after funding", total?.net],
            ["Accrued funding", total?.fee],
          ].map(([name, value]) => (
            <div key={name}>
              <span>{name}</span>
              <strong>
                {typeof value === "number" ? fmt(value) : "—"}{" "}
                <small>USDA</small>
              </strong>
            </div>
          ))}
          {Array.from(new Set(account?.positions.filter(p => p.inverse).map(currency))).map(token => {
            const held = account!.positions.filter(p => currency(p) === token);
            return <div key={token}><span>{token} calls after funding</span><strong>{settlement(held.reduce((n,p) => n+p.net,0), held[0])}</strong></div>;
          })}
        </div>
      )}
      <section className="panel">
        <div className="panel-heading">
          <h2>{compact ? "Your positions" : "Open positions"}</h2>
          <span className="unit">{account?.positions.length ?? "—"} OPEN</span>
        </div>
        {account?.positions.length ? (
          <div className="scroll-table">
            <table>
              <thead>
                <tr>
                  {[
                    "Position",
                    "Size",
                    "Net value",
                    "Unrealized P&L after funding",
                    "Accrued funding",
                    ...(!compact ? ["Funding paid"] : []),
                    "Action",
                  ].map((t) => (
                    <th key={t}>{t}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {account.positions.map((p) => {
                  const s = chain?.series.find((r) => r.address === p.series);
                  return (
                    <tr key={p.address}>
                      <td>
                        <button onClick={() => setDetail(p.address)}>
                          {s ? title(s) : p.series.slice(0, 8)}
                        </button>
                      </td>
                      <td>
                        {p.quantity} {s?.symbol}
                      </td>
                      <td>
                        {settlement(p.net, p)}
                        {!p.closeable && <small> (last mark)</small>}
                      </td>
                      <td><PositionPnl position={p} /></td>
                      <td>{settlement(p.funding, p)}</td>
                      {!compact && (
                        <td title="Funding is collected at close">0</td>
                      )}
                      <td>
                        <button onClick={() => setDetail(p.address)}>
                          Close
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty">
            {(!owner || account) && <BriefcaseBusiness size={20} />}
            <p>
              {owner
                ? account
                  ? "No open positions."
                  : unavailable ? "Wallet positions unavailable." : <LoadingStatus>Loading wallet positions…</LoadingStatus>
                : "Connect your wallet to see your positions."}
            </p>
          </div>
        )}
      </section>
      {pos && series && (
        <Modal title="Position details" close={() => setDetail("")}>
          <p className="instrument">{title(series)}</p>
          <dl className="ledger">
            {[
              ["Entry premium", settlement(pos.premium, pos)],
              ["Gross value", settlement(pos.net + pos.funding, pos)],
              ["Accrued funding", settlement(pos.funding, pos)],
              ["Funding paid to date", "0 (collected on close)"],
              ["Close quote", settlement(pos.net, pos)],
              ["Minimum proceeds (1% tolerance)", settlement(floorNet(pos), pos)],
            ].map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <p className="note">
            Settles in {currency(pos)}.{" "}
            {pos.closeable ? "" : "Awaiting a fresh fixing."}
          </p>
          {fills
            .filter((f) => f.position === pos.address)
            .map((f) => (
              <p key={f.signature}>
                <a href={explorer(f.signature)}>Receipt for finalized {f.action}</a>
              </p>
            ))}
          <button
            className="primary"
            disabled={!pos.closeable || blocked}
            onClick={() => {
              setDetail("");
              close(pos);
            }}
          >
            Close for at least {settlement(floorNet(pos), pos)}
          </button>
        </Modal>
      )}
    </>
  );
}
