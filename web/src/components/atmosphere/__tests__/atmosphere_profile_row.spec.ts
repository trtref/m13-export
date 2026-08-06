// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-PROFILE-TRUTH — the profile id is the command; its generation inputs
// are sealed catalog facts. This suite prevents F10.7/F10.7a/Ap/wind from ever
// returning as inert UI controls (Rule #16/#36/#88/#99/#103).
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import AtmosphereProfileRow from '@/components/atmosphere/AtmosphereProfileRow.vue'
import type { AtmosphereProfileId } from '@/lib/atmosphere/defaults'

let wrapper: VueWrapper | null = null

interface RowProps {
  profileId?: AtmosphereProfileId
  isExplicit?: boolean
  advancedEnabled?: boolean
  manualWindLayerCount?: number
  changeOpen?: boolean
  signed?: boolean
  readOnlyLocked?: boolean
}

function mountRow(props: RowProps = {}): VueWrapper {
  wrapper = mount(AtmosphereProfileRow, {
    props: {
      profileId: 'midlat_avg_solaravg',
      isExplicit: false,
      advancedEnabled: false,
      manualWindLayerCount: 0,
      changeOpen: false,
      signed: false,
      ...props,
    },
  })
  return wrapper
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('AtmosphereProfileRow — sealed profile truth', () => {
  it('renders the resolved profile summary without a disabled select', () => {
    const w = mountRow()
    const summary = w.find('[data-testid="atmosphere-summary"]')
    expect(summary.text()).toContain('Mid-latitude')
    expect(summary.text()).toContain('moderate solar')
    expect(summary.text().toLowerCase()).toContain('simple')
    expect(w.findAll('select')).toHaveLength(0)
  })

  it('shows the auto-derived hint only for an implicit profile', () => {
    expect(
      mountRow({ isExplicit: false })
        .find('[data-testid="atmosphere-autoderived-note"]')
        .exists(),
    ).toBe(true)
    wrapper?.unmount()
    expect(
      mountRow({ isExplicit: true })
        .find('[data-testid="atmosphere-autoderived-note"]')
        .exists(),
    ).toBe(false)
  })

  it('places exact catalog provenance beside the selected profile', () => {
    const w = mountRow()
    expect(w.find('[data-testid="atm-prov-model"]').text()).toContain(
      'NRLMSISE-00',
    )
    expect(w.find('[data-testid="atm-prov-solar"]').text()).toContain(
      'F10.7=140, Ap=15',
    )
    expect(w.find('[data-testid="atm-prov-seal"]').text()).toBe('45adbedb')
  })

  it('omits space weather for ISA', () => {
    const w = mountRow({ profileId: 'isa_standard' })
    expect(w.find('[data-testid="atm-prov-model"]').text()).toContain(
      'US Standard 1976',
    )
    expect(w.find('[data-testid="atm-prov-solar"]').exists()).toBe(false)
  })

  it('keeps Change as the one physical command', async () => {
    const closed = mountRow()
    await closed.find('[data-testid="atmosphere-change-btn"]').trigger('click')
    expect(closed.emitted('update:changeOpen')?.[0]).toEqual([true])
    closed.unmount()

    const open = mountRow({ changeOpen: true })
    expect(
      open.find('[data-testid="atmosphere-picker-list"]').attributes('role'),
    ).toBe('radiogroup')
    await open
      .find('[data-testid="atmosphere-option-tropical_avg_solaravg"]')
      .trigger('click')
    expect(open.emitted('update:profileId')?.[0]).toEqual([
      'tropical_avg_solaravg',
    ])
    expect(open.emitted('update:changeOpen')?.at(-1)).toEqual([false])
  })

  it('opens Advanced as local read-only disclosure', async () => {
    const w = mountRow({ advancedEnabled: false })
    expect(w.find('[data-testid="atmosphere-advanced-panel"]').exists()).toBe(
      false,
    )
    await w.find('[data-testid="atmosphere-advanced-toggle"]').trigger('click')
    expect(w.emitted('update:advancedEnabled')?.[0]).toEqual([true])
  })

  it('renders sealed generation inputs as outputs, never inputs or presets', () => {
    const w = mountRow({
      profileId: 'midlat_summer_solarmax',
      advancedEnabled: true,
    })
    expect(w.find('[data-testid="atmosphere-f107"]').text()).toBe('200')
    expect(w.find('[data-testid="atmosphere-f107a"]').text()).toBe('200')
    expect(w.find('[data-testid="atmosphere-ap"]').text()).toBe('15')
    expect(w.find('[data-testid="atmosphere-profile-wind-model"]').text()).toBe(
      'Simple',
    )
    expect(
      w.findAll('[data-testid="atmosphere-advanced-panel"] input'),
    ).toHaveLength(0)
    expect(w.findAll('[data-testid^="atmosphere-preset-"]')).toHaveLength(0)
    expect(w.findAll('[data-testid^="atmosphere-wind-"]')).toHaveLength(0)
    expect(
      w.find('[data-testid="atmosphere-sealed-metadata-source"]').text(),
    ).toContain('midlat_summer_solarmax')
  })

  it.each(['m397_hl2t16_legacy', 'raj_v4_bl5t1_legacy'] as const)(
    'renders %s legacy exact as N/A space weather and zero profile wind',
    (profileId) => {
      const w = mountRow({
        profileId,
        advancedEnabled: true,
      })
      expect(w.find('[data-testid="atmosphere-summary"]').text()).toContain(
        'Legacy reference',
      )
      expect(w.find('[data-testid="atmosphere-f107"]').text()).toBe('N/A')
      expect(w.find('[data-testid="atmosphere-f107a"]').text()).toBe('N/A')
      expect(w.find('[data-testid="atmosphere-ap"]').text()).toBe('N/A')
      expect(
        w.find('[data-testid="atmosphere-profile-wind-model"]').text(),
      ).toBe('None')
      expect(
        w.find('[data-testid="atmosphere-legacy-exact-warning"]').exists(),
      ).toBe(true)
    },
  )

  it('discloses manual-wind precedence and removes the profile estimate claim', () => {
    const w = mountRow({ advancedEnabled: true, manualWindLayerCount: 4 })
    expect(w.find('[data-testid="atmosphere-summary"]').text()).toContain(
      'Manual profile',
    )
    expect(w.find('[data-testid="atm-prov-wind"]').text()).toContain(
      'Manual profile (4 layers)',
    )
    expect(
      w.find('[data-testid="atmosphere-manual-wind-override"]').text(),
    ).toContain('4 manual wind layers')
    expect(
      w.find('[data-testid="atmosphere-estimate-wind-warning"]').exists(),
    ).toBe(false)
    expect(w.find('[data-testid="atm-prov-wind-estimate"]').exists()).toBe(
      false,
    )
  })

  it('keeps the simple-wind estimate caveat when no manual override exists', () => {
    const w = mountRow({ advancedEnabled: true })
    expect(
      w.find('[data-testid="atmosphere-estimate-wind-warning"]').exists(),
    ).toBe(true)
    expect(w.find('[data-testid="atm-prov-wind-estimate"]').exists()).toBe(true)
  })

  it('shows the rarefied-flow caveat only for MSIS', () => {
    expect(
      mountRow({ profileId: 'polar_avg_solaravg', advancedEnabled: true })
        .find('[data-testid="atmosphere-rarefied-warning"]')
        .exists(),
    ).toBe(true)
    wrapper?.unmount()
    expect(
      mountRow({ profileId: 'isa_standard', advancedEnabled: true })
        .find('[data-testid="atmosphere-rarefied-warning"]')
        .exists(),
    ).toBe(false)
  })

  describe('signed/read-only mode', () => {
    it('keeps the same fact and disables profile mutation', () => {
      const unsigned = mountRow()
      const text = unsigned.find('[data-testid="atmosphere-summary"]').text()
      unsigned.unmount()

      const signed = mountRow({ signed: true, changeOpen: true })
      expect(signed.find('[data-testid="atmosphere-summary"]').text()).toBe(
        text,
      )
      expect(
        (
          signed.find('[data-testid="atmosphere-change-btn"]')
            .element as HTMLButtonElement
        ).disabled,
      ).toBe(true)
      expect(
        signed.find('[data-testid="atmosphere-picker-list"]').exists(),
      ).toBe(false)
    })

    it('still permits inspecting the local Advanced disclosure', async () => {
      const w = mountRow({ signed: true, advancedEnabled: false })
      const toggle = w.find('[data-testid="atmosphere-advanced-toggle"]')
      expect((toggle.element as HTMLButtonElement).disabled).toBe(false)
      await toggle.trigger('click')
      expect(w.emitted('update:advancedEnabled')?.[0]).toEqual([true])
    })
  })
})
