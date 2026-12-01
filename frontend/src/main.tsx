import React from 'react';
import ReactDOM from 'react-dom/client';
import { Toaster } from 'sonner';
import { PrivyProviderWrapper } from './lib/privy';
import { ThemeSync } from './ThemeContext';
import App from './App';
import PaperDesk from './components/PaperDesk';
import LandingPage from './LandingPage';
import InviteGate from './components/InviteGate';
import './globals.css';

const isApp = /^\/app(\/|$)/.test(window.location.pathname);

const path = window.location.pathname.replace(/\/$/, '');

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {isApp ? (
      <InviteGate>
        <PrivyProviderWrapper>
          <ThemeSync />
          {path === '/app/paper' || path === '/app/protect' ? (
            <PaperDesk protect={path === '/app/protect'} />
          ) : (
            <App />
          )}
          <Toaster
            theme="dark"
            position="top-right"
            richColors
            closeButton
            duration={6000}
          />
        </PrivyProviderWrapper>
      </InviteGate>
    ) : (
      <LandingPage />
    )}
  </React.StrictMode>
);
