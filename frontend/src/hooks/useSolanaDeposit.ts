import { useState, useCallback } from 'react';
import {
  address, appendTransactionMessageInstruction, compileTransaction, createNoopSigner,
  createSolanaRpc, createTransactionMessage, getBase58Decoder, getBase64Encoder,
  getTransactionDecoder, getTransactionEncoder, pipe, setTransactionMessageFeePayer,
  setTransactionMessageLifetimeUsingBlockhash, signature as parseSignature,
  type ReadonlyUint8Array,
} from '@solana/kit';
import { getTransferSolInstruction } from '@solana-program/system';
import { getWallets } from '@wallet-standard/app';
import type { StandardConnectFeature } from '@wallet-standard/features';
import type { SolanaSignAndSendTransactionFeature } from '@solana/wallet-standard-features';
import { fetchJSON, resolveAbsoluteUrl } from '../lib/api';

const rpc = createSolanaRpc(resolveAbsoluteUrl('/api/rpc'));
const chain = 'solana:devnet';

async function sendWithPhantom(payer: string, bytes: ReadonlyUint8Array) {
  const transaction = getTransactionDecoder().decode(bytes);
  if (Object.keys(transaction.signatures)[0] !== payer)
    throw Error('Transaction requires a different fee payer.');

  const wallet = getWallets().get().find(wallet => wallet.name === 'Phantom' &&
    wallet.chains.includes(chain) && 'standard:connect' in wallet.features &&
    'solana:signAndSendTransaction' in wallet.features);
  if (!wallet) throw Error('Connect Phantom with devnet enabled.');
  const features = wallet.features as StandardConnectFeature & SolanaSignAndSendTransactionFeature;
  const match = (accounts: typeof wallet.accounts) => accounts.find(account =>
    account.address === payer && account.chains.includes(chain) &&
    account.features.includes('solana:signAndSendTransaction'));
  const account = match(wallet.accounts) ?? match((await features['standard:connect'].connect()).accounts);
  if (!account) throw Error('Select the funding wallet in Phantom.');
  const [result] = await features['solana:signAndSendTransaction'].signAndSendTransaction({
    account, chain, transaction: new Uint8Array(bytes),
  });
  return parseSignature(getBase58Decoder().decode(result.signature));
}

interface PrepareResponse {
  user: string;
  amount: number;
  mint: string;
  tx_base64: string;
}

interface VerifyResponse {
  user: string;
  deposited: number;
  mint: string;
  tx_signature: string;
  cashBalance: number;
  equity: number;
  already_processed?: boolean;
}

interface WithdrawResponse {
  user: string;
  withdrawn: number;
  destination: string;
  mint: string;
  tx_signature: string;
  cashBalance: number;
  equity: number;
  withdrawable: number;
}

export interface DepositResult {
  deposited: number;
  cashBalance: number;
  equity: number;
  txSignature: string;
}

export interface WithdrawResult {
  withdrawn: number;
  cashBalance: number;
  equity: number;
  withdrawable: number;
  txSignature: string;
}

export type TxStatus =
  | 'idle'
  | 'preparing'      // building unsigned tx
  | 'awaiting_wallet' // Phantom popup open
  | 'confirming'     // tx sent, waiting for on-chain confirm
  | 'verifying'      // calling backend verify
  | 'success'
  | 'error';

export function useSolanaDeposit() {
  const [status, setStatus] = useState<TxStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const [lastTx, setLastTx] = useState<string | null>(null);

  const deposit = useCallback(async (
    user: string,
    amount: number,
    mint: string,
    /** The Phantom/master wallet address that holds USDP and will sign the tx */
    walletAddress: string,
    decimals = 6,
  ): Promise<DepositResult> => {
    setError(null);
    setLastTx(null);

    try {
      // Step 1: Ask backend to build the unsigned SPL transfer tx
      setStatus('preparing');
      const prepared = await fetchJSON<PrepareResponse>('/api/collateral/deposit/prepare', {
        method: 'POST',
        body: JSON.stringify({ user, wallet_address: walletAddress, amount, mint, decimals }),
      });

      setStatus('awaiting_wallet');
      const signature = await sendWithPhantom(walletAddress, getBase64Encoder().encode(prepared.tx_base64));
      setLastTx(signature);

      // Step 3: Wait briefly for on-chain confirmation then verify with backend
      setStatus('confirming');
      await new Promise(r => setTimeout(r, 3000)); // wait ~3s for confirmation

      // Step 4: Backend verifies on-chain and credits DB
      setStatus('verifying');
      const verified = await fetchJSON<VerifyResponse>('/api/collateral/deposit/verify', {
        method: 'POST',
        body: JSON.stringify({ user, tx_signature: signature }),
      });

      setStatus('success');
      return {
        deposited: verified.deposited,
        cashBalance: verified.cashBalance,
        equity: verified.equity,
        txSignature: verified.tx_signature,
      };
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatus('error');
      throw e;
    }
  }, []);

  const withdraw = useCallback(async (
    user: string,
    amount: number,
    destinationWallet: string,
    mint: string,
    decimals = 6,
  ): Promise<WithdrawResult> => {
    setError(null);
    setLastTx(null);

    try {
      setStatus('preparing');
      const result = await fetchJSON<WithdrawResponse>('/api/collateral/withdraw', {
        method: 'POST',
        body: JSON.stringify({
          user,
          amount,
          destination_wallet: destinationWallet,
          mint,
          decimals,
        }),
      });
      setLastTx(result.tx_signature);
      setStatus('success');
      return {
        withdrawn: result.withdrawn,
        cashBalance: result.cashBalance,
        equity: result.equity,
        withdrawable: result.withdrawable,
        txSignature: result.tx_signature,
      };
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatus('error');
      throw e;
    }
  }, []);

  const sendSol = useCallback(async (
    fromWallet: string,
    toWallet: string,
    solAmount: number,
  ): Promise<string> => {
    setError(null);
    setLastTx(null);

    try {
      setStatus('preparing');
      const payer = address(fromWallet);
      const amount = Math.round(solAmount * 1_000_000_000);
      if (!Number.isSafeInteger(amount) || amount < 1) throw Error('Enter a valid SOL amount.');
      const { value: lifetime } = await rpc.getLatestBlockhash({ commitment: 'confirmed' }).send();
      const transfer = getTransferSolInstruction({
        source: createNoopSigner(payer), destination: address(toWallet), amount: BigInt(amount),
      });
      const message = pipe(
        createTransactionMessage({ version: 'legacy' }),
        msg => setTransactionMessageFeePayer(payer, msg),
        msg => setTransactionMessageLifetimeUsingBlockhash(lifetime, msg),
        msg => appendTransactionMessageInstruction(transfer, msg),
      );
      setStatus('awaiting_wallet');
      const signature = await sendWithPhantom(payer, getTransactionEncoder().encode(compileTransaction(message)));
      setLastTx(signature);

      setStatus('confirming');

      // The RPC proxy supports HTTP polling.
      const POLL_INTERVAL_MS = 1_500;
      const MAX_POLLS = 40;

      for (let i = 0; i < MAX_POLLS; i++) {
        await new Promise(r => setTimeout(r, POLL_INTERVAL_MS));

        const { value: statuses } = await rpc.getSignatureStatuses([signature]).send();
        const sigStatus = statuses?.[0];

        if (sigStatus) {
          if (sigStatus.err) {
            throw new Error(
              `Transaction failed on-chain: ${JSON.stringify(sigStatus.err, (_, v) => typeof v === 'bigint' ? v.toString() : v)}. ` +
              `Check signature ${signature} on Solana Explorer.`
            );
          }
          if (sigStatus.confirmationStatus === 'confirmed' || sigStatus.confirmationStatus === 'finalized') {
            setStatus('success');
            return signature;
          }
        }

        const currentBlockHeight = await rpc.getBlockHeight({ commitment: 'confirmed' }).send();
        if (currentBlockHeight > lifetime.lastValidBlockHeight) {
          throw new Error(
            'Transaction was not confirmed and the blockhash has expired. ' +
            `Check signature ${signature} on Solana Explorer.`
          );
        }
      }

      throw new Error(
        'Transaction was sent but could not be confirmed. ' +
        `Check signature ${signature} on Solana Explorer.`
      );
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatus('error');
      throw e;
    }
  }, []);

  const reset = useCallback(() => {
    setStatus('idle');
    setError(null);
    setLastTx(null);
  }, []);

  const statusLabel: Record<TxStatus, string> = {
    idle: '',
    preparing: 'Preparing transaction…',
    awaiting_wallet: 'Approve in Phantom…',
    confirming: 'Confirming on-chain…',
    verifying: 'Verifying deposit…',
    success: 'Done',
    error: 'Failed',
  };

  return {
    deposit,
    withdraw,
    sendSol,
    reset,
    status,
    statusLabel: statusLabel[status],
    loading: status !== 'idle' && status !== 'success' && status !== 'error',
    error,
    lastTx,
  };
}
