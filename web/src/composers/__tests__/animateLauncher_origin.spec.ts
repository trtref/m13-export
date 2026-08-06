import { describe, expect, it } from 'vitest'
import { Group, Vector3 } from 'three'

import {
  animateLauncher,
  resetLauncherAnimation,
} from '@/composers/animateLauncher'
import type { BuiltLauncher } from '@/composers/buildLauncher'

function builtWithRocket(origin: Vector3): { built: BuiltLauncher; rocket: Group } {
  const group = new Group()
  const rocket = new Group()
  rocket.userData.kind = 'rocket'
  rocket.userData.animation_origin = origin.clone()
  rocket.position.set(99, 99, 99)
  group.add(rocket)

  return {
    built: {
      group,
      metadata: {
        archetype: 'rail',
        total_height_m: 10,
        footprint_radius_m: 1,
        rocket_attachment_point: new Vector3(0, 0, 0),
        rocket_axis: new Vector3(0, 1, 0),
        rocket_anchor: 'tail',
      },
    },
    rocket,
  }
}

describe('animateLauncher rocket animation origin', () => {
  it('reset restores the anchored rocket origin instead of raw attachment point', () => {
    const { built, rocket } = builtWithRocket(new Vector3(0, 3, 0))

    resetLauncherAnimation(built)

    expect(rocket.position.y).toBeCloseTo(3, 9)
  })

  it('linear traversal starts from the anchored rocket origin', () => {
    const { built, rocket } = builtWithRocket(new Vector3(0, 3, 0))

    animateLauncher(built, {
      phase: 'releasing',
      alpha: 1,
      globalAlpha: 1,
    })

    expect(rocket.position.y).toBeCloseTo(13, 9)
  })
})
