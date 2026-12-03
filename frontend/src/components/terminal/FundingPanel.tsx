import { fmt, valid, type Row } from "./model";

export function FundingPanel({
  row,
  quantity,
}: {
  row: Row;
  quantity: number;
}) {
  const fresh = valid(row);
  const premium = row.revision
    ? fmt(row.ask * quantity, 2) + " USDA"
    : "Awaiting quote";
  return (
    <dl className="ledger">
      <div>
        <dt>{fresh ? "Ask per contract" : "Last ask per contract"}</dt>
        <dd>{row.revision ? fmt(row.ask, 2) + " USDA" : "—"}</dd>
      </div>
      <div>
        <dt>Trading fee</dt>
        <dd>0 USDA</dd>
      </div>
      <div>
        <dt>Est. funding / hour</dt>
        <dd>
          {row.touched
            ? "Ended"
            : !fresh
              ? "Paused"
              : fmt((row.daily_funding * quantity) / 24, 2) + " USDA"}
        </dd>
      </div>
      <div className="ledger-total">
        <dt>{fresh ? "Due at entry" : "Last quoted total"}</dt>
        <dd>{premium}</dd>
      </div>
    </dl>
  );
}
