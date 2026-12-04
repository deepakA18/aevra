import { useState } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { needsQuote } from "./useQuoteRefresh";
import { Modal } from "./Modal";
import { availableBalance, currency, floorNet, orderSettlement, valid, type Account, type Row } from "./model";

export type DraftLeg = { series: string; name: string; quantity: number; position?: string };
export type StrategyOrder = {
  series: string;
  revision: number;
  quantity: number;
  position?: string;
  minimum_net: number;
};

export function StrategyTicket({ quoteStatus, legs, rows, account, owner, blocked, update, remove, wallet, submit }: {
  quoteStatus: string;
  legs: DraftLeg[];
  rows: Row[];
  account: Account | null;
  owner?: string;
  blocked: boolean;
  update: (leg: DraftLeg) => void;
  remove: (series: string) => void;
  wallet: () => void;
  submit: (order: StrategyOrder[]) => void;
}) {
  const [review, setReview] = useState<{ owner: string; fingerprint: string } | null>(null);
  const now = Math.floor(Date.now() / 1000);
  const items = legs.map(leg => {
    const row = rows.find(r => r.address === leg.series);
    const held = account?.positions.filter(p => p.series === leg.series) ?? [];
    const position = held.find(p => p.address === leg.position);
    const quantity = position?.quantity ?? leg.quantity;
    const premium = row?.native_ask ?? row?.ask ?? 0;
    const amount = leg.position ? -(position ? floorNet(position) : 0) : premium * quantity;
    const priced = !!row && (leg.position
      ? !!position?.closeable && (row.touched || (row.observed > 0 && row.observed <= now && now - row.observed <= 60))
      : valid(row) && !needsQuote(row, now) && row.capacity >= quantity && row.revision > 0);
    const ready = priced && Number.isSafeInteger(quantity) && quantity > 0 && Number.isSafeInteger(amount);
    const order = { series: leg.series, revision: leg.position ? 0 : row?.revision ?? 0,
      quantity, position: leg.position, minimum_net: leg.position ? -amount : 0 };
    return { leg, row, held, quantity, amount, ready, order };
  });
  const totals = new Map<string, { row: Row; amount: number }>();
  for (const item of items) {
    if (!item.row) continue;
    const label = currency(item.row);
    totals.set(label, {row: item.row, amount: (totals.get(label)?.amount ?? 0) + item.amount});
  }
  const priced = items.length > 0 && items.every(i => i.ready);
  const affordable = account && [...totals.values()].every(t => Number.isSafeInteger(t.amount) && t.amount <= availableBalance(account, t.row));
  const tooLarge = legs.length > 8 || legs.filter(leg => !leg.position).length > 2;
  const allowed = legs.length >= 2 && !tooLarge && priced && affordable && !blocked;
  const orders = items.map(i => i.order);
  const fingerprint = JSON.stringify(items.map(i => [i.order, i.amount]));
  const same = review?.owner === owner && review?.fingerprint === fingerprint;
  const summary = [...totals.values()].map(t => <div key={currency(t.row)}>
    <dt>{t.amount < 0 ? "Minimum credit" : "Maximum debit"}</dt>
    <dd>{orderSettlement(Math.abs(t.amount), t.row)}</dd>
  </div>);
  return <div className="ticket strategy-ticket">
    <h2>Strategy <small>{legs.length} {legs.length === 1 ? "leg" : "legs"}</small></h2>
    {!legs.length && <p className="note">Select a price under Ask to buy or under Bids to close a position you own.</p>}
    {items.map(({ leg, held, row, quantity, amount, ready }) => <div className="strategy-leg" key={leg.series}>
      <div>
        <strong>{leg.position ? "Close" : "Buy"} {leg.name}</strong>
        <small>{ready ? orderSettlement(Math.abs(amount), row) : "Unavailable at this size"}</small>
        {leg.position && held.length > 1 && <select aria-label={'Position for ' + leg.name} value={leg.position}
          disabled={blocked} onChange={e => update({ ...leg, position: e.target.value })}>
          {held.map(p => <option key={p.address} value={p.address}>{p.quantity} contracts ({p.address.slice(0, 6)})</option>)}
        </select>}
      </div>
      <input aria-label={'Quantity for ' + leg.name} type="number" min="1" step="1"
        value={Number.isFinite(quantity) ? quantity : ""} disabled={!!leg.position || blocked}
        onChange={e => update({ ...leg, quantity: e.target.valueAsNumber })}/>
      <Button variant="ghost" size="icon-xs" aria-label={'Remove ' + leg.name} disabled={blocked}
        onClick={() => remove(leg.series)}><X size={14}/></Button>
    </div>)}
    {quoteStatus && items.some(i => !i.leg.position && i.row && needsQuote(i.row, now)) && <p className="note" role="status">{quoteStatus}</p>}
    {priced && <dl className="ledger">{summary}</dl>}
    {legs.length === 1 && <p className="note">Select another contract to build your strategy.</p>}
    {tooLarge && <p className="note">Remove a leg to fit one transaction. Up to two new positions can open together.</p>}
    {owner && priced && account && !affordable && <p className="note">Insufficient balance for this strategy.</p>}
    <Button className="primary" disabled={blocked || (!!owner && !allowed)} onClick={() => {
      if (!owner) wallet();
      else if (allowed) setReview({ owner, fingerprint });
    }}>{owner ? "Review strategy" : "Connect wallet"}</Button>
    {review && <Modal title="Review strategy" close={() => setReview(null)}>
      <dl className="ledger">{items.map(i => <div key={i.leg.series}>
        <dt>{i.leg.position ? "Close" : "Buy"} {i.leg.name} × {i.quantity}</dt>
        <dd>{orderSettlement(Math.abs(i.amount), i.row)}</dd>
      </div>)}{summary}</dl>
      <p className="note">All legs settle together. Totals exclude network fees and account rent.
        {legs.some(l => l.position) && " Close proceeds include a 1% tolerance."}</p>
      {!same && <p className="note">Terms changed. Review the updated strategy again.</p>}
      <Button className="primary" disabled={!allowed || !same}
        onClick={() => { setReview(null); submit(orders); }}>Execute {legs.length} legs</Button>
    </Modal>}
  </div>;
}
