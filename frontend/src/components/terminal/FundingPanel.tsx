import { orderSettlement, valid, type Row } from "./model";

export function FundingPanel({
  row,
  quantity,
}: {
  row: Row;
  quantity: number;
}) {
  const fresh = valid(row);
  const premium = row.revision
    ? orderSettlement((row.native_ask ?? row.ask) * quantity, row)
    : "Awaiting quote";
  return (
    <dl className="ledger">
      <div>
        <dt>{fresh ? "Ask per contract" : "Last ask per contract"}</dt>
        <dd>{row.revision ? orderSettlement(row.native_ask ?? row.ask, row) : "—"}</dd>
      </div>
      <div>
        <dt>Trading fee</dt>
        <dd>{orderSettlement(0, row)}</dd>
      </div>
      <div>
        <dt>Est. funding / hour</dt>
        <dd>
          {row.touched
            ? "Ended"
            : !fresh
              ? "Paused"
              : orderSettlement(((row.native_funding ?? row.daily_funding) * quantity) / 24, row)}
        </dd>
      </div>
      <div className="ledger-total">
        <dt>{fresh ? "Due at entry" : "Last quoted total"}</dt>
        <dd>{premium}</dd>
      </div>
    </dl>
  );
}
