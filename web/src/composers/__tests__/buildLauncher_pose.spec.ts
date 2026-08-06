// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-LAUNCH-PREVIEW-ATTITUDE — Rule #41 closure for the launcher
// preview ↔ Stage 2.3 form attitude.
//
// Verifies the universal pose pipeline added in `buildLauncher.ts`:
//
//   * `pose_elevation_deg` rotates the entire tube group around the X
//     axis so its +Y-authored bore follows the requested elevation.
//   * `pose_azimuth_deg` converts mission heading (clockwise from north)
//     into the scene basis (north=+X, east=+Z) for tube / rail / TEL.
//   * `free_body` ignores both pose fields: it is an inertial release
//     marker, not a physical mount.
//   * Vertical-only archetypes (canister_vls / silo / tower) IGNORE
//     both pose fields (group rotation stays identity).
//   * The legacy `rail` / `tel` archetypes don't read pose_* — they
//     have their own per-archetype elevation fields consumed inside
//     buildRail / buildTel; the rail wire (`LaunchPlatformPreviewRail`)
//     routes the form value into those legacy fields directly.
//   * Default pose (elevation=90, azimuth=0) leaves the launcher at
//     the canonical vertical pose — bit-equal to pre-fix builds.
//
// Pose convention (matches the wire layer):
//   * elevation_deg = "° above horizontal"
//   * elevation = 90  → group.rotation.x = 0      (vertical, +Y up)
//   * elevation = 0   → group.rotation.x = +π/2   (horizontal, tipped
//                                                   forward, muzzle +Z)
//
// @req Rule #41 Rule #59 Rule #16
import * as THREE from 'three'
import { describe, expect, it } from 'vitest'
import { buildLauncher, type LauncherConfig } from '@/composers/buildLauncher'
import type { LauncherArchetype } from '@/types/rocket'

const POSE_TILTABLE: readonly LauncherArchetype[] = [
  'tube',
  'soft_tube',
]
const VERTICAL_ONLY: readonly LauncherArchetype[] = [
  'canister_vls',
  'silo',
  'tower',
]
const LEGACY_ELEVATION: readonly LauncherArchetype[] = ['rail', 'tel']
const LEGACY_YAW: readonly LauncherArchetype[] = ['rail', 'tel']

const EPS = 1e-9

function expectedSceneAxis(
  elevationDeg: number,
  headingDeg: number,
): THREE.Vector3 {
  const elevation = THREE.MathUtils.degToRad(elevationDeg)
  const heading = THREE.MathUtils.degToRad(headingDeg)
  return new THREE.Vector3(
    Math.cos(elevation) * Math.cos(heading),
    Math.sin(elevation),
    Math.cos(elevation) * Math.sin(heading),
  ).normalize()
}

function launcherWorldAxis(
  archetype: LauncherArchetype,
  config: LauncherConfig,
): THREE.Vector3 {
  const built = buildLauncher(archetype, config)
  built.group.updateWorldMatrix(true, true)
  return built.metadata.rocket_axis
    .clone()
    .transformDirection(built.group.matrixWorld)
    .normalize()
}

describe('buildLauncher — universal pose (Rule #41 closure)', () => {
  it.each(POSE_TILTABLE)(
    'archetype="%s": default config leaves group rotation at identity (vertical pose)',
    (archetype) => {
      const built = buildLauncher(archetype)
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
      expect(built.group.rotation.y).toBeCloseTo(0, 9)
      expect(built.group.rotation.z).toBeCloseTo(0, 9)
    },
  )

  it.each(POSE_TILTABLE)(
    'archetype="%s": pose_elevation_deg=90 (canonical vertical) → rotation.x = 0',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_elevation_deg: 90 })
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
    },
  )

  it.each(POSE_TILTABLE)(
    'archetype="%s": pose_elevation_deg=0 (horizontal) → rotation.x = +π/2',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_elevation_deg: 0 })
      expect(built.group.rotation.x).toBeCloseTo(Math.PI / 2, 9)
    },
  )

  it.each(POSE_TILTABLE)(
    'archetype="%s": pose_elevation_deg=50 tilts 40° from vertical toward +Z',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_elevation_deg: 50 })
      expect(built.group.rotation.x).toBeCloseTo((40 * Math.PI) / 180, 9)
    },
  )

  it.each(POSE_TILTABLE)(
    'archetype="%s": heading 45° becomes scene yaw 45°',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_azimuth_deg: 45 })
      expect(built.group.rotation.y).toBeCloseTo(Math.PI / 4, 9)
      // Elevation defaults to 90 → rotation.x stays at 0.
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
    },
  )

  it.each(POSE_TILTABLE)(
    'archetype="%s": combined elevation + azimuth applies both rotations',
    (archetype) => {
      const built = buildLauncher(archetype, {
        pose_elevation_deg: 60, // 30° tilt forward (= form attitude 30)
        pose_azimuth_deg: 90, // due east
      })
      expect(built.group.rotation.x).toBeCloseTo((30 * Math.PI) / 180, 9)
      expect(built.group.rotation.y).toBeCloseTo(0, 9)
      expect(built.group.rotation.z).toBeCloseTo(0, 9)
    },
  )

  it.each([
    ['tube', 12, 90],
    ['soft_tube', 37, 0],
    ['rail', 28, 180],
    ['tel', 72, 270],
  ] as const)(
    '%s release axis matches the NED→scene ballistic direction at elevation=%s heading=%s',
    (archetype, elevationDeg, headingDeg) => {
      const config: LauncherConfig =
        archetype === 'rail'
          ? {
              rail_elevation_deg: elevationDeg,
              pose_azimuth_deg: headingDeg,
            }
          : archetype === 'tel'
            ? {
                target_erection_angle_deg: elevationDeg,
                pose_azimuth_deg: headingDeg,
              }
            : {
                pose_elevation_deg: elevationDeg,
                pose_azimuth_deg: headingDeg,
              }
      const actual = launcherWorldAxis(archetype, config)
      const expected = expectedSceneAxis(elevationDeg, headingDeg)
      expect(actual.distanceTo(expected)).toBeLessThan(1e-9)
    },
  )

  it.each(VERTICAL_ONLY)(
    'archetype="%s": IGNORES pose_elevation_deg (vertical by physical design)',
    (archetype) => {
      const built = buildLauncher(archetype, {
        pose_elevation_deg: 0, // would tip horizontal IF it were tiltable
        pose_azimuth_deg: 90,
      })
      // VLS / silo / tower stay at identity rotation regardless of pose.
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
      expect(built.group.rotation.y).toBeCloseTo(0, 9)
      expect(built.group.rotation.z).toBeCloseTo(0, 9)
    },
  )

  it.each(LEGACY_ELEVATION)(
    'archetype="%s": legacy archetype ignores pose_elevation_deg (uses its own field)',
    (archetype) => {
      // The wire layer routes form attitude into rail_elevation_deg
      // (for rail) or target_erection_angle_deg (for tel); the outer
      // group rotation is not touched. Builders apply per-mesh
      // rotation internally (e.g. buildRail rotates the beam, not
      // the group root).
      const built = buildLauncher(archetype, {
        pose_elevation_deg: 0, // should be ignored
      })
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
      expect(built.group.rotation.y).toBeCloseTo(0, 9)
      expect(built.group.rotation.z).toBeCloseTo(0, 9)
    },
  )

  it.each(LEGACY_YAW)(
    'archetype="%s": due-east heading uses its authored scene-forward pose',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_azimuth_deg: 90 })
      expect(built.group.rotation.x).toBeCloseTo(0, 9)
      expect(built.group.rotation.y).toBeCloseTo(
        archetype === 'tel' ? Math.PI : 0,
        9,
      )
      expect(built.group.rotation.z).toBeCloseTo(0, 9)
    },
  )

  it('free_body ignores pose fields so its 6-DOF glyph stays at the release origin', () => {
    const built = buildLauncher('free_body', {
      pose_elevation_deg: 5,
      pose_azimuth_deg: 90,
    })
    expect(built.group.rotation.x).toBeCloseTo(0, 9)
    expect(built.group.rotation.y).toBeCloseTo(0, 9)
    expect(built.group.rotation.z).toBeCloseTo(0, 9)
  })

  it.each(['aircraft_pylon', 'aircraft_rail'] as const)(
    '%s ignores generic launch elevation but consumes carrier pitch + heading',
    (archetype) => {
      const built = buildLauncher(archetype, {
        pose_elevation_deg: 90,
        pose_azimuth_deg: 270,
        carrier_pitch_deg: 7,
        carrier_heading_deg: 35,
      })
      expect(built.group.rotation.x).toBeCloseTo((-7 * Math.PI) / 180, 9)
      expect(built.group.rotation.y).toBeCloseTo((35 * Math.PI) / 180, 9)

      const genericOnly = buildLauncher(archetype, {
        pose_elevation_deg: 1,
        pose_azimuth_deg: 180,
      })
      expect(genericOnly.group.rotation.x).toBeCloseTo(0, 9)
      expect(genericOnly.group.rotation.y).toBeCloseTo(0, 9)
    },
  )

  it('backward compat: empty config produces bit-equal launcher across all archetypes', () => {
    // Verifies the post-J-LAUNCH-PREVIEW-ATTITUDE change is a pure
    // additive — every archetype with no pose fields builds exactly
    // like before (group rotation = identity, no surprise tilts).
    const archetypes: readonly LauncherArchetype[] = [
      'free_body',
      'rail',
      'tube',
      'soft_tube',
      'canister_vls',
      'silo',
      'tel',
      'tower',
      'aircraft_pylon',
      'aircraft_rail',
    ]
    for (const archetype of archetypes) {
      const built = buildLauncher(archetype, {} as LauncherConfig)
      expect(Math.abs(built.group.rotation.x)).toBeLessThan(EPS)
      expect(Math.abs(built.group.rotation.y)).toBeLessThan(EPS)
      expect(Math.abs(built.group.rotation.z)).toBeLessThan(EPS)
    }
  })

  it('free_body draws a small 6-DOF origin glyph instead of a platform', () => {
    const built = buildLauncher('free_body', {} as LauncherConfig)
    expect(built.group.children.length).toBeGreaterThan(0)
    expect(built.metadata.footprint_radius_m).toBeLessThanOrEqual(0.4)
    built.group.updateWorldMatrix(true, true)
    const bbox = new THREE.Box3().setFromObject(built.group)
    expect(bbox.min.y).toBeGreaterThanOrEqual(0)
  })

  it.each(['tube', 'soft_tube'] as const)(
    '%s tilted preview does not carry ground/apron geometry below y=0',
    (archetype) => {
      const built = buildLauncher(archetype, { pose_elevation_deg: 45 })
      built.group.updateWorldMatrix(true, true)
      const bbox = new THREE.Box3().setFromObject(built.group)
      expect(bbox.min.y).toBeGreaterThanOrEqual(-1e-6)
    },
  )
})

describe('buildLauncher rail — mechanically connected procedural assembly', () => {
  function part(root: THREE.Group, name: string): THREE.Object3D {
    const found = root.getObjectByName(name)
    expect(found, `missing critical rail part: ${name}`).toBeTruthy()
    return found!
  }

  function connection(
    object: THREE.Object3D,
    key: 'connectionStart' | 'connectionEnd',
  ): THREE.Vector3 {
    const value = object.userData[key] as [number, number, number] | undefined
    expect(value, `${object.name}.${key} must be stamped`).toBeTruthy()
    return new THREE.Vector3().fromArray(value!)
  }

  it('names every critical load-path, fixture, control and cable part', () => {
    const { group } = buildLauncher('rail', {
      rail_length_m: 1.6,
      rail_elevation_deg: 8,
    })
    for (const name of [
      'rail:beam',
      'rail:central-cradle',
      'rail:elevation-pivot-shaft',
      'rail:leg:front-left',
      'rail:leg:front-right',
      'rail:leg:rear',
      'rail:foot:front-left',
      'rail:foot:front-right',
      'rail:foot:rear',
      'rail:elevation-screw',
      'rail:junction-bracket',
      'rail:junction-box',
      'rail:junction-cable',
      'rail:mount-shoe:0',
      'rail:mount-clamp:0:left',
      'rail:mount-clamp:0:right',
      'rail:field-pad',
    ]) {
      part(group, name)
    }
    expect(group.getObjectByName('rail:tip-off-arc')).toBeUndefined()
    expect(group.getObjectByName('rail:friction-pad:0')).toBeUndefined()
  })

  it('joins every tripod leg exactly from its foot top to its pivot collar', () => {
    const { group } = buildLauncher('rail')
    group.updateWorldMatrix(true, true)
    for (const id of ['front-left', 'front-right', 'rear']) {
      const foot = part(group, `rail:foot:${id}`)
      const leg = part(group, `rail:leg:${id}`)
      const collar = part(group, `rail:leg-joint:${id}`)
      const footBounds = new THREE.Box3().setFromObject(foot)
      const legStart = connection(leg, 'connectionStart')
      const legEnd = connection(leg, 'connectionEnd')
      const collarCenter = new THREE.Vector3().fromArray(
        collar.userData.jointCenter as [number, number, number],
      )

      expect(footBounds.min.y).toBeCloseTo(0.03, 6)
      expect(legStart.y).toBeCloseTo(footBounds.max.y, 6)
      expect(legStart.x).toBeCloseTo(foot.position.x, 9)
      expect(legStart.z).toBeCloseTo(foot.position.z, 9)
      expect(legEnd.distanceTo(collarCenter)).toBeLessThan(1e-9)
    }
  })

  it('keeps the saddle, shoes, bracketed box and cable physically joined', () => {
    const { group } = buildLauncher('rail', {
      rail_friction_coefficient: 0.73,
      tip_off_time_constant_s: 0.18,
    })
    group.updateWorldMatrix(true, true)
    const beamBounds = new THREE.Box3()
      .setFromObject(part(group, 'rail:beam'))
      .expandByScalar(1e-5)
    expect(
      beamBounds.intersectsBox(
        new THREE.Box3().setFromObject(part(group, 'rail:central-cradle')),
      ),
    ).toBe(true)
    for (const index of [0, 1, 2]) {
      expect(
        beamBounds.intersectsBox(
          new THREE.Box3().setFromObject(
            part(group, `rail:mount-shoe:${index}`),
          ),
        ),
      ).toBe(true)
    }

    const bracket = part(group, 'rail:junction-bracket')
    const boxBounds = new THREE.Box3()
      .setFromObject(part(group, 'rail:junction-box'))
      .expandByScalar(1e-5)
    expect(boxBounds.containsPoint(connection(bracket, 'connectionEnd'))).toBe(
      true,
    )

    const cable = part(group, 'rail:junction-cable')
    expect(boxBounds.containsPoint(connection(cable, 'connectionStart'))).toBe(
      true,
    )
    expect(
      connection(cable, 'connectionEnd').distanceTo(
        connection(part(group, 'rail:elevation-screw'), 'connectionStart'),
      ),
    ).toBeLessThan(1e-9)
  })
})

describe('buildLauncher TEL — professional 8x8 mechanical assembly', () => {
  function part(root: THREE.Group, name: string): THREE.Object3D {
    const found = root.getObjectByName(name)
    expect(found, `missing critical TEL part: ${name}`).toBeTruthy()
    return found!
  }

  function endpoint(
    object: THREE.Object3D,
    key: 'connectionStart' | 'connectionEnd',
  ): THREE.Vector3 {
    const value = object.userData[key] as [number, number, number] | undefined
    expect(value, `${object.name}.${key} must be stamped`).toBeTruthy()
    return new THREE.Vector3().fromArray(value!)
  }

  it('builds four named axles with paired contacting tires, rims and hubs', () => {
    const { group } = buildLauncher('tel')
    group.updateWorldMatrix(true, true)
    for (let axle = 0; axle < 4; axle++) {
      part(group, `tel:axle:${axle}`)
      for (const side of ['left', 'right']) {
        const tire = part(group, `tel:tire:${axle}:${side}`)
        const bounds = new THREE.Box3().setFromObject(tire)
        expect(bounds.min.y).toBeCloseTo(0, 6)
        part(group, `tel:rim:${axle}:${side}`)
        part(group, `tel:hub:${axle}:${side}`)
        part(group, `tel:leaf-spring:${axle}:${side}`)
        for (let tread = 0; tread < 12; tread++) {
          part(group, `tel:tread:${axle}:${side}:${tread}`)
        }
      }
    }
  })

  it('connects every deployed outrigger from chassis to a grounded pad', () => {
    const { group } = buildLauncher('tel')
    group.updateWorldMatrix(true, true)
    for (const id of [
      'front-left',
      'front-right',
      'rear-left',
      'rear-right',
    ]) {
      const beam = part(group, `tel:outrigger-beam:${id}`)
      const jack = part(group, `tel:outrigger-jack:${id}`)
      const pad = part(group, `tel:outrigger-pad:${id}`)
      const padBounds = new THREE.Box3().setFromObject(pad)
      expect(padBounds.min.y).toBeCloseTo(0, 6)
      expect(endpoint(beam, 'connectionEnd').distanceTo(endpoint(jack, 'connectionStart')))
        .toBeLessThan(1e-9)
      expect(endpoint(jack, 'connectionEnd').y).toBeCloseTo(padBounds.max.y, 6)
      expect(endpoint(jack, 'connectionEnd').x).toBeCloseTo(pad.position.x, 9)
      expect(endpoint(jack, 'connectionEnd').z).toBeCloseTo(pad.position.z, 9)
    }
  })

  it('joins the hinge, cradle, canister and paired hydraulic endpoints', () => {
    const { group } = buildLauncher('tel', {
      target_erection_angle_deg: 72,
      erector_length_m: 7.4,
      bore_diameter_m: 0.92,
    })
    group.updateWorldMatrix(true, true)
    part(group, 'tel:erector-hinge')
    const canisterBounds = new THREE.Box3().setFromObject(
      part(group, 'tel:launch-canister'),
    )
    for (const side of ['left', 'right']) {
      const cradleBounds = new THREE.Box3().setFromObject(
        part(group, `tel:erector-cradle:${side}`),
      )
      expect(canisterBounds.intersectsBox(cradleBounds)).toBe(true)

      const cylinder = part(group, `tel:hydraulic-cylinder:${side}`)
      const rod = part(group, `tel:hydraulic-rod:${side}`)
      const topJoint = part(group, `tel:hydraulic-top-joint:${side}`)
      expect(endpoint(cylinder, 'connectionEnd').distanceTo(endpoint(rod, 'connectionStart')))
        .toBeLessThan(1e-9)
      const jointCenter = new THREE.Vector3().fromArray(
        topJoint.userData.jointCenter as [number, number, number],
      )
      expect(endpoint(rod, 'connectionEnd').distanceTo(jointCenter)).toBeLessThan(1e-9)
    }
    for (let band = 0; band < 5; band++) {
      expect(
        canisterBounds.intersectsBox(
          new THREE.Box3().setFromObject(part(group, `tel:canister-band:${band}`)),
        ),
      ).toBe(true)
    }
  })

  it('contains the full operator-readable cab and service equipment', () => {
    const { group } = buildLauncher('tel')
    for (const name of [
      'tel:cab-lower',
      'tel:cab-upper',
      'tel:windshield:left',
      'tel:windshield:right',
      'tel:cab-door:left',
      'tel:cab-door:right',
      'tel:mirror-arm:left',
      'tel:mirror-arm:right',
      'tel:front-grille',
      'tel:headlight:left',
      'tel:headlight:right',
      'tel:equipment-deck',
      'tel:toolbox:left:0',
      'tel:toolbox:right:1',
      'tel:exhaust-stack',
    ]) {
      part(group, name)
    }
  })
})

describe('buildLauncher tower — connected infrastructure', () => {
  it('has a foundation, four legs, exact X bracing and open service levels', () => {
    const { group } = buildLauncher('tower', {
      tower_height_m: 70,
      tower_width_m: 12,
    })
    expect(group.getObjectByName('tower:foundation')).toBeTruthy()
    for (const x of ['west', 'east']) {
      for (const z of ['south', 'north']) {
        expect(group.getObjectByName(`tower:leg:${x}:${z}`)).toBeTruthy()
      }
    }
    for (let bay = 0; bay <= 5; bay++) {
      const brace = group.getObjectByName(`tower:x-brace:z1:bay${bay}:rise`)
      expect(brace).toBeTruthy()
      expect(brace?.userData.connectionStart).toHaveLength(3)
      expect(brace?.userData.connectionEnd).toHaveLength(3)
    }
    expect(group.getObjectByName('tower:catwalk:1:z1')).toBeTruthy()
    expect(group.getObjectByName('tower:catwalk:1:x1')).toBeTruthy()
    expect(group.getObjectByName('tower:service-shaft')).toBeTruthy()
    expect(group.getObjectByName('tower:stair-stringer:0')).toBeTruthy()
  })

  it('connects service arms and hoses and contains no fake engine bells', () => {
    const { group } = buildLauncher('tower')
    for (let index = 0; index < 3; index++) {
      const arm = group.getObjectByName(`tower:service-arm:${index}`)
      const qd = group.getObjectByName(`tower:quick-disconnect:${index}`)
      const hose = group.getObjectByName(`tower:service-hose:${index}`)
      expect(arm).toBeTruthy()
      expect(qd).toBeTruthy()
      expect(hose?.userData.connectionStart).toHaveLength(3)
      expect(hose?.userData.connectionEnd).toHaveLength(3)
    }
    expect(group.getObjectByName('tower:launch-mount-ring')).toBeTruthy()
    expect(group.children.some((child) => child.name.includes('engine-bell'))).toBe(false)
  })
})

describe('buildLauncher aircraft stations — engineering close-up hardware', () => {
  function required(root: THREE.Group, name: string): THREE.Object3D {
    const found = root.getObjectByName(name)
    expect(found, `missing aircraft-station part: ${name}`).toBeTruthy()
    return found!
  }

  it('pylon exposes the local wing bay, load lugs, sway braces and umbilical', () => {
    const { group } = buildLauncher('aircraft_pylon', {
      carrier_length_m: 18,
      carrier_wingspan_m: 12,
      pylon_drop_m: 0.55,
    })
    for (const name of [
      'aircraft-pylon:wing-skin',
      'aircraft-pylon:wing-root-fairing',
      'aircraft-pylon:front-spar',
      'aircraft-pylon:rear-spar',
      'aircraft-pylon:adapter-plate',
      'aircraft-pylon:keel',
      'aircraft-pylon:mount-lug:0',
      'aircraft-pylon:mount-lug:1',
      'aircraft-pylon:sway-brace:-1',
      'aircraft-pylon:sway-brace:1',
      'aircraft-pylon:release-hook:0',
      'aircraft-pylon:release-hook:1',
      'aircraft-pylon:release-interface',
      'aircraft-pylon:umbilical-box',
      'aircraft-pylon:umbilical-lead',
    ]) {
      required(group, name)
    }
    expect(
      required(group, 'aircraft-pylon:sway-brace:-1').userData.connectionStart,
    ).toHaveLength(3)
    expect(
      required(group, 'aircraft-pylon:umbilical-lead').userData.connectionEnd,
    ).toHaveLength(3)
    for (const name of [
      'aircraft-pylon:fuselage',
      'aircraft-pylon:nose',
      'aircraft-pylon:canopy',
      'aircraft-pylon:horizontal-stabilizer',
      'aircraft-pylon:vertical-tail',
      'aircraft-pylon:intake:-1',
      'aircraft-pylon:exhaust',
    ]) required(group, name)
    expect(
      required(group, 'aircraft-pylon:representative-carrier-aircraft')
        .userData.representation,
    ).toBe('representative-carrier-aircraft')
    const fuselageBounds = new THREE.Box3().setFromObject(
      required(group, 'aircraft-pylon:fuselage'),
    )
    const noseBounds = new THREE.Box3().setFromObject(
      required(group, 'aircraft-pylon:nose'),
    )
    const tailBounds = new THREE.Box3().setFromObject(
      required(group, 'aircraft-pylon:tail-body'),
    )
    expect(noseBounds.min.z - fuselageBounds.max.z).toBeLessThan(1e-5)
    expect(fuselageBounds.min.z - tailBounds.max.z).toBeLessThan(1e-5)
    const carrierSkin = required(group, 'aircraft-pylon:fuselage') as THREE.Mesh
    const carrierNose = required(group, 'aircraft-pylon:nose') as THREE.Mesh
    const carrierWing = required(group, 'aircraft-pylon:wing-skin') as THREE.Mesh
    const wingRoot = required(group, 'aircraft-pylon:wing-root-fairing') as THREE.Mesh
    expect(carrierNose.material).toBe(carrierSkin.material)
    expect(carrierWing.material).toBe(carrierSkin.material)
    expect(wingRoot.material).toBe(carrierSkin.material)
    expect(new THREE.Box3().setFromObject(wingRoot).intersectsBox(fuselageBounds)).toBe(true)
    expect(
      new THREE.Box3()
        .setFromObject(wingRoot)
        .intersectsBox(new THREE.Box3().setFromObject(carrierWing)),
    ).toBe(true)
    const brightAdapter = required(group, 'aircraft-pylon:adapter-plate') as THREE.Mesh
    const releaseCue = required(group, 'aircraft-pylon:release-hook:0') as THREE.Mesh
    const releaseInterface = required(group, 'aircraft-pylon:release-interface') as THREE.Mesh
    const keel = required(group, 'aircraft-pylon:keel') as THREE.Mesh
    const keelSize = new THREE.Vector3()
    new THREE.Box3().setFromObject(keel).getSize(keelSize)
    expect(brightAdapter.material).not.toBe(carrierSkin.material)
    expect(releaseCue.material).not.toBe(brightAdapter.material)
    expect(releaseInterface.material).toBe(releaseCue.material)
    expect(releaseInterface.position.y).toBeLessThan(keel.position.y)
    expect(keelSize.x).toBeGreaterThanOrEqual(0.33)
    expect(keelSize.z).toBeGreaterThanOrEqual(1.07)
  })

  it('LAU rail exposes its extrusion, channels, hooks, stop and connected lead', () => {
    const { group, metadata } = buildLauncher('aircraft_rail', {
      carrier_length_m: 15,
      carrier_wingspan_m: 10,
      rail_length_m: 1.8,
      rail_offset_m: 3.6,
    })
    for (const name of [
      'aircraft-rail:wing-skin',
      'aircraft-rail:wing-root-fairing',
      'aircraft-rail:front-spar',
      'aircraft-rail:rear-spar',
      'aircraft-rail:mount-lug:0',
      'aircraft-rail:mount-lug:1',
      'aircraft-rail:wing-pin:0',
      'aircraft-rail:wing-pin:1',
      'aircraft-rail:lau-body',
      'aircraft-rail:release-interface',
      'aircraft-rail:channel:-1',
      'aircraft-rail:channel:1',
      'aircraft-rail:aft-hook',
      'aircraft-rail:forward-hook',
      'aircraft-rail:aft-stop',
      'aircraft-rail:umbilical-connector',
      'aircraft-rail:umbilical-lead',
    ]) {
      required(group, name)
    }
    expect(
      required(group, 'aircraft-rail:mount-lug:0').userData.connectionEnd,
    ).toHaveLength(3)
    expect(
      required(group, 'aircraft-rail:umbilical-lead').userData.connectionStart,
    ).toHaveLength(3)
    expect(metadata.rocket_attachment_point.x).toBeCloseTo(3.6, 9)
    for (const name of [
      'aircraft-rail:fuselage',
      'aircraft-rail:nose',
      'aircraft-rail:canopy',
      'aircraft-rail:horizontal-stabilizer',
      'aircraft-rail:vertical-tail',
      'aircraft-rail:intake:1',
      'aircraft-rail:exhaust',
    ]) required(group, name)
    const carrierSkin = required(group, 'aircraft-rail:fuselage') as THREE.Mesh
    const brightRail = required(group, 'aircraft-rail:lau-body') as THREE.Mesh
    const releaseCue = required(group, 'aircraft-rail:aft-hook') as THREE.Mesh
    const releaseInterface = required(group, 'aircraft-rail:release-interface') as THREE.Mesh
    expect(
      (required(group, 'aircraft-rail:nose') as THREE.Mesh).material,
    ).toBe(carrierSkin.material)
    expect(
      (required(group, 'aircraft-rail:wing-root-fairing') as THREE.Mesh).material,
    ).toBe(carrierSkin.material)
    expect(brightRail.material).not.toBe(carrierSkin.material)
    expect(releaseCue.material).not.toBe(brightRail.material)
    expect(releaseInterface.material).toBe(releaseCue.material)
    expect(releaseInterface.position.y).toBeLessThan(brightRail.position.y)
  })
})

describe('buildLauncher buried installations — surface identity', () => {
  it('renders VLS as a low 2×4 deck while excluding buried cells from framing', () => {
    const { group, metadata } = buildLauncher('canister_vls', {
      canister_length_m: 6.8,
      canister_inner_diameter_m: 0.64,
      cells_per_row: 2,
      rows: 4,
    })
    expect(group.getObjectByName('vls:deck-module')).toBeTruthy()
    expect(group.getObjectByName('vls:concrete-apron')).toBeTruthy()
    expect(group.getObjectByName('vls:active-cell-well')).toBeTruthy()
    expect(group.getObjectByName('vls:exhaust-plenum')).toBeTruthy()
    expect(group.getObjectByName('vls:service-panel:-1')).toBeTruthy()
    expect(group.getObjectByName('vls:service-panel:1')).toBeTruthy()
    for (let i = 0; i < 2; i++) {
      for (let j = 0; j < 4; j++) {
        expect(group.getObjectByName(`vls:cell-rim:${i}:${j}`)).toBeTruthy()
        expect(
          group.getObjectByName(`vls:embedded-canister:${i}:${j}`)?.userData
            .cameraBoundsExclude,
        ).toBe(true)
      }
    }
    expect(metadata.total_height_m).toBeCloseTo(7.22, 6)
    expect(metadata.rocket_attachment_point.y).toBeLessThan(0)
  })

  it('renders silo as an apron, open bore, doors on rails, vents and lights', () => {
    const { group } = buildLauncher('silo', {
      silo_depth_m: 20,
      silo_inner_diameter_m: 3.5,
      apron_radius_m: 6,
    })
    expect(group.getObjectByName('silo:concrete-apron')).toBeTruthy()
    expect(group.getObjectByName('silo:bore-collar')).toBeTruthy()
    expect(group.getObjectByName('silo:open-bore')).toBeTruthy()
    expect(group.getObjectByName('silo:blast-door:-1')).toBeTruthy()
    expect(group.getObjectByName('silo:blast-door:1')).toBeTruthy()
    expect(group.getObjectByName('silo:door-rail:-1')).toBeTruthy()
    expect(group.getObjectByName('silo:door-rail:1')).toBeTruthy()
    expect(group.getObjectByName('silo:vent-stack:-1')).toBeTruthy()
    expect(group.getObjectByName('silo:vent-stack:1')).toBeTruthy()
    expect(group.getObjectByName('silo:light-mast:0')).toBeTruthy()
    expect(
      group.getObjectByName('silo:embedded-bore')?.userData.cameraBoundsExclude,
    ).toBe(true)
  })
})
