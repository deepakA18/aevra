import { LoadingStatus } from "@/components/ui/spinner";
import { useState } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { needsQuote } from "./useQuoteRefresh";
import { Modal } from "./Modal";
import { availableBalance, currency, floorNet, orderSettlement, valid, type Account, type Row } from "./model";

export type DraftLeg = { series: string; name: string; quantity: number; side: "buy" | "close"; position?: string };
export type StrategyOrder = {
  series: string;
  revision: number;
  quantity: number;
  position?: string;
  minimum_net: number;
  max_unit_premium?: number;
};

export function StrategyTicket({ quoteStatus, legs, rows, account, owner, blocked, update, remove, clear, wallet, submit }: {
  quoteStatus: string;
  legs: DraftLeg[];
  rows: Row[];
  account: Account | null;
  owner?: string;
  blocked: boolean;
  update: (leg: DraftLeg) => void;
  remove: (series: string) => void;
  clear: () => void;
  wallet: () => void;
  submit: (order: StrategyOrder[]) => void;
}) {
  const [review, setReview] = useState<{ owner: string; fingerprint: string } | null>(null);
  const now = Math.floor(Date.now() / 1000);
  const items = legs.map(leg => {
    const row = rows.find(r => r.address === leg.series);
    const held = account?.positions.filter(p => p.series === leg.series) ?? [];
    const closing = leg.side === "close";
    const position = !closing ? undefined : leg.position ? held.find(p => p.address === leg.position)
      : held.find(p => p.closeable) ?? held[0];
    const quantity = closing ? position?.quantity ?? 0 : leg.quantity;
    const premium = row?.native_ask ?? row?.ask ?? 0;
    const amount = closing ? -(position ? floorNet(position) : 0) : premium * quantity;
    const priced = !!row && (closing
      ? !!position?.closeable && (row.touched || (row.observed > 0 && row.observed <= now && now - row.observed <= 60))
      : valid(row) && !needsQuote(row, now) && row.capacity >= quantity && row.revision > 0);
    const ready = priced && Number.isSafeInteger(quantity) && quantity > 0 && Number.isSafeInteger(amount);
    const order = { series: leg.series, revision: closing ? 0 : row?.revision ?? 0,
      max_unit_premium: !closing && row?.rfq ? premium : undefined,
      quantity, position: position?.address, minimum_net: closing ? -amount : 0 };
    let detail = "Unavailable at this size";
    if (ready) detail = orderSettlement(Math.abs(amount), row);
    else if (closing) {
      if (!owner) detail = "Connect your wallet to check this position.";
      else if (!account) detail = "Checking wallet positions…";
      else if (!position) detail = "No matching position to close.";
      else detail = "Waiting for a current settlement price.";
    } else if (row?.pool_live === 8) {
      detail = "Pool at pilot capacity (8/8 slots)";
    } else if (!row || !valid(row) || needsQuote(row, now)) {
      detail = row?.rfq ? "Settlement mark is stale." : "Waiting for a live ask.";
    }
    return { leg, row, held, position, quantity, amount, ready, order, detail };
  });
  const totals = new Map<string, { row: Row; amount: number }>();
  for (const item of items) {
    if (!item.row) continue;
    const label = currency(item.row);
    totals.set(label, {row: item.row, amount: (totals.get(label)?.amount ?? 0) + item.amount});
  }
  const priced = items.length > 0 && items.every(i => i.ready);
  const affordable = account && [...totals.values()].every(t => Number.isSafeInteger(t.amount) && t.amount <= availableBalance(account, t.row));
  const tooLarge = legs.length > 8 || legs.filter(leg => leg.side === "buy").length > 2;
  const allowed = !tooLarge && priced && affordable && !blocked;
  const orders = items.map(i => i.order);
  const fingerprint = JSON.stringify(items.map(i => [i.order, i.amount]));
  const same = review?.owner === owner && review?.fingerprint === fingerprint;
  const summary = [...totals.values()].map(t => <div key={currency(t.row)}>
    <dt>{t.amount < 0 ? "Minimum credit" : "Maximum debit"}</dt>
    <dd>{orderSettlement(Math.abs(t.amount), t.row)}</dd>
  </div>);
  return <div className="ticket strategy-ticket">
    <div className="selection-heading">
      <h2>Order ticket <small>{legs.length} {legs.length === 1 ? "leg" : "legs"}</small></h2>
      <Button variant="ghost" size="sm" disabled={blocked} onClick={clear}>Clear selection</Button>
    </div>
    {items.map(({ leg, held, position, quantity, detail }) => <div className="strategy-leg" key={leg.series}>
      <div>
        <strong>{leg.side === "close" ? "Close" : "Buy"} {leg.name}</strong>
        <small>{detail}</small>
        {leg.side === "close" && (held.length > 1 || (!position && held.length > 0)) && <select aria-label={'Position for ' + leg.name} value={position?.address ?? ""}
          disabled={blocked} onChange={e => update({ ...leg, position: e.target.value })}>
          {!position && <option value="">Choose a position</option>}
          {held.map(p => <option key={p.address} value={p.address}>{p.quantity} contracts ({p.address.slice(0, 6)})</option>)}
        </select>}
      </div>
      <input aria-label={'Quantity for ' + leg.name} type="number" min="1" step="1"
        value={Number.isFinite(quantity) ? quantity : ""} disabled={leg.side === "close" || blocked}
        onChange={e => update({ ...leg, quantity: e.target.valueAsNumber })}/>
      <Button variant="ghost" size="icon-xs" aria-label={'Remove ' + leg.name} disabled={blocked}
        onClick={() => remove(leg.series)}><X size={14}/></Button>
    </div>)}
    {quoteStatus && items.some(i => i.leg.side === "buy" && i.row && needsQuote(i.row, now)) && <p className="note">{quoteStatus.startsWith("Refreshing") ? <LoadingStatus>{quoteStatus}</LoadingStatus> : quoteStatus}</p>}
    {priced && <dl className="ledger">{summary}</dl>}
    {tooLarge && <p className="note">One transaction supports up to eight legs, including up to two buys. Remove legs to continue.</p>}
    {owner && priced && account && !affordable && <p className="note">Insufficient balance for this strategy.</p>}
    <Button className="primary" disabled={blocked || (!!owner && !allowed)} onClick={() => {
      if (!owner) wallet();
      else if (allowed) setReview({ owner, fingerprint });
    }}>{owner ? (legs.length === 1 ? "Review order" : "Review strategy") : "Connect wallet"}</Button>
    {review && <Modal title={legs.length === 1 ? "Review order" : "Review strategy"} close={() => setReview(null)}>
      <dl className="ledger">{items.map(i => <div key={i.leg.series}>
        <dt>{i.leg.side === "close" ? "Close" : "Buy"} {i.leg.name} × {i.quantity}</dt>
        <dd>{orderSettlement(Math.abs(i.amount), i.row)}</dd>
      </div>)}{summary}</dl>
      <p className="note">{legs.length > 1 && "All legs settle together. "}Totals exclude network fees and account rent.
        {legs.some(l => l.side === "close") && " Close proceeds include a 1% tolerance."}</p>
      {!same && <p className="note">Terms changed. Review the updated strategy again.</p>}
      <Button className="primary" disabled={!allowed || !same}
        onClick={() => { setReview(null); submit(orders); }}>{legs.length === 1 ? "Confirm order" : `Execute ${legs.length} legs`}</Button>
    </Modal>}
  </div>;
}
