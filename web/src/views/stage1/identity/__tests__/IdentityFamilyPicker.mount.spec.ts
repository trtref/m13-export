// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed } from 'vue'

import IdentityFamilyPicker from '@/views/stage1/identity/IdentityFamilyPicker.vue'
import { useI18n } from '@/i18n/useI18n'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { GROUP_META, type VehicleFamily } from '@/types/vehicle'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  useI18n().setLocale('en')
  try {
    localStorage.clear()
  } catch {
    // jsdom noop
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('IdentityFamilyPicker broad class behavior', () => {
  it('clicking Tactical writes the broad tactical default', async () => {
    wrapper = mount(IdentityFamilyPicker)

    await wrapper.find('[data-testid="family-group-tactical"]').trigger('click')
    await flush(wrapper)

    expect(useVehicleStore().draft.family).toBe(GROUP_META.tactical.defaultFamily)
  })

  it('clicking Tactical again preserves an existing tactical catalog family', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ family: 'air_to_air_short_range' as VehicleFamily })
    wrapper = mount(IdentityFamilyPicker)

    await wrapper.find('[data-testid="family-group-tactical"]').trigger('click')
    await flush(wrapper)

    expect(vehicle.draft.family).toBe('air_to_air_short_range')
  })

  it('clicking a different broad class writes that class default', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ family: 'air_to_air_short_range' as VehicleFamily })
    wrapper = mount(IdentityFamilyPicker)

    await wrapper.find('[data-testid="family-group-cruise"]').trigger('click')
    await flush(wrapper)

    expect(vehicle.draft.family).toBe(GROUP_META.cruise.defaultFamily)
  })

  it('renders no detailed canonical-family dropdown', async () => {
    wrapper = mount(IdentityFamilyPicker)
    await flush(wrapper)

    expect(wrapper.find('[data-testid="family-canonical-select"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="family-refinement-panel"]').exists()).toBe(false)
  })

  it('signed mode disables all four broad class buttons', async () => {
    wrapper = mount(IdentityFamilyPicker, {
      global: {
        provide: {
          wizardSigned: computed(() => true),
        },
      },
    })
    await flush(wrapper)

    for (const group of ['tactical', 'interceptor', 'cruise', 'glide'] as const) {
      expect(
        wrapper.find(`[data-testid="family-group-${group}"]`).attributes('disabled'),
      ).toBeDefined()
    }
  })
})
