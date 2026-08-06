// SPDX-License-Identifier: Apache-2.0
//
// Finding #3 closure (Rule #13 + #15) — the review YAML preview / download is
// a human-readable projection of the draft, NOT the signed artifact bytes
// (the sealed truth is the server-canonical record + its SHA-256). These
// tests lock the provenance banner:
//
//   * it is OPT-IN, so the existing completeness / canard specs (which call
//     the serializers with one arg + `parse()` the body) keep seeing the
//     unchanged YAML;
//   * when the wizard passes provenance the banner declares PREVIEW + the
//     sealed/unsigned status, and the body still parses (the banner is a
//     `#` comment a YAML parser ignores).
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #15
import { describe, expect, it } from 'vitest'
import yaml from 'js-yaml'

import { wizardYamlProvenanceHeader } from '../wizard-yaml'
import { vehicleDraftToYaml } from '../vehicle-yaml'
import { missionDraftToYaml } from '../mission-yaml'
import { freshVehicleDraft } from '@/types/vehicle'
import { freshSimulationScenarioDraft } from '@/types/simulationScenario'

const parse = (s: string): Record<string, unknown> =>
  yaml.load(s) as Record<string, unknown>

describe('wizardYamlProvenanceHeader', () => {
  it('declares SEALED + the hash when signed', () => {
    const h = wizardYamlProvenanceHeader({
      artifact: 'vehicle',
      signedHash: 'abc123def0',
      signedAt: '2026-05-29T00:00:00Z',
    })
    expect(h).toContain('# PREVIEW')
    expect(h).toContain('SEALED')
    expect(h).toContain('abc123def0')
    // The whole point of finding #3 — the file must say it is NOT the bytes.
    expect(h).toContain('NOT these bytes')
  })

  it('declares UNSIGNED when no hash is present', () => {
    const h = wizardYamlProvenanceHeader({ artifact: 'mission' })
    expect(h).toContain('UNSIGNED')
    expect(h).not.toContain('SEALED')
  })
})

describe('vehicleDraftToYaml provenance (finding #3)', () => {
  it('omits the banner when no provenance is passed (body unchanged for parsers)', () => {
    const out = vehicleDraftToYaml(freshVehicleDraft())
    expect(out).not.toContain('# PREVIEW')
    expect(() => parse(out)).not.toThrow()
  })

  it('prepends the banner + sealed hash when provenance is passed; body still parses', () => {
    const draft = freshVehicleDraft()
    draft.name = 'Qabthah1'
    const out = vehicleDraftToYaml(draft, {
      artifact: 'vehicle',
      signedHash: 'deadbeefca',
      signedAt: null,
    })
    expect(out).toContain('# PREVIEW')
    expect(out).toContain('deadbeefca')
    // The `#` comment is ignored by the parser — the body round-trips intact.
    expect(parse(out).name).toBe('Qabthah1')
  })

  it('marks UNSIGNED when signedHash is null', () => {
    const out = vehicleDraftToYaml(freshVehicleDraft(), {
      artifact: 'vehicle',
      signedHash: null,
    })
    expect(out).toContain('UNSIGNED')
  })
})

describe('missionDraftToYaml provenance (finding #3)', () => {
  it('omits the banner without provenance', () => {
    expect(missionDraftToYaml(freshSimulationScenarioDraft())).not.toContain('# PREVIEW')
  })

  it('prepends the banner with provenance and stays parseable', () => {
    const out = missionDraftToYaml(freshSimulationScenarioDraft(), {
      artifact: 'mission',
      signedHash: 'cafef00d12',
    })
    expect(out).toContain('# PREVIEW')
    expect(out).toContain('cafef00d12')
    expect(() => parse(out)).not.toThrow()
  })
})
