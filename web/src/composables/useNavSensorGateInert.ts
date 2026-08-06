/**
 * useNavSensorGateInert — shared sensor-matrix / nav-backend inert detector
 * (Rule #23 shared helper, J-STAGE3-CONSISTENCY.G7).
 *
 * Founded 2026-06-04 to close the F36-family UX-state handoff that Page 3.1
 * already warned about (since J-R7.9.4) but Page 3.2 stayed silent for the
 * converse direction. Pre-G7 visiting Page 3.2 first, picking truth/noisy,
 * then navigating to Page 3.1 (or never returning) let the operator spend
 * 10 minutes tuning sensor noise while every change was silently inert.
 *
 * The detector reads two Pinia stores and returns a single reactive flag:
 *
 *   `phaseMatrixInert = (≥ 1 GPS/Baro/Mag cell disabled in any phase)
 *                       AND (nav backend ∈ {truth, noisy})`
 *
 * The EKF/UKF/CKF estimators fuse discrete GPS/baro/mag measurements, so
 * dropping an aiding sensor in a phase changes the answer; the truth /
 * noisy navigation backends emit a full state every tick (no measurement
 * fusion), so a disabled aiding cell is inert for them. Cross-ref:
 *   `MOCK_DEBT::sensors-per-phase-gate-scope` (the deferred faithful
 *   per-phase model for the noisy/truth path).
 *
 * The composable centralises the heuristic so Page 3.1 + Page 3.2 (and
 * any future surface that wants to disclose the same combo) render the
 * SAME warning text by referencing the SAME boolean — drift between the
 * two pages would re-introduce the F36-on-UX-state class of bug Rule #41
 * (RULE41-EXT) was widened to cover.
 *
 * @req SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #23 Rule #41
 */
import { computed, type ComputedRef } from 'vue'
import { useGncStore } from '@/stores/useGncStore'
import type { NavigationBackend, SensorKind, SensorPhase } from '@/types/gnc'

// IMU is the strapdown propagation backbone — fused every phase by every
// nav backend (the C++ SensorPhaseMask only gates gps/baro/mag); the cell
// is locked in the UI and would never be a candidate for the inert check.
// Mirror of `Page31Sensors.vue::GATEABLE_SENSORS`.
const GATEABLE_SENSORS: readonly SensorKind[] = ['gps', 'baro', 'mag']
const PHASES: readonly SensorPhase[] = ['boost', 'coast', 'terminal']

// The 2 navigation backends that emit a full state every tick (no measurement
// fusion). Mirror of the backend SoT — drift between this constant and the
// C++ navigation registry would re-introduce the F36 silent-inert pattern.
const NON_FUSING_BACKENDS: readonly NavigationBackend[] = ['truth', 'noisy']

/**
 * Returns a reactive `Ref<boolean>` that is `true` iff the operator has
 * disabled at least one GPS/Baro/Mag cell in any phase on Page 3.1 AND the
 * navigation backend on Page 3.2 is `truth` or `noisy` (a non-fusing backend
 * that ignores the per-phase aiding-sensor gate).
 *
 * The composable does NOT trigger any side effect — it just reads from the
 * gnc draft. Both Page 3.1 and Page 3.2 mount it; the SAME boolean drives
 * the SAME amber warning block on both pages (symmetric disclosure).
 */
export function useNavSensorGateInert(): ComputedRef<boolean> {
  const gnc = useGncStore()
  return computed<boolean>(() => {
    const sensors = gnc.draft.sensors
    if (sensors == null) return false
    const backend = gnc.draft.navigation?.backend ?? null
    if (backend == null) return false
    if (!NON_FUSING_BACKENDS.includes(backend)) return false
    return PHASES.some((phase) =>
      GATEABLE_SENSORS.some((kind) => sensors.perPhase[phase]?.[kind] === false),
    )
  })
}

/**
 * Also exposes the resolved backend name so the warning text can mention
 * it explicitly ("...with the `truth` navigation backend..."). Returned
 * as a separate computed so consumers that only need the boolean don't
 * pay the extra reactivity cost.
 */
export function useNavSensorGateBackendName(): ComputedRef<string | null> {
  const gnc = useGncStore()
  return computed<string | null>(() => gnc.draft.navigation?.backend ?? null)
}

// Re-export the canonical sets so a test fixture or another composable can
// verify against the SAME definitions (Rule #14 tooling parity).
export const NAV_NON_FUSING_BACKENDS = NON_FUSING_BACKENDS
export const NAV_GATEABLE_SENSORS = GATEABLE_SENSORS
