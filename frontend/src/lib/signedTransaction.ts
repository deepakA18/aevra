import {
  address, assertIsFullySignedTransaction, bytesEqual, getBase64EncodedWireTransaction,
  getBase64Encoder, getPublicKeyFromAddress, getSignatureFromTransaction,
  getTransactionDecoder, verifySignature,
} from "@solana/kit";

export async function signPreparedTransaction(
  preparedBase64: string,
  payer: string,
  sign: (wire: Uint8Array) => Promise<Uint8Array>,
) {
  const bytes = getBase64Encoder().encode(preparedBase64);
  const decoder = getTransactionDecoder();
  const prepared = decoder.decode(bytes);
  // Kit decodes signatures in message order, with the fee payer first.
  if (Object.keys(prepared.signatures)[0] !== payer)
    throw Error("Prepared transaction requires a different fee payer.");

  const signed = decoder.decode(await sign(new Uint8Array(bytes)));
  if (!bytesEqual(signed.messageBytes, prepared.messageBytes))
    throw Error("Wallet changed the prepared transaction.");

  assertIsFullySignedTransaction(signed);
  for (const [signer, signature] of Object.entries(signed.signatures)) {
    const key = await getPublicKeyFromAddress(address(signer));
    if (!signature || !(await verifySignature(key, signature, signed.messageBytes)))
      throw Error("Invalid transaction signature.");
  }
  return {
    signature: getSignatureFromTransaction(signed),
    wire: getBase64EncodedWireTransaction(signed),
  };
}
