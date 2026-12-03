import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import { usePrivy } from "@privy-io/react-auth";
import { useWallets, useSignTransaction } from "@privy-io/react-auth/solana";
import { getWallets } from "@wallet-standard/app";
import type { Wallet } from "@wallet-standard/base";
import type { StandardConnectFeature, StandardDisconnectFeature, StandardEventsFeature } from "@wallet-standard/features";
import type { SolanaSignTransactionFeature } from "@solana/wallet-standard-features";
import {
  type Base64EncodedWireTransaction, type Signature, isSolanaError,
  SOLANA_ERROR__JSON_RPC__SERVER_ERROR_SEND_TRANSACTION_PREFLIGHT_FAILURE,
} from "@solana/kit";
import { devnetRpc as rpc } from "../lib/devnetRpc";
import { signPreparedTransaction } from "../lib/signedTransaction";
import { fetchJSON } from "../lib/api";
import App, { useDeskNavigation } from "../App";
import {
  Wallet as WalletIcon,
  Copy,
} from "lucide-react";
import {
  isCall,
  tradableSeries,
  type Pos,
  type Account,
  type Fill,
  type Analytics,
  type Chain,
  fmt,
  explorer,
  valid,
} from "./terminal/model";
import { OrderPanel } from "./terminal/OrderPanel";
import { OptionChainPanel } from "./terminal/OptionChainPanel";
import { MarketTicker } from "./terminal/MarketTicker";
import { MarketPicker } from "./terminal/MarketPicker";
import { DeskDivider } from "./terminal/DeskDivider";
import { MarketPanel } from "./terminal/MarketPanel";
import { PayoffPanel } from "./terminal/PayoffPanel";
import { PriceChart } from "./terminal/Charts";
import { Portfolio, History } from "./terminal/Portfolio";
import { WalletMenu } from "./terminal/WalletMenu";
import { WalletPicker } from "./terminal/WalletPicker";
import { LiquidityVaults, type LiquidityOrder } from "./terminal/LiquidityVaults";
import { Faucet } from "./terminal/Faucet";
import { Modal } from "./terminal/Modal";
import "./DevnetDesk.css";

type Signer = {
  address: string;
  sign: (tx: Uint8Array) => Promise<Uint8Array>;
};
type Pending = { signature: Signature; wire: Base64EncodedWireTransaction; height: number; claim?: boolean };
const genesis = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG";
const api = "/api/devnet";

function PrivyDesk() {
  const { login, logout, authenticated, ready } = usePrivy();
  const { wallets, ready: walletsReady } = useWallets();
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
      disconnect={logout}
      walletReady={ready && (!authenticated || walletsReady)}
      openLogin={login}
    />
  );
}
function StandardDesk() {
  const [wallets, setWallets] = useState<readonly Wallet[]>([]);
  const [signer, setSigner] = useState<(Signer & { wallet: Wallet }) | null>(null);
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
  useEffect(() => {
    if (!signer) return;
    const { wallet, address } = signer;
    const events = (wallet.features as Partial<StandardEventsFeature>)["standard:events"];
    const offChange = events?.on("change", ({ accounts }) => {
      if (accounts && !accounts.some(a => a.address === address && a.chains.includes("solana:devnet"))) {
        setSigner(null);
      }
    });
    const offUnregister = getWallets().on("unregister", (...removed) => {
      if (removed.includes(wallet)) setSigner(null);
    });
    return () => {
      offChange?.();
      offUnregister();
    };
  }, [signer]);
  async function connect(w: Wallet) {
    const f = w.features as StandardConnectFeature &
      SolanaSignTransactionFeature;
    const { accounts } = await f["standard:connect"].connect();
    const account = accounts.find((a) => a.chains.includes("solana:devnet"));
    if (!account) throw Error("Select a devnet-compatible wallet account.");
    setSigner({
      wallet: w,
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
  }
  return (
    <Desk
      signer={signer}
      disconnect={async () => {
        if (!signer) return;
        const features = signer.wallet.features as Partial<StandardDisconnectFeature>;
        await features["standard:disconnect"]?.disconnect();
        setSigner(current => current === signer ? null : current);
      }}
      walletPicker={<WalletPicker wallets={wallets} connect={connect} />}
    />
  );
}

function Desk({
  signer,
  walletReady = true,
  disconnect,
  openLogin,
  walletPicker,
}: {
  signer: Signer | null;
  walletReady?: boolean;
  disconnect: () => Promise<void>;
  openLogin?: () => void;
  walletPicker?: React.ReactNode;
}) {
  const [chain, setChain] = useState<Chain | null>(null),
    [account, setAccount] = useState<Account | null>(null);
  const [fills, setFills] = useState<Fill[]>([]),
    [historyError, setHistoryError] = useState("");
  const [selection, setSelection] = useState<{ address: string; strikeText?: string }>({ address: "" }),
    [quantity, setQty] = useState(1),
    [msg, setMsg] = useState(""),
    [last, setLast] = useState("");
  const [busy, setBusy] = useState(false),
    busyRef = useRef(false);
  const owner = signer?.address;
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const [feedError, setFeedError] = useState("");
  const storage = "aevra:devnet:pending:" + owner;
  const [pending, setPending] = useState(false);
  const refresh = useCallback(async () => {
    const results = await Promise.allSettled([
      fetchJSON<Chain>(api + "/markets").then(setChain),
      owner &&
        fetchJSON<Account>(api + "/portfolio/" + owner).then((a) => {
          if (owner === ownerRef.current) setAccount(a);
        }),
    ]);
    if (owner !== ownerRef.current) return;
    if (results[0].status === "rejected") setChain(null);
    if (results[1].status === "rejected") setAccount(null);
    const missing = ["Market", "Wallet"].filter(
      (_, i) => results[i].status === "rejected",
    );
    setFeedError(
      missing.length
        ? missing.join(" / ") + " data unavailable. Retrying automatically."
        : "",
    );
  }, [owner]);
  const history = useCallback(async () => {
    if (!owner) return;
    try {
      const rows = await fetchJSON<Fill[]>(api + "/history/" + owner);
      if (owner !== ownerRef.current) return;
      setFills(rows);
      setHistoryError("");
    } catch (e) {
      if (owner === ownerRef.current) setHistoryError(String(e));
    }
  }, [owner]);
  useEffect(() => {
    setAccount(null);
    setFills([]);
    setMsg("");
    setLast("");
    setHistoryError("");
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
  const { screen, navigate } = useDeskNavigation(!!owner, walletReady);
  const [activeSymbol, setSymbol] = useState("SOL");
  const rows = tradableSeries(chain, activeSymbol);
  const coveredCalls = rows.filter(s => s.inverse);
  const initialCall = coveredCalls.length && coveredCalls[0].spot > 0
    ? coveredCalls.reduce((near, s) => Math.abs(s.strike - s.spot) < Math.abs(near.strike - near.spot) ? s : near)
    : coveredCalls[Math.floor(coveredCalls.length / 2)];
  const row =
    rows.find((s) => s.address === selection.address) ??
    initialCall ?? rows.find(isCall) ??
    rows[0];
  const [modal, setModal] = useState<"wallet" | "deposit" | "sheet" | null>(
    null,
  );
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  useEffect(() => {
    if (owner) setModal(null);
  }, [owner]);
  const [copyMsg, setCopyMsg] = useState("");
  useEffect(() => {
    setCopyMsg("");
  }, [modal]);
  useEffect(() => {
    const ctl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const a = await fetchJSON<Analytics>(
          api + "/analytics/" + activeSymbol,
          { signal: ctl.signal },
        );
        if (!ctl.signal.aborted) {
          setAnalytics(a);
        }
      } catch (e) {
        if (!ctl.signal.aborted) {
          setAnalytics(null);
        }
      }
      if (!ctl.signal.aborted) timer = setTimeout(load, 60000);
    }
    setAnalytics(null);
    void load();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, [activeSymbol]);
  const data = analytics?.symbol === activeSymbol ? analytics : null;
  const showWallet = () => {
    if (!owner && openLogin) {
      if (!walletReady) return;
      setModal(null);
      openLogin();
      return;
    }
    setModal("wallet");
  };
  const currentAccount = account?.wallet === owner ? account : null;
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  useEffect(() => {
    const id = setInterval(() => setNow(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(id);
  }, []);
  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopyMsg("Copied.");
    } catch {
      setCopyMsg("Select the address to copy it.");
    }
  }
  async function reconcile(p: Pending, firstSend = false) {
    const state = (
      await rpc.getSignatureStatuses([p.signature], {
        searchTransactionHistory: true,
      }).send()
    ).value[0];
    if (state?.err) {
      localStorage.removeItem(storage);
      setPending(false);
      throw Error("Transaction failed on devnet.");
    }
    if (state?.confirmationStatus !== "finalized") {
      if (!state) {
        if ((await rpc.getBlockHeight({ commitment: "finalized" }).send()) > BigInt(p.height)) {
          if (p.claim) {
            localStorage.removeItem(storage);
            setPending(false);
            throw Error("Claim expired. Check faucet availability and try again.");
          }
          throw Error(
            "Signature expired with no confirmed result. Reconcile the receipt before placing another order.",
          );
        }
        try {
          await rpc.sendTransaction(p.wire, {
            encoding: "base64",
            skipPreflight: false,
            preflightCommitment: "confirmed",
          }).send();
        } catch (e) {
          if (
            firstSend &&
            isSolanaError(e, SOLANA_ERROR__JSON_RPC__SERVER_ERROR_SEND_TRANSACTION_PREFLIGHT_FAILURE)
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
          }).send()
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
    setMsg(p.claim ? "1,000 USDA minted to your wallet." : "Finalized on devnet.");
    await refresh();
    await history();
  }
  async function transact(action: "buy" | "close" | "claim" | "resume" | "liquidity", position?: Pos, liquidity?: LiquidityOrder) {
    if (!signer || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      await navigator.locks.request(
        storage,
        { ifAvailable: true },
        async (lock) => {
          if (!lock) throw Error("A transaction is in progress in another tab.");
          if ((await rpc.getGenesisHash().send()) !== genesis)
            throw Error("Expected Solana devnet.");
          const stored = localStorage.getItem(storage);
          if (stored) {
            const p = JSON.parse(stored) as Pending;
            setLast(p.signature);
            await reconcile(p);
            return;
          }
          if (action === "resume") return;
          if (action === "buy" && (!row || !valid(row)))
            throw Error("Quote expired. Review a fresh quote.");
          setMsg("Review the transaction in your wallet.");
          const t = await fetchJSON<{
            transaction: string;
            last_valid_height: number;
          }>(action === "claim" ? api + "/faucet/" + signer.address : action === "liquidity" ? api + "/vaults/prepare" : api + "/prepare", {
            method: "POST",
            body: action === "claim" ? undefined : action === "liquidity" ? JSON.stringify({wallet: signer.address, ...liquidity}) : JSON.stringify({
              wallet: signer.address,
              series: position?.series ?? row!.address,
              revision: position ? 0 : row!.revision,
              quantity: position?.quantity ?? quantity,
              position: position?.address,
              minimum_net: position ? Math.floor(position.net * 0.99) : 0,
            }),
          });
          if (signer.address !== ownerRef.current) throw Error("Connected wallet changed.");
          const signed = await signPreparedTransaction(t.transaction, signer.address, signer.sign);
          const p: Pending = { ...signed, height: t.last_valid_height, claim: action === "claim" };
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
  const latest = rows.reduce<typeof row | undefined>(
    (best, r) => (!best || r.observed > best.observed ? r : best),
    undefined,
  );
  const ticket = row && (
    <OrderPanel
      row={row}
      rows={rows}
      strikeText={selection.address === row.address ? selection.strikeText : undefined}
      select={(address, strikeText) => setSelection({ address, strikeText })}
      qty={quantity}
      setQty={setQty}
      owner={owner}
      account={currentAccount}
      manage={() => {
        setModal(null);
        navigate("Portfolio");
      }}
      deposit={() => setModal("deposit")}
      blocked={busy || pending}
      buy={() => {
        setModal(null);
        void transact("buy");
      }}
      wallet={showWallet}
    />
  );
  const positions = (
    <Portfolio
      account={currentAccount}
      owner={owner}
      chain={chain}
      fills={fills}
      close={(p) => void transact("close", p)}
      blocked={busy || pending}
      compact={screen === "Trade"}
    />
  );
  const activity = (
    <History owner={owner} chain={chain} fills={fills} error={historyError} />
  );
  const selectAsset = (sym: string) => {
    setSymbol(sym);
    setSelection({ address: "" });
    setQty(1);
  };
  return (
    <App
      connected={!!owner}
      ticker={<MarketTicker chain={chain} />}
      screen={screen}
      navigate={(s) => {
        setModal(null);
        setQty(1);
        navigate(s);
      }}
      wallet={owner ? (
        <WalletMenu key={owner} address={owner} view={showWallet} disconnect={disconnect} busy={busy} />
      ) : (
        <Button variant="ghost" className="wallet-trigger"
          aria-haspopup="dialog" disabled={!walletReady} onClick={showWallet}>
          Start trading
        </Button>
      )}
      deposit={() => setModal("deposit")}
    >
      {screen === "Trade" && (
        <>
          <div className="desk-grid trade-layout">
            <div className="stack market-column">
              <div className="market-frame" id="trade-market">
                <MarketPanel
                  picker={
                    <MarketPicker
                      symbol={activeSymbol}
                      chain={chain}
                      select={selectAsset}
                    />
                  }
                  chart={<PriceChart symbol={activeSymbol} />}
                  chain={
                    row ? (
                      <OptionChainPanel
                        referenceSpot={latest?.spot}
                        planned={chain?.strike_ladders?.[activeSymbol]}
                        rows={rows}
                        row={row}
                        analytics={data}
                        select={(s) => {
                          setSelection({ address: s });
                          if (window.matchMedia("(max-width: 760px)").matches)
                            setModal("sheet");
                        }}
                      />
                    ) : (
                      <p className="empty">
                        Awaiting {activeSymbol} devnet series.
                      </p>
                    )
                  }
                />
                <DeskDivider axis="width" />
                <DeskDivider axis="height" />
              </div>
              <Tabs defaultValue="Positions" render={<section />} className="account-dock panel">
                <TabsList activateOnFocus variant="underline" aria-label="Account view" className="underline-tabs">
                  <TabsTab value="Positions">Positions</TabsTab>
                  <TabsTab value="Activity">Activity</TabsTab>
                </TabsList>
                <TabsPanel value="Positions">{positions}</TabsPanel>
                <TabsPanel value="Activity">{activity}</TabsPanel>
              </Tabs>
            </div>
            <aside className="stack ticket-column">
              <section className="panel desktop-ticket">
                {ticket ?? (
                  <>
                    <p className="empty">
                      Order entry opens when a devnet series is available for{" "}
                      {activeSymbol}.
                    </p>
                    {!owner && (
                      <Button className="primary" onClick={showWallet}>
                        Connect wallet <WalletIcon size={16} />
                      </Button>
                    )}
                  </>
                )}
              </section>
              {row && <PayoffPanel row={row} quantity={quantity} analytics={data} now={now} />}
            </aside>
          </div>
          <Button
            className="primary mobile-ticket"
            onClick={() => setModal("sheet")}
            disabled={!row}
          >
            Open order ticket
          </Button>
        </>
      )}
      {screen === "Vaults" && <LiquidityVaults key={owner ?? "guest"} owner={owner} busy={busy || pending}
        connect={showWallet} submit={order => void transact("liquidity", undefined, order)} />}
      {screen === "Faucet" && (
        <Faucet key={owner ?? "guest"} owner={owner} busy={busy} pending={pending}
          connect={showWallet} claim={() => void transact("claim")} />
      )}
      {screen === "Portfolio" && (
        <div className="stack">
          <div className="market-header"><h1>Portfolio</h1></div>
          {positions}
          {activity}
        </div>
      )}
      {feedError && screen !== "Faucet" && (
        <p className="note" role="alert">
          {feedError}
        </p>
      )}
      <div className="txn-status" role="status" hidden={!msg && !last}>
        {msg} {last && <a href={explorer(last)}>View transaction</a>}
      </div>
      {pending && (
        <Button variant="outline" disabled={busy} onClick={() => transact("resume")}>
          Check pending transaction
        </Button>
      )}
      {modal === "sheet" && (
        <Modal title="Trade" sheet close={() => setModal(null)}>
          {ticket}
          {row && <PayoffPanel row={row} quantity={quantity} analytics={data} now={now} />}
        </Modal>
      )}
      {modal === "wallet" && (
        <Modal title={owner ? "Wallet" : "Connect wallet"} walletPicker={!owner} close={() => setModal(null)}>
          {owner ? (
            <>
              <p className="address">{owner}</p>
              <p>
                {currentAccount
                  ? fmt(currentAccount.cash) +
                    " USDA · " +
                    (currentAccount.lamports / 1e9).toFixed(4) +
                    " devnet SOL"
                  : "Loading balances…"}
              </p>
              <Button variant="outline" onClick={() => copy(owner)}>Copy address</Button>
            </>
          ) : (
            walletPicker
          )}
          {copyMsg && <p role="status">{copyMsg}</p>}
        </Modal>
      )}
      {modal === "deposit" && (
        <Modal title="Deposit USDA" close={() => setModal(null)}>
          <p>
            Send devnet USDA to your connected wallet or claim it from the faucet.
          </p>
          {owner ? (
            <>
              <label>
                Receiving wallet<code className="address">{owner}</code>
              </label>
              <Button variant="outline" onClick={() => copy(owner)}>
                <Copy size={14} /> Copy wallet
              </Button>
            </>
          ) : (
            <Button onClick={showWallet}>
              <WalletIcon size={15} /> Connect wallet
            </Button>
          )}
          {chain && (
            <label>
              Accepted devnet mint<code className="address">{chain.mint}</code>
              <Button variant="outline" onClick={() => copy(chain.mint)}>Copy mint</Button>
            </label>
          )}
          <Button variant="outline" onClick={() => { setModal(null); navigate("Faucet"); }}>Open faucet</Button>
          <p>{copyMsg}</p>
        </Modal>
      )}
    </App>
  );
}
export default import.meta.env.VITE_PRIVY_APP_ID ? PrivyDesk : StandardDesk;
