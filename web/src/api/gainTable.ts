/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// web/src/api/gainTable.ts
//
// J-GS.3.1 — typed REST client for the per-rocket gain-schedule endpoints.
//
// Mirrors the still-unbuilt FastAPI surface in `py_glue/m13_py/server/`
// (parallel agent A5 — see GAIN_SCHEDULING_PLAN.md §5 J-GS.2.3):
//
//   GET  /api/rockets/{id}/gain-table             → `GainTableJson` (UI heatmap)
//   GET  /api/rockets/{id}/gain-table.bin         → `ArrayBuffer`   (embedded / replay)
//   POST /api/rockets/{id}/gain-table/regenerate  → `GainTableJson` (sandbox re-design)
//
// Wire shape (Rule #14 schema parity): every field uses snake_case so the
// JSON round-trips byte-for-byte with the Pydantic `GainTableJson` model
// (still being authored by A5). The `mach_axis` / `altitude_axis_m`
// reference the SAME numeric axes the C++ `GainTableHeader` binary format
// holds (Rule #21 wire-format static-asserts live in
// `core_cpp/include/jihad/control/gain_table.hpp`).
//
// The full anchor payload (`GainTableAnchor[]`) is bulky but the UI needs
// it for the heatmap so the JSON endpoint serves the full thing. The
// `.bin` variant is only consumed by the embedded firmware loader
// (J-GS.1.9) and by deterministic replay tests — UI code should not
// reach for it. A binary fetch returns a raw `ArrayBuffer` so the caller
// (today: replay parity test; tomorrow: WASM scheduler loader) can
// memory-map it without an intermediate `Uint8Array` copy.
//
// Pattern reference (Rule #23): `web/src/api/scenarios.ts` — same axios
// singleton, same path style (the `api.baseURL = /api` prefix means paths
// here start at `/rockets/...`, not `/api/rockets/...`).
//
// `GainTableRef` (the lightweight catalog reference used by
// `recommended_gnc.control.gain_table`) is added by parallel agent A5 in
// `web/src/types/gnc.ts`. We DO NOT import it here — the heatmap UI works
// off the full `GainTableJson`, not the lightweight ref. If/when a Page
// needs the ref it should import it directly from `@/types/gnc`.
//
// @req SR-DSN-GAIN-SCHEDULE-UI-001 Rule #14 Rule #21 Rule #23
import { api, LONG_RUN_TIMEOUT_MS } from './client'

// ─────────────────────────────────────────────────────────────────────
// Anchor + payload types
// ─────────────────────────────────────────────────────────────────────

/**
 * A single design point in the Mach × altitude grid — the unit the
 * heatmap UI renders per cell.
 *
 * Field availability is controller-kind-dependent:
 *
 *   - LQR: `K` (3×6 gain matrix) + `P` (6×6 Riccati solution) populated;
 *          three-loop / H∞ fields null.
 *   - three-loop: `k_a` / `k_q` / `k_d` / `k_roll` / `moment_max` populated;
 *                  LQR / H∞ fields null.
 *   - H∞: `A_K` / `B_K` / `C_K` / `D_K` (state-space controller) populated;
 *          LQR / three-loop fields null.
 *
 * `design_error` is non-null when the per-cell design (DARE solve,
 * H∞ synthesis, three-loop fit) failed for this anchor; the rest of the
 * controller-specific fields are null in that case and the UI surfaces
 * an amber cell (Rule #36 honesty — never fake a gain when the math
 * didn't converge).
 */
export interface GainTableAnchor {
  /** Index into `mach_axis` (0-based). */
  i_mach: number
  /** Index into `altitude_axis_m` (0-based). */
  i_alt: number
  /** Mach value at this anchor (echo of `mach_axis[i_mach]`). */
  mach: number
  /** Altitude in metres (echo of `altitude_axis_m[i_alt]`). */
  altitude_m: number

  // ── LQR ─────────────────────────────────────────────────────────────
  /** Gain matrix `K` (3×6) — null when not an LQR table. */
  K?: number[][] | null
  /** Riccati solution `P` (6×6) — null when not an LQR table. */
  P?: number[][] | null

  // ── three-loop autopilot ────────────────────────────────────────────
  /** Acceleration loop gain `k_a` — null when not three-loop. */
  k_a?: number | null
  /** Rate loop gain `k_q` — null when not three-loop. */
  k_q?: number | null
  /** Derivative loop gain `k_d` — null when not three-loop. */
  k_d?: number | null
  /** Roll loop gain `k_roll` — null when not three-loop. */
  k_roll?: number | null
  /** Saturation envelope `[roll, pitch, yaw]` in `[N·m]` — null when not three-loop. */
  moment_max?: [number, number, number] | null

  // ── H∞ state-space controller ───────────────────────────────────────
  /** `A_K` matrix — null when not H∞. */
  A_K?: number[][] | null
  /** `B_K` matrix — null when not H∞. */
  B_K?: number[][] | null
  /** `C_K` matrix — null when not H∞. */
  C_K?: number[][] | null
  /** `D_K` matrix — null when not H∞. */
  D_K?: number[][] | null

  // ── sliding-mode-control (J-R-CTRL-1-WIRE-smc) ──────────────────────
  /** Robust gain `[K_roll, K_pitch, K_yaw]` — null when not SMC. */
  smc_K?: [number, number, number] | null
  /** Boundary layer `[Phi_roll, Phi_pitch, Phi_yaw]` — null when not SMC. */
  smc_Phi?: [number, number, number] | null
  /** Reaching-law gain `eta` — null when not SMC. */
  smc_eta?: number | null

  // ── PID-cascade autopilot (J-R-CTRL-1-WIRE-pid-cascade) ─────────────
  // 12 scalar gains matching the C++ `PidCascadeGainSet`: 9 inner rate-loop
  // PID gains (Kp/Ki/Kd per axis, N·m-domain) + 3 outer attitude-loop P
  // gains (rad/s per rad). `pid_kp_rate_pitch` is the discriminator the UI
  // keys on; all 12 are null when not a pid-cascade table.
  /** Inner rate-loop proportional gain, pitch. */
  pid_kp_rate_pitch?: number | null
  /** Inner rate-loop integral gain, pitch. */
  pid_ki_rate_pitch?: number | null
  /** Inner rate-loop derivative gain, pitch. */
  pid_kd_rate_pitch?: number | null
  /** Inner rate-loop proportional gain, yaw. */
  pid_kp_rate_yaw?: number | null
  /** Inner rate-loop integral gain, yaw. */
  pid_ki_rate_yaw?: number | null
  /** Inner rate-loop derivative gain, yaw. */
  pid_kd_rate_yaw?: number | null
  /** Inner rate-loop proportional gain, roll. */
  pid_kp_rate_roll?: number | null
  /** Inner rate-loop integral gain, roll. */
  pid_ki_rate_roll?: number | null
  /** Inner rate-loop derivative gain, roll. */
  pid_kd_rate_roll?: number | null
  /** Outer attitude-loop proportional gain, pitch. */
  pid_k_att_pitch?: number | null
  /** Outer attitude-loop proportional gain, yaw. */
  pid_k_att_yaw?: number | null
  /** Outer attitude-loop proportional gain, roll. */
  pid_k_att_roll?: number | null

  /**
   * Non-null when the per-cell design failed (DARE non-convergence,
   * H∞ synthesis infeasible, etc.). The UI MUST surface failures as
   * amber cells with this message in the tooltip — never as a green
   * cell with zeroed gains (Rule #38 honesty + Rule #36 provenance).
   */
  design_error?: string | null
}

/**
 * The complete derived gain schedule for one rocket, served by
 * `GET /api/rockets/{id}/gain-table`.
 *
 * Carries the full anchor list (no lazy pagination — the largest grid
 * declared today is 6×6 = 36 anchors per rocket, well under the ~150 KB
 * payload threshold where lazy fetch would matter).
 *
 * The `derived` / `derived_at` / `derived_by` / `derived_from` triplet
 * is the Rule #37 derive-cache-verify marker — the table is recomputed
 * from `aero_coeffs.csv` + the design Q/R by `tools/build_gain_schedule.py`
 * and the `tools/check_gain_table_parity.py` CI gate fails the PR if the
 * cached values drift from a live recomputation.
 */
export interface GainTableJson {
  /** Schema version for forward-compat (`1` at J-GS.2.x first cut). */
  schema_version: number
  /** Rocket id (`meta.id`). */
  preset_id: string
  /** Which controller family this table belongs to. */
  controller_kind:
    | 'lqr'
    | 'three-loop'
    | 'three-loop-q-normalised'
    | 'h-infinity'
    | 'sliding-mode-control'
    | 'pid-cascade'
    | 'dynamic-inversion'
    | 'linear-mpc'
  /** Runtime default when the run wire omits `gain_schedule_enabled`. */
  runtime_default?: 'auto' | 'schedule' | 'static' | null
  runtime_default_reason?: string | null
  /** Mach axis (ascending; binary scheduler clamps below `[0]` and above `[-1]`). */
  mach_axis: number[]
  /** Altitude axis in metres (ascending; binary scheduler clamps). */
  altitude_axis_m: number[]
  /** `mach_axis.length` (echo so the UI doesn't recompute). */
  mach_count: number
  /** `altitude_axis_m.length` (echo). */
  altitude_count: number
  /** `mach_count * altitude_count` (echo — the full anchor list length). */
  anchor_count: number
  /** Anchors whose per-cell design converged. */
  success_count: number
  /** Anchors with `design_error != null` (yellow/amber cells in the UI). */
  failure_count: number
  /**
   * The Q / R / R-scale + grid knobs used by the design pass — the
   * record holds whatever the design tool recorded for this controller
   * (no enforced shape so future tuning knobs land without a wire bump).
   */
  design_params: Record<string, number | boolean | null>

  // ── Rule #37 derive-cache-verify marker ────────────────────────────
  /** Always `true` on a freshly derived table — `false` would indicate hand-edit drift. */
  derived: boolean
  /** ISO-8601 UTC timestamp of the design pass. */
  derived_at: string
  /** Build tool that produced the table (e.g. `tools/build_gain_schedule.py`). */
  derived_by: string
  /** Source files that fed the design (aero CSVs, mass YAML, etc.). */
  derived_from: string[]

  /** The grid of design points (row-major `i_mach * altitude_count + i_alt`). */
  anchors: GainTableAnchor[]
}

/**
 * Body for `POST /api/rockets/{id}/gain-table/regenerate`.
 *
 * Rule #14 cross-language parity — mirrors `GainTableRegenerateRequest`
 * in `gain_table_endpoints.py:92` field-for-field. The 3 REQUIRED
 * fields (`controller`, `mach_grid`, `altitude_grid_m`) match the
 * Pydantic declaration (`Field(...)` without a default); the 11
 * optional knobs fall back to the per-archetype defaults the design
 * tool ships when omitted.
 *
 * J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — pre-fix this interface
 * had EVERY field optional, the dialog had no controller picker, and
 * the regenerate POST landed `body.controller: Field required` (HTTP
 * 422) before any other override was inspected. F10 drift class. The
 * fix mirrors the Pydantic shape verbatim so the wizard CANNOT submit
 * a body the server will refuse — surfaced at the picker, not after
 * the HTTP round-trip.
 */
export interface GainTableRegenerateOverrides {
  /**
   * Controller family the regenerate run targets. REQUIRED — matches
   * the controller kind the rocket's `recommended_gnc.control.gain_table`
   * declares (Rule #18 physics-architecture coupling: regenerating an
   * LQR table for an H∞ rocket is meaningless and the server's
   * design pipeline rejects it).
   */
  controller:
    | 'lqr'
    | 'three-loop'
    | 'h-infinity'
    | 'sliding-mode-control'
    | 'pid-cascade'
  /**
   * Mach anchor grid for the 2-D scheduler. REQUIRED, strictly
   * ascending, min_length=1. Outside `PHYSICAL_ENVELOPE.yaml` bounds
   * the sandbox warns; `strict_physics_check=True` rejects with 422.
   */
  mach_grid: number[]
  /**
   * Altitude anchor grid (m, MSL). REQUIRED, strictly ascending,
   * min_length=1. Same validation contract as `mach_grid`.
   */
  altitude_grid_m: number[]
  // ── LQR / H∞ quadratic weights + discretisation ────────────────
  /** LQR / H∞ state weight on δθ. None ⇒ family default (Bryson §17). */
  q_attitude?: number
  /** LQR / H∞ state weight on ω. None ⇒ family default. */
  q_rate?: number
  /** LQR / H∞ actuator weight scaling (R = r_scale · I₃). None ⇒ family default. */
  r_scale?: number
  /** Discretisation step (s) for the per-anchor DARE solve. None ⇒ catalog default. */
  dt?: number
  // ── Three-loop pole-placement targets ──────────────────────────
  /** Inner-loop damping ratio target. None ⇒ default 0.7. */
  zeta_inner?: number
  /** Outer-loop crossover gain (rad/s). None ⇒ family default. */
  loop_gain?: number
  /** Inner/outer crossover separation factor. None ⇒ default 3.0. */
  split_ratio?: number
  // ── H∞ mixed-sensitivity weight ────────────────────────────────
  /** H∞ tracking-vs-disturbance trade-off. None ⇒ family default. */
  rho?: number
  // ── Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc) ───────────
  /** SMC sliding-manifold slope λ (1/s). None ⇒ default 10.0. */
  lambda_surface?: number
  /** SMC robust gain K as a fraction of moment authority. None ⇒ default 0.5. */
  k_frac?: number
  /** SMC reaching-law gain η as a fraction of pitch moment authority. None ⇒ default 0.3. */
  eta_frac?: number
  /** SMC boundary-layer thickness Φ (anti-chatter). None ⇒ default 1.0. */
  phi?: number
  // ── PID-cascade pole-placement targets (J-R-CTRL-1-WIRE-pid-cascade) ─
  /** PID inner rate-loop closed-loop damping ratio. None ⇒ default 0.7. */
  zeta_rate?: number
  /** PID rate-loop bandwidth as a multiple of ω_airframe. None ⇒ default 3.0. */
  rate_bw_factor?: number
  /** PID rate-loop bandwidth floor (rad/s). None ⇒ default 8.0. */
  rate_bw_min?: number
  /** PID rate-loop bandwidth ceiling (rad/s). None ⇒ default 80.0. */
  rate_bw_max?: number
  /** PID rate-to-attitude bandwidth separation. None ⇒ default 4.0. */
  loop_separation?: number
  /** PID rate-loop integral-zero separation. None ⇒ default 6.0. */
  integral_separation?: number
  // ── Shared actuator + LQR toggle ───────────────────────────────
  /** Actuator saturation envelope (deg). None ⇒ catalog default. */
  delta_max_deg?: number
  /** LQR-only Bryson §17 aero-coupling toggle. None ⇒ catalog default. */
  include_aero_stiffness?: boolean
  // ── Sandbox vs strict gate (R7.34) ─────────────────────────────
  /**
   * R7.34 sandbox philosophy. Default false — grids outside
   * `PHYSICAL_ENVELOPE.yaml` regenerate with a warning. Certification
   * pipeline sets true to recover the pre-J-R7.34 reject-on-violation
   * 422 behaviour.
   */
  strict_physics_check?: boolean
}

// ─────────────────────────────────────────────────────────────────────
// Endpoint bindings
// ─────────────────────────────────────────────────────────────────────

/**
 * `GET /api/rockets/{id}/gain-table` — fetch the JSON view of the
 * rocket's gain schedule (heatmap + per-cell editor).
 *
 * Errors (network outage, 404 for an unknown rocket, 500 for a server
 * fault) PROPAGATE — they are NOT collapsed to a sentinel. Callers that
 * want to treat "no table yet" as a UI-empty state should catch the
 * AxiosError explicitly and inspect `err.response?.status === 404`
 * (Rule #13 fail-loud — a real failure must never be laundered into a
 * silent null).
 */
export async function fetchGainTable(rocketId: string): Promise<GainTableJson> {
  const r = await api.get<GainTableJson>(
    `/rockets/${encodeURIComponent(rocketId)}/gain-table`,
  )
  return r.data
}

/**
 * `GET /api/rockets/{id}/gain-table.bin` — fetch the raw binary blob
 * (`GainTableHeader` + `GainTableAnchor[]` + CRC32 footer) the embedded
 * firmware loader and the deterministic replay tests consume.
 *
 * The UI MUST prefer `fetchGainTable` — this endpoint is here for
 * non-UI callers (firmware build pipeline, replay parity tests, future
 * WASM scheduler loader). Returns an `ArrayBuffer` so the caller can
 * memory-map it without an intermediate `Uint8Array` copy.
 */
export async function fetchGainTableBinary(
  rocketId: string,
): Promise<ArrayBuffer> {
  const r = await api.get<ArrayBuffer>(
    `/rockets/${encodeURIComponent(rocketId)}/gain-table.bin`,
    { responseType: 'arraybuffer' },
  )
  return r.data
}

/**
 * Body of `GET /api/rockets/{id}/gain-table/derived-grid`.
 *
 * The design Mach × altitude grid DERIVED from the rocket's aero tables
 * (§8) — the Mach knots the CSVs actually cover, ∩ the reachable operating
 * envelope. The Regenerate dialog renders this read-only instead of asking
 * the operator to type Mach values with no aerodynamic data behind them
 * (the founding defect: a Mach 0.5..3.0 literal on a rocket whose aero ends
 * at 1.0). `clipped_by` names WHY each axis stops where it does
 * (aero / envelope / mission). Rule #14 parity — mirrors the endpoint's
 * `FlightConditionGrid` projection.
 */
export interface DerivedGrid {
  preset_id: string
  mach_axis: number[]
  altitude_axis_m: number[]
  envelope: {
    mach_min: number
    mach_max: number
    altitude_min_m: number
    altitude_max_m: number
    altitude_datum: string
    clipped_by: string[]
  }
  aero_snapshot_sha256: string
  content_sha256: string
}

/**
 * `GET /api/rockets/{id}/gain-table/derived-grid` — the aero-derived
 * scheduling grid (§8 / §11.2). A rocket whose aero coverage cannot
 * support a grid surfaces as HTTP 422 with a by-name reason; the
 * AxiosError PROPAGATES (Rule #13 fail-loud) so the caller can show the
 * operator WHY the grid is unavailable rather than a fabricated wide grid.
 */
export async function fetchDerivedGrid(rocketId: string): Promise<DerivedGrid> {
  const r = await api.get<DerivedGrid>(
    `/rockets/${encodeURIComponent(rocketId)}/gain-table/derived-grid`,
  )
  return r.data
}

/**
 * `POST /api/rockets/{id}/gain-table/regenerate` — re-run the design
 * pass with optional sandbox-mode Q/R/grid overrides.
 *
 * Returns the freshly derived `GainTableJson` (server persists the
 * binary + JSON sidecar before responding so a subsequent `fetchGainTable`
 * sees the new table). Strict-mode protection (Rule #34): the server
 * rejects overrides outside `PHYSICAL_ENVELOPE.yaml` with HTTP 422; the
 * caller should let those propagate so the UI surfaces them.
 *
 * Empty `overrides` (default) re-runs with the per-archetype defaults
 * — that path is wired so the wizard's "Regenerate from aero" button
 * needs no body assembly.
 */
export async function regenerateGainTable(
  rocketId: string,
  overrides: GainTableRegenerateOverrides,
): Promise<GainTableJson> {
  // Rule #14 schema parity — `controller` is REQUIRED by the Pydantic
  // `GainTableRegenerateRequest` (no default). Making it required at
  // the TS boundary surfaces the missing pick at compile time instead
  // of at the HTTP 422 round-trip (J-GAIN-REGENERATE-CONTROLLER).
  // The regenerate path re-runs the full design pass (DARE solve / H∞
  // synthesis / three-loop fit per anchor) — minutes, not seconds — so it
  // gets the long-run timeout budget instead of the 10 s instance default.
  const r = await api.post<GainTableJson>(
    `/rockets/${encodeURIComponent(rocketId)}/gain-table/regenerate`,
    overrides,
    { timeout: LONG_RUN_TIMEOUT_MS },
  )
  return r.data
}

/**
 * J-GS.3.4 — `PUT /api/rockets/{id}/gain-table/cell`
 *
 * Persists a single per-cell edit from the GainCellEditor modal to the
 * rocket's gain_table.json sidecar + re-packs the binary (LQR/pid-cascade).
 * The edit carries the (i_mach, i_alt) grid coordinates + only the
 * controller-specific fields the operator edited. The server merges them
 * onto the existing anchor (last-write-wins per field).
 *
 * @req SR-DSN-GAIN-SCHEDULE-UI-002 Rule #14 Rule #16
 */
export async function saveGainTableCell(
  rocketId: string,
  edit: {
    i_mach: number
    i_alt: number
    K?: number[][]
    k_a?: number
    k_q?: number
    k_d?: number
    k_roll?: number
    A_K?: number[][]
    B_K?: number[][]
    C_K?: number[][]
    D_K?: number[][]
    smc_K?: [number, number, number]
    smc_Phi?: [number, number, number]
    smc_eta?: number
    pid_kp_rate_pitch?: number
    pid_ki_rate_pitch?: number
    pid_kd_rate_pitch?: number
    pid_kp_rate_yaw?: number
    pid_ki_rate_yaw?: number
    pid_kd_rate_yaw?: number
    pid_kp_rate_roll?: number
    pid_ki_rate_roll?: number
    pid_kd_rate_roll?: number
    pid_k_att_pitch?: number
    pid_k_att_yaw?: number
    pid_k_att_roll?: number
  },
): Promise<GainTableJson> {
  const r = await api.put<GainTableJson>(
    `/rockets/${encodeURIComponent(rocketId)}/gain-table/cell`,
    edit,
  )
  return r.data
}
