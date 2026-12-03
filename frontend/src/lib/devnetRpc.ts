import { createSolanaRpc, devnet } from "@solana/kit";

export const devnetRpc = createSolanaRpc(
  devnet(import.meta.env.VITE_DEVNET_RPC || "https://api.devnet.solana.com"),
);
