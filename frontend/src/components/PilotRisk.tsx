import { useEffect, useState } from 'react';
import { cash } from '../lib/paper';

type Risk = {
  scope: string;
  book_cap_micro: number;
  oracle_slippage_bps: number;
  timestamp_ms: number;
  target_sol: number;
  operator_cash_micro: number;
  operator_absorbed_micro: number;
  venue: null | {
    slot: number;
    observed_ms: number;
    healthy: boolean;
    collateral_micro: number;
    position_nanos: number;
    max_net_nanos: number;
  };
  orders: {
    id: string;
    state: string;
    side: string;
    quantity: string;
    signature: string | null;
    execution: null | {
      slot: number;
      fills: { price: string; lots: string; id: string }[];
    };
  }[];
};

export default function PilotRisk({
  request,
}: {
  request: <T>(path: string) => Promise<T>;
}) {
  const [risk, setRisk] = useState<Risk | null>(null);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await request<Risk>('risk');
        if (active) setRisk(value);
      } catch {
        if (active) setRisk(null);
      }
      if (active) timer = setTimeout(load, 5000);
    }
    void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [request]);
  if (!risk) return <p role="status">Waiting for the operator account.</p>;
  const venue = risk.venue;
  const marked =
    risk.timestamp_ms > 0 && Date.now() - risk.timestamp_ms <= 60000;
  const fresh = venue && Date.now() - venue.observed_ms <= 30000;
  return (
    <section>
      <h2>Phoenix hedge account</h2>
      <p>{risk.scope}</p>
      <p>Operator option cash {cash(risk.operator_cash_micro)} USDC</p>
      <p>
        Option hedge target{' '}
        {marked
          ? Number(risk.target_sol).toFixed(6) + ' SOL'
          : 'awaiting a fresh mark'}
      </p>
      <p>
        Custody deposit cap {cash(risk.book_cap_micro)} USDC · Oracle slippage
        limit {risk.oracle_slippage_bps} bps
      </p>
      <p>
        Funding shortfalls covered to date {cash(risk.operator_absorbed_micro)}{' '}
        USDC
      </p>
      {venue && (
        <>
          <p>
            Phoenix collateral {cash(venue.collateral_micro)} USDC · Perp
            position {venue.position_nanos / 1e9} SOL · Net position limit{' '}
            {venue.max_net_nanos / 1e9} SOL
          </p>
          <p>
            {fresh
              ? venue.healthy
                ? 'Within pilot limits'
                : 'Trading restricted'
              : 'Venue observation is stale'}{' '}
            · Slot {venue.slot} · {new Date(venue.observed_ms).toLocaleString()}
          </p>
          {marked && fresh && (
            <p>
              Residual delta{' '}
              {(risk.target_sol - venue.position_nanos / 1e9).toFixed(6)} SOL
            </p>
          )}
        </>
      )}
      <table>
        <caption>Operator hedge orders</caption>
        <thead>
          <tr>
            <th>Order</th>
            <th>Size</th>
            <th>Status</th>
            <th>Finalized slot</th>
            <th>Transaction signature</th>
          </tr>
        </thead>
        <tbody>
          {risk.orders.map((row) => (
            <tr key={row.id}>
              <td>{row.side}</td>
              <td>{row.quantity} SOL</td>
              <td>{row.state}</td>
              <td>{row.execution?.slot ?? '—'}</td>
              <td>{row.signature ?? 'Awaiting signature'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
