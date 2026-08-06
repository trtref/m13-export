/**
 * J-AER-OVR — Vitest regression guard for the Page17 CSV upload + CA
 * multiplier wiring.
 *
 * Locks the contract that the wizard:
 *   1. ships the CSV picker with the canonical testid;
 *   2. renders both success + error feedback regions (Check / X icons);
 *   3. clamps the ca_multiplier input to the server's [0.1, 10.0]
 *      range so a stray paste of "100" doesn't bounce off Pydantic;
 *   4. calls `parseAeroCsv` synchronously on upload and stores the
 *      parsed grid in `vehicle.draft.aerodynamics.csvGrid`;
 *   5. wipes csvGrid + csvFilename on parser failure so the next
 *      simulator run never sees half-loaded state.
 *
 * @req SR-AER-OVR-001 SR-AER-OVR-002 SR-AER-CAM-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE17 = resolve(__dirname, '..', 'Page17Aerodynamics.vue')

function readPage(): string {
  return readFileSync(PAGE17, 'utf-8')
}

describe('J-AER-OVR — Page17Aerodynamics CSV upload + CA multiplier', () => {
  it('imports the CSV parser utility', () => {
    const src = readPage()
    expect(src).toMatch(/from\s+['"]@\/utils\/aeroCsvParser['"]/)
    expect(src).toContain('parseAeroCsv')
    expect(src).toContain('AeroCsvParseError')
  })

  it('ships the CSV picker section with canonical testids', () => {
    const src = readPage()
    expect(src).toContain('data-testid="aero-csv-section"')
    expect(src).toContain('data-testid="aero-csv-input"')
    expect(src).toContain('data-testid="aero-csv-pick"')
  })

  it('renders the success badge only when csvGrid is populated', () => {
    const src = readPage()
    expect(src).toContain('data-testid="aero-csv-success"')
    // The v-if guard must reference `csvGrid` (not just `csvFilename`)
    // — the grid being parsed is the meaningful state.
    expect(src).toMatch(/v-if="aero\.csvGrid && !csvParseError"/)
  })

  it('renders an error region when the parser rejects the file', () => {
    const src = readPage()
    expect(src).toContain('data-testid="aero-csv-error"')
    expect(src).toContain('csvParseError')
  })

  it('wipes csvGrid + csvFilename on parser failure (no half-loaded state)', () => {
    const src = readPage()
    // The catch block must clear BOTH fields so the next simulator
    // run cannot accidentally consume a half-loaded grid.
    expect(src).toMatch(
      /patch\(\s*\{\s*preset:\s*['"]custom-csv['"]\s*,\s*csvFilename:\s*null\s*,\s*csvGrid:\s*null\s*\}\s*\)/,
    )
  })

  it('ships the CA multiplier input with the canonical testid', () => {
    const src = readPage()
    expect(src).toContain('data-testid="aero-ca-multiplier"')
    expect(src).toContain('data-testid="aero-advanced-section"')
  })

  it('clamps the CA multiplier input to the server [0.1, 10.0] range', () => {
    const src = readPage()
    // HTML attribute guards.
    expect(src).toMatch(/min="0\.1"/)
    expect(src).toMatch(/max="10\.0"/)
    // JS clamp in the @input handler — defends against pasted values.
    expect(src).toMatch(/Math\.min\(\s*10\.0/)
    expect(src).toMatch(/Math\.max\(\s*0\.1/)
  })

  it('writes ca multiplier into the vehicle store via `caMultiplier`', () => {
    const src = readPage()
    expect(src).toMatch(/patch\(\s*\{\s*caMultiplier:/)
  })

  it('sources defaults aligned with the server RunRequest contract', () => {
    // J-VEHICLE-BASELINE-PARITY (2026-05-30) — the aero defaults moved
    // into the shared `buildDefaultAerodynamics` factory (vehicle.ts) so
    // the page bootstrap, `vehicleDraftFromSpec`, and `useBaseline` seed
    // the SAME spec (Rule #23 / #34 / #36). csvGrid defaults to null,
    // caMultiplier to 1.0 (Pydantic defaults). Assert on the factory.
    const src = readPage()
    expect(src).toContain('buildDefaultAerodynamics(')
    const types = readFileSync(
      resolve(__dirname, '..', '..', '..', 'types', 'vehicle.ts'),
      'utf-8',
    )
    expect(types).toContain('export function buildDefaultAerodynamics(')
    expect(types).toMatch(/csvGrid:\s*null/)
    expect(types).toMatch(/caMultiplier:\s*1\.0/)
  })

  it('documents the SRs in the source for traceability', () => {
    const src = readPage()
    expect(src).toMatch(/SR-AER-OVR-001/)
  })
})
