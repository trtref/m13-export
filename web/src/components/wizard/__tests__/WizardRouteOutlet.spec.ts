import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const SRC_ROOT = resolve(__dirname, '../../..')
const OUTLET = resolve(__dirname, '../WizardRouteOutlet.vue')

const WIZARD_LAYOUTS = [
  'views/stage1/VehicleWizardLayout.vue',
  'views/stage2/MissionWizardLayout.vue',
  'views/stage4/SimWizardLayout.vue',
  'views/stage5/VerifyWizardLayout.vue',
  'views/stage6/HardwareWizardLayout.vue',
  'views/stage7/ValidateWizardLayout.vue',
  'views/stage8/BurnWizardLayout.vue',
] as const

function read(path: string): string {
  return readFileSync(path, 'utf-8')
}

describe('WizardRouteOutlet — blank child-route regression guard', () => {
  it('mounts incoming wizard pages immediately and keys them by route fullPath', () => {
    const src = read(OUTLET)

    expect(src).toContain('<router-view v-slot="{ Component, route }">')
    expect(src).toContain(':key="route.fullPath"')
    expect(src).not.toMatch(/<transition[^>]*\bmode=/)
  })

  it('is the only wizard child-route outlet used by routed wizard layouts', () => {
    for (const rel of WIZARD_LAYOUTS) {
      const src = read(resolve(SRC_ROOT, rel))
      expect(src, rel).toContain('WizardRouteOutlet')
      expect(src, rel).toContain('<WizardRouteOutlet />')
      expect(src, rel).not.toContain('<router-view v-slot="{ Component')
      expect(src, rel).not.toMatch(/<transition[^>]*\bmode=/)
    }
  })
})
