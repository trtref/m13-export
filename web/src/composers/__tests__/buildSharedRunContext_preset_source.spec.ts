// SPDX-License-Identifier: Apache-2.0
//
// J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
// vitest cases pinning `preset_source` emission on the
// Stage-2.10 server-run shared context.
//
// The Stage-2.10 lab path (`SimulationLabView` → embed run) reuses
// `buildSharedRunContext` to compose the wire payload from the
// wizard's vehicle + mission drafts. Pre-Lane-C3 this context
// carried the resolved `preset` id but NOT the channel that
// resolved it — so the Stage-2.10 audit boundary lost the same §54
// provenance the main /api/runs path now carries.
//
// Post-Lane-C3 the context mirrors `RunRequest.preset_source` so
// both run boundaries (main + embed) record the same provenance
// enum: 'operator-clone' for library-clone, 'family-default' for
// the family-default reset path. Scratch drafts emit neither field
// (legacy bit-exact for the no-preset path).
//
// @req SR-DSN-CLONESOURCE-AUDIT-001 Rule #54 Rule #67
import { describe, expect, it } from 'vitest'

import { buildSharedRunContext } from '../buildSharedRunContext'
import { freshVehicleDraft } from '@/types/vehicle'
import { freshSimulationScenarioDraft } from '@/types/simulationScenario'

function inputs(opts: { lineage?: 'library-clone' | 'family-default' | 'scratch'; rep?: string } = {}) {
  const draft = freshVehicleDraft()
  if (opts.lineage === 'library-clone') {
    draft.cloneSource = opts.rep ?? 'Qabthah1'
    draft.source = 'clone'
    draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: opts.rep ?? 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }
  } else if (opts.lineage === 'family-default') {
    draft.physicsLineage = {
      kind: 'family-default',
      representativeId: opts.rep ?? 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }
  }
  return {
    vehicleDraft: draft,
    signedVehicleId: null,
    missionDraft: freshSimulationScenarioDraft(),
  }
}

describe('buildSharedRunContext — preset_source mirror (J-CLONESOURCE C3)', () => {
  it("tags 'operator-clone' for the library-clone arm", () => {
    const ctx = buildSharedRunContext(inputs({ lineage: 'library-clone', rep: 'Qabthah1' }))
    expect(ctx.preset).toBe('Qabthah1')
    expect(ctx.preset_source).toBe('operator-clone')
  })

  it("tags 'family-default' for the family-default arm", () => {
    const ctx = buildSharedRunContext(inputs({ lineage: 'family-default', rep: 'Qabthah1' }))
    expect(ctx.preset).toBe('Qabthah1')
    expect(ctx.preset_source).toBe('family-default')
  })

  it('emits NEITHER field on the scratch arm (legacy bit-exact)', () => {
    const ctx = buildSharedRunContext(inputs({ lineage: 'scratch' }))
    expect(ctx.preset).toBeUndefined()
    expect(ctx.preset_source).toBeUndefined()
  })

  it('always pairs the preset id with the channel that resolved it', () => {
    const lib = buildSharedRunContext(inputs({ lineage: 'library-clone', rep: 'AIM-9 Lite' }))
    expect(lib.preset).toBe('AIM-9 Lite')
    expect(lib.preset_source).toBe('operator-clone')
    const fam = buildSharedRunContext(inputs({ lineage: 'family-default', rep: 'BrahMos' }))
    expect(fam.preset).toBe('BrahMos')
    expect(fam.preset_source).toBe('family-default')
  })
})
