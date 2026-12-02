import { cash, type Portfolio } from '../lib/paper';

export default function PaperPortfolio({
  account,
  base = '/app/paper',
}: {
  account: Portfolio;
  base?: string;
}) {
  const { positions, trades, valuation } = account;
  const open = positions.filter((lot) => lot.held > 0);
  const byId = new Map(positions.map((lot) => [lot.id, lot]));
  const realized = positions.reduce(
    (sum, lot) => sum + lot.realized_pnl_micro,
    0,
  );
  return (
    <>
      <section>
        <h2>Account value</h2>
        <dl className="paper-totals">
          <div>
            <dt>Cash</dt>
            <dd>{cash(account.cash_micro)} USDC</dd>
          </div>
          <div>
            <dt>Available for purchases after funding</dt>
            <dd>{cash(account.available_to_buy_micro)} USDC</dd>
          </div>
          <div>
            <dt>Estimated equity</dt>
            <dd>
              {valuation
                ? cash(valuation.equity_micro) + ' USDC'
                : 'Unavailable'}
            </dd>
          </div>
          <div>
            <dt>Realized P&amp;L</dt>
            <dd>{cash(realized)} USDC</dd>
          </div>
        </dl>
        {account.funding_cash_shortfall_micro > 0 && (
          <p role="alert">
            Accrued funding exceeds your cash by{' '}
            {cash(account.funding_cash_shortfall_micro)} USDC. New purchases and
            withdrawals are restricted. If your cash and total close proceeds
            run out, your positions close and the operator covers any remaining
            funding.
          </p>
        )}
        {valuation && valuation.estimated_operator_absorption_micro > 0 && (
          <p>
            Estimated funding covered by the operator at current bids:{' '}
            {cash(valuation.estimated_operator_absorption_micro)} USDC.
          </p>
        )}
        {valuation?.market_timestamp_ms && (
          <p>
            Estimated equity includes cash and open positions at indicative
            bids, less accrued funding. Phoenix SOL oracle as of{' '}
            {new Date(valuation.market_timestamp_ms).toLocaleString()}.
          </p>
        )}
        {!valuation && (
          <p role="status">
            Current bids are unavailable. Valuations will resume when fresh
            prices arrive.
          </p>
        )}
      </section>
      <section>
        <h2>Open positions</h2>
        {open.length ? (
          <table>
            <caption>Open lots · amounts in USDC</caption>
            <thead>
              <tr>
                {[
                  'Contract',
                  'Held',
                  'Bid per contract',
                  'Gross value',
                  'Accrued funding',
                  'Unrealized P&L',
                  'Action',
                ].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {open.map((lot) => {
                const mark = valuation?.marks[lot.id];
                return (
                  <tr key={lot.id}>
                    <td>
                      SOL {lot.strike} {lot.kind} · {lot.id.slice(0, 8)}
                    </td>
                    <td>{lot.held}</td>
                    <td>{mark ? cash(mark.bid_micro) : '—'}</td>
                    <td>{mark ? cash(mark.gross_value_micro) : '—'}</td>
                    <td>{cash(lot.accrued_funding_micro)}</td>
                    <td>{mark ? cash(mark.unrealized_pnl_micro) : '—'}</td>
                    <td>
                      <a href={base + '?close=' + encodeURIComponent(lot.id)}>
                        Close lot
                      </a>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <p>
            {base === '/app/paper'
              ? 'No open paper positions.'
              : 'No open positions.'}
          </p>
        )}
      </section>
      <section>
        <h2>Trade history</h2>
        {trades.length ? (
          <table>
            <caption>
              {base === '/app/paper'
                ? 'Executed paper trades'
                : 'Executed pilot trades'}{' '}
              · amounts in USDC
            </caption>
            <thead>
              <tr>
                {[
                  'Executed',
                  'Lot',
                  'Action',
                  'Quantity',
                  'Premium',
                  'Funding charged',
                  'Operator covered',
                  'Realized P&L',
                ].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {trades.map((trade) => {
                const lot = byId.get(trade.position_id)!;
                return (
                  <tr key={trade.id}>
                    <td>{new Date(trade.time_ms).toLocaleString()}</td>
                    <td>
                      SOL {lot.strike} {lot.kind} · {lot.id.slice(0, 8)}
                    </td>
                    <td>
                      {trade.close_reason === 'funding_depletion'
                        ? 'Funding close'
                        : trade.action === 'buy'
                          ? 'Buy'
                          : 'Close'}
                    </td>
                    <td>{trade.quantity}</td>
                    <td>{cash(trade.premium_micro)}</td>
                    <td>{cash(trade.funding_micro)}</td>
                    <td>{cash(trade.operator_absorbed_micro)}</td>
                    <td>
                      {trade.action === 'close'
                        ? cash(trade.realized_pnl_micro)
                        : '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <p>
            {base === '/app/paper' ? 'No paper trades yet.' : 'No trades yet.'}
          </p>
        )}
      </section>
    </>
  );
}
