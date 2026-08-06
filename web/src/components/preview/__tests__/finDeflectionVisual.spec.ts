import { describe, expect, it } from "vitest";

import {
  MAX_VISUAL_FIN_DEFLECTION_RAD,
  loggedFinDeflectionRad,
  loggedFinDeflectionVector,
} from "../finDeflectionVisual";

describe("finDeflectionVisual", () => {
  it("preserves finite logged radians inside the physical visual envelope", () => {
    expect(loggedFinDeflectionRad([0.125], 0)).toBe(0.125);
    expect(loggedFinDeflectionRad([-0.25], 0)).toBe(-0.25);
  });

  it("fails safe to neutral for absent and non-finite channels", () => {
    expect(loggedFinDeflectionRad(undefined, 0)).toBe(0);
    expect(loggedFinDeflectionRad([Number.NaN], 0)).toBe(0);
    expect(loggedFinDeflectionRad([Number.POSITIVE_INFINITY], 0)).toBe(0);
  });

  it("bounds corrupt historical logs to the allocator sanity envelope", () => {
    expect(loggedFinDeflectionRad([10], 0)).toBe(MAX_VISUAL_FIN_DEFLECTION_RAD);
    expect(loggedFinDeflectionRad([-10], 0)).toBe(
      -MAX_VISUAL_FIN_DEFLECTION_RAD,
    );
  });

  it("normalizes the requested channel count deterministically", () => {
    expect(loggedFinDeflectionVector([0.1, -0.2], 4)).toEqual([
      0.1, -0.2, 0, 0,
    ]);
  });
});
