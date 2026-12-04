import { Button } from "@/components/ui/button";
import {
  useEffect,
  useLayoutEffect,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import { Moon, Sun } from "lucide-react";
import { useThemeStore } from "./ThemeContext";

import { deskPath as href, screens, type Screen } from "./lib/deskRoutes";
const locationScreen = () =>
  screens.find(
    (s) =>
      s.toLowerCase() === location.pathname.replace(/\/$/, "").split("/").pop(),
  ) ?? "Trade";
export function useDeskNavigation(connected: boolean, walletReady: boolean) {
  const [requested, set] = useState<Screen>(locationScreen);
  const screen = requested === "Portfolio" && !connected ? "Trade" : requested;
  useLayoutEffect(() => {
    function update() {
      const target = locationScreen();
      if (target === "Portfolio" && !connected && walletReady) {
        history.replaceState(null, "", href("Trade"));
        set("Trade");
      } else {
        set(target);
      }
    }
    update();
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, [connected, walletReady]);
  function navigate(to: Screen) {
    if (to === "Portfolio" && !connected) return;
    if (to !== requested) {
      history.pushState(null, "", href(to));
      set(to);
      window.scrollTo(0, 0);
    }
  }
  useEffect(() => {
    document.title = screen + " on Aevra";
  }, [screen]);
  return { screen, navigate };
}
export default function App({
  screen,
  connected,
  tradingBalance,
  navigate,
  wallet,
  openFunds,
  ticker,
  children,
}: {
  screen: Screen;
  connected: boolean;
  tradingBalance: string;
  navigate: (s: Screen) => void;
  wallet: ReactNode;
  openFunds: (mode: "deposit" | "withdraw") => void;
  ticker: ReactNode;
  children: ReactNode;
}) {
  const { mode, toggle } = useThemeStore();
  const themeLabel = mode === "dark" ? "Switch to light theme" : "Switch to dark theme";
  function follow(e: MouseEvent, s: Screen) {
    if (
      !e.ctrlKey &&
      !e.metaKey &&
      !e.shiftKey &&
      !e.altKey &&
      e.button === 0
    ) {
      e.preventDefault();
      navigate(s);
    }
  }
  return (
    <div className="aevra-terminal">
      <a className="skip" href="#workspace">
        Skip to workspace
      </a>
      <header className="mast">
        <div className="mast-inner">
          <a
            className="wordmark"
            href={href("Trade")}
            onClick={(e) => follow(e, "Trade")}
            aria-label="Aevra trading desk"
          >
            <span className="brand-sign" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>{" "}
            aevra
          </a>
          <nav aria-label="Workspace">
            {screens.map((s) => s === "Portfolio" && !connected ? (
              <button key={s} type="button" disabled title="Connect your wallet to view Portfolio">
                {s}
              </button>
            ) : (
              <a
                key={s}
                href={href(s)}
                aria-current={s === screen ? "page" : undefined}
                onClick={(e) => follow(e, s)}
              >
                {s}
              </a>
            ))}
          </nav>
          <div className="head-tools">
            <Button variant="ghost" size="icon" className="theme-toggle"
              aria-label={themeLabel} title={themeLabel} onClick={toggle}>
              {mode === "dark" ? <Sun size={17} /> : <Moon size={17} />}
            </Button>
            {connected && <>
              <span className="mast-balance"><small>Trading balance</small>{tradingBalance}</span>
              <Button className="funds-trigger" aria-haspopup="dialog" onClick={() => openFunds("deposit")}>Deposit</Button>
              <Button className="funds-trigger" variant="outline" aria-haspopup="dialog" onClick={() => openFunds("withdraw")}>Withdraw</Button>
            </>}
            {wallet}
          </div>
        </div>
      </header>
      {ticker}
      <main id="workspace" className="terminal-main">
        {children}
      </main>
      <footer className="desk-footer">
        <span>avera@2026</span>
        <a href="https://x.com/avera_fun" target="_blank" rel="noopener noreferrer" aria-label="X (@avera_fun)">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
            <path d="M18.901 1.153h3.68l-8.04 9.19L24 22.846h-7.406l-5.8-7.584-6.64 7.584H.47l8.6-9.835L0 1.154h7.594l5.243 6.932 6.064-6.933Zm-1.29 19.491h2.039L6.487 3.24H4.299l13.312 17.404Z" />
          </svg>
        </a>
      </footer>
    </div>
  );
}
