import { Button } from "@/components/ui/button";
import { LoadingStatus } from "@/components/ui/spinner";
import { Modal } from "./Modal";
import { currency, orderSettlement, title, type Row } from "./model";
import type { StrategyOrder } from "./StrategyTicket";

export type ReviewLine = { row: Row; order: StrategyOrder };
export type LockedQuote = {
  transaction: string;
  last_valid_height: number;
  quote_expires_at: number;
  unit_premiums: Record<string, number>;
};
export type OrderReviewState = {
  owner: string;
  lines: ReviewLine[];
  quote?: LockedQuote;
  error?: string;
};

export function OrderReview({ review, now, close, confirm, blocked }: {
  review: OrderReviewState;
  now: number;
  close: () => void;
  confirm: (quote: LockedQuote) => void;
  blocked: boolean;
}) {
  const { lines, quote, error } = review;
  const multi = lines.length > 1;
  const seconds = quote ? Math.max(0, quote.quote_expires_at - now) : 0;
  const totals = new Map<string, { row: Row; amount: number }>();
  const amounts = lines.map(({ row, order }) => {
    const amount = order.position ? -order.minimum_net : (row.native_ask ?? row.ask) * order.quantity;
    const token = currency(row);
    totals.set(token, { row, amount: (totals.get(token)?.amount ?? 0) + amount });
    return Math.abs(amount);
  });

  return <Modal title={multi ? "Review strategy" : "Review order"} close={close}>
    <dl className="ledger">{lines.map(({ row, order }, i) => <div key={order.series}>
      <dt>{order.position ? "Close" : "Buy"} {title(row, 2)} × {order.quantity}</dt>
      <dd>{orderSettlement(amounts[i], row)}</dd>
    </div>)}{Array.from(totals, ([token, { row, amount }]) => <div key={token}>
      <dt>{amount < 0 ? "Minimum credit" : "Maximum debit"}</dt>
      <dd>{orderSettlement(Math.abs(amount), row)}</dd>
    </div>)}</dl>
    <p className="note">{multi && "All legs settle together. "}Network fees and account rent are separate.
      {lines.some(l => l.order.position) && " Close proceeds include a 1% tolerance."}</p>
    {error || (quote && !seconds) ? <>
      <p role="status">{error || "Quote expired. Review the current price to continue."}</p>
      <Button className="primary" onClick={close}>Back to ticket</Button>
    </> : quote ? <>
      <p className="note">Quote expires in {seconds}s</p>
      <Button className="primary" disabled={blocked} onClick={() => confirm(quote)}>
        {multi ? `Execute ${lines.length} legs` : "Confirm order"}
      </Button>
    </> : <LoadingStatus>Preparing quote…</LoadingStatus>}
  </Modal>;
}
