import { useEffect, useRef, useState } from "react";
import { Clock3, Infinity as InfinityIcon, Layers2, Minus, Moon, Plus, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useThemeStore } from "./ThemeContext";
import { launchDeskUrl } from "./lib/deskRoutes";
import { marketDirectory } from "./lib/marketDirectory";
import { AssetIcon } from "./components/terminal/AssetIcon";
import "./LandingPage.css";

const categories = ["Crypto", "Commodities", "Equities"];
const tradeExamples = [
  { name: "Buy a call", heading: "Back a rise in SOL.", legs: "1 call", intrinsic: (spot: number) => Math.max(spot - 100, 0) },
  { name: "Buy a put", heading: "Hedge a drop in SOL.", legs: "1 put", intrinsic: (spot: number) => Math.max(100 - spot, 0) },
  { name: "Combine both", heading: "Trade a move either way.", legs: "1 call + 1 put", intrinsic: (spot: number) => Math.abs(spot - 100) },
];
const questions = [
  ["What happens without an expiry date?", "You can keep a position open without rolling it into a new contract. Funding affects your close proceeds, and capped contracts can settle when their barrier is reached."],
  ["How do calls and puts settle?", "Covered calls pay out in the underlying asset, such as wSOL or test BTC. Puts and capped calls pay out in USDA. The order ticket shows the settlement token for each contract."],
  ["Can I trade a strategy?", "Select asks to buy contracts and bids to close positions you hold. Each selection goes into one ticket for review before you sign."],
  ["How do I try the desk?", "Open the app and connect a Solana wallet. Use the faucet to get test tokens for trading."],
];
const contractTerms = [
  ["Strike selection", "Choose a listed strike", "Choose a listed strike", "Choose a listed strike"],
  ["Expiry", "Choose an expiry up to 400 days out", "Daily, weekly or monthly expiries", "No scheduled expiry"],
  ["Keeping the hedge past Friday’s expiry", "Open a later-dated option", "Open a later-dated option", "Keep the same strike open while funding accrues"],
  ["Option funding", "No periodic funding", "No periodic funding", "Accrues while the position is open"],
  ["Settlement", "At expiry", "At expiry", "On redemption or at a capped contract’s barrier"],
  ["Payout currency", "USDC", "USDC", "Underlying token for covered calls, USDA for puts and capped calls"],
];

function ExpiryTimeline() {
  const figure = useRef<HTMLElement>(null);
  const [revealed, setRevealed] = useState(false);

  useEffect(() => {
    if (!figure.current || !("IntersectionObserver" in window)) {
      setRevealed(true);
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setRevealed(true);
        observer.disconnect();
      }
    }, { threshold: 0.5 });
    observer.observe(figure.current);
    return () => observer.disconnect();
  }, []);

  return (
    <figure ref={figure} className="home-timeline" data-revealed={revealed}>
      <figcaption><strong>SOL $65 put</strong><span>Illustrative</span></figcaption>
      <div className="expiry-plot" aria-hidden="true">
        <span className="expiry-strike">$65 strike</span>
        <svg width="100%" height="120">
          <line className="expiry-guide" x1="2%" y1="40" x2="98%" y2="40" />
          <line className="expiry-move" x1="2%" y1="18" x2="98%" y2="117" />
          <circle cx="2%" cy="18" r="4" />
          <circle className="expiry-arrival" cx="98%" cy="117" r="4" />
        </svg>
      </div>
      <ol>
        <li><span>Friday</span><strong>$67</strong><small>Put expires worthless.</small></li>
        <li className="expiry-arrival"><span>Monday</span><strong>$58</strong><small>SOL falls $7 below the strike.</small></li>
      </ol>
    </figure>
  );
}

export default function LandingPage() {
  const { mode, toggle } = useThemeStore();
  const [category, setCategory] = useState(categories[0]);
  const [example, setExample] = useState(tradeExamples[0]);
  const [spot, setSpot] = useState(110);
  const intrinsic = example.intrinsic(spot);
  // $80–$120 spot and $0–$20 intrinsic value share the same scale across strategies.
  const plotX = (price: number) => 16 + (price - 80) * 8;
  const plotY = (price: number) => 104 - example.intrinsic(price) * 4;
  const curve = [80, 100, 120].map(price => [plotX(price), plotY(price)].join(",")).join(" ");
  return (
    <div className="aevra-home" data-mode={mode}>
      <a className="home-skip" href="#home-main">Skip to content</a>
      <div className="home-wrap">
        <header className="home-header">
          <a href="/" className="home-brand" aria-label="Aevra home">
            <span className="home-sign" aria-hidden="true"><i /><i /><i /></span>aevra
          </a>
          <nav aria-label="Homepage"><a href="#why-aevra">Why Aevra</a><a href="#markets">Markets</a><a href="#how-it-works">How it works</a></nav>
          <div className="home-tools">
            <Button variant="ghost" size="icon" aria-label={mode === "dark" ? "Switch to light theme" : "Switch to dark theme"} onClick={toggle}>
              {mode === "dark" ? <Sun /> : <Moon />}
            </Button>
            <a className="home-open" href={launchDeskUrl}>Open app</a>
          </div>
        </header>

        <main id="home-main">
          <section className="home-hero" aria-labelledby="home-title">
            <div className="home-intro">
              <span className="home-network">Solana</span>
              <div className="home-pitch">
                <h1 id="home-title">Options<br /><em>without expiry.</em></h1>
                <p>Build a strategy from calls and puts on crypto, equities, and commodities.</p>
                <a className="home-cta" href={launchDeskUrl}>Start trading</a>
              </div>
            </div>
            <div className="home-art">
              <img src="/aevra-loop.jpg" width="1024" height="1024" fetchPriority="high" alt="" />
            </div>
          </section>

          <section className="home-problem" aria-labelledby="problem-title">
            <div>
              <h2 id="problem-title">The problem</h2>
              <p className="home-thesis">Right on the move.<br /><em>Late on the date.</em></p>
            </div>
            <ExpiryTimeline />
          </section>

          <section className="home-use" aria-labelledby="use-title">
            <div className="home-section-head">
              <h2 id="use-title">What you can do</h2>
              <div className="home-filters" role="group" aria-label="Explore a strategy">
                {tradeExamples.map(item => <Button key={item.name} size="sm" variant="ghost"
                  aria-pressed={example === item} onClick={() => setExample(item)}>{item.name}</Button>)}
              </div>
            </div>
            <div className="home-example">
              <div className="home-example-info">
                <h3>{example.heading}</h3>
                <dl><div><dt>Position</dt><dd>{example.legs}</dd></div><div><dt>Example strike</dt><dd>$100</dd></div></dl>
                <a className="home-text-link" href={launchDeskUrl + "?market=SOL"}>Explore SOL options</a>
              </div>
              <figure className="home-payoff">
                <figcaption><span>Intrinsic value in USD</span><output htmlFor="example-spot">${intrinsic}</output></figcaption>
                <svg viewBox="0 0 352 120" aria-hidden="true">
                  <path className="plot-grid" d="M16 24H336 M16 64H336 M16 104H336 M176 12V108" />
                  <polyline points={curve} fill="none" stroke="currentColor" strokeWidth="2.5" />
                  <circle cx={plotX(spot)} cy={plotY(spot)} r="5" fill="currentColor" />
                </svg>
                <label htmlFor="example-spot">Try a SOL price <strong>${spot}</strong></label>
                <input id="example-spot" type="range" min="80" max="120" value={spot} aria-valuetext={"$" + spot + " per SOL"} onChange={e => setSpot(Number(e.target.value))} />
                <small>Illustration before premiums, funding and fees.</small>
              </figure>
            </div>
          </section>

          <section className="home-why" id="why-aevra" aria-labelledby="why-title">
            <h2 id="why-title">Why Aevra</h2>
            <ul>
              <li><InfinityIcon aria-hidden="true" /><h3>Keep your strike</h3><p>Hold without rolling to a new expiry. Capped contracts can settle at their barrier.</p></li>
              <li><Clock3 aria-hidden="true" /><h3>See the cost to hold</h3><p>Review the premium and estimated hourly funding before you open a trade.</p></li>
              <li><Layers2 aria-hidden="true" /><h3>Know what backs the trade</h3><p>On the SOL market, each covered call reserves SOL and each put reserves USDA when the trade opens.</p></li>
            </ul>
          </section>

          <section className="home-markets" id="markets" aria-labelledby="markets-title">
            <div className="home-section-head">
              <h2 id="markets-title">Explore markets</h2>
              <div className="home-filters" role="group" aria-label="Market category">
                {categories.map(item => <Button key={item} size="sm" variant="ghost" aria-pressed={item === category} onClick={() => setCategory(item)}>{item}</Button>)}
              </div>
            </div>
            <div className="home-assets">
              {Object.entries(marketDirectory).filter(([, entry]) => entry[1] === category).map(([symbol, [name]]) =>
                <a key={symbol} href={launchDeskUrl + "?market=" + symbol} aria-label={"Open " + name + " options"}>
                  <AssetIcon symbol={symbol} /><span><strong>{symbol}</strong><small>{name}</small></span>
                </a>)}
            </div>
          </section>

          <section className="home-compare" aria-labelledby="compare-title">
            <h2 id="compare-title">How the contracts compare</h2>
            <div className="home-table-scroll" role="region" aria-labelledby="compare-title" tabIndex={0}>
              <table aria-labelledby="compare-title">
                <thead><tr><th scope="col">Contract terms</th><th scope="col">Derive<small>European options</small></th><th scope="col">Paradex<small>Dated options</small></th><th scope="col">Aevra<small>Everlasting options</small></th></tr></thead>
                <tbody>{contractTerms.map(([term, derive, paradex, aevra]) =>
                  <tr key={term}><th scope="row">{term}</th><td>{derive}</td><td>{paradex}</td><td>{aevra}</td></tr>
                )}</tbody>
              </table>
            </div>
            <p className="home-sources">Contract specifications <a href="https://docs.derive.xyz/supported-products">Derive</a><a href="https://docs.paradex.trade/trading/dated-options/overview">Paradex</a></p>
          </section>

          <section className="home-guide" id="how-it-works" aria-labelledby="guide-title">
            <h2 id="guide-title">Understanding Aevra</h2>
            <div>{questions.map(([q, answer], i) =>
              <details key={q} name="home-faq" open={i === 0}>
                <summary>{q}<Plus aria-hidden="true" className="home-plus" /><Minus aria-hidden="true" className="home-minus" /></summary>
                <p>{answer}</p>
              </details>)}</div>
          </section>
          <section className="home-invite" aria-labelledby="invite-title">
            <div><h2 id="invite-title">Build your first<br /><em>options strategy.</em></h2>
              <a className="home-cta" href={launchDeskUrl}>Open trading desk</a>
            </div>
            <img src="/aevra-loop.jpg" loading="lazy" alt="" width="1024" height="1024" />
          </section>
        </main>
        <footer className="home-footer"><span>avera@2026</span><a href="https://x.com/avera_fun" aria-label="Aevra on X (@avera_fun)" target="_blank" rel="noopener noreferrer">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M18.901 1.153h3.68l-8.04 9.19L24 22.846h-7.406l-5.8-7.584-6.64 7.584H.47l8.6-9.835L0 1.154h7.594l5.243 6.932 6.064-6.933Zm-1.29 19.491h2.039L6.487 3.24H4.299l13.312 17.404Z" /></svg>
        </a></footer>
      </div>
    </div>
  );
}
