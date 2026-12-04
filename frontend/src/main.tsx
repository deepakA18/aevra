import React from 'react';
import ReactDOM from 'react-dom/client';
import { LoadingStatus } from './components/ui/spinner';
import { Toaster } from 'sonner';
import { PrivyProviderWrapper } from './lib/privy';
import { ThemeSync, useThemeStore } from './ThemeContext';
import { deskThemes } from './theme';
import PaperDesk from './components/PaperDesk';
const DevnetDesk = React.lazy(() => import('./components/DevnetDesk'));
import LandingPage from './LandingPage';
import InviteGate from './components/InviteGate';
import { isTradingHost, deskPath, screens } from './lib/deskRoutes';
import './globals.css';

const isApp = /^\/app(\/|$)/.test(window.location.pathname);

let path = window.location.pathname.replace(/\/$/, '');
const retiredPage = /^\/app(?:\/(devnet|paper|pilot))?\/(?:protect|risk)$/.exec(path);
if (retiredPage) {
  path = '/app/' + (retiredPage[1] || 'devnet');
  window.history.replaceState(window.history.state, '', path);
}

if (/^\/app(?:\/devnet)?\/vaults$/.test(path) || (isTradingHost && path === "/vaults")) {
  path = deskPath("Portfolio");
  window.history.replaceState(window.history.state, "", path + location.search + location.hash);
}

const isTradingRoute = /^\/app(?:\/devnet)?(?:\/(?:trade|portfolio|faucet))?$/.test(path)
  || (isTradingHost && screens.some(screen => deskPath(screen) === (path || '/')));

const paperScreens = new Map<string, 'ticket' | 'portfolio' | 'analysis'>([
  ['/app/paper', 'ticket'],
  ['/app/paper/analysis', 'analysis'],
  ['/app/paper/portfolio', 'portfolio'],
]);
const paperScreen = paperScreens.get(path);
const pilotScreen =
  import.meta.env.VITE_PHOENIX_PILOT === 'true'
    ? new Map<string, 'ticket' | 'portfolio' | 'analysis'>([
        ['/app/pilot', 'ticket'],
        ['/app/pilot/analysis', 'analysis'],
        ['/app/pilot/portfolio', 'portfolio'],
      ]).get(path)
    : undefined;

function TradingDesk() {
  const mode = useThemeStore(s => s.mode);
  React.useLayoutEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('dark', mode === 'dark');
    root.dataset.deskTheme = mode;
    for (const [property, value] of Object.entries(deskThemes[mode])) {
      root.style.setProperty(property, value);
    }
  }, [mode]);
  return (
    <PrivyProviderWrapper>
      <React.Suspense fallback={<main className="desk-loading"><LoadingStatus>Loading Aevra…</LoadingStatus></main>}>
        <DevnetDesk />
      </React.Suspense>
      <Toaster theme={mode} position="top-right" closeButton duration={6000} />
    </PrivyProviderWrapper>
  );
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {isTradingRoute ? <TradingDesk /> : pilotScreen ? (
      <PrivyProviderWrapper>
        <ThemeSync />
        <PaperDesk screen={pilotScreen} pilot />
      </PrivyProviderWrapper>
    ) : isApp ? (
      <InviteGate>
        <PrivyProviderWrapper>
          <ThemeSync />
          {paperScreen ? (
            <PaperDesk screen={paperScreen} />
          ) : (
            <main className="paper-desk">
              <h1>Page unavailable</h1>
              <a href="/app">Open SOL trading</a>
            </main>
          )}
          <Toaster theme="dark" position="top-right" richColors closeButton duration={6000} />
        </PrivyProviderWrapper>
      </InviteGate>
    ) : (
      <LandingPage />
    )}
  </React.StrictMode>,
);
