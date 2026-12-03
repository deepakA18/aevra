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

export const screens = ["Trade", "Portfolio"] as const;
export type Screen = (typeof screens)[number];
const href = (s: Screen) =>
  "/app/devnet" + (s === "Trade" ? "" : "/" + s.toLowerCase());
const locationScreen = () =>
  screens.find(
    (s) =>
      s.toLowerCase() === location.pathname.replace(/\/$/, "").split("/").pop(),
  ) ?? "Trade";
export function useDeskNavigation(connected: boolean, walletReady: boolean) {
  const [requested, set] = useState<Screen>(locationScreen);
  const screen = connected ? requested : "Trade";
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
    document.title = screen + " · Aevra";
  }, [screen]);
  return { screen, navigate };
}
export default function App({
  screen,
  connected,
  navigate,
  wallet,
  deposit,
  ticker,
  children,
}: {
  screen: Screen;
  connected: boolean;
  navigate: (s: Screen) => void;
  wallet: ReactNode;
  deposit: () => void;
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
            href="/app/devnet"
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
            <Button className="deposit" onClick={deposit}>
              Deposit
            </Button>
            {wallet}
          </div>
        </div>
      </header>
      {ticker}
      <main id="workspace" className="terminal-main">
        {children}
      </main>
      <footer className="desk-footer">Aevra</footer>
    </div>
  );
}
