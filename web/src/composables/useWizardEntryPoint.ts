/**
 * Home-page pipeline maturity descriptor.
 *
 * The home stage table is the only live consumer. It derives the maturity of
 * each stage from authoritative Pinia state and leaves stages without a
 * browser-side store idle rather than fabricating progress (Rule #36).
 *
 * @req SR-DSN-HOME-ENTRYPOINT-001 Rule #36 Rule #94
 */
import { computed, type ComputedRef } from 'vue'

import { useVehicleStore } from '@/stores/useVehicleStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useGncStore } from '@/stores/useGncStore'
import { STAGES, type StageId } from '@/types/stages'

export type StageProgress = 'idle' | 'started' | 'signed'

export interface StageProgressEntry {
  id: StageId
  number: number
  state: StageProgress
}

export interface WizardEntryPoint {
  stageProgress: StageProgressEntry[]
}

export function useWizardEntryPoint(): ComputedRef<WizardEntryPoint> {
  const vehicle = useVehicleStore()
  const mission = useSimulationScenarioStore()
  const gnc = useGncStore()

  return computed<WizardEntryPoint>(() => ({
    stageProgress: STAGES.map((meta) => {
      let state: StageProgress = 'idle'

      switch (meta.id) {
        case 'vehicle':
          if (vehicle.signedAt) state = 'signed'
          else if (
            vehicle.draft.lastEditedAt ||
            vehicle.draft.name ||
            vehicle.draft.cloneSource ||
            vehicle.hasFrame ||
            vehicle.hasStages
          ) {
            state = 'started'
          }
          break

        case 'mission':
          if (mission.signedAt) state = 'signed'
          else if (
            mission.draft.lastEditedAt ||
            mission.hasMissionType ||
            mission.hasLaunchSite ||
            mission.hasTarget
          ) {
            state = 'started'
          }
          break

        case 'gnc': {
          const draft = gnc.draft
          if (
            draft.navigation !== null ||
            draft.control !== null ||
            draft.guidance !== null ||
            draft.sensors !== null
          ) {
            state = 'started'
          }
          break
        }

        default:
          state = 'idle'
      }

      return { id: meta.id, number: meta.number, state }
    }),
  }))
}
