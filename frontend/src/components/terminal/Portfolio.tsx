import { useState } from "react";
import { BriefcaseBusiness, ArrowUpRight } from "lucide-react";
import { Modal } from "./Modal";
import {
  fmt,
  title,
  floorNet,
  explorer,
  type Chain,
  type Account,
  type Pos,
  type Fill,
} from "./model";
export function History({
  fills,
  chain,
  error,
  owner,
}: {
  fills: Fill[];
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
      ) : !fills.length ? (
        <p className="empty">
          {owner
            ? "No finalized trades yet."
            : "Connect your wallet to view trade receipts."}
        </p>
      ) : (
        <ul className="activity-list">
          {fills.slice(0, 20).map((f) => {
            const s = chain?.series.find((r) => r.address === f.series);
            return (
              <li key={f.signature + f.position}>
                <span>
                  {f.action === "buy" ? "Bought" : "Closed"} {f.quantity}{" "}
                  {s?.symbol} {s?.cap ? "call" : "put"}
                  <small>Slot {f.slot}</small>
                </span>
                <span>
                  {fmt(f.cash_change)} USDC{" "}
                  <a
                    href={explorer(f.signature)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Receipt ↗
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
}: {
  account: Account | null;
  chain: Chain | null;
  fills: Fill[];
  close: (p: Pos) => void;
  blocked: boolean;
  owner?: string;
  compact?: boolean;
}) {
  const [detail, setDetail] = useState("");
  const pos = account?.positions.find((p) => p.address === detail),
    series = chain?.series.find((r) => r.address === pos?.series);
  const total = account?.positions.reduce(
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
                <small>USDC</small>
              </strong>
            </div>
          ))}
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
                    "PnL after funding",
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
                  const s = chain?.series.find((r) => r.address === p.series),
                    pnl = p.net - p.premium;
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
                        {fmt(p.net)}
                        {!p.closeable && <small> · last mark</small>}
                      </td>
                      <td className={pnl > 0 ? "gain" : pnl < 0 ? "loss" : ""}>
                        {fmt(pnl)}
                      </td>
                      <td>{fmt(p.funding)}</td>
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
            <BriefcaseBusiness size={20} />
            <p>
              {owner
                ? account
                  ? "No open positions."
                  : "Loading wallet positions…"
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
              ["Entry premium", fmt(pos.premium)],
              ["Gross value", fmt(pos.net + pos.funding)],
              ["Accrued funding", fmt(pos.funding)],
              ["Funding paid to date", "0 · collected on close"],
              ["Close quote", fmt(pos.net)],
              ["Minimum proceeds (1% tolerance)", fmt(floorNet(pos))],
            ].map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <p className="note">
            Values in test USDC.{" "}
            {pos.closeable ? "" : "Awaiting a fresh fixing."}
          </p>
          {fills
            .filter((f) => f.position === pos.address)
            .map((f) => (
              <p key={f.signature}>
                Finalized {f.action} ·{" "}
                <a href={explorer(f.signature)}>Receipt ↗</a>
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
            Close · minimum {fmt(floorNet(pos))} <ArrowUpRight size={15} />
          </button>
        </Modal>
      )}
    </>
  );
}
