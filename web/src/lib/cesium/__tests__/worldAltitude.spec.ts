import { describe, expect, it } from "vitest";

import { resolveTelemetryWorldAltitudeM } from "../worldAltitude";

describe("resolveTelemetryWorldAltitudeM", () => {
  it("places launch-relative Sanaa samples above the authored ground altitude", () => {
    expect(
      resolveTelemetryWorldAltitudeM({ alt: 0 }, 2250, "launch_relative"),
    ).toBe(2250);
    expect(
      resolveTelemetryWorldAltitudeM({ alt: 241 }, 2250, "launch_relative"),
    ).toBe(2491);
  });

  it("prefers the backend geodetic altitude over a reconstructed value", () => {
    expect(
      resolveTelemetryWorldAltitudeM(
        { alt: 241, alt_world_m: 2491.35 },
        2250,
        "launch_relative",
      ),
    ).toBe(2491.35);
  });

  it("preserves already-absolute and below-sea-level heights without clamping", () => {
    expect(resolveTelemetryWorldAltitudeM({ alt: 120 }, 2250, "absolute")).toBe(
      120,
    );
    expect(
      resolveTelemetryWorldAltitudeM({ alt: 0 }, -50, "launch_relative"),
    ).toBe(-50);
  });

  it("uses deterministic zero fallbacks for non-finite legacy values", () => {
    expect(
      resolveTelemetryWorldAltitudeM(
        { alt: Number.NaN },
        25,
        "launch_relative",
      ),
    ).toBe(25);
    expect(
      resolveTelemetryWorldAltitudeM(
        { alt: 10 },
        Number.NaN,
        "launch_relative",
      ),
    ).toBe(10);
  });
});
