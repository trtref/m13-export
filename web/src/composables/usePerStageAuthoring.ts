/**
 * Shared per-stage authoring logic for wizard pages 1.6 (Mass),
 * 1.7 (Aerodynamics), and 1.8 (Thermal).
 *
 * Provides the multi-stage / single-stage read/write plumbing so each
 * page only contains its own UI + domain helpers.
 *
 * @req SR-DSN-MULTISTAGE-MASS-001 SR-DSN-MULTISTAGE-AERO-001 SR-DSN-MULTISTAGE-THERMAL-001
 */
import { computed, ref } from 'vue'
import type { ComputedRef, Ref } from 'vue'
import { useVehicleStore } from '@/stores/useVehicleStore'

export function usePerStageAuthoring<T extends object>(
  fieldName: 'aerodynamics' | 'thermal' | 'massProperties',
): {
  multistage: ComputedRef<boolean>
  activeStageIdx: Ref<number>
  active: ComputedRef<T>
  stageAuthored: ComputedRef<boolean[]>
  patch: (p: Partial<T>) => void
} {
  const vehicle = useVehicleStore()

  const multistage = computed(() => vehicle.draft.stages.length >= 2)
  const activeStageIdx = ref(0)

  const active = computed<T>(() => {
    if (multistage.value) {
      const stage = vehicle.draft.stages[activeStageIdx.value]
      return ((stage as any)?.[fieldName] as T | null | undefined)
        ?? (vehicle.draft as any)[fieldName] as T
    }
    return (vehicle.draft as any)[fieldName] as T
  })

  const stageAuthored = computed(() =>
    vehicle.draft.stages.map((s) => (s as any)[fieldName] != null),
  )

  function patch(p: Partial<T>): void {
    if (multistage.value) {
      const nextStages = vehicle.draft.stages.map((s, i) =>
        i === activeStageIdx.value
          ? { ...s, [fieldName]: { ...((s as any)[fieldName] ?? active.value), ...p } }
          : s,
      )
      const rocketLevel = activeStageIdx.value === 0
        ? { ...(vehicle.draft as any)[fieldName]!, ...p }
        : (vehicle.draft as any)[fieldName]
      vehicle.update({ stages: nextStages, [fieldName]: rocketLevel } as any)
    } else {
      vehicle.update({ [fieldName]: { ...active.value, ...p } } as any)
    }
  }

  return { multistage, activeStageIdx, active, stageAuthored, patch }
}
