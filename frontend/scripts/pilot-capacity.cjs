// Run against a Vite production build. All market data is served in process.
const { chromium } = require("playwright");
const { readFile, stat } = require("node:fs/promises");
const path = require("node:path");
const assert = require("node:assert/strict");
const manifest = require("../../programs/aevra-options/devnet.json");
const root = path.resolve(process.argv[2] || "dist");
const label = "Pool at pilot capacity (8/8 slots)";
const strike = 72_000_000;

async function check() {
  await stat(path.join(root, "index.html"));
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    for (const mobile of [false, true]) {
      const page = await browser.newPage({
        viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
      });
      page.setDefaultTimeout(8000);
      const owner = manifest.prop_pools["SOL:put"].series[0];
      const pub = Array.from(require("@solana/kit").getAddressEncoder().encode(owner));
      await page.addInitScript(({owner,pub}) => {
        const account = {address: owner, publicKey: Uint8Array.from(pub), chains: ["solana:devnet"], features: ["solana:signTransaction"]};
        const fixture = {version: "1.0.0", name: "Capacity fixture", icon: "data:image/svg+xml,<svg/>",
          accounts: [account], chains: account.chains, features: {
            "standard:connect": {version: "1.0.0", connect: async () => ({accounts:[account]})},
            "solana:signTransaction": {version: "1.0.0", supportedTransactionVersions:["legacy"],
              signTransaction: async () => { throw Error("A full pool must never prompt for a signature"); }},
          }};
        window.addEventListener("wallet-standard:app-ready", event => event.detail.register(fixture));
      }, {owner, pub});
      await page.route("**/*", async route => {
        const url = new URL(route.request().url());
        if (url.pathname.endsWith("/markets")) {
          const now = Math.floor(Date.now() / 1000);
          const series = ["call", "put"].map(side => ({
            address: manifest.prop_pools["SOL:" + side].series[0],
            symbol: "SOL", strike, spot: strike, cap: 0, inverse: side === "call",
            rfq: true, prop: true, covered: true, pool_live: 8, capacity: 0, revision: 1,
            observed: now, expiry: now + 60, mark: 1e6, daily_funding: 1e6,
            ask: 1.1e6, native_ask: 1.1e6, gross_close_price: 1e6, touched: false,
          }));
          return route.fulfill({ json: { series, strike_ladders: { SOL: [strike] },
            free: 100e6, locked: 50e6, mint: manifest.mint } });
        }
        if (url.pathname.includes("/portfolio/")) return route.fulfill({json:{wallet:owner,cash:1e9,lamports:1e9,positions:[]}});
        if (url.pathname.includes("/history/")) return route.fulfill({json:[]});
        if (url.pathname.includes("/analytics/"))
          return route.fulfill({json: { symbol: "SOL", greeks: {}, candles: [], model_vol: null }});
        if (url.hostname !== "localhost") return route.abort();
        const file = path.join(root, url.pathname === "/app/devnet" ? "index.html" : url.pathname);
        try {
          const mime = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
          return await route.fulfill({ body: await readFile(file), contentType: mime[path.extname(file)] });
        } catch {
          return route.fulfill({status: 404, body: ""});
        }
      });
      await page.goto("http://localhost/app/devnet");
      await page.getByRole("button", {name:"Start trading",exact:true}).click();
      await page.getByRole("button", {name:"Connect Capacity fixture"}).click();
      if (!mobile) await page.getByText(label, {exact:true}).first().waitFor();
      await page.getByRole("tab", {name: "Strikes",exact:true}).click();
      await page.locator(".call-wing .quote-ask").first().click();
      if (mobile) await page.getByRole("button", {name:"View ticket (1)"}).click();
      const ticket = mobile ? page.getByRole("dialog").locator(".strategy-ticket") : page.locator(".strategy-ticket");
      await ticket.getByText(label,{exact:true}).waitFor();
      assert.equal(await ticket.getByRole("button", {name:"Review order", exact:true}).isDisabled(), true);
      await page.close();
      console.log((mobile ? "Mobile" : "Desktop") + " displayed the full-pool message.");
    }
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error); process.exitCode = 1; });
