import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import { fetchAeroStatus } from '../rockets'

function axios404(detail: unknown) {
  return {
    isAxiosError: true,
    message: 'Request failed with status code 404',
    response: { status: 404, data: { detail } },
  }
}

describe('fetchAeroStatus stage identity', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('passes the selected stage index on the wire', async () => {
    const payload = {
      rocket_id: 'rocket_canard_warhead_raj',
      stage_id: 'warhead',
      stage_index: 1,
      overall: 'catalog_ready',
      files: [],
      capabilities: [],
      advisory: null,
    }
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: payload })

    await expect(fetchAeroStatus(payload.rocket_id, 1)).resolves.toEqual(payload)
    expect(get).toHaveBeenCalledWith(
      '/rockets/rocket_canard_warhead_raj/aero-status',
      { params: { stage_index: 1 } },
    )
  })

  it('maps only a typed unknown rocket to the empty state', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(
      axios404({ reason: 'unknown_rocket', message: 'unknown rocket' }),
    )

    await expect(fetchAeroStatus('__missing__', 0)).resolves.toBeNull()
  })

  it('propagates invalid stage identity instead of laundering it to null', async () => {
    const error = axios404({
      reason: 'invalid_stage_index',
      message: 'unknown stage index 9',
      stage_index: 9,
      available_stage_count: 2,
    })
    vi.spyOn(api, 'get').mockRejectedValue(error)

    await expect(
      fetchAeroStatus('rocket_canard_warhead_raj', 9),
    ).rejects.toBe(error)
  })
})
