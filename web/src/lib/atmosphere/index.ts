// SPDX-License-Identifier: Apache-2.0
// atmosphere/index.ts — J-CINEMA.3.2 (F-EXPERT-12) pluggable atmosphere model.
//
// The Cinema HUD's density + speed-of-sound were inlined Earth ISA-1976 math
// in useSimHud.ts (the formula + the implementation tangled together). This
// extracts the abstract interface so a future planetary mission (Mars / Lunar
// / Venus) can plug a concrete model WITHOUT touching the HUD.
//
// Per Rule #24 (YAGNI — extension lands at the moment of need, not pre-
// emptively) only the Earth implementation ships now. The non-Earth models are
// deferred in MOCK_DEBT::atmosphere-planetary-pluggability-deferred until the
// catalog actually contains a planetary rocket.
//
// `EarthIsa1976` originally carried the EXACT piecewise math inlined in
// useSimHud.ts (Rule #20 bit-parity with the pre-refactor HUD). That math was
// found to diverge from the simulator's table (F9, 2026-07-13) and was
// replaced by exact 7-point table interpolation — see the class docblock.

import { parseCsvTable } from "@/lib/csvTable"

/** A pluggable atmosphere: altitude (m AMSL) → density + speed of sound. */
export interface AtmosphereModel {
  /** Air density (kg/m³) at the given altitude (m above sea level). */
  density(altitudeM: number): number
  /** Speed of sound (m/s) at the given altitude (m above sea level). */
  soundSpeed(altitudeM: number): number
}

/** US Standard Atmosphere 1976 (the truncated 7-point table the WASM
 *  simulator carries).
 *
 *  F9 closure (2026-07-13): the pre-fix piecewise math skipped the 1 km
 *  anchor (constant 1.225 below 1 km — ~+10% density error at 1 km), used
 *  wrong sound-speed anchors (linear 340.29→295.07 over 0..11 km instead of
 *  the table's 336.43@1km / 320.55@5km / 299.53@10km) and invented an
 *  exponential tail above 50 km. It now interpolates the EXACT 7-point grid
 *  the C++ simulator flies through (default_sim_factory.hpp /
 *  us_std_1976_table.hpp) with the same clamped-linear semantics as
 *  `AtmosphereModel::linear_interp` (Rule #64 / #108). The grid parity is
 *  pinned by py_glue/tests/test_us_std_table_parity.py. */
const US_STD_1976_ALTITUDE_M = [0, 1000, 5000, 10000, 20000, 50000, 100000] as const
const US_STD_1976_DENSITY_KG_M3 = [1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7] as const
const US_STD_1976_SPEED_OF_SOUND_M_S = [340.29, 336.43, 320.55, 299.53, 295.07, 329.8, 280.0] as const

export class EarthIsa1976 implements AtmosphereModel {
  density(altitudeM: number): number {
    return interpClamped(US_STD_1976_ALTITUDE_M, US_STD_1976_DENSITY_KG_M3, altitudeM)
  }

  soundSpeed(altitudeM: number): number {
    return interpClamped(US_STD_1976_ALTITUDE_M, US_STD_1976_SPEED_OF_SOUND_M_S, altitudeM)
  }
}

/** Default model the Cinema HUD uses (Earth). Singleton — stateless. */
export const EARTH_ISA_1976 = new EarthIsa1976()

// ===========================================================================
// J-ENV-MSIS — TabulatedAtmosphere: reads a frozen climatology profile CSV.
// ===========================================================================
// The MSIS/ISA CSV library (web/public/data/atmosphere_profiles/) is the single
// produced artefact (D3 — no analytic MSIS port). The C++ AtmosphereModel and
// the Python server already consume it; this is the browser (WASM HUD) consumer
// so the Cinema density/speed-of-sound readout matches the server run when the
// operator selects a climatology profile. The interpolation clamps at the table
// bounds exactly like the C++ `linear_interp` (Rule #14 parity).

/** One parsed atmosphere profile — the 5 physical columns the HUD reads. */
export interface AtmosphereProfileTable {
  readonly altitudeM: readonly number[]
  readonly densityKgM3: readonly number[]
  readonly speedOfSoundMs: readonly number[]
  /** Pressure (Pa) — kept for completeness / future HUD readouts. */
  readonly pressurePa: readonly number[]
  /** Temperature (K) — kept for completeness / future HUD readouts. */
  readonly temperatureK: readonly number[]
}

/**
 * Linear interpolation matching the C++ `AtmosphereModel` interpolator:
 * clamps to the first / last sample outside the tabulated range (no
 * extrapolation), and returns the exact node value at a grid point.
 */
function interpClamped(
  xs: readonly number[],
  ys: readonly number[],
  x: number,
): number {
  const n = xs.length
  if (n === 0) return NaN
  if (n === 1) return ys[0]
  if (x <= xs[0]) return ys[0]
  if (x >= xs[n - 1]) return ys[n - 1]
  // Binary search for the segment [lo, lo+1] containing x.
  let lo = 0
  let hi = n - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (xs[mid] <= x) lo = mid
    else hi = mid
  }
  const x0 = xs[lo]
  const x1 = xs[lo + 1]
  const t = (x - x0) / (x1 - x0)
  return ys[lo] + t * (ys[lo + 1] - ys[lo])
}

/**
 * A frozen-CSV-backed atmosphere. Interpolates the committed climatology table
 * (MSIS / ISA) exactly the way the C++ / Python consumers do. Feed it the
 * parsed table via {@link parseAtmosphereCsv} or {@link loadAtmosphereProfile}.
 */
export class TabulatedAtmosphere implements AtmosphereModel {
  constructor(private readonly table: AtmosphereProfileTable) {
    if (table.altitudeM.length < 2) {
      throw new Error('TabulatedAtmosphere needs >= 2 rows')
    }
  }

  density(altitudeM: number): number {
    return interpClamped(this.table.altitudeM, this.table.densityKgM3, altitudeM)
  }

  soundSpeed(altitudeM: number): number {
    return interpClamped(
      this.table.altitudeM,
      this.table.speedOfSoundMs,
      altitudeM,
    )
  }

  /**
   * Air temperature (K) at the given altitude (m AMSL). Same clamp-at-bounds /
   * node-exact interpolation as {@link density}. Used by Stage 2.6 to DERIVE the
   * launch-site surface temperature from (profile, launch_altitude_m) instead of
   * a hand-typed value that could contradict the profile (Rule #37 + #74).
   */
  temperatureK(altitudeM: number): number {
    return interpClamped(this.table.altitudeM, this.table.temperatureK, altitudeM)
  }

  /** Static pressure (Pa) at the given altitude (m AMSL). Same interpolation. */
  pressurePa(altitudeM: number): number {
    return interpClamped(this.table.altitudeM, this.table.pressurePa, altitudeM)
  }

  /** Ceiling of the tabulated grid (m) — the HUD can disclose it. */
  get maxAltitudeM(): number {
    return this.table.altitudeM[this.table.altitudeM.length - 1]
  }
}

/**
 * Parse an atmosphere profile CSV (the frozen SSOT format) into a table.
 * Expects the header
 * `altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,...`.
 * Extra columns (wind) are ignored — the HUD only needs density + sound speed.
 * Throws on a header mismatch or a ragged / short table (fail-loud, Rule #13).
 */
export function parseAtmosphereCsv(text: string): AtmosphereProfileTable {
  const table = parseCsvTable(text, "atmosphere CSV")
  const header = table.header.cells.map((c) => c.trim())
  const expected = [
    'altitude_m',
    'pressure_Pa',
    'temperature_K',
    'density_kg_m3',
    'speed_of_sound_m_s',
  ]
  for (let i = 0; i < expected.length; i++) {
    if (header[i] !== expected[i]) {
      throw new Error(
        `atmosphere CSV header mismatch at column ${i}: expected ` +
          `'${expected[i]}', got '${header[i] ?? '(missing)'}'`,
      )
    }
  }
  const altitudeM: number[] = []
  const pressurePa: number[] = []
  const temperatureK: number[] = []
  const densityKgM3: number[] = []
  const speedOfSoundMs: number[] = []
  for (const record of table.rows) {
    const cells = record.cells
    if (cells.length < expected.length) {
      throw new Error(
        `atmosphere CSV row ${record.lineNumber}: too few columns`,
      )
    }
    altitudeM.push(Number(cells[0]))
    pressurePa.push(Number(cells[1]))
    temperatureK.push(Number(cells[2]))
    densityKgM3.push(Number(cells[3]))
    speedOfSoundMs.push(Number(cells[4]))
  }
  if (altitudeM.length < 2) throw new Error('atmosphere CSV: need >= 2 rows')
  // Strictly increasing altitude (interpolator precondition).
  for (let k = 1; k < altitudeM.length; k++) {
    if (!(altitudeM[k] > altitudeM[k - 1])) {
      throw new Error(
        `atmosphere CSV altitude not strictly increasing at row ${k + 2}`,
      )
    }
  }
  return { altitudeM, pressurePa, temperatureK, densityKgM3, speedOfSoundMs }
}

/**
 * Fetch + parse a committed atmosphere profile for the browser HUD.
 * Reads `/data/atmosphere_profiles/<id>/atmosphere_table.csv` (the public
 * SSOT path). Returns a {@link TabulatedAtmosphere}. Rejects on a network /
 * parse error (the caller falls back to {@link EARTH_ISA_1976}).
 */
export async function loadAtmosphereProfile(
  profileId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<TabulatedAtmosphere> {
  if (!profileId || /[\\/]/.test(profileId)) {
    throw new Error(`invalid atmosphere profile id '${profileId}'`)
  }
  const url = `/data/atmosphere_profiles/${profileId}/atmosphere_table.csv`
  const resp = await fetchImpl(url)
  if (!resp.ok) {
    throw new Error(
      `atmosphere profile '${profileId}' fetch failed: HTTP ${resp.status}`,
    )
  }
  const text = await resp.text()
  return new TabulatedAtmosphere(parseAtmosphereCsv(text))
}
