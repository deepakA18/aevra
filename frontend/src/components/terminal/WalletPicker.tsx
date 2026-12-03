import { useRef, useState } from "react";
import type { Wallet } from "@wallet-standard/base";
import { Wallet as WalletIcon } from "lucide-react";
import { Button } from "@/components/ui/button";

const downloads = [
  { name: "Phantom", icon: "/wallets/phantom.svg", url: "https://phantom.com/download" },
  { name: "Solflare", icon: "/wallets/solflare.svg", url: "https://www.solflare.com/download/" },
  { name: "Backpack", icon: "/wallets/backpack.png", url: "https://backpack.app/download" },
];

type Props = {
  wallets: readonly Wallet[];
  connect: (wallet: Wallet) => Promise<void>;
} | { login: () => void };

export function WalletPicker(props: Props) {
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState("");
  const connecting = useRef(false);
  const wallets = "wallets" in props ? props.wallets : [];
  const available = downloads.filter(item => !wallets.some(w => w.name.toLowerCase() === item.name.toLowerCase()));

  async function choose(wallet: Wallet) {
    if (connecting.current || !("connect" in props)) return;
    connecting.current = true;
    setPending(wallet.name);
    setError("");
    try {
      await props.connect(wallet);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Wallet connection failed. Try again.");
    } finally {
      connecting.current = false;
      setPending(null);
    }
  }

  return (
    <div className="wallet-picker">
      {"login" in props && (
        <Button variant="ghost" className="wallet-choice" onClick={props.login}>
          <span className="wallet-symbol"><WalletIcon size={19} /></span>
          Solana wallet <span className="wallet-action">Continue</span>
        </Button>
      )}
      {wallets.map(wallet => (
        <Button key={wallet.name} variant="ghost" className="wallet-choice"
          aria-label={`Connect ${wallet.name}`} disabled={pending !== null}
          onClick={() => void choose(wallet)}>
          <img className="wallet-symbol" src={wallet.icon} alt="" />
          <span className="wallet-name">{wallet.name}</span>
          <span className="wallet-action detected">
            {pending === wallet.name ? "Connecting…" : "Detected"}
          </span>
        </Button>
      ))}
      {error && <p className="wallet-error" role="alert">{error}</p>}
      {available.length > 0 && (
        <>
          <p className="wallet-list-label">
            {wallets.length || "login" in props ? "Get a wallet" : "Install a wallet to connect"}
          </p>
          {available.map(item => (
            <a key={item.name} className="wallet-choice" href={item.url} target="_blank"
              rel="noopener noreferrer" aria-label={`Install ${item.name} (opens in a new tab)`}>
              <img className="wallet-symbol" src={item.icon} alt="" />
              <span className="wallet-name">{item.name}</span>
              <span className="wallet-action">Install</span>
            </a>
          ))}
        </>
      )}
    </div>
  );
}
