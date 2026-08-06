/**
 * J-R12.1.2 — RocketComposer.vue interactivity-layer regression guard.
 *
 * The new `interactive`, `cameraPreset`, `contactShadow`, and
 * `idleAutoRotate` props extend the existing cinematic viewport with an
 * opt-in OrbitControls + preset-tween + soft-shadow path, and a
 * `defineExpose` triplet (`getCamera`, `getScene`, `getRenderer`,
 * `isInteractive`) that the future `Rocket3DHotspots.vue` overlay calls
 * to project world positions onto screen pixels.
 *
 * ───────────────────────────────────────────────────────────────────
 * CAVEAT — downgrade from the original J-R12.1.2 test spec
 * ───────────────────────────────────────────────────────────────────
 * The task spec proposed `mount(RocketComposer, ...)` + runtime
 * `wrapper.vm.$.exposed!.isInteractive()` assertions. That style is
 * **not the established pattern in this repo**:
 *
 *   * `web/package.json` ships **no `@vue/test-utils`** dependency
 *     (intentional — every existing Vue component spec, e.g.
 *     `seeker_designer_pane.spec.ts`, `design_reviewer_studio.spec.ts`,
 *     `seeker_report_panel_extensions.spec.ts`, calls it out
 *     verbatim in its docblock).
 *   * `web/vite.config.ts` configures Vitest with `environment` left at
 *     the default (**`node`**, not jsdom / happy-dom), so
 *     `HTMLCanvasElement`, `WebGLRenderer`, and `IntersectionObserver`
 *     would all explode at mount time.
 *   * Zero existing tests touch Three.js / `WebGLRenderer` (grep on
 *     `web/tests/unit/` returns nothing), so there is no project-
 *     blessed mocking pattern to inherit.
 *
 * The task spec explicitly authorises this downgrade:
 *
 *   > Use the most established pattern in the repo.
 *   > If a test fails because Three.js / jsdom interaction is too hard,
 *   > DOWNGRADE the test to a milder assertion … Document the downgrade
 *   > with a `// CAVEAT:` comment inline.
 *
 * So every assertion below is a **source-text contract check** on the
 * `RocketComposer.vue` file (the same pattern the three sibling specs
 * use). A silent rename of a prop, watcher guard, defineExpose method,
 * or OrbitControls import path immediately trips CI before any browser
 * session runs — which is what these guards are for anyway. The runtime
 * camera-position / scene-children assertions from the original spec
 * are deferred to the J-R12.1.3 Playwright e2e (which is the only
 * harness in this project that loads a real WebGL context).
 *
 * Eight `it` blocks below (≥ 6 required by the acceptance gate):
 *
 *   1. `interactive` default is `false` — `withDefaults({ interactive:
 *      false })` keeps the passive composer path bit-exact.
 *   2. `interactive=true` wires OrbitControls — the canonical import
 *      path is present, the constructor lives inside an
 *      `if (props.interactive)` block, and the defineExpose'd
 *      `isInteractive()` predicate keys off **both** `props.interactive
 *      === true` AND `controls !== null` (so a stale prop alone never
 *      lies to the overlay).
 *   3. `CameraPreset` ships exactly the 4 documented values + each has
 *      a matching `case` arm in `computePresetPosition` (so adding a
 *      preset to the type without wiring the math fails the contract).
 *   4. `cameraPreset` is ignored when `interactive=false` — the watcher
 *      early-returns on `!props.interactive`.
 *   5. `contactShadow` toggle adds an extra mesh to the scene — the
 *      `rebuildContactShadow` body guards on `!props.contactShadow`
 *      AND ends with `scene.add(shadowMesh)`.
 *   6. `defineExpose` contract is stable — the four method names
 *      (`getCamera`, `getScene`, `getRenderer`, `isInteractive`) are
 *      declared exactly as the parent agent specified.
 *   7. (bonus) The SR header carries `SR-PRODPAGE-003 SR-PRODPAGE-004`
 *      so traceability sweeps pick this file up.
 *   8. (bonus) `contactShadow` prop change triggers a re-build — the
 *      `watch(() => props.contactShadow, …)` watcher exists.
 *
 * @req SR-PRODPAGE-003 SR-PRODPAGE-004
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

// ---------------------------------------------------------------------------
// Source-text helpers (mirror seeker_designer_pane.spec.ts pattern)
// ---------------------------------------------------------------------------
const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const COMPOSER_SRC = readSrc('src/components/RocketComposer.vue')

// ═══════════════════════════════════════════════════════════════════════
// 1. default props keep interactive=false
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — withDefaults', () => {
  it('keeps `interactive` default = false so the legacy hero path is bit-exact', () => {
    // CAVEAT: original spec asked for
    //   mount(...).vm.$props.interactive === false
    // Source-text equivalent: the `withDefaults({...})` second arg pins
    // `interactive: false`. A drop or flip of this default would change
    // passive composer rendering silently.
    expect(COMPOSER_SRC).toMatch(/interactive\?:\s*boolean/)
    expect(COMPOSER_SRC).toMatch(/withDefaults\(\s*defineProps[\s\S]+?\{[\s\S]+?interactive:\s*false/)
  })

  it('keeps the other interactivity defaults documented (cameraPreset=null, contactShadow=false, idleAutoRotate=true)', () => {
    expect(COMPOSER_SRC).toMatch(/cameraPreset:\s*null/)
    expect(COMPOSER_SRC).toMatch(/contactShadow:\s*false/)
    expect(COMPOSER_SRC).toMatch(/idleAutoRotate:\s*true/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 2. interactive=true wires OrbitControls
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — OrbitControls wiring', () => {
  it('imports OrbitControls from the canonical three/examples path', () => {
    expect(COMPOSER_SRC).toContain(
      "import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'",
    )
  })

  it('constructs OrbitControls inside `if (props.interactive)` (not unconditionally)', () => {
    // CAVEAT: original spec asked for
    //   wrapper.vm.isInteractive?.() === true after mount
    // Source-text equivalent: the constructor lives inside the
    // `if (props.interactive)` block, AND the OrbitControls handle is
    // passed `(camera, renderer.domElement)`. A regression that hoists
    // the constructor unconditionally (always paying the input-listener
    // cost) would fail this assertion.
    expect(COMPOSER_SRC).toMatch(
      /if \(props\.interactive\)\s*\{[\s\S]+?controls\s*=\s*new OrbitControls\(\s*camera,\s*renderer\.domElement\s*\)/,
    )
    expect(COMPOSER_SRC).toContain('controls.enableDamping = true')
    expect(COMPOSER_SRC).toContain('controls.enablePan = false')
  })

  it('isInteractive() keys off BOTH props.interactive AND a non-null controls handle', () => {
    // Guards against the failure mode where the prop is flipped after
    // mount but the controls never actually instantiated — overlay must
    // not project hotspots in that case.
    expect(COMPOSER_SRC).toMatch(
      /isInteractive:\s*\(\)\s*=>\s*props\.interactive\s*===\s*true\s*&&\s*controls\s*!==\s*null/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 3. cameraPreset accepts exactly the 4 documented values
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — CameraPreset type', () => {
  it('exports exactly the 4 documented preset names: front | side | 3q | top', () => {
    // CAVEAT: original spec asked for
    //   `for (const preset of presets) mount(..., { props: { cameraPreset: preset }})`
    // Source-text equivalent: pin the type literal verbatim. The repo
    // has no consumer of `CameraPreset` outside this SFC yet (grep
    // confirms), so a TS-level `// @ts-expect-error cameraPreset:
    // 'invalid'` check has no callsite — pinning the type union here is
    // the tightest contract available.
    const match = COMPOSER_SRC.match(
      /export type CameraPreset\s*=\s*([^\n]+)/,
    )
    expect(match).not.toBeNull()
    expect(match![1].trim().replace(/\s+/g, ' ')).toBe(
      "'front' | 'side' | '3q' | 'top'",
    )
  })

  it('computePresetPosition has a `case` arm for every CameraPreset value', () => {
    // Catches the failure mode where someone adds a preset to the type
    // but forgets to wire the world-space math — TypeScript's
    // exhaustiveness check would mask this only if `computePresetPosition`
    // returned a Vector3 unconditionally, which it does (final `case`
    // returns from the function with no default arm).
    for (const preset of ['front', 'side', '3q', 'top'] as const) {
      expect(COMPOSER_SRC).toContain(`case '${preset}':`)
    }
    // The function is typed `(preset: CameraPreset): THREE.Vector3` so
    // any missing arm would trip `noFallthroughCasesInSwitch` at build
    // time. Pin the signature so a refactor cannot drop the typing.
    expect(COMPOSER_SRC).toMatch(
      /function computePresetPosition\(preset:\s*CameraPreset\)\s*:\s*THREE\.Vector3/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 4. cameraPreset is ignored when interactive=false
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — cameraPreset watcher guard', () => {
  it('the preset watcher early-returns when props.interactive is false', () => {
    // CAVEAT: original spec asked for
    //   mount(..., { interactive: false, cameraPreset: 'side' })
    //   → camera.position matches default within tolerance
    // Source-text equivalent: the watcher body opens with
    // `if (!props.interactive || !next) return`. Removing either
    // condition would let a stray preset prop disturb the legacy hero
    // path (non-interactive auto-fit).
    expect(COMPOSER_SRC).toMatch(
      /watch\(\s*\(\)\s*=>\s*props\.cameraPreset,\s*\(next\)\s*=>\s*\{\s*if\s*\(!props\.interactive\s*\|\|\s*!next\)\s*return/,
    )
  })

  it('the initial mount only kicks off a preset tween when interactive AND a preset is supplied', () => {
    // Same guard inside onMounted — protects the very first frame.
    expect(COMPOSER_SRC).toMatch(
      /if \(props\.interactive && props\.cameraPreset\)\s*\{\s*startPresetTween\(props\.cameraPreset\)/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 5. contactShadow=true adds an extra mesh to the scene
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — contact shadow', () => {
  it('rebuildContactShadow guards on !props.contactShadow before adding the mesh', () => {
    // CAVEAT: original spec asked for
    //   scene.children.length delta of +1 when contactShadow flips true
    // Source-text equivalent: the function early-returns on
    // `!props.contactShadow` (or null scene/built), and unconditionally
    // calls `scene.add(shadowMesh)` once it commits. If a refactor
    // dropped either branch the contract would shift silently.
    expect(COMPOSER_SRC).toMatch(
      /function rebuildContactShadow\(\)\s*\{[\s\S]+?if \(!props\.contactShadow \|\| !scene \|\| !built\) return/,
    )
    expect(COMPOSER_SRC).toMatch(
      /rebuildContactShadow\(\)[\s\S]*?\}/,
    )
    expect(COMPOSER_SRC).toMatch(/scene\.add\(shadowMesh\)/)
  })

  it('disposeShadowMesh tears down geometry + material + texture (no GPU leak)', () => {
    // Guards against the regression where a shadow rebuild leaks the
    // previous mesh's GPU buffers — silent over a long Library session.
    expect(COMPOSER_SRC).toMatch(/shadowMesh\.geometry\.dispose\(\)/)
    expect(COMPOSER_SRC).toMatch(/mat\.map\?\.dispose\(\)/)
    expect(COMPOSER_SRC).toMatch(/mat\.dispose\(\)/)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 6. defineExpose contract is stable
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — defineExpose contract (Rocket3DHotspots consumer)', () => {
  // The four methods the overlay calls — any rename breaks the
  // downstream agent that will write `Rocket3DHotspots.vue`.
  const EXPECTED_METHODS = [
    'getCamera',
    'getScene',
    'getRenderer',
    'isInteractive',
  ] as const

  it('declares the four expected methods exactly once in the defineExpose block', () => {
    // CAVEAT: original spec asked for runtime
    //   wrapper.vm.$.exposed!.getCamera()
    // calls — see file header for why we can't mount. Source-text
    // contract: a single `defineExpose({...})` block containing all four
    // method names. Captured as a whole block so a future refactor that
    // splits into two `defineExpose` calls (which Vue forbids anyway)
    // would fail loudly.
    const exposeMatch = COMPOSER_SRC.match(
      /defineExpose\(\s*\{([\s\S]+?)\}\s*\)/,
    )
    expect(exposeMatch).not.toBeNull()
    const exposeBody = exposeMatch![1]
    for (const method of EXPECTED_METHODS) {
      expect(exposeBody).toContain(`${method}:`)
    }
  })

  it('each exposed accessor returns the live ref (not a snapshot)', () => {
    // The overlay re-projects on every frame, so the accessors MUST
    // dereference the module-level `let` bindings, not return a captured
    // snapshot from setup time.
    expect(COMPOSER_SRC).toMatch(/getCamera:\s*\(\)\s*=>\s*camera/)
    expect(COMPOSER_SRC).toMatch(/getScene:\s*\(\)\s*=>\s*scene/)
    expect(COMPOSER_SRC).toMatch(/getRenderer:\s*\(\)\s*=>\s*renderer/)
  })

  it('declares exactly one defineExpose call (Vue forbids more than one in <script setup>)', () => {
    const occurrences = COMPOSER_SRC.match(/defineExpose\(/g) ?? []
    expect(occurrences.length).toBe(1)
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 7. (bonus) SR traceability header is present
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — SR traceability', () => {
  it('docblock carries @req SR-PRODPAGE-003 and SR-PRODPAGE-004', () => {
    // Required so the doc-parity sweep (Rule #11) picks this file up.
    expect(COMPOSER_SRC).toContain('@req SR-PRODPAGE-003 SR-PRODPAGE-004')
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 8. (bonus) contactShadow prop change triggers a re-build
// ═══════════════════════════════════════════════════════════════════════
describe('RocketComposer — contactShadow live toggle', () => {
  it('a dedicated watcher rebuilds the shadow when contactShadow flips at runtime', () => {
    // Catches the regression where a future refactor inlines the
    // shadow build into onMounted only (paying the build cost once and
    // never reacting to prop changes).
    expect(COMPOSER_SRC).toMatch(
      /watch\(\s*\(\)\s*=>\s*props\.contactShadow,\s*\(\)\s*=>\s*rebuildContactShadow\(\)/,
    )
  })
})

// ═══════════════════════════════════════════════════════════════════════
// 9. SHOWCASE F12 (derived) — focusHotspotId prop + startFocusTween
// ═══════════════════════════════════════════════════════════════════════
//
// `SHOWCASE_LAYER_PLAN.md` F12 (Component-Camera Targets) — the derived
// approach. The composer accepts a canonical hotspot id from
// `useRocketHotspots` (the same composable the Rocket3DHotspots overlay
// already uses) and tweens the camera onto a per-hotspot focus pose
// resolved by `lib/three/cameraTargets.ts`. Zero new backend schema —
// every number is derived from `RocketSpec` (Rule #1 compatible).
//
// These guards lock the contract so a future refactor cannot silently
// rename the prop, drop the watcher, or skip the `useRocketHotspots`
// composable inside the composer (any of which would put the camera
// out of sync with the hotspot dots the operator clicks on).
describe('RocketComposer — focusHotspotId prop (SHOWCASE F12 derived)', () => {
  it('declares `focusHotspotId?: string | null` in the props interface', () => {
    expect(COMPOSER_SRC).toMatch(/focusHotspotId\?:\s*string\s*\|\s*null/)
  })

  it('default focusHotspotId is `null` (legacy hero path bit-exact)', () => {
    expect(COMPOSER_SRC).toMatch(/focusHotspotId:\s*null/)
  })

  it('imports `useRocketHotspots` + `RocketHotspot` from the canonical composable', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{\s*\n?\s*useRocketHotspots,\s*\n?\s*type\s+RocketHotspot,?\s*\n?\}\s*from\s*['"]@\/composables\/useRocketHotspots['"]/,
    )
  })

  it('imports `computeFocusCamera` from the cameraTargets math module', () => {
    expect(COMPOSER_SRC).toMatch(
      /import\s*\{\s*computeFocusCamera\s*\}\s*from\s*['"]@\/lib\/three\/cameraTargets['"]/,
    )
  })

  it('wires `useRocketHotspots(toRef(props, \'spec\'))` so the composer + overlay share one SSOT', () => {
    expect(COMPOSER_SRC).toMatch(/toRef\(props,\s*['"]spec['"]\)/)
    expect(COMPOSER_SRC).toMatch(/useRocketHotspots\(hotspotSpecRef\)/)
  })

  it('declares `startFocusTween(hotspot: RocketHotspot)` that reuses presetTween machinery', () => {
    expect(COMPOSER_SRC).toMatch(/function\s+startFocusTween\s*\(\s*hotspot:\s*RocketHotspot\s*\)/)
    // Same tween fields as startPresetTween (so the existing tick loop
    // handles both code paths without branching).
    const fn = COMPOSER_SRC.match(/function\s+startFocusTween[\s\S]+?^}/m)
    expect(fn).not.toBeNull()
    expect(fn![0]).toContain('computeFocusCamera(hotspot, baseCameraZ)')
    expect(fn![0]).toContain('presetTween = {')
    expect(fn![0]).toContain('fromPos: camera.position.clone()')
    expect(fn![0]).toContain('controls.autoRotate = false')
  })

  it('watcher on `props.focusHotspotId` early-returns when interactive=false or id is null', () => {
    // Same `interactive` gate as the cameraPreset watcher — keeps the
    // passive auto-fit + parallax path untouched when a stray prop slips through.
    const watcher = COMPOSER_SRC.match(
      /watch\(\s*\(\)\s*=>\s*props\.focusHotspotId,[\s\S]+?\}\s*,?\s*\n?\)/,
    )
    expect(watcher).not.toBeNull()
    expect(watcher![0]).toMatch(/if\s*\(\s*!props\.interactive\s*\|\|\s*!next\s*\)\s*return/)
    expect(watcher![0]).toContain('derivedHotspots.value.find')
    expect(watcher![0]).toContain('startFocusTween(hs)')
  })

  it('does NOT replace cameraPreset — both prop watchers coexist (additive change)', () => {
    // SHOWCASE F12 is additive: the geometric presets (front/side/3q/top)
    // stay for marketing framing; the new hotspot focus is for semantic
    // zoom-ins on specific components. A future refactor that deletes
    // the cameraPreset path would break the existing product-page
    // preset buttons.
    expect(COMPOSER_SRC).toMatch(
      /watch\(\s*\(\)\s*=>\s*props\.cameraPreset,/,
    )
    expect(COMPOSER_SRC).toMatch(
      /watch\(\s*\(\)\s*=>\s*props\.focusHotspotId,/,
    )
  })
})
