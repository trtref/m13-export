// SPDX-License-Identifier: Apache-2.0
// tabulated_atmosphere.spec.ts — J-ENV-MSIS.
//
// Locks the browser (WASM HUD) consumer of the frozen atmosphere-profile CSV
// SSOT. The C++ AtmosphereModel and the Python server already consume the SAME
// committed tables; this proves the TS `TabulatedAtmosphere`:
//
//   * reproduces every CSV grid-node value bit-exactly (density + sound speed),
//   * interpolates between nodes the way the C++ `linear_interp` does (clamped),
//   * parses + rejects a malformed CSV (fail-loud, Rule #13),
//   * loads a committed profile via the public /data path (loader smoke test).
//
// This is the Rule #14 cross-language parity guard on the browser side: the
// Cinema density/speed-of-sound readout must match the server run when the
// operator selects a climatology profile.

import { describe, expect, it, vi } from 'vitest'
import { readFileSync, readdirSync, existsSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  TabulatedAtmosphere,
  parseAtmosphereCsv,
  loadAtmosphereProfile,
  type AtmosphereProfileTable,
} from '@/lib/atmosphere'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
// web/src/lib/atmosphere/__tests__ → repo root is 6 levels up.
const REPO_ROOT = resolve(__dirname, '..', '..', '..', '..', '..')
const PROFILES_DIR = resolve(
  REPO_ROOT,
  'web',
  'public',
  'data',
  'atmosphere_profiles',
)

function profileIds(): string[] {
  if (!existsSync(PROFILES_DIR)) return []
  return readdirSync(PROFILES_DIR, { withFileTypes: true })
    .filter((d) => d.isDirectory() && !d.name.startsWith('_'))
    .map((d) => d.name)
    .sort()
}

function readCsv(id: string): string {
  return readFileSync(
    resolve(PROFILES_DIR, id, 'atmosphere_table.csv'),
    'utf-8',
  )
}

/** Independent oracle CSV parse (does not use the code under test). */
function oracle(id: string) {
  const lines = readCsv(id)
    .split(/\r?\n/)
    .filter((l) => l.trim().length > 0)
  const rows = lines.slice(1).map((l) => l.split(',').map(Number))
  return {
    altitudeM: rows.map((r) => r[0]),
    pressurePa: rows.map((r) => r[1]),
    temperatureK: rows.map((r) => r[2]),
    densityKgM3: rows.map((r) => r[3]),
    speedOfSoundMs: rows.map((r) => r[4]),
  }
}

const IDS = profileIds()

describe('TabulatedAtmosphere — J-ENV-MSIS', () => {
  it('the committed profile library is present', () => {
    expect(existsSync(PROFILES_DIR)).toBe(true)
    expect(IDS).toContain('isa_standard')
    expect(IDS.some((id) => id !== 'isa_standard')).toBe(true)
  })

  it.each(IDS)('parses %s and reproduces node values bit-exactly', (id) => {
    const table = parseAtmosphereCsv(readCsv(id))
    const atm = new TabulatedAtmosphere(table)
    const o = oracle(id)
    for (let i = 0; i < o.altitudeM.length; i++) {
      const h = o.altitudeM[i]
      // At a grid node, interpolation returns the exact node value.
      expect(atm.density(h)).toBe(o.densityKgM3[i])
      expect(atm.soundSpeed(h)).toBe(o.speedOfSoundMs[i])
    }
  })

  it.each(IDS)('%s: every tabulated value is physically valid', (id) => {
    const o = oracle(id)
    for (let i = 0; i < o.altitudeM.length; i++) {
      expect(o.densityKgM3[i]).toBeGreaterThan(0)
      expect(o.temperatureK[i]).toBeGreaterThan(1)
      expect(o.speedOfSoundMs[i]).toBeGreaterThan(0)
    }
  })

  it('interpolates the midpoint of a segment linearly (C++ parity)', () => {
    const table: AtmosphereProfileTable = {
      altitudeM: [0, 100000, 200000],
      pressurePa: [101325, 0.032, 8.5e-4],
      temperatureK: [288.15, 195.08, 900],
      densityKgM3: [1.225, 5.6e-7, 2.5e-10],
      speedOfSoundMs: [340.29, 280, 600],
    }
    const atm = new TabulatedAtmosphere(table)
    // Midpoint of [100km, 200km]: linear interp of density + sound speed.
    expect(atm.density(150000)).toBeCloseTo((5.6e-7 + 2.5e-10) / 2, 15)
    expect(atm.soundSpeed(150000)).toBeCloseTo((280 + 600) / 2, 9)
  })

  it('clamps outside the tabulated range (no extrapolation)', () => {
    const table: AtmosphereProfileTable = {
      altitudeM: [0, 10000],
      pressurePa: [101325, 26500],
      temperatureK: [288.15, 223.15],
      densityKgM3: [1.225, 0.4135],
      speedOfSoundMs: [340.29, 299.53],
    }
    const atm = new TabulatedAtmosphere(table)
    // Below the floor → first sample; above the ceiling → last sample.
    expect(atm.density(-500)).toBe(1.225)
    expect(atm.density(50000)).toBe(0.4135)
    expect(atm.soundSpeed(-500)).toBe(340.29)
    expect(atm.soundSpeed(50000)).toBe(299.53)
  })

  it('exposes the table ceiling', () => {
    const atm = new TabulatedAtmosphere(parseAtmosphereCsv(readCsv('isa_standard')))
    const o = oracle('isa_standard')
    expect(atm.maxAltitudeM).toBe(o.altitudeM[o.altitudeM.length - 1])
  })

  // ---- fail-loud parsing (Rule #13) ----
  it('rejects a header mismatch', () => {
    expect(() =>
      parseAtmosphereCsv('alt,p,t,rho,a\n0,1,2,3,4'),
    ).toThrow(/header mismatch/)
  })

  it('rejects a table with fewer than 2 rows', () => {
    const header =
      'altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s'
    expect(() => parseAtmosphereCsv(`${header}\n0,1,2,3,4`)).toThrow(
      />= 2 rows/,
    )
  })

  it('rejects non-increasing altitude', () => {
    const header =
      'altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s'
    expect(() =>
      parseAtmosphereCsv(`${header}\n100,1,2,3,4\n50,1,2,3,4`),
    ).toThrow(/not strictly increasing/)
  })

  it('constructor rejects a single-row table', () => {
    expect(
      () =>
        new TabulatedAtmosphere({
          altitudeM: [0],
          pressurePa: [1],
          temperatureK: [288],
          densityKgM3: [1.225],
          speedOfSoundMs: [340],
        }),
    ).toThrow(/>= 2 rows/)
  })

  // ---- loader (fetch) ----
  it('loads a committed profile via the public /data path', async () => {
    const csv = readCsv('midlat_avg_solaravg')
    const fakeFetch = vi.fn(async (url: string) => {
      expect(url).toBe(
        '/data/atmosphere_profiles/midlat_avg_solaravg/atmosphere_table.csv',
      )
      return { ok: true, status: 200, text: async () => csv } as Response
    })
    const atm = await loadAtmosphereProfile(
      'midlat_avg_solaravg',
      fakeFetch as unknown as typeof fetch,
    )
    expect(atm).toBeInstanceOf(TabulatedAtmosphere)
    // The loaded model reaches 400 km (MSIS ceiling).
    expect(atm.maxAltitudeM).toBe(400000)
  })

  it('loader rejects a bad profile id (no path traversal)', async () => {
    await expect(
      loadAtmosphereProfile('../../etc/passwd'),
    ).rejects.toThrow(/invalid atmosphere profile id/)
  })

  it('loader rejects an HTTP error', async () => {
    const fakeFetch = vi.fn(async () => ({
      ok: false,
      status: 404,
      text: async () => '',
    } as Response))
    await expect(
      loadAtmosphereProfile('isa_standard', fakeFetch as unknown as typeof fetch),
    ).rejects.toThrow(/HTTP 404/)
  })
})
