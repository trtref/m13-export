/**
 * R3.2.6 (J-R3.2.6.5) — Regression guard against hardcoded algorithm
 * literals in Stage 3 GNC Live Lab cards.
 *
 * Originally guarded the 7-page wizard (`Page32Navigation.vue` …
 * `Page35Allocation.vue`). The hard-delete (J-GNC-LIVE-LAB.HARD-DELETE.PHASE-2,
 * 2026-06-06) replaced those pages with single-purpose cards inside
 * `GncFlowView`. The contract is the same — the canonical source for
 * the four GNC backend lists is the MDB-backed
 * ``/api/gnc/backends/{kind}`` endpoint, consumed via the
 * ``useAlgorithmRegistry`` composable. Any reintroduction of a hardcoded
 * options array inside the cards hides newly-added algorithms from the
 * Live Lab (the GAP 4 Rule #1 violation that R3.2.6 closed).
 *
 * This guard fails the build if any of the canonical algorithm IDs
 * appears as a ``value: '<id>'`` literal inside the four Live Lab
 * cards that own each picker, AND verifies each card imports the
 * registry composable.
 *
 * @req SR-UX-REG-003
 * @req Rule #84 SSOT — `RUNNABLE_*_BACKENDS` lives server-side
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
// `web/src/views/stage3/__tests__` → `web/src/components/gnc`
const GNC_CARDS_DIR = resolve(__dirname, '..', '..', '..', 'components', 'gnc')

// One card per picker kind. Each owns a backend dropdown / chip strip
// that must source its options from the registry, not a hardcoded list.
const CARDS = [
  'GncNavigationCard.vue',
  'GncGuidanceCard.vue',
  'GncControlCard.vue',
  'GncAllocationCard.vue',
] as const

// IDs that the MDB owns. A reintroduction of any of these as a literal
// inside a Stage 3 card = regression. We use a narrow set rather than
// every algorithm so test failures point to the violating literal
// directly without false positives from prose comments.
const FORBIDDEN_VALUE_LITERALS = [
  'truth', 'noisy', 'ekf15', 'ekf22', 'ukf15', 'ckf15', 'chain',
  'factor-graph', 'mht',
  'pn', 'apn', 'pitch-program', 'waypoint-3d', 'lambert',
  'pid-cascade', 'three-loop', 'lqr', 'linear-mpc',
  'fins', 'tvc', 'rcs', 'blended',
] as const

function readCard(filename: string): string {
  return readFileSync(resolve(GNC_CARDS_DIR, filename), 'utf-8')
}

function withoutComments(source: string): string {
  return source
    .replace(/<!--[^]*?-->/gu, '')
    .replace(/\/\*[^]*?\*\//gu, '')
    .replace(/\/\/[^\n]*/gu, '')
}

describe('Stage 3 — Algorithm registry consumption (J-R3.2.6.5)', () => {
  it.each(CARDS)('%s sources its picker options from a Rule #84 SSOT', (card) => {
    const src = readCard(card)
    // Two valid patterns post-hard-delete:
    //  (a) `useAlgorithmRegistry('<kind>')` composable — fetches the
    //      MDB-backed runnable subset over HTTP (used by Guidance,
    //      Control, Allocation cards).
    //  (b) Direct import of `RUNNABLE_<KIND>_BACKENDS` — the TypeScript
    //      mirror of the Python frozenset in `gnc_factories.py` (used
    //      by NavigationCard for synchronous picker rendering — same
    //      SSOT, different consumption mechanism). Both satisfy Rule #84.
    const usesRegistry = /from\s+['"]@\/composables\/useAlgorithmRegistry['"]/.test(src)
    const usesRunnableMirror = /\bRUNNABLE_[A-Z_]+_BACKENDS\b/.test(src)
    expect(
      usesRegistry || usesRunnableMirror,
      `${card} must source picker options from useAlgorithmRegistry OR a RUNNABLE_*_BACKENDS mirror`,
    ).toBe(true)
  })

  it.each(CARDS)('%s does NOT contain hardcoded option-object algorithm ids', (card) => {
    const src = withoutComments(readCard(card))
    const offenders: string[] = []
    for (const id of FORBIDDEN_VALUE_LITERALS) {
      // Catch both common option shapes ({value,label} and {id,label}).
      // Comments are removed first, while concrete backend defaults remain
      // allowed because their property is `backend`, not an option identity.
      const re = new RegExp(`\\b(?:value|id)\\s*:\\s*['"]${id}['"]`, 'g')
      if (re.test(src)) {
        offenders.push(`${id}`)
      }
    }
    expect(offenders, `Hardcoded option literals in ${card}: ${offenders.join(', ')}`)
      .toEqual([])
  })

  it.each(CARDS)('%s actually consumes its SSOT (algorithms.value or RUNNABLE_* iteration)', (card) => {
    const src = readCard(card)
    // Sanity: importing the SSOT alone is not enough — the card must
    // read it to drive the picker. For composable consumers that's
    // ``algorithms.value``; for direct-mirror consumers it's an
    // explicit reference to the constant in the template/script.
    const usesAlgorithmsRef = /algorithms\.value/.test(src)
    const usesRunnableMirror = /\bRUNNABLE_[A-Z_]+_BACKENDS\b/.test(src)
    expect(
      usesAlgorithmsRef || usesRunnableMirror,
      `${card} must read algorithms.value OR iterate a RUNNABLE_* constant to drive its picker`,
    ).toBe(true)
  })
})
