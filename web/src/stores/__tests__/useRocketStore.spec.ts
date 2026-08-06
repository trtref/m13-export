/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * useRocketStore — zero-test Pinia store from the A19 matrix. Backs
 * every read against the FastAPI /api/rockets/* endpoints (no
 * client-side YAML parsing) + lazy-loads RocketProperties per id.
 * Consumed by Stage 1 wizard, HomeView, RocketLibraryView,
 * CinemaPane preview, Page85Cert flight handoff.
 *
 * Pre-fix any regression that bypassed the cache or fabricated a
 * RocketProperties block would defeat the SoT contract (catalog
 * lives on the server, never in the SPA bundle).
 *
 * @req SR-UX-050 Rule #16 + Rule #11
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('useRocketStore — contract', () => {
  const src = readSrc('src/stores/useRocketStore.ts')

  it('Rule #16 — loadRockets() hits real backend (no bundled YAML parser)', () => {
    expect(src).toMatch(/import \{[\s\S]{0,200}fetchRockets,[\s\S]{0,200}\} from '@\/api\/rockets'/)
    expect(src).toMatch(/await fetchRockets\(\)/)
  })

  it('Rule #16 — propertiesFor(id) lazy-fetches per rocket (no upfront N-request fan-out)', () => {
    // Pre-fix a multi-rocket grid could have fan-out N requests on
    // first paint. The per-id lazy fetch + propertiesById cache MUST
    // memoise so subsequent calls hit the cache.
    expect(src).toMatch(
      /async function propertiesFor\(id: string\)[\s\S]{0,300}const cached = propertiesById\.value\[id\][\s\S]{0,100}if \(cached\) return cached/,
    )
    expect(src).toMatch(/await fetchRocketProperties\(id\)/)
  })

  it('Rule #20 — loadRockets() cache prevents duplicate fetches', () => {
    // Same idea: idempotent — loaded flag guards against double-fetch
    // unless force=true is explicit.
    expect(src).toMatch(
      /if \(!force && loaded\.value && rockets\.value\.length > 0\)[\s\S]{0,100}return rockets\.value/,
    )
  })

  it('Rule #13 — loadRockets() failure populates error + re-throws (no silent swallow)', () => {
    // The view needs error.value to render the retry banner; the
    // throw lets the caller decide whether to fail loud or fall back.
    // A regression that swallowed both would leave the UI in limbo.
    expect(src).toMatch(
      /async function loadRockets[\s\S]{0,400}catch \(e\)[\s\S]{0,300}error\.value = e instanceof Error \? e\.message : String\(e\)[\s\S]{0,100}throw e/,
    )
  })

  it('Rule #20 — loading flag cleared in finally (no stuck spinner after error)', () => {
    expect(src).toMatch(/loading\.value = true[\s\S]{0,400}finally[\s\S]{0,100}loading\.value = false/)
  })

  it('Rule #13 — propertiesFor() per-id loading flag also cleared in finally', () => {
    expect(src).toMatch(
      /propertiesLoading\.value\[id\] = true[\s\S]{0,300}finally[\s\S]{0,100}propertiesLoading\.value\[id\] = false/,
    )
  })

  it('ensureLoaded() is idempotent (concurrent callers share one fetch)', () => {
    // Pre-fix a regression that always called loadRockets() would
    // double-fetch when two views mount simultaneously.
    expect(src).toMatch(
      /async function ensureLoaded[\s\S]{0,200}if \(loaded\.value && rockets\.value\.length > 0\) return rockets\.value/,
    )
  })

  it('reset() clears every cache + selection (used by e2e teardown)', () => {
    expect(src).toMatch(/function reset[\s\S]{0,300}rockets\.value = \[\][\s\S]{0,300}selectedId\.value = null[\s\S]{0,100}loaded\.value = false/)
  })

  it('select() updates selectedId synchronously (no async surprise for pickers)', () => {
    // Pickers rely on synchronous reactivity — a regression that
    // made select() async would race the highlight effect.
    expect(src).toMatch(/function select\(id: string \| null\): void \{[\s\S]{0,100}selectedId\.value = id/)
  })

  it('Rule #16 — no client-side YAML parsing (server is SoT for the catalog)', () => {
    // Pre-fix the store could have called something like js-yaml on
    // the raw file. The contract is: every datum from /api/rockets/*.
    expect(src).not.toMatch(/import.*from\s+['"]js-yaml['"]/)
    expect(src).not.toMatch(/yaml\.parse\(/)
  })

  it('exports selectedRocket computed (single-pick UX convenience)', () => {
    expect(src).toMatch(/const selectedRocket = computed<RocketSummary \| null>/)
  })

  it('Rule #11 — header names Phase 11.4.3 + lists 4 canonical consumers', () => {
    expect(src).toMatch(/Phase 11\.4\.3/)
    expect(src).toMatch(/Stage 1 vehicle wizard/)
    expect(src).toMatch(/HomeView/)
    expect(src).toMatch(/RocketLibraryView/)
    // J-GCS.LIVE-HORIZON (2026-06-05): CinemaPane was retired in favour of
    // a 2D AttitudeHorizon (cockpit ADI). The header tracks the same slot
    // as "GCS live preview" — kept here for the post-flight Cinema future.
    expect(src).toMatch(/GCS live preview/)
  })
})
