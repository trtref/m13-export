/**
 * Pinia store — Stage-2 mission vehicle physics binding (J-GAP18).
 *
 * Owns the loaded `VehicleRecord` for `mission.draft.vehicleId` when it
 * differs from the live Stage-1 store, and exposes the shared
 * {@link resolveMissionVehiclePhysics} binding every Stage-2 page + the
 * Stage-4 run fingerprint must agree on (Rule #15 / #23 / #75).
 *
 * Also owns `ensureEarlyPin()` so the Rule #75 pin exists during pages
 * 2.1–2.6 (not only on Page 2.10 at sign time).
 */
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import {
  getVehicleExecutionAuthority,
  type VehicleExecutionAuthority,
} from '@/api/vehicles'
import {
  resolveMissionVehiclePhysics,
  type MissionVehiclePhysicsBinding,
} from '@/composers/missionVehiclePhysics'
import { formatRunErrorMessage } from '@/lib/runErrorMessage'
import { useSimulationScenarioStore } from './useSimulationScenarioStore'
import { useRocketStore } from './useRocketStore'
import { useVehicleStore } from './useVehicleStore'

export const useMissionVehicleBindingStore = defineStore(
  'missionVehicleBinding',
  () => {
    const executionAuthority = ref<VehicleExecutionAuthority | null>(null)
    const pinnedLoadError = ref<string | null>(null)
    const pinnedLoading = ref(false)
    let loadToken = 0

    const binding = computed<MissionVehiclePhysicsBinding>(() => {
      const mission = useSimulationScenarioStore()
      const vehicle = useVehicleStore()
      const rocket = useRocketStore()
      return resolveMissionVehiclePhysics({
        pinnedVehicleId: mission.draft.vehicleId,
        executionAuthority: executionAuthority.value,
        liveServerId: vehicle.serverId,
        liveSignedAt: vehicle.signedAt,
        liveDraft: vehicle.draft,
        rocketSelectedId: rocket.selectedId,
        rocketDefaultId: rocket.defaultRocketId,
      })
    })

    /**
     * When the live Stage-1 vehicle is signed and the mission has no pin
     * yet, write `mission.draft.vehicleId = vehicle.serverId` so pages
     * 2.1–2.6 already bind physics to the Rule #75 vehicle (not only
     * Page 2.10 at sign time).
     */
    function ensureEarlyPin(): void {
      const mission = useSimulationScenarioStore()
      const vehicle = useVehicleStore()
      if (mission.signedAt !== null) return
      if (mission.draft.vehicleId) return
      if (vehicle.signedAt === null || !vehicle.serverId) return
      mission.update({ vehicleId: vehicle.serverId })
    }

    async function loadPinnedRecord(id: string | null): Promise<void> {
      const token = ++loadToken
      pinnedLoadError.value = null
      if (!id) {
        executionAuthority.value = null
        pinnedLoading.value = false
        return
      }
      // Already cached.
      if (executionAuthority.value?.record.id === id) {
        pinnedLoading.value = false
        return
      }
      pinnedLoading.value = true
      try {
        const authority = await getVehicleExecutionAuthority(id)
        if (token !== loadToken) return
        executionAuthority.value = authority
      } catch (e: unknown) {
        if (token !== loadToken) return
        executionAuthority.value = null
        pinnedLoadError.value = formatRunErrorMessage(e)
      } finally {
        if (token === loadToken) pinnedLoading.value = false
      }
    }

    /** Call once from MissionWizardLayout — wires pin + fetch watches. */
    function startWatching(): () => void {
      const mission = useSimulationScenarioStore()
      const vehicle = useVehicleStore()

      const stopPin = watch(
        [
          () => vehicle.signedAt,
          () => vehicle.serverId,
          () => mission.signedAt,
          () => mission.draft.vehicleId,
        ],
        () => {
          ensureEarlyPin()
        },
        { immediate: true },
      )

      const stopLoad = watch(
        () => mission.draft.vehicleId,
        (id) => {
          void loadPinnedRecord(id)
        },
        { immediate: true },
      )

      return () => {
        stopPin()
        stopLoad()
      }
    }

    return {
      executionAuthority,
      pinnedLoadError,
      pinnedLoading,
      binding,
      ensureEarlyPin,
      loadPinnedRecord,
      startWatching,
    }
  },
)
