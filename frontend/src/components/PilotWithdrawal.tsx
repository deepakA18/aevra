import { useEffect, useState } from 'react';
import { cash } from '../lib/paper';

type Reservation = { withdrawal_id: string; amount_micro: number; destination: string };
type Result = { state: string; reference?: string | null };

export default function PilotWithdrawal({
  owner,
  available,
  request,
  onChange,
}: {
  owner: string;
  available: number;
  request: <T>(path: string, body?: unknown) => Promise<T>;
  onChange: () => void;
}) {
  const key = 'aevra-devnet-withdrawal:' + owner;
  const [draft, setDraft] = useState<Reservation | null>(() => {
    try {
      return JSON.parse(sessionStorage.getItem(key) || 'null');
    } catch {
      return null;
    }
  });
  const [submitted, setSubmitted] = useState(sessionStorage.getItem(key + ':submitted') === 'yes');
  const [amount, setAmount] = useState('');
  const [destination, setDestination] = useState('');
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!draft) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const status = await request<Result>('withdrawals/' + draft!.withdrawal_id);
        if (!active) return;
        setResult(status);
        if (status.state !== 'reserved') return;
      } catch {
        if (!active) return;
      }
      timer = setTimeout(check, 5000);
    }
    void check();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [draft, request]);
  function clear() {
    sessionStorage.removeItem(key);
    sessionStorage.removeItem(key + ':submitted');
    setSubmitted(false);
    setDraft(null);
    setResult(null);
    setError('');
  }
  async function confirm() {
    if (!draft) return;
    setBusy(true);
    sessionStorage.setItem(key + ':submitted', 'yes');
    setSubmitted(true);
    setError('');
    try {
      setResult(await request<Result>('withdrawals', draft));
      onChange();
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Withdrawal request failed.';
      if (/^\[(400|401|403|422)\]/.test(message) || message.includes('insufficient_available_cash')) {
        sessionStorage.removeItem(key + ':submitted');
        setSubmitted(false);
      }
      setError(message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section>
      <h2>Withdraw devnet USDC</h2>
      {draft ? (
        <>
          <p>
            {cash(draft.amount_micro)} USDC to {draft.destination}
          </p>
          {result ? (
            <>
              <p role="status">
                Withdrawal {result.state} · {draft.withdrawal_id}
              </p>
              {result.reference && <p>Custodian reference {result.reference}</p>}
              {result.state !== 'reserved' && <button onClick={clear}>New withdrawal</button>}
            </>
          ) : (
            <>
              <button disabled={busy} onClick={confirm}>
                Confirm withdrawal
              </button>
              <button disabled={busy || submitted} onClick={clear}>
                Dismiss
              </button>
            </>
          )}
        </>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!/^\d+(\.\d{1,6})?$/.test(amount)) {
              setError('Enter a USDC amount with up to six decimals.');
              return;
            }
            const [whole, frac = ''] = amount.split('.');
            const micro = Number(whole + frac.padEnd(6, '0'));
            if (!Number.isSafeInteger(micro) || micro <= 0 || micro > available) {
              setError('Amount exceeds available cash or is below one micro-USDC.');
              return;
            }
            const entry = {
              withdrawal_id: crypto.randomUUID(),
              destination: destination.trim(),
              amount_micro: micro,
            };
            sessionStorage.setItem(key, JSON.stringify(entry));
            setError('');
            setDraft(entry);
          }}
        >
          <label>
            USDC amount
            <input
              required
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
          </label>
          <label>
            Destination Solana wallet
            <input
              required
              minLength={32}
              maxLength={44}
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
            />
          </label>
          <button>Review withdrawal</button>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
