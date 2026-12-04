import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiResponseError, fetchJSON } from "../../lib/api";

type Status = { enabled: boolean; next_claim_at: number; now: number };

export function Faucet({ owner, busy, pending, connect, claim }: {
  owner?: string; busy: boolean; pending: boolean; connect: () => void; claim: (asset: string) => void;
}) {
  const [assets, setAssets] = useState<Record<string,{ amount:number; decimals:number }>>({ USDA:{amount:1e9,decimals:6} });
  useEffect(() => {
    const ctl = new AbortController();
    fetchJSON<typeof assets>("/api/devnet/faucet-assets", {signal:ctl.signal}).then(data => {
      if (!ctl.signal.aborted) setAssets(data);
    }).catch(() => {});
    return () => ctl.abort();
  }, []);
  return <section className="desk-faucet" aria-labelledby="faucet-heading">
    <h1 id="faucet-heading">Faucet</h1>
    <article className="panel">
      <h2>SOL</h2>
      <p>Use devnet SOL for transaction fees and account rent.</p>
      <Button variant="outline" render={<a href="https://faucet.solana.com/" target="_blank" rel="noopener noreferrer" />}>Get devnet SOL</Button>
    </article>
    {Object.entries(assets).map(([asset, spec]) => <FaucetCard key={asset} {...{asset, owner, busy, pending, connect, claim}} amount={spec.amount / 10 ** spec.decimals} />)}
  </section>;
}

function FaucetCard({asset, owner, busy, pending, connect, claim, amount}: {
  asset:string; owner?:string; busy:boolean; pending:boolean; connect:()=>void; claim:(asset:string)=>void; amount:number;
}) {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!owner) return;
    const ctl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      let delay = 30_000;
      try {
        const next = await fetchJSON<Status>("/api/devnet/faucet/" + owner + "?asset=" + encodeURIComponent(asset), { signal: ctl.signal });
        if (ctl.signal.aborted) return;
        setStatus(next);
        setError("");
        if (next.next_claim_at > next.now) delay = Math.min(delay, (next.next_claim_at - next.now) * 1000);
      } catch (cause) {
        if (ctl.signal.aborted) return;
        setStatus(null);
        setError(cause instanceof ApiResponseError && cause.status === 404
          ? "This API version is missing the faucet route."
          : "Couldn’t check faucet status. Retrying…");
        delay = 6000;
      }
      timer = setTimeout(load, delay);
    }
    void load();
    return () => { ctl.abort(); clearTimeout(timer); };
  }, [owner, busy, pending, asset]);
  const cooling = status && status.next_claim_at > status.now;
  return <article className="panel">
      <h2>{asset}</h2>
      <p>Claim {amount.toLocaleString("en-US")} mock {asset} for options trading once every 24 hours per wallet.</p>
      <Button className="primary" onClick={owner ? () => claim(asset) : connect}
        disabled={!!owner && (busy || pending || !status?.enabled || !!cooling)}>
        {!owner ? "Connect wallet" : busy || pending ? "Transaction pending" : cooling ? "Claim limit reached" : `Mint ${amount.toLocaleString("en-US")} ${asset}`}
      </Button>
      <div role="status">{cooling ? "Next claim " + new Date(status.next_claim_at * 1000).toLocaleString()
        : owner && error ? error
        : owner && status && !status.enabled ? asset + " minting is disabled."
        : owner && !status ? "Checking claim availability…" : null}</div>
    </article>;
}
