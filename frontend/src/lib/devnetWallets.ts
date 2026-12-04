import { useEffect, useState } from "react";
import { getWallets } from "@wallet-standard/app";
import type { Wallet } from "@wallet-standard/base";
import type { StandardConnectFeature } from "@wallet-standard/features";
import type { SolanaSignTransactionFeature } from "@solana/wallet-standard-features";

export type DeskSigner = {
  address: string;
  sign: (tx: Uint8Array) => Promise<Uint8Array>;
};

export function useDevnetWallets() {
  const [wallets, setWallets] = useState<readonly Wallet[]>([]);
  useEffect(() => {
    const registry = getWallets();
    const sync = () => setWallets(registry.get().filter(w =>
      w.chains.includes("solana:devnet") && "standard:connect" in w.features &&
      "solana:signTransaction" in w.features));
    sync();
    const registered = registry.on("register", sync);
    const removed = registry.on("unregister", sync);
    return () => { registered(); removed(); };
  }, []);
  return wallets;
}

export async function connectDevnetWallet(wallet: Wallet, exclude?: string): Promise<DeskSigner> {
  const features = wallet.features as StandardConnectFeature & SolanaSignTransactionFeature;
  const { accounts } = await features["standard:connect"].connect();
  const account = accounts.find(a => a.address !== exclude && a.chains.includes("solana:devnet") &&
    a.features.includes("solana:signTransaction"));
  if (!account) throw Error(exclude ? "Choose a funding wallet different from your trading wallet." : "Select a devnet-compatible wallet account.");
  return {
    address: account.address,
    sign: async transaction => (await features["solana:signTransaction"].signTransaction({
      account, transaction, chain: "solana:devnet",
    }))[0].signedTransaction,
  };
}
