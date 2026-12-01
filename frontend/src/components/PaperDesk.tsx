import { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import { fetchJSON } from '../lib/api';
import ProtectSol from './ProtectSol';
import './PaperDesk.css';

type Kind = 'call' | 'put';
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
interface Lot {
  id: string;
  strike: number;
  kind: Kind;
  held: number;
  bought: number;
  entry_premium_micro: number;
  accrued_funding_micro: number;
  settled_funding_micro: number;
  close_proceeds_micro: number;
  realized_pnl_micro: number;
}
interface Risk {
  target_sol: number;
  filled_sol: number;
  residual_sol: number;
}
interface Portfolio {
  cash_micro: number;
  positions: Lot[];
  trades: {
    id: string;
    action: string;
    hedge_target: number;
    hedge_filled: number;
    residual_sol: number;
  }[];
  hedge_fills: {
    trade_id: string;
    slot: number;
    quantity_sol: number;
    price_usd: number;
    slippage_usd: number;
  }[];
}
const cash = (micro: number) =>
  (Number(micro) / 1e6).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  });
const sol = (quantity: number) =>
  Number(quantity).toLocaleString('en-US', { maximumFractionDigits: 9 });
const message = (e: unknown) => (e instanceof Error ? e.message : 'Request failed. Please retry.');

export default function PaperDesk({ protect = false }: { protect?: boolean }) {
  const auth = useAuth();
  if (!auth.userId)
    return (
      <main className="paper-desk">
        <h1>{protect ? 'Protect my SOL' : 'SOL paper trading'}</h1>
        {auth.isPrivy ? (
          <button disabled={!auth.ready} onClick={auth.login}>
            Sign in
          </button>
        ) : (
          <p>Configure Privy sign-in to open a paper account.</p>
        )}
      </main>
    );
  return (
    <Desk protect={protect} key={auth.userId} owner={auth.userId} getToken={auth.getAuthToken} />
  );
}

function Desk({
  owner,
  getToken,
  protect,
}: {
  protect: boolean;
  owner: string;
  getToken: () => Promise<string | null>;
}) {
  const token = useRef(getToken);
  token.current = getToken;
  const request = useCallback(async <T,>(path: string, body?: unknown) => {
    const bearer = await token.current();
    if (!bearer) throw new Error('Sign in to access your paper account.');
    return fetchJSON<T>('/api/paper/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { Authorization: 'Bearer ' + bearer },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
  }, []);
  const storageKey = 'aevra-paper-ticket:' + owner;
  const [ticket, setTicket] = useState<Ticket | null>(() => {
    try {
      return JSON.parse(sessionStorage.getItem(storageKey) || 'null');
    } catch {
      return null;
    }
  });
  const [account, setAccount] = useState<Portfolio | null>(null);
  const [risk, setRisk] = useState<Risk | null>(null);
  const [accountError, setAccountError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<Kind>('put');
  const [strike, setStrike] = useState(75);
  const [quantity, setQuantity] = useState(1);
  const [lotId, setLotId] = useState('');
  const [revision, refresh] = useState(0);
  const lot = account?.positions.find((p) => p.id === lotId && p.held > 0);
  const otherOrder = protect && ticket && (ticket.action !== 'buy' || ticket.kind !== 'put');
  const max = Math.min(100, lot?.held ?? 100);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      const [portfolio, marked] = await Promise.allSettled([
        request<Portfolio>('portfolio'),
        request<Risk>('risk'),
      ]);
      if (!active) return;
      setRisk(marked.status === 'fulfilled' ? marked.value : null);
      if (portfolio.status === 'fulfilled') {
        setAccount(portfolio.value);
        setAccountError('');
      } else {
        setAccount(null);
        setAccountError(message(portfolio.reason));
      }
      timer = setTimeout(load, 10000);
    }
    void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [request, revision]);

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
      const trade = await request<{ id: string }>('quotes/' + ticket.id + '/execute', {});
      remember(null);
      setLotId('');
      setQuantity(1);
      setNotice('Paper trade recorded · ' + trade.id);
      refresh((n) => n + 1);
    } catch (e) {
      setNotice(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="paper-desk">
      <nav>
        <a href="/app">Trading terminal</a>
        <a href={protect ? '/app/paper' : '/app/protect'}>
          {protect ? 'Order ticket' : 'Protect my SOL'}
        </a>
      </nav>
      <header>
        <h1>{protect ? 'Protect my SOL' : 'SOL paper trading'}</h1>
        <p>Simulated cash and Phoenix hedge fills</p>
      </header>
      {accountError && <p role="alert">{accountError}</p>}
      <section>
        <h2>
          {ticket ? 'Review paper quote' : protect ? 'Choose paper protection' : 'Order ticket'}
        </h2>
        {ticket ? (
          <>
            <p>
              {ticket.action === 'buy' ? 'Buy' : 'Sell to close'} {ticket.quantity} × SOL{' '}
              {ticket.strike} {ticket.kind}
            </p>
            <p>
              {ticket.action === 'buy' ? 'Premium due' : 'Gross proceeds'}{' '}
              <strong>
                {cash(
                  ticket.quantity * (ticket.action === 'buy' ? ticket.ask_micro : ticket.bid_micro),
                )}{' '}
                USDC
              </strong>
            </p>
            <p>
              Quote expires at {new Date(ticket.expires_ms).toLocaleTimeString()}. Funding settles
              on close.
            </p>
            {ticket.action === 'buy' && (
              <p>
                Entry funding per hour for this quantity{' '}
                <strong>{cash(ticket.hourly_rate * ticket.quantity * 1e6)} USDC</strong>
              </p>
            )}
            {otherOrder ? (
              <p>
                This pending order came from the trading desk.{' '}
                <a href="/app/paper">Review it on the order ticket</a> or dismiss it to choose a
                protective put.
              </p>
            ) : (
              <button disabled={busy} onClick={execute}>
                Confirm / retry paper trade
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
        ) : protect ? (
          <ProtectSol
            disabled={!account || busy}
            onQuote={(strike, quantity) =>
              void quote({ action: 'buy', kind: 'put', strike, quantity })
            }
          />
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
                onChange={(e) => {
                  setLotId(e.target.value);
                  setQuantity(1);
                }}
              >
                <option value="">Buy to open</option>
                {account?.positions
                  .filter((p) => p.held > 0)
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      Close SOL {p.strike} {p.kind} · {p.held} held · {p.id.slice(0, 8)}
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
              Request paper quote
            </button>
          </form>
        )}
        {notice && <p role="status">{notice}</p>}
      </section>
      <section>
        <h2>Paper portfolio</h2>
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
      <section>
        <h2>Operator hedge risk</h2>
        {risk ? (
          <p>
            Target {sol(risk.target_sol)} SOL · Filled {sol(risk.filled_sol)} SOL · Residual{' '}
            {sol(risk.residual_sol)} SOL
          </p>
        ) : (
          <p>Current market risk unavailable.</p>
        )}
        {Boolean(account?.trades.length) && (
          <table>
            <caption>Your paper hedge intents</caption>
            <thead>
              <tr>
                <th>Trade</th>
                <th>Target SOL</th>
                <th>Filled SOL</th>
                <th>Residual SOL</th>
              </tr>
            </thead>
            <tbody>
              {account!.trades.map((t) => (
                <tr key={t.id}>
                  <td>
                    {t.action} · {t.id.slice(0, 8)}
                  </td>
                  <td>{sol(t.hedge_target)}</td>
                  <td>{sol(t.hedge_filled)}</td>
                  <td>{sol(t.residual_sol)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {Boolean(account?.hedge_fills.length) && (
          <table>
            <caption>Simulated fills</caption>
            <thead>
              <tr>
                <th>Trade</th>
                <th>Book slot</th>
                <th>Signed SOL</th>
                <th>Price USD</th>
                <th>Slippage USD</th>
              </tr>
            </thead>
            <tbody>
              {account!.hedge_fills.map((f, i) => (
                <tr key={i}>
                  <td>{f.trade_id.slice(0, 8)}</td>
                  <td>{f.slot}</td>
                  <td>{sol(f.quantity_sol)}</td>
                  <td>{f.price_usd}</td>
                  <td>{Number(f.slippage_usd).toFixed(6)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </main>
  );
}
