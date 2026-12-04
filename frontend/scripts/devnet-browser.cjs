// Run with a dedicated funded devnet test key and a local frontend. The key stays in Node.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const {
  createKeyPairSignerFromBytes, getAddressEncoder, getBase64Encoder,
  getBase64EncodedWireTransaction, getCompiledTransactionMessageDecoder,
  getTransactionDecoder, signTransaction,
} = require("@solana/kit");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const manifest = require("../../programs/aevra-options/devnet.json");
const url = new URL(process.argv[2] || "http://127.0.0.1:3182/app/devnet");
assert.equal(url.hostname, "127.0.0.1");
const keyPath = path.resolve(
  __dirname,
  "../../.keys/phoenix-maker/browser-buyer.json",
);
(async () => {
  const key = await createKeyPairSignerFromBytes(Uint8Array.from(JSON.parse(readFileSync(keyPath, "utf8"))));
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(75000);
    page.on("pageerror", (e) => console.error("Browser error", e.message));
    await page.exposeBinding("signTestTrade", async ({ frame }, wire) => {
      assert.equal(new URL(frame.url()).origin, url.origin);
      const tx = getTransactionDecoder().decode(getBase64Encoder().encode(wire));
      const message = getCompiledTransactionMessageDecoder().decode(tx.messageBytes);
      assert.equal(message.version, "legacy");
      const accounts = message.staticAccounts;
      assert.equal(accounts[0], key.address);
      const ix = message.instructions.at(-1);
      assert.equal(accounts[ix.programAddressIndex], manifest.program);
      const vault = accounts[ix.accountIndices[0]];
      const series = accounts[ix.accountIndices[1]];
      const coveredPut = manifest.covered?.put;
      if (vault === manifest.vault) assert(manifest.series.includes(series));
      else {
        assert.equal(vault, coveredPut?.vault);
        assert(coveredPut.series.includes(series));
      }
      assert.equal(accounts[ix.accountIndices[5]], manifest.mint);
      assert.equal(accounts[ix.accountIndices[3]], key.address);
      assert([6, 7].includes(ix.data[0]));
      return getBase64EncodedWireTransaction(await signTransaction([key.keyPair], tx));
    });
    await page.addInitScript(
      ({ address, bytes }) => {
        const account = {
          address,
          publicKey: new Uint8Array(bytes),
          chains: ["solana:devnet"],
          features: ["solana:signTransaction"],
        };
        const wallet = {
          version: "1.0.0",
          name: "Devnet acceptance",
          icon: "data:image/svg+xml,<svg/>",
          chains: account.chains,
          accounts: [account],
          features: {
            "standard:connect": {
              version: "1.0.0",
              connect: async () => ({ accounts: [account] }),
            },
            "solana:signTransaction": {
              version: "1.0.0",
              supportedTransactionVersions: ["legacy"],
              signTransaction: async ({ transaction }) => {
                const wire = await window.signTestTrade(
                  btoa(String.fromCharCode(...transaction)),
                );
                return [
                  {
                    signedTransaction: Uint8Array.from(atob(wire), (x) =>
                      x.charCodeAt(0),
                    ),
                  },
                ];
              },
            },
          },
        };
        window.addEventListener("wallet-standard:app-ready", (e) =>
          e.detail.register(wallet),
        );
      },
      {
        address: key.address,
        bytes: [...getAddressEncoder().encode(key.address)],
      },
    );
    await page.goto(url.href);
    async function connect() {
      await page.getByRole("button", { name: "Start trading", exact: true }).click();
      await page
        .getByRole("button", { name: "Connect Devnet acceptance" })
        .click();
      await page.getByRole("dialog").waitFor({ state: "hidden" });
    }
    const nav = (name) =>
      page
        .getByRole("navigation", { name: "Workspace" })
        .getByRole("link", { name, exact: true })
        .click();
    await connect();
    await nav("Portfolio");

    let dropped = false;
    let limited = false;
    if (process.env.CHECK_LOST_REPLY === "1") {
      await page.route("https://api.devnet.solana.com/**", async (route) => {
        if (dropped && !limited && route.request().postDataJSON()?.method === "getSignatureStatuses") {
          limited = true;
          await route.fulfill({ status: 429, body: "" });
          return;
        }
        if (
          !dropped &&
          route.request().postDataJSON()?.method === "sendTransaction"
        ) {
          const result = await route.fetch();
          const body = await result.json();
          if (!body.result)
            console.error(
              "RPC submission",
              result.status(),
              JSON.stringify(body.error).slice(0, 1200),
            );
          if (body.result) {
            dropped = true;
            await route.abort("failed");
            return;
          }
          await route.fulfill({ response: result });
          return;
        }
        await route.continue();
      });
    }
    const close = page
      .getByRole("button", { name: "Close", exact: true })
      .first();
    await page.waitForFunction(
      () =>
        document.body.innerText.includes("No open positions.") ||
        document.querySelector(".scroll-table tbody tr"),
    );
    if (!(await close.count())) {
      await nav("Trade");
      await page.getByRole("button", { name: "Buy put", exact: true }).click();
      await page
        .getByRole("button", { name: "Review order", exact: true })
        .click();
      const rateLimit = process.env.CHECK_LOST_REPLY === "1" ? page.waitForResponse(response =>
        response.status() === 429 && response.request().postDataJSON()?.method === "getSignatureStatuses") : null;
      await page.getByRole("button", { name: "Confirm order", exact: true }).click();
      if (rateLimit) {
        await rateLimit;
        assert(dropped && limited);
        await page.reload();
        await connect();
      }
      await page
        .getByText("Finalized on devnet.", { exact: false })
        .first()
        .waitFor();
      console.log(
        "Open",
        await page
          .getByRole("link", { name: "View transaction" })
          .getAttribute("href"),
      );
    }
    await page.reload();
    await connect();
    if (!manifest.covered) await page.waitForFunction(
      async () => {
        const response = await fetch("/api/devnet/risk");
        if (!response.ok) return false;
        const markets = await response.json();
        return markets.some((market) => market.symbol === "SOL" && market.maker_delta > 0);
      },
      null,
      { timeout: 60000, polling: 2000 },
    );
    await nav("Portfolio");
    await close.click();
    await page.getByRole("button", { name: /^Close for at least/ }).click();
    await page
      .getByText("Finalized on devnet.", { exact: false })
      .first()
      .waitFor();
    console.log(
      "Close",
      await page
        .getByRole("link", { name: "View transaction" })
        .getAttribute("href"),
    );
    await page.reload();
    await connect();
    await page
      .getByText("No open positions.", { exact: false })
      .first()
      .waitFor();
    await page.getByRole("link", { name: "Receipt" }).first().waitFor();
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
