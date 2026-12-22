import {defineConfig} from 'vitest/config';
import react from '@vitejs/plugin-react';

// Dev mode (10 §Backend discovery): proxy the API and the SDK WebSocket to the backend so the
// page is same-origin. Start the backend with `uv run skellyclicker serve`.
const backend = process.env.SKELLYCLICKER_BACKEND ?? 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [react()],
  resolve: {
    // The SDK packages are `file:` links with their own node_modules (from building them).
    // One copy of each shared runtime, or React hooks and i18n contexts break.
    dedupe: ['react', 'react-dom', 'react-i18next', 'i18next', '@freemocap/client', 'zod'],
  },
  server: {
    port: 5176,
    strictPort: true,
    proxy: {
      '/api': {target: backend},
      '/websocket': {target: backend, ws: true},
    },
  },
  build: {outDir: 'dist', sourcemap: true},
  test: {environment: 'node', include: ['tests/unit/**/*.test.ts']},
});
