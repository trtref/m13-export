/**
 * J-R7.9.1 — Vitest unit tests for `@/api/sensors`.
 *
 * Locks five client-side contracts so the Stage 3.1 picker stays in
 * sync with the FastAPI `/api/sensors/*` surface in
 * `py_glue/m13_py/server/sensor_library.py`:
 *
 *   1. `fetchSensorLibrary()` GETs `/sensors/library` and returns the
 *      `{version, count, sensors: {imu, baro, mag, gps}}`
 *      envelope unmodified.
 *   2. `fetchSensorChip(kind, id)` GETs the per-kind route with both
 *      path components URL-encoded — a chip id with a slash in it
 *      must never travel the wire raw (avoids the wildcard match the
 *      FastAPI router would otherwise hit).
 *   3. `validateSensorReference(kind, ref)` POSTs the camelCase body
 *      shape `{kind, chip_ref}` that the Pydantic
 *      `ValidateReferenceRequest` accepts (Rule #14: cross-language
 *      field parity).
 *   4. Network errors propagate as thrown rejections so the UI's
 *      try/catch can surface "Library unavailable" instead of silently
 *      swallowing (Rule #13: fail-loud).
 *   5. Resolved chip specs are typed: the discriminated union
 *      surfaces the `kind` discriminator + a kind-specific numeric
 *      field for each branch.
 *
 * Mocks the axios singleton in `@/api/client` the same way
 * `web/src/api/__tests__/mission.spec.ts` does — no live HTTP.
 *
 * @req SR-SNS-LIBRARY-001 (DAL B)
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../../api/client'
import {
  fetchSensorLibrary,
  fetchSensorChip,
  validateSensorReference,
  type ImuSpec,
  type BaroSpec,
  type GpsSpec,
  type SensorChipSpec,
  type SensorLibraryResponse,
  type ValidateReferenceResponse,
} from '../../api/sensors'

beforeEach(() => {
  vi.restoreAllMocks()
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const IMU_BMI088: ImuSpec = {
  id: 'bmi088',
  name: 'Bosch BMI088',
  manufacturer: 'Bosch',
  kind: 'imu',
  gyro_noise_density_dps_rthz: 0.014,
  accel_noise_density_ug_rthz: 175,
  gyro_bias_stability_dph: 2,
  accel_bias_stability_mg: 0.1,
  gyro_dynamic_range_dps: 2000,
  accel_dynamic_range_g: 24,
  bandwidth_hz: 280,
  update_rate_hz: 2000,
  notes: null,
}

const BARO_BMP388: BaroSpec = {
  id: 'bmp388',
  name: 'Bosch BMP388',
  manufacturer: 'Bosch',
  kind: 'baro',
  noise_rms_pa: 4,
  bias_drift_pa_per_s: null,
  update_rate_hz: 200,
  notes: null,
}

const GPS_ZED_F9P: GpsSpec = {
  id: 'ublox-zed-f9p',
  name: 'u-blox ZED-F9P',
  manufacturer: 'u-blox',
  kind: 'gps',
  pos_noise_m: 1.0,
  vel_noise_mps: 0.05,
  update_rate_hz: 10,
  latency_ms: 50,
  notes: null,
}

const FULL_LIBRARY: SensorLibraryResponse = {
  version: 1,
  count: 3,
  sensors: {
    imu: [IMU_BMI088],
    baro: [BARO_BMP388],
    mag: [],
    gps: [GPS_ZED_F9P],
  },
}

// ---------------------------------------------------------------------------
// 1. fetchSensorLibrary
// ---------------------------------------------------------------------------

describe('@/api/sensors — fetchSensorLibrary', () => {
  it('GETs /sensors/library and returns the full envelope', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: FULL_LIBRARY } as never)

    const lib = await fetchSensorLibrary()

    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy).toHaveBeenCalledWith('/sensors/library')
    expect(lib.version).toBe(1)
    expect(lib.count).toBe(3)
    expect(lib.sensors.imu).toHaveLength(1)
    expect(lib.sensors.imu[0].id).toBe('bmi088')
    expect(lib.sensors.gps[0].pos_noise_m).toBe(1.0)
    // Empty kinds must round-trip as empty arrays (not undefined) so
    // the UI's chip <select> can iterate without a null guard.
    expect(Array.isArray(lib.sensors.mag)).toBe(true)
    expect(lib.sensors.mag).toHaveLength(0)
  })

  it('propagates network failures as a rejected promise (fail-loud)', async () => {
    const boom = new Error('ECONNREFUSED')
    vi.spyOn(api, 'get').mockRejectedValue(boom)

    await expect(fetchSensorLibrary()).rejects.toThrow(/ECONNREFUSED/)
  })
})

// ---------------------------------------------------------------------------
// 2. fetchSensorChip — URL encoding + path shape
// ---------------------------------------------------------------------------

describe('@/api/sensors — fetchSensorChip', () => {
  it('GETs /sensors/library/{kind}/{id} for a happy-path chip id', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: IMU_BMI088 } as never)

    const chip = await fetchSensorChip('imu', 'bmi088')

    expect(spy).toHaveBeenCalledWith('/sensors/library/imu/bmi088')
    expect(chip.id).toBe('bmi088')
    expect(chip.kind).toBe('imu')
  })

  it('URL-encodes path components (defends against slash injection)', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: { id: 'test' } } as never)

    await fetchSensorChip('imu', 'has/slash')

    expect(spy).toHaveBeenCalledWith('/sensors/library/imu/has%2Fslash')
  })

  it('URL-encodes a kind argument that contains a slash too', async () => {
    // Defensive — the SensorKind union forbids slashes at compile time,
    // but a runtime caller can sneak one in via `as SensorKind`. The
    // client must encode anyway so an evil chip id never escapes.
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: { id: 'x' } } as never)

    await fetchSensorChip(
      'gps/../mag' as unknown as 'gps',
      'safe-id',
    )
    expect(spy).toHaveBeenCalledWith('/sensors/library/gps%2F..%2Fmag/safe-id')
  })

  it('propagates 404s as a rejected promise', async () => {
    const err = new Error('Request failed with status code 404') as Error & {
      response?: { status: number }
    }
    err.response = { status: 404 }
    vi.spyOn(api, 'get').mockRejectedValue(err)

    await expect(fetchSensorChip('imu', 'no-such-chip')).rejects.toThrow(/404/)
  })
})

// ---------------------------------------------------------------------------
// 3. validateSensorReference
// ---------------------------------------------------------------------------

describe('@/api/sensors — validateSensorReference', () => {
  it('POSTs /sensors/validate-reference with the canonical {kind, chip_ref} body', async () => {
    const ok: ValidateReferenceResponse = {
      kind: 'imu',
      chip_ref: 'bmi088',
      valid: true,
      resolved: IMU_BMI088,
      known_ids: ['bmi088'],
    }
    const spy = vi.spyOn(api, 'post').mockResolvedValue({ data: ok } as never)

    const result = await validateSensorReference('imu', 'bmi088')

    expect(spy).toHaveBeenCalledTimes(1)
    const [url, body] = spy.mock.calls[0] as [string, { kind: string; chip_ref: string }]
    expect(url).toBe('/sensors/validate-reference')
    // Rule #14: the Pydantic model is `ValidateReferenceRequest` with
    // snake_case `chip_ref`. The TS client MUST send that exact key.
    expect(body.kind).toBe('imu')
    expect(body.chip_ref).toBe('bmi088')
    // No half-camel: the camelCase alias gateway is single-source.
    const serialised = JSON.stringify(body)
    expect(serialised).not.toContain('"chipRef"')
    expect(serialised).not.toContain('"chip-ref"')

    expect(result.valid).toBe(true)
    expect(result.resolved?.id).toBe('bmi088')
  })

  it('surfaces a negative validation envelope verbatim', async () => {
    const negative: ValidateReferenceResponse = {
      kind: 'gps',
      chip_ref: 'no-such-gps',
      valid: false,
      resolved: null,
      known_ids: ['ublox-zed-f9p'],
    }
    vi.spyOn(api, 'post').mockResolvedValue({ data: negative } as never)

    const result = await validateSensorReference('gps', 'no-such-gps')

    expect(result.valid).toBe(false)
    expect(result.resolved).toBeNull()
    expect(result.known_ids).toContain('ublox-zed-f9p')
  })
})

// ---------------------------------------------------------------------------
// 4. Discriminated union — TS contract sanity
// ---------------------------------------------------------------------------

describe('@/api/sensors — SensorChipSpec discriminated union', () => {
  it('lets a consumer narrow by `kind` discriminator', () => {
    const chips: SensorChipSpec[] = [IMU_BMI088, BARO_BMP388, GPS_ZED_F9P]

    for (const chip of chips) {
      if (chip.kind === 'imu') {
        // IMU branch — gyro_noise_density_dps_rthz is required & numeric.
        expect(typeof chip.gyro_noise_density_dps_rthz).toBe('number')
        expect(chip.bandwidth_hz).toBeGreaterThan(0)
      } else if (chip.kind === 'baro') {
        expect(typeof chip.noise_rms_pa).toBe('number')
        // bias_drift_pa_per_s is optional but present in the type
        expect(chip).toHaveProperty('bias_drift_pa_per_s')
      } else if (chip.kind === 'gps') {
        expect(typeof chip.pos_noise_m).toBe('number')
        expect(typeof chip.latency_ms).toBe('number')
      }
    }
  })
})
