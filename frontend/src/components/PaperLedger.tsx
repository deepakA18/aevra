import { useEffect, useState } from 'react';
import { cash } from '../lib/paper';

type Page = {
  entries: { id: number; trade_id: string | null; purpose: string; amount_micro: number }[];
  next_before: number | null;
};

export default function PaperLedger({
  request,
  eventCursor,
  pilot = false,
}: {
  pilot?: boolean;
  request: <T>(path: string) => Promise<T>;
  eventCursor: number;
}) {
  const [cursor, setCursor] = useState<number>();
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let active = true;
    setPage(null);
    setError('');
    request<Page>('ledger?limit=20' + (cursor ? '&before=' + cursor : ''))
      .then((result) => {
        if (active) setPage(result);
      })
      .catch(() => {
        if (active) setError('Cash ledger unavailable.');
      });
    return () => {
      active = false;
    };
  }, [request, cursor, revision, eventCursor]);
  return (
    <section>
      <h2>Cash ledger</h2>
      {error && <p role="alert">{error}</p>}
      {page && (
        <table>
          <caption>{pilot ? 'Signed transfers in USDC' : 'Signed transfers in paper USDC'}</caption>
          <thead>
            <tr>
              <th>Entry</th>
              <th>Purpose</th>
              <th>Trade</th>
              <th>Amount</th>
            </tr>
          </thead>
          <tbody>
            {page.entries.map((e) => (
              <tr key={e.id}>
                <td>{e.id}</td>
                <td>{e.purpose}</td>
                <td>{e.trade_id?.slice(0, 8) ?? '—'}</td>
                <td>{cash(e.amount_micro)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {page?.next_before && (
        <button onClick={() => setCursor(page.next_before!)}>Older entries</button>
      )}
      <button
        onClick={() => {
          setCursor(undefined);
          refresh((n) => n + 1);
        }}
      >
        Refresh latest entries
      </button>
    </section>
  );
}
