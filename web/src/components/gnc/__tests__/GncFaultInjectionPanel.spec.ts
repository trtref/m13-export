// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.spec.ts
//
// J-GNC-LIVE-LAB.FAULT (Path A per FAULT_INJECTION_MASTER_PLAN.md
// §0.5 UI Consumer Map) — Fault Injection panel mount tests.
//
// Pins the operator-facing surface for the original sensor faults plus later
// actuator/runtime fault families. Closes
// `MOCK_DEBT::sensors-faults-wizard-editor-pending`.
//
// Contract:
//   * Rule #94 — operational shell visible by default; fields still appear
//     only after a fault is armed
//   * Rule #20 — disabled fault = null in the draft (bit-exact with
//     pre-fix sandboxes that had no faults block at all)
//   * Rule #36 — every value the operator sees tracks to the draft
//     (no fabricated defaults; sensible seeds appear only on enable)
//   * Rule #13 — invalid window (t_end ≤ t_start) surfaces an inline
//     hint that mirrors the server `_window_valid` validator message
//
// The panel writes directly to `gnc.draft.sensors.faults`; the
// existing `if (draft.sensors) req.sensors = draft.sensors` in
// `GncFlowView.buildCurrentRequest` carries it to the wire, so the
// wire-up assertion checks the store state, not a fake `runSim` spy.

import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import GncFaultInjectionPanel from '../GncFaultInjectionPanel.vue'
import { useGncStore } from '@/stores/useGncStore'

beforeEach(() => {
  setActivePinia(createPinia())
  if (typeof localStorage !== 'undefined') localStorage.clear()
})

// ── Rule #94 — surface markers + operational visibility ────────────

describe('GncFaultInjectionPanel — mount + Rule #94 surface', () => {
  it('mounts with the testid + Rule #94 surface tag', () => {
    const w = mount(GncFaultInjectionPanel)
    expect(w.find('[data-testid="gnc-fault-injection-panel"]').exists()).toBe(true)
    expect(w.find('[data-rule94-surface="gnc-fault-injection"]').exists()).toBe(true)
  })

  it('starts open while keeping per-fault fields hidden until armed', () => {
    const w = mount(GncFaultInjectionPanel)
    const details = w.find('details[data-state="root"]')
    expect(details.exists()).toBe(true)
    expect((details.element as HTMLDetailsElement).open).toBe(true)
    // The operational shell is visible, but the raw fields remain hidden
    // before any toggle.
    expect(w.find('[data-state="gyro-stuck-fields"]').exists()).toBe(false)
  })

  it('labels catalog-reference mode as operational without seeding the draft', () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel, {
      props: { catalogReferenceLocked: true },
    })
    expect(w.get('[data-state="catalog-operational-note"]').text()).toContain(
      'Catalog source stays locked',
    )
    expect(store.draft.sensors).toBeFalsy()
    expect(store.draft.allocation).toBeFalsy()
  })

  it('does not seed gnc.draft.sensors on mount (Rule #20 bit-exact)', () => {
    const store = useGncStore()
    expect(store.draft.sensors).toBeFalsy()
    mount(GncFaultInjectionPanel)
    // Mounting the panel must not touch the draft. Only operator
    // interaction (toggling a fault) seeds the sensors block.
    expect(store.draft.sensors).toBeFalsy()
  })

  it('authors Pogo using the canonical four-field C++ contract', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="pogo-enable"]').setValue(true)
    expect(store.draft.pogoFault).toEqual({
      tOnsetS: 4,
      frequencyHz: 15,
      amplitudeFraction: 0.05,
      dampingRatio: 0.05,
    })
    expect(w.find('[data-field="pogo-t-end"]').exists()).toBe(false)
    await w.find('[data-field="pogo-damping"]').setValue('-0.5')
    expect(store.draft.pogoFault?.dampingRatio).toBe(0)
  })
})

// ── Rule #94 — header badge counts armed faults ────────────────────

describe('GncFaultInjectionPanel — active-count badge', () => {
  it('hides the active-count badge when zero faults are armed', () => {
    const w = mount(GncFaultInjectionPanel)
    expect(w.find('[data-testid="active-count-badge"]').exists()).toBe(false)
  })

  it('shows the active-count badge after a fault is armed', async () => {
    const w = mount(GncFaultInjectionPanel)
    const enable = w.find('[data-field="gyro-stuck-enable"]')
    expect(enable.exists()).toBe(true)
    await enable.setValue(true)
    const badge = w.find('[data-testid="active-count-badge"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toContain('1')
  })
})

// ── Rule #20 + Rule #36 — enable wires sensible defaults into draft ─

describe('GncFaultInjectionPanel — wire-up to gnc.draft.sensors.faults', () => {
  it('writes a non-null gyroStuck block on enable, clears it on disable', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="gyro-stuck-enable"]')
    await cb.setValue(true)
    expect(store.draft.sensors?.faults?.gyroStuck).toEqual({
      tStartS: 1.0, axis: 'x',
    })
    await cb.setValue(false)
    expect(store.draft.sensors?.faults?.gyroStuck).toBeNull()
  })

  it('writes a non-null gpsDropout block on enable with a default 1→3 s window', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gps-dropout-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.gpsDropout).toEqual({
      tStartS: 1.0, tEndS: 3.0,
    })
  })

  it('writes a non-null magAnomaly block on enable with a 10° default bias', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="mag-anomaly-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.magAnomaly).toEqual({
      tStartS: 1.0, magnitudeDeg: 10,
    })
  })

  it('writes a non-null imuSaturate block on enable with a default 1→3 s window', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="imu-saturate-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.imuSaturate).toEqual({
      tStartS: 1.0, tEndS: 3.0,
    })
  })

  // J-FAULT.1.7 — taxonomy A.7 (Barometer linear drift, 2026-06-06).
  it('writes a non-null baroDrift block on enable with a pressure-only seed', async () => {
    // The default seed picks pressure_drift = 10 Pa/s (≈5 m altitude
    // error after 60s — the realistic chip-degradation case the
    // taxonomy A.7 description targets) with altitude_drift = 0 so
    // the operator satisfies the _at_least_one_rate_nonzero validator
    // immediately on enable.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="baro-drift-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.baroDrift).toEqual({
      tStartS: 1.0,
      pressureDriftPaPerS: 10.0,
      altitudeDriftMPerS: 0.0,
    })
  })

  it('clears the baroDrift block when the operator disarms it (Rule #20 bit-exact)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="baro-drift-enable"]')
    await cb.setValue(true)
    expect(store.draft.sensors?.faults?.baroDrift).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.sensors?.faults?.baroDrift).toBeNull()
  })

  it('lets the operator edit every drift rate on an armed baroDrift fault', async () => {
    // 3 round-trip writes covering tStartS + 2 drift rates. The
    // pressure_drift may go below zero (decompressing transducer)
    // and altitude_drift may go below zero (climbing altitude
    // reading), so we test both signs.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="baro-drift-enable"]').setValue(true)

    await w.find('[data-field="baro-drift-t-start"]').setValue('2.5')
    expect(store.draft.sensors?.faults?.baroDrift?.tStartS).toBeCloseTo(2.5)

    await w.find('[data-field="baro-drift-pressure-rate"]').setValue('-25.5')
    expect(store.draft.sensors?.faults?.baroDrift?.pressureDriftPaPerS).toBeCloseTo(-25.5)

    await w.find('[data-field="baro-drift-altitude-rate"]').setValue('1.5')
    expect(store.draft.sensors?.faults?.baroDrift?.altitudeDriftMPerS).toBeCloseTo(1.5)
  })

  // PitotModel is not connected to the live navigation chain.  The UI must
  // not author accepted-but-dead data; a persisted legacy block can still be
  // disarmed so old drafts are recoverable.
  it('disables Pitot authoring while no live airspeed consumer exists', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="pitot-blocked-enable"]')
    expect((cb.element as HTMLInputElement).disabled).toBe(true)
    expect(store.draft.sensors?.faults?.pitotBlocked).toBeUndefined()
  })

  it('allows disarming a persisted legacy pitotBlocked block', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    // Seed the holder through a supported operator action; mount itself must
    // remain side-effect free (the Rule #20 contract pinned above).
    await w.find('[data-field="gyro-stuck-enable"]').setValue(true)
    store.draft.sensors!.faults = {
      ...(store.draft.sensors?.faults ?? {}),
      pitotBlocked: { tStartS: 1.0, blockedPressurePa: 0.0 },
    }
    await w.vm.$nextTick()
    const cb = w.find('[data-field="pitot-blocked-enable"]')
    expect((cb.element as HTMLInputElement).disabled).toBe(false)
    await cb.setValue(false)
    expect(store.draft.sensors?.faults?.pitotBlocked).toBeNull()
  })

  // J-FAULT.1.6 — taxonomy A.6 (GPS multipath / position jump, 2026-06-06).
  it('writes a non-null gpsPositionJump block on enable with a single-axis seed', async () => {
    // The default seed picks delta_n_m = 50 m (typical urban-canyon
    // multipath magnitude) to satisfy the server-side
    // _at_least_one_axis_nonzero validator (Rule #13 mirror). The
    // other 2 NED axes start at zero so the operator can author
    // each axis independently.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gps-position-jump-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.gpsPositionJump).toEqual({
      tStartS: 1.0,
      deltaNM: 50.0,
      deltaEM: 0.0,
      deltaDM: 0.0,
    })
  })

  it('clears the gpsPositionJump block when the operator disarms it (Rule #20 bit-exact)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="gps-position-jump-enable"]')
    await cb.setValue(true)
    expect(store.draft.sensors?.faults?.gpsPositionJump).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.sensors?.faults?.gpsPositionJump).toBeNull()
  })

  it('lets the operator edit every NED axis on an armed gpsPositionJump fault', async () => {
    // 4 round-trip writes covering tStartS + the 3 NED delta fields.
    // Each write proves the v-model proxy + the typed setter handle
    // each axis correctly (Rule #14 — strict typing on the wire shape).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gps-position-jump-enable"]').setValue(true)

    await w.find('[data-field="gps-position-jump-t-start"]').setValue('2.5')
    expect(store.draft.sensors?.faults?.gpsPositionJump?.tStartS).toBeCloseTo(2.5)

    await w.find('[data-field="gps-position-jump-delta-n"]').setValue('100')
    expect(store.draft.sensors?.faults?.gpsPositionJump?.deltaNM).toBeCloseTo(100)

    await w.find('[data-field="gps-position-jump-delta-e"]').setValue('-75')
    expect(store.draft.sensors?.faults?.gpsPositionJump?.deltaEM).toBeCloseTo(-75)

    await w.find('[data-field="gps-position-jump-delta-d"]').setValue('25')
    expect(store.draft.sensors?.faults?.gpsPositionJump?.deltaDM).toBeCloseTo(25)
  })

  // J-FAULT.1.5 — taxonomy A.5 (linear bias drift, 2026-06-06).
  it('writes a non-null imuBiasWalk block on enable with a single-axis seed', async () => {
    // The default seed picks accel-X = 0.05 m/s²/s to satisfy the
    // server-side _at_least_one_axis_drifts validator (Rule #13).
    // All other axes start at zero so the operator can author each
    // axis independently.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="imu-bias-walk-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.imuBiasWalk).toEqual({
      tStartS: 1.0,
      accelDriftXMS2PerS: 0.05,
      accelDriftYMS2PerS: 0,
      accelDriftZMS2PerS: 0,
      gyroDriftXRadSPerS: 0,
      gyroDriftYRadSPerS: 0,
      gyroDriftZRadSPerS: 0,
    })
  })

  it('clears the imuBiasWalk block when the operator disarms it (Rule #20 bit-exact)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="imu-bias-walk-enable"]')
    await cb.setValue(true)
    expect(store.draft.sensors?.faults?.imuBiasWalk).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.sensors?.faults?.imuBiasWalk).toBeNull()
  })

  it('lets the operator edit every drift axis on an armed imuBiasWalk fault', async () => {
    // 7 round-trip writes covering tStartS + the 6 axis fields. Each
    // write proves the v-model proxy + the typed setter handle each
    // axis correctly (Rule #14 — strict typing on the wire shape).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="imu-bias-walk-enable"]').setValue(true)

    await w.find('[data-field="imu-bias-walk-t-start"]').setValue('2.5')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.tStartS).toBeCloseTo(2.5)

    await w.find('[data-field="imu-bias-walk-accel-x"]').setValue('-0.10')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.accelDriftXMS2PerS).toBeCloseTo(-0.10)

    await w.find('[data-field="imu-bias-walk-accel-y"]').setValue('0.20')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.accelDriftYMS2PerS).toBeCloseTo(0.20)

    await w.find('[data-field="imu-bias-walk-accel-z"]').setValue('-0.30')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.accelDriftZMS2PerS).toBeCloseTo(-0.30)

    await w.find('[data-field="imu-bias-walk-gyro-x"]').setValue('0.001')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.gyroDriftXRadSPerS).toBeCloseTo(0.001)

    await w.find('[data-field="imu-bias-walk-gyro-y"]').setValue('-0.002')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.gyroDriftYRadSPerS).toBeCloseTo(-0.002)

    await w.find('[data-field="imu-bias-walk-gyro-z"]').setValue('0.003')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.gyroDriftZRadSPerS).toBeCloseTo(0.003)
  })

  it('mirrors the server ±0.5 IMU bias-walk envelope and clamps typed values', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="imu-bias-walk-enable"]').setValue(true)
    const accel = w.find('[data-field="imu-bias-walk-accel-x"]')
    const gyro = w.find('[data-field="imu-bias-walk-gyro-z"]')
    expect(accel.attributes('min')).toBe('-0.5')
    expect(accel.attributes('max')).toBe('0.5')
    expect(gyro.attributes('min')).toBe('-0.5')
    expect(gyro.attributes('max')).toBe('0.5')
    await accel.setValue('1')
    await gyro.setValue('-1')
    expect(store.draft.sensors?.faults?.imuBiasWalk?.accelDriftXMS2PerS).toBe(0.5)
    expect(store.draft.sensors?.faults?.imuBiasWalk?.gyroDriftZRadSPerS).toBe(-0.5)
  })

  it('lets the operator edit t_start_s on an armed gyroStuck fault', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gyro-stuck-enable"]').setValue(true)
    const tStart = w.find('[data-field="gyro-stuck-t-start"]')
    await tStart.setValue('5.5')
    expect(store.draft.sensors?.faults?.gyroStuck?.tStartS).toBeCloseTo(5.5)
  })

  it('lets the operator pick a different axis on an armed gyroStuck fault', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gyro-stuck-enable"]').setValue(true)
    const axisSelect = w.find('[data-field="gyro-stuck-axis"]')
    await axisSelect.setValue('z')
    expect(store.draft.sensors?.faults?.gyroStuck?.axis).toBe('z')
  })

  // ── J-FAULT.2.1 — taxonomy B.1 (Servo stuck, Phase 2 founding) ─────
  // UNLIKE the 8 sensor faults above which write to `sensors.faults`,
  // the servo_stuck fault writes to `allocation.faults` (actuator side
  // of the runtime pipeline). The panel reads + writes the actuator
  // holder via `gnc.draft.allocation.faults.servoStuck`.
  it('writes a non-null servoStuck block on enable with a typical single-fin seed', async () => {
    // Default seed: fin 0 jams at 0.1 rad (~5.7°) from t=1.0 s — a
    // mild but unambiguously-perturbing operator scenario for the
    // founding instance.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-stuck-enable"]').setValue(true)
    expect(store.draft.allocation?.faults?.servoStuck).toEqual({
      tStartS: 1.0,
      finIdx: 0,
      jamAngleRad: 0.1,
    })
  })

  it('clears the servoStuck block when the operator disarms it (Rule #20 bit-exact)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="servo-stuck-enable"]')
    await cb.setValue(true)
    expect(store.draft.allocation?.faults?.servoStuck).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.allocation?.faults?.servoStuck).toBeNull()
  })

  it('lets the operator edit every field on an armed servoStuck fault', async () => {
    // 3 round-trip writes: tStartS + finIdx + jamAngleRad. Verifies the
    // panel renders the actuator-side input grid + each setter forwards
    // its typed value into the draft (Rule #14 — strict typing on the
    // wire shape, no string-coerced numerics).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-stuck-enable"]').setValue(true)

    await w.find('[data-field="servo-stuck-t-start"]').setValue('2.5')
    expect(store.draft.allocation?.faults?.servoStuck?.tStartS).toBeCloseTo(2.5)

    await w.find('[data-field="servo-stuck-fin-idx"]').setValue('3')
    expect(store.draft.allocation?.faults?.servoStuck?.finIdx).toBe(3)

    await w.find('[data-field="servo-stuck-jam-angle"]').setValue('-0.25')
    expect(store.draft.allocation?.faults?.servoStuck?.jamAngleRad).toBeCloseTo(-0.25)
  })

  // ── J-FAULT.2.1B — taxonomy B.2 (Servo runaway, Phase 2 sub-session 2) ─
  // Mirror of the servoStuck tests, with the key behavioural difference
  // that the seed picks a DIFFERENT fin (fin 1 vs fin 0) so the operator
  // can arm both faults simultaneously to exercise the worst-case
  // allocator scenario (2 lost fins).
  it('writes a non-null servoRunaway block on enable with a typical seed', async () => {
    // Default seed: fin 1 drives to +delta_max from t=1.0 s — exercises
    // the allocator's worst-case authority drain (per AIAA-G-077 §5.4).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-runaway-enable"]').setValue(true)
    expect(store.draft.allocation?.faults?.servoRunaway).toEqual({
      tStartS: 1.0,
      finIdx: 1,
      direction: 1,
    })
  })

  it('clears the servoRunaway block when the operator disarms it (Rule #20 bit-exact)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="servo-runaway-enable"]')
    await cb.setValue(true)
    expect(store.draft.allocation?.faults?.servoRunaway).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.allocation?.faults?.servoRunaway).toBeNull()
  })

  it('lets the operator edit every field on an armed servoRunaway fault', async () => {
    // 3 round-trip writes: tStartS + finIdx + direction. The direction
    // select only accepts ±1 (Pydantic rejects 0); the setter coerces
    // anything-other-than -1 to +1 as a defensive client-side filter.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-runaway-enable"]').setValue(true)

    await w.find('[data-field="servo-runaway-t-start"]').setValue('3.5')
    expect(store.draft.allocation?.faults?.servoRunaway?.tStartS).toBeCloseTo(3.5)

    await w.find('[data-field="servo-runaway-fin-idx"]').setValue('2')
    expect(store.draft.allocation?.faults?.servoRunaway?.finIdx).toBe(2)

    // Direction is a select — change to -1 (negative mechanical stop).
    const dirSel = w.find('[data-field="servo-runaway-direction"]')
    await dirSel.setValue('-1')
    expect(store.draft.allocation?.faults?.servoRunaway?.direction).toBe(-1)
  })

  it('allows arming both servoStuck and servoRunaway simultaneously on different fins', async () => {
    // The composition test on the Vue side — mirror of the C++
    // ServoRunawayFault.ComposesWithServoStuckOnDifferentFins test.
    // The defaults pick different fins (servoStuck → fin 0,
    // servoRunaway → fin 1) so the operator can test 2-lost-fins
    // scenarios without any extra clicks.
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-stuck-enable"]').setValue(true)
    await w.find('[data-field="servo-runaway-enable"]').setValue(true)
    expect(store.draft.allocation?.faults?.servoStuck?.finIdx).toBe(0)
    expect(store.draft.allocation?.faults?.servoRunaway?.finIdx).toBe(1)
    expect(store.draft.allocation?.faults?.servoStuck?.finIdx).not.toBe(
      store.draft.allocation?.faults?.servoRunaway?.finIdx,
    )
  })

  // ── J-FAULT.2.1C — taxonomy B.3 (Servo rate limited, Phase 2 sub-3) ──
  // Mirror of the servoStuck + servoRunaway tests. Default seed picks
  // fin 2 + rate_max = 0.5 rad/s so all three actuator faults can be
  // armed simultaneously on three different fins (worst-case 3-of-4
  // degradation scenario for the allocator + Rule #18 controller
  // robustness).
  it('mounts the servoRateLimited sub-section with default seed', async () => {
    // Default seed: fin 2 throttled to 0.5 rad/s from t=1.5 s. The
    // 0.5 rad/s cap is well below the typical 300°/s ≈ 5.24 rad/s
    // tactical missile nominal so it unambiguously degrades bandwidth
    // (≈ 90% reduction) without freezing the fin (~28°/s slew left).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-rate-limited-enable"]').setValue(true)
    expect(store.draft.allocation?.faults?.servoRateLimited).toEqual({
      tStartS: 1.5,
      finIdx: 2,
      rateMaxRadS: 0.5,
    })
  })

  it('disarming servoRateLimited removes the field from the draft (Rule #20 bit-exact)', async () => {
    // Toggle on then off — the field must reset to null so the wire
    // is byte-identical to a sandbox that never had the fault armed
    // (the run-side `Optional[_FaultServoRateLimited]` then skips the
    // resolver branch → no manager → no per-tick override).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="servo-rate-limited-enable"]')
    await cb.setValue(true)
    expect(store.draft.allocation?.faults?.servoRateLimited).toBeTruthy()
    await cb.setValue(false)
    expect(store.draft.allocation?.faults?.servoRateLimited).toBeNull()
  })

  it('lets the operator edit every field on an armed servoRateLimited fault', async () => {
    // 3 round-trip writes: tStartS + finIdx + rateMaxRadS. Verifies the
    // panel renders the rate-cap input grid + each setter forwards its
    // typed value into the draft (Rule #14 — strict typing on the wire
    // shape, no string-coerced numerics).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-rate-limited-enable"]').setValue(true)

    await w.find('[data-field="servo-rate-limited-t-start"]').setValue('3.0')
    expect(store.draft.allocation?.faults?.servoRateLimited?.tStartS).toBeCloseTo(3.0)

    await w.find('[data-field="servo-rate-limited-fin-idx"]').setValue('1')
    expect(store.draft.allocation?.faults?.servoRateLimited?.finIdx).toBe(1)

    await w.find('[data-field="servo-rate-limited-rate-max"]').setValue('0.25')
    expect(store.draft.allocation?.faults?.servoRateLimited?.rateMaxRadS).toBeCloseTo(0.25)
  })

  it('allows arming servoStuck + servoRunaway + servoRateLimited simultaneously on different fins', async () => {
    // The 3-fault composition test on the Vue side. Mirror of the C++
    // ServoRateLimitedFault.ComposesWithServoStuckOnDifferentFins test
    // extended with B.2 in the middle. The defaults pick THREE different
    // fins so the worst-case 3-of-4-fins-degraded scenario lights up
    // without any extra clicks (allocator must hold the vehicle from a
    // single healthy fin — Rule #18 controller robustness).
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-stuck-enable"]').setValue(true)
    await w.find('[data-field="servo-runaway-enable"]').setValue(true)
    await w.find('[data-field="servo-rate-limited-enable"]').setValue(true)
    expect(store.draft.allocation?.faults?.servoStuck?.finIdx).toBe(0)
    expect(store.draft.allocation?.faults?.servoRunaway?.finIdx).toBe(1)
    expect(store.draft.allocation?.faults?.servoRateLimited?.finIdx).toBe(2)
    // All three fins are distinct — the operator can arm the
    // worst-case composition by clicking three checkboxes.
    const finIdxs = [
      store.draft.allocation?.faults?.servoStuck?.finIdx,
      store.draft.allocation?.faults?.servoRunaway?.finIdx,
      store.draft.allocation?.faults?.servoRateLimited?.finIdx,
    ]
    expect(new Set(finIdxs).size).toBe(3)
  })

  // No simulator archetype currently attaches a TvcModel.  Keep the control
  // unavailable until topology discovery can prove a live target.
  it('disables TVC-stuck authoring when no TVC model is attached', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="tvc-stuck-enable"]')
    expect((cb.element as HTMLInputElement).disabled).toBe(true)
    expect(store.draft.allocation?.faults?.tvcStuck).toBeUndefined()
  })

  it('allows disarming a persisted legacy tvcStuck block', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="servo-stuck-enable"]').setValue(true)
    store.draft.allocation!.faults = {
      ...(store.draft.allocation?.faults ?? {}),
      tvcStuck: { tStartS: 2.0, jamAnglePitchRad: 0.05, jamAngleYawRad: 0.0 },
    }
    await w.vm.$nextTick()
    const cb = w.find('[data-field="tvc-stuck-enable"]')
    expect((cb.element as HTMLInputElement).disabled).toBe(false)
    await cb.setValue(false)
    expect(store.draft.allocation?.faults?.tvcStuck).toBeNull()
  })

  it('disables UART-corruption authoring without a concrete frame route', () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    const cb = w.find('[data-field="uart-corruption-enable"]')
    expect((cb.element as HTMLInputElement).disabled).toBe(true)
    expect(store.draft.commsFault?.uartCorruption).toBeUndefined()
  })

  it('disables GPS spoofing/jamming until their navigation consumers exist', () => {
    const w = mount(GncFaultInjectionPanel)
    expect((w.get('[data-field="gps-spoofing-enable"]').element as HTMLInputElement).disabled).toBe(true)
    expect((w.get('[data-field="gps-jamming-enable"]').element as HTMLInputElement).disabled).toBe(true)
  })

  it('prevents two servo failure states from targeting the same fin', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.get('[data-field="servo-stuck-enable"]').setValue(true)
    await w.get('[data-field="servo-runaway-enable"]').setValue(true)
    await w.get('[data-field="servo-runaway-fin-idx"]').setValue('0')
    expect(store.draft.allocation?.faults?.servoStuck?.finIdx).toBe(0)
    expect(store.draft.allocation?.faults?.servoRunaway?.finIdx).toBe(1)
  })

  it('labels thrust asymmetry as live physics rather than staged', async () => {
    const w = mount(GncFaultInjectionPanel)
    await w.get('[data-field="thrust-asymmetry-enable"]').setValue(true)
    expect(w.find('[data-state="staged-not-physics-badge"]').exists()).toBe(false)
  })
})

// ── Rule #13 — invalid window surfaces inline hint ────────────────

describe('GncFaultInjectionPanel — window-validity hint (Rule #13 mirror)', () => {
  it('shows the t_end > t_start hint when the GPS dropout window is invalid', async () => {
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gps-dropout-enable"]').setValue(true)
    // Default: tStart=1, tEnd=3 ⇒ valid, no hint.
    expect(w.find('[data-state="gps-dropout-error"]').exists()).toBe(false)
    // Now push t_end below t_start ⇒ hint fires.
    await w.find('[data-field="gps-dropout-t-end"]').setValue('0.5')
    expect(w.find('[data-state="gps-dropout-error"]').exists()).toBe(true)
  })

  it('shows the same hint when the IMU saturate window is invalid', async () => {
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="imu-saturate-enable"]').setValue(true)
    await w.find('[data-field="imu-saturate-t-end"]').setValue('0.5')
    expect(w.find('[data-state="imu-saturate-error"]').exists()).toBe(true)
  })
})

// ── Reset all — disarms every fault back to null ───────────────────

describe('GncFaultInjectionPanel — reset all', () => {
  it('disables the Reset button when no faults are armed', () => {
    const w = mount(GncFaultInjectionPanel)
    const btn = w.find('[data-action="reset-all"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('disabled')).toBeDefined()
  })

  it('clears every armed fault when Reset is clicked', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await w.find('[data-field="gyro-stuck-enable"]').setValue(true)
    await w.find('[data-field="gps-dropout-enable"]').setValue(true)
    expect(store.draft.sensors?.faults?.gyroStuck).toBeTruthy()
    expect(store.draft.sensors?.faults?.gpsDropout).toBeTruthy()
    await w.find('[data-action="reset-all"]').trigger('click')
    expect(store.draft.sensors?.faults).toBeNull()
  })
})
