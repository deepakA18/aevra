import { toast } from "sonner";
import { LoadingStatus } from "@/components/ui/spinner";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import { usePrivy } from "@privy-io/react-auth";
import { useWallets, useSignTransaction } from "@privy-io/react-auth/solana";
import { getWallets } from "@wallet-standard/app";
import type { Wallet } from "@wallet-standard/base";
import type { StandardDisconnectFeature, StandardEventsFeature } from "@wallet-standard/features";
import { connectDevnetWallet, useDevnetWallets, type DeskSigner as Signer } from "../lib/devnetWallets";
import {
  type Signature, isSolanaError,
  SOLANA_ERROR__JSON_RPC__SERVER_ERROR_SEND_TRANSACTION_PREFLIGHT_FAILURE,
} from "@solana/kit";
import { devnetRpc as rpc } from "../lib/devnetRpc";
import { signPreparedTransaction } from "../lib/signedTransaction";
import { fetchJSON } from "../lib/api";
import App, { useDeskNavigation } from "../App";
import {
  Wallet as WalletIcon,
} from "lucide-react";
import {
  isCall,
  tradableSeries,
  assets,
  title,
  type Row,
  type Pos,
  type Account,
  type Fill,
  type Analytics,
  type Chain,
  formatOrderNumber,
  explorer,
} from "./terminal/model";
import { needsQuote, useQuoteRefresh } from "./terminal/useQuoteRefresh";
import { OrderPanel } from "./terminal/OrderPanel";
import { StrategyTicket, type DraftLeg } from "./terminal/StrategyTicket";
import { OrderReview, type LockedQuote, type OrderReviewState, type ReviewLine } from "./terminal/OrderReview";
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
import { LegacyWithdrawals, type WithdrawalOrder } from "./terminal/LegacyWithdrawals";
import { Faucet } from "./terminal/Faucet";
import { Modal } from "./terminal/Modal";
import "./DevnetDesk.css";

type Pending = { signature: Signature; height: number; claim?: boolean; strategy?: boolean };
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
  const wallets = useDevnetWallets();
  const [signer, setSigner] = useState<(Signer & { wallet: Wallet }) | null>(null);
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
    setSigner({ ...await connectDevnetWallet(w), wallet: w });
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
  const [fills, setFills] = useState<Fill[] | null>(null),
    [historyError, setHistoryError] = useState("");
  const [selection, setSelection] = useState<{ address: string; strikeText?: string }>({ address: "" }),
    [quantity, setQty] = useState(1);
  const [busy, setBusy] = useState(false),
    busyRef = useRef(false);
  const owner = signer?.address;
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const [feedError, setFeedError] = useState("");
  const storage = "aevra:devnet:pending:" + owner;
  const [receipt, setReceipt] = useState<{ key: string; tx: Pending } | null>(null);
  const pendingTx = receipt?.key === storage ? receipt.tx : null;
  const pending = !!pendingTx;
  const [review, setReview] = useState<OrderReviewState | null>(null);
  const [strategy, setStrategy] = useState<DraftLeg[]>([]);
  const marketRequest = useRef<Promise<void> | null>(null);
  const reloadChain = useCallback(() => {
    if (!marketRequest.current) {
      marketRequest.current = fetchJSON<Chain>(api + "/markets").then(setChain)
        .finally(() => { marketRequest.current = null; });
    }
    return marketRequest.current;
  }, []);
  const refresh = useCallback(async () => {
    const results = await Promise.allSettled([
      reloadChain(),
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
  }, [owner, reloadChain]);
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
    setReview(null);
    setStrategy(draft => draft.map(leg => leg.position ? { ...leg, position: undefined } : leg));
    setFills(null);
    setHistoryError("");
    function syncReceipt() {
      const raw = localStorage.getItem(storage);
      setReceipt(raw ? { key: storage, tx: JSON.parse(raw) as Pending } : null);
    }
    syncReceipt();
    const onStorage = (event: StorageEvent) => {
      if (event.key === storage || event.key === null) syncReceipt();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [storage]);
  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await Promise.all([refresh(), history()]);
      } catch (e) {
        if (!stop) setFeedError(String(e));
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
  const [marketView, setMarketView] = useState<"chart" | "strikes">("chart");
  const strikesVisible = screen === "Trade" && marketView === "strikes";
  const [activeSymbol, setSymbol] = useState(() => {
    const symbol = new URLSearchParams(window.location.search).get("market");
    return symbol && assets.includes(symbol) ? symbol : "SOL";
  });
  const rows = tradableSeries(chain, activeSymbol);
  const coveredCalls = rows.filter(s => s.inverse);
  const initialCall = coveredCalls.length && coveredCalls[0].spot > 0
    ? coveredCalls.reduce((near, s) => Math.abs(s.strike - s.spot) < Math.abs(near.strike - near.spot) ? s : near)
    : coveredCalls[Math.floor(coveredCalls.length / 2)];
  const row =
    rows.find((s) => s.address === selection.address) ??
    initialCall ?? rows.find(isCall) ??
    rows[0];
  const [modal, setModal] = useState<"wallet" | "sheet" | null>(
    null,
  );
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  useEffect(() => {
    setModal(null);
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
      if (!ctl.signal.aborted) timer = setTimeout(load, strikesVisible ? 6000 : 30000);
    }
    void load();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, [activeSymbol, strikesVisible]);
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
  const walletBalance = currentAccount ? formatOrderNumber(currentAccount.cash / 1e6) + " USDA" : "—";
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  const watched = screen === "Portfolio"
    ? chain?.series.filter(s => currentAccount?.positions.some(p => p.series === s.address)) ?? []
    : screen !== "Trade" ? [] : [
    ...(strikesVisible ? rows : row ? [row] : []),
    ...(chain?.series.filter(s => strategy.some(leg => leg.side === "buy" && leg.series === s.address)) ?? []),
  ];
  const quoteStatus = useQuoteRefresh(watched, now, reloadChain);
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
  useEffect(() => {
    if (!pendingTx || !owner) return;
    const tx = pendingTx;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let retryDelay = 2500;
    let nextHeightCheck = 0;
    const id = tx.signature;
    const feedback = { id, description: <a className="underline" href={explorer(id)} target="_blank" rel="noopener noreferrer">View transaction ↗</a> };
    toast.loading("Confirming transaction…", feedback);
    let finished = false;
    function finish(error?: string) {
      if (signal.aborted || ownerRef.current !== owner) return;
      const stored = localStorage.getItem(storage);
      if (stored && (JSON.parse(stored) as Pending).signature !== id) return;
      finished = true;
      localStorage.removeItem(storage);
      setReceipt(null);
      if (error) toast.error(error, feedback);
      else {
        if (tx.strategy) setStrategy([]);
        toast.success(tx.claim ? "Faucet claim finalized." : "Transaction finalized on devnet.", feedback);
      }
      void Promise.all([refresh(), history()]);
    }
    async function poll() {
      try {
        let status = (await rpc.getSignatureStatuses([id]).send({ abortSignal: signal })).value[0];
        if (!status && Date.now() >= nextHeightCheck) {
          const height = await rpc.getBlockHeight({ commitment: "finalized" }).send({ abortSignal: signal });
          if (height > BigInt(tx.height)) {
            status = (await rpc.getSignatureStatuses([id], { searchTransactionHistory: true })
              .send({ abortSignal: signal })).value[0];
            if (!status) return finish("Transaction expired before confirmation.");
          }
          nextHeightCheck = Date.now() + 15000;
        }
        if (status?.confirmationStatus === "finalized") {
          return finish(status.err ? "Transaction failed on devnet." : undefined);
        }
        retryDelay = status?.confirmationStatus === "confirmed" ? 5000 : 2500;
      } catch {
        // A transport error gives no execution result. Keep tracking the original signature.
        retryDelay = Math.min(retryDelay * 2, 30000);
      }
      if (!signal.aborted) timer = setTimeout(poll, retryDelay);
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
      if (!finished) toast.dismiss(id);
    };
  }, [owner, storage, pendingTx, refresh, history]);
  async function reviewOrder(lines: ReviewLine[]) {
    if (!owner || busyRef.current || pending) return;
    const draft = { owner, lines };
    setModal(null);
    setReview(draft);
    try {
      const legs = lines.map(({ order }) => ({ ...order, lock_premium: order.max_unit_premium !== undefined }));
      const single = legs.length === 1;
      const quote = await fetchJSON<LockedQuote>(api + (single ? "/prepare" : "/strategy/prepare"), {
        method: "POST", body: JSON.stringify(single ? { wallet: owner, ...legs[0] } : { wallet: owner, legs }),
      });
      if (!Number.isSafeInteger(quote.quote_expires_at) || !quote.transaction ||
          !Number.isSafeInteger(quote.last_valid_height) ||
          lines.some(({ row, order }) => !order.position &&
            quote.unit_premiums?.[order.series] !== (row.native_ask ?? row.ask))) {
        throw Error("The maker could not lock this quote. Review the current price.");
      }
      setReview(current => current === draft ? { ...draft, quote } : current);
    } catch (e) {
      const error = e instanceof Error ? e.message : String(e);
      setReview(current => current === draft ? { ...draft, error } : current);
      void reloadChain().catch(() => {});
    }
  }
  async function transact(action: "reviewed" | "close" | "claim" | "liquidity", position?: Pos, liquidity?: WithdrawalOrder, quote?: LockedQuote, claimAsset = "USDA") {
    if (!signer || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    let signature: Signature | undefined;
    const id = toast.loading("Checking transaction…");
    const feedback = () => ({
      id,
      description: signature ? <a className="underline" href={explorer(signature)} target="_blank" rel="noopener noreferrer">View transaction ↗</a> : undefined,
    });
    function progress(message: string) {
      toast.loading(message, feedback());
    }
    try {
      await navigator.locks.request(
        storage,
        { ifAvailable: true },
        async (lock) => {
          if (!lock) throw Error("A transaction is in progress in another tab.");
          const stored = localStorage.getItem(storage);
          if (stored) {
            setReceipt({ key: storage, tx: JSON.parse(stored) as Pending });
            toast.dismiss(id);
            return;
          }
          if ((await rpc.getGenesisHash().send()) !== genesis)
            throw Error("Expected Solana devnet.");
          let t: { transaction: string; last_valid_height: number };
          if (action === "reviewed") {
            if (!quote || quote.quote_expires_at <= Date.now() / 1000)
              throw Error("Quote expired. Review the order again.");
            if (await rpc.getBlockHeight({ commitment: "confirmed" }).send() > BigInt(quote.last_valid_height))
              throw Error("Transaction expired. Review the order again.");
            t = quote;
          } else {
            let path = "/prepare";
            let body: unknown;
            if (action === "liquidity") {
              path = "/vaults/prepare";
              body = { wallet: signer.address, ...liquidity };
            } else if (action === "claim") {
              path = "/faucet/" + signer.address + "?asset=" + encodeURIComponent(claimAsset);
            } else {
              if (!position) throw Error("Select a position to close.");
              body = {
                wallet: signer.address, series: position.series, revision: 0,
                quantity: position.quantity, position: position.address,
                minimum_net: Math.floor(position.net * 0.99),
              };
            }
            progress(action === "claim" ? `Checking ${claimAsset} claim…` : "Preparing transaction…");
            t = await fetchJSON(api + path, { method: "POST", body: JSON.stringify(body) });
          }
          progress("Review the transaction in your wallet.");
          if (signer.address !== ownerRef.current) throw Error("Connected wallet changed.");
          const signed = await signPreparedTransaction(t.transaction, signer.address, signer.sign);
          if (signer.address !== ownerRef.current) throw Error("Connected wallet changed.");
          if (quote && quote.quote_expires_at <= Date.now() / 1000)
            throw Error("Quote expired during signing. Review the order again.");
          signature = signed.signature;
          const tx: Pending = { signature, height: t.last_valid_height, claim: action === "claim", strategy: action === "reviewed" };
          localStorage.setItem(storage, JSON.stringify(tx));
          progress("Submitting transaction…");
          try {
            await rpc.sendTransaction(signed.wire, {
              encoding: "base64", skipPreflight: false, preflightCommitment: "confirmed",
            }).send();
          } catch (e) {
            if (isSolanaError(e, SOLANA_ERROR__JSON_RPC__SERVER_ERROR_SEND_TRANSACTION_PREFLIGHT_FAILURE)) {
              localStorage.removeItem(storage);
              throw e;
            }
            // Submission may have reached the network even if the RPC reply was lost.
          }
          toast.dismiss(id);
          if (ownerRef.current === owner) setReceipt({ key: storage, tx });
        },
      );
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      toast.error(message, feedback());
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }
  const latest = rows.reduce<typeof row | undefined>(
    (best, r) => (!best || r.observed > best.observed ? r : best),
    undefined,
  );
  function selectLeg(contract: Row, side: DraftLeg["side"]) {
    if (busy || pending) return;
    setSelection({ address: contract.address });
    setStrategy(draft => {
      const existing = draft.find(leg => leg.series === contract.address);
      const next: DraftLeg = { series: contract.address, name: title(contract, 2), side, quantity: 1 };
      if (!existing) return [...draft, next];
      if (existing.side === side) return draft.filter(leg => leg !== existing);
      return draft.map(leg => leg === existing ? next : leg);
    });
  }
  function clearTicket() {
    setStrategy([]);
    setModal(null);
  }
  const hasSelection = strategy.length > 0;
  const ticket = hasSelection ? (
    <StrategyTicket quoteStatus={quoteStatus} legs={strategy} rows={chain?.series ?? []} account={currentAccount} owner={owner}
      blocked={busy || pending} wallet={showWallet} clear={clearTicket}
      update={leg => setStrategy(draft => draft.map(l => l.series === leg.series ? leg : l))}
      remove={series => setStrategy(draft => draft.filter(l => l.series !== series))}
      review={reviewOrder} />
  ) : row && (
    <OrderPanel
      quoteStatus={needsQuote(row, now) ? quoteStatus : ""}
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
      blocked={busy || pending}
      review={reviewOrder}
      wallet={showWallet}
    />
  );
  const previewLeg = strategy.find(leg => leg.series === row?.address);
  const payoff = row && (!hasSelection || previewLeg?.side === "buy") && (
    <PayoffPanel row={row} quantity={previewLeg?.quantity ?? quantity} analytics={data} now={now} />
  );
  const loadingMarkets = !chain && !feedError;
  const positions = (
    <Portfolio
      account={currentAccount}
      owner={owner}
      chain={chain}
      fills={fills ?? []}
      close={(p) => void transact("close", p)}
      blocked={busy || pending}
      unavailable={feedError.includes("Wallet")}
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
      walletBalance={walletBalance}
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
    >
      {screen === "Trade" && (
        <>
          <div className="desk-grid trade-layout">
            <div className="stack market-column">
              <div className="market-frame" id="trade-market">
                <MarketPanel
                  view={marketView}
                  onViewChange={setMarketView}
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
                        strategy={strategy}
                        selectLeg={selectLeg}
                        blocked={busy || pending}
                        referenceSpot={latest?.spot}
                        planned={chain?.strike_ladders?.[activeSymbol]}
                        rows={rows}
                        row={row}
                        analytics={data}
                      />
                    ) : (
                      <p className="empty">
                        {loadingMarkets ? <LoadingStatus>Loading {activeSymbol} strikes…</LoadingStatus> : `Awaiting ${activeSymbol} devnet series.`}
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
                      {loadingMarkets ? <LoadingStatus>Loading order ticket…</LoadingStatus> : `Order entry opens when a devnet series is available for ${activeSymbol}.`}
                    </p>
                    {!owner && (
                      <Button className="primary" onClick={showWallet}>
                        Connect wallet <WalletIcon size={16} />
                      </Button>
                    )}
                  </>
                )}
              </section>
              {payoff || (!row && !hasSelection && (
                <section className="panel payoff-panel">
                  <h2>Payoff</h2>
                  <p className="empty">{loadingMarkets ? <LoadingStatus>Loading contract…</LoadingStatus> : "Awaiting contract data."}</p>
                </section>
              ))}
            </aside>
          </div>
          <Button
            className="primary mobile-ticket"
            onClick={() => setModal("sheet")}
            disabled={!row && !hasSelection}
          >
            {hasSelection ? `View ticket (${strategy.length})` : "Open order ticket"}
          </Button>
        </>
      )}
      {screen === "Faucet" && (
        <Faucet key={owner ?? "guest"} owner={owner} busy={busy} pending={pending}
          connect={showWallet} claim={asset => transact("claim", undefined, undefined, undefined, asset)} />
      )}
      {screen === "Portfolio" && (
        <div className="stack">
          <div className="market-header"><h1>Portfolio</h1></div>
          {positions}
          {owner && <LegacyWithdrawals key={owner} owner={owner} busy={busy || pending}
            submit={order => void transact("liquidity", undefined, order)} />}
          {activity}
        </div>
      )}
      {feedError && screen !== "Faucet" && (
        <p className="note" role="alert">
          {feedError}
        </p>
      )}
      {review && review.owner === owner && <OrderReview review={review} now={now}
        close={() => setReview(null)} blocked={busy || pending} confirm={quote => {
          setReview(null);
          void transact("reviewed", undefined, undefined, quote);
        }} />}
      {modal === "sheet" && (
        <Modal title="Trade" sheet close={() => setModal(null)}>
          {ticket}
          {payoff}
        </Modal>
      )}
      {modal === "wallet" && (
        <Modal title={owner ? "Wallet" : "Connect wallet"} walletPicker={!owner} close={() => setModal(null)}>
          {owner ? (
            <>
              <p className="address">{owner}</p>
              <p>
                {currentAccount
                  ? `${walletBalance} and ${formatOrderNumber(currentAccount.lamports / 1e9)} devnet SOL`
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
    </App>
  );
}
export default import.meta.env.VITE_PRIVY_APP_ID ? PrivyDesk : StandardDesk;
