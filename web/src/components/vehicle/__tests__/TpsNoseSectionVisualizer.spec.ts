// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import TpsNoseSectionVisualizer from '@/components/vehicle/TpsNoseSectionVisualizer.vue'
import { useI18n } from '@/i18n/useI18n'
import type { ThermalSpec } from '@/types/vehicle'

function thermal(overrides: Partial<ThermalSpec> = {}): ThermalSpec {
  return {
    enableAblation: true,
    ablationMaterial: 'carbon-carbon',
    tpsThicknessMm: 5,
    noseRadiusM: 0.05,
    ...overrides,
  }
}

function mountSection(spec: ThermalSpec = thermal()) {
  return mount(TpsNoseSectionVisualizer, {
    props: {
      thermal: spec,
      stageName: 'Booster',
      stageNumber: 1,
      sourceKind: 'authored',
      frameDiameterM: 0.2,
    },
  })
}

describe('TpsNoseSectionVisualizer', () => {
  beforeEach(() => useI18n().setLocale('en'))

  it('renders exact authored values, stage identity, source, and a text alternative', () => {
    const wrapper = mountSection(
      thermal({
        ablationMaterial: 'pica',
        tpsThicknessMm: 12.5,
        noseRadiusM: 0.125,
      }),
    )

    expect(wrapper.get('[data-testid="tps-stage-identity"]').text()).toContain(
      'Stage 1 · Booster',
    )
    expect(wrapper.get('[data-testid="tps-material-readout"]').text()).toBe(
      'PICA',
    )
    expect(wrapper.get('[data-testid="tps-thickness-readout"]').text()).toContain(
      '12.5 mm',
    )
    expect(wrapper.get('[data-testid="tps-radius-readout"]').text()).toContain(
      '0.125 m',
    )
    expect(wrapper.get('[data-testid="tps-source-disclosure"]').text()).toContain(
      'active stage thermal draft',
    )
    expect(
      wrapper.get('[data-testid="tps-diagram-text-alternative"]').text(),
    ).toContain('12.5 millimetres')
  })

  it('reacts to material, thickness, and radius without remounting', async () => {
    const wrapper = mountSection()
    const initialShell = Number(
      wrapper.get('[data-testid="tps-nose-section"]').attributes('data-shell-thickness'),
    )
    const initialRadius = Number(
      wrapper.get('[data-testid="tps-nose-section"]').attributes('data-tip-radius'),
    )
    const initialPath = wrapper
      .get('.tps-section__layer--tps path')
      .attributes('d')

    await wrapper.setProps({
      thermal: thermal({
        ablationMaterial: 'silica-phenolic',
        tpsThicknessMm: 40,
        noseRadiusM: 0.8,
      }),
    })

    const root = wrapper.get('[data-testid="tps-nose-section"]')
    expect(root.attributes('data-material')).toBe('silica-phenolic')
    expect(Number(root.attributes('data-shell-thickness'))).toBeGreaterThan(
      initialShell,
    )
    expect(Number(root.attributes('data-tip-radius'))).toBeGreaterThan(
      initialRadius,
    )
    expect(wrapper.get('.tps-section__layer--tps path').attributes('d')).not.toBe(
      initialPath,
    )
    expect(wrapper.get('[data-testid="tps-material-readout"]').text()).toBe(
      'Silica-phenolic',
    )
    expect(wrapper.get('[data-testid="tps-thickness-readout"]').text()).toContain(
      '40.0 mm',
    )
  })

  it('shows stored values honestly when ablation is inactive', () => {
    const wrapper = mountSection(
      thermal({ enableAblation: false, ablationMaterial: 'cork' }),
    )

    expect(wrapper.get('[data-testid="tps-nose-section"]').classes()).toContain(
      'tps-section--inactive',
    )
    expect(wrapper.get('[data-testid="tps-activation-state"]').text()).toContain(
      'Ablation inactive',
    )
    expect(wrapper.get('[data-testid="tps-inactive-disclosure"]').text()).toContain(
      'stored configuration only',
    )
    expect(wrapper.get('[data-testid="tps-material-readout"]').text()).toBe('Cork')
  })

  it('supports pointer and keyboard layer inspection with a persistent selection', async () => {
    const wrapper = mountSection()
    const substrate = wrapper.get('[data-testid="tps-layer-substrate"]')

    await substrate.trigger('focus')
    expect(wrapper.get('[data-testid="tps-layer-inspector"]').text()).toContain(
      'Structural substrate',
    )
    await substrate.trigger('click')
    await substrate.trigger('blur')
    expect(substrate.attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('[data-testid="tps-layer-inspector"]').text()).toContain(
      'Structural substrate',
    )

    const interior = wrapper.get('[data-testid="tps-layer-interior"]')
    await interior.trigger('mouseenter')
    expect(wrapper.get('[data-testid="tps-layer-inspector"]').text()).toContain(
      'Interior reference',
    )
    await interior.trigger('mouseleave')
    expect(wrapper.get('[data-testid="tps-layer-inspector"]').text()).toContain(
      'Structural substrate',
    )
  })

  it('updates stage identity and inherited provenance reactively', async () => {
    const wrapper = mountSection()
    await wrapper.setProps({
      stageName: 'Sustainer',
      stageNumber: 2,
      sourceKind: 'inherited',
    })

    expect(wrapper.get('[data-testid="tps-stage-identity"]').text()).toContain(
      'Stage 2 · Sustainer',
    )
    expect(wrapper.get('[data-testid="tps-source-disclosure"]').text()).toContain(
      'inherits the rocket-level thermal draft',
    )
  })

  it('keeps the engineering plot LTR and exposes bilingual values', () => {
    useI18n().setLocale('ar')
    const wrapper = mountSection(
      thermal({ ablationMaterial: 'carbon-carbon', tpsThicknessMm: 7.5 }),
    )

    expect(wrapper.get('[data-testid="tps-section-diagram"]').attributes('dir')).toBe(
      'ltr',
    )
    expect(wrapper.get('[data-testid="tps-material-readout"]').text()).toBe(
      'كربون-كربون',
    )
    expect(wrapper.get('[data-testid="tps-thickness-readout"]').text()).toContain(
      '7.5 mm',
    )
  })
})
