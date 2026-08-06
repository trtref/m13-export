import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { getRecordedLaunchPose } from '@/api/gcs'

describe('getRecordedLaunchPose', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('uses the dedicated recorded diagnostic endpoint without expected-run input', async () => {
    const payload = {
      available: true,
      reason: null,
      flight_id: 'flight-a',
      sample_index: 3,
      sample_time_s: 0.15,
      heading_deg: 127,
      pitch_deg: 34,
      roll_deg: -12,
      speed_m_s: 186,
      release_vector_ned_m_s: { north_m_s: -92.4, east_m_s: 137.8, down_m_s: -84.1 },
      release_vector_reason: null,
      provenance: 'hardware' as const,
      derivation: 'recorded NED components',
    }
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: payload })
    await expect(getRecordedLaunchPose('flight-a')).resolves.toEqual(payload)
    expect(get).toHaveBeenCalledWith('/gcs/flights/flight-a/diagnostics/launch-pose')
  })
})
