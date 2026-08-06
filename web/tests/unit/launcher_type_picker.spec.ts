/**
 * `LauncherTypePicker.vue` — source-text test coverage (J-R7.21.15).
 *
 * Mirrors the established convention in `compare_rockets_view.spec.ts`
 * and `rocket_product_page_view.spec.ts`: no `@vue/test-utils`, no DOM
 * mounting — the contract is verified by reading the `.vue` source and
 * the related TS modules.
 *
 * Coverage map (≥ 12 required by Rule #29 essential 9):
 *
 *   1. Imports `LAUNCHER_ARCHETYPES` + `LauncherArchetype` from
 *      `@/types/rocket` (cross-language SSOT — J-R7.21.14 wiring).
 *   2. CARDS array contains exactly 10 entries — one per archetype.
 *   3. Every archetype id from `LAUNCHER_ARCHETYPES` has a matching
 *      CARDS entry (byte-identical SSOT to the Python + JSON Schema).
 *   4. Every CARDS entry has a non-empty title + hint + an icon.
 *   5. Order of CARDS matches `LAUNCHER_ARCHETYPES` registration order.
 *   6. The component declares the `selected` prop with the
 *      `LauncherArchetype | null` type.
 *   7. The component declares the `disabled` prop (Rule #18 hook) with
 *      a `Set<LauncherArchetype>` default of empty Set.
 *   8. The component declares a `disabledTooltip` string prop.
 *   9. The `select` event payload is typed `LauncherArchetype`.
 *  10. `onSelect` short-circuits on disabled archetypes (no emit).
 *  11. Template uses `role="radiogroup"` + `aria-label` for a11y.
 *  12. Per-card `role="radio"` + `aria-checked` + `aria-disabled` set.
 *  13. Each card carries a stable `data-testid="launcher-card-<id>"`.
 *  14. Disabled cards get cursor-not-allowed + opacity styling so the
 *      Rule #18 filter is visually unmistakable.
 *  15. The picker grid uses a 5-column layout on xl viewports
 *      (10 cards in 2 rows of 5 — matches the LAUNCH_PLATFORM_PLAN
 *      page-23 mock).
 *  16. Launcher descriptions reserve three lines + carry a title tooltip
 *      so important archetype hints are not clipped after two lines.
 *  17. Cards expose a data-state contract for selected / recommended /
 *      disabled visual states.
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { MESSAGES } from '@/i18n/messages'

// J-I18N.COMPONENTS wave 13 — the per-card `title`/`hint` display strings
// and the radiogroup aria-label moved into the i18n catalogue
// (`launcherTax` namespace). The source now references `t()` keys; the
// English catalogue carries the canonical strings. The `value` ids + icon
// refs stay literal (cross-language SSOT — asserted below unchanged).
const LT = (MESSAGES.en as Record<string, Record<string, string>>).launcherTax
const LF = (MESSAGES.en as Record<string, Record<string, string>>).launcherForm

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const PICKER_SRC = readSrc(
  'src/components/wizard/launchers/LauncherTypePicker.vue',
)
const ROCKET_TYPES_SRC = readSrc('src/types/rocket.ts')

const TEN_ARCHETYPES = [
  'free_body',
  'rail',
  'tube',
  'soft_tube',
  'canister_vls',
  'silo',
  'tel',
  'tower',
  'aircraft_pylon',
  'aircraft_rail',
] as const

// ───────────────────────────────────────────────────────────────────
// 1. Imports
// ───────────────────────────────────────────────────────────────────

describe('LauncherTypePicker — imports', () => {
  it('imports LAUNCHER_ARCHETYPES + LauncherArchetype from @/types/rocket', () => {
    expect(PICKER_SRC).toMatch(
      /import\s*\{[^}]*\bLAUNCHER_ARCHETYPES\b[^}]*\}\s*from\s*['"]@\/types\/rocket['"]/,
    )
    expect(PICKER_SRC).toMatch(
      /import\s*\{[^}]*\btype\s+LauncherArchetype\b[^}]*\}\s*from\s*['"]@\/types\/rocket['"]/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 2-5. CARDS table SSOT parity
// ───────────────────────────────────────────────────────────────────

describe('LauncherTypePicker — 10-card SSOT table', () => {
  it('declares exactly 10 cards', () => {
    // Every archetype id appears as a `value:` line inside CARDS. Quote-
    // agnostic (['"]) so a prettier single→double reformat does not break
    // this source-text contract.
    const valueRows = PICKER_SRC.match(/value:\s*["'][a-z_]+["']/g) ?? []
    // Filter to those that look like LauncherArchetype values (ignore
    // unrelated `value:` if any).
    const ids = valueRows
      .map((m) => m.match(/["']([a-z_]+)["']/)![1])
      .filter((id) => (TEN_ARCHETYPES as readonly string[]).includes(id))
    expect(ids).toHaveLength(10)
  })

  for (const id of TEN_ARCHETYPES) {
    it(`carries a card for "${id}"`, () => {
      expect(PICKER_SRC).toMatch(new RegExp(`value:\\s*["']${id}["']`))
    })
  }

  it('CARDS order matches LAUNCHER_ARCHETYPES registration order', () => {
    // Find every `value: '<id>'` in CARDS and confirm sequence.
    const ids: string[] = []
    const re = /value:\s*["']([a-z_]+)["']/g
    let m: RegExpExecArray | null
    while ((m = re.exec(PICKER_SRC)) !== null) {
      if ((TEN_ARCHETYPES as readonly string[]).includes(m[1])) ids.push(m[1])
    }
    expect(ids).toEqual([...TEN_ARCHETYPES])
  })

  it('every card has a non-empty title + hint (via t() + catalogue)', () => {
    // Display strings moved to the `launcherTax` namespace (wave 13). The
    // source binds each card's title/hint through `t()`; the English
    // catalogue carries the canonical non-empty strings. Quote-agnostic.
    const titleKeys =
      PICKER_SRC.match(/title:\s*t\(["']launcherTax\.[A-Za-z]+Title["']\)/g) ??
      []
    expect(titleKeys.length).toBeGreaterThanOrEqual(10)
    const hintKeys =
      PICKER_SRC.match(/hint:\s*t\(["']launcherTax\.[A-Za-z]+Hint["']\)/g) ?? []
    expect(hintKeys.length).toBeGreaterThanOrEqual(10)

    // The catalogue carries 10 non-empty titles + 10 non-empty hints.
    const titles = Object.keys(LT).filter((k) => k.endsWith('Title'))
    const hints = Object.keys(LT).filter((k) => k.endsWith('Hint'))
    expect(titles).toHaveLength(10)
    expect(hints).toHaveLength(10)
    for (const k of titles) expect(LT[k].length).toBeGreaterThanOrEqual(2)
    for (const k of hints) expect(LT[k].length).toBeGreaterThanOrEqual(8)
  })

  it('every card has an icon component', () => {
    const icons = PICKER_SRC.match(/icon:\s*[A-Z][A-Za-z0-9]+/g) ?? []
    // ≥ 10 (one per card; may include the import line so we guard with ≥ 10).
    expect(icons.length).toBeGreaterThanOrEqual(10)
  })
})

// ───────────────────────────────────────────────────────────────────
// 6-9. Props + emit contract
// ───────────────────────────────────────────────────────────────────

describe('LauncherTypePicker — props + events', () => {
  it('declares the `selected: LauncherArchetype | null` prop', () => {
    expect(PICKER_SRC).toMatch(/selected:\s*LauncherArchetype\s*\|\s*null/)
  })

  it('declares the `disabled` prop with `Set<LauncherArchetype>` default', () => {
    expect(PICKER_SRC).toMatch(/disabled\?\s*:\s*Set<LauncherArchetype>/)
    expect(PICKER_SRC).toMatch(
      /disabled:\s*\(\)\s*=>\s*new\s+Set<LauncherArchetype>\(\)/,
    )
  })

  it('declares `disabledTooltip` string prop with a default message', () => {
    expect(PICKER_SRC).toMatch(/disabledTooltip\?\s*:\s*string/)
    expect(PICKER_SRC).toMatch(
      /disabledTooltip:\s*["'][^"']+Rule\s*#18[^"']*["']/,
    )
  })

  it('emits a `select` event typed `LauncherArchetype`', () => {
    expect(PICKER_SRC).toMatch(/select:\s*\[\s*value:\s*LauncherArchetype\s*\]/)
  })

  it('onSelect short-circuits on disabled archetypes', () => {
    expect(PICKER_SRC).toMatch(
      /function\s+onSelect[\s\S]*?if\s*\(\s*props\.disabled\.has\(\s*value\s*\)\s*\)\s*return/,
    )
  })
})

// ───────────────────────────────────────────────────────────────────
// 10-12. Accessibility + test IDs
// ───────────────────────────────────────────────────────────────────

describe('LauncherTypePicker — accessibility + test IDs', () => {
  it('uses role=radiogroup with aria-label on the wrapper', () => {
    expect(PICKER_SRC).toMatch(/role="radiogroup"/)
    // Wave 13 — aria-label flows through the `launcherTax.aria` key
    // (quote-agnostic against a prettier single→double reformat).
    expect(PICKER_SRC).toMatch(/t\(["']launcherTax\.aria["']\)/)
    expect(LT.aria).toBe('Launcher archetype')
  })

  it('each card uses role=radio + aria-checked + aria-disabled', () => {
    expect(PICKER_SRC).toMatch(/role="radio"/)
    expect(PICKER_SRC).toMatch(/:aria-checked="selected\s*===\s*card\.value"/)
    expect(PICKER_SRC).toMatch(
      /:aria-disabled="disabled\.has\(\s*card\.value\s*\)"/,
    )
  })

  it('declares a stable data-testid on the picker wrapper', () => {
    expect(PICKER_SRC).toContain('data-testid="launcher-type-picker"')
  })

  it('declares per-card test-ids of the form launcher-card-<id>', () => {
    expect(PICKER_SRC).toMatch(
      /:data-testid="'launcher-card-'\s*\+\s*card\.value"/,
    )
  })

  it('separates unavailable cards from read-only disabled cards', () => {
    expect(PICKER_SRC).toContain("readOnlyDisabled");
    expect(PICKER_SRC).toContain("data-state");
    expect(PICKER_SRC).toContain("'read-only'");
    expect(PICKER_SRC).toMatch(
      /readOnlyDisabled[\s\S]*?'cursor-not-allowed[^']*border-line\/90[^']*'/,
    );
    expect(PICKER_SRC).toMatch(
      /: 'cursor-not-allowed[^']*opacity-60[^']*grayscale/,
    );
  })

  it('uses a wider 4-column grid on xl viewports for clearer launcher cards', () => {
    expect(PICKER_SRC).toMatch(/xl:grid-cols-4/)
    expect(PICKER_SRC).not.toMatch(/xl:grid-cols-5/)
  })

  it('gives launcher cards larger tap targets and four-line description room', () => {
    expect(PICKER_SRC).toMatch(/min-h-\[9rem\]/)
    expect(PICKER_SRC).toMatch(/rounded-lg/)
    expect(PICKER_SRC).toMatch(/h-10 w-10/)
    expect(PICKER_SRC).toMatch(/line-clamp-4/)
    expect(PICKER_SRC).not.toMatch(/line-clamp-[23]/)
    expect(PICKER_SRC).toMatch(/:title="card\.hint"/)
  })

  it('exposes data-state values for card visual states', () => {
    expect(PICKER_SRC).toMatch(/:data-state=/)
    expect(PICKER_SRC).toContain("'selected'")
    expect(PICKER_SRC).toContain("'recommended'")
    expect(PICKER_SRC).toContain("'disabled'")
    expect(PICKER_SRC).toContain("'compatible'")
  })
})

// ───────────────────────────────────────────────────────────────────
// 13. SSOT cross-check — TEN_ARCHETYPES matches @/types/rocket
// ───────────────────────────────────────────────────────────────────

describe('LauncherTypePicker — SSOT cross-check with @/types/rocket', () => {
  it('LAUNCHER_ARCHETYPES in @/types/rocket lists the same 10 ids', () => {
    for (const id of TEN_ARCHETYPES) {
      expect(ROCKET_TYPES_SRC).toContain(`'${id}'`)
    }
  })

  it('LauncherArchetype literal union covers the same 10 ids', () => {
    for (const id of TEN_ARCHETYPES) {
      expect(ROCKET_TYPES_SRC).toMatch(new RegExp(`\\|\\s*'${id}'`))
    }
  })
})

describe('Launcher taxonomy copy — ground rail vs aircraft rail', () => {
  it('keeps NAVAIR/AIM-9 examples out of the generic ground rail', () => {
    expect(LT.railHint).toMatch(/portable ground rail/i)
    expect(LT.railHint).not.toMatch(/LAU-7|AIM-9|R-73|NAVAIR/i)
    expect(LF.railSummary).toMatch(/portable ground rail/i)
    expect(LF.railSummary).toMatch(/separately by Aircraft rail/i)
  })

  it('reserves wing-launched missile references for aircraft_rail', () => {
    expect(LT.aircraftRailHint).toMatch(/wing/i)
    expect(LT.aircraftRailHint).toMatch(/AIM-9|R-73/i)
  })
})
