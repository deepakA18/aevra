import { assets } from "./model";

export function AssetIcon({ symbol }: { symbol: string }) {
  if (!assets.includes(symbol)) {
    return <span className="asset-icon" aria-hidden="true">{symbol[0]}</span>;
  }
  return <img className="asset-icon" data-symbol={symbol} src={`/markets/${symbol}.svg`} alt="" />;
}
