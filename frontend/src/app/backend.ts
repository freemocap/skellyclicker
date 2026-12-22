/** Where the backend is (10 §Backend discovery & auth).
 *
 * Browser and dev mode are same-origin: `skellyclicker serve` serves this app, and the Vite
 * dev server proxies `/api` and `/websocket`. A `?backend=http://127.0.0.1:PORT` query
 * parameter overrides it (the backend must then allow this page's loopback origin, which it
 * does for any loopback port). Tauri mode (M6) will supply the endpoint through IPC.
 */
const KEY = 'skellyclicker.backend';

function resolveOrigin(): string {
  const fromQuery = new URLSearchParams(window.location.search).get('backend');
  if (fromQuery) {
    const origin = new URL(fromQuery).origin;
    sessionStorage.setItem(KEY, origin);
    return origin;
  }
  return sessionStorage.getItem(KEY) ?? window.location.origin;
}

let origin: string | null = null;

export function backendOrigin(): string {
  origin ??= resolveOrigin();
  return origin;
}

/** Base for the REST API; the generated endpoints carry the `/api/...` paths. */
export function apiBaseUrl(): string {
  return backendOrigin();
}

export function websocketUrl(): string {
  const url = new URL('/websocket/connect', backendOrigin());
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.href;
}
