import { describe, expect, it } from "vitest";

import {
  axialPositionPercent,
  CESIUM_VEHICLE_VERTICAL_FILL,
  separateEngineeringCalloutPercents,
  staticMarginMidpointFromNoseM,
} from "@/components/preview/cesiumVehiclePreviewGeometry";

describe("Cesium vehicle preview axial overlay", () => {
  it("projects source-backed x-from-nose stations through authored length", () => {
    expect(CESIUM_VEHICLE_VERTICAL_FILL).toBe(0.78);
    expect(axialPositionPercent(0, 2)).toBeCloseTo(11, 12);
    expect(axialPositionPercent(1, 2)).toBeCloseTo(50, 12);
    expect(axialPositionPercent(2, 2)).toBeCloseTo(89, 12);
    expect(axialPositionPercent(0.5, 2)).toBeCloseTo(30.5, 12);
  });

  it("clamps finite authored stations without inventing pixel coordinates", () => {
    expect(axialPositionPercent(-0.2, 2)).toBeCloseTo(11, 12);
    expect(axialPositionPercent(2.2, 2)).toBeCloseTo(89, 12);
  });

  it("fails closed for non-finite or degenerate geometry", () => {
    expect(axialPositionPercent(Number.NaN, 2)).toBeNull();
    expect(axialPositionPercent(1, 0)).toBeNull();
    expect(axialPositionPercent(1, 2, 1.1)).toBeNull();
  });

  it("places static margin at the authored CP/CG midpoint", () => {
    expect(staticMarginMidpointFromNoseM(0.88, 0.57)).toBeCloseTo(0.725, 12);
    expect(
      staticMarginMidpointFromNoseM(Number.POSITIVE_INFINITY, 0.57),
    ).toBeNull();
  });

  it("spreads close callout cells while preserving axial order and bounds", () => {
    const result = separateEngineeringCalloutPercents(
      { cg: 52, sm: 58.5, cp: 65 },
      13,
    );
    expect(result.sm - result.cg).toBeGreaterThanOrEqual(13);
    expect(result.cp - result.sm).toBeGreaterThanOrEqual(13);
    expect(result.cg).toBeGreaterThanOrEqual(5);
    expect(result.cp).toBeLessThanOrEqual(95);
  });

  it("does not move already separated edge-near stations", () => {
    expect(
      separateEngineeringCalloutPercents(
        { cp: 11.78, sm: 49.61, cg: 87.44 },
        13,
      ),
    ).toEqual({ cp: 11.78, sm: 49.61, cg: 87.44 });
  });
});
