import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiResponseError, fetchJSON } from "../../lib/api";

type Status = { enabled: boolean; next_claim_at: number; now: number };

export function Faucet({ owner, busy, pending, connect, claim }: {
  owner?: string; busy: boolean; pending: boolean; connect: () => void; claim: () => void;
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
        const next = await fetchJSON<Status>("/api/devnet/faucet/" + owner, { signal: ctl.signal });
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
  }, [owner, busy, pending]);
  const cooling = status && status.next_claim_at > status.now;
  return <section className="desk-faucet" aria-labelledby="faucet-heading">
    <h1 id="faucet-heading">Faucet</h1>
    <article className="panel">
      <h2>SOL</h2>
      <p>Use devnet SOL for transaction fees and account rent.</p>
      <Button variant="outline" render={<a href="https://faucet.solana.com/" target="_blank" rel="noopener noreferrer" />}>Get devnet SOL</Button>
    </article>
    <article className="panel">
      <h2>USDA</h2>
      <p>Claim 1,000 mock USDA for options trading once every 24 hours per wallet.</p>
      <Button className="primary" onClick={owner ? claim : connect}
        disabled={!!owner && (busy || pending || !status?.enabled || !!cooling)}>
        {!owner ? "Connect wallet" : busy || pending ? "Transaction pending" : cooling ? "Already claimed" : "Mint 1,000 USDA"}
      </Button>
      <div role="status">{cooling ? "Next claim " + new Date(status.next_claim_at * 1000).toLocaleString()
        : owner && error ? error
        : owner && status && !status.enabled ? "USDA minting is disabled."
        : owner && !status ? "Checking claim availability…" : null}</div>
    </article>
  </section>;
}
