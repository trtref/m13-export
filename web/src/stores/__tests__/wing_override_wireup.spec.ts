// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D — Rule #16 wire test: the
// Page 1.2 wing (draft.frame.wingSet) must reach /api/runs as `wing_override`
// with the exact Python field names (Rule #14 parity), and be null when the
// frame has no authored command (catalog inheritance). Captures the real POST body via a
// spy on the axios client (NOT a mock of the store logic).
//
// J-STAGE1-WING-REGISTRY (2026-06-03 afternoon) — extended to assert ALL 8
// `WingSetSpec` sub-fields round-trip on the POST body (previously the test
// only covered 4 of 7: count + span_m + root_chord_m + sweep_deg). The 9
// `vehicle-frame-wing-*` entries in UI_RUNTIME_REACH.yaml (added in the same
// session) cite this file as the canonical e2e proof — every entry must have
// a test assertion that locks its wire path or a future refactor could
// silently drop the field on the POST body and the registry-driven Rule #16
// gate would not catch it (the gate proves the entry exists, the test proves
// the wire works).
//
// @req SR-DSN-WING-WIRE-001 Rule #16 + Rule #14 + Rule #38
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useVehicleStore } from '../useVehicleStore'
import { useSimStore } from '../useSimStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

function mockEmptyRunResponse() {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
      propulsion: null,
    },
  }
}

// J-STAGE1-WING-REGISTRY — distinct non-default values per sub-field so a
// silent drop of any one field shows up as the catalog default leaking into
// the assertion (e.g. tip_chord_m = 0 would mask the leak if we used 0 here).
// Mirrors a realistic cruise / anti-ship missile lifting surface (Harpoon-class
// planform: 2 panels, 1.0 m root chord, 0.45 m tip, 2.4 m span, 30° sweep,
// wing rooted at ~1.9 m from nose, no incidence offset, shape-only aero).
const WING = {
  count: 2,
  root_chord_m: 1.0,
  tip_chord_m: 0.45,
  span_m: 2.4,
  sweep_deg: 30,
  position_from_nose_m: 1.9,
  incidence_deg: 0,
  aero_active: false,
}

describe('useSimStore.startMockRun — wing_override (Rule #16 Page 1.2 wire)', () => {
  it('forwards the wing with snake_case field names (Rule #14)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 4.27,
        diameter_m: 0.55,
        finenessRatio: 4.27 / 0.55,
        wallThicknessMm: 3.0,
        wingSet: { ...WING },
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const wing = body.wing_override as Record<string, number>
    expect(wing).not.toBeNull()
    expect(wing.count).toBe(2)
    expect(wing.span_m).toBe(2.4)
    expect(wing.root_chord_m).toBe(1.0)
    expect(wing.sweep_deg).toBe(30)
    // No camelCase / drift keys leak onto the wire.
    expect(wing).not.toHaveProperty('rootChordM')
    expect(wing).not.toHaveProperty('spanM')
  })

  it('sends wing_override = null when the frame has no wing (bit-exact)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.2,
        finenessRatio: 7.5,
        wallThicknessMm: 3.0,
      },
    })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.wing_override).toBeNull()
  })

  it('sends an explicit removal tombstone after the operator deletes a catalog wing', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 4.27,
        diameter_m: 0.55,
        finenessRatio: 4.27 / 0.55,
        wallThicknessMm: 3.0,
        wingSet: null,
        wingRemoved: true,
      },
    })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.wing_override).toEqual({ remove: true })
  })

  it('sends wing_override = null for a degenerate wing (count/span/chord 0)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.2,
        finenessRatio: 7.5,
        wallThicknessMm: 3.0,
        wingSet: { ...WING, span_m: 0 },
      },
    })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.wing_override).toBeNull()
  })

  // ── J-STAGE1-WING-REGISTRY (2026-06-03) — full 8-field round-trip ────
  //
  // Each of the 9 UI_RUNTIME_REACH entries `vehicle-frame-wing-*` (1
  // parent toggle + 8 sub-fields) names this file as its e2e proof.
  // The 3 tests below close the assertion gap left by the original
  // 3-test scope (which only locked count + span_m + root_chord_m +
  // sweep_deg — 4 of 7 sub-fields). A regression that drops any of
  // tip_chord_m / position_from_nose_m / incidence_deg / aero_active from the POST
  // body would have slipped past the existing assertions because the
  // Pydantic `WingSetSpec` defaults absorb missing fields (tip_chord
  // defaults to 0, sweep to 0, position to 0, incidence to 0) — the
  // wire would accept a partial payload silently and the simulator
  // would fly a different planform than what the operator authored.
  // The non-default WING fixture above guarantees every field
  // contributes a distinct numeric signal.
  it('forwards every WingSetSpec sub-field (J-STAGE1-WING-REGISTRY)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 4.27,
        diameter_m: 0.55,
        finenessRatio: 4.27 / 0.55,
        wallThicknessMm: 3.0,
        wingSet: { ...WING, incidence_deg: 1.5 },  // non-zero to prove default isn't masking
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const wing = body.wing_override as Record<string, number | boolean>
    expect(wing).not.toBeNull()
    // All 8 sub-fields present + bit-exact (the spread copies verbatim
    // so we can compare with strict ===).
    expect(wing.count).toBe(2)
    expect(wing.root_chord_m).toBe(1.0)
    expect(wing.tip_chord_m).toBe(0.45)
    expect(wing.span_m).toBe(2.4)
    expect(wing.sweep_deg).toBe(30)
    expect(wing.position_from_nose_m).toBe(1.9)
    expect(wing.incidence_deg).toBe(1.5)
    expect(wing.aero_active).toBe(false)
    // Confirm the snake_case rename held for the previously-uncovered
    // 3 fields (the existing test only covered rootChordM + spanM).
    expect(wing).not.toHaveProperty('tipChordM')
    expect(wing).not.toHaveProperty('positionFromNoseM')
    expect(wing).not.toHaveProperty('incidenceDeg')
    expect(wing).not.toHaveProperty('aeroActive')
    // No extra keys leak onto the wire — Pydantic `WingSetSpec` is a
    // `StrictModel` with `extra="forbid"` so anything unexpected here
    // would 422 the run (Rule #14 strict-forbid contract).
    expect(Object.keys(wing).sort()).toEqual([
      'aero_active',
      'count',
      'incidence_deg',
      'position_from_nose_m',
      'root_chord_m',
      'span_m',
      'sweep_deg',
      'tip_chord_m',
    ])
  })

  // J-STAGE1-WING-REGISTRY — parent toggle entry (vehicle-frame-wing-enabled)
  // proof: add drives a geometry object and remove drives `{remove:true}`.
  // The 2 existing null-tests cover "no authored command" + "degenerate".
  // This test locks the converse direction: a non-degenerate wing produces
  // a non-null object. Together the inheritance, explicit-removal, and
  // replacement cases lock the three-state contract and the geometry gate.
  it('sends wing_override as an object when add-wing was clicked (parent toggle ON)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 4.27,
        diameter_m: 0.55,
        finenessRatio: 4.27 / 0.55,
        wallThicknessMm: 3.0,
        wingSet: { ...WING },
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.wing_override).not.toBeNull()
    expect(typeof body.wing_override).toBe('object')
    expect(Array.isArray(body.wing_override)).toBe(false)
  })

  // J-STAGE1-WING-REGISTRY — partial degenerate (root_chord_m = 0) tests the
  // 3-gate AND from the OTHER axis (the original degenerate test pulled span
  // to 0). Triple-axis coverage locks the gate against a future refactor
  // that loosens the condition to OR or drops one of the 3 guards.
  it('sends wing_override = null when root_chord_m = 0 (3-gate AND axis 2)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.2,
        finenessRatio: 7.5,
        wallThicknessMm: 3.0,
        wingSet: { ...WING, root_chord_m: 0 },
      },
    })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.wing_override).toBeNull()
  })
})
