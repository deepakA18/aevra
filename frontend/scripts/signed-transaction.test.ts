import { describe, expect, test } from "bun:test";
import {
  AccountRole, address, appendTransactionMessageInstruction, blockhash, compileTransaction,
  createTransactionMessage, generateKeyPairSigner, getBase64EncodedWireTransaction,
  getSignatureFromTransaction, getTransactionDecoder, getTransactionEncoder,
  partiallySignTransaction, pipe, setTransactionMessageFeePayer, signatureBytes,
  setTransactionMessageLifetimeUsingBlockhash,
} from "@solana/kit";
import { signPreparedTransaction } from "../src/lib/signedTransaction";

async function fixture() {
  const [payer, position] = await Promise.all([generateKeyPairSigner(), generateKeyPairSigner()]);
  const build = (opcode: number) => compileTransaction(pipe(
    createTransactionMessage({ version: "legacy" }),
    msg => setTransactionMessageFeePayer(payer.address, msg),
    msg => setTransactionMessageLifetimeUsingBlockhash({
      blockhash: blockhash("11111111111111111111111111111111"), lastValidBlockHeight: 42n,
    }, msg),
    msg => appendTransactionMessageInstruction({
      programAddress: address("11111111111111111111111111111111"),
      accounts: [{address: position.address, role: AccountRole.WRITABLE_SIGNER}],
      data: Uint8Array.of(opcode),
    }, msg),
  ));
  const unsigned = build(6);
  const partial = await partiallySignTransaction([position.keyPair], unsigned);
  const prepared = getBase64EncodedWireTransaction(partial);
  const both = await partiallySignTransaction([payer.keyPair], partial);
  return { prepared, payer, position, unsigned, build, both };
}

const wire = (tx: ReturnType<typeof compileTransaction>) =>
  new Uint8Array(getTransactionEncoder().encode(tx));

describe("wallet signing a backend-prepared transaction", () => {
  test("preserves the position signature and returns a reusable signed wire and receipt", async () => {
    const { prepared, payer, both } = await fixture();
    const receipt = await signPreparedTransaction(prepared, payer.address, async bytes =>
      wire(await partiallySignTransaction([payer.keyPair], getTransactionDecoder().decode(bytes))));
    expect(JSON.parse(JSON.stringify(receipt))).toEqual({
      signature: getSignatureFromTransaction(both), wire: getBase64EncodedWireTransaction(both),
    });
  });
  test("rejects a changed message even with two valid signatures", async () => {
    const { prepared, payer, position, build } = await fixture();
    const other = await partiallySignTransaction([payer.keyPair, position.keyPair], build(7));
    await expect(signPreparedTransaction(prepared, payer.address, async () => wire(other)))
      .rejects.toThrow("Wallet changed");
  });
  test("rejects a missing position signature and a corrupted signature from either signer", async () => {
    const { prepared, payer, position, unsigned, both } = await fixture();
    const missing = await partiallySignTransaction([payer.keyPair], unsigned);
    await expect(signPreparedTransaction(prepared, payer.address, async () => wire(missing))).rejects.toThrow();
    for (const signer of [payer, position]) {
      const badSignature = new Uint8Array(both.signatures[signer.address]!);
      badSignature[0] ^= 1;
      const corrupt = { ...both, signatures: { ...both.signatures, [signer.address]: signatureBytes(badSignature) } };
      await expect(signPreparedTransaction(prepared, payer.address, async () => wire(corrupt)))
        .rejects.toThrow("Invalid transaction signature");
    }
  });
  test("rejects a different fee payer before prompting the wallet", async () => {
    const { prepared, position } = await fixture();
    await expect(signPreparedTransaction(prepared, position.address, async () => {
      throw Error("Unexpected wallet prompt");
    })).rejects.toThrow("different fee payer");
  });
});
