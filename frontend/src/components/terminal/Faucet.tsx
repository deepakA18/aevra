import { useEffect, useState } from "react";
import { LoadingStatus } from "@/components/ui/spinner";
import { Button } from "@/components/ui/button";
import { fetchJSON } from "../../lib/api";

export function Faucet({ owner, busy, pending, connect, claim }: {
  owner?: string; busy: boolean; pending: boolean; connect: () => void; claim: (asset: string) => Promise<void>;
}) {
  const [assets, setAssets] = useState<Record<string, { amount: number; decimals: number }> | null>(null);
  const [listError, setListError] = useState(false);
  const [claiming, setClaiming] = useState("");
  useEffect(() => {
    const ctl = new AbortController();
    let retry: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await fetchJSON<NonNullable<typeof assets>>("/api/devnet/faucet-assets", { signal: ctl.signal });
        if (!ctl.signal.aborted) { setAssets(data); setListError(false); }
      } catch {
        if (ctl.signal.aborted) return;
        setListError(true);
        retry = setTimeout(load, 6000);
      }
    }
    void load();
    return () => { ctl.abort(); clearTimeout(retry); };
  }, []);
  async function claimToken(asset: string) {
    setClaiming(asset);
    try { await claim(asset); } finally { setClaiming(""); }
  }
  return <section className="desk-faucet" aria-labelledby="faucet-heading">
    <h1 id="faucet-heading">Faucet</h1>
    <div className="faucet-grid">
      <article className="panel">
        <h2>SOL</h2>
        <p>Use devnet SOL for transaction fees and account rent.</p>
        <Button variant="outline" render={<a href="https://faucet.solana.com/" target="_blank" rel="noopener noreferrer" />}>Get devnet SOL</Button>
      </article>
      {Object.entries(assets ?? (listError ? { USDA: { amount: 1e9, decimals: 6 } } : {})).map(([asset, spec]) => {
        const amount = (spec.amount / 10 ** spec.decimals).toLocaleString("en-US");
        return <article className="panel" key={asset}>
          <h2>{asset}</h2>
          <p>Claim {amount} mock {asset} for options trading once every 24 hours per wallet.</p>
          <Button className="primary" disabled={!!owner && (busy || pending)}
            onClick={owner ? () => claimToken(asset) : connect}>
            {!owner ? "Connect wallet" : claiming === asset ? <LoadingStatus>Claiming {asset}…</LoadingStatus> : `Mint ${amount} ${asset}`}
          </Button>
        </article>;
      })}
    </div>
    {!assets && (listError ? <p role="status">Couldn’t load the full faucet list. Retrying…</p>
      : <LoadingStatus>Loading faucets…</LoadingStatus>)}
  </section>;
}
