import { describe, expect, it } from "vitest";

import {
  CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO,
  cinemaLocalSolarNoonOffsetS,
} from "../cinematicDaylight";

describe("cinematic daylight clock", () => {
  it("uses a fixed equinox anchor rather than wall-clock time", () => {
    expect(CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO).toBe(
      "2026-03-20T12:00:00Z",
    );
    expect(cinemaLocalSolarNoonOffsetS(0)).toBe(-0);
  });

  it("places east and west launch sites at their local solar noon", () => {
    expect(cinemaLocalSolarNoonOffsetS(45)).toBe(-3 * 60 * 60);
    expect(cinemaLocalSolarNoonOffsetS(-75)).toBe(5 * 60 * 60);
  });

  it.each([Number.NaN, Number.POSITIVE_INFINITY, -181, 181])(
    "rejects invalid longitude %s",
    (longitudeDeg) => {
      expect(() => cinemaLocalSolarNoonOffsetS(longitudeDeg)).toThrow(
        RangeError,
      );
    },
  );
});
