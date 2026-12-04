import {
  address, appendTransactionMessageInstructions, compileTransaction, createNoopSigner,
  createTransactionMessage, getBase64EncodedWireTransaction, isAddress, isOffCurveAddress, pipe,
  setTransactionMessageFeePayer, setTransactionMessageLifetimeUsingBlockhash,
} from "@solana/kit";
import {
  TOKEN_PROGRAM_ADDRESS, fetchMaybeToken, findAssociatedTokenPda,
  getCreateAssociatedTokenIdempotentInstruction, getTransferCheckedInstruction,
} from "@solana-program/token";
import { SYSTEM_PROGRAM_ADDRESS } from "@solana-program/system";
import { devnetRpc as rpc } from "./devnetRpc";
import type { DeskSigner } from "./devnetWallets";

export type UsdaTransfer = { source: DeskSigner; destination: string; mint: string; amount: bigint };
export const walletAddress = (value: string) => isAddress(value) && !isOffCurveAddress(value);

function tokenAccount(wallet: string, mint: string) {
  return findAssociatedTokenPda({ owner: address(wallet), mint: address(mint), tokenProgram: TOKEN_PROGRAM_ADDRESS });
}

export async function usdaBalance(wallet: string, mint: string) {
  const [ata] = await tokenAccount(wallet, mint);
  const account = await fetchMaybeToken(rpc, ata, { commitment: "confirmed" });
  if (!account.exists) return 0n;
  if (account.programAddress !== TOKEN_PROGRAM_ADDRESS || account.data.owner !== wallet || account.data.mint !== mint)
    throw Error("Invalid USDA account.");
  return account.data.amount;
}

export async function prepareUsdaTransfer(order: UsdaTransfer) {
  const { source, destination, amount } = order;
  if (!walletAddress(destination) || destination === source.address || amount <= 0n || amount > 0xffffffffffffffffn)
    throw Error("Check the amount and receiving wallet.");
  const payer = createNoopSigner(address(source.address));
  const owner = address(destination), mint = address(order.mint);
  const [[from], [to], recipient] = await Promise.all([
    tokenAccount(source.address, mint), tokenAccount(destination, mint),
    rpc.getAccountInfo(owner, { encoding: "base64", dataSlice: { offset: 0, length: 0 }, commitment: "confirmed" }).send(),
  ]);
  if (recipient.value && (recipient.value.owner !== SYSTEM_PROGRAM_ADDRESS || recipient.value.executable))
    throw Error("Enter a wallet address for the recipient.");
  const { value: lifetime } = await rpc.getLatestBlockhash({ commitment: "confirmed" }).send();
  const message = pipe(createTransactionMessage({ version: "legacy" }),
    m => setTransactionMessageFeePayer(payer.address, m),
    m => setTransactionMessageLifetimeUsingBlockhash(lifetime, m),
    m => appendTransactionMessageInstructions([
      getCreateAssociatedTokenIdempotentInstruction({ payer, ata: to, owner, mint }),
      getTransferCheckedInstruction({ source: from, destination: to, authority: payer, mint, amount, decimals: 6 }),
    ], m));
  const transaction = getBase64EncodedWireTransaction(compileTransaction(message));
  const simulation = await rpc.simulateTransaction(transaction, { encoding: "base64", sigVerify: false, commitment: "confirmed" }).send();
  if (simulation.value.err) throw Error("Transfer simulation failed. Check the sending wallet’s USDA and devnet SOL for fees and account rent.");
  return { transaction, last_valid_height: Number(lifetime.lastValidBlockHeight) };
}
