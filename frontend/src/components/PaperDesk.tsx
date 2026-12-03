import { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import { fetchJSON } from '../lib/api';
import PilotDeposit from './PilotDeposit';
import PilotWithdrawal from './PilotWithdrawal';
import PaperAnalysis from './PaperAnalysis';
import PaperLedger from './PaperLedger';
import PaperPortfolio from './PaperPortfolio';
import { cash, type Kind, type Portfolio, type SolChain } from '../lib/paper';
import './PaperDesk.css';

interface Ticket {
  id: string;
  position_id: string;
  action: 'buy' | 'close';
  strike: number;
  kind: Kind;
  quantity: number;
  bid_micro: number;
  ask_micro: number;
  expires_ms: number;
  hourly_rate: number;
}
const message = (e: unknown) =>
  e instanceof Error ? e.message : 'Request failed. Please retry.';

type Screen = 'ticket' | 'portfolio' | 'analysis';

const titles = {
  ticket: 'SOL paper trading',
  portfolio: 'Paper portfolio',
  analysis: 'SOL strategy analysis',
};

export default function PaperDesk({
  screen,
  pilot = false,
}: {
  screen: Screen;
  pilot?: boolean;
}) {
  const auth = useAuth();
  if (!auth.userId)
    return (
      <main className="paper-desk">
        <h1>
          {pilot
            ? screen === 'ticket'
              ? 'Private SOL devnet pilot'
              : screen === 'portfolio'
                ? 'Pilot portfolio'
                : titles[screen]
            : titles[screen]}
        </h1>
        {auth.isPrivy ? (
          <button disabled={!auth.ready} onClick={auth.login}>
            Sign in
          </button>
        ) : (
          <p>Configure Privy to sign in.</p>
        )}
      </main>
    );
  return (
    <Desk
      pilot={pilot}
      screen={screen}
      key={auth.userId}
      owner={auth.userId}
      getToken={auth.getAuthToken}
    />
  );
}

function Desk({
  owner,
  pilot,
  getToken,
  screen,
}: {
  screen: Screen;
  pilot: boolean;
  owner: string;
  getToken: () => Promise<string | null>;
}) {
  const base = pilot ? '/app/pilot' : '/app/paper';
  const token = useRef(getToken);
  token.current = getToken;
  const request = useCallback(
    async <T,>(path: string, body?: unknown, signal?: AbortSignal) => {
      const bearer = await token.current();
      if (!bearer) throw new Error('Sign in to access your account.');
      return fetchJSON<T>((pilot ? '/api/pilot/' : '/api/paper/') + path, {
        method: body === undefined ? 'GET' : 'POST',
        headers: { Authorization: 'Bearer ' + bearer },
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: 'no-store',
        signal,
      });
    },
    [pilot],
  );
  const readChain = useCallback(
    (signal: AbortSignal) => request<SolChain>('chain', undefined, signal),
    [request],
  );
  const storageKey =
    (pilot ? 'aevra-devnet-ticket:' : 'aevra-devnet-paper-ticket:') + owner;
  const [ticket, setTicket] = useState<Ticket | null>(() => {
    try {
      return JSON.parse(sessionStorage.getItem(storageKey) || 'null');
    } catch {
      return null;
    }
  });
  const [account, setAccount] = useState<Portfolio | null>(null);
  const [accountError, setAccountError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<Kind>('put');
  const [strike, setStrike] = useState(75);
  const [quantity, setQuantity] = useState(1);
  const [lotId, setLotId] = useState(() =>
    screen === 'ticket'
      ? (new URLSearchParams(window.location.search).get('close') ?? '')
      : '',
  );
  const [revision, refresh] = useState(0);
  const lot = account?.positions.find((p) => p.id === lotId && p.held > 0);
  const max = Math.min(100, lot?.held ?? 100);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const portfolio = await request<Portfolio>(
          screen === 'portfolio' ? 'portfolio?marked=true' : 'portfolio',
        );
        if (!active) return;
        setAccount(portfolio);
        setAccountError('');
      } catch (error) {
        if (!active) return;
        setAccount(null);
        setAccountError(message(error));
      }
      timer = setTimeout(load, 10000);
    }
    if (screen !== 'analysis') void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [request, revision, screen, pilot]);

  const cursor = account?.event_cursor;
  useEffect(() => {
    if (cursor === undefined) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function follow() {
      try {
        const next = await request<{ cursor: number }>(
          `events?after=${cursor}&wait=15`,
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (next.cursor > cursor!) {
          refresh((n) => n + 1);
          return;
        }
      } catch {
        if (controller.signal.aborted) return;
      }
      timer = setTimeout(follow, 1000);
    }
    void follow();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [request, cursor]);

  function selectLot(id: string) {
    setLotId(id);
    setQuantity(1);
    const url = new URL(window.location.href);
    if (url.searchParams.has('close')) {
      if (id) url.searchParams.set('close', id);
      else url.searchParams.delete('close');
      window.history.replaceState(null, '', url);
    }
  }

  function remember(next: Ticket | null) {
    setTicket(next);
    if (next) sessionStorage.setItem(storageKey, JSON.stringify(next));
    else sessionStorage.removeItem(storageKey);
  }
  async function quote(order: {
    action: 'buy' | 'close';
    strike: number;
    kind: Kind;
    quantity: number;
    position_id?: string;
  }) {
    setBusy(true);
    setNotice('');
    try {
      remember(await request<Ticket>('quotes', order));
    } catch (e) {
      setNotice(message(e));
    } finally {
      setBusy(false);
    }
  }
  async function execute() {
    if (!ticket) return;
    setBusy(true);
    setNotice('');
    try {
      const trade = await request<{ id: string }>(
        'quotes/' + ticket.id + '/execute',
        {},
      );
      remember(null);
      selectLot('');
      setNotice(
        (pilot ? 'Pilot trade recorded · ' : 'Paper trade recorded · ') +
          trade.id,
      );
      refresh((n) => n + 1);
    } catch (e) {
      setNotice(message(e));
    } finally {
      setBusy(false);
    }
  }
  const header = (
    <>
      <nav>
        <a href="/">Aevra</a>
        {screen !== 'ticket' && <a href={base}>Order ticket</a>}
        {screen !== 'analysis' && (
          <a href={base + '/analysis'}>Strategy analysis</a>
        )}
        {screen !== 'portfolio' && <a href={base + '/portfolio'}>Portfolio</a>}
      </nav>
      <header>
        <h1>
          {pilot
            ? screen === 'ticket'
              ? 'Private SOL devnet pilot'
              : screen === 'portfolio'
                ? 'Pilot portfolio'
                : titles[screen]
            : titles[screen]}
        </h1>
        <p>
          {pilot
            ? 'Prices from Phoenix Perps mainnet. Deposits and withdrawals use devnet test USDC.'
            : 'Phoenix Perps mainnet prices · Simulated cash and hedge fills'}
        </p>
      </header>
      {accountError && <p role="alert">{accountError}</p>}
    </>
  );
  if (screen === 'analysis')
    return (
      <main className="paper-desk">
        {header}
        <PaperAnalysis readChain={readChain} />
      </main>
    );
  if (screen === 'portfolio') {
    return (
      <main className="paper-desk">
        {header}
        {account ? (
          <>
            <PaperPortfolio account={account} base={base} />
            {pilot && (
              <PilotDeposit
                request={request}
                onChange={() => refresh((n) => n + 1)}
              />
            )}
            {pilot && (
              <PilotWithdrawal
                owner={owner}
                available={account.available_to_buy_micro}
                request={request}
                onChange={() => refresh((n) => n + 1)}
              />
            )}
            <PaperLedger
              pilot={pilot}
              request={request}
              eventCursor={account.event_cursor}
            />
          </>
        ) : (
          !accountError && <p role="status">Loading portfolio…</p>
        )}
      </main>
    );
  }

  return (
    <main className="paper-desk">
      {header}
      <section>
        <h2>
          {ticket
            ? pilot
              ? 'Review devnet quote'
              : 'Review paper quote'
            : 'Order ticket'}
        </h2>
        {ticket ? (
          <>
            <p>
              {ticket.action === 'buy' ? 'Buy' : 'Sell to close'}{' '}
              {ticket.quantity} × SOL {ticket.strike} {ticket.kind}
            </p>
            <p>
              {ticket.action === 'buy' ? 'Premium due' : 'Gross proceeds'}{' '}
              <strong>
                {cash(
                  ticket.quantity *
                    (ticket.action === 'buy'
                      ? ticket.ask_micro
                      : ticket.bid_micro),
                )}{' '}
                USDC
              </strong>
            </p>
            <p>
              Quote expires at{' '}
              {new Date(ticket.expires_ms).toLocaleTimeString()}. Funding
              settles on close. If funding exhausts your cash and the bid value
              of all your options, your positions close and the operator covers
              the shortfall.
            </p>
            {ticket.action === 'buy' && (
              <p>
                Estimated funding per hour for this quantity{' '}
                <strong>
                  {cash(ticket.hourly_rate * ticket.quantity * 1e6)} USDC
                </strong>
              </p>
            )}
            {lotId &&
            (ticket.position_id !== lotId || ticket.action !== 'close') ? (
              <p>
                A different quote is pending.{' '}
                <a href={base}>Review the pending quote</a> or dismiss it to
                request a quote for the selected lot.
              </p>
            ) : (
              <button disabled={busy} onClick={execute}>
                {pilot ? 'Confirm devnet trade' : 'Confirm / retry paper trade'}
              </button>
            )}
            <button
              disabled={busy}
              onClick={() => {
                remember(null);
                setNotice('');
              }}
            >
              Dismiss quote
            </button>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (lotId && !lot) return;
              void quote({
                action: lot ? 'close' : 'buy',
                strike: lot?.strike ?? strike,
                kind: lot?.kind ?? kind,
                quantity,
                position_id: lot?.id,
              });
            }}
          >
            <label>
              Action
              <select
                aria-label="Action"
                value={lotId}
                onChange={(e) => selectLot(e.target.value)}
              >
                <option value="">Buy to open</option>
                {lotId && !lot && (
                  <option value={lotId} disabled>
                    {account
                      ? 'Selected lot is unavailable'
                      : 'Loading selected lot…'}
                  </option>
                )}
                {account?.positions
                  .filter((p) => p.held > 0)
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      Close SOL {p.strike} {p.kind} · {p.held} held ·{' '}
                      {p.id.slice(0, 8)}
                    </option>
                  ))}
              </select>
            </label>
            {!lotId && (
              <>
                <label>
                  Strike
                  <select
                    aria-label="Strike"
                    value={strike}
                    onChange={(e) => setStrike(Number(e.target.value))}
                  >
                    {[70, 75, 80].map((k) => (
                      <option key={k}>{k}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Option
                  <select
                    aria-label="Option"
                    value={kind}
                    onChange={(e) => setKind(e.target.value as Kind)}
                  >
                    <option value="put">Put</option>
                    <option value="call">Call</option>
                  </select>
                </label>
              </>
            )}
            <label>
              Contracts
              <input
                type="number"
                required
                min={1}
                max={max}
                step={1}
                value={quantity || ''}
                onChange={(e) => setQuantity(Number(e.target.value))}
              />
            </label>
            <button disabled={!account || busy || Boolean(lotId && !lot)}>
              {pilot ? 'Request pilot quote' : 'Request paper quote'}
            </button>
          </form>
        )}
        {notice && <p role="status">{notice}</p>}
      </section>
      <section>
        <h2>{pilot ? 'Pilot portfolio' : 'Paper portfolio'}</h2>
        {account && (
          <>
            <p>
              Cash balance <strong>{cash(account.cash_micro)} USDC</strong>
            </p>
            {account.positions.length === 0 ? (
              <p>No positions yet.</p>
            ) : (
              <table>
                <caption>Position accounting in USDC</caption>
                <thead>
                  <tr>
                    {[
                      'Contract',
                      'Held',
                      'Entry premium',
                      'Accrued funding',
                      'Settled funding',
                      'Close proceeds',
                      'Realized P&L',
                    ].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {account.positions.map((p) => (
                    <tr key={p.id}>
                      <td>
                        SOL {p.strike} {p.kind}
                      </td>
                      <td>
                        {p.held} / {p.bought}
                      </td>
                      {[
                        p.entry_premium_micro,
                        p.accrued_funding_micro,
                        p.settled_funding_micro,
                        p.close_proceeds_micro,
                        p.realized_pnl_micro,
                      ].map((v, i) => (
                        <td key={i}>{cash(v)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </section>
    </main>
  );
}
