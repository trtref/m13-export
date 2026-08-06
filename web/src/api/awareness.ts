/**
 * Mission Awareness API client (R5.14).
 *
 * Mirrors `py_glue/m13_py/server/mission_awareness.py`. Two endpoints:
 *
 *   - POST /api/awareness/recommend → list of Recommendation, sorted
 *     critical → warning → info.
 *   - POST /api/awareness/impact    → ImpactPrediction (predicted impact
 *     pos + ETA + miss distance + converged flag).
 *
 * The cockpit polls these every ~1 s during a live mission. Both endpoints
 * are pure (no audit chain side-effects).
 */
import { api, getAuthToken, wsUrl } from './client'

// ---------------------------------------------------------------------------
// Shared types
// ---------------------------------------------------------------------------

export interface Vector3 {
  x: number
  y: number
  z: number
}

export interface StateSnapshot {
  pos_ned_m: Vector3
  vel_ned_mps: Vector3
  altitude_m: number
  mach: number
  speed_mps: number
  accel_body_g: number
  mass_kg: number
  fuel_remaining_pct: number
}

export interface EnvelopeLimits {
  altitude_max_m?: number
  mach_max?: number
  accel_max_g?: number
  fuel_warning_pct?: number
}

// ---------------------------------------------------------------------------
// Recommendations
// ---------------------------------------------------------------------------

export type Severity = 'critical' | 'warning' | 'info'

export interface Recommendation {
  rule_id: string
  severity: Severity
  title: string
  rationale: string
  action: string | null
}

export interface RecommendationsResponse {
  recommendations: Recommendation[]
}

export interface MissionContext {
  state: StateSnapshot
  envelope?: EnvelopeLimits
  flight_phase?: string
  geofence_breach_predicted?: boolean
  backup_controller_available?: boolean
}

export async function fetchRecommendations(
  ctx: MissionContext,
): Promise<RecommendationsResponse> {
  const { data } = await api.post<RecommendationsResponse>(
    '/awareness/recommend',
    ctx,
  )
  return data
}

// ---------------------------------------------------------------------------
// Impact predictor
// ---------------------------------------------------------------------------

/**
 * R5.14.6 — Monte-Carlo dispersion knobs. Disabled by default so existing
 * callers stay pointwise; the cockpit toggles `enabled = true` to get the
 * sigma1 / sigma3 ellipses for the `PredictiveTrajectoryLayer` overlay.
 *
 * All sigmas are 1-σ Gaussian (matches `mc_runner.DispersionConfig`).
 */
export interface DispersionInputs {
  enabled?: boolean
  /**
   * MC sample count (4..256). Server default 50 — Zarchan Ch.4: n=50 ⇒
   * ±10.1% scatter on the ellipse semi-axes (the endorsed "sufficient"
   * tradeoff; n<20 ⇒ large errors; >100 ⇒ ≤5%). Omit to use the server
   * default; only override for a deliberately coarse/fine preview.
   */
  n_samples?: number
  /** RNG seed — same seed + same context → identical ellipse. */
  seed?: number
  wind_sigma_mps?: number
  drag_coeff_sigma_pct?: number
  mass_sigma_pct?: number
}

export interface ImpactRequest {
  state: StateSnapshot
  target_pos_ned_m?: Vector3
  drag_coeff?: number
  ref_area_m2?: number
  air_density_kgpm3?: number
  gravity_mps2?: number
  max_horizon_s?: number
  dt_s?: number
  /** R5.14.6 — opt-in MC dispersion pass. */
  dispersion?: DispersionInputs
}

/**
 * 2-D ground-plane dispersion ellipse expressed in NED.
 *
 *   • `center_north_m` / `center_east_m` — MC sample mean (NOT the nominal).
 *   • `semi_major_m` / `semi_minor_m`    — k-σ shell semi-axes
 *                                          (k=1 for sigma1, k=3 for sigma3).
 *   • `rotation_rad`                     — angle from +North to semi-major
 *                                          axis, CCW positive.
 *
 * In 2-D, the k=1 shell covers ≈39.3 %, k=3 shell ≈98.9 % — NOT the 1-D
 * 68 % / 99.7 % values. The Cesium overlay legend reflects this.
 */
export interface ImpactEllipse {
  center_north_m: number
  center_east_m: number
  semi_major_m: number
  semi_minor_m: number
  rotation_rad: number
}

export interface ImpactPrediction {
  predicted_impact_pos_ned_m: Vector3
  time_to_impact_s: number
  horizontal_range_m: number
  miss_distance_m: number | null
  integration_steps: number
  converged: boolean
  /** R5.14.6 — null unless the request enabled MC dispersion. */
  sigma1_ellipse?: ImpactEllipse | null
  sigma3_ellipse?: ImpactEllipse | null
  /** Number of MC samples that converged (0 = no MC run). */
  dispersion_samples?: number
  /** Zarchan Ch.4 advisory when the requested n_samples < 20 (σ/CEP
   *  estimate unreliable). Null when n_samples ≥ 20 or no MC ran. */
  sampling_advisory?: string | null
}

export async function fetchImpactPrediction(
  req: ImpactRequest,
): Promise<ImpactPrediction> {
  const { data } = await api.post<ImpactPrediction>('/awareness/impact', req)
  return data
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------

/** Severity → tone class (Tailwind utility names; consumed by components). */
export const SEVERITY_TONE: Record<Severity, string> = {
  critical: 'border-red-600 bg-red-50 text-red-900',
  warning: 'border-amber-500 bg-amber-50 text-amber-900',
  info: 'border-sky-500 bg-sky-50 text-sky-900',
}

/** Severity → glanceable bar background (for the bottom strip). */
export const SEVERITY_BAR_TONE: Record<Severity, string> = {
  critical: 'bg-red-600',
  warning: 'bg-amber-500',
  info: 'bg-sky-500',
}

/** Pick the highest severity from a list (for the glanceable bar). */
export function dominantSeverity(
  recs: Recommendation[],
): Severity | null {
  if (recs.some((r) => r.severity === 'critical')) return 'critical'
  if (recs.some((r) => r.severity === 'warning')) return 'warning'
  if (recs.some((r) => r.severity === 'info')) return 'info'
  return null
}

// ---------------------------------------------------------------------------
// WebSocket streaming — /api/awareness/ws  (SR-AWARE-WS-001)
// ---------------------------------------------------------------------------

/**
 * Recommendation frame pushed by the server in response to a
 * `MissionContext` submission. Mirrors
 * `RecommendationsStreamFrame` in `mission_awareness.py`.
 *
 * The `overall_severity` field is **server-computed** — it is the
 * `dominantSeverity()` of the embedded list, advertised in the
 * payload so the cockpit's GlanceableStatusBar can update without
 * a parallel client classifier (Backend-First).
 */
export interface RecommendationsStreamFrame {
  type: 'recommendations'
  recommendations: Recommendation[]
  overall_severity: Severity | null
  tick: number
}

/**
 * Server-side error frame surfaced when the submitted payload does
 * not parse as a `MissionContext`. The connection stays open — the
 * client may correct the next submission.
 */
export interface AwarenessWsError {
  type: 'error'
  detail: string
  loc?: Array<string | number>
  tick: number
}

/** Discriminated union of every frame the server can push. */
export type AwarenessWsFrame =
  | RecommendationsStreamFrame
  | AwarenessWsError

/** Lifecycle events surfaced to the caller of `connectAwarenessWs`. */
export interface AwarenessWsHandlers {
  /** Connection opened (or reopened after reconnect). */
  onOpen?: () => void
  /** A valid recommendations frame arrived. Called once per server push. */
  onFrame: (frame: RecommendationsStreamFrame) => void
  /** Server rejected the last submission. Connection still open. */
  onError?: (err: AwarenessWsError) => void
  /**
   * Connection closed (auth failure, server crash, manual close).
   * The connector will auto-reconnect with backoff unless the close
   * was triggered via `handle.close()`.
   */
  onClose?: (code: number) => void
}

/**
 * Handle returned by `connectAwarenessWs` so the caller can submit
 * contexts + tear down the connection cleanly.
 */
export interface AwarenessWsHandle {
  /**
   * Push a `MissionContext` to the server. The server will respond
   * with exactly one frame (recommendations OR error). Safe to call
   * before the socket opens — payloads queue until the open event.
   */
  send: (ctx: MissionContext) => void
  /** Tear down the connection + cancel any reconnect timer. */
  close: () => void
  /** `true` after `close()` was called — used to gate reconnects. */
  readonly closed: boolean
}

/**
 * Open a streaming connection to `/api/awareness/ws` with auto-reconnect.
 *
 * Auth: the connector reads the active bearer token via `getAuthToken()`
 * and appends it as `?token=...` (browsers cannot set headers on WS).
 *
 * Reconnect: exponential backoff capped at 30 s; resets the attempt
 * counter on every successful open. `handle.close()` disables the
 * reconnect loop so a deliberate teardown is final.
 *
 * Send-while-connecting: payloads submitted before the socket opens
 * are queued in memory and flushed on the next `open` event. This
 * lets the cockpit's `useAwarenessStore.subscribe()` driver fire its
 * first tick immediately without waiting for the handshake.
 *
 * @req SR-AWARE-WS-001
 */
export function connectAwarenessWs(
  handlers: AwarenessWsHandlers,
): AwarenessWsHandle {
  let ws: WebSocket | null = null
  let closed = false
  let attempt = 0
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  const sendQueue: MissionContext[] = []

  function buildUrl(): string {
    const tok = getAuthToken()
    const url = wsUrl('/api/awareness/ws')
    const sep = url.includes('?') ? '&' : '?'
    return `${url}${sep}token=${encodeURIComponent(tok ?? '')}`
  }

  function flushQueue(): void {
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    while (sendQueue.length) {
      const ctx = sendQueue.shift()!
      try {
        ws.send(JSON.stringify(ctx))
      } catch {
        // Reschedule — connection died mid-flush; reconnect handles it.
        sendQueue.unshift(ctx)
        return
      }
    }
  }

  function scheduleReconnect(): void {
    if (closed) return
    const delay = Math.min(30_000, 1000 * 2 ** attempt)
    attempt = Math.min(attempt + 1, 5)
    reconnectTimer = setTimeout(connect, delay)
  }

  function connect(): void {
    if (closed) return
    try {
      ws = new WebSocket(buildUrl())
    } catch {
      scheduleReconnect()
      return
    }

    ws.addEventListener('open', () => {
      attempt = 0
      handlers.onOpen?.()
      flushQueue()
    })

    ws.addEventListener('message', (ev) => {
      let frame: AwarenessWsFrame
      try {
        frame = JSON.parse(ev.data) as AwarenessWsFrame
      } catch {
        return
      }
      if (frame.type === 'recommendations') {
        handlers.onFrame(frame)
      } else if (frame.type === 'error') {
        handlers.onError?.(frame)
      }
    })

    ws.addEventListener('close', (ev) => {
      handlers.onClose?.(ev.code)
      ws = null
      // Code 4401 = auth failure — do NOT retry, the credentials
      // need refresh / re-login first.
      if (ev.code === 4401) {
        closed = true
        return
      }
      scheduleReconnect()
    })

    ws.addEventListener('error', () => {
      try {
        ws?.close()
      } catch {
        /* ignore */
      }
    })
  }

  connect()

  return {
    send(ctx: MissionContext) {
      if (closed) return
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify(ctx))
          return
        } catch {
          /* fall through to queue */
        }
      }
      sendQueue.push(ctx)
    },
    close() {
      closed = true
      if (reconnectTimer) {
        clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
      try {
        ws?.close()
      } catch {
        /* ignore */
      }
      ws = null
    },
    get closed() {
      return closed
    },
  }
}
