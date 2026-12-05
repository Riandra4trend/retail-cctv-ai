import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import { loadEnv } from 'vite';
import { defineConfig } from 'vitest/config';
import { appVersionHealthPlugin, appVersionResolve } from './build/appVersion.ts';

// The dev server and `vite preview` proxy /api (REST + WebSockets) to the backend so the
// browser talks to a single origin, exactly like the nginx image does in production.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const target = env.VITE_DEV_PROXY_TARGET || 'http://localhost:8000';
  const proxy = {
    '/api': { target, changeOrigin: true, ws: true },
  };
  // One version for the whole repository: the root package.json (or APP_VERSION when the root
  // is outside the build context, as in the Docker build). Served at /health.json.
  const appVersion = appVersionResolve(fileURLToPath(new URL('.', import.meta.url)), env);

  return {
    plugins: [react(), appVersionHealthPlugin(appVersion)],
    define: { __APP_VERSION__: JSON.stringify(appVersion.version) },
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: { port: 5173, proxy },
    preview: { port: 4173, proxy },
    build: {
      target: 'es2022',
      chunkSizeWarningLimit: 700,
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}', 'worker/**/*.test.ts', 'build/**/*.test.ts'],
      css: false,
      restoreMocks: true,
      env: { VITE_LOG_LEVEL: 'warn' },
    },
  };
});
