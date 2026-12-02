import { createPhoenixWsClient, toWebSocketUrl } from "@ellipsis-labs/rise";
import { createSolanaRpc } from "@solana/kit";
import { createBookReader, createSnapshotReader, SnapshotError } from "./market-data";
import { DEVNET_GENESIS, DEVNET_RPC, devnetApiUrl, verifyDevnetRpc } from "./devnet";
import { startBookStream } from "./book-stream";
import { startPriceStream } from "./price-stream";

const MARKET_API = "https://perp-api.phoenix.trade";
const MAINNET_GENESIS = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d";
const executionBookPath = "/v1/devnet/markets/SOL/book";
const otherMarkets = new Set(["BTC", "ETH", "HYPE", "ZEC", "GOLD", "SILVER", "ANT", "SPCX", "NVDA"]);
type BookReader = ReturnType<typeof createBookReader>;

async function readDevnetBook() {
  const url = process.env.PHOENIX_DEVNET_API_URL;
  if (!url) throw new SnapshotError("devnet_market_unavailable");
  const rpc = createSolanaRpc(process.env.PHOENIX_DEVNET_RPC_URL || DEVNET_RPC);
  await verifyDevnetRpc(rpc);
  const [book, slot] = await Promise.all([
    createBookReader(devnetApiUrl(url))(), rpc.getSlot({ commitment: "confirmed" }).send(),
  ]);
  if (Math.abs(book.slot - Number(slot)) > 32) throw new SnapshotError("devnet_market_unavailable");
  return book;
}

export function createHandler(readSnapshot: ReturnType<typeof createSnapshotReader>,
                              readBook: BookReader, executionBook: BookReader = readDevnetBook,
                              otherPrice = (symbol: string) => createSnapshotReader(MARKET_API, Date.now, symbol)()) {
  return async (request: Request): Promise<Response> => {
    const path = new URL(request.url).pathname;
    const symbol = /^\/v1\/markets\/([A-Z]+)$/.exec(path)?.[1];
    const secondary = symbol && otherMarkets.has(symbol);
    if (!secondary && !["/health", "/v1/markets/SOL", "/v1/markets/SOL/book", executionBookPath].includes(path))
      return new Response(null, { status: 404 });
    if (request.method !== "GET")
      return new Response(null, { status: 405, headers: { Allow: "GET" } });
    const headers = {
      "Cache-Control": "no-store",
      "X-Solana-Genesis": path === executionBookPath ? DEVNET_GENESIS : MAINNET_GENESIS,
    };
    try {
      if (secondary) return Response.json(await otherPrice(symbol), { headers });
      if (path === executionBookPath) return Response.json(await executionBook(), { headers });
      if (path === "/health") {
        const [market, book] = await Promise.all([readSnapshot(), readBook()]);
        return Response.json({ venue: market.venue, symbol: market.symbol, timestamp_ms: market.timestamp_ms, book_slot: book.slot }, { headers });
      }
      return Response.json(path.endsWith("/book") ? await readBook() : await readSnapshot(), { headers });
    } catch (error) {
      const code = error instanceof SnapshotError ? error.code : "venue_unavailable";
      return Response.json({ error: code }, { status: 503, headers });
    }
  };
}

if (import.meta.main) {
  const ws = createPhoenixWsClient({ url: toWebSocketUrl(MARKET_API), connectMode: "lazy" });
  const book = startBookStream(MARKET_API, Date.now, ws);
  const prices = startPriceStream(MARKET_API, ws);
  const server = Bun.serve({
    hostname: process.env.PHOENIX_GATEWAY_HOST ?? "127.0.0.1",
    port: Number(process.env.PHOENIX_GATEWAY_PORT ?? 8091),
    fetch: createHandler(prices.read, book.read),
  });
  console.info(`Read-only Phoenix Perps gateway listening at ${server.url}`);
  const stop = () => {
    prices.close();
    book.close();
    void server.stop(true);
  };
  process.once("SIGTERM", stop);
  process.once("SIGINT", stop);
}
