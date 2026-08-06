import axios, { type AxiosInstance } from 'axios'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api'
const TOKEN_STORAGE_KEY = 'jihad.auth.token.v1'

/**
 * Singleton axios instance configured for the FastAPI server (Phase 4).
 * Path proxy `/api/*` → `http://127.0.0.1:8000/*` is set in vite.config.ts.
 */
export const api: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10_000,
  headers: { 'Content-Type': 'application/json' },
})

/**
 * Per-request timeout budgets (ms) for synchronous long-running endpoints.
 *
 * The instance default (10 s) is tuned for metadata/CRUD round-trips and
 * would abort any real compute. Callers that hit a blocking simulation /
 * design pass MUST pass one of these via the axios `{ timeout }` config so
 * the request survives the documented runtime instead of failing at 10 s.
 *
 *   RUN_TIMEOUT_MS       — one 6-DOF closed-loop run (≈ 1-2 min).
 *   LONG_RUN_TIMEOUT_MS  — Monte-Carlo sweeps, sensitivity tornado, and the
 *                          gain-table design pass (≈ 5-15 min, see the
 *                          per-endpoint docstrings).
 */
export const RUN_TIMEOUT_MS = 120_000
export const LONG_RUN_TIMEOUT_MS = 900_000

// In-memory token mirror so we don't hit localStorage on every request.
let memoryToken: string | null = (() => {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY)
  } catch {
    return null
  }
})()

export function setAuthToken(token: string | null): void {
  memoryToken = token
  try {
    if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
    else localStorage.removeItem(TOKEN_STORAGE_KEY)
  } catch {
    /* ignore */
  }
}

export function getAuthToken(): string | null {
  return memoryToken
}

/**
 * Mutable flag set by the router auth guard during initial token validation.
 * Prevents the 401 interceptor from doing a full-page redirect while
 * the guard itself handles the SPA-level redirect cleanly.
 */
export const authGuardState = { validating: false }

api.interceptors.request.use((config) => {
  if (memoryToken) {
    config.headers = config.headers ?? {}
    config.headers.Authorization = `Bearer ${memoryToken}`
  }
  return config
})

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status: number | undefined = error?.response?.status
    // 401 → drop the token. If this isn't the router guard's own validation
    // call, force a full-page redirect to /login so mid-session expiry is
    // handled even when no router navigation is pending.
    if (status === 401) {
      setAuthToken(null)
      if (!authGuardState.validating && window.location.pathname !== '/login') {
        window.location.replace('/login')
      }
    }
    // A 404 is used across this API layer as ordinary control flow — an
    // optional lookup that missed, a stale-but-recoverable id (orphaned
    // serverId / dangling pinned reference), a "not authored yet" probe.
    // Callers that CARE already inspect `err.response.status === 404` and
    // recover or surface a user-facing message. Logging every one as
    // `console.error` made recoverable staleness look like a hard fault and
    // spammed the devtools console. Keep it visible at `debug`; everything
    // else (network drop + other 4xx/5xx) stays a real error. (Rule #13 is
    // preserved — the reject still propagates, so no failure is swallowed.)
    if (status === 404) {
      console.debug('[api]', error?.message ?? error)
    } else {
      console.error('[api]', error?.message ?? error)
    }
    return Promise.reject(error)
  },
)

export function wsUrl(path: string): string {
  const base = import.meta.env.VITE_WS_BASE_URL ?? ''
  if (base) return `${base.replace(/\/$/, '')}${path}`
  // Use proxied path on dev (Vite proxies /ws to backend)
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${protocol}://${window.location.host}${path}`
}
