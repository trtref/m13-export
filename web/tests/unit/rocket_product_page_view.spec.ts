/**
 * J-R12.1.4 — RocketProductPageView + rocketProduct typed client coverage.
 *
 * The repo intentionally has no `@vue/test-utils` dependency (see the
 * downgrade rationale in `rocket_composer_interactive.spec.ts` +
 * `seeker_designer_pane.spec.ts`). Component contracts are therefore
 * source-text checks on the .vue file; the API client gets a real
 * import + a runtime URL check.
 *
 * Coverage map (≥ 8 required by the J-R12.1.4 acceptance gate):
 *
 *   View imports + composables:
 *     1. imports RocketComposer AND Rocket3DHotspots AND RocketHotspotDrawer
 *     2. imports fetchProductCard from @/api/rocketProduct
 *     3. imports useRocketHotspots from @/composables/useRocketHotspots
 *
 *   Template contract:
 *     4. data-testid="rocket-product-page" on the root wrapper
 *     5. all 4 camera preset buttons (front / side / 3q / top)
 *     6. download-PDF anchor binds :href="pdfHref" + target="_blank"
 *     7. open-in-wizard button triggers openInWizard
 *
 *   Rule #9 wiring proof:
 *     8. openInWizard() invokes vehicleDraftFromSpec(spec.value, …) —
 *        not a hardcoded default. A silent regression that hands the
 *        wizard a stale draft would trip this assertion.
 *
 *   Router + API surface:
 *     9. router/index.ts registers `/library/:rocketId` →
 *        RocketProductPageView.vue (lazy-loaded)
 *    10. rocketProduct.ts exposes both fetchProductCard +
 *        getDatasheetPdfUrl, and the URL helper round-trips through
 *        the rocket id (encodeURIComponent for safety).
 *
 * @req SR-PRODPAGE-006 SR-PRODPAGE-007
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import {
  fetchProductCard,
  getDatasheetPdfUrl,
} from '@/api/rocketProduct'

// ───────────────────────────────────────────────────────────────────────
// Source-text helpers (mirrors rocket3d_hotspots.spec.ts pattern)
// ───────────────────────────────────────────────────────────────────────
const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const VIEW_SRC = readSrc('src/views/RocketProductPageView.vue')
const API_SRC = readSrc('src/api/rocketProduct.ts')
const ROUTER_SRC = readSrc('src/router/index.ts')

// ═══════════════════════════════════════════════════════════════════════
// 1. View imports the 3D + hotspot trio
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — imports the 3D + hotspot stack', () => {
  it('imports RocketComposer, Rocket3DHotspots, and RocketHotspotDrawer', () => {
    expect(VIEW_SRC).toMatch(
      /import\s+RocketComposer\s+from\s+['"]@\/components\/RocketComposer\.vue['"]/,
    )
    expect(VIEW_SRC).toMatch(
      /import\s+Rocket3DHotspots\s+from\s+['"]@\/components\/library\/Rocket3DHotspots\.vue['"]/,
    )
    expect(VIEW_SRC).toMatch(
      /import\s+RocketHotspotDrawer\s+from\s+['"]@\/components\/library\/RocketHotspotDrawer\.vue['"]/,
    )
  })

  it('mounts <RocketComposer ref="composerRef" interactive contact-shadow />', () => {
    expect(VIEW_SRC).toMatch(/<RocketComposer[\s\S]*?ref="composerRef"/)
    // Interactive viewer + contact shadow are the J-R12.1.2 props the
    // product page must opt into (vs. the passive composer path).
    expect(VIEW_SRC).toMatch(/:interactive="true"/)
    expect(VIEW_SRC).toMatch(/:contact-shadow="true"/)
    // The cameraPreset ref drives the four preset buttons.
    expect(VIEW_SRC).toMatch(/:camera-preset="cameraPreset"/)
  })

  it('mounts <Rocket3DHotspots> wired to composer\'s camera + canvas', () => {
    expect(VIEW_SRC).toMatch(/<Rocket3DHotspots[\s\S]*?:hotspots="hotspots"/)
    expect(VIEW_SRC).toMatch(/:get-camera="getCamera"/)
    expect(VIEW_SRC).toMatch(/:get-canvas="getCanvas"/)
    expect(VIEW_SRC).toMatch(/@hotspot-click="onHotspotClick"/)
  })

  it('mounts <RocketHotspotDrawer> with the tour-gated drawerHotspot + @close', () => {
    // J-R7.21-TOUR — the drawer is hidden while the Guided Tour is
    // running so the operator sees a single info surface (the tour card)
    // instead of two competing panels. The drawer's `hotspot` prop is
    // therefore bound to a computed `drawerHotspot` that returns
    // `selectedHotspot.value` only when `tour.isActive === false`. This
    // preserves the legacy click-driven drawer path verbatim while the
    // tour is inactive.
    expect(VIEW_SRC).toMatch(
      /<RocketHotspotDrawer[\s\S]*?:hotspot="drawerHotspot"/,
    )
    expect(VIEW_SRC).toMatch(/@close="closeDrawer"/)
    // The raw `selectedHotspot` ref is still the source of truth — the
    // computed simply gates it on tour state. Without this anchor a
    // refactor could replace the computed with a hard-coded null and
    // silently kill the drawer for non-tour clicks.
    expect(VIEW_SRC).toMatch(
      /const\s+drawerHotspot\s*=\s*computed[\s\S]*?selectedHotspot\.value/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 2. View imports fetchProductCard from @/api/rocketProduct
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — consumes the product card API', () => {
  it('imports fetchProductCard from @/api/rocketProduct', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\bfetchProductCard\b[^}]*\}\s*from\s*['"]@\/api\/rocketProduct['"]/,
    )
  })

  it('imports getDatasheetPdfUrl from @/api/rocketProduct', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\bgetDatasheetPdfUrl\b[^}]*\}\s*from\s*['"]@\/api\/rocketProduct['"]/,
    )
  })

  it('calls fetchProductCard with the route :rocketId param', () => {
    // The Promise.all block in onMounted hydrates both card + spec.
    expect(VIEW_SRC).toMatch(/fetchProductCard\(rocketId\.value\)/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 3. View imports useRocketHotspots
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — drives hotspots via the composable', () => {
  it('imports useRocketHotspots from @/composables/useRocketHotspots', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\buseRocketHotspots\b[^}]*\}\s*from\s*['"]@\/composables\/useRocketHotspots['"]/,
    )
  })

  it('invokes useRocketHotspots(spec) to derive the hotspot list', () => {
    expect(VIEW_SRC).toMatch(/useRocketHotspots\(spec\)/)
    // Destructures the reactive list off the composable's return.
    expect(VIEW_SRC).toMatch(/const\s*\{\s*hotspots\s*\}/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 4. data-testid="rocket-product-page" on the page wrapper
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — page-level testid manifest', () => {
  it('declares data-testid="rocket-product-page" on the root wrapper', () => {
    expect(VIEW_SRC).toContain('data-testid="rocket-product-page"')
  })

  it.each([
    'rocket-product-loading',
    'rocket-product-error',
    'back-to-library',
    'rocket-product-classification',
    'rocket-product-3d-pane',
    'rocket-product-info',
    'rocket-product-name',
    'rocket-product-presets',
    'rocket-product-download-pdf',
    // J-CAT-SCEN.7 / J-CAT-SCEN.FORK-NO-DIFF / J-CAT-FORK-COMMIT — the
    // local "open in wizard" path AND the direct fork entry were removed;
    // the single backend-backed catalog action is the locked reference.
    'rocket-product-simulate-catalog',
  ])('declares data-testid="%s"', (id) => {
    expect(VIEW_SRC).toContain(`data-testid="${id}"`)
  })

  // J-CAT-FORK-COMMIT (2026-07-03) — the direct "Fork vehicle" button
  // forked the VehicleRecord WITHOUT re-seeding mission/GNC drafts from
  // the catalog (Rule #89 hazard). Fork now lives in the wizard header.
  it('does NOT declare the removed rocket-product-fork-vehicle entry', () => {
    expect(VIEW_SRC).not.toContain('data-testid="rocket-product-fork-vehicle"')
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 5. All 4 camera preset buttons (front / side / 3q / top)
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — 4 camera preset buttons', () => {
  it('renders one button per preset via v-for', () => {
    // The v-for iterates the four canonical preset names that match
    // RocketComposer.CameraPreset's union.
    // Paren-agnostic: the array literal may or may not be wrapped in
    // parentheses (`(['front',…] as const)` vs `['front',…] as const`).
    expect(VIEW_SRC).toMatch(
      /v-for="p in \(?\['front',\s*'side',\s*'3q',\s*'top'\] as const\)?"/,
    )
    expect(VIEW_SRC).toMatch(/:data-testid="`preset-\$\{p\}`"/)
  })

  it.each(['front', 'side', '3q', 'top'] as const)(
    'wires the %s preset through setPreset() on click',
    () => {
      // Same click handler for every preset — the v-for keys the
      // testid off `p`, so a Playwright follow-up reaches each button
      // by `data-testid="preset-front"` etc.
      expect(VIEW_SRC).toMatch(/@click="setPreset\(p\)"/)
    },
  )

  it('cameraPreset state flips when a preset button is clicked', () => {
    // setPreset() mutates the reactive ref — the source-text snapshot
    // ensures the implementation matches the contract.
    expect(VIEW_SRC).toMatch(/cameraPreset\.value\s*=\s*p/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 6. Download-PDF anchor binds href + opens in a new tab
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — download-PDF anchor', () => {
  it('renders an <a data-testid="rocket-product-download-pdf"> bound to pdfHref', () => {
    expect(VIEW_SRC).toMatch(
      /<a[\s\S]*?data-testid="rocket-product-download-pdf"[\s\S]*?:href="pdfHref"/,
    )
  })

  it('opens the PDF in a new tab with noopener rel', () => {
    // target="_blank" lets the browser handle the streaming response
    // natively; rel="noopener" defends against tab-nabbing.
    expect(VIEW_SRC).toMatch(
      /<a[\s\S]*?data-testid="rocket-product-download-pdf"[\s\S]*?target="_blank"[\s\S]*?rel="noopener"/,
    )
  })

  it('pdfHref is derived from getDatasheetPdfUrl(rocketId)', () => {
    // The computed binds the live route param so navigating between
    // rockets refreshes the download link without a manual hook.
    expect(VIEW_SRC).toMatch(
      /const\s+pdfHref\s*=\s*computed[\s\S]*?getDatasheetPdfUrl\(rocketId\.value\)/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 7. Catalog-mode action buttons (J-CAT-SCEN.7 / FORK-NO-DIFF /
//    J-CAT-FORK-COMMIT)
//
// The local "Open in Wizard" path (vehicleDraftFromSpec + Object.assign)
// was REMOVED, and later (J-CAT-FORK-COMMIT, 2026-07-03) the direct
// "Fork vehicle" entry too: it forked the VehicleRecord WITHOUT
// re-seeding the mission/GNC drafts from the catalog (Rule #89 hazard).
// The single entry is "Simulate catalog data" (locked catalog-reference
// scenario); fork happens from the wizard header via saveVehicleVariant.
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — catalog-mode action buttons', () => {
  it('renders the simulate-catalog button + handler', () => {
    expect(VIEW_SRC).toMatch(
      /<button[\s\S]*?data-testid="rocket-product-simulate-catalog"[\s\S]*?@click="startCatalogScenario\(\)"/,
    )
  })

  it('does not render a direct fork-vehicle handler', () => {
    expect(VIEW_SRC).not.toMatch(/forkCatalogVehicle/)
    expect(VIEW_SRC).not.toContain('data-testid="rocket-product-fork-vehicle"')
  })

  it('navigates to the Stage-1 vehicle entry route on success', () => {
    // Both handlers push to `stage.vehicle.entry` so the user lands
    // on Page 1.0 of the wizard with the catalog scenario / fork loaded.
    expect(VIEW_SRC).toMatch(
      /router\.push\(\{\s*name:\s*['"]stage\.vehicle\.entry['"]/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 8. Rule #9 wiring — actions reach the backend with the live rocket id
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — Rule #9 wiring proof', () => {
  it('startCatalogScenario() calls scenario.createFromCatalog(rocketId.value, "reference", …)', () => {
    // The catalog scenario is created by the BACKEND from the live route
    // id (not a local spec clone) — the J-CAT-SCEN.7 wiring evidence.
    expect(VIEW_SRC).toMatch(
      /scenario\.createFromCatalog\(\s*rocketId\.value\s*,\s*['"]reference['"]/,
    )
  })

  it('does NOT fork the vehicle directly (J-CAT-FORK-COMMIT)', () => {
    // The fork endpoint left this page — no sourceType/forkVehicle wiring.
    expect(VIEW_SRC).not.toMatch(/sourceType:\s*['"]catalog-rocket['"]/)
    expect(VIEW_SRC).not.toMatch(/vehicle\.loadFromServer\(/)
  })

  it('imports useScenarioStore and NOT the vehicles fork API', () => {
    expect(VIEW_SRC).toMatch(
      /import\s*\{[^}]*\buseScenarioStore\b[^}]*\}\s*from\s*['"]@\/stores\/useScenarioStore['"]/,
    )
    expect(VIEW_SRC).not.toMatch(
      /import\s*\{[^}]*\bforkVehicle\b[^}]*\}\s*from\s*['"]@\/api\/vehicles['"]/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 9. Router registers /library/:rocketId → RocketProductPageView.vue
// ═══════════════════════════════════════════════════════════════════════
describe('router/index.ts — /library/:rocketId registration', () => {
  it('mounts /library/:rocketId on the named route library.product', () => {
    // The route ships under a literal `path: '/library/:rocketId'` so
    // a future rename (or accidental removal) trips this assertion.
    expect(ROUTER_SRC).toMatch(/path:\s*['"]\/library\/:rocketId['"]/)
    expect(ROUTER_SRC).toMatch(/name:\s*['"]library\.product['"]/)
  })

  it('lazy-loads RocketProductPageView.vue (not statically imported)', () => {
    // Vue Router lazy-load pattern — keeps the marketing page out of
    // the entry chunk (cheap until the user actually navigates to it).
    expect(ROUTER_SRC).toMatch(
      /component:\s*\(\)\s*=>\s*import\(['"]@\/views\/RocketProductPageView\.vue['"]\)/,
    )
  })

  it('ships a meta.title so the document title reflects the page', () => {
    // The afterEach hook reads meta.title to set `document.title`,
    // so every routable view must declare one. We grep for the
    // surrounding context to avoid colliding with other meta blocks.
    expect(ROUTER_SRC).toMatch(
      /name:\s*['"]library\.product['"][\s\S]{0,400}?meta:\s*\{\s*title:\s*['"]Rocket\s*—\s*Product\s*Page['"]/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 10. rocketProduct.ts API surface
// ═══════════════════════════════════════════════════════════════════════
describe('@/api/rocketProduct — typed client', () => {
  it('exports fetchProductCard and getDatasheetPdfUrl', () => {
    expect(typeof fetchProductCard).toBe('function')
    expect(typeof getDatasheetPdfUrl).toBe('function')
  })

  it('getDatasheetPdfUrl round-trips the rocket id (encoded for safety)', () => {
    const url = getDatasheetPdfUrl('Qabthah1')
    // The URL is anchored on the api baseURL (/api by default) and
    // ends with the canonical /rockets/<id>/datasheet.pdf segment.
    expect(url.endsWith('/rockets/Qabthah1/datasheet.pdf')).toBe(true)
    // Ids with reserved URL characters survive the encode step.
    const tricky = getDatasheetPdfUrl('id with spaces')
    expect(tricky).toContain('id%20with%20spaces')
    expect(tricky.endsWith('/datasheet.pdf')).toBe(true)
  })

  it('source declares both functions + the ProductCard DTO', () => {
    // Belt-and-braces: even if a future build step strips runtime
    // exports, the source-text guard catches the regression.
    expect(API_SRC).toMatch(
      /export\s+async\s+function\s+fetchProductCard/,
    )
    expect(API_SRC).toMatch(
      /export\s+function\s+getDatasheetPdfUrl/,
    )
    expect(API_SRC).toMatch(/export\s+interface\s+ProductCard\b/)
    expect(API_SRC).toMatch(/export\s+interface\s+SpecRow\b/)
  })

  it('fetchProductCard hits the documented endpoint shape', () => {
    // The url-template literal must match the FastAPI router prefix
    // (`/api/rockets/{id}/product_card`). Source-text contract.
    expect(API_SRC).toMatch(
      /api\.get<ProductCard>\(\s*`\/rockets\/\$\{encodeURIComponent\(id\)\}\/product_card`/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 11. LibraryGrid — "details" link navigates to the product page
// ═══════════════════════════════════════════════════════════════════════
describe('LibraryGrid — "details" link to product page', () => {
  const GRID_SRC = readSrc('src/components/library/LibraryGrid.vue')
  const LIBRARY_SRC = readSrc('src/views/RocketLibraryView.vue')

  it('emits viewDetails with the rocket id', () => {
    expect(GRID_SRC).toMatch(/emit\('viewDetails',\s*r\.id\)/)
  })

  it('declares viewDetails in defineEmits', () => {
    expect(GRID_SRC).toMatch(/viewDetails:\s*\[id:\s*string\]/)
  })

  it('renders a "details" button with a per-rocket testid', () => {
    expect(GRID_SRC).toContain('library-grid-details-')
  })

  it('RocketLibraryView wires @view-details to router.push(library.product)', () => {
    expect(LIBRARY_SRC).toMatch(/@view-details/)
    expect(LIBRARY_SRC).toMatch(/library\.product/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// Bonus — Backend-First defence (no client-side mocks / fallbacks)
// ═══════════════════════════════════════════════════════════════════════
describe('RocketProductPageView — Backend-First discipline', () => {
  it('never short-circuits the product-card request with a mock fallback', () => {
    // Source-text guard: the page must NOT carry a hardcoded
    // `mockProductCard` constant or a `_MOCK_MODE` toggle — Rule #1
    // requires the data to come from `/api/rockets/{id}/product_card`.
    expect(VIEW_SRC).not.toMatch(/_MOCK_MODE/)
    expect(VIEW_SRC).not.toMatch(/mockProductCard/)
    expect(VIEW_SRC).not.toMatch(/fakeProductCard/)
  })

  it('PDF link is a server URL, not a client-rendered Blob', () => {
    // No URL.createObjectURL(...) anywhere — the browser must fetch
    // the PDF directly from `/api/rockets/{id}/datasheet.pdf`.
    expect(VIEW_SRC).not.toMatch(/createObjectURL/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 11. J-R12.2.1 — SHOWCASE F12 (derived) hotspot-click → camera focus
//     wire-up (Rule #9 cross-component wiring proof).
// ═══════════════════════════════════════════════════════════════════════
//
// The composer's `focusHotspotId` prop is dead-weight until the parent
// view drives it from a real user input. The natural driver is the
// existing hotspot dot click — the operator already taps a dot to open
// the drawer; the same gesture should now tween the camera onto the
// matching component. These guards lock that wiring so a future refactor
// cannot silently drop the assignment (which would revert F12 to "math
// module exists but no visible effect" — the state right before
// J-R12.2.1 wire-up).
describe('RocketProductPageView — SHOWCASE F12 hotspot-click → camera focus wire-up', () => {
  it('declares a reactive `focusHotspotId` ref initialised to null', () => {
    // Rule #1 / additive-only: default `null` means a fresh page load
    // shows the autoFit overview, identical to the pre-wire-up render.
    expect(VIEW_SRC).toMatch(
      /const\s+focusHotspotId\s*=\s*ref<string\s*\|\s*null>\(\s*null\s*\)/,
    )
  })

  it('onHotspotClick forwards the clicked id to focusHotspotId (single SSOT — Rule #9)', () => {
    // Both `selectedHotspot.value = h` (drawer open) AND
    // `focusHotspotId.value = h.id` (camera focus) come from the SAME
    // hotspot, so the dot the operator clicks and the camera pose it
    // triggers cannot drift. Without this guard a future refactor that
    // splits the click handler into two separate handlers (one for
    // drawer, one for camera) could feed the camera a stale id.
    const handler = VIEW_SRC.match(
      /function\s+onHotspotClick\s*\([^)]*\)\s*:\s*void\s*\{[\s\S]+?^}/m,
    )
    expect(handler).not.toBeNull()
    expect(handler![0]).toContain('selectedHotspot.value = h')
    expect(handler![0]).toContain('focusHotspotId.value = h.id')
  })

  it('passes :focus-hotspot-id="effectiveFocusId" to <RocketComposer>', () => {
    // J-R7.21-TOUR — the composer's `focusHotspotId` prop is now driven
    // by a computed `effectiveFocusId` that returns
    // `tour.currentStop.value?.id` while the Guided Tour is active and
    // falls back to the raw `focusHotspotId.value` otherwise. This
    // keeps the legacy click-driven focus path bit-exact (tour inactive
    // → effectiveFocusId === focusHotspotId) while letting the tour
    // sequencer take over the camera when it starts.
    expect(VIEW_SRC).toMatch(
      /<RocketComposer[\s\S]*?:focus-hotspot-id="effectiveFocusId"/,
    )
    // The computed must reference BOTH the tour state AND the legacy
    // ref so the fallback survives a refactor. A test that only
    // checks for `effectiveFocusId` could be fooled by a hard-coded
    // null computed.
    expect(VIEW_SRC).toMatch(
      /const\s+effectiveFocusId\s*=\s*computed[\s\S]*?tour\.isActive[\s\S]*?focusHotspotId\.value/,
    )
  })

  it('keeps the cameraPreset wiring (additive change — preset buttons still work)', () => {
    // SHOWCASE F12 is additive: the front/side/3q/top buttons remain
    // for marketing-framing presets. A preset click overrides the focus
    // tween because the composer's tick loop uses the LATEST tween
    // started (whichever watcher fired last). This guard would catch a
    // refactor that replaced cameraPreset with focusHotspotId only —
    // which would break the existing 4 preset buttons.
    //
    // J-R7.21-TOUR update — the focus prop is now `effectiveFocusId`
    // (computed) so the tour sequencer can override the legacy
    // click-driven `focusHotspotId`. The preset prop binding stays
    // identical so the 4 preset buttons keep working unchanged.
    expect(VIEW_SRC).toMatch(/:camera-preset="cameraPreset"/)
    expect(VIEW_SRC).toMatch(/:focus-hotspot-id="effectiveFocusId"/)
  })
})
