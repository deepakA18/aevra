import { createBookReader, createSnapshotReader, SnapshotError } from "./market-data";
import { startBookStream } from "./book-stream";

export function createHandler(readSnapshot: ReturnType<typeof createSnapshotReader>,
                              readBook: ReturnType<typeof createBookReader>) {
  return async (request: Request): Promise<Response> => {
    const path = new URL(request.url).pathname;
    if (path !== "/v1/markets/SOL" && path !== "/v1/markets/SOL/book") {
      return new Response(null, { status: 404 });
    }
    if (request.method !== "GET") {
      return new Response(null, { status: 405, headers: { Allow: "GET" } });
    }
    const headers = { "Cache-Control": "no-store" };
    try {
      return Response.json(path.endsWith("/book") ? await readBook() : await readSnapshot(), { headers });
    } catch (error) {
      const code = error instanceof SnapshotError ? error.code : "venue_unavailable";
      return Response.json({ error: code }, { status: 503, headers });
    }
  };
}

if (import.meta.main) {
  const apiUrl = process.env.PHOENIX_API_URL ?? "https://perp-api.phoenix.trade";
  const book = startBookStream(apiUrl);
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: Number(process.env.PHOENIX_GATEWAY_PORT ?? 8091),
    fetch: createHandler(createSnapshotReader(apiUrl), book.read),
  });
  console.info(`Phoenix market snapshots available at ${server.url}v1/markets/SOL`);
  const stop = () => {
    book.close();
    void server.stop(true);
  };
  process.once("SIGTERM", stop);
  process.once("SIGINT", stop);
}
