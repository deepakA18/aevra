import { LoadingStatus } from "@/components/ui/spinner";
import { deskPath } from "../../lib/deskRoutes";
import { Button } from "@/components/ui/button";
import { useId, useState } from "react";
import { AssetIcon } from "./AssetIcon";
import { FundingPanel } from "./FundingPanel";
import { Modal } from "./Modal";
import { availableBalance, currency, fmt, title, valid, orderSettlement, isCall, type Row, type Account } from "./model";

type Props = {
  quoteStatus: string;
  row: Row;
  rows: Row[];
  strikeText?: string;
  select: (address: string, strikeText?: string) => void;
  qty: number;
  setQty: (n: number) => void;
  owner?: string;
  account: Account | null;
  manage: () => void;
  deposit: () => void;
  blocked: boolean;
  buy: () => void;
  wallet: () => void;
};

function strikeInMicros(text: string) {
  if (!/^(?:\d+(?:\.\d{0,6})?|\.\d{1,6})$/.test(text)) return undefined;
  const [whole, fraction = ""] = text.split(".");
  const micros = Number(whole + fraction.padEnd(6, "0"));
  return Number.isSafeInteger(micros) && micros > 0 ? micros : undefined;
}

export function OrderPanel({
  quoteStatus,
  row,
  rows,
  strikeText,
  select,
  qty,
  setQty,
  owner,
  account,
  manage,
  deposit,
  blocked,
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
  const strikeHint = useId();
  const [editingStrike, setEditingStrike] = useState(false);
  const listed = strikeText === undefined || strikeInMicros(strikeText) === row.strike;
  const fresh = listed && valid(row) && !quoteStatus;
  const wholeSize = Number.isSafeInteger(qty) && qty > 0;
  const sizeOK = wholeSize && qty <= row.capacity;
  const ask = row.native_ask ?? row.ask;
  const cash = !account ? undefined : availableBalance(account, row);
  const capacity = fresh ? row.capacity : 0;
  const maxSize = cash === undefined ? 0 : Math.min(capacity,
    ask > 0 ? Math.floor(cash / ask) : capacity);
  const position = account?.positions.reduce((sum, p) =>
    sum + (p.series === row.address ? p.quantity : 0), 0);
  const insufficient = cash !== undefined && wholeSize && qty * ask > cash;
  const allowed = fresh && sizeOK && qty <= maxSize && cash !== undefined && !blocked;
  const needsDeposit = fresh && sizeOK && insufficient;
  const same =
    review?.address === row.address &&
    review.revision === row.revision &&
    review.ask === ask &&
    review.qty === qty &&
    review.owner === owner;
  return (
    <div className="ticket">
      <div className="ticket-contract">
        <AssetIcon symbol={row.symbol} />
        <div>
          <strong>
            {listed ? title(row, 2) : row.symbol + (isCall(row) ? " Call" : " Put")}
          </strong>
          {listed && <small>
            {row.inverse ? `Uncapped call settled in ${currency(row)}` : row.cap ? "Capped at $" + fmt(row.cap, 2) : row.covered ? "USDA cash-secured put" : "Standard put"}
          </small>}
        </div>
      </div>
      <div className="switch">
        {["call", "put"].map((kind) => {
          const matches = rows.filter(
            (s) => isCall(s) === (kind === "call"),
          );
          return (
            <Button
              variant="ghost"
              key={kind}
              aria-pressed={isCall(row) === (kind === "call")}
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
      <dl className="ticket-account">
        <div><dt>Available to trade</dt><dd>{cash == null ? "—" : orderSettlement(cash, row)}</dd></div>
        <div>
          <dt>Position at this strike</dt>
          <dd>{!listed || position == null ? "—" : position.toLocaleString() + " " + row.symbol}
            {listed && !!position && <button className="manage-position" onClick={manage}>Manage</button>}
          </dd>
        </div>
      </dl>
      <label className="ticket-field">
        <span>Strike price</span>
        <span className="ticket-value">
          <input type="text" inputMode="decimal" autoComplete="off" aria-label="Strike price in USD"
            aria-invalid={!listed} aria-describedby={listed ? undefined : strikeHint}
            value={strikeText ?? (editingStrike ? String(row.strike / 1e6) : fmt(row.strike, 2))}
            onFocus={() => setEditingStrike(true)}
            onChange={e => {
              const text = e.target.value;
              const strike = strikeInMicros(text);
              const match = rows.find(s => s.strike === strike && isCall(s) === isCall(row));
              select(match?.address ?? row.address, text);
            }}
            onBlur={() => {
              setEditingStrike(false);
              if (listed && strikeText !== undefined) select(row.address);
            }} />
          <span>USD</span>
        </span>
      </label>
      {!listed && <p className="note" id={strikeHint}>Enter a listed {isCall(row) ? "call" : "put"} strike from Strikes.</p>}
      <label className="ticket-field">
        <span>Size</span>
        <span className="ticket-value">
          <input type="number" min="0" step="1" aria-label={`Size in ${row.symbol}`}
            value={Number.isFinite(qty) ? qty : ""}
            onChange={e => setQty(e.target.valueAsNumber)} />
          <span>{row.symbol}</span>
        </span>
      </label>
      <div className="ticket-allocation">
        <input type="range" min="0" max={maxSize || 1} step="1"
          value={wholeSize ? Math.min(qty, maxSize) : 0}
          aria-label="Order size" aria-valuetext={`${wholeSize ? Math.min(qty, maxSize) : 0} of ${maxSize} contracts`}
          disabled={!maxSize || blocked} onChange={e => setQty(e.target.valueAsNumber)} />
        <div className="ticket-presets">
          {[0, 25, 50, 75, 100].map(percent => {
            const size = Math.floor(maxSize * (percent / 100));
            return <Button variant="ghost" key={percent} disabled={!maxSize || blocked || (size === 0 && percent > 0)}
              title={`${size} whole contracts`} onClick={() => setQty(size)}>{percent}%</Button>;
          })}
        </div>
      </div>
      {listed && <FundingPanel row={row} quantity={wholeSize ? qty : 0} />}
      {!listed ? null : row.pool_live === 8 ? <p className="note">Pool at pilot capacity (8/8 slots)</p> : !fresh ? (
        <p className="note">{row.touched ? "Payout boundary reached." : quoteStatus.startsWith("Refreshing") ? <LoadingStatus>{quoteStatus}</LoadingStatus> : quoteStatus || (row.rfq ? "Settlement mark is stale." : "Waiting for a fresh maker quote.")}</p>
      ) : !capacity ? (
        <p className="note">Maker size is currently unavailable.</p>
      ) : !sizeOK ? (
        <p className="note">Enter 1–{capacity.toLocaleString()} whole contracts.</p>
      ) : insufficient ? (
        <p className="note">The entry premium exceeds your available balance.</p>
      ) : owner && !account ? (
        <p className="note">Waiting for your wallet balance.</p>
      ) : null}
      <Button className="primary" disabled={!!owner && (blocked || (!allowed && !needsDeposit))}
        onClick={() => {
          if (!owner) wallet();
          else if (needsDeposit && row.inverse && currency(row) !== "SOL") window.location.assign(deskPath("Faucet"));
          else if (needsDeposit && row.inverse) window.open("https://faucet.solana.com/", "_blank", "noopener,noreferrer");
          else if (needsDeposit) deposit();
          else if (allowed) setReview({ address: row.address, revision: row.revision, qty, ask, owner });
        }}>
        {!owner ? "Connect wallet" : needsDeposit ? (row.inverse ? "Get devnet " + currency(row) : "Deposit USDA") : "Review order"}
      </Button>
      {review && (
        <Modal title="Review order" close={() => setReview(null)}>
          <p className="instrument">{title(row, 2)}</p>
          <p>
            {review.qty} contract{review.qty === 1 ? "" : "s"} for a total premium of {orderSettlement(review.ask * review.qty, row)}
          </p>
          <p className="note">
            Funding varies with the mark and is collected on close. Your wallet
            also supplies devnet SOL for network fees and account rent.
          </p>
          {row.inverse && currency(row) === "SOL" && <p className="note">Your wallet wraps the SOL needed for the premium. Settlement returns wrapped SOL.</p>}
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
            Buy {isCall(row) ? "call" : "put"} for {orderSettlement(review.ask * review.qty, row)}
          </Button>
        </Modal>
      )}
    </div>
  );
}
