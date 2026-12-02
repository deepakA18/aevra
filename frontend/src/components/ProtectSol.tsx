import { useEffect, useState } from 'react';
import type { ReadChain, SolChain } from '../lib/paper';

interface Props {
  readChain: ReadChain;
  pilot: boolean;
  disabled: boolean;
  onQuote: (strike: number, quantity: number) => void;
}

const price = (value: number) =>
  value.toLocaleString('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 4,
  });

export default function ProtectSol({
  disabled,
  onQuote,
  pilot,
  readChain,
}: Props) {
  const [amount, setAmount] = useState('');
  const [strike, setStrike] = useState('');
  const [chain, setChain] = useState<SolChain | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    readChain(controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setChain(result);
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setError('Phoenix Perps pricing is unavailable.');
      });
    return () => controller.abort();
  }, [attempt, readChain]);

  const requested = Number(amount);
  const quantity = Math.min(100, Math.floor(requested));
  const puts =
    chain?.quotes.filter((q) => q.option_type === 'put' && q.ask > 0) ?? [];
  const selected = puts.find((q) => q.strike === Number(strike));
  const canQuote =
    !disabled &&
    Boolean(selected) &&
    Number.isFinite(requested) &&
    quantity >= 1;
  return (
    <>
      <p>
        {pilot
          ? 'Buy a put against SOL you hold.'
          : 'Simulate buying a put against SOL you hold.'}{' '}
        Each contract covers one SOL while the position is open and adequately
        funded.
      </p>
      <p>
        Your SOL stays in your wallet.{' '}
        {pilot
          ? 'The pilot records the option in its private ledger and settles the close in USDC.'
          : 'Aevra records the option and simulated USDC in its paper ledger.'}{' '}
        Separate leveraged positions can still be liquidated.
      </p>
      {chain && (
        <p>
          SOL oracle {price(chain.market.oracle_price_usd)} · Indicative prices
          as of {new Date(chain.market.timestamp_ms).toLocaleTimeString()}
        </p>
      )}
      {error || (chain && puts.length === 0) ? (
        <p role="status">
          {error || 'No puts are available.'}{' '}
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
          <select
            required
            value={strike}
            onChange={(event) => setStrike(event.target.value)}
          >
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
          {requested > 100 && 'Each order is limited to 100 contracts.'}
        </p>
      )}
      {selected && (
        <p>
          A put gains intrinsic value below {price(selected.strike)}. Your
          proceeds depend on the available bid when you close. Premium, funding,
          liquidity and counterparty performance affect your net protection. If
          funding uses up your cash and the value of your options, the operator
          closes your positions and covers any remaining funding.
        </p>
      )}
    </>
  );
}
