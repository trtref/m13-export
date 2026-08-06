import * as THREE from "three";
import { describe, expect, it } from "vitest";

import {
  buildRocket,
  controlSurfaceNodeName,
  disposeRocket,
} from "../buildRocket";
import type { FinSet, RocketSpec } from "@/types/rocket";

function fins(positionFromTailM: number): FinSet {
  return {
    count: 4,
    root_chord_m: 0.28,
    tip_chord_m: 0.12,
    span_m: 0.2,
    sweep_deg: 22,
    thickness_m: 0.008,
    position_from_tail_m: positionFromTailM,
    roll_phase_rad: Math.PI / 4,
  };
}

function spec(finLocation: RocketSpec["fin_location"]): RocketSpec {
  return {
    id: `control-${finLocation}`,
    name: `control-${finLocation}`,
    mass_dry_kg: 35,
    propellant_mass_kg: 12,
    cg_dry_body_m: [1.1, 0, 0],
    cg_propellant_body_m: [1.3, 0, 0],
    inertia_dry_kgm2: [1, 8, 8],
    inertia_full_kgm2: [1.2, 10, 10],
    ref_diameter_m: 0.18,
    ref_length_m: 2.4,
    ref_area_m2: Math.PI * 0.09 ** 2,
    nozzle_exit_area_m2: 0.003,
    wall_thickness_m: 0.002,
    config_type: "X",
    fin_location: finLocation,
    num_stages: 1,
    nose: { type: "ogive", length_m: 0.4, base_radius_m: 0.09 },
    body: { length_m: 2, radius_m: 0.09 },
    tailFins: finLocation === "canard" ? null : fins(0.3),
    canardFins: finLocation === "tail" ? null : fins(1.55),
    midBodyFins: fins(1),
    motor: {
      case_length_m: 0.8,
      case_radius_m: 0.087,
      exit_radius_m: 0.045,
      throat_radius_m: 0.02,
      length_m: 0.12,
    },
  };
}

function worldPosition(node: THREE.Object3D): THREE.Vector3 {
  node.updateMatrixWorld(true);
  return node.getWorldPosition(new THREE.Vector3());
}

describe("buildRocket control-surface hinge contract", () => {
  it.each(["tail", "canard", "both"] as const)(
    "exposes the active %s fin set in telemetry channel order",
    (finLocation) => {
      const built = buildRocket(spec(finLocation));
      expect(built.controlSurfaces).toHaveLength(4);
      expect(built.controlSurfaces.map((node) => node.name)).toEqual(
        Array.from({ length: 4 }, (_, index) => controlSurfaceNodeName(index)),
      );
      expect(
        built.controlSurfaces.map(
          (node) => node.userData.controlSurfaceIndex as number,
        ),
      ).toEqual([0, 1, 2, 3]);
      disposeRocket(built.group);
    },
  );

  it("keeps a both configuration tail-dominant like the C++ aero contract", () => {
    const built = buildRocket(spec("both"));
    const firstHinge = built.controlSurfaces[0];
    const hingePosition = worldPosition(firstHinge);
    const expectedTailY = -2.4 / 2 + 0.3;
    expect(hingePosition.y).toBeCloseTo(expectedTailY);

    let namedControlNodes = 0;
    built.group.traverse((node) => {
      if (node.name.startsWith("control-surface-")) namedControlNodes += 1;
    });
    expect(namedControlNodes).toBe(4);
    disposeRocket(built.group);
  });

  it("rotates a fin about its translated root hinge without moving the hinge", () => {
    const built = buildRocket(spec("tail"));
    const hinge = built.controlSurfaces[0];
    const before = worldPosition(hinge);
    hinge.rotation.x = 0.2;
    const after = worldPosition(hinge);
    expect(after.toArray()).toEqual(before.toArray());
    expect(hinge.rotation.x).toBeCloseTo(0.2);
    disposeRocket(built.group);
  });

  it("outlines every solid fin so overlapping surfaces remain distinguishable", () => {
    const built = buildRocket(spec("canard"));
    let outlines = 0;
    built.group.traverse((node) => {
      if (node.userData.finOutline === true) outlines += 1;
    });

    // Four canards + four fixed mid-body fins in this fixture.
    expect(outlines).toBe(8);
    disposeRocket(built.group);
  });
});
