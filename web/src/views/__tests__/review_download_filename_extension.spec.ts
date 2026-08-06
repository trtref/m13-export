// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING10 — source-text regression guard: every wizard Review
// page that emits a YAML download (via `*DraftToYaml(…)` from
// `@/lib/*-yaml`) MUST save the file with a `.yaml` extension and a
// `text/yaml` MIME type. Pre-fix 5 of 8 Review pages saved YAML bytes
// with a `.json` extension (`sim_results.json`, `hw_status.json`,
// `validate.json`, and the now-retired v2 `flight_cert.json`); the operator
// opened them in a JSON parser and got an error.
//
// Why source-text (not @vue/test-utils mount): the contract is on
// the literal `a.download = '<name>.yaml'` line + the surrounding
// `new Blob([…], { type: 'text/yaml' })` line. Mount tests would
// require driving a click handler + an `HTMLAnchorElement` shim, which
// is overkill for a string-equality contract. A source-text regex is
// the right granularity here (matches the pattern used by the existing
// `page67_review.spec.ts:exports hw_status…` + `page75_review.spec.ts:
// exports validate…` regression tests this finding fixes).
//
// Rule #15 prevention: any future Review page added by copying one of
// these as a template will pick up the corrected pattern; the regex
// list below pins the canonical filenames so a regression toward
// `.json` is caught at CI before the operator sees a parser error.
//
// @req Rule #15 root-cause (one extension contract, all 8 pages)
// @req Rule #23 reusability (one helper checks every Review page)
// @req Rule #36 output provenance (saved file is honestly named)
// @req Rule #38 honest verdict (allow-list is EXPLICIT not silent)
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC_ROOT = resolve(__dirname, '..')

interface ReviewPage {
  readonly label: string
  readonly relPath: string
  readonly canonicalFilename: string
}

/**
 * Every wizard Review page that emits a YAML download via the shared
 * `*DraftToYaml(…)` pipeline. Listed explicitly so adding a new Review
 * page is a deliberate decision (Rule #38 honest scope — no auto-glob
 * silently picking up unrelated pages).
 *
 * J-GNC-LIVE-LAB.HARD-DELETE.PHASE-2 + J-STAGE4-LIVE.PHASE-2 (2026-06-06):
 * Stage 4.5 Review (Page45Review.vue) + Stage 3.7 Review (Page37Review.vue)
 * were deleted. The YAML download pipeline they exposed migrated into the
 * Live Lab cards (GNC: `GncReviewCard` keeps the readiness checklist +
 * ApprovalGate; YAML preview tracked in `J-GNC-LIVE-LAB.3.YAML`) and into
 * Stage 5 Verify (Sim KPIs land in the certification report there).
 */
const YAML_REVIEW_PAGES: readonly ReviewPage[] = [
  {
    label: 'Stage 2.10 Review — mission',
    relPath: 'stage2/Page210Review.vue',
    canonicalFilename: 'mission.yaml',
  },
  {
    label: 'Stage 7.5 Review — validate',
    relPath: 'stage7/Page75Review.vue',
    canonicalFilename: 'validate.yaml',
  },
] as const
// Note: Page19Review (vehicle) uses a slug-templated filename
// (`${slug}-rocket_properties.yaml`) and is checked by its own
// per-page test — it does not fit the static-filename pattern here.

describe('Review-page download filename ⟷ content MIME (J-R7.FINDING10)', () => {
  describe('Stage 5.5 Review — exact server-canonical Verify artifact', () => {
    const src = readFileSync(resolve(SRC_ROOT, 'stage5/Page55Review.vue'), 'utf8')

    it('downloads the exact JSON artifact with matching filename and MIME', () => {
      expect(src).toContain("anchor.download = 'verify.canonical.json'")
      expect(src).toMatch(/new Blob\(\[canonical\], \{ type: 'application\/json;charset=utf-8' \}\)/u)
      expect(src).toContain('verify.signingPayload.canonical_json')
      expect(src).not.toContain('verify.yaml')
    })
  })

  describe.each(YAML_REVIEW_PAGES)('$label', ({ relPath, canonicalFilename }) => {
    const src = readFileSync(resolve(SRC_ROOT, relPath), 'utf8')

    it('saves the file with the canonical `.yaml` filename', () => {
      // The literal `a.download = '<name>.yaml'` line in the download
      // handler. A regression toward `.json` would change this string
      // and be caught immediately.
      expect(src).toMatch(
        new RegExp(
          `a\\.download\\s*=\\s*['"]${canonicalFilename.replace(/\./g, '\\.')}['"]`,
          'u',
        ),
      )
    })

    it('declares `text/yaml` MIME on the Blob (matches the file content)', () => {
      // The Blob constructor must use `text/yaml` since the bytes are
      // YAML (`*DraftToYaml(…)` output). A regression to
      // `application/json` would be a SECOND lie on top of the
      // extension — guard against both.
      expect(src).toMatch(/new\s+Blob\([^)]*\{\s*type:\s*['"]text\/yaml['"]/u)
    })

    it('does NOT save a `.json` extension (pre-fix anti-pattern)', () => {
      // Strip JS line-comments + HTML block-comments first so the
      // explanatory pre-fix references in code-comments do not trip
      // the guard. Live code lines remain.
      const noLineComments = src.replace(/^\s*\/\/.*$/gmu, '')
      const noBlockComments = noLineComments.replace(/\/\*[\s\S]*?\*\//gu, '')
      const noHtmlComments = noBlockComments.replace(/<!--[\s\S]*?-->/gu, '')
      expect(noHtmlComments).not.toMatch(
        /a\.download\s*=\s*['"][^'"]*\.json['"]/u,
      )
    })
  })

  describe('Page 1.9 Review — vehicle (slug-templated filename)', () => {
    const src = readFileSync(resolve(SRC_ROOT, 'stage1/Page19Review.vue'), 'utf8')

    it('saves a `.yaml` (slug-templated) filename', () => {
      // `${slug}-rocket_properties.yaml` — different pattern (operator-
      // chosen slug prefix) so a regex tolerates the template, but the
      // extension MUST still be `.yaml` to match the Blob MIME.
      expect(src).toMatch(/a\.download\s*=\s*[`'"][^`'"]*\.yaml[`'"]/u)
    })

    it('declares `text/yaml` MIME on the Blob', () => {
      expect(src).toMatch(/new\s+Blob\([^)]*\{\s*type:\s*['"]text\/yaml['"]/u)
    })
  })

  describe('Page-meta hint strings (UX consistency — J-R7.FINDING10)', () => {
    // The page meta `hint:` strings tell the operator what the Review
    // step will save. They MUST match the actual filename, or the UX
    // is doubly broken (hint says `.json`, file is `.yaml`).
    //
    // J-STAGE4-LIVE.PHASE-2 (2026-06-06): sim.ts no longer carries a
    // "review" page entry — Stage 4 collapsed to Cinema, the sim_results
    // YAML download moved into Stage 5 Verify's certification report.
    const HINT_FILES = [
      { rel: '../types/validate.ts', expected: 'validate.yaml' },
    ]
    it.each(HINT_FILES)('$rel page-meta hint mentions $expected', ({ rel, expected }) => {
      const txt = readFileSync(resolve(SRC_ROOT, rel), 'utf8')
      expect(txt).toContain(`saves ${expected}`)
      // And does NOT mention the pre-fix `.json` filename anywhere in
      // the hint string (the literal `saves <name>.json` form).
      const jsonName = expected.replace(/\.yaml$/, '.json')
      expect(txt).not.toContain(`saves ${jsonName}`)
    })
  })
})
