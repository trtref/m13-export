/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * useSeekerDesignStore — zero-test Pinia store from the A19 matrix.
 * J-R11.8.1 SSOT for `SeekerDesignerPane.vue` (Stage 1.5). Backend
 * contract: `seekerOverrideRequest` is the EXACT payload `useSimStore`
 * forwards to `/api/runs::seeker_override` so the pane only authors
 * what the backend already consumes (Rule #1 + Rule #16).
 *
 * Pre-fix any regression that diverged the TS defaults from
 * `seeker_factory.build_seeker_spec` (py_glue/m13_py/server/
 * seeker_factory.py L91-L106) would silently break Rule #14 cross-
 * language parity — the pane would draft against one set of numbers
 * and the run against another.
 *
 * @req SR-UX-SEE-DESIGNER-001 Rule #1 + Rule #14
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('useSeekerDesignStore — contract', () => {
  const src = readSrc('src/stores/useSeekerDesignStore.ts')

  it('Rule #14 — SEEKER_DESIGN_DEFAULTS exposed as frozen const (no silent mutation)', () => {
    expect(src).toMatch(/export const SEEKER_DESIGN_DEFAULTS = \{[\s\S]{0,2000}\} as const/)
  })

  it('Rule #14 — kind default is IR (mirrors seeker_factory.build_seeker_spec L91)', () => {
    expect(src).toMatch(/kind: 'IR' as SeekerKindRequest/)
  })

  it('Rule #14 — fov_deg default is 5.0 (matches C++ "±5° default" comment)', () => {
    expect(src).toMatch(/fov_deg: 5\.0/)
  })

  it('Rule #14 — min/max range defaults are 50 m / 30 km (canonical bench tactical range)', () => {
    expect(src).toMatch(/min_range_m: 50\.0/)
    expect(src).toMatch(/max_range_m: 30_000\.0/)
  })

  it('Rule #14 — SNR thresholds are 8 / 25 dB (canonical detection / saturation)', () => {
    expect(src).toMatch(/snr_threshold_db: 8\.0/)
    expect(src).toMatch(/snr_saturation_db: 25\.0/)
  })

  it('Rule #14 — range_snr_exponent default is 4 (R^4 law per detection-theory canonical)', () => {
    // 2 (point source intensity) / 3 (cubic falloff) / 4 (R^4 radar
    // equation for monostatic radar). The default is 4 for the
    // canonical bench case. A regression that softened to 2 would
    // make the seeker artificially long-ranged in the run.
    expect(src).toMatch(/range_snr_exponent: 4 as 2 \| 3 \| 4/)
  })

  it('J-R7.CH8.4 — gimbal envelope defaults (az 180° / el 90°) wired on the wire', () => {
    // Per J-R7.CH8.4 these went ON THE WIRE — the run actually gates
    // intercept on the envelope, so the defaults MUST match the C++
    // canonical 360°/180° full hemisphere.
    expect(src).toMatch(/gimbal_az_limit_deg: 180\.0/)
    expect(src).toMatch(/gimbal_el_limit_deg: 90\.0/)
  })

  it('J-R7.CH8.5 — low_transmittance_threshold default is 0.05 (5% smoke lock floor)', () => {
    // The smoke-obscuration lock threshold — proven wire-level in
    // py_glue/tests/test_seeker_los_warning.py per the header note.
    expect(src).toMatch(/low_transmittance_threshold: 0\.05/)
  })

  it('J-OOSC — detection-env defaults mirror schemas.py::SeekerOverride canonical', () => {
    // ARW 5e-4 rad / bias 1e-3 rad / daylight gate 90° (=π/2) / illuminator
    // ON / countermeasure OFF — a drift here would emit a non-default field on
    // the wire for an untouched pane (Rule #20 regression).
    expect(src).toMatch(/arw_sigma_rad: 5\.0e-4/)
    expect(src).toMatch(/bias_sigma_rad: 1\.0e-3/)
    expect(src).toMatch(/daylight_zenith_max_deg: 90\.0/)
    expect(src).toMatch(/illuminator_on: true/)
    expect(src).toMatch(/countermeasure: false/)
  })

  it('Rule #11 — header names J-R11.8.1 + the seeker_factory reference file', () => {
    expect(src).toMatch(/J-R11\.8\.1/)
    expect(src).toMatch(/seeker_factory\.py L91-L106/)
  })

  it('Rule #11 — header documents Rule #1 + Rule #9 (cross-store wiring deferred to followup)', () => {
    expect(src).toMatch(/Rule #1/)
    expect(src).toMatch(/Rule #9/)
    expect(src).toMatch(/J-R11\.8-FOLLOWUP/)
  })

  it('Rule #16 — local-only fields explicitly documented (not silent vaporware)', () => {
    // target_preset + rcs/thermal/albedo + slew_rate + damping_ratio
    // are local-only this session; the header MUST name them so a
    // future audit knows the wire boundary.
    expect(src).toMatch(/Local-only fields/)
    expect(src).toMatch(/target_preset/)
    expect(src).toMatch(/max_slew_rate_deg_s/)
    expect(src).toMatch(/damping_ratio/)
  })

  it('TARGET_PRESETS exposes the canonical 4-aspect catalog (Fighter / Helicopter / Tank top / …)', () => {
    expect(src).toMatch(/TARGET_PRESETS: TargetPreset\[\] = \[/)
    expect(src).toMatch(/name: 'Fighter Aircraft'/)
    expect(src).toMatch(/name: 'Helicopter'/)
    expect(src).toMatch(/name: 'Tank \(top\)'/)
  })

  it('Rule #14 — TargetPreset interface has rcs_m2 + thermal_K + visual_albedo (3 signature fields)', () => {
    expect(src).toMatch(
      /interface TargetPreset \{[\s\S]{0,400}rcs_m2: number[\s\S]{0,100}thermal_K: number[\s\S]{0,100}visual_albedo: number/,
    )
  })

  it('uses defineStore from pinia (canonical Pinia setup-store pattern)', () => {
    expect(src).toMatch(/import \{ defineStore \} from 'pinia'/)
    expect(src).toMatch(/export const useSeekerDesignStore = defineStore\(/)
  })
})
