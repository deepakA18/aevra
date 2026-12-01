import { createPhoenixWsClient, toWebSocketUrl } from "@ellipsis-labs/rise";
import { createBookReader, SnapshotError, validateBook } from "./market-data";

type Book = ReturnType<typeof validateBook>;
const maxStreamAgeMs = 5_000;

export function startBookStream(apiUrl: string, now = Date.now) {
  const ws = createPhoenixWsClient({ url: toWebSocketUrl(apiUrl), connectMode: "lazy" });
  const snapshot = createBookReader(apiUrl);
  const controller = new AbortController();
  let latest: { book: Book; timestamp: number } | undefined;
  let highestSlot = 0;
  let lastIndex = -1;
  let pendingRest: Promise<Book> | undefined;

  async function consume() {
    while (!controller.signal.aborted) {
      try {
        for await (const update of ws.l2Book("SOL", controller.signal)) {
          const slot = Number(update.slot);
          const index = update.slotIndex ?? 0;
          if (slot < highestSlot || (slot === highestSlot && index < lastIndex)) continue;
          const age = now() - update.ts;
          if (!Number.isSafeInteger(update.ts) || age < 0 || age > maxStreamAgeMs) {
            latest = undefined;
            continue;
          }
          const book = validateBook({ symbol: update.market, slot, bids: update.bids, asks: update.asks });
          highestSlot = slot;
          lastIndex = index;
          latest = { book, timestamp: update.ts };
        }
      } catch (error) {
        if (!controller.signal.aborted) console.warn("SOL book subscription interrupted", error);
      }
      latest = undefined;
      if (!controller.signal.aborted) await Bun.sleep(1_000);
    }
  }
  void consume();

  function fresh() {
    if (!latest) return;
    const age = now() - latest.timestamp;
    if (age >= 0 && age <= maxStreamAgeMs) return latest.book;
  }

  async function recover() {
    const book = await snapshot();
    // A newer stream frame may arrive during the REST round trip.
    const live = fresh();
    if (live && live.slot >= book.slot) return live;
    if (book.slot < highestSlot) throw new SnapshotError("stale_market_data");
    if (book.slot > highestSlot) {
      highestSlot = book.slot;
      lastIndex = -1;
      latest = undefined;
    }
    return book;
  }

  return {
    async read(): Promise<Book> {
      const live = fresh();
      if (live) return live;
      pendingRest ??= recover().finally(() => { pendingRest = undefined; });
      return pendingRest;
    },
    close() {
      controller.abort();
      ws.close();
    },
  };
}
