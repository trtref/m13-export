/**
 * J-AER-OVR — NASA-1135 style aerodynamic coefficient CSV parser.
 *
 * Closes the Page 1.7 vaporware where the wizard's "Custom CSV" picker
 * stashed only the filename. This module turns the uploaded CSV's text
 * content into a rectangular `AeroOverrideRequest` that the simulator
 * consumes verbatim through the C++ `BoundedGridInterpolator`.
 *
 * Accepted CSV layout (matches
 * `web/public/data/rocket_models/Qabthah1/aero_coeffs.csv`):
 *
 *     # any number of comment lines starting with '#' are skipped
 *     Mach,alpha_deg,CA,CN,CM
 *     0.5,0,0.30,0.00,0.00
 *     0.5,5,0.31,0.30,-0.20
 *     ...
 *
 * Validation rules:
 *
 *   * Header row must contain the columns above (case-insensitive match,
 *     order-tolerant). Server-side catalog CSVs historically use
 *     `Mach, alpha_deg, Cd, Cn, Cm` (lowercase second letter); both
 *     spellings are accepted to unblock cross-environment uploads.
 *     This closes ROCKET_DATA_SSOT_PLAN Bug #4.
 *   * Every (Mach, alpha) pair must appear exactly once — the result is
 *     a strict rectangular grid `[len(mach)][len(alpha)]` with
 *     row-major (Mach-major) flattening.
 *   * Both axes must be strictly ascending and have ≥ 2 unique points.
 *   * No NaN / Infinity values anywhere.
 *
 * Any rule violation surfaces as a `AeroCsvParseError` with the offending
 * line number so the wizard can render a precise inline error.
 *
 * @req SR-AER-OVR-001 SR-AER-OVR-002
 */
import type { AeroOverrideRequest } from '@/api/sim'
import { CsvTableFormatError, parseCsvTable } from '@/lib/csvTable'

// ──────────────────────────────────────────────────────────────────────────────
// Header alias table — maps every accepted spelling to a canonical key.
//
// Bug #4 fix: the server presets loader (py_glue/m13_py/server/presets.py)
// writes catalog CSVs with `Cd, Cn, Cm`, while the original wizard parser
// only accepted `CA, CN, CM`. A user uploading a CSV exported from either
// environment would silently get rejected. Accepting both spellings here
// keeps the round-trip server ↔ browser symmetric.
// ──────────────────────────────────────────────────────────────────────────────

type CanonicalAeroColumn = 'mach' | 'alpha_deg' | 'ca' | 'cn' | 'cm'

const HEADER_ALIASES: Readonly<Record<CanonicalAeroColumn, readonly string[]>> = {
  mach: ['mach'],
  alpha_deg: ['alpha_deg', 'alpha', 'aoa_deg'],
  ca: ['ca', 'cd'],
  cn: ['cn'],
  cm: ['cm'],
}

/**
 * Normalise a raw CSV header cell into its canonical key, or `null` when
 * unrecognised. Matching is whitespace + case insensitive.
 */
function normalizeHeader(name: string): CanonicalAeroColumn | null {
  const cleaned = name.trim().toLowerCase()
  for (const canonical of Object.keys(HEADER_ALIASES) as CanonicalAeroColumn[]) {
    if (HEADER_ALIASES[canonical].includes(cleaned)) return canonical
  }
  return null
}

/** Distinguishable error type for the CSV parser — wizard renders inline. */
export class AeroCsvParseError extends Error {
  constructor(
    message: string,
    public readonly lineNumber?: number,
  ) {
    super(message)
    this.name = 'AeroCsvParseError'
  }
}

/**
 * Parse a CSV string into an `AeroOverrideRequest`.
 *
 * @param csvText  raw text content of the uploaded file
 * @param filename  echoed verbatim into `source_filename`; never used
 *                  for parsing decisions
 * @throws {AeroCsvParseError} on any layout / value violation
 */
export function parseAeroCsv(
  csvText: string,
  filename: string | null = null,
): AeroOverrideRequest {
  let table
  try {
    table = parseCsvTable(csvText, filename ?? 'aerodynamics CSV')
  } catch (error) {
    if (error instanceof CsvTableFormatError) {
      throw new AeroCsvParseError(error.message, error.lineNumber)
    }
    throw error
  }

  const rawHeaderCols = table.header.cells.map((c) => c.trim())
  // Each entry is either the canonical key (when the cell was recognised) or
  // `null` (when it wasn't). Keeping the index alignment lets us recover the
  // column number for value lookup below.
  const normalized = rawHeaderCols.map(normalizeHeader)
  const expected: CanonicalAeroColumn[] = ['mach', 'alpha_deg', 'ca', 'cn', 'cm']
  const missing = expected.filter((name) => !normalized.includes(name))
  if (missing.length > 0) {
    throw new AeroCsvParseError(
      `CSV header missing required columns: ${missing.join(', ')}. ` +
        `Found: ${rawHeaderCols.join(', ')}.`,
      table.header.lineNumber,
    )
  }
  const colIdx = {
    mach: normalized.indexOf('mach'),
    alpha: normalized.indexOf('alpha_deg'),
    ca: normalized.indexOf('ca'),
    cn: normalized.indexOf('cn'),
    cm: normalized.indexOf('cm'),
  }

  // ---- Row scan — collect (mach, alpha) → {ca, cn, cm} ----
  type Cell = { ca: number; cn: number; cm: number }
  const cells = new Map<string, Cell>() // key = `${mach}|${alpha}`
  const machSet = new Set<number>()
  const alphaSet = new Set<number>()

  for (const record of table.rows) {
    const parts = record.cells.map((p) => p.trim())
    if (parts.length < 5) {
      throw new AeroCsvParseError(
        `Row ${record.lineNumber}: expected 5 columns, got ${parts.length}.`,
        record.lineNumber,
      )
    }
    const mach = Number(parts[colIdx.mach])
    const alpha = Number(parts[colIdx.alpha])
    const ca = Number(parts[colIdx.ca])
    const cn = Number(parts[colIdx.cn])
    const cm = Number(parts[colIdx.cm])
    for (const [name, value] of [
      ['Mach', mach], ['alpha_deg', alpha],
      ['CA', ca], ['CN', cn], ['CM', cm],
    ] as const) {
      if (!Number.isFinite(value)) {
        throw new AeroCsvParseError(
          `Row ${record.lineNumber}: ${name} value is not a finite number.`,
          record.lineNumber,
        )
      }
    }

    const key = `${mach}|${alpha}`
    if (cells.has(key)) {
      throw new AeroCsvParseError(
        `Row ${record.lineNumber}: duplicate (Mach=${mach}, alpha=${alpha}) entry.`,
        record.lineNumber,
      )
    }
    cells.set(key, { ca, cn, cm })
    machSet.add(mach)
    alphaSet.add(alpha)
  }

  if (cells.size === 0) {
    throw new AeroCsvParseError('CSV has no data rows.')
  }

  // ---- Axis ordering + monotonicity ----
  const mach_axis = [...machSet].sort((a, b) => a - b)
  const alpha_axis_deg = [...alphaSet].sort((a, b) => a - b)
  if (mach_axis.length < 2) {
    throw new AeroCsvParseError(
      `Need ≥ 2 unique Mach points, got ${mach_axis.length}.`,
    )
  }
  if (alpha_axis_deg.length < 2) {
    throw new AeroCsvParseError(
      `Need ≥ 2 unique alpha points, got ${alpha_axis_deg.length}.`,
    )
  }
  if (mach_axis.length > 64 || alpha_axis_deg.length > 64) {
    throw new AeroCsvParseError(
      `Axes capped at 64 points each (server schema limit). ` +
        `Got ${mach_axis.length} Mach × ${alpha_axis_deg.length} alpha.`,
    )
  }

  // ---- Rectangular check + grid build ----
  const expectedCells = mach_axis.length * alpha_axis_deg.length
  if (cells.size !== expectedCells) {
    throw new AeroCsvParseError(
      `Grid is not rectangular: ${cells.size} (Mach, alpha) cells supplied ` +
        `but ${mach_axis.length} × ${alpha_axis_deg.length} = ${expectedCells} ` +
        `are required.`,
    )
  }

  const ca: number[][] = []
  const cn: number[][] = []
  const cm: number[][] = []
  for (const m of mach_axis) {
    const caRow: number[] = []
    const cnRow: number[] = []
    const cmRow: number[] = []
    for (const a of alpha_axis_deg) {
      const cell = cells.get(`${m}|${a}`)
      if (!cell) {
        // Should be unreachable after the rectangular check, but
        // the explicit guard turns "impossible" into a typed error
        // rather than an unhandled exception.
        throw new AeroCsvParseError(
          `Missing cell at Mach=${m}, alpha=${a} after rectangular check.`,
        )
      }
      caRow.push(cell.ca)
      cnRow.push(cell.cn)
      cmRow.push(cell.cm)
    }
    ca.push(caRow)
    cn.push(cnRow)
    cm.push(cmRow)
  }

  return {
    mach_axis,
    alpha_axis_deg,
    ca,
    cn,
    cm,
    source_filename: filename,
  }
}
