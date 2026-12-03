import { settlement, valid, type Row } from "./model";

export function FundingPanel({
  row,
  quantity,
}: {
  row: Row;
  quantity: number;
}) {
  const fresh = valid(row);
  const premium = row.revision
    ? settlement((row.native_ask ?? row.ask) * quantity, row.inverse)
    : "Awaiting quote";
  return (
    <dl className="ledger">
      <div>
        <dt>{fresh ? "Ask per contract" : "Last ask per contract"}</dt>
        <dd>{row.revision ? settlement(row.native_ask ?? row.ask, row.inverse) : "—"}</dd>
      </div>
      <div>
        <dt>Trading fee</dt>
        <dd>{settlement(0, row.inverse)}</dd>
      </div>
      <div>
        <dt>Est. funding / hour</dt>
        <dd>
          {row.touched
            ? "Ended"
            : !fresh
              ? "Paused"
              : settlement(((row.native_funding ?? row.daily_funding) * quantity) / 24, row.inverse)}
        </dd>
      </div>
      <div className="ledger-total">
        <dt>{fresh ? "Due at entry" : "Last quoted total"}</dt>
        <dd>{premium}</dd>
      </div>
    </dl>
  );
}
