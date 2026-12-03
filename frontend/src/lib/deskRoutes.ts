const appHost = "app.aevra.fun";
export const isTradingHost = window.location.hostname === appHost;
export const launchDeskUrl = window.location.hostname === "aevra.fun"
  ? `https://${appHost}/`
  : "/app/devnet";

export const screens = ["Trade", "Portfolio", "Vaults", "Faucet"] as const;
export type Screen = (typeof screens)[number];

export function deskPath(screen: Screen) {
  const base = isTradingHost ? "" : "/app/devnet";
  return screen === "Trade" ? base || "/" : `${base}/${screen.toLowerCase()}`;
}
