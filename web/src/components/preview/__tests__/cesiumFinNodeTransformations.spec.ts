import * as Cesium from "cesium";
import { describe, expect, it } from "vitest";

import { controlSurfaceNodeName } from "@/composers/buildRocket";
import { createCesiumFinNodeTransformations } from "../cesiumFinNodeTransformations";

function expectedXRotation(angleRad: number): Cesium.Quaternion {
  return Cesium.Quaternion.fromAxisAngle(
    Cesium.Cartesian3.UNIT_X,
    angleRad,
    new Cesium.Quaternion(),
  );
}

describe("createCesiumFinNodeTransformations", () => {
  it("maps the four logged radian channels to stable glTF hinge names", () => {
    const values = [0.1, -0.2, 0.3, -0.4];
    const bag = createCesiumFinNodeTransformations(Cesium, () => values);
    const resolved = bag.getValue(new Cesium.JulianDate()) as Record<
      string,
      Cesium.TranslationRotationScale
    >;

    for (let index = 0; index < values.length; index += 1) {
      expect(
        Cesium.Quaternion.equalsEpsilon(
          resolved[controlSurfaceNodeName(index)].rotation,
          expectedXRotation(values[index]),
          1e-12,
        ),
      ).toBe(true);
    }
  });

  it("reads the current replay vector on every render evaluation", () => {
    let values: readonly number[] = [0, 0, 0, 0];
    const bag = createCesiumFinNodeTransformations(Cesium, () => values);
    const time = new Cesium.JulianDate();
    const first = bag.getValue(time) as Record<
      string,
      Cesium.TranslationRotationScale
    >;
    expect(first[controlSurfaceNodeName(0)].rotation.x).toBe(0);

    values = [0.5, 0, 0, 0];
    const second = bag.getValue(time) as Record<
      string,
      Cesium.TranslationRotationScale
    >;
    expect(
      Cesium.Quaternion.equalsEpsilon(
        second[controlSurfaceNodeName(0)].rotation,
        expectedXRotation(0.5),
        1e-12,
      ),
    ).toBe(true);
  });
});
