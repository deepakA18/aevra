import { useEffect, useState } from 'react';
import { fetchJSON } from '../lib/api';

interface Chain {
  market: { oracle_price_usd: number; timestamp_ms: number };
  quotes: { option_type: string; strike: number; ask: number }[];
}

interface Props {
  disabled: boolean;
  onQuote: (strike: number, quantity: number) => void;
}

const price = (value: number) =>
  value.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 4 });

export default function ProtectSol({ disabled, onQuote }: Props) {
  const [amount, setAmount] = useState('');
  const [strike, setStrike] = useState('');
  const [chain, setChain] = useState<Chain | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetchJSON<Chain>('/api/phoenix/markets/SOL/chain', {
      cache: 'no-store',
      signal: controller.signal,
    })
      .then((result) => {
        if (!controller.signal.aborted) setChain(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('The SOL option chain is unavailable.');
      });
    return () => controller.abort();
  }, [attempt]);

  const requested = Number(amount);
  const quantity = Math.min(100, Math.floor(requested));
  const puts = chain?.quotes.filter((q) => q.option_type === 'put' && q.ask > 0) ?? [];
  const selected = puts.find((q) => q.strike === Number(strike));
  const canQuote = !disabled && Boolean(selected) && Number.isFinite(requested) && quantity >= 1;
  return (
    <>
      <p>
        Simulate buying a put against SOL you hold. Each contract models protection for one SOL
        while the position is open and adequately funded.
      </p>
      <p>
        Your SOL stays in your wallet. Aevra records the option and simulated USDC in its paper
        ledger. Separate leveraged positions can still be liquidated.
      </p>
      {chain && (
        <p>
          SOL oracle {price(chain.market.oracle_price_usd)} · Indicative prices as of{' '}
          {new Date(chain.market.timestamp_ms).toLocaleTimeString()}
        </p>
      )}
      {error || (chain && puts.length === 0) ? (
        <p role="status">
          {error || 'No paper puts are available.'}{' '}
          <button
            type="button"
            onClick={() => {
              setError('');
              setChain(null);
              setAttempt((n) => n + 1);
            }}
          >
            Retry market data
          </button>
        </p>
      ) : (
        !chain && <p role="status">Loading SOL puts…</p>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (canQuote && selected) onQuote(selected.strike, quantity);
        }}
      >
        <label>
          SOL to protect
          <input
            type="number"
            min="0.000000001"
            step="0.000000001"
            required
            placeholder="e.g. 5.5"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
          />
        </label>
        <label>
          Put strike
          <select required value={strike} onChange={(event) => setStrike(event.target.value)}>
            <option value="">Choose a strike</option>
            {puts.map((q) => (
              <option key={q.strike} value={q.strike}>
                {price(q.strike)} · est. {price(q.ask)} per SOL
              </option>
            ))}
          </select>
        </label>
        <button disabled={!canQuote}>Review protection quote</button>
      </form>
      {requested > 0 && (
        <p aria-live="polite">
          {quantity < 1
            ? 'One full SOL is required for a contract.'
            : `This order covers ${quantity} SOL.`}{' '}
          {quantity >= 1 &&
            requested > quantity &&
            `${(requested - quantity).toLocaleString('en-US', { maximumFractionDigits: 9 })} SOL remains uncovered by this order. `}
          {requested > 100 && 'Each paper order is limited to 100 contracts.'}
        </p>
      )}
      {selected && (
        <p>
          A put gains intrinsic value below {price(selected.strike)}. Your proceeds depend on the
          available bid when you close. Premium, funding, liquidity and counterparty performance
          affect your net protection.
        </p>
      )}
    </>
  );
}
