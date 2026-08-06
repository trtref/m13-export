// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING6 — source-text regression guard: every Stage 4 scrubber
// uses the dynamic `meta.dtHistorySec` step and the shared
// `closestSampleIndex` / `bracketSampleIndices` helpers — NEVER the
// pre-fix hardcoded `/0.05` arithmetic that silently drifted whenever a
// run used `history_min_dt != 0.05` (RunRequest field, `audience:
// expert`).
//
// Source-text (no @vue/test-utils in this repo) — locks the contract so
// `npx vitest run` stays green for the 3 scrubber surfaces.
//
// @req Rule #14 schema parity (UI lookup ≡ backend `history_min_dt`)
// @req Rule #15 root-cause (no band-aid: 8 sites \u2192 one helper)
// @req Rule #16 runtime reach (scrubber respects the run's actual spacing)
// @req Rule #23 reusability (`@/lib/telemetry-index` imported by 3 pages)
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const ROOT = resolve(__dirname, '..')

function read(file: string): string {
  return readFileSync(resolve(ROOT, file), 'utf8')
}

// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — Stage 4 collapsed to Cinema.
// Page42Charts + Page43Map were retired (their visualisations live in
// the GNC Live Lab live comparison panel). Cinema is the only
// surviving Stage 4 scrubber surface.
const PAGES_WITH_SCRUBBER = [
  'Page44Cinema.vue',
] as const

describe('Stage 4 scrubber dynamic dt (J-R7.FINDING6)', () => {
  describe.each(PAGES_WITH_SCRUBBER)('%s', (page) => {
    const src = read(page)

    it('imports the shared telemetry-index helpers', () => {
      // Page 4.4 Cinema uses both helpers; Page 4.2 / 4.3 just need `closestSampleIndex`.
      expect(src).toMatch(/from\s+['"]@\/lib\/telemetry-index['"]/u)
      expect(src).toMatch(/closestSampleIndex|bracketSampleIndices/u)
    })

    it('binds the slider step to the run\'s actual sample spacing', () => {
      // The dynamic step expression is forwarded into PreviewPlayControls:
      // `:step-s="sim.telemetry?.meta.dtHistorySec ?? 0.05"`.
      expect(src).toMatch(
        /:step-s=["']sim\.telemetry\?\.meta\.dtHistorySec\s*\?\?\s*0\.05["']/u,
      )
    })

    it('has NO hardcoded `step="0.05"` slider attribute', () => {
      // Static-string `step="0.05"` would re-introduce the pre-fix drift.
      // Comments mentioning the pre-fix `step="0.05"` are excluded by
      // stripping `//` line comments + `<!-- ... -->` HTML comments first.
      const noLineComments = src.replace(/^\s*\/\/.*$/gmu, '')
      const noHtmlComments = noLineComments.replace(/<!--[\s\S]*?-->/gu, '')
      expect(noHtmlComments).not.toMatch(/\sstep=["']0\.05["']/u)
    })

    it('has NO hardcoded `/ 0.05` arithmetic in live code', () => {
      // Strip line + block + HTML comments so the `pre-fix ... / 0.05`
      // explanatory comments in the new code do not trip the guard.
      const noLineComments = src.replace(/^\s*\/\/.*$/gmu, '')
      const noBlockComments = noLineComments.replace(/\/\*[\s\S]*?\*\//gu, '')
      const noHtmlComments = noBlockComments.replace(/<!--[\s\S]*?-->/gu, '')
      expect(noHtmlComments).not.toMatch(/\/\s*0\.05/u)
    })

    it('cites the rules in the import comment', () => {
      // Pin the cross-reference so future cleanups don't erase the trail.
      // J-R7.FINDING6 must appear; #15 + #23 cited by hashtag (the page
      // imports use "(Rule #15 + #23)" so the bare "#NN" hashtags match
      // regardless of how the citation is punctuated).
      expect(src).toMatch(/#15\b/u)
      expect(src).toMatch(/#23\b/u)
      expect(src).toMatch(/J-R7\.FINDING6/u)
    })
  })

  describe('Page44Cinema.vue (extra: lerp interpolation uses bracket helper)', () => {
    const src = read('Page44Cinema.vue')

    it('imports `bracketSampleIndices` for the lerp interpolation', () => {
      expect(src).toMatch(/bracketSampleIndices/u)
    })

    it('uses `{ i0, i1, frac } = bracketSampleIndices(samples, t)` for the HUD', () => {
      expect(src).toMatch(
        /\{\s*i0\s*,\s*i1\s*,\s*frac\s*\}\s*=\s*bracketSampleIndices\s*\(/u,
      )
    })

    it('uses `closestSampleIndex` for the trail-emission catch-up loop (via the shared replay-frame driver)', () => {
      // J-PMV Phase 5I — the catch-up loop moved into the shared
      // `usePreviewCinematicReplayFrame` driver (Rule #23). The dynamic-dt
      // contract holds when (a) the driver keeps using the shared helper
      // and (b) Cinema forwards its scrubber time into the driver.
      const driver = readFileSync(
        resolve(
          __dirname,
          '..', '..', '..',
          'components', 'preview', 'usePreviewCinematicReplayFrame.ts',
        ),
        'utf8',
      )
      expect(driver).toMatch(/closestSampleIndex\s*\(\s*samples\s*,\s*scrubberT\s*\)/u)
      expect(src).toMatch(/scrubberT:\s*sim\.scrubberT/u)
    })
  })
})

describe('TelemetryDataset.meta carries dtHistorySec (J-R7.FINDING6)', () => {
  const META_SRC = readFileSync(
    resolve(__dirname, '..', '..', '..', 'lib', 'mock-telemetry.ts'),
    'utf8',
  )
  const SIM_SRC = readFileSync(
    resolve(__dirname, '..', '..', '..', 'api', 'sim.ts'),
    'utf8',
  )

  it('declares `dtHistorySec: number` on the meta interface', () => {
    expect(META_SRC).toMatch(/dtHistorySec:\s*number/u)
  })

  it('emits `dtHistorySec` from the mock generator (verbatim sample dt)', () => {
    expect(META_SRC).toMatch(/dtHistorySec:\s*dt/u)
  })

  it('derives `dtHistorySec` in `mapRunResponse` from samples[1].t - samples[0].t', () => {
    expect(SIM_SRC).toMatch(/samples\[1\]\.t\s*-\s*samples\[0\]\.t/u)
    expect(SIM_SRC).toMatch(/dtHistorySec/u)
  })
})
