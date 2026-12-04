import { LoadingStatus } from "@/components/ui/spinner";
import { useEffect, useId, useState } from "react";
import { Check, CircleDollarSign, Copy, Eye, EyeOff } from "lucide-react";
import { Button } from "@/components/ui/button";
import { connectDevnetWallet, useDevnetWallets, type DeskSigner } from "../../lib/devnetWallets";
import { usdaBalance, walletAddress, type UsdaTransfer } from "../../lib/usdaTransfer";
import { Modal } from "./Modal";
import { WalletPicker } from "./WalletPicker";

type Mode = "Deposit" | "Withdraw";
function units(n: bigint) {
  const fraction = (n % 1000000n).toString().padStart(6, "0").replace(/0+$/, "");
  return (n / 1000000n).toString() + (fraction ? "." + fraction : "");
}

export function WalletFunds({ owner, mint, initialMode, tradingBalance, disabled, connect, close, faucet, submit, status }: {
  owner: DeskSigner | null; mint?: string; initialMode: Mode; tradingBalance: string; disabled: boolean; connect: () => void;
  close: () => void; faucet: () => void; submit: (order: UsdaTransfer) => void; status: string;
}) {
  const wallets = useDevnetWallets();
  const [mode, setMode] = useState<Mode>(initialMode);
  const [funding, setFunding] = useState<DeskSigner | null>(null);
  const [picking, setPicking] = useState(false);
  const [raw, setRaw] = useState("");
  const [recipient, setRecipient] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [showAddress, setShowAddress] = useState(false);
  const [review, setReview] = useState(false);
  const deposit = mode === "Deposit";
  const source = deposit ? funding : owner;
  const destination = deposit ? owner?.address : recipient.trim();
  const sourceKey = source?.address;
  const [balance, setBalance] = useState<{ wallet: string; mint: string; value: bigint | null }>();
  useEffect(() => {
    if (!sourceKey || !mint) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function read(wallet: string, token: string) {
      const value = await usdaBalance(wallet, token).catch(() => null);
      if (active) {
        setBalance({ wallet, mint: token, value });
        timer = setTimeout(() => void read(wallet, token), 6000);
      }
    }
    void read(sourceKey, mint);
    return () => { active = false; clearTimeout(timer); };
  }, [sourceKey, mint]);
  const current = balance && balance.wallet === sourceKey && balance.mint === mint ? balance : undefined;
  const available = current?.value;
  const [whole, fraction = ""] = raw.split(".");
  const amount = /^(?:\d+(?:\.\d{0,6})?|\.\d{1,6})$/.test(raw)
    ? BigInt((whole || "0") + fraction.padEnd(6, "0")) : 0n;
  const invalidRecipient = !!destination && (!walletAddress(destination) || destination === sourceKey);
  const problem = raw && !amount ? "Enter a positive amount with up to 6 decimal places."
    : available != null && amount > available ? "Amount exceeds your available balance."
    : invalidRecipient ? "Enter a different Solana wallet address." : "";
  const id = useId();
  const ready = !!owner && !!source && !!mint && !!destination && !disabled && !!amount && available != null && !problem;
  const balanceText = available != null ? units(available) + " USDA" : current ? "Unavailable" : sourceKey && mint ? <LoadingStatus>Loading…</LoadingStatus> : "—";
  const short = (addr: string) => addr.slice(0, 5) + "…" + addr.slice(-5);
  const toggleMode = () => {
    setMode(deposit ? "Withdraw" : "Deposit");
    setPicking(false);
    setReview(false);
    setRaw("");
    setCopyStatus("");
  };
  return <Modal title={review ? "Review withdrawal" : mode + " funds"} close={close}>
    <form className="funds-form" onSubmit={e => {
      e.preventDefault();
      if (!ready || !source || !destination || !mint) return;
      if (!deposit && !review) setReview(true);
      else submit({ mint, source, destination, amount });
    }}>
      {deposit && owner && <div className="funds-card">
        <div className="funds-line">
          <span>Connected wallet <strong>{short(owner.address)}</strong></span>
          <div className="funds-actions">
            <Button variant="ghost" size="icon" aria-label="Copy trading wallet address" onClick={async () => {
              try { await navigator.clipboard.writeText(owner.address); setCopyStatus("Copied"); }
              catch { setShowAddress(true); setCopyStatus("Select the address to copy it."); }
            }}>{copyStatus === "Copied" ? <Check /> : <Copy />}</Button>
            <Button variant="ghost" size="icon" aria-label={showAddress ? "Hide wallet details" : "Show wallet details"}
              aria-expanded={showAddress} onClick={() => setShowAddress(!showAddress)}>{showAddress ? <EyeOff /> : <Eye />}</Button>
          </div>
        </div>
        {showAddress && <div className="funds-details"><span>Receiving address</span><code>{owner.address}</code>
          {mint && <><span>Devnet USDA mint</span><code>{mint}</code></>}</div>}
        {copyStatus && <small role="status">{copyStatus}</small>}
        <div className="funds-line funds-meta"><span>Trading balance</span><strong>{tradingBalance}</strong></div>
      </div>}
      {!deposit && !review && <div className="funds-card">
        <small>Withdrawable balance</small>
        <strong className="funds-balance"><CircleDollarSign size={19} />{balanceText}</strong>
      </div>}
      {review ? <div className="funds-card funds-review">
        <small>Amount to withdraw</small><strong className="funds-balance">{units(amount)} USDA</strong>
        <small>Receiving wallet</small><code>{destination}</code>
        <div className="funds-line funds-meta"><span>Network</span><strong>Solana devnet</strong></div>
        <div className="funds-line funds-meta"><span>Network fee</span><strong>Paid in SOL by your wallet</strong></div>
      </div> : <>
        {deposit && owner && <div className="funds-source">
          <div className="funds-line"><label>Funding wallet</label>
            <Button variant="outline" size="sm" disabled={disabled} aria-expanded={picking} onClick={() => setPicking(!picking)}>
              {funding ? short(funding.address) : "Choose funding wallet"}
            </Button>
          </div>
          {picking && <WalletPicker wallets={wallets} connect={async wallet => {
            setFunding(await connectDevnetWallet(wallet, owner.address));
            setPicking(false);
          }} />}
        </div>}
        <div className={deposit ? "funds-fields" : "funds-card funds-fields"}>
          <label htmlFor={id}>Amount</label>
          <div className="funds-entry">
            <span className="funds-token"><CircleDollarSign size={16} aria-hidden="true" /> USDA</span>
            <input id={id} inputMode="decimal" autoComplete="off" maxLength={24} placeholder="0"
              value={raw} disabled={disabled} onChange={e => setRaw(e.target.value.trim())} />
            {deposit && <Button variant="secondary" size="sm" disabled={disabled || !available}
              onClick={() => available != null && setRaw(units(available))}>MAX</Button>}
          </div>
          <div className="funds-line funds-meta">
            <span>{deposit ? "Funding balance" : "Available"} <strong>{balanceText}</strong></span>
            {!deposit && <div className="funds-actions">
              {[25, 50, 75, 100].map(pct => <Button key={pct} variant="secondary" size="sm"
                disabled={disabled || !available} onClick={() => available != null && setRaw(units(available * BigInt(pct) / 100n))}>
                {pct === 100 ? "MAX" : pct + "%"}
              </Button>)}
            </div>}
          </div>
          {!deposit && <div className="funds-line funds-meta"><span>Network fee</span><span>Paid in SOL</span></div>}
        </div>
        {!deposit && <label className="funds-card funds-fields">Receiving wallet
          <input value={recipient} disabled={disabled} placeholder="Solana wallet address" autoComplete="off"
            autoCapitalize="none" spellCheck={false} onChange={e => setRecipient(e.target.value)} />
        </label>}
      </>}
      {problem && <p className="note" role="alert">{problem}</p>}
      {owner && !mint && <p className="note">Waiting for USDA mint data.</p>}
      {owner ? <Button type="submit" className="primary" disabled={!ready}>
        {deposit ? "Submit deposit" : review ? "Confirm withdrawal" : "Continue to review"}
      </Button> : <Button className="primary" onClick={connect}>Connect wallet</Button>}
      <div className="funds-links">
        {review ? <Button variant="ghost" size="sm" disabled={disabled} onClick={() => setReview(false)}>Edit withdrawal</Button> :
          <Button variant="ghost" size="sm" disabled={disabled} onClick={toggleMode}>{deposit ? "Withdraw funds" : "Deposit funds"}</Button>}
        {deposit && <Button variant="ghost" size="sm" onClick={faucet}>Open faucet</Button>}
      </div>
    </form>
    {status && <p className="note" role="status">{status}</p>}
  </Modal>;
}
