/**
 * Source-shape guard for Page 1.0 broad class picker.
 *
 * The component must expose only the four high-level display-group cards.
 * The detailed canonical-family refinement UI is intentionally absent.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'IdentityFamilyPicker.vue')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

describe('IdentityFamilyPicker broad class surface', () => {
  it('uses the canonical display-group metadata without importing the refinement list', () => {
    const src = readView()
    expect(src).toContain('DISPLAY_GROUPS')
    expect(src).toContain('GROUP_META')
    expect(src).toContain('FAMILY_META')
    expect(src).not.toContain('FAMILIES_BY_GROUP')
  })

  it('renders the four editable group cards without comparison decoration', () => {
    const src = readView()
    expect(src).toContain('data-testid="family-section"')
    expect(src).toContain(':data-testid="`family-group-${g.id}`"')
    expect(src).toContain(':data-testid="`family-group-${g.id}-icon`"')
    expect(src).not.toContain('ModifiedBadge')
    expect(src).not.toContain('field-path="family"')
  })

  it('does not render the removed detailed canonical-family controls', () => {
    const src = readView()
    expect(src).not.toContain('family-canonical-select')
    expect(src).not.toContain('family-refinement-panel')
    expect(src).not.toContain('family-canonical-caption')
    expect(src).not.toMatch(/function setFamily/)
  })

  it('clicking the already-selected broad group is a no-op', () => {
    const src = readView()
    expect(src).toMatch(/const currentFamily = vehicle\.draft\.family as VehicleFamily \| null/)
    expect(src).toMatch(
      /FAMILY_META\[currentFamily\]\.displayGroup === group\) return/,
    )
  })

  it('clicking a different group writes that group default family', () => {
    const src = readView()
    expect(src).toMatch(/const groupDefault = GROUP_META\[group\]\.defaultFamily/)
    expect(src).toMatch(/vehicle\.update\(\{\s*family: groupDefault\s*\}\)/)
  })

  it('preserves signed-mode read-only behavior', () => {
    const src = readView()
    expect(src).toMatch(/inject<Ref<boolean>>\(\s*'wizardSigned'/)
    expect(src).toMatch(/function setGroup[^]*if \(isSigned\.value\) return/)
    expect(src).toMatch(/:disabled="isSigned"/)
  })
})
