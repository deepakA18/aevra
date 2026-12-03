import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { existsSync } from 'node:fs';

export default defineConfig(({ mode }) => {
  const rootDir = new URL('.', import.meta.url).pathname;
  const projectRoot = new URL('..', import.meta.url).pathname;
  const env = { ...loadEnv(mode, projectRoot, ''), ...loadEnv(mode, rootDir, '') };
  // Vite publishes VITE_ variables in the browser bundle.
  for (const [name, value] of Object.entries(env)) {
    if (!name.startsWith('VITE_') || !value) continue;
    if (name === 'VITE_PRIVY_APP_SECRET' || name === 'VITE_HELIUS_API_KEY') {
      throw new Error(`${name} contains a server credential. Remove it from the frontend environment.`);
    }
    if (URL.canParse(value)) {
      const url = new URL(value);
      if (url.searchParams.has('api-key') || url.username || url.password) {
        throw new Error(`${name} contains a credentialed URL. Configure private devnet RPC on Railway using AEVRA_DEVNET_RPC.`);
      }
    }
  }
  const apiTarget = env.VITE_API_URL || 'http://localhost:8080';
  const wsTarget = apiTarget.replace(/^http/i, 'ws');

  const bundledLibrary = new URL('./public/charting_library/charting_library.esm.js', import.meta.url);
  const chartLibraryPath = env.VITE_TRADINGVIEW_LIBRARY_PATH?.trim() ||
    (existsSync(bundledLibrary) ? '/charting_library/' : '');

  return {
    plugins: [react()],
    define: {
      'import.meta.env.VITE_TRADINGVIEW_LIBRARY_PATH': JSON.stringify(chartLibraryPath),
      'import.meta.env.VITE_PRIVY_APP_ID': JSON.stringify(env.VITE_PRIVY_APP_ID || env.PRIVY_APP_ID || ''),
    },
    resolve: {
      alias: {
        '@': new URL('./src', import.meta.url).pathname,
        '@solana-program/memo': new URL('./src/shims/solanaMemo.ts', import.meta.url).pathname,
      },
    },
    optimizeDeps: {
      include: [
        'klinecharts',
        '@privy-io/react-auth',
        '@privy-io/react-auth/solana',
        '@solana-program/system',
        '@solana-program/token',
        '@solana/kit',
      ],
    },
    server: {
      port: 3000,
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: true,
          configure: (proxy) => {
            proxy.on('error', () => {});
          },
        },
        '/ws': {
          target: wsTarget,
          ws: true,
          configure: (proxy) => {
            proxy.on('error', () => {});
            proxy.on('proxyReqWs', (_proxyReq, _req, socket) => {
              socket.on('error', () => {});
            });
          },
        },
      },
    },
  };
});
