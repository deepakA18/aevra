import { useCallback, useEffect, useRef, useState } from "react";
import { usePrivy } from "@privy-io/react-auth";
import { useWallets, useSignTransaction } from "@privy-io/react-auth/solana";
import { getWallets } from "@wallet-standard/app";
import type { Wallet } from "@wallet-standard/base";
import type { StandardConnectFeature } from "@wallet-standard/features";
import type { SolanaSignTransactionFeature } from "@solana/wallet-standard-features";
import { Connection, Transaction, SendTransactionError } from "@solana/web3.js";
import { getBase58Decoder } from "@solana/kit";
import { fetchJSON } from "../lib/api";
import "./DevnetDesk.css";

type Signer = {
  address: string;
  sign: (tx: Uint8Array) => Promise<Uint8Array>;
};
type Row = {
  address: string;
  symbol: string;
  strike: number;
  cap: number;
  mark: number;
  spot: number;
  ask: number;
  capacity: number;
  revision: number;
  observed: number;
  expiry: number;
  daily_funding: number;
  touched: boolean;
};
type Chain = { series: Row[]; mint: string; free: number; locked: number };
type Pos = {
  address: string;
  series: string;
  quantity: number;
  net: number;
  premium: number;
  funding: number;
  closeable: boolean;
};
type Account = {
  wallet: string;
  cash: number;
  lamports: number;
  positions: Pos[];
};
type Fill = {
  signature: string;
  action: string;
  quantity: number;
  cash_change: number;
  position: string;
  series: string;
  realized_pnl: number | null;
};
type Risk = {
  symbol: string;
  contracts: number;
  maker_delta: number | null;
  external_hedge_configured: boolean;
  filled: number | null;
  residual: number | null;
};
type Pending = { signature: string; wire: string; height: number };
const rpc = new Connection(
  import.meta.env.VITE_DEVNET_RPC || "https://api.devnet.solana.com",
  "confirmed",
);
const genesis = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG";
const fmt = (micro: number) =>
  (micro / 1e6).toLocaleString("en-US", { maximumFractionDigits: 6 });
const explorer = (sig: string) =>
  "https://explorer.solana.com/tx/" + sig + "?cluster=devnet";
const decode = (s: string) => Uint8Array.from(atob(s), (x) => x.charCodeAt(0));
const encode = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes));
const api = "/api/devnet";

function PrivyDesk() {
  const { login, authenticated } = usePrivy();
  const { wallets } = useWallets();
  const { signTransaction } = useSignTransaction();
  const wallet = authenticated ? wallets[0] : undefined;
  const signer = wallet
    ? {
        address: wallet.address,
        sign: async (transaction: Uint8Array) =>
          (
            await signTransaction({
              wallet,
              transaction,
              chain: "solana:devnet",
            })
          ).signedTransaction,
      }
    : null;
  return (
    <Desk
      signer={signer}
      connect={<button onClick={() => login()}>Connect wallet</button>}
    />
  );
}
function StandardDesk() {
  const [wallets, setWallets] = useState<readonly Wallet[]>([]);
  const [signer, setSigner] = useState<Signer | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const registry = getWallets();
    const sync = () =>
      setWallets(
        registry
          .get()
          .filter(
            (w) =>
              w.chains.includes("solana:devnet") &&
              "standard:connect" in w.features &&
              "solana:signTransaction" in w.features,
          ),
      );
    sync();
    const a = registry.on("register", sync),
      b = registry.on("unregister", sync);
    return () => {
      a();
      b();
    };
  }, []);
  async function connect(w: Wallet) {
    try {
      const f = w.features as StandardConnectFeature &
        SolanaSignTransactionFeature;
      const { accounts } = await f["standard:connect"].connect();
      const account = accounts.find((a) => a.chains.includes("solana:devnet"));
      if (!account) throw Error("Select a devnet-compatible wallet account.");
      setSigner({
        address: account.address,
        sign: async (transaction) =>
          (
            await f["solana:signTransaction"].signTransaction({
              account,
              transaction,
              chain: "solana:devnet",
            })
          )[0].signedTransaction,
      });
    } catch (e) {
      setError(String(e));
    }
  }
  return (
    <Desk
      signer={signer}
      connect={
        <>
          {wallets.map((w) => (
            <button key={w.name} onClick={() => connect(w)}>
              Connect {w.name}
            </button>
          ))}
          {!wallets.length && "Connect a Solana wallet with devnet enabled."}
          {error}
        </>
      }
    />
  );
}

function Desk({
  signer,
  connect,
}: {
  signer: Signer | null;
  connect: React.ReactNode;
}) {
  const [chain, setChain] = useState<Chain | null>(null),
    [account, setAccount] = useState<Account | null>(null);
  const [risks, setRisks] = useState<Risk[]>([]);
  const [fills, setFills] = useState<Fill[]>([]),
    [historyError, setHistoryError] = useState("");
  const [selected, select] = useState(""),
    [qty, setQty] = useState(1),
    [msg, setMsg] = useState(""),
    [last, setLast] = useState("");
  const [busy, setBusy] = useState(false),
    busyRef = useRef(false);
  const owner = signer?.address;
  const storage = "aevra:devnet:pending:" + owner;
  const [pending, setPending] = useState(false);
  const refresh = useCallback(async () => {
    const data = await fetchJSON<Chain>(api + "/markets");
    setChain(data);
    if (owner)
      setAccount(await fetchJSON<Account>(api + "/portfolio/" + owner));
    setRisks(await fetchJSON<Risk[]>(api + "/risk"));
  }, [owner]);
  const history = useCallback(async () => {
    if (!owner) return;
    try {
      setFills(await fetchJSON<Fill[]>(api + "/history/" + owner));
      setHistoryError("");
    } catch (e) {
      setHistoryError(String(e));
    }
  }, [owner]);
  useEffect(() => {
    setAccount(null);
    setFills([]);
    setPending(!!localStorage.getItem(storage));
  }, [storage]);
  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await Promise.all([refresh(), history()]);
      } catch (e) {
        if (!stop) setMsg(String(e));
      }
      if (!stop) timer = setTimeout(poll, 6000);
    }
    void poll();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [refresh, history]);
  const row =
    chain?.series.find((s) => s.address === selected) ??
    chain?.series.find((s) => s.symbol === "SOL" && !s.cap);
  const protecting =
    window.location.pathname.replace(/\/$/, "") === "/app/devnet/protect";
  const valid = (r: Row) =>
    !r.touched &&
    Math.floor(Date.now() / 1000) <= Math.min(r.expiry, r.observed + 60);
  async function reconcile(p: Pending, firstSend = false) {
    const state = (
      await rpc.getSignatureStatuses([p.signature], {
        searchTransactionHistory: true,
      })
    ).value[0];
    if (state?.err) {
      localStorage.removeItem(storage);
      setPending(false);
      throw Error("Transaction failed on devnet. Review the current quote.");
    }
    if (state?.confirmationStatus !== "finalized") {
      if (!state) {
        if ((await rpc.getBlockHeight("finalized")) > p.height)
          throw Error(
            "Signature expired with no confirmed result. Reconcile the receipt before placing another order.",
          );
        try {
          await rpc.sendRawTransaction(decode(p.wire), {
            skipPreflight: false,
            preflightCommitment: "confirmed",
          });
        } catch (e) {
          if (
            firstSend &&
            e instanceof SendTransactionError &&
            /simulation failed/i.test(e.message)
          ) {
            localStorage.removeItem(storage);
            setPending(false);
          }
          throw e;
        }
      }
      setMsg("Submitted. Waiting for finality…");
      for (let i = 0; i < 55; i++) {
        await new Promise((r) => setTimeout(r, 1200));
        const status = (
          await rpc.getSignatureStatuses([p.signature], {
            searchTransactionHistory: true,
          })
        ).value[0];
        if (status?.err) {
          localStorage.removeItem(storage);
          setPending(false);
          throw Error("Transaction failed on devnet.");
        }
        if (status?.confirmationStatus === "finalized") break;
        if (i === 54)
          throw Error("Still pending. Check this same transaction again.");
      }
    }
    localStorage.removeItem(storage);
    setPending(false);
    setMsg("Finalized on devnet.");
    await refresh();
    await history();
  }
  async function trade(position?: Pos) {
    if (!signer || !row || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      await navigator.locks.request(
        storage,
        { ifAvailable: true },
        async (lock) => {
          if (!lock) throw Error("An order is in progress in another tab.");
          if ((await rpc.getGenesisHash()) !== genesis)
            throw Error("Expected Solana devnet.");
          const stored = localStorage.getItem(storage);
          if (stored) {
            const p = JSON.parse(stored) as Pending;
            setLast(p.signature);
            await reconcile(p);
            return;
          }
          setMsg("Review the transaction in your wallet.");
          const t = await fetchJSON<{
            transaction: string;
            last_valid_height: number;
          }>(api + "/prepare", {
            method: "POST",
            body: JSON.stringify({
              wallet: signer.address,
              series: position?.series ?? row.address,
              revision: row.revision,
              quantity: qty,
              position: position?.address,
              minimum_net: position ? Math.floor(position.net * 0.99) : 0,
            }),
          });
          const wire = await signer.sign(decode(t.transaction));
          const tx = Transaction.from(wire);
          if (
            !tx.signature ||
            !tx.verifySignatures() ||
            !tx
              .serializeMessage()
              .equals(
                Transaction.from(decode(t.transaction)).serializeMessage(),
              )
          )
            throw Error("Wallet signature or message mismatch.");
          const p = {
            signature: getBase58Decoder().decode(tx.signature),
            wire: encode(wire),
            height: t.last_valid_height,
          };
          localStorage.setItem(storage, JSON.stringify(p));
          setLast(p.signature);
          setPending(true);
          await reconcile(p, true);
        },
      );
    } catch (e) {
      setMsg(String(e));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }
  return (
    <main className="devnet-desk">
      <header>
        <a href="/">Aevra</a>
        <span>Solana devnet</span>
        <a href={protecting ? "/app/devnet" : "/app/devnet/protect"}>
          {protecting ? "All markets" : "Protect my SOL"}
        </a>
        <a href="/app/paper">Paper desk</a>
      </header>
      <h1>{protecting ? "Protect my SOL" : "Trade everlasting options"}</h1>
      <p>
        {owner ? (
          <>
            Wallet <code>{owner}</code>
          </>
        ) : (
          connect
        )}
      </p>
      {chain && row && (
        <section>
          <h2>Order ticket</h2>
          <label>
            Market and strike{" "}
            <select
              value={row.address}
              onChange={(e) => select(e.target.value)}
            >
              {chain.series
                .filter((s) => !protecting || (s.symbol === "SOL" && !s.cap))
                .map((s) => (
                  <option key={s.address} value={s.address}>
                    {s.symbol} · {s.cap ? "Call" : "Put"} · {fmt(s.strike)}
                  </option>
                ))}
            </select>
          </label>
          {protecting && (
            <p>
              Each put covers one SOL below the {fmt(row.strike)} strike. Entry
              premium and accrued funding reduce net protection.
            </p>
          )}
          <dl>
            <dt>Phoenix reference</dt>
            <dd>{fmt(row.spot)}</dd>
            <dt>Premium per contract</dt>
            <dd>{fmt(row.ask)} test USDC</dd>
            {row.cap > 0 && (
              <>
                <dt>Call ceiling</dt>
                <dd>{fmt(row.cap)}</dd>
              </>
            )}
            <dt>Maximum gross payout per contract</dt>
            <dd>{fmt(row.cap ? row.cap - row.strike : row.strike)}</dd>
            <dt>Last Phoenix observation</dt>
            <dd>
              {row.observed
                ? new Date(row.observed * 1000).toLocaleTimeString()
                : "Awaiting publication"}
            </dd>
            <dt>Funding per contract per day</dt>
            <dd>
              {row.touched
                ? "Ended at ceiling"
                : Date.now() / 1000 > row.observed + 60
                  ? "Paused · stale price"
                  : fmt(row.daily_funding) + " test USDC"}
            </dd>
            <dt>Available contracts</dt>
            <dd>{valid(row) ? row.capacity : 0}</dd>
          </dl>
          <label>
            {protecting ? "Whole SOL to protect" : "Contracts"}{" "}
            <input
              type="number"
              min="1"
              max={row.capacity}
              value={qty}
              onChange={(e) => setQty(+e.target.value)}
            />
          </label>
          <button
            disabled={
              !owner ||
              busy ||
              pending ||
              !valid(row) ||
              !Number.isInteger(qty) ||
              qty < 1 ||
              qty > row.capacity
            }
            onClick={() => trade()}
          >
            Buy for {fmt(row.ask * qty)} test USDC
          </button>
          {!valid(row) && (
            <p>
              {row.touched
                ? "Ceiling reached. Buying has ended."
                : "Waiting for a fresh funded quote."}
            </p>
          )}
        </section>
      )}
      {account && account.wallet === owner && (
        <section>
          <h2>Portfolio</h2>
          <p>
            {fmt(account.cash)} test USDC available ·{" "}
            {(account.lamports / 1e9).toFixed(4)} devnet SOL
          </p>
          {(!account.cash || account.lamports < 5e6) && (
            <p>
              Request test USDC from the maker for this wallet and use the{" "}
              <a href="https://faucet.solana.com/">Solana devnet faucet</a> for
              fees and rent.
            </p>
          )}
          {account.positions.length === 0
            ? "No open positions."
            : account.positions.map((p) => {
                const s = chain?.series.find((r) => r.address === p.series);
                return (
                  <article key={p.address}>
                    <strong>
                      {s?.symbol} {s?.cap ? "call" : "put"} × {p.quantity}
                    </strong>
                    <p>
                      Paid {fmt(p.premium)} · Funding {fmt(p.funding)} ·
                      Estimated proceeds {fmt(p.net)}
                    </p>
                    <button
                      disabled={busy || pending || !p.closeable}
                      onClick={() => trade(p)}
                    >
                      Close · minimum {fmt(Math.floor(p.net * 0.99))}
                    </button>
                  </article>
                );
              })}
          <h2>Finalized trades</h2>
          {historyError && <p>{historyError}</p>}
          {fills.map((f) => (
            <p key={f.signature + f.position}>
              {f.action} · {fmt(f.cash_change)} test USDC{" "}
              {f.realized_pnl !== null && <> · P&amp;L {fmt(f.realized_pnl)}</>}{" "}
              · <a href={explorer(f.signature)}>Receipt</a>
            </p>
          ))}
        </section>
      )}
      {pending && (
        <button disabled={busy} onClick={() => trade()}>
          Check pending transaction
        </button>
      )}
      <p role="status">
        {msg} {last && <a href={explorer(last)}>View transaction</a>}
      </p>
      {row && (
        <section>
          <h2>Maker inventory · {row.symbol}</h2>
          {risks
            .filter((r) => r.symbol === row.symbol)
            .map((r) => (
              <div key={r.symbol}>
                <p>
                  Open contracts {r.contracts} · Maker option delta{" "}
                  {r.maker_delta == null
                    ? "awaiting a fresh mark"
                    : `${r.maker_delta} ${r.symbol}`}
                </p>
                <p>
                  {r.external_hedge_configured
                    ? r.filled === null
                      ? "Awaiting a fresh external hedge observation."
                      : `External hedge ${r.filled} ${r.symbol} · Remaining hedge target ${r.residual ?? "unavailable"}`
                    : "Entry quotes adjust with inventory. Position escrow funds payouts."}
                </p>
              </div>
            ))}
          {!risks.some((r) => r.symbol === row.symbol) && (
            <p>Awaiting finalized inventory.</p>
          )}
        </section>
      )}
      {chain && (
        <footer>
          Maker capital · {fmt(chain.free)} free · {fmt(chain.locked)} locked
          test USDC
        </footer>
      )}
    </main>
  );
}
export default import.meta.env.VITE_PRIVY_APP_ID ? PrivyDesk : StandardDesk;
