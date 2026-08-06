// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// LaunchSiteScanOverlay — presentational contract for the launch-site
// suitability HUD (Stage 2.2). Verifies it renders the ranked candidate
// list, shows the compliant/total summary, guards the nullable crest
// (azimuth_mask) breakdown, and emits `select`/`close`.

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import LaunchSiteScanOverlay from '@/components/cesium/LaunchSiteScanOverlay.vue'
import type {
  LaunchSiteCandidate,
  SitingCriteria,
} from '@/api/launchSiteScan'

const criteria: SitingCriteria = {
  max_slope_deg: 10,
  ideal_slope_deg: 2,
  max_relief_m: 5,
  max_mask_deg: 3,
  mask_range_m: 3000,
  probe_spacing_m: 30,
  footprint_radius_m: 50,
  max_road_distance_m: 500,
  weight_slope: 0.35,
  weight_relief: 0.25,
  weight_mask: 0.2,
  weight_road_access: 0.2,
}

function candidate(
  over: Partial<LaunchSiteCandidate> = {},
): LaunchSiteCandidate {
  return {
    lat_deg: 24.5,
    lon_deg: 46.5,
    elevation_m: 612,
    slope_deg: 1.2,
    relief_m: 1.8,
    azimuth_mask_deg: 0.8,
    suitability: 92,
    compliant: true,
    terrain_available: true,
    terrain_evaluated: true,
    excluded: false,
    exclusion_categories: [],
    nearest_exclusion_distance_m: 250,
    nearest_road_distance_m: 120,
    road_accessible: true,
    reasons: [],
    ...over,
  }
}

function mountOverlay(candidates: LaunchSiteCandidate[]) {
  return mount(LaunchSiteScanOverlay, {
    props: {
      candidates,
      criteria,
      evaluatedCount: 40,
      compliantCount: candidates.filter((c) => c.compliant).length,
      excludedCount: candidates.filter((c) => c.excluded).length,
      eligibleCount: candidates.filter((c) => !c.excluded).length,
      terrainSource: 'SRTM1 / EGM96',
      exclusionSource: 'OpenStreetMap contributors',
      exclusionSourceMode: 'cache_fresh',
      exclusionSourceSha256: 'abcdef1234567890'.padEnd(64, '0'),
      exclusionFetchedAt: '2026-07-15T12:00:00Z',
      exclusionFeatureCount: 17,
      selectedIndex: null,
    },
  })
}

describe('LaunchSiteScanOverlay', () => {
  it('renders a ranked candidate per result', () => {
    const wrapper = mountOverlay([
      candidate({ suitability: 92 }),
      candidate({ suitability: 71, compliant: false }),
    ])
    expect(
      wrapper.find('[data-testid="launch-site-candidate-0"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="launch-site-candidate-1"]').exists(),
    ).toBe(true)
  })

  it('shows the compliant/total summary', () => {
    const wrapper = mountOverlay([
      candidate({ compliant: true }),
      candidate({ compliant: false }),
    ])
    const summary = wrapper.find('[data-testid="launch-site-scan-summary"]')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toContain('1')
    expect(summary.text()).toContain('40')
  })

  it('omits the crest breakdown when azimuth_mask_deg is null', () => {
    const wrapper = mountOverlay([candidate({ azimuth_mask_deg: null })])
    const row = wrapper.find('[data-testid="launch-site-candidate-0"]')
    expect(row.text()).not.toContain('Crest')
  })

  it('shows mapped road distance and access failure beside each candidate', () => {
    const wrapper = mountOverlay([
      candidate({
        compliant: false,
        nearest_road_distance_m: 740,
        road_accessible: false,
        reasons: ['nearest mapped access road 740 m away exceeds 500 m limit'],
      }),
    ])
    const row = wrapper.find('[data-testid="launch-site-candidate-0"]')
    expect(row.text()).toContain('Access road')
    expect(row.text()).toContain('740 m')
    expect(row.text()).toContain('exceeds 500 m limit')
    expect(row.attributes('aria-disabled')).toBe('true')
  })

  it('shows a localized missing-road state instead of hiding the criterion', () => {
    const wrapper = mountOverlay([
      candidate({
        compliant: false,
        nearest_road_distance_m: null,
        road_accessible: false,
        reasons: ['no mapped motor-vehicle access road in scan coverage'],
      }),
    ])
    expect(wrapper.find('[data-testid="launch-site-road-missing"]').text())
      .toContain('No mapped vehicle-access road')
  })

  it('emits select with the candidate index on click', async () => {
    const wrapper = mountOverlay([candidate(), candidate()])
    await wrapper
      .find('[data-testid="launch-site-candidate-1"]')
      .trigger('click')
    const events = wrapper.emitted('select')
    expect(events).toBeTruthy()
    expect(events![0][0]).toBe(1)
  })

  it('never emits select for a hard-excluded candidate', async () => {
    const wrapper = mountOverlay([
      candidate({
        compliant: false,
        excluded: true,
        terrain_available: false,
        terrain_evaluated: false,
        suitability: null,
        elevation_m: null,
        slope_deg: null,
        relief_m: null,
        exclusion_categories: ['water'],
        reasons: ['mapped water intersects candidate footprint (way/42)'],
      }),
    ])
    const row = wrapper.find('[data-testid="launch-site-candidate-0"]')
    await row.trigger('click')
    expect(wrapper.emitted('select')).toBeFalsy()
    expect(row.attributes('aria-disabled')).toBe('true')
    expect(row.text()).toContain('Hard exclusion')
    expect(row.text()).toContain('water / sea')
  })

  it('discloses mapped-exclusion provenance next to the result', () => {
    const wrapper = mountOverlay([candidate()])
    const provenance = wrapper.find(
      '[data-testid="launch-site-exclusion-provenance"]',
    )
    expect(provenance.text()).toContain('OpenStreetMap contributors')
    expect(provenance.text()).toContain('cache_fresh')
    expect(provenance.text()).toContain('17')
    expect(provenance.text()).toContain('abcdef123456')
  })

  it('emits close from the close button', async () => {
    const wrapper = mountOverlay([candidate()])
    await wrapper
      .find('[data-testid="launch-site-scan-close"]')
      .trigger('click')
    expect(wrapper.emitted('close')).toBeTruthy()
  })

  it('renders the empty state when no candidates were scored', () => {
    const wrapper = mountOverlay([])
    expect(
      wrapper.find('[data-testid="launch-site-scan-empty"]').exists(),
    ).toBe(true)
  })
})
