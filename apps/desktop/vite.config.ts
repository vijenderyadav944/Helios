import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

/**
 * The daemon requires a token on every request. The browser must never hold it —
 * if it did, any page you visit could drive your machine through 127.0.0.1.
 *
 * So the dev server reads the token off disk (a thing only local processes can do)
 * and injects the header on the way through. In production the Tauri shell does the
 * same job.
 */
function heliosTokenPath(): string {
  if (process.platform === 'win32') {
    return join(process.env.LOCALAPPDATA ?? join(homedir(), 'AppData', 'Local'), 'Helios', 'token');
  }
  if (process.platform === 'darwin') {
    return join(homedir(), 'Library', 'Application Support', 'Helios', 'token');
  }
  return join(homedir(), '.local', 'share', 'Helios', 'token');
}

function readToken(): string {
  try {
    return readFileSync(heliosTokenPath(), 'utf-8').trim();
  } catch {
    console.warn(
      `\n  HELIOS token not found at ${heliosTokenPath()}\n` +
        `  Start the daemon first:  cd core && .venv\\Scripts\\helios serve\n`,
    );
    return '';
  }
}

const CORE = process.env.HELIOS_CORE ?? 'http://127.0.0.1:8787';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: CORE,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyReq) => {
            const token = readToken();
            if (token) proxyReq.setHeader('X-Helios-Token', token);
          });
        },
      },
      '/ws': {
        target: CORE.replace('http', 'ws'),
        ws: true,
        rewrite: (path) => `${path}?token=${encodeURIComponent(readToken())}`,
      },
    },
  },
  build: {
    target: 'esnext',
    chunkSizeWarningLimit: 900,
  },
});
