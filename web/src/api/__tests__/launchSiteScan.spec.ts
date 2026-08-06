import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api, RUN_TIMEOUT_MS } from '@/api/client'
import {
  scanLaunchSites,
  type LaunchSiteScanResponse,
} from '@/api/launchSiteScan'

beforeEach(() => vi.restoreAllMocks())

describe('launch-site scan wire', () => {
  it('forwards semantic footprint criteria and uses the long scan timeout', async () => {
    const response: LaunchSiteScanResponse = {
      criteria: {
        max_slope_deg: 10,
        ideal_slope_deg: 2,
        max_relief_m: 5,
        max_mask_deg: 3,
        mask_range_m: 3000,
        probe_spacing_m: 30,
        footprint_radius_m: 75,
        max_road_distance_m: 600,
        weight_slope: 0.35,
        weight_relief: 0.25,
        weight_mask: 0.2,
        weight_road_access: 0.2,
      },
      candidates: [],
      evaluated_count: 149,
      compliant_count: 0,
      excluded_count: 149,
      eligible_count: 0,
      terrain_unavailable_count: 0,
      terrain_source: 'SRTM1 / EGM96',
      exclusion_source: 'OpenStreetMap contributors',
      exclusion_source_mode: 'cache_fresh',
      exclusion_source_sha256: 'a'.repeat(64),
      exclusion_fetched_at: '2026-07-15T12:00:00Z',
      exclusion_feature_count: 42,
      advisory: true,
    }
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: response })

    await scanLaunchSites({
      center_lat_deg: 15.3694,
      center_lon_deg: 44.191,
      radius_m: 1500,
      footprint_radius_m: 75,
      max_road_distance_m: 600,
      azimuth_deg: 0,
    })

    expect(post).toHaveBeenCalledWith(
      '/design/launch-site-scan',
      expect.objectContaining({
        footprint_radius_m: 75,
        max_road_distance_m: 600,
        azimuth_deg: 0,
      }),
      { timeout: RUN_TIMEOUT_MS },
    )
  })
})
