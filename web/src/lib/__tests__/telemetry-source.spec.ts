import { describe, expect, it } from "vitest";
import type { TelemetryFrame } from "@/api/gcs";
import { telemetrySourceOf } from "@/lib/telemetry-source";

describe("telemetrySourceOf", () => {
  it("trusts the explicit backend source", () => {
    expect(telemetrySourceOf({ source: "hardware" } as TelemetryFrame)).toBe(
      "hardware",
    );
    expect(
      telemetrySourceOf({ source: "demo", mock: true } as TelemetryFrame),
    ).toBe("demo");
  });

  it("never promotes legacy mock=false to hardware", () => {
    expect(telemetrySourceOf({ mock: false } as TelemetryFrame)).toBe(
      "unknown",
    );
    expect(telemetrySourceOf({} as TelemetryFrame)).toBe("unknown");
    expect(telemetrySourceOf({ mock: true } as TelemetryFrame)).toBe("sim");
  });
});
