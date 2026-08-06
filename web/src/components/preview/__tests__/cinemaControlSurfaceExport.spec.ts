import * as THREE from "three";
import { describe, expect, it } from "vitest";

import { controlSurfaceNodeName } from "@/composers/buildRocket";
import {
  clonePreviewCinematicRocketForCesiumGltf,
  measurePreviewCinematicControlSurfaceGeometry,
  measurePreviewCinematicRocketReferenceGeometry,
} from "../usePreviewCinematicVehicleScene";

describe("Cinema control-surface GLB hierarchy", () => {
  it("preserves named hinge nodes in the Cesium export clone", () => {
    const source = new THREE.Group();
    source.add(
      new THREE.Mesh(
        new THREE.BoxGeometry(0.3, 2, 0.3),
        new THREE.MeshStandardMaterial(),
      ),
    );
    const hinge = new THREE.Group();
    hinge.name = controlSurfaceNodeName(0);
    hinge.position.set(0.2, -0.7, 0);
    hinge.add(
      new THREE.Mesh(
        new THREE.BoxGeometry(0.2, 0.4, 0.02),
        new THREE.MeshStandardMaterial(),
      ),
    );
    source.add(hinge);

    const reference = measurePreviewCinematicRocketReferenceGeometry({
      group: source,
    });
    const exported = clonePreviewCinematicRocketForCesiumGltf(
      { group: source },
      reference,
    );

    expect(exported.getObjectByName(controlSurfaceNodeName(0))).toBeDefined();
    expect(source.getObjectByName(controlSurfaceNodeName(0))).toBe(hinge);

    const geometry = measurePreviewCinematicControlSurfaceGeometry(
      { group: source, controlSurfaces: [hinge] },
      reference,
    );
    expect(geometry?.stationFromReferenceM).toBeCloseTo(-0.7);
    expect(geometry?.inspectionSpanM).toBeGreaterThanOrEqual(0.4);
  });
});
