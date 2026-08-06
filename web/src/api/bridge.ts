/**
 * Bridge daemon status API client (J-R4.8.5 surface, wired to UI J-R7.39.2).
 *
 * Mirrors `py_glue/m13_py/server/bridge.py::BridgeStatusResponse` 1:1
 * (snake_case field names — Rule #14 cross-language schema parity). The
 * GcsCockpitView header polls `GET /api/bridge/status` so the operator
 * sees a live health chip (Wi-Fi-router-LED model) without a separate
 * shell to launch `apps/bridge_daemon`.
 *
 * The status endpoint is read-only telemetry — no auth required. The
 * indicator reads real `BridgeStatus` fields only (Rule #36 output
 * provenance); on fetch error the caller renders "unavailable", never a
 * fabricated alive/stopped state (Rule #13 fail-loud extended to DAL D).
 *
 * @req SR-BRIDGE-STATUS-001  alive flag mirrors daemon.running()
 * @req SR-BRIDGE-STATUS-002  stats schema (tick + cmd + watchdog + WS)
 */
import { api } from "./client";

/**
 * Health + stats snapshot of the bridge daemon (+ optional WS relay).
 *
 * Field-for-field mirror of the Pydantic `BridgeStatusResponse`. All
 * numeric fields are zero / falsy while the daemon is stopped; `alive`
 * is the single boolean the indicator keys on.
 */
export interface BridgeStatus {
  // ─── Heartbeat ─────────────────────────────────────────────
  alive: boolean;
  uptime_s: number;
  hal_platform: string | null;
  reason: string | null;

  // ─── Tick stats ─────────────────────────────────────────────
  tick_count: number;
  last_tick_us: number;
  mean_tick_us: number;
  max_tick_us: number;
  p50_tick_us: number;
  p99_tick_us: number;
  latency_p99_ms: number;

  // ─── Command / feedback counters ────────────────────────────
  cmds_received: number;
  cmds_dropped: number;
  fb_published: number;

  // ─── Watchdog ────────────────────────────────────────────────
  watchdog_trips: number;
  watchdog_tripped: boolean;

  // ─── WS relay ────────────────────────────────────────────────
  ws_relay_running: boolean;
  ws_bound_port: number;
  ws_client_connected: boolean;
  ws_frames_in: number;
  ws_frames_in_dropped: number;
  ws_frames_out: number;
  ws_decode_errors: number;

  // ─── Backend-owned host bench verdict ───────────────────────
  host_ready: boolean;
  readiness_reason: string;
  source_scope: string;
}

/**
 * Fetch the current bridge daemon health snapshot.
 *
 * Read-only — no mutations, no audit chain. Throws (rejects) on network
 * / 5xx so the caller can surface an explicit "unavailable" state rather
 * than show a stale or fabricated alive flag.
 */
export async function fetchBridgeStatus(): Promise<BridgeStatus> {
  const { data } = await api.get<BridgeStatus>("/bridge/status");
  return data;
}
