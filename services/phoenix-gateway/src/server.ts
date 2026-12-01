import { createSnapshotReader, SnapshotError } from "./market-data";

export function createHandler(readSnapshot: ReturnType<typeof createSnapshotReader>) {
  return async (request: Request): Promise<Response> => {
    if (new URL(request.url).pathname !== "/v1/markets/SOL") {
      return new Response(null, { status: 404 });
    }
    if (request.method !== "GET") {
      return new Response(null, { status: 405, headers: { Allow: "GET" } });
    }
    const headers = { "Cache-Control": "no-store" };
    try {
      return Response.json(await readSnapshot(), { headers });
    } catch (error) {
      const code = error instanceof SnapshotError ? error.code : "venue_unavailable";
      return Response.json({ error: code }, { status: 503, headers });
    }
  };
}

if (import.meta.main) {
  const readSnapshot = createSnapshotReader(
    process.env.PHOENIX_API_URL ?? "https://perp-api.phoenix.trade",
  );
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: Number(process.env.PHOENIX_GATEWAY_PORT ?? 8091),
    fetch: createHandler(readSnapshot),
  });
  console.info(`Phoenix market snapshots available at ${server.url}v1/markets/SOL`);
}
