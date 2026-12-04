import { useEffect, useState } from 'react';
import { cash, type SolChain, type ReadChain } from '../lib/paper';

export default function PaperAnalysis({ readChain }: { readChain: ReadChain }) {
  const [chain, setChain] = useState<SolChain | null>(null);
  const [amounts, setAmounts] = useState<Record<string, number>>({});
  const [hours, setHours] = useState(1);
  const [revision, refresh] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    setError('');
    setChain(null);
    readChain(abort.signal)
      .then((c) => {
        if (!abort.signal.aborted) setChain(c);
      })
      .catch(() => {
        if (!abort.signal.aborted) setError('Fresh market prices are unavailable.');
      });
    return () => abort.abort();
  }, [revision, readChain]);
  let premium = 0,
    funding = 0,
    delta = 0;
  for (const q of chain?.quotes ?? []) {
    const n = amounts[q.strike + q.option_type] || 0;
    premium += n * (n >= 0 ? q.ask : q.bid);
    funding += n * q.hourly_funding_usdc;
    delta += n * q.delta;
  }
  return (
    <section>
      <h2>Compare option legs</h2>
      <p>
        Enter positive contracts for a long leg or negative contracts for a hypothetical short. Each
        contract represents one SOL.
      </p>
      {error && <p role="alert">{error}</p>}
      <button onClick={() => refresh((n) => n + 1)}>Refresh prices</button>
      {chain && (
        <>
          <p>
            SOL oracle ${chain.market.oracle_price_usd} at{' '}
            {new Date(chain.market.timestamp_ms).toLocaleString()}
          </p>
          <table>
            <thead>
              <tr>
                <th>Contract</th>
                <th>Bid USDC</th>
                <th>Ask USDC</th>
                <th>Contracts</th>
              </tr>
            </thead>
            <tbody>
              {chain.quotes.map((q) => {
                const key = q.strike + q.option_type;
                return (
                  <tr key={key}>
                    <td>
                      SOL {q.strike} {q.option_type}
                    </td>
                    <td>{cash(q.bid * 1e6)}</td>
                    <td>{cash(q.ask * 1e6)}</td>
                    <td>
                      <input
                        aria-label={'Contracts for ' + key}
                        type="number"
                        step="1"
                        value={amounts[key] || ''}
                        onChange={(e) =>
                          setAmounts({ ...amounts, [key]: Math.trunc(Number(e.target.value)) })
                        }
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <label>
            Holding period in hours
            <input
              type="number"
              min="0"
              value={hours}
              onChange={(e) => setHours(Math.max(0, Number(e.target.value)))}
            />
          </label>
          <p>
            Net premium debit {cash(premium * 1e6)} USDC, net delta {delta.toFixed(4)} SOL
          </p>
          <p>
            Estimated funding debit over {hours} hours at current rates{' '}
            {cash(funding * hours * 1e6)} USDC. Actual funding changes as prices move.
          </p>
        </>
      )}
    </section>
  );
}
