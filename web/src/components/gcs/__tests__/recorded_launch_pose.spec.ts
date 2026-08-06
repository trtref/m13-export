// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import RecordedLaunchPose from '@/components/gcs/RecordedLaunchPose.vue'
import type { RecordedLaunchPose as Pose } from '@/api/gcs'
import { useI18n } from '@/i18n/useI18n'

afterEach(() => useI18n().setLocale('en'))

const pose: Pose = {
  available: true,
  reason: null,
  flight_id: 'flight-recorded-127',
  sample_index: 7,
  sample_time_s: 0.125,
  heading_deg: 127,
  pitch_deg: 34,
  roll_deg: -12,
  speed_m_s: 186,
  release_vector_ned_m_s: { north_m_s: -92.4, east_m_s: 137.8, down_m_s: -84.1 },
  release_vector_reason: null,
  provenance: 'hardware',
  derivation: 'recorded NED components',
}

describe('RecordedLaunchPose', () => {
  it('renders non-default recorded truth and drives the visual transforms', () => {
    const wrapper = mount(RecordedLaunchPose, {
      props: {
        pose,
        expected: { preset: 'nominal', launch_heading_deg: 10, launch_pitch_deg: 80 },
      },
    })
    expect(wrapper.text()).toContain('127.0°')
    expect(wrapper.text()).toContain('+34.0°')
    expect(wrapper.text()).toContain('-12.0°')
    expect(wrapper.text()).toContain('186.0 m/s')
    expect(wrapper.text()).toContain('-92.4 m/s')
    expect(wrapper.text()).toContain('+137.8 m/s')
    expect(wrapper.html()).toContain('rotate(127 90 90)')
    expect(wrapper.text()).toContain('+117.0°')
    expect(wrapper.text()).not.toContain('10.0°')
  })

  it('does not draw a vector from scalar speed when NED was not recorded', () => {
    const wrapper = mount(RecordedLaunchPose, {
      props: {
        pose: {
          ...pose,
          release_vector_ned_m_s: null,
          release_vector_reason: 'recorded frame has scalar speed but no explicit NED velocity components',
        },
        expected: { preset: 'nominal' },
      },
    })
    expect(wrapper.text()).toContain('NED release vector unavailable')
    expect(wrapper.text()).toContain('no explicit NED velocity components')
    expect(wrapper.find('line[marker-end]').exists()).toBe(false)
  })

  it('shows a calm explicit unavailable state instead of zeroes', () => {
    const wrapper = mount(RecordedLaunchPose, {
      props: {
        pose: { ...pose, available: false, reason: 'no complete frame' },
        expected: { preset: 'nominal' },
      },
    })
    expect(wrapper.text()).toContain('Recorded release state unavailable')
    expect(wrapper.text()).toContain('no complete frame')
    expect(wrapper.text()).not.toContain('0.0 m/s')
  })

  it('isolates signed values and keeps canonical N/E/D order in Arabic RTL', () => {
    useI18n().setLocale('ar')
    const wrapper = mount(RecordedLaunchPose, {
      props: { pose, expected: { preset: 'nominal', launch_heading_deg: 10, launch_pitch_deg: 80 } },
    })
    const isolatedValues = wrapper.findAll('[dir="ltr"]')
    expect(isolatedValues.some((node) => node.text() === '-12.0°')).toBe(true)
    expect(isolatedValues.some((node) => node.text() === '+137.8 m/s')).toBe(true)
    const vectorRows = wrapper.findAll('.space-y-2 > [dir="ltr"]')
    expect(vectorRows.map((row) => row.find('span').text())).toEqual(['N', 'E', 'D'])
    expect(wrapper.get('[data-testid="launch-pose-provenance"]').classes()).toContain('text-success')
  })
})
