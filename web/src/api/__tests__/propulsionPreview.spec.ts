/**
 * R3.7.5 — Propulsion preview API client wire-contract tests.
 *
 * Locks the URL + body shape of the propulsion preview endpoint so a
 * server-side rename or schema drift surfaces in CI rather than as a
 * broken composer pane.
 *
 * @req SR-UX-PROP-COMPOSER-001
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  fetchPropulsionPreviewIndex,
  previewPropulsion,
  DEFAULT_STAGE_INPUT,
  HYBRID_DEFAULTS,
  LIQUID_DEFAULTS,
  SOLID_DEFAULTS,
} from '../propulsionPreview'

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('previewPropulsion — wire contract', () => {
  it('POSTs to /propulsion/preview', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        stages: [
          {
            name: 'S1',
            kind: 'solid',
            dry_mass_kg: 50,
            propellant_mass_kg: 200,
            average_thrust_N: 5000,
            isp_used_s: 240,
            burn_time_s: 30,
            total_impulse_Ns: 150_000,
            mass_flow_rate_kg_s: 2.12,
            delta_v_mps: 800,
            stack_mass_initial_kg: 350,
            stack_mass_final_kg: 150,
            notes: [],
          },
        ],
        total_delta_v_mps: 800,
        total_burn_time_s: 30,
        total_propellant_kg: 200,
        total_initial_mass_kg: 350,
        bindings_ok: true,
      },
    } as never)

    const req = {
      stages: [DEFAULT_STAGE_INPUT],
    }
    const res = await previewPropulsion(req)
    expect(spy).toHaveBeenCalledWith('/propulsion/preview', req)
    expect(res.bindings_ok).toBe(true)
    expect(res.stages).toHaveLength(1)
  })

  it('surfaces FastAPI string detail instead of the generic Axios 422', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      isAxiosError: true,
      name: 'AxiosError',
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: 'operator_thrust_curve must start at t_s=0',
        },
      },
    } as never)

    await expect(
      previewPropulsion({
        stages: [DEFAULT_STAGE_INPUT],
      }),
    ).rejects.toThrow('operator_thrust_curve must start at t_s=0')
  })

  it('formats Pydantic validator details with the failing field path', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      isAxiosError: true,
      name: 'AxiosError',
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: [
            {
              type: 'literal_error',
              loc: ['body', 'stages', 0, 'propulsion_mode'],
              msg: "Input should be 'curve', 'manual' or 'table'",
            },
          ],
        },
      },
    } as never)

    await expect(
      previewPropulsion({
        stages: [DEFAULT_STAGE_INPUT],
      }),
    ).rejects.toThrow(
      "stages.0.propulsion_mode: Input should be 'curve', 'manual' or 'table'",
    )
  })
})

describe('fetchPropulsionPreviewIndex — wire contract', () => {
  it('hits GET /propulsion/preview', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        stage_kinds: [
          { id: 'solid', endpoint: '/api/propulsion/preview' },
          { id: 'liquid', endpoint: '/api/propulsion/preview' },
          { id: 'hybrid', endpoint: '/api/propulsion/preview' },
        ],
        max_stages: 4,
        bindings_ok: true,
      },
    } as never)
    const got = await fetchPropulsionPreviewIndex()
    expect(spy).toHaveBeenCalledWith('/propulsion/preview')
    expect(got.max_stages).toBe(4)
    const ids = got.stage_kinds.map((k) => k.id).sort()
    expect(ids).toEqual(['hybrid', 'liquid', 'solid'])
  })
})

describe('default request bodies are valid', () => {
  it('SOLID_DEFAULTS has positive thrust, Isp, burn time', () => {
    expect(SOLID_DEFAULTS.nominal_thrust_N).toBeGreaterThan(0)
    expect(SOLID_DEFAULTS.isp_s).toBeGreaterThan(0)
    expect(SOLID_DEFAULTS.isp_s).toBeLessThanOrEqual(400)
    expect(SOLID_DEFAULTS.burn_time_s).toBeGreaterThan(0)
  })

  it('LIQUID_DEFAULTS has throttle in [0.2, 1.0]', () => {
    expect(LIQUID_DEFAULTS.throttle).toBeGreaterThanOrEqual(0.2)
    expect(LIQUID_DEFAULTS.throttle).toBeLessThanOrEqual(1.0)
    expect(LIQUID_DEFAULTS.isp_vac_s).toBeGreaterThan(LIQUID_DEFAULTS.isp_sl_s)
  })

  it('HYBRID_DEFAULTS has consistent regression-rate model', () => {
    expect(HYBRID_DEFAULTS.regression_a_m_s).toBeGreaterThan(0)
    expect(HYBRID_DEFAULTS.regression_n).toBeGreaterThan(0)
    expect(HYBRID_DEFAULTS.regression_n).toBeLessThanOrEqual(1)
    expect(HYBRID_DEFAULTS.grain_outer_radius_m).toBeGreaterThan(
      HYBRID_DEFAULTS.initial_port_radius_m,
    )
  })

  it('DEFAULT_STAGE_INPUT carries a solid spec', () => {
    expect(DEFAULT_STAGE_INPUT.kind).toBe('solid')
    expect(DEFAULT_STAGE_INPUT.solid).toBeDefined()
    expect(DEFAULT_STAGE_INPUT.liquid).toBeUndefined()
    expect(DEFAULT_STAGE_INPUT.hybrid).toBeUndefined()
  })
})
