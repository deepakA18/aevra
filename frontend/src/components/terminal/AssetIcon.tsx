const glyphs: Record<string, string> = {
  BTC: "₿",
  ETH: "Ξ",
  HYPE: "H",
  ZEC: "ⓩ",
  GOLD: "Au",
  SILVER: "Ag",
  ANT: "A",
  SPCX: "X",
  NVDA: "N",
};
export function AssetIcon({ symbol }: { symbol: string }) {
  return (
    <span
      aria-hidden="true"
      className={"asset-icon asset-" + symbol.toLowerCase()}
    >
      {symbol === "SOL" ? (
        <span className="sol-bars">
          <i />
          <i />
          <i />
        </span>
      ) : (
        (glyphs[symbol] ?? symbol[0])
      )}
    </span>
  );
}
