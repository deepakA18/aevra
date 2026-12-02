import { PHOENIX_PROGRAM_ADDRESS } from "@ellipsis-labs/rise";
import { createSolanaRpc } from "@solana/kit";

export const DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG";
export const DEVNET_RPC = "https://api.devnet.solana.com";

export function devnetApiUrl(value: string) {
  const url = new URL(value);
  const host = url.hostname.toLowerCase().replace(/\.$/, "");
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(host);
  if (host === "perp-api.phoenix.trade" || url.username || url.password ||
      (url.protocol !== "https:" && !(loopback && url.protocol === "http:"))) {
    throw new Error("Aevra requires a Phoenix devnet indexer");
  }
  return url.href.replace(/\/$/, "");
}

export async function verifyDevnetRpc(rpc: ReturnType<typeof createSolanaRpc>) {
  if (await rpc.getGenesisHash().send() !== DEVNET_GENESIS)
    throw new Error("Aevra requires Solana devnet");
  const program = await rpc.getAccountInfo(PHOENIX_PROGRAM_ADDRESS, {
    commitment: "confirmed", encoding: "base64", dataSlice: { offset: 0, length: 0 },
  }).send();
  if (!program.value?.executable) throw new Error("Phoenix program unavailable on devnet");
}
