// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import type { BatchCellResult } from '@/api/batch'
import CepHeatmap from '@/components/verify/CepHeatmap.vue'

function cell(
  launchAltitudeM: number,
  fraction: number,
  targetRangeM: number,
): BatchCellResult {
  return {
    rocket_id: 'Qabthah1',
    mode: 'CATALOG_REFERENCE',
    n_runs: 50,
    n_success: 50,
    success_rate: 1,
    cep_50_m: 1,
    cep_90_m: 2,
    cep_99_m: 3,
    miss_max_m: 4,
    miss_mean_m: 1.5,
    range_bias_m: null,
    cross_bias_m: null,
    wall_time_s: 1,
    passed: true,
    failure_reasons: [],
    execution_source: 'canonical_run_pipeline',
    request_fingerprint_sha256: 'a'.repeat(64),
    radial_miss_p50_m: 1,
    radial_miss_p90_m: 2,
    radial_miss_p99_m: 3,
    target_range_m: targetRangeM,
    target_cross_m: 0,
    target_altitude_m: 0,
    range_fraction: fraction,
    envelope_max_range_m: 4000,
    launch_altitude_m: launchAltitudeM,
    launch_altitude_kind: 'ground_site_msl',
    launch_ground_reference_altitude_msl_m: launchAltitudeM,
    altitude_envelope_sha256: 'a'.repeat(64),
    launch_latitude_deg: launchAltitudeM === 0 ? 10 : 30,
    launch_longitude_deg: launchAltitudeM === 0 ? 20 : 40,
    atmosphere_profile_id: 'test_atmosphere',
    launch_site_id: launchAltitudeM === 0 ? 'low' : 'high',
  }
}

describe('CepHeatmap multi-range identity', () => {
  it('keeps each target range in a distinct mandatory cell', () => {
    const wrapper = mount(CepHeatmap, {
      props: {
        rocketIds: ['Qabthah1'],
        modes: ['CATALOG_REFERENCE'],
        launchAltitudes: [0, 2000],
        rangeFractions: [0.25, 0.5, 0.75, 0.9],
        cells: [cell(0, 0.25, 1000), cell(2000, 0.9, 3600)],
        cepMaxM: 15,
      },
    })

    expect(wrapper.text()).toContain('2/8 cells')
    expect(
      wrapper
        .get('[data-testid="heatmap-cell-Qabthah1-CATALOG_REFERENCE-0-0.25"]')
        .text(),
    ).toContain('1000 m')
    expect(
      wrapper
        .get('[data-testid="heatmap-cell-Qabthah1-CATALOG_REFERENCE-0-0.5"]')
        .text(),
    ).toContain('50% envelope')
    expect(
      wrapper
        .get('[data-testid="heatmap-cell-Qabthah1-CATALOG_REFERENCE-2000-0.9"]')
        .text(),
    ).toContain('3600 m')
  })

  it('labels carrier release altitude as AGL instead of ground-site MSL', () => {
    const airCell = cell(6000, 0.25, 1000)
    airCell.launch_altitude_kind = 'air_release_agl'
    airCell.launch_site_id = 'sanaa_air_release_reference'
    const wrapper = mount(CepHeatmap, {
      props: {
        rocketIds: ['Qabthah1'],
        modes: ['CATALOG_REFERENCE'],
        launchAltitudes: [6000],
        rangeFractions: [0.25],
        cells: [airCell],
        cepMaxM: 15,
      },
    })

    expect(wrapper.text()).toContain('6000 m AGL release')
    expect(wrapper.text()).not.toContain('6000 m MSL')
  })
})
