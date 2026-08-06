/**
 * useNoiseMultiplierInert — shared "stress sweep slider inert under nav
 * backend" detector (Rule #23 shared helper, J-R7.D1-NOISE-MULT).
 *
 * Founded 2026-06-05 by the user's D1 "Schrödinger backend" audit. The Page
 * 3.1 "Quick stress sweep" (`sensors.noiseMultipliers.{imu,gps,baro,mag}`)
 * scales per-sensor sigmas at runtime, but WHICH ones reach the C++ sigmas
 * depends silently on the Page 3.2 navigation backend choice:
 *
 *   * noisy backend           consumes imu + gps + mag (mag via the proxy
 *                             sig_quat_noise). The `baro` slider is INERT —
 *                             NoisyTruthConfig has no sig_baro_noise field
 *                             (see truth_navigation.cpp:74-149).
 *   * ekf15 / ekf22           consume imu + gps + baro + mag through the
 *                             chip-aware EKF measurement-noise path.
 *   * ukf15 / ckf15           consume imu + gps + baro; mag is INERT because
 *                             those wrappers have no magnetometer fusion.
 *   * truth                   consumes NOTHING — `TruthNavigation(...)` has
 *                             no noise model to scale.
 *
 * Pre-fix an operator who set `mag = 5x` with the default `ekf15` backend
 * got NO indication: the slider moved, the run completed, the certification
 * audit row claimed a "GNC tuning sensitivity sweep" — but the run was
 * effectively `mag = 1x`. F36-on-UX-state (Rule #41 RULE41-EXT) instance,
 * mirror of the G7 sensor-matrix ↔ nav-backend pattern.
 *
 * The composable centralises the (slider × backend → inert) heuristic so
 * Page 3.1 (per-slider disable + tooltip + warning summary) and Page 3.2
 * (mirror warning under the active navigation selector) read the SAME boolean — drift
 * between the two pages would re-introduce the F36-on-UX-state class of
 * bug Rule #41 (RULE41-EXT) was widened to cover.
 *
 * Server-side parity: `py_glue/m13_py/server/_warnings.py::
 * collect_multiplier_inert_warnings()` emits the same decision per backend
 * class — `test_run_endpoint_multiplier_inert.py` pins the wire matrix.
 *
 * @req SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #23 Rule #41
 */
import { computed, type ComputedRef } from "vue";
import { useGncStore } from "@/stores/useGncStore";
import type { SensorKind } from "@/types/gnc";

// The 4 stress-sweep sliders on Page 3.1. Mirror of `SENSOR_KINDS` (from
// the generated enum) — kept as a typed constant so the inert detector is
// closed-set and a future 5th slider must explicitly join here AND in the
// server-side `_SLIDER_TO_WIRE_KEYS` mapping (drift-resistant).
const STRESS_SWEEP_SLIDERS: readonly SensorKind[] = [
  "imu",
  "gps",
  "baro",
  "mag",
] as const;

// Backend → set of sliders the runtime ACTUALLY scales. Mirror of the
// `_NOISY_BACKEND_KEYS` / `_EKF_BACKEND_KEYS` matrix in
// `py_glue/m13_py/server/_warnings.py` (kept close in spirit; the test
// `test_multiplier_inert_consumed_matrix.py` pins both sides agree).
//   * `truth` — empty (no noise model)
//   * `noisy` — imu / gps / mag (mag is the proxy on sig_quat_noise)
//   * `ekf15 / ekf22` — imu / gps / baro / mag
//   * `ukf15 / ckf15` — imu / gps / baro (no mag fusion surface)
//   * other (factor-graph / mht / chain) — not runnable as primary nav, so
//     we never enter the inert check; treated as "consumes everything" so
//     no warning fires for an unsupported pick.
const BACKEND_CONSUMED: Readonly<Record<string, readonly SensorKind[]>> = {
  truth: [],
  noisy: ["imu", "gps", "mag"],
  ekf15: ["imu", "gps", "baro", "mag"],
  ekf22: ["imu", "gps", "baro", "mag"],
  ukf15: ["imu", "gps", "baro"],
  ckf15: ["imu", "gps", "baro"],
};

/** Public type — the inert report consumed by Page 3.1 + Page 3.2 + tests. */
export interface NoiseMultiplierInertReport {
  /** `true` iff ≥ 1 non-identity slider is inert for the picked backend. */
  readonly hasInertSliders: boolean;
  /** Inert slider ids, sorted alphabetically (deterministic — Rule #20). */
  readonly inertSliderIds: readonly SensorKind[];
  /** Sliders the operator moved that ARE consumed (for the warning text). */
  readonly consumedSliderIds: readonly SensorKind[];
  /** Backend name as the operator picked it (for the warning + tooltip). */
  readonly backendName: string | null;
  /** Recommended backends to apply the inert sliders, sorted. */
  readonly recommendedBackends: readonly string[];
  /** Stable reason tag mirroring the server collector (Rule #14 parity). */
  readonly reason:
    | "noisy_backend_ignores_baro_multiplier"
    | "ekf_backend_ignores_unavailable_sensor_multipliers"
    | "truth_backend_has_no_noise_model"
    | null;
}

const EMPTY_REPORT: NoiseMultiplierInertReport = {
  hasInertSliders: false,
  inertSliderIds: [],
  consumedSliderIds: [],
  backendName: null,
  recommendedBackends: [],
  reason: null,
};

/**
 * Returns a reactive report describing which stress-sweep sliders the
 * operator moved that the picked backend will IGNORE at runtime.
 *
 * Skipped (returns `EMPTY_REPORT`) when:
 *   * `sensors == null` (defensive — wizard fresh start before Page 3.1
 *     was visited); same defensive guard pattern as `useNavSensorGateInert`.
 *   * `sensors.mode === 'ideal'` (every slider is disabled in ideal mode —
 *     mirrors the existing Page 3.1 `:disabled="sensors.mode === 'ideal'"`).
 *   * `backend == null` (no Page 3.2 pick yet).
 *   * Every non-identity slider IS consumed (the operator's intent matches
 *     what the runtime will do).
 *
 * The detector reads from the gnc draft only — no side effects, no API
 * calls. Both Page 3.1 and Page 3.2 mount it; the SAME boolean drives the
 * SAME warning on both pages (Rule #41 symmetric disclosure).
 */
export function useNoiseMultiplierInert(): ComputedRef<NoiseMultiplierInertReport> {
  const gnc = useGncStore();
  return computed<NoiseMultiplierInertReport>(() => {
    const sensors = gnc.draft.sensors;
    if (sensors == null) return EMPTY_REPORT;
    if (sensors.mode === "ideal") return EMPTY_REPORT;
    const backend = gnc.draft.navigation?.backend ?? null;
    if (backend == null) return EMPTY_REPORT;

    // What the operator MOVED (non-identity, finite). An untouched slider
    // at 1.0 is a non-event — warning would be noise (mirror of the
    // server-side `_non_identity_keys` filter).
    const moved: SensorKind[] = [];
    for (const slider of STRESS_SWEEP_SLIDERS) {
      const v = sensors.noiseMultipliers[slider];
      if (v == null) continue;
      if (!Number.isFinite(v)) continue;
      if (Math.abs(v - 1.0) <= 1e-9) continue;
      moved.push(slider);
    }
    if (moved.length === 0) return EMPTY_REPORT;

    // What the picked backend WILL consume of the moved set.
    const consumedBySet = BACKEND_CONSUMED[backend];
    if (consumedBySet === undefined) return EMPTY_REPORT; // unrunnable pick
    const consumedSet = new Set(consumedBySet);
    const inert: SensorKind[] = [];
    const consumed: SensorKind[] = [];
    for (const s of moved) {
      if (consumedSet.has(s)) consumed.push(s);
      else inert.push(s);
    }
    if (inert.length === 0) return EMPTY_REPORT; // operator intent satisfied

    // Per-backend reason + recommended fix (mirror of the server reasons).
    let reason: NoiseMultiplierInertReport["reason"];
    let recommended: string[];
    if (backend === "noisy") {
      reason = "noisy_backend_ignores_baro_multiplier";
      recommended = ["ckf15", "ekf15", "ekf22", "ukf15"];
    } else if (
      backend === "ekf15" ||
      backend === "ekf22" ||
      backend === "ukf15" ||
      backend === "ckf15"
    ) {
      reason = "ekf_backend_ignores_unavailable_sensor_multipliers";
      recommended = ["ekf15", "ekf22", "noisy"];
    } else if (backend === "truth") {
      reason = "truth_backend_has_no_noise_model";
      recommended = ["ckf15", "ekf15", "ekf22", "noisy", "ukf15"];
    } else {
      return EMPTY_REPORT;
    }

    return {
      hasInertSliders: true,
      inertSliderIds: inert.sort(),
      consumedSliderIds: consumed.sort(),
      backendName: backend,
      recommendedBackends: recommended,
      reason,
    };
  });
}

/**
 * Per-slider inert predicate — returned as a function so a `v-for` template
 * can ask `:disabled="isInertForBackend(s.id)"` without re-running the full
 * detector for each slider. Internally reads the cached report once.
 */
export function useNoiseMultiplierInertForSlider(): ComputedRef<
  (kind: SensorKind) => boolean
> {
  const report = useNoiseMultiplierInert();
  return computed(() => {
    const inertSet = new Set(report.value.inertSliderIds);
    return (kind: SensorKind) => inertSet.has(kind);
  });
}

// Re-export the canonical sets so a test fixture or another composable can
// verify against the SAME definitions (Rule #14 tooling parity).
export const NOISE_MULTIPLIER_STRESS_SWEEP_SLIDERS = STRESS_SWEEP_SLIDERS;
export const NOISE_MULTIPLIER_BACKEND_CONSUMED = BACKEND_CONSUMED;
export { NAVIGATION_BACKENDS } from "@/types/enums/gnc.generated";
export type { NavigationBackend } from "@/types/gnc";
