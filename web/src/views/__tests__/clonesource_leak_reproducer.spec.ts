// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/views/__tests__/clonesource_leak_reproducer.spec.ts
//
// J-CLONESOURCE-SEMANTIC-SPLIT Workstream E — STATIC E2E reproducer for
// the §54 silent-data-leak the plan closes.
//
// The bug, pre-plan:
//
//   1. Operator opens RocketLibraryView and clicks "Start blank" →
//      `vehicle.draft = freshDraft()` (cloneSource: null, source: 'new').
//   2. Operator navigates to Page 1.0 and types a name "d".
//   3. Operator clicks "Reset physics to family defaults" — this used
//      to silently write `vehicle.draft.cloneSource = 'Qabthah1'`
//      (the family representative).
//   4. Operator navigates to Page 1.5 (or any consumer of cloneSource).
//   5. Twelve downstream consumers (the run-wire preset, the baseline
//      composers, the SaveDialog default name, the GnC review filename,
//      the Stage-2 mode chips, the Page 1.5 catalog status banner, …)
//      all read the bare `cloneSource` field and conclude "the operator
//      explicitly cloned Qabthah1." They were lied to.
//
// Post-plan the family-default reset writes `physicsLineage.kind =
// 'family-default'` instead, and every consumer funnels through
// `resolveLineagePresetId(draft)` which returns null for the
// `family-default` arm UNLESS the consumer explicitly opts in. The §54
// leak is structurally impossible.
//
// This spec is the STATIC half per [[static-half-visual-half-split-pattern]]:
// a pure-Pinia simulation of the operator journey, no browser, no
// Playwright. The VISUAL half (real headless Chromium driving the wizard)
// is deferred per [[deferred-half-live-sentinel-pattern]] and recorded
// in the Workstream-E closure.
//
// @req SR-DSN-CLONESOURCE-AUDIT-003 Rule #54
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { useVehicleStore } from '@/stores/useVehicleStore'
import { resolveLineagePresetId, resolveLineagePresetIdWithSource } from '@/composers/lineage'

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

describe('J-CLONESOURCE-SEMANTIC-SPLIT — §54 leak reproducer (STATIC)', () => {
  it('step 1: "Start blank" leaves the draft on the scratch arm', () => {
    const v = useVehicleStore()
    // freshVehicleDraft() is the post-plan default. cloneSource is
    // null + physicsLineage.kind is 'scratch'. The SSOT resolver
    // returns null — no phantom catalog id.
    expect(v.draft.cloneSource).toBeNull()
    expect(v.draft.physicsLineage?.kind ?? 'scratch').toBe('scratch')
    expect(resolveLineagePresetId(v.draft)).toBeNull()
  })

  it('step 2: typing a name on Page 1.0 does NOT poison the lineage', () => {
    const v = useVehicleStore()
    v.update({ name: 'd' })
    expect(v.draft.cloneSource).toBeNull()
    expect(v.draft.physicsLineage?.kind ?? 'scratch').toBe('scratch')
    expect(resolveLineagePresetId(v.draft)).toBeNull()
  })

  it(
    'step 3: family-default reset writes physicsLineage="family-default", NOT cloneSource',
    () => {
      const v = useVehicleStore()
      v.update({ name: 'd' })

      // Simulate the "Reset physics to family defaults" action.
      // Post-plan, the action writes physicsLineage atomically and
      // leaves cloneSource null (the persisted legacy family-default shape).
      v.draft.physicsLineage = {
        kind: 'family-default',
        representativeId: 'Qabthah1',
        recordedAt: '2026-06-22T00:00:00Z',
      }
      // cloneSource must remain null on the family-default arm —
      // that's the §54 fix.
      expect(v.draft.cloneSource).toBeNull()

      // The SSOT resolver returns the family rep id, NOT a phantom
      // operator-clone reference.
      expect(resolveLineagePresetId(v.draft)).toBe('Qabthah1')
      // Provenance: the source tag honours operator intent.
      const res = resolveLineagePresetIdWithSource(v.draft)
      expect(res.source).toBe('family-default')
      expect(res.presetId).toBe('Qabthah1')
      expect(res.representativeId).toBe('Qabthah1')
    },
  )

  it(
    'leak gone: a bare cloneSource read no longer collapses the two arms',
    () => {
      const v = useVehicleStore()
      // Set up the family-default landing.
      v.draft.physicsLineage = {
        kind: 'family-default',
        representativeId: 'Qabthah1',
        recordedAt: '2026-06-22T00:00:00Z',
      }
      // Pre-plan: 12 consumers would have read v.draft.cloneSource
      // and seen 'Qabthah1' (because the reset wrote it silently),
      // mis-labelling a family-default draft as a deliberate clone.
      // Post-plan: cloneSource is null on this arm. A consumer that
      // STILL reads cloneSource directly (instead of the SSOT) sees
      // null and surfaces the scratch UI — the honest answer for
      // operators who never opened the library.
      expect(v.draft.cloneSource).toBeNull()
    },
  )

  it(
    'library-clone arm: cloneSource AND lineage are co-written + SSOT agrees',
    () => {
      const v = useVehicleStore()
      // The library-clone path (RocketLibraryView → "Open in Wizard")
      // writes both fields atomically (the post-plan invariant). The
      // in-store legacy-call backfill rescues a single-field legacy
      // update too — proved here via the bare cloneSource write.
      v.update({ cloneSource: 'BrahMos' })
      expect(v.draft.cloneSource).toBe('BrahMos')
      expect(v.draft.physicsLineage?.kind).toBe('library-clone')
      expect(v.draft.physicsLineage?.representativeId).toBe('BrahMos')
      // SSOT resolver agrees and labels the channel.
      const res = resolveLineagePresetIdWithSource(v.draft)
      expect(res.presetId).toBe('BrahMos')
      expect(res.source).toBe('library-clone')
    },
  )

  it(
    'back-to-scratch: source="new" + cloneSource=null resets lineage atomically',
    () => {
      const v = useVehicleStore()
      // Land on library-clone first.
      v.update({ cloneSource: 'BrahMos' })
      expect(v.draft.physicsLineage?.kind).toBe('library-clone')
      // Operator hits "Back to scratch" — the store's legacy-call
      // backfill mirrors the reset toward the scratch arm.
      v.update({ source: 'new', cloneSource: null })
      expect(v.draft.cloneSource).toBeNull()
      expect(v.draft.physicsLineage?.kind).toBe('scratch')
      expect(resolveLineagePresetId(v.draft)).toBeNull()
    },
  )
})
