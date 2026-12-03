import { Button } from "@/components/ui/button";
import { useState } from "react";
import { Minus, Plus, ArrowUpRight } from "lucide-react";
import { AssetIcon } from "./AssetIcon";
import { FundingPanel } from "./FundingPanel";
import { Modal } from "./Modal";
import { fmt, title, valid, type Row, type Analytics } from "./model";

type Props = {
  row: Row;
  rows: Row[];
  select: (s: string) => void;
  qty: number;
  setQty: (n: number) => void;
  owner?: string;
  cash?: number;
  blocked: boolean;
  analytics: Analytics | null;
  buy: () => void;
  wallet: () => void;
};
export function OrderPanel({
  row,
  rows,
  select,
  qty,
  setQty,
  owner,
  cash,
  blocked,
  analytics,
  buy,
  wallet,
}: Props) {
  const [review, setReview] = useState<{
    address: string;
    revision: number;
    qty: number;
    ask: number;
    owner: string;
  } | null>(null);
  const sides = rows
    .filter((s) => Boolean(s.cap) === Boolean(row.cap))
    .sort((a, b) => a.strike - b.strike);
  const fresh = valid(row),
    sizeOK = Number.isSafeInteger(qty) && qty > 0 && qty <= row.capacity;
  const insufficient = cash !== undefined && row.ask * qty > cash;
  const allowed =
    fresh && sizeOK && !blocked && !insufficient && cash !== undefined;
  const greek = analytics?.greeks[row.address];
  const freshGreek =
    greek &&
    greek.observed <= Date.now() / 1000 &&
    Date.now() / 1000 - greek.observed <= 60;
  const same =
    review?.address === row.address &&
    review.revision === row.revision &&
    review.qty === qty &&
    review.owner === owner;
  return (
    <div className="ticket">
      <div className="ticket-contract">
        <AssetIcon symbol={row.symbol} />
        <div>
          <strong>
            {row.symbol} ${fmt(row.strike)} {row.cap ? "Call" : "Put"}
          </strong>
          <small>
            {row.cap ? "Capped at $" + fmt(row.cap) : "Standard put"}
          </small>
        </div>
      </div>
      <div className="switch">
        {["call", "put"].map((kind) => {
          const matches = rows.filter(
            (s) => Boolean(s.cap) === (kind === "call"),
          );
          return (
            <Button
              variant="ghost"
              key={kind}
              aria-pressed={Boolean(row.cap) === (kind === "call")}
              disabled={!matches.length}
              onClick={() =>
                select(
                  (matches.find((s) => s.strike === row.strike) ?? matches[0])
                    .address,
                )
              }
            >
              Buy {kind}
            </Button>
          );
        })}
      </div>
      <div className="order-fields">
        <label>
          Strike (USD)
          <select value={row.address} onChange={(e) => select(e.target.value)}>
            {sides.map((s) => (
              <option value={s.address} key={s.address}>
                ${fmt(s.strike)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Size in {row.symbol}
          <span className="quantity">
            <input
              type="number"
              min="1"
              step="1"
              value={Number.isNaN(qty) ? "" : qty}
              onChange={(e) => setQty(e.target.valueAsNumber)}
            />
          </span>
        </label>
        <div className="size-stepper">
          <Button
            variant="outline"
            size="icon"
            aria-label="Decrease quantity"
            disabled={!(qty > 1)}
            onClick={() => setQty(Math.max(1, Math.floor(qty) - 1))}
          >
            <Minus size={14} />
          </Button>
          <Button
            variant="outline"
            size="icon"
            aria-label="Increase quantity"
            disabled={!fresh || qty >= row.capacity}
            onClick={() =>
              setQty(
                Math.min(
                  row.capacity,
                  Number.isFinite(qty) ? Math.floor(qty) + 1 : 1,
                ),
              )
            }
          >
            <Plus size={14} />
          </Button>
        </div>
      </div>
      <div className="availability">
        {fresh ? row.capacity : 0} contracts available · 1 {row.symbol} each
      </div>
      <FundingPanel
        row={row}
        quantity={Number.isSafeInteger(qty) && qty > 0 ? qty : 0}
      />
      {!fresh ? (
        <p className="note">
          {row.touched
            ? "Call ceiling reached."
            : "Waiting for a fresh maker quote."}
        </p>
      ) : !sizeOK ? (
        <p className="note">Choose a whole quantity within available size.</p>
      ) : insufficient ? (
        <p className="note">Available test USDC is below the entry premium.</p>
      ) : null}
      <Button
        className="primary"
        disabled={!!owner && !allowed}
        onClick={() =>
          owner
            ? setReview({
                address: row.address,
                revision: row.revision,
                qty,
                ask: row.ask,
                owner,
              })
            : wallet()
        }
      >
        {owner ? "Review order" : "Connect wallet"} <ArrowUpRight size={16} />
      </Button>
      <details>
        <summary>Contract details &amp; Greeks</summary>
        <dl className="ledger">
          <div>
            <dt>Maximum gross / unit</dt>
            <dd>{fmt(row.cap ? row.cap - row.strike : row.strike)} USDC</dd>
          </div>
          {!!row.cap && (
            <div>
              <dt>Call ceiling</dt>
              <dd>${fmt(row.cap)}</dd>
            </div>
          )}
          <div>
            <dt>Long delta / unit</dt>
            <dd>{freshGreek ? greek.delta.toFixed(4) : "Unavailable"}</dd>
          </div>
          <div>
            <dt>Gamma / $1 move</dt>
            <dd>{freshGreek ? greek.gamma.toPrecision(4) : "Unavailable"}</dd>
          </div>
          {freshGreek && (
            <div>
              <dt>Greeks as of</dt>
              <dd>{new Date(greek.observed * 1000).toLocaleTimeString()}</dd>
            </div>
          )}
        </dl>
      </details>
      {review && (
        <Modal title="Review order" close={() => setReview(null)}>
          <p className="instrument">{title(row)}</p>
          <p>
            {review.qty} contract{review.qty === 1 ? "" : "s"} · Reviewed
            premium {fmt(review.ask * review.qty)} test USDC
          </p>
          <p className="note">
            Funding varies with the mark and is collected on close. Your wallet
            also supplies devnet SOL for network fees and account rent.
          </p>
          {!same && (
            <p>
              Quote updated. Return to the ticket to review the latest terms.
            </p>
          )}
          <Button
            className="primary"
            disabled={!same || !allowed}
            onClick={() => {
              setReview(null);
              buy();
            }}
          >
            Buy {row.cap ? "call" : "put"} for {fmt(review.ask * review.qty)}{" "}
            USDC
          </Button>
        </Modal>
      )}
    </div>
  );
}
