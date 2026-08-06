import { describe, expect, it } from "vitest";

import {
  buildConstraintMeter,
  buildMissionConstraintMapOverlay,
} from "@/lib/missionConstraintPreview";

describe("mission constraint preview", () => {
  it.each([0, -1, Number.NaN, Number.POSITIVE_INFINITY])(
    "treats limit %s as disabled",
    (limit) => {
      expect(buildConstraintMeter(12, limit).state).toBe("disabled");
    },
  );

  it.each([undefined, null, Number.NaN, Number.POSITIVE_INFINITY])(
    "shows no estimate for absent/non-finite observed value %s",
    (observed) => {
      expect(buildConstraintMeter(observed, 10).state).toBe("no-estimate");
    },
  );

  it("classifies within, near, and exceeded deterministically", () => {
    expect(buildConstraintMeter(8.4, 12).state).toBe("within-limit");
    expect(buildConstraintMeter(8.5, 10).state).toBe("near-limit");
    const exceeded = buildConstraintMeter(52.3, 48);
    expect(exceeded.state).toBe("exceeded");
    expect(exceeded.exceededBy).toBeCloseTo(4.3);
    expect(exceeded.exceededPercent).toBeCloseTo(8.9583, 3);
  });

  it("maps authored units and uses target range only as disabled-range corridor extent", () => {
    expect(
      buildMissionConstraintMapOverlay(
        {
          geofence: {
            max_range_km: 45,
            max_altitude_m: 25_000,
            lateral_bound_km: 3.5,
          },
          noFlyZonesEnabled: true,
        },
        -15,
        20_000,
      ),
    ).toEqual({
      maxRangeM: 45_000,
      maxAltitudeM: 25_000,
      lateralBoundM: 3_500,
      headingDeg: 345,
      corridorLengthM: 45_000,
      noFlyZonesEnabled: true,
    });

    expect(
      buildMissionConstraintMapOverlay(
        { geofence: { max_range_km: 0, lateral_bound_km: 2 } },
        undefined,
        12_000,
      ).corridorLengthM,
    ).toBe(12_000);
  });
});
