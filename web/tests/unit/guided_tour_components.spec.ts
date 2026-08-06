/**
 * `<GuidedTourControls>` + `<GuidedTourInfoCard>` — source-text DOM
 * contract coverage.
 *
 * The project intentionally has no `@vue/test-utils` dependency (see
 * `tests/unit/seeker_designer_pane.spec.ts` and the matching pattern in
 * `rocket3d_hotspots.spec.ts`). Behaviour of
 * the underlying composable (`useGuidedTour`) and the enrichment
 * composer (`buildHotspotEnrichment`) are exercised separately; this
 * file pins the .vue templates so a silent refactor that drops a
 * `data-testid` or a class binding trips CI before any visual gate.
 *
 * Coverage map (≥ 16 tests per the J-R7.21-TOUR acceptance gate):
 *
 *   GuidedTourControls:
 *     1. Renders the start button when tour is inactive.
 *     2. Start button carries `data-testid="guided-tour-start"`.
 *     3. Active bar appears only when `tour.isActive.value` flips true.
 *     4. Active bar exposes Prev / Next / Play-Pause / Stop testids.
 *     5. Active bar shows the progress label via `tour.progressLabel`.
 *     6. Progress dots wire `tour.goTo(idx)` per dot.
 *     7. Prev / Next disabled state binds to `hasPrev` / `hasNext`.
 *     8. Play-Pause toggles `togglePlay()` and swaps icon.
 *     9. Stop button invokes `tour.stop()`.
 *
 *   GuidedTourInfoCard:
 *    10. Wrapper carries `data-testid="guided-tour-info-card"`.
 *    11. Eyebrow / title / step counter testids present.
 *    12. Spec rows iterate `payload.specs` with per-row testid.
 *    13. Capability bullets iterate `payload.capabilities`.
 *    14. In-card Prev / Next buttons wire the same composable actions.
 *    15. Close button invokes `tour.stop()`.
 *    16. Uses `<Transition>` for slide-in / slide-out.
 *    17. Imports `buildHotspotEnrichment` (Rule #23 — single SSOT for
 *        the panel content, no duplicated copy).
 *
 * @req SR-DSN-TOUR-002 SR-DSN-TOUR-003
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { MESSAGES } from '@/i18n/messages'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

// J-I18N.COMPONENTS wave 12 — the "Start Tour" CTA label moved into the
// i18n catalogue (`tourControls.startTour`). The source now references the
// `t()` key; the English catalogue carries the canonical string.
const TC = (MESSAGES.en as Record<string, Record<string, string>>).tourControls

function readVue(rel: string): string {
  return readFileSync(
    resolve(__dirname, '..', '..', 'src', 'components', 'library', rel),
    'utf-8',
  )
}

// ──────────────────────────────────────────────────────────────────────────
// GuidedTourControls — HUD contract
// ──────────────────────────────────────────────────────────────────────────

describe('GuidedTourControls.vue — DOM contract', () => {
  it('renders the Start button when tour is inactive', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(/v-if="!props\.tour\.isActive\.value"/)
    expect(src).toContain("t('tourControls.startTour')")
    expect(TC.startTour).toBe('Start Tour')
  })

  it('Start button carries data-testid="guided-tour-start"', () => {
    expect(readVue('GuidedTourControls.vue')).toMatch(
      /data-testid="guided-tour-start"/,
    )
  })

  it('active bar appears only when tour.isActive flips true', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(
      /v-else[\s\S]*?data-testid="guided-tour-active-bar"/,
    )
  })

  it('active bar exposes Prev / Next / Play-Pause / Stop testids', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(/data-testid="guided-tour-prev"/)
    expect(src).toMatch(/data-testid="guided-tour-next"/)
    expect(src).toMatch(/data-testid="guided-tour-toggle-play"/)
    expect(src).toMatch(/data-testid="guided-tour-stop"/)
  })

  it('progress label binds to tour.progressLabel', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(/data-testid="guided-tour-progress-label"/)
    expect(src).toMatch(/props\.tour\.progressLabel\.value/)
  })

  it('progress dots wire tour.goTo(idx) per dot', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(/v-for="\(stop, idx\) in props\.hotspots"/)
    expect(src).toMatch(/:data-testid="`guided-tour-dot-\$\{idx\}`"/)
    expect(src).toMatch(/@click="props\.tour\.goTo\(idx\)"/)
  })

  it('Prev / Next disabled bindings match hasPrev / hasNext', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(
      /data-testid="guided-tour-prev"[\s\S]*?:disabled="!props\.tour\.hasPrev\.value"/,
    )
    expect(src).toMatch(
      /data-testid="guided-tour-next"[\s\S]*?:disabled="!props\.tour\.hasNext\.value"/,
    )
  })

  it('Play-Pause swaps icon based on tour.isAutoplaying', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(/<Pause[\s\S]*?v-if="props\.tour\.isAutoplaying\.value"/)
    expect(src).toMatch(/<Play[\s\S]*?v-else/)
    expect(src).toMatch(/@click="props\.tour\.togglePlay\(\)"/)
  })

  it('Stop button invokes tour.stop()', () => {
    const src = readVue('GuidedTourControls.vue')
    expect(src).toMatch(
      /data-testid="guided-tour-stop"[\s\S]*?@click="props\.tour\.stop\(\)"/,
    )
  })
})

// ──────────────────────────────────────────────────────────────────────────
// GuidedTourInfoCard — DOM contract
// ──────────────────────────────────────────────────────────────────────────

describe('GuidedTourInfoCard.vue — DOM contract', () => {
  it('wrapper carries data-testid="guided-tour-info-card"', () => {
    expect(readVue('GuidedTourInfoCard.vue')).toMatch(
      /data-testid="guided-tour-info-card"/,
    )
  })

  it('eyebrow / title / step counter testids present', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(/data-testid="guided-tour-card-eyebrow"/)
    expect(src).toMatch(/data-testid="guided-tour-card-title"/)
    expect(src).toMatch(/data-testid="guided-tour-card-step"/)
  })

  it('spec rows iterate enrichment.payload.specs with per-row testid', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(/v-for="\(s, i\) in enrichment\.payload\.specs"/)
    expect(src).toMatch(/:data-testid="`guided-tour-card-spec-\$\{i\}`"/)
    expect(src).toMatch(/{{ s\.label }}/)
    expect(src).toMatch(/{{ s\.value }}/)
  })

  it('capability bullets iterate enrichment.payload.capabilities', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(
      /v-for="\(c, i\) in enrichment\.payload\.capabilities"/,
    )
    expect(src).toMatch(/:data-testid="`guided-tour-card-capability-\$\{i\}`"/)
  })

  it('in-card Prev / Next buttons wire composable actions', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(
      /data-testid="guided-tour-card-prev"[\s\S]*?@click="props\.tour\.prev\(\)"/,
    )
    expect(src).toMatch(
      /data-testid="guided-tour-card-next"[\s\S]*?@click="props\.tour\.next\(\)"/,
    )
    expect(src).toMatch(
      /data-testid="guided-tour-card-prev"[\s\S]*?:disabled="!props\.tour\.hasPrev\.value"/,
    )
    expect(src).toMatch(
      /data-testid="guided-tour-card-next"[\s\S]*?:disabled="!props\.tour\.hasNext\.value"/,
    )
  })

  it('close button invokes tour.stop()', () => {
    expect(readVue('GuidedTourInfoCard.vue')).toMatch(
      /data-testid="guided-tour-card-close"[\s\S]*?@click="props\.tour\.stop\(\)"/,
    )
  })

  it('uses <Transition> for slide-in / slide-out animation', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(/<Transition/)
    expect(src).toMatch(/translate-x-full/)
    expect(src).toMatch(/enter-active-class[\s\S]*?ease-out/)
    expect(src).toMatch(/leave-active-class[\s\S]*?ease-in/)
  })

  it('imports buildHotspotEnrichment from the canonical composer (Rule #23 SSOT)', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(
      /import\s*\{[\s\S]*?buildHotspotEnrichment[\s\S]*?\}\s*from\s*'@\/composers\/hotspotCapabilities'/,
    )
  })

  it('hides the card via v-if when enrichment is null (defensive)', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(
      /v-if="enrichment"[\s\S]*?data-testid="guided-tour-info-card"/,
    )
  })

  it('passes spec + card props to enrichment composer', () => {
    const src = readVue('GuidedTourInfoCard.vue')
    expect(src).toMatch(/buildHotspotEnrichment\(stop, props\.spec, props\.card\)/)
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Cross-cut: tour state flows through both components
// ──────────────────────────────────────────────────────────────────────────

describe('Guided Tour cross-cut wiring', () => {
  it('both components receive the same GuidedTourState shape', () => {
    const controls = readVue('GuidedTourControls.vue')
    const card = readVue('GuidedTourInfoCard.vue')
    expect(controls).toMatch(
      /tour:\s*GuidedTourState[\s\S]*?hotspots:\s*RocketHotspot\[\]/,
    )
    expect(card).toMatch(/tour:\s*GuidedTourState/)
  })
})
