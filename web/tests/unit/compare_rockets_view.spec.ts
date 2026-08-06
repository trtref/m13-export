/**
 * CompareRocketsView — source-text test coverage.
 *
 * Same pattern as `rocket_product_page_view.spec.ts`: no `@vue/test-utils`,
 * contracts are verified by reading the `.vue` and router source text.
 *
 * Coverage map (≥ 10 required):
 *
 *   1. imports fetchProductCard from @/api/rocketProduct
 *   2. imports fetchRockets from @/api/rockets
 *   3. imports RocketComposer
 *   4. data-testid="compare-rockets-page"
 *   5. data-testid="compare-table"
 *   6. data-testid="compare-add-rocket"
 *   7. data-testid="compare-download-pdf" with :href binding
 *   8. router registers /compare → CompareRocketsView
 *   9. reads route.query.rockets for initial selection
 *  10. limits selection to MAX_ROCKETS = 4
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const VIEW_SRC = readSrc('src/views/CompareRocketsView.vue')
const ROUTER_SRC = readSrc('src/router/index.ts')

// ═══════════════════════════════════════════════════════════════════════
// 1. View imports fetchProductCard from @/api/rocketProduct
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — imports fetchProductCard', () => {
  it('imports fetchProductCard from @/api/rocketProduct', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\bfetchProductCard\b[^}]*\}\s*from\s*['"]@\/api\/rocketProduct['"]/,
    )
  })

  it('calls fetchProductCard per selected rocket', () => {
    expect(VIEW_SRC).toMatch(/fetchProductCard\(id\)/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 2. View imports fetchRockets from @/api/rockets
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — imports fetchRockets', () => {
  it('imports fetchRockets from @/api/rockets', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\bfetchRockets\b[^}]*\}\s*from\s*['"]@\/api\/rockets['"]/,
    )
  })

  it('imports fetchRocketSpec from @/api/rockets for 3D thumbnails', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\bfetchRocketSpec\b[^}]*\}\s*from\s*['"]@\/api\/rockets['"]/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 3. View imports RocketComposer
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — imports RocketComposer', () => {
  it('imports RocketComposer from @/components/RocketComposer.vue', () => {
    expect(VIEW_SRC).toMatch(
      /import\s+RocketComposer\s+from\s+['"]@\/components\/RocketComposer\.vue['"]/,
    )
  })

  it('mounts <RocketComposer> with thumbnail props (non-interactive, no bloom)', () => {
    expect(VIEW_SRC).toMatch(/<RocketComposer/)
    expect(VIEW_SRC).toMatch(/:interactive="false"/)
    expect(VIEW_SRC).toMatch(/:bloom="false"/)
    expect(VIEW_SRC).toMatch(/:auto-fit="true"/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 4. data-testid="compare-rockets-page"
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — page-level testids', () => {
  it('declares data-testid="compare-rockets-page" on the root wrapper', () => {
    expect(VIEW_SRC).toContain('data-testid="compare-rockets-page"')
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 5. data-testid="compare-table"
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — spec comparison table', () => {
  it('declares data-testid="compare-table" on the spec table', () => {
    expect(VIEW_SRC).toContain('data-testid="compare-table"')
  })

  it('renders per-row testids via slugify', () => {
    expect(VIEW_SRC).toMatch(/:data-testid="`compare-row-\$\{slugify\(label\)\}`"/)
  })

  it('renders per-cell testids with rocketId and label', () => {
    expect(VIEW_SRC).toMatch(
      /:data-testid="`compare-cell-\$\{id\}-\$\{slugify\(label\)\}`"/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 6. data-testid="compare-add-rocket"
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — add-rocket button', () => {
  it('declares data-testid="compare-add-rocket"', () => {
    expect(VIEW_SRC).toContain('data-testid="compare-add-rocket"')
  })

  it('wires @click to toggleDropdown', () => {
    expect(VIEW_SRC).toMatch(
      /data-testid="compare-add-rocket"[\s\S]*?@click="toggleDropdown"/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 7. data-testid="compare-download-pdf" with :href binding
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — download-PDF anchor', () => {
  it('renders <a data-testid="compare-download-pdf"> with :href bound', () => {
    expect(VIEW_SRC).toMatch(
      /<a[\s\S]*?data-testid="compare-download-pdf"[\s\S]*?:href="comparePdfHref"/,
    )
  })

  it('opens in a new tab with target="_blank" and rel="noopener"', () => {
    expect(VIEW_SRC).toMatch(
      /data-testid="compare-download-pdf"[\s\S]*?target="_blank"[\s\S]*?rel="noopener"/,
    )
  })

  it('constructs the PDF URL from api.defaults.baseURL + /rockets/compare.pdf', () => {
    expect(VIEW_SRC).toMatch(/\/rockets\/compare\.pdf\?ids=/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 8. Router registers /compare → CompareRocketsView
// ═══════════════════════════════════════════════════════════════════════
describe('router/index.ts — /compare registration', () => {
  it('mounts /compare on the named route compare.rockets', () => {
    expect(ROUTER_SRC).toMatch(/path:\s*['"]\/compare['"]/)
    expect(ROUTER_SRC).toMatch(/name:\s*['"]compare\.rockets['"]/)
  })

  it('lazy-loads CompareRocketsView.vue', () => {
    expect(ROUTER_SRC).toMatch(
      /component:\s*\(\)\s*=>\s*import\(['"]@\/views\/CompareRocketsView\.vue['"]\)/,
    )
  })

  it('declares meta.title "Compare Rockets"', () => {
    expect(ROUTER_SRC).toMatch(
      /name:\s*['"]compare\.rockets['"][\s\S]{0,200}?meta:\s*\{\s*title:\s*['"]Compare Rockets['"]/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 9. View reads route.query.rockets for initial selection
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — query param wiring', () => {
  it('reads route.query.rockets to parse initial rocket ids', () => {
    expect(VIEW_SRC).toMatch(/route\.query\.rockets/)
  })

  it('splits the comma-separated string into an array', () => {
    expect(VIEW_SRC).toMatch(/\.split\(['"],['"]/)
  })

  it('updates the URL reactively via router.replace', () => {
    expect(VIEW_SRC).toMatch(/router\.replace\(\{[\s\S]*?query/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 10. View limits selection to 4 rockets max
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — max rockets guard', () => {
  it('defines MAX_ROCKETS = 4', () => {
    expect(VIEW_SRC).toMatch(/MAX_ROCKETS\s*=\s*4/)
  })

  it('guards addRocket with length >= MAX_ROCKETS', () => {
    expect(VIEW_SRC).toMatch(/\.length\s*>=\s*MAX_ROCKETS/)
  })

  it('disables the add button when at capacity', () => {
    expect(VIEW_SRC).toMatch(
      /:disabled="selectedIds\.length >= MAX_ROCKETS"/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// Bonus — data-testid manifest completeness
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — full testid manifest', () => {
  it.each([
    'compare-rockets-page',
    'compare-add-rocket',
    'compare-table',
    'compare-download-pdf',
    'compare-open-library',
  ])('declares data-testid="%s"', (id) => {
    expect(VIEW_SRC).toContain(`data-testid="${id}"`)
  })

  it('renders per-rocket 3D testids via template literal', () => {
    expect(VIEW_SRC).toMatch(/:data-testid="`compare-3d-\$\{id\}`"/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// Bonus — Backend-First discipline (no client-side mocks)
// ═══════════════════════════════════════════════════════════════════════
describe('CompareRocketsView — Backend-First discipline', () => {
  it('never short-circuits with mock fallbacks', () => {
    expect(VIEW_SRC).not.toMatch(/_MOCK_MODE/)
    expect(VIEW_SRC).not.toMatch(/mockProductCard/)
  })

  it('PDF link is a server URL, not a client Blob', () => {
    expect(VIEW_SRC).not.toMatch(/createObjectURL/)
  })
})
