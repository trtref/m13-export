// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// launcher_contribution_card.spec.ts — J-MOC Phase 4.
//
// Tests the per-archetype derivation reference table + the
// LauncherContributionCard rendering paths (no-launcher fallback,
// pre-run preview, post-run realized values).
//
// Mounts the .vue component with stubbed Pinia stores so the
// projection logic can be exercised without a live backend.
//
// @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36

import { describe, expect, it, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import {
  RELEASE_EVENT_REFERENCE,
  missingArchetypes,
  releaseEventReferenceFor,
} from '@/composers/launcherDerivationReference'
import { LAUNCHER_ARCHETYPES } from '@/types/rocket'
import LauncherContributionCard from '@/components/wizard/launchers/LauncherContributionCard.vue'
import { useSimStore } from '@/stores/useSimStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'

// ---------------------------------------------------------------------------
// Reference-table coverage (the table is the parity contract with
// release_event.py + RELEASE_EVENT_DERIVATIONS.md).
// ---------------------------------------------------------------------------

describe('RELEASE_EVENT_REFERENCE — per-archetype coverage', () => {
  it('mentions every member of the canonical 10 archetypes', () => {
    expect(missingArchetypes(LAUNCHER_ARCHETYPES)).toEqual([])
  })

  it('free_body status is identity (Rule #20 ballistic baseline)', () => {
    expect(RELEASE_EVENT_REFERENCE.free_body.status).toBe('identity')
  })

  it('5 archetypes carry derived status: free_body identity + rail + tube + silo + canister_vls + (3 status types)', () => {
    const derived = LAUNCHER_ARCHETYPES.filter(
      (a) => RELEASE_EVENT_REFERENCE[a].status === 'derived',
    )
    expect(derived.sort()).toEqual(['canister_vls', 'rail', 'silo', 'tube'].sort())
  })

  it('5 archetypes carry pending status (J-GLB Phase 1 Part B owed)', () => {
    const pending = LAUNCHER_ARCHETYPES.filter(
      (a) => RELEASE_EVENT_REFERENCE[a].status === 'pending',
    )
    expect(pending.sort()).toEqual(
      ['aircraft_pylon', 'aircraft_rail', 'soft_tube', 'tel', 'tower'].sort(),
    )
  })

  it('every derived archetype has at least one non-null envelope bound', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const ref = RELEASE_EVENT_REFERENCE[a]
      if (ref.status !== 'derived') continue
      const e = ref.envelope
      const anyBound =
        e.exitVelocityMps ||
        e.tipOffOmegaRadS ||
        e.initialDispersionCepM ||
        e.releaseTimeS
      expect(anyBound).toBeTruthy()
    }
  })

  it('every pending archetype has all-null envelope (no fabricated bounds)', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const ref = RELEASE_EVENT_REFERENCE[a]
      if (ref.status !== 'pending') continue
      expect(ref.envelope.exitVelocityMps).toBeNull()
      expect(ref.envelope.tipOffOmegaRadS).toBeNull()
      expect(ref.envelope.initialDispersionCepM).toBeNull()
      expect(ref.envelope.releaseTimeS).toBeNull()
    }
  })

  it('every reference carries a non-empty citation + rationale (operator-readable)', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const ref = RELEASE_EVENT_REFERENCE[a]
      expect(ref.citation.length).toBeGreaterThan(0)
      expect(ref.rationale.length).toBeGreaterThan(20)
    }
  })

  it('rail envelope bounds match Carlucci §10 tactical-rail range', () => {
    const e = RELEASE_EVENT_REFERENCE.rail.envelope
    expect(e.tipOffOmegaRadS).toEqual([0.02, 0.15])
  })
})

describe('releaseEventReferenceFor — graceful for off-enum / null', () => {
  it('null archetype → unknown status with descriptive citation', () => {
    const ref = releaseEventReferenceFor(null)
    expect(ref.status).toBe('unknown')
    expect(ref.envelope.exitVelocityMps).toBeNull()
  })

  it('undefined archetype → unknown status', () => {
    expect(releaseEventReferenceFor(undefined).status).toBe('unknown')
  })

  it('stale name "rocket_pod" → unknown status, never throws', () => {
    const ref = releaseEventReferenceFor('rocket_pod')
    expect(ref.status).toBe('unknown')
    expect(ref.citation).toContain('rocket_pod')
  })

  it('valid name dispatches through the table', () => {
    expect(releaseEventReferenceFor('silo').status).toBe('derived')
    expect(releaseEventReferenceFor('tel').status).toBe('pending')
    expect(releaseEventReferenceFor('free_body').status).toBe('identity')
  })
})

// ---------------------------------------------------------------------------
// LauncherContributionCard — three rendering paths.
// ---------------------------------------------------------------------------

describe('LauncherContributionCard — rendering paths', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  function setArchetype(value: string | null) {
    const mission = useSimulationScenarioStore()
    if (!mission.draft.launchMode) {
      mission.draft.launchMode = { mode: 'ground' } as never
    }
    if (value == null) {
      mission.draft.launchMode!.launcher_type = undefined
    } else {
      mission.draft.launchMode!.launcher_type = value as never
    }
  }

  function setLauncherMetrics(metrics: {
    exit_velocity_mps: number
    tip_off_omega_rad_s: number
    initial_dispersion_cep_m: number
    release_time_s: number
  } | null) {
    const sim = useSimStore()
    sim.draft.verdict = (
      metrics == null
        ? { startedAt: 0, status: 'pass', telemetryId: null, launcher: null }
        : { startedAt: 0, status: 'pass', telemetryId: null, launcher: metrics }
    ) as never
  }

  it('renders the "no launcher" notice when launcher_type is unset', () => {
    setArchetype(null)
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    expect(wrapper.find('[data-testid="launcher-contribution-card-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="launcher-contribution-card"]').exists()).toBe(false)
  })

  it('renders the "no launcher" notice when launcher_type is free_body', () => {
    setArchetype('free_body')
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    expect(wrapper.find('[data-testid="launcher-contribution-card-empty"]').exists()).toBe(true)
  })

  it('PRE-RUN: non-free_body pick + null metrics → renders reference envelope only with — sentinels', () => {
    setArchetype('silo')
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    expect(wrapper.find('[data-testid="launcher-contribution-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="launcher-contribution-prerun-note"]').exists()).toBe(true)
    // All 4 rows present; metric values are — (no run yet)
    for (const key of ['exitVelocityMps', 'tipOffOmegaRadS', 'initialDispersionCepM', 'releaseTimeS']) {
      const row = wrapper.find(`[data-testid="launcher-contribution-row-${key}"]`)
      expect(row.exists()).toBe(true)
      expect(row.text()).toContain('—')
    }
  })

  it('PRE-RUN silo: reference envelope cells show numeric bounds (15..40 m/s for exit velocity)', () => {
    setArchetype('silo')
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    const envCell = wrapper.find('[data-testid="launcher-contribution-envelope-exitVelocityMps"]')
    expect(envCell.text()).toContain('15')
    expect(envCell.text()).toContain('40')
  })

  it('POST-RUN: metrics populated → realized values displayed alongside reference envelope', () => {
    setArchetype('silo')
    setLauncherMetrics({
      exit_velocity_mps: 25.3,
      tip_off_omega_rad_s: 0.041,
      initial_dispersion_cep_m: 87.5,
      release_time_s: 0.92,
    })
    const wrapper = mount(LauncherContributionCard)
    // pre-run note hidden because metrics is populated
    expect(wrapper.find('[data-testid="launcher-contribution-prerun-note"]').exists()).toBe(false)
    // metric values rendered
    const velRow = wrapper.find('[data-testid="launcher-contribution-row-exitVelocityMps"]')
    expect(velRow.text()).toContain('25.3')
    const omegaRow = wrapper.find('[data-testid="launcher-contribution-row-tipOffOmegaRadS"]')
    expect(omegaRow.text()).toContain('0.041')
    const cepRow = wrapper.find('[data-testid="launcher-contribution-row-initialDispersionCepM"]')
    expect(cepRow.text()).toContain('87.5')
  })

  it('PENDING archetype (tel): card renders with "derivation pending" status + no envelope bounds', () => {
    setArchetype('tel')
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    const status = wrapper.find('[data-testid="launcher-contribution-status"]')
    expect(status.text().toLowerCase()).toContain('pending')
    // every envelope cell is — because the pending status has all-null bounds
    for (const key of ['exitVelocityMps', 'tipOffOmegaRadS', 'initialDispersionCepM', 'releaseTimeS']) {
      const env = wrapper.find(`[data-testid="launcher-contribution-envelope-${key}"]`)
      expect(env.text()).toBe('—')
    }
  })

  it('citation chip text matches the table citation', () => {
    setArchetype('rail')
    setLauncherMetrics(null)
    const wrapper = mount(LauncherContributionCard)
    const citation = wrapper.find('[data-testid="launcher-contribution-citation"]')
    expect(citation.text()).toContain('Carlucci')
  })
})
