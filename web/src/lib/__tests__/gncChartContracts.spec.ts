// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  GNC_CHART_CONTRACTS,
  GNC_CHART_IDS,
  GNC_CHART_PAGES,
  GNC_CHART_PRESETS,
} from "@/lib/gncChartContracts";

describe("GNC chart contracts", () => {
  it("pins the existing 29 chart IDs across the canonical eight pages", () => {
    expect(GNC_CHART_IDS).toHaveLength(29);
    expect(new Set(GNC_CHART_IDS).size).toBe(29);
    expect(GNC_CHART_PAGES).toEqual([
      "reference",
      "overview",
      "trajectory",
      "gnc",
      "diag",
      "aero",
      "terminal",
      "sensor",
    ]);
    expect(Object.keys(GNC_CHART_CONTRACTS).sort()).toEqual(
      [...GNC_CHART_IDS].sort(),
    );
    expect(
      new Set(Object.values(GNC_CHART_CONTRACTS).map((item) => item.page)),
    ).toEqual(new Set(GNC_CHART_PAGES));
    expect(GNC_CHART_CONTRACTS["trajectory-3d"].page).toBe("trajectory");
  });

  it("requires complete decision, source, axis, cadence, comparison, and interaction metadata", () => {
    for (const chartId of GNC_CHART_IDS) {
      const contract = GNC_CHART_CONTRACTS[chartId];
      expect(contract.id).toBe(chartId);
      expect(contract.decisionQuestions.length).toBeGreaterThan(0);
      expect(contract.description.length).toBeGreaterThan(8);
      expect(contract.signalSource.length).toBeGreaterThan(8);
      expect(contract.x.semanticRole).toBeTruthy();
      expect(contract.x.unit).toBeTruthy();
      expect(contract.x.frame).toBeTruthy();
      expect(contract.y.semanticRole).toBeTruthy();
      expect(contract.y.unit).toBeTruthy();
      expect(contract.y.frame).toBeTruthy();
      expect(contract.cadence).toBeTruthy();
      expect(contract.timeBasis).toBe("simulation_elapsed");
      expect(contract.comparability).toBeTruthy();
      expect(contract.normalization.kind).toMatch(
        /^(authoritative-limit|unavailable)$/,
      );
      expect(contract.cursorBehavior).toMatch(
        /^(temporal|spatial-2d|spatial-3d)$/,
      );
    }
  });

  it("prohibits stacking unless an explicit waiver is present", () => {
    for (const contract of Object.values(GNC_CHART_CONTRACTS)) {
      if (contract.stacking.policy === "waived") {
        expect(contract.stacking.rationale.trim().length).toBeGreaterThan(12);
      } else {
        expect(contract.stacking).toEqual({ policy: "prohibited" });
      }
    }
  });

  it("freezes all four question presets and references only registered charts", () => {
    expect(Object.keys(GNC_CHART_PRESETS).sort()).toEqual([
      "compare",
      "diagnose",
      "evidence",
      "readiness",
    ]);
    for (const preset of Object.values(GNC_CHART_PRESETS)) {
      expect(Object.isFrozen(preset)).toBe(true);
      expect(Object.isFrozen(preset.chartOrder)).toBe(true);
      expect(GNC_CHART_PAGES).toContain(preset.initialPage);
      expect(preset.questionLabel).toBeTruthy();
      expect(
        preset.chartOrder.every((chartId) => GNC_CHART_IDS.includes(chartId)),
      ).toBe(true);
    }
  });
});
