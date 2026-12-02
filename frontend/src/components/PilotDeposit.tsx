import { useEffect, useState } from 'react';
import { cash } from '../lib/paper';

type Wallet =
  | { provider: 'attested' }
  | { provider: 'privy'; address: string; mint: string; genesis: string };

export default function PilotDeposit({
  request,
  onChange,
}: {
  request: <T>(path: string, body?: unknown) => Promise<T>;
  onChange: () => void;
}) {
  const [wallet, setWallet] = useState<Wallet | null>(null);
  const [signature, setSignature] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    request<Wallet>('custody/wallet')
      .then((w) => {
        if (active) {
          setWallet(w);
          setMessage('');
        }
      })
      .catch(() => {
        if (active) setMessage('Deposit address unavailable.');
      });
    return () => {
      active = false;
    };
  }, [request, retry]);
  if (wallet?.provider === 'attested') return null;
  return (
    <section>
      <h2>Deposit devnet USDC</h2>
      {wallet?.provider === 'privy' && (
        <>
          <p>
            Select Solana devnet in your wallet. Send test USDC of the mint shown
            below to your Privy deposit address.
          </p>
          <dl>
            <dt>Deposit address</dt>
            <dd>{wallet.address}</dd>
            <dt>USDC mint</dt>
            <dd>{wallet.mint}</dd>
            <dt>Network genesis hash</dt>
            <dd>{wallet.genesis}</dd>
          </dl>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              setBusy(true);
              try {
                const result = await request<{ amount_micro: number }>(
                  'custody/verify',
                  { signature: signature.trim() },
                );
                setMessage(
                  'Confirmed deposit of ' +
                    cash(result.amount_micro) +
                    ' USDC.',
                );
                onChange();
              } catch (error) {
                setMessage(
                  error instanceof Error
                    ? error.message
                    : 'Deposit verification unavailable.',
                );
              } finally {
                setBusy(false);
              }
            }}
          >
            <label>
              Deposit transaction signature
              <input
                required
                value={signature}
                onChange={(e) => setSignature(e.target.value)}
              />
            </label>
            <button disabled={busy}>Verify finalized deposit</button>
          </form>
          <p>
            Your options balance is recorded in the private ledger. Withdrawals
            come from the operator’s separate payout wallet.
          </p>
        </>
      )}
      {message && <p role="status">{message}</p>}
      {!wallet && message && (
        <button onClick={() => setRetry((n) => n + 1)}>Retry address</button>
      )}
    </section>
  );
}
