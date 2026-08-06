// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import type { EnvelopeReport, GLoadReport, RunWarning } from "@/api/sim";
import {
  deriveGncAlertHierarchy,
  gncAlertSeverityRank,
  type GncAlertHierarchyInput,
} from "@/lib/gncAlertHierarchy";

function baseInput(
  overrides: Partial<GncAlertHierarchyInput> = {},
): GncAlertHierarchyInput {
  return {
    warnings: [],
    envelope: null,
    gLoad: null,
    reliable: true,
    unreliableReason: null,
    ...overrides,
  };
}

const envelope = (overrides: Partial<EnvelopeReport> = {}): EnvelopeReport => ({
  max_q_pa_configured: 40000,
  peak_q_pa: 32000,
  geofence_max_range_m_configured: 0,
  peak_range_m: 0,
  geofence_max_altitude_m_configured: 0,
  peak_altitude_m: 0,
  geofence_lateral_bound_m_configured: 0,
  peak_lateral_m: 0,
  violated: false,
  violation_reason: "",
  ...overrides,
});

const gLoad = (overrides: Partial<GLoadReport> = {}): GLoadReport => ({
  g_load_max_configured: 8,
  peak_g_load: 5,
  peak_time_s: 3.2,
  violated: false,
  ...overrides,
});

describe("deriveGncAlertHierarchy", () => {
  it("returns no alerts for a clean, reliable run", () => {
    expect(deriveGncAlertHierarchy(baseInput())).toEqual([]);
  });

  it("emits a failure alert for an unreliable run with the reason and source", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({ reliable: false, unreliableReason: "max_q" }),
    );
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toMatchObject({
      severity: "failure",
      code: "unreliable",
      source: "RunResponse.reliable",
    });
    expect(alerts[0]!.message).toContain("max_q");
  });

  it("emits a violation with value + limit for an envelope max-Q breach", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({
        envelope: envelope({
          violated: true,
          violation_reason: "max_q",
          peak_q_pa: 41000,
          max_q_pa_configured: 40000,
        }),
      }),
    );
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toMatchObject({
      severity: "violation",
      code: "envelope:max_q",
      value: 41000,
      limit: 40000,
      unit: "Pa",
      source: "RunResponse.envelope",
    });
  });

  it("emits a geofence violation with the matching peak/limit pair", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({
        envelope: envelope({
          violated: true,
          violation_reason: "geofence_altitude",
          peak_altitude_m: 21000,
          geofence_max_altitude_m_configured: 20000,
        }),
      }),
    );
    expect(alerts[0]).toMatchObject({
      severity: "violation",
      code: "envelope:geofence_altitude",
      value: 21000,
      limit: 20000,
      unit: "m",
    });
  });

  it("emits a g-load violation with the peak time", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({
        gLoad: gLoad({ violated: true, peak_g_load: 9.1, peak_time_s: 4.5 }),
      }),
    );
    expect(alerts[0]).toMatchObject({
      severity: "violation",
      code: "g_load",
      value: 9.1,
      limit: 8,
      unit: "g",
      timeS: 4.5,
    });
  });

  it("maps RunWarning severities to the alert hierarchy", () => {
    const warnings: RunWarning[] = [
      { rule: "rule-16", severity: "info", message: "info note", details: {} },
      {
        rule: "rule-18",
        severity: "warn",
        message: "advisory note",
        details: {},
      },
      {
        rule: "rule-32",
        severity: "error",
        message: "error note",
        details: {},
      },
    ];
    const alerts = deriveGncAlertHierarchy(baseInput({ warnings }));
    const byCode = Object.fromEntries(alerts.map((a) => [a.code, a.severity]));
    expect(byCode["rule-16"]).toBe("info");
    expect(byCode["rule-18"]).toBe("advisory");
    expect(byCode["rule-32"]).toBe("failure");
  });

  it("extracts value/limit/time from RunWarning details when present", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({
        warnings: [
          {
            rule: "rule-32",
            severity: "warn",
            message: "mach exceeded",
            details: { value: 12.0, limit: 10.0, unit: "Mach", t_s: 7.5 },
          },
        ],
      }),
    );
    expect(alerts[0]).toMatchObject({
      value: 12.0,
      limit: 10.0,
      unit: "Mach",
      timeS: 7.5,
    });
  });

  it("orders alerts by descending severity, stable within a tier", () => {
    const alerts = deriveGncAlertHierarchy(
      baseInput({
        reliable: false,
        unreliableReason: "non_finite",
        envelope: envelope({ violated: true, violation_reason: "max_q" }),
        warnings: [
          { rule: "rule-16", severity: "info", message: "i", details: {} },
          { rule: "rule-18", severity: "warn", message: "a", details: {} },
        ],
      }),
    );
    expect(alerts.map((a) => a.severity)).toEqual([
      "failure",
      "violation",
      "advisory",
      "info",
    ]);
  });

  it("ranks severities failure > violation > warning > advisory > info", () => {
    expect(gncAlertSeverityRank("failure")).toBeGreaterThan(
      gncAlertSeverityRank("violation"),
    );
    expect(gncAlertSeverityRank("violation")).toBeGreaterThan(
      gncAlertSeverityRank("warning"),
    );
    expect(gncAlertSeverityRank("warning")).toBeGreaterThan(
      gncAlertSeverityRank("advisory"),
    );
    expect(gncAlertSeverityRank("advisory")).toBeGreaterThan(
      gncAlertSeverityRank("info"),
    );
  });
});
