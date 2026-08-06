// @vitest-environment jsdom
/**
 * J-GCS.LIVE-HORIZON — `<AttitudeHorizon>` mount tests.
 *
 * Operator-feedback session 2026-06-05: the prior `<CinemaPane>` was a
 * cinematic Three.js 3D model that read live telemetry but felt like a
 * simulation. Replaced with a 2D Attitude Direction Indicator (ADI) —
 * the standard cockpit instrument — which is both lighter (SVG only, no
 * WebGL) and reads faster than animating a 3D model under 5 Hz tick rate.
 *
 * Tests pin the wire contract (Rule #36 — output provenance):
 *
 *   1. Renders the ADI dial + aircraft symbol when a `TelemetryFrame` is
 *      supplied (the happy path — operator sees attitude live).
 *   2. Falls back to an explicit "no telemetry" badge when `frame` is
 *      null — NOT a fabricated horizontal attitude (Rule #36 forbids
 *      pretending we have data we don't).
 *   3. Numeric pills (PITCH/ROLL/HDG) match the frame values exactly
 *      (rounded to integer) — operator gets a redundant digital readout
 *      in addition to the visual horizon.
 *   4. Heading wraps into [0, 360) — defends against telemetry that may
 *      overshoot during rapid yaw rates.
 *   5. The horizon transform applies the documented convention:
 *      `rotate(-roll) translate(0, +pitch_px)` so the world rotates
 *      OPPOSITE to roll and the horizon drops as the nose pitches up.
 *
 * No store coupling: the component takes `frame` as a prop (mirroring
 * the `<HudOverlay>` pattern in `web/src/components/perceptual/`). This
 * keeps the test isolated from Pinia/network plumbing.
 *
 * @req SR-UX-070
 */
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import AttitudeHorizon from '../AttitudeHorizon.vue'
import type { TelemetryFrame } from '@/api/gcs'

/** Build a minimal `TelemetryFrame` with caller-overridable attitude. */
function makeFrame(over: Partial<TelemetryFrame> = {}): TelemetryFrame {
  return {
    t: 0,
    alt: 1000,
    speed: 50,
    vz: 10,
    g: 1,
    q: 1500,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: 'coast',
    ...over,
  }
}

describe('AttitudeHorizon — J-GCS.LIVE-HORIZON closure', () => {
  it('renders the dial + aircraft symbol when telemetry is present', () => {
    const wrapper = mount(AttitudeHorizon, {
      props: { frame: makeFrame({ pitch: 45, roll: 12, yaw: 90 }) },
    })
    const root = wrapper.find('[data-testid="attitude-horizon"]')
    expect(root.exists()).toBe(true)
    expect(root.attributes('data-has-telemetry')).toBe('true')
    // SVG dial + aircraft symbol pieces both present
    expect(wrapper.find('svg').exists()).toBe(true)
    // The numeric readout pill exists in the live state
    expect(wrapper.find('[data-testid="attitude-horizon-pills"]').exists()).toBe(true)
    // …and the no-data pill does NOT
    expect(wrapper.find('[data-testid="attitude-horizon-no-data"]').exists()).toBe(false)
  })

  it('shows an explicit "no telemetry" state instead of a fake horizon (Rule #36)', () => {
    const wrapper = mount(AttitudeHorizon, { props: { frame: null } })
    const root = wrapper.find('[data-testid="attitude-horizon"]')
    expect(root.attributes('data-has-telemetry')).toBe('false')
    // No numeric pills (we don't pretend we have data)
    expect(wrapper.find('[data-testid="attitude-horizon-pills"]').exists()).toBe(false)
    // …and the no-telemetry badge IS present
    const noData = wrapper.find('[data-testid="attitude-horizon-no-data"]')
    expect(noData.exists()).toBe(true)
    expect(noData.text()).toContain('no telemetry')
  })

  it('renders the numeric pill matching the frame attitude (rounded to integer)', () => {
    const wrapper = mount(AttitudeHorizon, {
      props: { frame: makeFrame({ pitch: 87.4, roll: -12.6, yaw: 235.8 }) },
    })
    const text = wrapper.find('[data-testid="attitude-horizon-pills"]').text()
    // Pitch is shown with explicit sign (+87°), roll with negative sign (-13°),
    // heading is 3-digit zero-padded (236°). The cardinal label appears in
    // the heading tape, not the pill.
    expect(text).toContain('P +87°')
    expect(text).toContain('R -13°')
    expect(text).toContain('H 236°')
  })

  it('wraps yaw into [0, 360) for defensive heading display', () => {
    // 720 → 0 (two full rotations), -45 → 315, 1090 → 010
    const cases: Array<{ yaw: number; expected: string }> = [
      { yaw: 720, expected: 'H 000°' },
      { yaw: -45, expected: 'H 315°' },
      { yaw: 1090, expected: 'H 010°' },
    ]
    for (const { yaw, expected } of cases) {
      const wrapper = mount(AttitudeHorizon, { props: { frame: makeFrame({ yaw }) } })
      expect(wrapper.find('[data-testid="attitude-horizon-pills"]').text(), `yaw=${yaw}`).toContain(expected)
    }
  })

  it('applies the ADI transform convention (world rotates opposite to roll, horizon drops with positive pitch)', () => {
    // Verify pitch=90, roll=+30 → SVG transform contains rotate(-30) + translate(0 180).
    // 90° × 2 px/deg = 180 px downward shift (horizon falls off the bottom = nose up = all sky).
    const wrapper = mount(AttitudeHorizon, {
      props: { frame: makeFrame({ pitch: 90, roll: 30, yaw: 0 }) },
    })
    const transform = wrapper.html()
    // Single transform attribute on the rotating horizon group.
    expect(transform).toMatch(/transform="rotate\(-30\) translate\(0 180\)"/)
  })

  it('updates reactively when the frame prop changes (live telemetry stream)', async () => {
    const wrapper = mount(AttitudeHorizon, {
      props: { frame: makeFrame({ pitch: 0, roll: 0, yaw: 0 }) },
    })
    expect(wrapper.find('[data-testid="attitude-horizon-pills"]').text()).toContain('P +0°')
    // Simulate next telemetry frame arriving from the WS stream.
    await wrapper.setProps({ frame: makeFrame({ pitch: 45, roll: -20, yaw: 180 }) })
    const text = wrapper.find('[data-testid="attitude-horizon-pills"]').text()
    expect(text).toContain('P +45°')
    expect(text).toContain('R -20°')
    expect(text).toContain('H 180°')
  })

  it('null frame is treated identically to no-data (no transform applied to the horizon group)', () => {
    const wrapper = mount(AttitudeHorizon, { props: { frame: null } })
    // The horizon group with the rotating transform is NOT rendered in the no-data
    // state — instead a stub diagonal-stripe rectangle indicates "no signal".
    expect(wrapper.html()).not.toMatch(/transform="rotate\([\-0-9.]+\) translate/)
  })
})
