/**
 * Unit tests for `aeroCsvParser` — J-AER-OVR CSV upload pipeline.
 *
 * These tests lock the contract that:
 *   1. A well-formed Qabthah1-style CSV round-trips into a strict
 *      rectangular `AeroOverrideRequest`.
 *   2. Every layout / value violation surfaces as `AeroCsvParseError`
 *      with a useful line-number — the wizard depends on this for
 *      inline error rendering.
 *   3. The parser rejects pathological inputs (NaN, duplicates,
 *      non-rectangular grids, descending axes) BEFORE the data ever
 *      reaches the server's Pydantic validator.
 *
 * @req SR-AER-OVR-001 SR-AER-OVR-002
 */
import { describe, expect, it } from 'vitest'

import { AeroCsvParseError, parseAeroCsv } from '../aeroCsvParser'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const VALID_CSV = `# comments are ignored
# columns may be in any order
Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
2.0,0,0.40,0.00,0.00
2.0,5,0.41,0.30,-0.20
`

// ---------------------------------------------------------------------------
// 1. Happy path
// ---------------------------------------------------------------------------
describe('parseAeroCsv — happy path', () => {
  it('parses a valid 3×2 grid into a rectangular AeroOverrideRequest', () => {
    const result = parseAeroCsv(VALID_CSV, 'user_grid.csv')
    expect(result.mach_axis).toEqual([0.5, 1.0, 2.0])
    expect(result.alpha_axis_deg).toEqual([0, 5])

    // ca shape = [3 Mach][2 alpha], Mach-major
    expect(result.ca).toEqual([
      [0.30, 0.31],
      [0.50, 0.51],
      [0.40, 0.41],
    ])
    expect(result.cn).toEqual([
      [0.00, 0.30],
      [0.00, 0.35],
      [0.00, 0.30],
    ])
    expect(result.cm).toEqual([
      [0.00, -0.20],
      [0.00, -0.25],
      [0.00, -0.20],
    ])
    expect(result.source_filename).toBe('user_grid.csv')
  })

  it('tolerates header column order being shuffled', () => {
    const shuffled = `CN,CA,Mach,CM,alpha_deg
0.0,0.30,0.5,0.00,0
0.30,0.31,0.5,-0.20,5
0.0,0.50,1.0,0.00,0
0.35,0.51,1.0,-0.25,5
`
    const result = parseAeroCsv(shuffled, null)
    expect(result.mach_axis).toEqual([0.5, 1.0])
    expect(result.alpha_axis_deg).toEqual([0, 5])
    expect(result.ca[0][0]).toBe(0.30)
    expect(result.cn[1][1]).toBe(0.35)
  })

  it('handles uppercase / lowercase / mixed-case headers', () => {
    const mixed = `MACH,Alpha_Deg,ca,Cn,CM
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
`
    const result = parseAeroCsv(mixed)
    expect(result.mach_axis.length).toBe(2)
    expect(result.alpha_axis_deg.length).toBe(2)
  })

  // ROCKET_DATA_SSOT Bug #4: server-side presets loader emits `Cd, Cn, Cm`
  // (lowercase second letter); previously the browser-side parser rejected
  // those uploads outright. Both spellings must now round-trip cleanly so a
  // user can re-upload a CSV exported from either environment.
  it('accepts the server-side Cd/Cn/Cm spelling as an alias for CA/CN/CM', () => {
    const serverStyle = `Mach,alpha_deg,Cd,Cn,Cm
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
`
    const result = parseAeroCsv(serverStyle, 'server_export.csv')
    expect(result.mach_axis).toEqual([0.5, 1.0])
    expect(result.alpha_axis_deg).toEqual([0, 5])
    // Cd → CA: value flows through unchanged into the rectangular grid.
    expect(result.ca[0][0]).toBe(0.30)
    expect(result.ca[1][1]).toBe(0.51)
    expect(result.cn[1][1]).toBe(0.35)
  })

  it('accepts mixed Cd/CN/Cm spellings in the same header', () => {
    const mixed = `Mach,AoA_deg,Cd,CN,cm
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
`
    const result = parseAeroCsv(mixed)
    expect(result.mach_axis).toEqual([0.5, 1.0])
    expect(result.alpha_axis_deg).toEqual([0, 5])
  })

  it('records null source_filename when omitted', () => {
    const result = parseAeroCsv(VALID_CSV)
    expect(result.source_filename).toBeNull()
  })

  it('produces axes that are strictly ascending (server contract)', () => {
    const reverseRowOrder = `Mach,alpha_deg,CA,CN,CM
2.0,5,0.41,0.30,-0.20
2.0,0,0.40,0.00,0.00
1.0,5,0.51,0.35,-0.25
1.0,0,0.50,0.00,0.00
0.5,5,0.31,0.30,-0.20
0.5,0,0.30,0.00,0.00
`
    const result = parseAeroCsv(reverseRowOrder)
    // Parser sorts axes; row order in the source is irrelevant.
    expect(result.mach_axis).toEqual([0.5, 1.0, 2.0])
    expect(result.alpha_axis_deg).toEqual([0, 5])
  })
})

// ---------------------------------------------------------------------------
// 2. Header validation
// ---------------------------------------------------------------------------
describe('parseAeroCsv — header validation', () => {
  it('rejects CSV missing the CN column', () => {
    const missingCn = `Mach,alpha_deg,CA,CM
0.5,0,0.30,0.00
0.5,5,0.31,-0.20
1.0,0,0.50,0.00
1.0,5,0.51,-0.25
`
    expect(() => parseAeroCsv(missingCn)).toThrow(AeroCsvParseError)
    try {
      parseAeroCsv(missingCn)
    } catch (e) {
      expect((e as AeroCsvParseError).message).toMatch(/missing.*cn/i)
    }
  })

  it('rejects an empty CSV', () => {
    // Empty string ⇒ no header row found ⇒ the "no header" branch
    // surfaces the rejection (both messages express the same defect).
    expect(() => parseAeroCsv('')).toThrow(/empty|no header/i)
  })

  it('rejects a CSV with only comment lines', () => {
    expect(() =>
      parseAeroCsv('# only comments\n# no header\n'),
    ).toThrow(/no header/i)
  })
})

// ---------------------------------------------------------------------------
// 3. Data row validation
// ---------------------------------------------------------------------------
describe('parseAeroCsv — data row validation', () => {
  it('rejects rows with NaN values', () => {
    const nanRow = `Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,5,NaN,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
`
    expect(() => parseAeroCsv(nanRow)).toThrow(/not a finite/i)
  })

  it('rejects rows with too few columns', () => {
    const short = `Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,5,0.31
1.0,0,0.50,0.00,0.00
`
    expect(() => parseAeroCsv(short)).toThrow(/expected 5 columns/i)
  })

  it('rejects duplicate (Mach, alpha) entries', () => {
    const dupe = `Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,0,0.32,0.05,-0.05
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
`
    expect(() => parseAeroCsv(dupe)).toThrow(/duplicate/i)
  })

  it('rejects single-row grids (need ≥ 2 unique Mach points)', () => {
    const oneMach = `Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
`
    expect(() => parseAeroCsv(oneMach)).toThrow(/≥ 2 unique Mach/i)
  })

  it('rejects grids exceeding the 64-point axis cap', () => {
    const rows: string[] = ['Mach,alpha_deg,CA,CN,CM']
    for (let i = 0; i < 65; i++) {
      const m = (0.1 + i * 0.05).toFixed(3)
      rows.push(`${m},0,0.30,0.00,0.00`)
      rows.push(`${m},5,0.31,0.30,-0.20`)
    }
    expect(() => parseAeroCsv(rows.join('\n'))).toThrow(/capped at 64/i)
  })

  it('rejects non-rectangular grids', () => {
    const notRect = `Mach,alpha_deg,CA,CN,CM
0.5,0,0.30,0.00,0.00
0.5,5,0.31,0.30,-0.20
1.0,0,0.50,0.00,0.00
1.0,5,0.51,0.35,-0.25
2.0,0,0.40,0.00,0.00
`
    // Mach=2.0 has only the alpha=0 row → missing (2.0, 5) cell
    expect(() => parseAeroCsv(notRect)).toThrow(/not rectangular/i)
  })
})
