import { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import { fetchJSON } from '../lib/api';
import ProtectSol from './ProtectSol';
import PilotDeposit from './PilotDeposit';
import PilotWithdrawal from './PilotWithdrawal';
import PilotRisk from './PilotRisk';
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
interface Risk {
  timestamp_ms: number;
  oracle_price_usd: number;
  operator_cash_micro: number;
  operator_absorbed_micro: number;
  contracts: { strike: number; kind: Kind; held: number }[];
  rebalances: {
    id: number;
    slot: number;
    quantity_sol: number;
    price_usd: number;
  }[];
  target_sol: number;
  filled_sol: number;
  residual_sol: number;
}
const sol = (quantity: number) =>
  Number(quantity).toLocaleString('en-US', { maximumFractionDigits: 9 });
const message = (e: unknown) =>
  e instanceof Error ? e.message : 'Request failed. Please retry.';

type Screen = 'ticket' | 'protect' | 'portfolio' | 'risk' | 'analysis';

const titles = {
  ticket: 'SOL paper trading',
  protect: 'Protect my SOL',
  portfolio: 'Paper portfolio',
  risk: 'Operator risk',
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
  const protect = screen === 'protect';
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
  const [risk, setRisk] = useState<Risk | null>(null);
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
  const otherOrder =
    protect && ticket && (ticket.action !== 'buy' || ticket.kind !== 'put');
  const max = Math.min(100, lot?.held ?? 100);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      const [portfolio, marked] = await Promise.allSettled([
        request<Portfolio>(
          screen === 'portfolio' ? 'portfolio?marked=true' : 'portfolio',
        ),
        screen === 'risk' && !pilot ? request<Risk>('risk') : null,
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
        {screen !== 'risk' && <a href={base + '/risk'}>Operator risk</a>}
        {screen !== 'analysis' && (
          <a href={base + '/analysis'}>Strategy analysis</a>
        )}
        {!protect && (
          <a href={pilot ? base + '/protect' : '/app/protect'}>
            Protect my SOL
          </a>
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
  if (pilot && screen === 'risk')
    return (
      <main className="paper-desk">
        {header}
        <PilotRisk request={request} />
      </main>
    );
  if (screen === 'risk')
    return (
      <main className="paper-desk">
        {header}
        <section>
          <h2>Operator hedge risk</h2>
          {risk ? (
            <p>
              Target {sol(risk.target_sol)} SOL · Filled {sol(risk.filled_sol)}{' '}
              SOL · Residual {sol(risk.residual_sol)} SOL
            </p>
          ) : (
            <p>Current market risk unavailable.</p>
          )}
          {risk && (
            <>
              <p>
                Paper operator cash {cash(risk.operator_cash_micro)} USDC.
                Funding shortfalls covered to date{' '}
                {cash(risk.operator_absorbed_micro)} USDC. Simulated perp
                inventory is measured in SOL. Wallet balances and on-chain
                margin are outside this simulation.
              </p>
              <p>
                Oracle ${sol(risk.oracle_price_usd)} per SOL ·{' '}
                {new Date(risk.timestamp_ms).toLocaleString()}
              </p>
              <h2>Open short option inventory</h2>
              {risk.contracts.length ? (
                <ul>
                  {risk.contracts.map((c) => (
                    <li key={c.strike + c.kind}>
                      {c.held} × SOL {c.strike} {c.kind}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No open contracts.</p>
              )}
              {risk.rebalances.length > 0 && (
                <table>
                  <caption>Recent delta rebalancing fills</caption>
                  <thead>
                    <tr>
                      <th>Book slot</th>
                      <th>Signed SOL</th>
                      <th>Price USD</th>
                    </tr>
                  </thead>
                  <tbody>
                    {risk.rebalances.map((f) => (
                      <tr key={f.id}>
                        <td>{f.slot}</td>
                        <td>{sol(f.quantity_sol)}</td>
                        <td>{sol(f.price_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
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
            : protect
              ? pilot
                ? 'Choose protection'
                : 'Choose paper protection'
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
            ) : otherOrder ? (
              <p>
                This pending order came from the trading desk.{' '}
                <a href={base}>Review it on the order ticket</a> or dismiss it
                to choose a protective put.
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
        ) : protect ? (
          <ProtectSol
            pilot={pilot}
            readChain={readChain}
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
      <p>
        <a href={base + '/risk'}>
          {pilot ? 'View Phoenix hedge orders' : 'View simulated hedge fills'}
        </a>
      </p>
    </main>
  );
}
