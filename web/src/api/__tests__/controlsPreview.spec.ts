/**
 * R3.3.9 + R3.4.8 — Controls/Guidance preview API client wire-contract
 * tests.
 *
 * Locks the URL + body shape of every preview endpoint from the TS side
 * so a server-side rename / Pydantic schema drift surfaces in CI rather
 * than as a broken pane.
 *
 * @req SR-UX-CTL-PREVIEW-001 SR-UX-GUI-DASHBOARD-001
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  designThreeLoopFromAero,
  fetchControlsPreviewIndex,
  fetchGuidancePreviewIndex,
  previewImpactAngle,
  previewIndi,
  previewLqr,
  previewMpc,
  previewPn,
  previewSmc,
  IMPACT_ANGLE_DEFAULT_REQUEST,
  INDI_DEFAULT_REQUEST,
  LQR_DEFAULT_REQUEST,
  MPC_DEFAULT_REQUEST,
  PN_DEFAULT_REQUEST,
  SMC_DEFAULT_REQUEST,
} from '../controlsPreview'

beforeEach(() => {
  vi.restoreAllMocks()
})

// ─────────────────────────────────────────────────────────────────────
// Three-loop "design from aero" (J-R7.CH7.15)
// ─────────────────────────────────────────────────────────────────────
describe('designThreeLoopFromAero — wire contract', () => {
  it('POSTs to /controls/design/three-loop and returns the designed gains', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'Qabthah1',
        three_loop_k_a: 0.349,
        three_loop_k_q: 7.51,
        three_loop_k_d: 3.76,
        three_loop_k_roll: 0.078,
        three_loop_moment_max: [14, 48, 48],
        airframe: {
          velocity_mps: 103, altitude_m: 2177, mach: 0.3, q_bar_pa: 5043,
          iyy_kgm2: 1.165, cm_alpha_per_rad: -10, cn_alpha_per_rad: 13.8,
          cm_delta_per_rad: -15.9, cm_q_per_rad: -2.4, omega_af_rad_s: 8.66,
          classification: 'stable', response_type: 'non_minimum_phase',
        },
        warnings: [],
      },
    } as never)
    const result = await designThreeLoopFromAero({ preset: 'Qabthah1' })
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0][0]).toBe('/controls/design/three-loop')
    expect(spy.mock.calls[0][1]).toEqual({ preset: 'Qabthah1' })
    expect(result.three_loop_k_q).toBe(7.51)
    expect(result.three_loop_moment_max).toEqual([14, 48, 48])
    expect(result.airframe.classification).toBe('stable')
  })

  it('forwards optional design targets in the body', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({ data: {} } as never)
    await designThreeLoopFromAero({ preset: 'aim9', zeta_inner: 0.7, loop_gain: 3 })
    expect(spy.mock.calls[0][1]).toEqual({
      preset: 'aim9', zeta_inner: 0.7, loop_gain: 3,
    })
  })
})

// ─────────────────────────────────────────────────────────────────────
// LQR
// ─────────────────────────────────────────────────────────────────────

describe('previewLqr — wire contract', () => {
  it('POSTs to /controls/preview/lqr with the supplied body', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({
        data: {
          K: [
            [1, 0, 0, 0, 0, 0],
            [0, 1, 0, 0, 0, 0],
            [0, 0, 1, 0, 0, 0],
          ],
          closed_loop_poles_re: [0, 0, 0, 0, 0, 0],
          closed_loop_poles_im: [0, 0, 0, 0, 0, 0],
          gain_norm: 1.23,
          cost_to_go_trace: 4.5,
          dare_iterations: 12,
          stable: true,
        },
      } as never)
    const result = await previewLqr(LQR_DEFAULT_REQUEST)
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0][0]).toBe('/controls/preview/lqr')
    expect(spy.mock.calls[0][1]).toEqual(LQR_DEFAULT_REQUEST)
    expect(result.stable).toBe(true)
    expect(result.K).toHaveLength(3)
    expect(result.K[0]).toHaveLength(6)
  })

  it('default request has 6-entry Q + 3-entry R', () => {
    expect(LQR_DEFAULT_REQUEST.Q_diag).toHaveLength(6)
    expect(LQR_DEFAULT_REQUEST.R_diag).toHaveLength(3)
    for (const q of LQR_DEFAULT_REQUEST.Q_diag) expect(q).toBeGreaterThanOrEqual(0)
    for (const r of LQR_DEFAULT_REQUEST.R_diag) expect(r).toBeGreaterThan(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// MPC
// ─────────────────────────────────────────────────────────────────────

describe('previewMpc — wire contract', () => {
  it('POSTs to /controls/preview/mpc and parses the response shape', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        horizon: 15,
        hessian_condition_number: 12.0,
        gradient_map_shape: [45, 6],
        moment_max: [5, 5, 5],
        predicted_state_trajectory: Array(16)
          .fill(0)
          .map(() => [0, 0, 0, 0, 0, 0]),
        predicted_input_trajectory: Array(15)
          .fill(0)
          .map(() => [0, 0, 0]),
        saturation_hit: false,
        qp_converged: true,
        qp_iterations: 12,
      },
    } as never)
    const result = await previewMpc(MPC_DEFAULT_REQUEST)
    expect(spy).toHaveBeenCalledWith('/controls/preview/mpc', MPC_DEFAULT_REQUEST)
    expect(result.horizon).toBe(15)
    expect(result.predicted_state_trajectory).toHaveLength(16)
    expect(result.predicted_input_trajectory).toHaveLength(15)
  })

  it('default request enforces horizon ≥ 1 + moment_max > 0', () => {
    expect(MPC_DEFAULT_REQUEST.horizon).toBeGreaterThanOrEqual(1)
    for (const m of MPC_DEFAULT_REQUEST.moment_max) expect(m).toBeGreaterThan(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// SMC
// ─────────────────────────────────────────────────────────────────────

describe('previewSmc — wire contract', () => {
  it('POSTs to /controls/preview/smc and propagates the axis', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        axis: 'pitch',
        Lambda_axis: 3,
        K_axis: 10,
        Phi_axis: 0.1,
        eta: 1,
        surface_samples: [],
        time_constant_s: [0.33, 0.33, 0.33],
        chattering_risk: 'low',
      },
    } as never)
    await previewSmc(SMC_DEFAULT_REQUEST)
    expect(spy.mock.calls[0][1]).toMatchObject({ axis: 'pitch' })
  })

  it('default request has 3-vector Λ / K / Φ all strictly positive', () => {
    for (const v of [
      ...SMC_DEFAULT_REQUEST.Lambda_diag,
      ...SMC_DEFAULT_REQUEST.K_diag,
      ...SMC_DEFAULT_REQUEST.Phi_diag,
    ]) {
      expect(v).toBeGreaterThan(0)
    }
  })
})

// ─────────────────────────────────────────────────────────────────────
// INDI
// ─────────────────────────────────────────────────────────────────────

describe('previewIndi — wire contract', () => {
  it('POSTs to /controls/preview/indi with a 3×3 G matrix', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        G: INDI_DEFAULT_REQUEST.G,
        singular_values: [1, 1, 1],
        condition_number: 1,
        rank: 3,
        invertibility: 'good',
        pseudo_inverse: INDI_DEFAULT_REQUEST.G,
      },
    } as never)
    const result = await previewIndi(INDI_DEFAULT_REQUEST)
    expect(result.invertibility).toBe('good')
    expect(result.G).toHaveLength(3)
  })

  it('default G matrix is identity', () => {
    expect(INDI_DEFAULT_REQUEST.G).toEqual([
      [1, 0, 0],
      [0, 1, 0],
      [0, 0, 1],
    ])
  })
})

// ─────────────────────────────────────────────────────────────────────
// PN
// ─────────────────────────────────────────────────────────────────────

describe('previewPn — wire contract', () => {
  it('POSTs to /guidance/preview/pn', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        N: 4,
        accel_cmd_unsaturated_mps2: 60,
        accel_cmd_mps2: 60,
        accel_in_saturation: false,
        time_to_go_s: 3.3,
        miss_distance_pred_m: 0.5,
        closing_velocity_mps: 300,
        range_m: 1000,
        los_rate_rad_s: 0.05,
      },
    } as never)
    await previewPn(PN_DEFAULT_REQUEST)
    expect(spy).toHaveBeenCalledWith('/guidance/preview/pn', PN_DEFAULT_REQUEST)
  })

  it('default request has N in [1, 10]', () => {
    expect(PN_DEFAULT_REQUEST.N).toBeGreaterThanOrEqual(1)
    expect(PN_DEFAULT_REQUEST.N).toBeLessThanOrEqual(10)
  })
})

// ─────────────────────────────────────────────────────────────────────
// Impact-angle
// ─────────────────────────────────────────────────────────────────────

describe('previewImpactAngle — wire contract', () => {
  it('POSTs to /guidance/preview/impact_angle', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        accel_cmd_mps2: 10,
        accel_in_saturation: false,
        time_to_go_s: 5,
        gamma_error_rad: 0.5,
        predicted_impact_gamma_rad: -1.4,
        on_target_envelope: true,
      },
    } as never)
    await previewImpactAngle(IMPACT_ANGLE_DEFAULT_REQUEST)
    expect(spy).toHaveBeenCalledWith(
      '/guidance/preview/impact_angle',
      IMPACT_ANGLE_DEFAULT_REQUEST,
    )
  })

  it('default γ desired is within ±π/2', () => {
    expect(Math.abs(IMPACT_ANGLE_DEFAULT_REQUEST.gamma_desired_rad)).toBeLessThan(
      Math.PI / 2 + 1e-9,
    )
  })
})

// ─────────────────────────────────────────────────────────────────────
// Index endpoints
// ─────────────────────────────────────────────────────────────────────

describe('preview index endpoints', () => {
  it('controls index lists the 4 controllers + bindings_ok flag', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        controllers: [
          { id: 'lqr', endpoint: '/api/controls/preview/lqr' },
          { id: 'mpc', endpoint: '/api/controls/preview/mpc' },
          { id: 'smc', endpoint: '/api/controls/preview/smc' },
          { id: 'indi', endpoint: '/api/controls/preview/indi' },
        ],
        bindings_ok: true,
      },
    } as never)
    const got = await fetchControlsPreviewIndex()
    const ids = (got.controllers ?? []).map((c) => c.id)
    expect(ids.sort()).toEqual(['indi', 'lqr', 'mpc', 'smc'])
    expect(got.bindings_ok).toBe(true)
  })

  it('guidance index lists pn + impact_angle laws', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        laws: [
          { id: 'pn', endpoint: '/api/guidance/preview/pn' },
          { id: 'impact_angle', endpoint: '/api/guidance/preview/impact_angle' },
        ],
        bindings_ok: true,
      },
    } as never)
    const got = await fetchGuidancePreviewIndex()
    const ids = (got.laws ?? []).map((l) => l.id)
    expect(ids.sort()).toEqual(['impact_angle', 'pn'])
  })
})
