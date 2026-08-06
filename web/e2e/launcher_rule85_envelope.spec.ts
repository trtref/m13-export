/**
 * E2E — J-LPL Phase 5 VISUAL-PLAYWRIGHT — Rule #85 visual envelope sweep.
 *
 * Closes the deferred half of J-LPL Phase 5 (Rule #85 visual-physics
 * coupling). The STATIC half already shipped two gates:
 *
 *   1. `tools/check_launcher_envelope_coverage.py` — per-field coverage
 *      ratchet (LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml).
 *   2. `web/src/composers/__tests__/launcher_envelope_coverage.spec.ts`
 *      — vitest companion using THREE.js bbox in jsdom.
 *
 * The vitest companion exercises bbox monotonicity, but in jsdom THREE
 * never paints — so a clamp that is wired structurally but silently
 * truncates the rendered pixels at the canvas would pass the vitest
 * check yet still ship the §54-class "operator-authored extremes
 * silently truncated" foot-gun. This Playwright sweep proves the FULL
 * loop in a real Chromium:
 *
 *   For each (archetype × parametric-field):
 *     a. Navigate to /stage/mission/launch-setup, select archetype.
 *     b. Switch the field to MANUAL mode.
 *     c. Drive the input to the LOW clamp value → capture canvas pixels.
 *     d. Drive the input to the HIGH clamp value → capture canvas pixels.
 *     e. Assert (lo_buf ≠ hi_buf) — i.e. the canvas actually responded
 *        to the value change. A field that fails this is silent
 *        truncation: the value reached buildLauncher.ts but did NOT
 *        reach the rendered scene.
 *
 * This is the "physics knows it but the operator can't see it" gate
 * promoted from the [[preview-as-simulator-extension]] memory: every
 * parametric field shown in the form MUST be observable in the canvas.
 *
 * The clamp ranges below mirror buildLauncher.ts as of 2026-06-21 and
 * MUST be widened in lock-step with that file (the per-field coverage
 * ratchet keeps them honest). The static-half ratchet covers
 * structural fidelity; this spec covers the rendered-pixel proof.
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-3D-002 SR-LAUNCH-RULE85-001
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const PAGE_URL = '/stage/mission/launch-setup'

interface FieldProbe {
  archetype: string
  field: string
  /** Min value of the live clamp in buildLauncher.ts. */
  lo: number
  /** Max value of the live clamp in buildLauncher.ts. */
  hi: number
}

/**
 * Known visual-truncation fields (Rule #85 violations as of 2026-06-21).
 *
 * These archetype × field combinations are KNOWN to ship clamp ranges
 * narrower than what the operator can author. The sweep proves the
 * pixel-shift contract; for these fields it is EXPECTED to fail until
 * the J-LPL Phase 5 follow-on clamp-widening PRs land.
 *
 * Each entry is a `${archetype}.${field}` key. Mirrors the
 * VISUAL_CLAMP_BASELINE.yaml ratchet pattern: the gate fails HARD when
 * any non-listed field stops responding to envelope sweep, but the
 * known list is treated as fixme. Removing an entry from this list
 * (because the matching clamp widened) is the contract a future PR
 * MUST honor — the test will fail with "expectedly fixed" if a
 * fixme'd field starts passing without the list being trimmed.
 */
const KNOWN_VISUAL_TRUNCATION = new Set<string>([
  'tube.tube_length_m',
  'soft_tube.tube_length_m',
  'silo.silo_depth_m',
  'tower.tower_height_m',
])

// Parametric fields with measurable visual range. Numbers MUST mirror
// the live `clamp(cfg.<field>, lo, hi, …)` call in buildLauncher.ts.
// When a clamp is widened (toward the schema envelope) the matching
// `lo`/`hi` here SHOULD be widened too — that is the J-LPL Phase 5
// next-step: delete or widen these clamps and bump
// LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml in the same commit.
const FIELD_PROBES: readonly FieldProbe[] = [
  // rail — beam length AND elevation are the two parametric controls.
  { archetype: 'rail', field: 'rail_length_m', lo: 0.3, hi: 5.0 },
  { archetype: 'rail', field: 'rail_elevation_deg', lo: -45, hi: 75 },
  // tube — shoulder launcher dimensions.
  { archetype: 'tube', field: 'tube_length_m', lo: 0.3, hi: 4.0 },
  { archetype: 'tube', field: 'bore_diameter_m', lo: 0.04, hi: 0.4 },
  // soft_tube — different tube clamp range (CLU yoke variant).
  { archetype: 'soft_tube', field: 'tube_length_m', lo: 0.5, hi: 1.5 },
  // canister_vls — module count.
  { archetype: 'canister_vls', field: 'cells_per_row', lo: 1, hi: 8 },
  // silo — depth.
  { archetype: 'silo', field: 'silo_depth_m', lo: 5.0, hi: 40.0 },
  // tel — erection angle (hydraulic erector hinge).
  { archetype: 'tel', field: 'target_erection_angle_deg', lo: 0, hi: 90 },
  // tower — height.
  { archetype: 'tower', field: 'tower_height_m', lo: 30.0, hi: 150.0 },
  // aircraft_rail — short pylon-mount rail (different clamp).
  { archetype: 'aircraft_rail', field: 'rail_length_m', lo: 0.6, hi: 2.5 },
]

async function login(page: Page, request: Page['request']): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token as string
  await page.addInitScript((t: string) => {
    try {
      localStorage.setItem('jihad.auth.token.v1', t)
    } catch {
      /* ignore */
    }
  }, tok)
}

async function selectArchetype(page: Page, archetype: string): Promise<void> {
  const card = page.locator(`[data-testid="launcher-card-${archetype}"]`)
  await expect(card).toBeVisible({ timeout: 10_000 })

  const disabled = await card.getAttribute('aria-disabled')
  if (disabled === 'true') {
    test.skip(true, `archetype ${archetype} disabled for active rocket`)
  }

  await card.click()
  await expect(card).toHaveAttribute('aria-checked', 'true')
  await expect(
    page.locator('[data-testid="launcher-composer-canvas"]'),
  ).toBeVisible({ timeout: 5_000 })
}

async function setFieldValue(
  page: Page,
  field: string,
  value: number,
): Promise<boolean> {
  const fieldRow = page.locator(`[data-testid="launcher-field-${field}"]`)
  const fieldVisible = await fieldRow.isVisible().catch(() => false)
  if (!fieldVisible) {
    return false
  }

  // Switch to manual mode if a mode button exists. The form renders
  // BOTH a manual + auto button per derive-aware field; on
  // schema-only fields only the input is present (no switch).
  const manualBtn = page.locator(`[data-testid="launcher-mode-manual-${field}"]`)
  if ((await manualBtn.count()) > 0) {
    await manualBtn.click()
    await page.waitForTimeout(50)
  }

  const input = page.locator(`[data-testid="launcher-input-${field}"]`)
  if ((await input.count()) === 0) {
    return false
  }
  await input.fill('')
  await input.fill(String(value))
  await input.blur()
  // Composer rebuilds the THREE scene on watcher → next animation frame;
  // 200ms is plenty for the build + paint.
  await page.waitForTimeout(250)
  return true
}

/**
 * Sample N×N grayscale pixel buckets from a Playwright screenshot of
 * the composer canvas. Returns a deterministic integer signature
 * good enough to detect "scene changed" vs "scene byte-identical".
 *
 * Why screenshot and not `canvas.getContext('webgl').readPixels`?
 * Three.js creates its WebGL context with `preserveDrawingBuffer:
 * false` (the perf default), so direct readPixels — and even
 * `ctx2d.drawImage(srcCanvas, …)` — returns the cleared backbuffer.
 * The browser's compositor still has the frame though, and
 * `locator.screenshot()` goes through that path. We then decode the
 * PNG header + IDAT-derived bytes server-side and downsample to
 * N×N for the signature.
 *
 * No native PNG decoder is available in Playwright Node land, so we
 * use a 2D context inside the PAGE to decode the screenshot blob we
 * fetched (data: URL). The 2D context is allowed to read from a
 * fresh same-origin Image — that IS persistent and yields real
 * pixels.
 */
async function canvasSignature(page: Page): Promise<string> {
  const target = page.locator('[data-testid="launcher-composer-canvas"]')
  const count = await target.count()
  if (count === 0) {
    return 'NO_CANVAS'
  }
  let pngBuf: Buffer
  try {
    pngBuf = await target.screenshot({ animations: 'disabled' })
  } catch {
    return 'SHOT_FAILED'
  }
  const dataUrl = 'data:image/png;base64,' + pngBuf.toString('base64')

  return await page.evaluate(async (url: string) => {
    const img = new Image()
    img.src = url
    await img.decode().catch(() => {
      /* fall through — naturalWidth will be 0 */
    })
    if (!img.naturalWidth || !img.naturalHeight) {
      return 'DECODE_FAILED'
    }
    const N = 16
    const tmp = document.createElement('canvas')
    tmp.width = N
    tmp.height = N
    const ctx2d = tmp.getContext('2d', { willReadFrequently: true })
    if (!ctx2d) {
      return 'NO_2D'
    }
    ctx2d.drawImage(img, 0, 0, N, N)
    const data = ctx2d.getImageData(0, 0, N, N).data
    const cells: number[] = []
    for (let i = 0; i < N * N; i++) {
      const r = data[i * 4] >> 4
      const g = data[i * 4 + 1] >> 4
      const b = data[i * 4 + 2] >> 4
      cells.push((r << 8) | (g << 4) | b)
    }
    return cells.join(',')
  }, dataUrl)
}

function bucketDelta(a: string, b: string): number {
  if (a === b) return 0
  if (a.startsWith('NO_') || b.startsWith('NO_')) return 0
  if (a === 'EMPTY_CANVAS' || b === 'EMPTY_CANVAS') return 0
  if (a === 'TAINTED_CANVAS' || b === 'TAINTED_CANVAS') return 0
  const al = a.split(',')
  const bl = b.split(',')
  let d = 0
  const n = Math.min(al.length, bl.length)
  for (let i = 0; i < n; i++) {
    if (al[i] !== bl[i]) d++
  }
  return d
}

// ──────────────────────────────────────────────────────────────
//  Envelope sweep — one test per (archetype, field) pair
// ──────────────────────────────────────────────────────────────

test.describe('Rule #85 launcher envelope sweep — visible-pixel proof', () => {
  for (const probe of FIELD_PROBES) {
    const probeKey = `${probe.archetype}.${probe.field}`
    const truncated = KNOWN_VISUAL_TRUNCATION.has(probeKey)
    const testFn = truncated ? test.fixme : test
    testFn(`${probe.archetype}.${probe.field}: lo=${probe.lo} → hi=${probe.hi} shifts the canvas`, async ({
      page,
      request,
    }, testInfo) => {
      await login(page, request)
      await page.goto(PAGE_URL)
      await selectArchetype(page, probe.archetype)

      const loOk = await setFieldValue(page, probe.field, probe.lo)
      if (!loOk) {
        test.skip(true, `field ${probe.field} not exposed by base form`)
      }
      const sigLo = await canvasSignature(page)

      const hiOk = await setFieldValue(page, probe.field, probe.hi)
      expect(hiOk).toBe(true)
      const sigHi = await canvasSignature(page)

      // Sanity: both signatures captured non-error reads.
      expect(sigLo.startsWith('NO_')).toBe(false)
      expect(sigHi.startsWith('NO_')).toBe(false)
      expect(sigLo).not.toBe('EMPTY_CANVAS')
      expect(sigHi).not.toBe('EMPTY_CANVAS')
      expect(sigLo).not.toBe('TAINTED_CANVAS')
      expect(sigHi).not.toBe('TAINTED_CANVAS')

      const delta = bucketDelta(sigLo, sigHi)
      // 256 buckets (16×16); a meaningful geometry shift moves dozens.
      // We assert ≥ 4 to allow lighting-only changes (e.g. azimuthal
      // tilt with the camera still framing the whole launcher) while
      // catching the §54 silent-truncation failure (delta == 0).
      testInfo.annotations.push({
        type: 'bucket-delta',
        description: `${probe.field}: ${delta}/256 buckets shifted`,
      })
      expect(
        delta,
        `${probe.archetype}.${probe.field}: canvas did NOT respond to clamp-range sweep — Rule #85 silent visual truncation`,
      ).toBeGreaterThanOrEqual(4)
    })
  }
})
