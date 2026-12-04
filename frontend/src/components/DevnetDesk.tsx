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
import { prepareUsdaTransfer, type UsdaTransfer } from "../lib/usdaTransfer";
import { WalletFunds } from "./terminal/WalletFunds";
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
  fmt,
  explorer,
  valid,
} from "./terminal/model";
import { needsQuote, useQuoteRefresh } from "./terminal/useQuoteRefresh";
import { OrderPanel } from "./terminal/OrderPanel";
import { StrategyTicket, type DraftLeg, type StrategyOrder } from "./terminal/StrategyTicket";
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

type Pending = { signature: Signature; wire: Base64EncodedWireTransaction; height: number; claim?: boolean; strategy?: boolean };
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
    [quantity, setQty] = useState(1),
    [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false),
    busyRef = useRef(false);
  const owner = signer?.address;
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const [feedError, setFeedError] = useState("");
  const storage = "aevra:devnet:pending:" + owner;
  const [pending, setPending] = useState(false);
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
    setStrategy(draft => draft.map(leg => leg.position ? { ...leg, position: undefined } : leg));
    setFills(null);
    setMsg("");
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
  const [modal, setModal] = useState<"wallet" | "deposit" | "withdraw" | "sheet" | null>(
    null,
  );
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  useEffect(() => {
    setModal(null);
  }, [owner]);
  function openFunds(mode: "deposit" | "withdraw") {
    if (!owner) return;
    if (!pending && !busy) setMsg("");
    setModal(mode);
  }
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
  const tradingBalance = currentAccount ? fmt(currentAccount.cash) + " USDA" : "—";
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  const watched = screen !== "Trade" ? [] : [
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
  async function reconcile(p: Pending, submitted: () => void, firstSend = false) {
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
      submitted();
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
    if (p.strategy && owner === ownerRef.current) setStrategy([]);
  }
  async function transact(action: "buy" | "close" | "claim" | "resume" | "liquidity" | "strategy" | UsdaTransfer, position?: Pos, liquidity?: WithdrawalOrder, legs?: StrategyOrder[], claimAsset = "USDA") {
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
      setMsg(message);
      toast.loading(message, feedback());
    }
    async function confirm(p: Pending, firstSend = false) {
      signature = p.signature;
      progress(firstSend ? "Submitting transaction…" : "Checking transaction status…");
      await reconcile(p, () => progress("Submitted. Waiting for finality…"), firstSend);
      const message = p.claim ? "Faucet claim finalized." : "Transaction finalized on devnet.";
      setMsg(message);
      toast.success(message, feedback());
      await Promise.all([refresh(), history()]);
    }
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
            await confirm(p);
            return;
          }
          if (action === "resume") {
            setPending(false);
            setMsg("");
            toast.dismiss(id);
            return;
          }
          const checkTime = Math.floor(Date.now() / 1000);
          const opening = action === "buy" && row ? [row] : action === "strategy"
            ? chain?.series.filter(s => legs?.some(leg => !leg.position && leg.series === s.address)) ?? []
            : [];
          if (opening.some(s => needsQuote(s, checkTime))) {
            throw Error("Refreshing live market quote. Review the updated order.");
          }
          if (action === "buy" && (!row || !valid(row)))
            throw Error("Quote expired. Review a fresh quote.");
          let path = "/prepare";
          let body: unknown;
          if (action === "strategy") {
            if (!legs?.length) throw Error("Select a contract first.");
            if (legs.length === 1) {
              body = { wallet: signer.address, ...legs[0] };
            } else {
              path = "/strategy/prepare";
              body = { wallet: signer.address, legs };
            }
          } else if (action === "liquidity") {
            path = "/vaults/prepare";
            body = { wallet: signer.address, ...liquidity };
          } else if (action === "claim") {
            path = "/faucet/" + signer.address + "?asset=" + encodeURIComponent(claimAsset);
          } else if (typeof action === "string") {
            body = {
              wallet: signer.address,
              series: position?.series ?? row!.address,
              revision: position ? 0 : row!.revision,
              max_unit_premium: !position && row?.rfq ? row.native_ask ?? row.ask : undefined,
              quantity: position?.quantity ?? quantity,
              position: position?.address,
              minimum_net: position ? Math.floor(position.net * 0.99) : 0,
            };
          }
          progress(action === "claim" ? `Checking ${claimAsset} claim…` : "Preparing transaction…");
          const transfer = typeof action === "object" ? action : null;
          if (transfer && (transfer.mint !== chain?.mint || (transfer.source.address !== owner && transfer.destination !== owner)))
            throw Error("Trading wallet or USDA mint changed.");
          const t = transfer ? await prepareUsdaTransfer(transfer) : await fetchJSON<{ transaction: string; last_valid_height: number }>(
            api + path, { method: "POST", body: JSON.stringify(body) },
          );
          progress("Review the transaction in your wallet.");
          if (signer.address !== ownerRef.current) throw Error("Connected wallet changed.");
          const payer = transfer?.source ?? signer;
          const signed = await signPreparedTransaction(t.transaction, payer.address, payer.sign);
          if (signer.address !== ownerRef.current) throw Error("Connected wallet changed.");
          const p: Pending = { ...signed, height: t.last_valid_height, claim: action === "claim", strategy: action === "strategy" };
          localStorage.setItem(storage, JSON.stringify(p));
          setPending(true);
          await confirm(p, true);
          if (transfer && signer.address === ownerRef.current) setModal(null);
        },
      );
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setMsg(message);
      if (signature && localStorage.getItem(storage)) {
        toast.warning(message, feedback());
      } else {
        toast.error(message, feedback());
      }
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
      submit={legs => { setModal(null); void transact("strategy", undefined, undefined, legs); }} />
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
      deposit={() => openFunds("deposit")}
      blocked={busy || pending}
      buy={() => {
        setModal(null);
        void transact("buy");
      }}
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
      tradingBalance={tradingBalance}
      ticker={<MarketTicker chain={chain} />}
      screen={screen}
      navigate={(s) => {
        setModal(null);
        setQty(1);
        navigate(s);
      }}
      wallet={owner ? (
        <WalletMenu key={owner} address={owner} withdraw={() => openFunds("withdraw")} view={showWallet} disconnect={disconnect} busy={busy} />
      ) : (
        <Button variant="ghost" className="wallet-trigger"
          aria-haspopup="dialog" disabled={!walletReady} onClick={showWallet}>
          Start trading
        </Button>
      )}
      openFunds={openFunds}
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
      {pending && (
        <Button variant="outline" disabled={busy} onClick={() => transact("resume")}>
          Check pending transaction
        </Button>
      )}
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
                  ? fmt(currentAccount.cash) +
                    " USDA and " +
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
      {signer && (modal === "deposit" || modal === "withdraw") && (
        <WalletFunds tradingBalance={tradingBalance} initialMode={modal === "withdraw" ? "Withdraw" : "Deposit"} key={owner ?? "guest"} owner={signer} mint={chain?.mint}
          disabled={busy || pending} connect={showWallet} close={() => setModal(null)}
          faucet={() => { setModal(null); navigate("Faucet"); }}
          submit={order => void transact(order)} status={msg} />
      )}
    </App>
  );
}
export default import.meta.env.VITE_PRIVY_APP_ID ? PrivyDesk : StandardDesk;
