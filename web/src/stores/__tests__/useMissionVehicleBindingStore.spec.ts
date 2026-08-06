import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { getVehicleExecutionAuthority } from '@/api/vehicles'
import { useMissionVehicleBindingStore } from '@/stores/useMissionVehicleBindingStore'

vi.mock('@/api/vehicles', () => ({
  getVehicleExecutionAuthority: vi.fn(),
}))

describe('useMissionVehicleBindingStore pinned authority errors', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('surfaces the server provenance reason instead of a generic HTTP 409', async () => {
    vi.mocked(getVehicleExecutionAuthority).mockRejectedValue({
      isAxiosError: true,
      message: 'Request failed with status code 409',
      response: {
        status: 409,
        data: {
          detail: {
            message: 'signed vehicle provenance verification failed',
            reason: "server_version changed: 'old' -> 'current'",
          },
        },
      },
    })

    const store = useMissionVehicleBindingStore()
    await store.loadPinnedRecord('signed-m397')

    expect(store.executionAuthority).toBeNull()
    expect(store.pinnedLoadError).toBe(
      "signed vehicle provenance verification failed (server_version changed: 'old' -> 'current')",
    )
  })
})
