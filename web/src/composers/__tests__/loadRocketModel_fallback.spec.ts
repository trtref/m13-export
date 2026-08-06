// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/loadRocketModel_fallback.spec.ts
//
// J-CINEMA-ASSET.1 — the foundational asset-pipeline contract: the art-asset
// override (`loadRocketModel`) must resolve to `null` when no GLB ships, so the
// caller (Cinema) falls back to the procedural `buildRocket`. This keeps CI +
// the no-asset default render byte-identical to the procedural path while the
// authored-model path lies dormant until a `model.glb` is dropped in.
//
// In jsdom there is no static-file server, so `probeAssetExists` (range-GET)
// fails to fetch and resolves false ⇒ `loadRocketModel` returns null. That is
// exactly the production "asset absent" path, so this is a faithful test of the
// fallback contract (not just an environment artifact).

import { describe, it, expect } from 'vitest'
import { loadRocketModel } from '../buildRocket'

describe('loadRocketModel — asset-absent fallback contract', () => {
  it('returns null when no GLB asset is present (→ procedural fallback)', async () => {
    const result = await loadRocketModel('definitely_not_a_real_model_id')
    expect(result).toBeNull()
  })

  it('returns null for a draft-id key too (the common unsaved-vehicle case)', async () => {
    const result = await loadRocketModel('draft')
    expect(result).toBeNull()
  })

  it('never throws on a missing asset (Rule #36 graceful degrade)', async () => {
    await expect(loadRocketModel('whatever')).resolves.toBeNull()
  })
})
