import React from 'react';
import ReactDOM from 'react-dom/client';
import { Toaster } from 'sonner';
import { PrivyProviderWrapper } from './lib/privy';
import { ThemeSync } from './ThemeContext';
import PaperDesk from './components/PaperDesk';
import DevnetDesk from './components/DevnetDesk';
import LandingPage from './LandingPage';
import InviteGate from './components/InviteGate';
import './globals.css';

const isApp = /^\/app(\/|$)/.test(window.location.pathname);

const path = window.location.pathname.replace(/\/$/, '');

const paperScreens = new Map<string, 'ticket' | 'protect' | 'portfolio' | 'risk' | 'analysis'>([
  ['/app', 'ticket'],
  ['/app/paper', 'ticket'],
  ['/app/paper/risk', 'risk'],
  ['/app/paper/analysis', 'analysis'],
  ['/app/protect', 'protect'],
  ['/app/paper/portfolio', 'portfolio'],
]);
const paperScreen = paperScreens.get(path);
const pilotScreen =
  import.meta.env.VITE_PHOENIX_PILOT === 'true'
    ? new Map<string, 'ticket' | 'risk' | 'portfolio' | 'protect' | 'analysis'>([
        ['/app/pilot', 'ticket'],
        ['/app/pilot/risk', 'risk'],
        ['/app/pilot/protect', 'protect'],
        ['/app/pilot/analysis', 'analysis'],
        ['/app/pilot/portfolio', 'portfolio'],
      ]).get(path)
    : undefined;

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {["/app/devnet", "/app/devnet/protect"].includes(path) ? <PrivyProviderWrapper><ThemeSync/><DevnetDesk/></PrivyProviderWrapper> : pilotScreen ? (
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
