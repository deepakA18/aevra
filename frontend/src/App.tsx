import { Button } from "@/components/ui/button";
import {
  useEffect,
  useState,
  type MouseEvent,
  type ReactNode,
  type CSSProperties,
} from "react";
import { Wallet, ArrowDownToLine } from "lucide-react";
import { deskTheme } from "./theme";

export const screens = ["Trade", "Portfolio"] as const;
export type Screen = (typeof screens)[number];
const href = (s: Screen) =>
  "/app/devnet" + (s === "Trade" ? "" : "/" + s.toLowerCase());
const locationScreen = () =>
  screens.find(
    (s) =>
      s.toLowerCase() === location.pathname.replace(/\/$/, "").split("/").pop(),
  ) ?? "Trade";
export function useDeskNavigation() {
  const [screen, set] = useState<Screen>(locationScreen);
  useEffect(() => {
    const update = () => set(locationScreen());
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, []);
  function navigate(to: Screen) {
    if (to !== screen) {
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
  navigate,
  wallet,
  deposit,
  ticker,
  children,
}: {
  screen: Screen;
  navigate: (s: Screen) => void;
  wallet: ReactNode;
  deposit: () => void;
  ticker: ReactNode;
  children: ReactNode;
}) {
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
    <div className="aevra-terminal" style={deskTheme as CSSProperties}>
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
            {screens.map((s) => (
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
            <Button className="deposit" onClick={deposit}>
              <ArrowDownToLine size={15} /> Deposit
            </Button>
            <div className="wallet">
              <Wallet size={15} />
              {wallet}
            </div>
          </div>
        </div>
      </header>
      {ticker}
      <main id="workspace" className="terminal-main">
        {children}
      </main>
    </div>
  );
}
