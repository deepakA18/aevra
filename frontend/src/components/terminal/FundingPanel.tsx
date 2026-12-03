import { fmt, valid, type Row } from "./model";

export function FundingPanel({
  row,
  quantity,
}: {
  row: Row;
  quantity: number;
}) {
  const stale = Date.now() / 1000 > row.observed + 60;
  const premium = row.revision
    ? fmt(row.ask * quantity, 2) + " USDC"
    : "Awaiting quote";
  return (
    <dl className="ledger">
      <div>
        <dt>Entry premium</dt>
        <dd>{premium}</dd>
      </div>
      <div>
        <dt>Trading fee</dt>
        <dd>0 USDC</dd>
      </div>
      <div>
        <dt>Est. funding / hour</dt>
        <dd>
          {row.touched
            ? "Ended"
            : stale
              ? "Paused"
              : fmt((row.daily_funding * quantity) / 24, 2) + " USDC"}
        </dd>
      </div>
      <div className="ledger-total">
        <dt>{valid(row) ? "Due at entry" : "Last quoted total"}</dt>
        <dd>{premium}</dd>
      </div>
    </dl>
  );
}
