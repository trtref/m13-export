// SPDX-License-Identifier: Apache-2.0
//
// J-R7.8.6 — GcsLiveView demo-telemetry opt-in contracts (BUG-06 fix).
//
// The 2026-05-20 audit caught the cockpit auto-injecting demo frames
// from `onLaunch()` with no operator confirmation, no badge, and no
// `mock` flag in the wire payload — so the chart strip animated
// through a closed-form altitude / speed / G profile keyed off Cape
// Canaveral and looked exactly like a real flight. That breached:
//
//   * Rule #7  — every mock pattern must be (1) opt-in, (2) badged,
//                (3) recorded in MOCK_DEBT.yaml, (4) visible to the
//                operator while it runs.
//   * Rule #11 — fail-loud surface (so a reviewer screenshot of a
//                real flight cannot accidentally include synthetic
//                cockpit frames).
//
// These source-text contracts pin the post-fix shape so the
// regression cannot reappear without a deliberate edit + reviewer
// override.
//
// @req SR-DOC-MOCKDEBT-001  @req SR-UX-055
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))
const SRC = readFileSync(
  resolve(__dirname, '..', 'GcsLiveView.vue'),
  'utf-8',
)
const PREFLIGHT_SRC = readFileSync(
  resolve(__dirname, '..', 'GcsPreflightView.vue'),
  'utf-8',
)

describe('GcsLiveView demo-telemetry opt-in contracts (J-R7.8.6)', () => {
  // ─────────────────────────────────────────────────────────────────
  // 1. The auto-start path is gone.
  //
  // Pre-fix shape:
  //   async function onLaunch() {
  //     await flight.launch()
  //     startDemoTelemetry()   // ← auto-injected
  //   }
  //
  // Post-fix `onLaunch` must NOT call `startDemoTelemetry`. The only
  // call site is the explicit `confirmStartDemoTelemetry` after the
  // operator accepts the modal.
  // ─────────────────────────────────────────────────────────────────

  it('contains the direct live route with no arm or launch mutation', () => {
    expect(SRC).toContain('flight_execution_v2_contained')
    expect(SRC).not.toContain('function onLaunch')
    expect(SRC).not.toContain('function onArm')
    expect(SRC).not.toContain('flight.arm(')
    expect(SRC).not.toContain('flight.launch(')
  })

  it('keeps the direct preflight route read-only', () => {
    expect(PREFLIGHT_SRC).toContain('flight_execution_v2_contained')
    expect(PREFLIGHT_SRC).not.toContain('setChecklist(')
    expect(PREFLIGHT_SRC).not.toContain('setAllGreen')
    expect(PREFLIGHT_SRC).not.toContain('cycleStatus')
  })

  it('startDemoTelemetry is only called from confirmStartDemoTelemetry', () => {
    // Count direct call sites only — exclude the `function startDemoTelemetry()`
    // declaration and any `confirmStartDemoTelemetry()` calls (which would
    // match `startDemoTelemetry()` as a substring).
    //
    // Regex: must NOT be preceded by `function ` or by `confirm` (so the
    // declaration line and the unrelated confirm-handler-name calls are
    // excluded).
    const callMatches = SRC.match(/(?<!function\s)(?<!confirm)\bstartDemoTelemetry\(\)/g) ?? []
    expect(callMatches.length).toBe(1)
    // And that one call lives in the confirm handler.
    const confirmIdx = SRC.indexOf('function confirmStartDemoTelemetry()')
    expect(confirmIdx).toBeGreaterThan(0)
    const confirmBlock = SRC.slice(confirmIdx, confirmIdx + 400)
    expect(confirmBlock).toContain('startDemoTelemetry()')
  })

  // ─────────────────────────────────────────────────────────────────
  // 2. Every demo frame ships with `mock: true` on the wire.
  // ─────────────────────────────────────────────────────────────────

  it('demo frames carry mock: true in the POST payload', () => {
    // The injector body must include `mock: true` literally — the
    // server-side TelemetryFrame.mock field is the persistent
    // provenance flag the cert-pack pipeline keys off.
    const fetchBlock = SRC.slice(SRC.indexOf('startDemoTelemetry'))
    // The first POST body inside the function.
    expect(fetchBlock).toMatch(/JSON\.stringify\(\{[\s\S]*?mock:\s*true/)
  })

  // ─────────────────────────────────────────────────────────────────
  // 3. The danger-coloured banner is in the template.
  // ─────────────────────────────────────────────────────────────────

  it('renders a sticky DEMO TELEMETRY banner while injecting', () => {
    expect(SRC).toContain('data-testid="gcs-demo-banner"')
    expect(SRC).toContain('DEMO TELEMETRY')
    expect(SRC).toMatch(/v-if="isDemoInjecting"/)
    // Banner colour must be danger so it is impossible to confuse
    // with a normal info chip.
    const bannerIdx = SRC.indexOf('data-testid="gcs-demo-banner"')
    const bannerBlock = SRC.slice(bannerIdx, bannerIdx + 1200)
    expect(bannerBlock).toContain('text-danger')
    expect(bannerBlock).toContain('border-danger')
    // Carries the MOCK_DEBT entry id for forensic traceability.
    expect(bannerBlock).toMatch(/MOCK_DEBT/)
    expect(bannerBlock).toContain('DEMO_DEBT_ID')
  })

  it('declares the MOCK_DEBT entry id constant matching the register', () => {
    // The constant must literally be 'gcs-live-demo-telemetry' so it
    // matches MOCK_DEBT.yaml entry id.
    expect(SRC).toMatch(
      /const\s+DEMO_DEBT_ID\s*=\s*['"]gcs-live-demo-telemetry['"]/,
    )
  })

  // ─────────────────────────────────────────────────────────────────
  // 4. The confirm modal exists with the expected testids.
  // ─────────────────────────────────────────────────────────────────

  it('renders the demo-confirm modal with cancel + start testids', () => {
    expect(SRC).toContain('data-testid="gcs-demo-confirm-modal"')
    expect(SRC).toContain('data-testid="gcs-demo-confirm-cancel"')
    expect(SRC).toContain('data-testid="gcs-demo-confirm-start"')
    // Modal warns about Cape Canaveral hardcode + closed-form profile
    // so the operator understands what synthetic means.
    const modalIdx = SRC.indexOf('data-testid="gcs-demo-confirm-modal"')
    const modalBlock = SRC.slice(modalIdx, modalIdx + 2400)
    expect(modalBlock).toMatch(/synthetic/i)
    expect(modalBlock).toMatch(/Cape Canaveral/i)
    expect(modalBlock).toMatch(/mock=true|mock\s*:\s*true|mock\s*\{\s*true|mock\b/i)
  })

  // ─────────────────────────────────────────────────────────────────
  // 5. The inject button is gated on `flight.isLive`, not on the
  //    flight being armed/created — so the button cannot be clicked
  //    on archived flights, and disappears once injection starts.
  // ─────────────────────────────────────────────────────────────────

  it('inject button is disabled until flight.isLive', () => {
    const btnIdx = SRC.indexOf('data-testid="gcs-demo-inject-btn"')
    expect(btnIdx).toBeGreaterThan(0)
    const btnBlock = SRC.slice(btnIdx - 200, btnIdx + 600)
    expect(btnBlock).toMatch(/:disabled="!flight\.isLive"/)
    expect(btnBlock).toContain('@click="openDemoConfirm"')
  })

  it('inject button is hidden while injection is running', () => {
    const btnIdx = SRC.indexOf('data-testid="gcs-demo-inject-btn"')
    const btnBlock = SRC.slice(btnIdx - 200, btnIdx + 600)
    expect(btnBlock).toMatch(/v-if="!isDemoInjecting"/)
  })

  // ─────────────────────────────────────────────────────────────────
  // 6. Failure surface — backend rejection or network error must
  //    raise a toast (Rule #13). The pre-fix shape silently swallowed
  //    `clearInterval; demoTimer = 0` with no operator visibility.
  // ─────────────────────────────────────────────────────────────────

  it('raises a toast when the backend rejects a demo frame', () => {
    // The injector calls toasts.error(...) on !res.ok and on catch.
    const startIdx = SRC.indexOf('function startDemoTelemetry()')
    const fnEnd = SRC.indexOf('function stopDemoTelemetry()', startIdx)
    expect(startIdx).toBeGreaterThan(0)
    expect(fnEnd).toBeGreaterThan(startIdx)
    const body = SRC.slice(startIdx, fnEnd)

    // Two error paths: rejection + network error.
    const errorMatches = body.match(/toasts\.error\(/g) ?? []
    expect(errorMatches.length).toBeGreaterThanOrEqual(2)
    // No silent `catch {}` — every catch must have a body.
    expect(body).not.toMatch(/}\s*catch\s*\{\s*clearInterval/)
  })

  // ─────────────────────────────────────────────────────────────────
  // 7. Doctrine comment cites the rule numbers + bug id so future
  //    authors know the fix history before they touch this code.
  // ─────────────────────────────────────────────────────────────────

  it('documents Rule #7 and the BUG-06 origin in onSign comment', () => {
    expect(SRC).toMatch(/Rule\s*#7/)
    expect(SRC).toMatch(/BUG-06|J-R7\.8\.6/)
    expect(SRC).toMatch(/opt-in/i)
  })
})
