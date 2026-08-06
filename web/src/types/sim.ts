/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * Simulate draft — `sim_run.yaml` artifact built across Stage 4's 5-page
 * wizard (DESIGN_VISION §6).
 *
 * The wizard captures *run intent* (config + verdict). The actual telemetry
 * stream comes from the engine and lives in `sim_results.json` once a run
 * completes; that's persisted by the backend, not this draft.
 */
import {
  DEFAULT_INTEGRATION_FRAME,
  type IntegrationFrame,
} from "./simulationScenario";

export type Integrator = "rk4" | "rk45" | "dop853" | "fixed-euler";
/** System-owned default; rocket catalogs must never author this policy. */
export const DEFAULT_SIM_INTEGRATOR: Integrator = "rk4";
/** Mirror of the backend/C++ system-owned simulation step default. */
export const DEFAULT_SIM_DT_S = 0.01;
export type Preset = "baseline" | "monte-carlo" | "sensitivity" | "worst-case";
/**
 * Effective Earth-rotation physics, not merely the two legacy standalone
 * boolean flags. ECEF owns the full Coriolis + centrifugal combination.
 */
export type EarthRotationMode = "off" | "coriolis" | "full";
/**
 * Coupled ECEF Earth convention: gravity law plus its matching atmosphere-
 * altitude conversion. It remains one operator decision, never two knobs.
 */
export type RoundEarthGravityModel = "firing_frame_j2" | "wgs84_j2";
/** System/operator default; rocket catalogs must never author this policy. */
export const DEFAULT_ROUND_EARTH_GRAVITY_MODEL: RoundEarthGravityModel =
  "firing_frame_j2";

/**
 * Resolve the one truthful Earth-rotation state from the authoritative Earth
 * model plus the optional flat-NED supplemental choice.
 *
 * `ecef` always means full rotation physics. A stale persisted `off` or
 * `coriolis` value cannot make the UI or wire claim otherwise. Conversely,
 * `full` is not a valid standalone flat-NED request and resolves to `off`.
 */
export function resolveEarthRotationMode(
  integrationFrame: IntegrationFrame | null | undefined,
  requested: EarthRotationMode | null | undefined,
): EarthRotationMode {
  const frame = integrationFrame ?? DEFAULT_INTEGRATION_FRAME;
  if (frame === "ecef") return "full";
  return requested === "coriolis" ? "coriolis" : "off";
}

export interface RunConfigSpec {
  preset: Preset;
  integrator: Integrator;
  /** Fixed-step size, seconds. */
  dt_s: number;
  /** Total horizon, seconds. */
  end_time_s: number;
  /**
   * Earth-rotation apparent-acceleration mode confirmed in the GNC Live Lab.
   * Stage 4 Cinema auto-runs from this draft config, so this field is the
   * bridge that keeps the 3D simulation on the same physics setting.
   */
  earthRotationMode?: EarthRotationMode;
  /**
   * J2 field used by ECEF. Omitted resolves to
   * `DEFAULT_ROUND_EARTH_GRAVITY_MODEL`; ignored for explicit flat-NED.
   */
  roundEarthGravityModel?: RoundEarthGravityModel;
  /** Number of Monte-Carlo realisations (1 = single run). */
  monteCarloCount: number;
  /** RNG seed (null = nondeterministic). */
  seed: number | null;
  /** Toggle wind / atmosphere noise injection. */
  injectNoise: boolean;
  /**
   * J-R7.MC-RUN.3 — per-trial physical dispersion sigmas for Monte-Carlo mode.
   * All 0 ⇒ trials vary only by the seeker-noise seed. Sent to
   * /api/runs/montecarlo as MCDispersionsRequest (snake_case wire).
   */
  mcDispersions: {
    windSigmaMps: number;
    launchPitchSigmaDeg: number;
    launchHeadingSigmaDeg: number;
    massSigmaPct: number;
    cgSigmaM: number;
    aeroDragPct: number;
  };
}

// Source: shared/schemas/enums/status.yaml via tools/enum_codegen.py.
import type { RunStatus as _RunStatus } from "./enums/status.generated";
import type {
  AblationReport,
  AcceptanceReport,
  AeroReport,
  EnvelopeReport,
  GLoadReport,
  LauncherReleaseMetrics,
  MissReport,
  PropulsionReport,
  RcsReport,
  SeekerReport,
  SuccessReport,
  SpinReport,
  WindReport,
} from "@/api/sim";
export type RunStatus = _RunStatus;
export { RUN_STATUSES } from "./enums/status.generated";

export interface RunVerdict {
  status: RunStatus;
  startedAt: string | null;
  endedAt: string | null;
  /**
   * Human-readable failure reason — populated only when `status === 'fail'`
   * (network error, 4xx/5xx from `/api/runs`, validation rejection, …).
   * Stage 4 surfaces this in a banner so the operator knows the verdict is
   * a real failure, not a "soft pass" from a fallback. Empty / undefined on
   * pass / running.
   *
   * @req SR-SIM-FAIL-LOUD-001
   */
  error?: string | null;
  /**
   * Summary metrics — populated by the engine. Values are numbers, except the
   * miss KPI which is the string sentinel `'—'` when the run had no resolved
   * miss (no engagement target / no impact) so the KPI row is ALWAYS rendered
   * with an explicit "unavailable" marker rather than silently dropped
   * (J-R7.71, Rule #36 output provenance). Numeric consumers must `Number()`
   * the field they read.
   */
  kpis: Record<string, number | string>;
  /** True only when the backend confirms this result ran through the
   * strict-physics lane. Missing/false verdicts cannot be approved. */
  strictPhysicsCheck?: boolean;
  /**
   * R3.8.8 — Final TPS state when the run had ablation enabled.
   *
   * `null` on every legacy run; populated only when the simulator
   * actually attached an `AblationModel`. Stage 4 review surfaces
   * mass loss + recession + fraction remaining + burn-through alert
   * via `AblationReportPanel.vue`.
   */
  ablation?: AblationReport | null;
  /**
   * R3.8.9 — Final spin-stabilization state when the run was in
   * Spin mode. `null` for every fin / tvc / rcs run.
   */
  spin?: SpinReport | null;
  /**
   * R3.x — Variable-wind summary when the run had a wind profile.
   * `null` on legacy runs (no wind nodes supplied).
   */
  wind?: WindReport | null;
  /**
   * R3.x — G-load envelope summary. Populated on every run; the
   * `violated` records when `g_load_max` was set + exceeded.
   */
  gLoad?: GLoadReport | null;
  /**
   * Stage 2.7 structural-envelope (max-Q) + geofence evaluation summary.
   * Populated on every run; violations are reported without changing flight
   * phase or ending the run.
   *
   * @req SR-CONS-ENVELOPE-001 Rule #16 Rule #31 Rule #36
   */
  envelope?: EnvelopeReport | null;
  /**
   * J-AER-OVR — Aero consumption telemetry. Populated on every run
   * with the path the simulator actually used (`override` |
   * `catalog_csv` | `synthetic`) + the effective CA multiplier. Lets
   * Stage 4 render an audit block confirming the wizard's Page 1.7
   * selections were honoured.
   */
  aero?: AeroReport | null;
  /**
   * J-R3.7.4 — Propulsion-burn telemetry. Populated only when the
   * wizard sent a liquid / hybrid `propulsion_override` on the run.
   * `null` on legacy solid runs (the preset's CSV thrust curve was
   * used) so the Stage 4 PropulsionReportPanel hides itself.
   *
   * @req SR-PROP-WIRE-003
   */
  propulsion?: PropulsionReport | null;
  /**
   * J-R3.6.6 — Tactical-seeker performance summary. Populated only
   * when the wizard sent both `seeker_override` + `target_pose` so
   * the server's post-run analyser had something to walk. `null` on
   * every legacy run so the Stage 4 SeekerReportPanel hides itself.
   *
   * @req SR-SEE-WIRE-003
   */
  seeker?: SeekerReport | null;
  /**
   * J-R3.6.7 — Cold-gas RCS performance summary. Populated only when
   * the wizard sent `rcs_override` and the live-attached
   * `ColdGasRcsModel` ran alongside the simulator. `null` on legacy
   * runs so the Stage 4 RcsReportPanel hides itself.
   *
   * @req SR-RCS-WIRE-003
   */
  rcs?: RcsReport | null;
  /**
   * J-R7.62 — Launch-platform release diagnostics. Populated only when the
   * run attached a non-`free_body` launcher (Page 2.3 picker) AND it released
   * — exit velocity + tip-off rate + initial-dispersion CEP + release time.
   * `null` on free-body / no-launcher runs so the Stage 4.5
   * `LauncherReportPanel` hides itself. Controller-independent (unlike the
   * three-loop-gated acceptance report), closing the Page 2.3 Rule #31 L7 gap.
   *
   * @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
   */
  launcher?: LauncherReleaseMetrics | null;
  /**
   * J-R7.71-ACCEPT — Rule #17 controller-acceptance report (the 8 canonical
   * Jackson §VII metrics: rise / settling / overshoot / SS-error / cross-coupling /
   * gain-margin / phase-margin / cmd→motion lag). Populated only when the run's
   * controller has a wired acceptance loop model (today: `three-loop` — others
   * return `null` per MOCK_DEBT::acceptance-controller-coverage). `null` on
   * open-loop / unsupported-controller runs so the Stage 4.5
   * `AcceptanceReportPanel` hides itself.
   *
   * Computed on the canonical linear short-period airframe (the single Rule #34
   * approximation — see APPROXIMATION_REGISTRY::acceptance_three_loop), so the
   * numbers characterise the controller CLASS, not yet the specific vehicle
   * (MOCK_DEBT::acceptance-vehicle-airframe-derivation). Flows from
   * `RunResponse.acceptance` through `finalize`, mirroring the `launcher`
   * sidecar — previously only the Stage 4.6 Compare surface read it, so a
   * single run's acceptance was invisible until added to a Compare set.
   *
   * @req SR-DSN-ACCEPT-001 Rule #16 Rule #17 Rule #34 Rule #36
   */
  acceptance?: AcceptanceReport | null;
  /**
   * J-GNC-SURFACE Work B — Zarchan Ch.2/Ch.3 closest-point-of-approach
   * miss report. Populated from `RunResponse.miss` (already on the wire —
   * only `meta.missDistanceM` was previously plumbed, so the vertical
   * miss / accuracy gate / ToF gate were invisible). `null` on runs with
   * no engagement target so the Stage 4 miss panel hides itself (Rule #36).
   *
   * @req SR-DSN-KPI-TRUTH-001 Rule #16 Rule #17 Rule #36
   */
  miss?: MissReport | null;
  /**
   * J-GNC-SURFACE Work B — Stage 2.8 terminal-speed success gate. From
   * `RunResponse.success` (on the wire, never surfaced). `null` unless a
   * `min_terminal_velocity_mps` threshold was requested (Rule #36).
   *
   * @req Rule #16 Rule #36
   */
  success?: SuccessReport | null;
}

/**
 * Legacy per-run overrides retained for saved-scenario compatibility.
 * The retired Stage-4 editor no longer authors this slot; existing scenario
 * snapshots and comparison requests may still carry it.
 *
 * Precedence on the wire (useSimStore payload assembly, see ≈ line 913 /
 * 1141 / 1177 / runReq.strict_physics_check):
 *   operator override (this slot) > mission-derived value > Pydantic default
 *
 * Semantics for `undefined` vs `null` on the nullable fields:
 *   undefined → key absent → no override, fall through to the mission-
 *               derived value (or the Pydantic default for the toggle)
 *   null      → no override; fall through to the mission-derived value
 *   number    → saved explicit override (0 is a legitimate value for
 *               gLoadMax and successRadiusM)
 *
 * Omitted by design from this slot:
 *   `history_min_dt` — `audience: expert` in schemas.py (advanced
 *     output-rate knob, consumed by py_glue/tests/test_sim_runner_history.py
 *     and MCAP replay tooling — operators rarely tune it). See
 *     docs/system/EXPERT_PARAMS.yaml.
 */
export interface RunOverridesSpec {
  /** Qualification g-load limit (g earth). 0 = disabled; wire clamp [0, 200]. */
  gLoadMax?: number;
  /** Hit-declared radius (m); wire is Optional[float] ge=0. */
  successRadiusM?: number | null;
  /** Time-of-flight gate (s); wire is Optional[float] ge=0. */
  successTofS?: number | null;
  /** Strict-physics-check toggle. true ⇒ Rule #18 + #32 'error' warnings → HTTP 422. */
  strictPhysicsCheck?: boolean;
}

export interface SimDraft {
  config: RunConfigSpec | null;
  verdict: RunVerdict | null;

  // Reserved slots for the visual modes (Charts, Map, Cinema)
  charts: Record<string, unknown> | null;
  map: Record<string, unknown> | null;
  cinema: Record<string, unknown> | null;

  /** Saved-scenario compatibility; null lets the mission-derived chain win. */
  runOverrides: RunOverridesSpec | null;

  createdAt: string | null;
  lastEditedAt: string | null;
}

export function freshSimDraft(): SimDraft {
  return {
    config: null,
    verdict: null,
    charts: null,
    map: null,
    cinema: null,
    runOverrides: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

// ── Wizard pages ─────────────────────────────────────────────────────────────

export interface SimPageMeta {
  slug: string;
  routeName: string;
  number: string;
  title: string;
  shortLabel: string;
  hint: string;
  alwaysAccessible?: boolean;
}

// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — SSOT trimmed to Cinema only.
//
// Pre-hard-delete this listed 6 entries (run/charts/map/cinema/review/
// compare) — the legacy 4-step Simulate wizard. J-STAGE4-LIVE.1-3
// collapsed Stage 4 to Cinema:
//   * Run features (preset picker, MC trigger, termination panel) moved
//     into the GNC Live Lab `GncMonteCarloPanel` + the existing
//     auto-run-on-Cinema-mount handler.
//   * Charts/Map visualisations migrated into the Live Lab live
//     comparison panel (single physics engine — Rule #85 / Rule #51).
//   * Review's strict sign-off moved to Stage 5 Verify (J-PIPELINE.G6
//     architectural correction — Rule #75 + Rule #87 certification chain).
//   * Compare features moved into the Live Lab scenario overlay surface.
//
// The 5 retired slugs (run/charts/map/review/compare) become explicit
// redirect routes in `web/src/router/index.ts::simLegacyRedirects` for
// deep-link parity (Rule #20), but they no longer appear here because
// nothing iterates them as a wizard surface anymore. Cinema is the
// canonical hero page.
export const SIM_PAGES: readonly SimPageMeta[] = Object.freeze([
  {
    slug: "cinema",
    routeName: "stage.simulate.cinema",
    number: "4.4",
    title: "Cinema",
    shortLabel: "Cinema",
    hint: "X-Plane-like cinematic replay with HUD — auto-runs the official run on mount.",
    alwaysAccessible: true,
  },
] as const);

export const SIM_PAGE_BY_SLUG: Readonly<Record<string, SimPageMeta>> =
  Object.freeze(
    Object.fromEntries(SIM_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      SimPageMeta
    >,
  );
