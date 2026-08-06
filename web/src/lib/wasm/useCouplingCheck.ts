/**
 * useCouplingCheck — reactive cross-stage coupling checker (N7, SR-UX-041).
 *
 * Calls WASM `check_couplings(vehicle, mission, gnc)` and returns a
 * reactive list of CouplingViolation objects, plus computed counts by
 * severity.
 */
import { ref, computed, type Ref } from 'vue'
import { getJihadCore } from './jihad-core'
import type { DesignSpec, MissionSummary, GncSummary, CouplingViolation } from './types'
import { Severity } from './types'

export function useCouplingCheck() {
  const violations: Ref<CouplingViolation[]> = ref([])

  const errorCount = computed(() =>
    violations.value.filter(v => v.severity === Severity.Error).length,
  )
  const warnCount = computed(() =>
    violations.value.filter(v => v.severity === Severity.Warn).length,
  )
  const infoCount = computed(() =>
    violations.value.filter(v => v.severity === Severity.Info).length,
  )

  /** Re-run the coupling check with updated inputs. */
  async function check(
    vehicle: DesignSpec,
    mission: MissionSummary,
    gnc: GncSummary,
  ) {
    try {
      const core = await getJihadCore()
      violations.value = core.check_couplings(vehicle, mission, gnc) as CouplingViolation[]
    } catch {
      // WASM not yet loaded — clear violations
      violations.value = []
    }
  }

  return { violations, errorCount, warnCount, infoCount, check }
}
