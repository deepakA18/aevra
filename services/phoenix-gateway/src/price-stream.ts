import type { createPhoenixWsClient } from "@ellipsis-labs/rise";
import { createSnapshotReader, normalizeSnapshot, SnapshotError } from "./market-data";

export function startPriceStream(
  apiUrl: string,
  ws: ReturnType<typeof createPhoenixWsClient>,
  now = Date.now,
) {
  const rest = createSnapshotReader(apiUrl, now);
  type Snapshot = Awaited<ReturnType<typeof rest>>;
  const controller = new AbortController();
  let latest: Snapshot | undefined;
  let newest = 0;
  let pending: Promise<Snapshot> | undefined;

  function accept(value: Snapshot) {
    if (value.timestamp_ms < newest) throw new SnapshotError("stale_market_data");
    latest = value;
    newest = value.timestamp_ms;
    return value;
  }

  async function consume() {
    while (!controller.signal.aborted) {
      try {
        for await (const { symbol, stats } of ws.marketStats("SOL", controller.signal)) {
          if (Number(stats.timestamp) < newest) continue;
          accept(
            normalizeSnapshot(
              symbol,
              Number(stats.timestamp),
              stats.markPrice,
              stats.oraclePrice,
              now(),
            ),
          );
        }
      } catch (error) {
        if (!controller.signal.aborted) console.warn("SOL market stats interrupted", error);
      }
      latest = undefined;
      if (!controller.signal.aborted) await Bun.sleep(1000);
    }
  }
  void consume();

  return {
    async read() {
      const age = latest ? now() - latest.timestamp_ms : Infinity;
      if (latest && age >= 0 && age < 5_000) return latest;
      pending ??= rest()
        .then((value) => {
          if (
            latest &&
            latest.timestamp_ms > value.timestamp_ms &&
            now() >= latest.timestamp_ms &&
            now() - latest.timestamp_ms <= 60_000
          )
            return latest;
          return accept(value);
        })
        .finally(() => {
          pending = undefined;
        });
      return pending;
    },
    close() {
      controller.abort();
    },
  };
}
