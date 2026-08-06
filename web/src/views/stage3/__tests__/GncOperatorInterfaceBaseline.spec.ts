// SPDX-License-Identifier: Apache-2.0
// @vitest-environment node
//
// J-GNC-UI-00 — machine-gated operator-interface inventory.
//
// This is deliberately a source/inventory boundary test, not a substitute for
// the mount tests listed in the inventory. It prevents a later layout pass from:
//   * dropping an existing chart, rail, evidence surface, or upstream binding;
//   * creating a second GNC Analysis/Dashboard route;
//   * presenting an unavailable runtime field as if it already had a source.

import { readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

interface SurfaceRow {
  id: string;
  question: string;
  surface: string;
  field_or_source: string;
  context_time: string;
  shape: string;
  semantic_role: string;
  unit_frame: string;
  validity: string;
  prediction_or_limit: string;
  timing_window: string;
  refresh_cost: string;
}

interface BaselineInventory {
  schema_version: number;
  phase_id: string;
  status: string;
  rail_sections: string[];
  chart_pages: string[];
  chart_ids: string[];
  trajectory_roles: Array<{
    id: string;
    source_chain: string;
    validity: string;
  }>;
  wire_availability: Array<{
    quantity: string;
    gnc_live_lab: string;
    source: string;
    timing_domain: string;
    owner: string;
    backend_need?: string | null;
  }>;
  metric_contracts: Array<{
    id: string;
    window: string;
    numerator: string;
    denominator: string;
    sample_count: string;
    source: string;
    unavailable: string;
  }>;
  surface_map: SurfaceRow[];
  shared_components: Array<{
    component: string;
    state: string;
    reuse_decision: string;
  }>;
  backend_needs: Array<{
    id: string;
    need: string;
    ui_policy: string;
  }>;
  regression_assets: string[];
  acceptance_gate: Record<string, boolean>;
}

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, "..", "..", "..", "..");
const repoRoot = resolve(webRoot, "..");

function source(relativeToRepo: string): string {
  return readFileSync(resolve(repoRoot, relativeToRepo), "utf8");
}

const inventory = JSON.parse(
  source("docs/audits/gnc_operator_interface_baseline.v1.json"),
) as BaselineInventory;

const flowSource = source("web/src/views/stage3/GncFlowView.vue");
const panelSource = source("web/src/components/gnc/GncLiveComparisonPanel.vue");
const page26Source = source("web/src/views/stage2/Page26Trajectory.vue");
const routerSource = source("web/src/router/index.ts");

function quotedIds(block: string): string[] {
  return [...block.matchAll(/\bid:\s*"([^"]+)"/g)].map((match) => match[1]!);
}

describe("J-GNC-UI-00 operator-interface inventory", () => {
  it("is complete enough to gate the next layout phase", () => {
    expect(inventory.schema_version).toBe(1);
    expect(inventory.phase_id).toBe("J-GNC-UI-00");
    expect(inventory.status).toBe("baseline_complete");
    expect(inventory.surface_map.length).toBeGreaterThanOrEqual(16);

    const requiredSurfaceFields: Array<keyof SurfaceRow> = [
      "id",
      "question",
      "surface",
      "field_or_source",
      "context_time",
      "shape",
      "semantic_role",
      "unit_frame",
      "validity",
      "prediction_or_limit",
      "timing_window",
      "refresh_cost",
    ];
    for (const row of inventory.surface_map) {
      for (const field of requiredSurfaceFields) {
        expect(row[field], `${row.id}.${field}`).toBeTruthy();
      }
    }

    expect(inventory.acceptance_gate).toEqual({
      all_current_v1_surface_groups_have_sources: true,
      all_trajectory_roles_are_distinct: true,
      all_unavailable_fields_are_explicit: true,
      no_new_ui_value_is_invented: true,
      route_duplication_is_forbidden: true,
      ready_for_next_phase: true,
    });
  });

  it("matches every live floating-tool section and registered chart exactly", () => {
    const labSectionsStart = flowSource.indexOf("const labSections");
    const labSectionsEnd = flowSource.indexOf(
      "const LAB_SECTION_IDS",
      labSectionsStart,
    );
    expect(labSectionsStart).toBeGreaterThan(-1);
    expect(labSectionsEnd).toBeGreaterThan(labSectionsStart);
    expect(
      quotedIds(flowSource.slice(labSectionsStart, labSectionsEnd)),
    ).toEqual(inventory.rail_sections);

    const chartDefinitionsStart = panelSource.indexOf(
      "const CHART_DEFINITIONS",
    );
    const chartDefinitionsEnd = panelSource.indexOf(
      "const focusedChartId",
      chartDefinitionsStart,
    );
    expect(chartDefinitionsStart).toBeGreaterThan(-1);
    expect(chartDefinitionsEnd).toBeGreaterThan(chartDefinitionsStart);
    expect(
      quotedIds(panelSource.slice(chartDefinitionsStart, chartDefinitionsEnd)),
    ).toEqual(inventory.chart_ids);

    for (const page of inventory.chart_pages) {
      expect(panelSource).toContain(`"${page}"`);
      expect(panelSource).toContain(`data-testid="\`gnc-chart-tab-\${page}\`"`);
    }
  });

  it("pins the existing analysis assets before any information-architecture move", () => {
    for (const component of [
      "GncEngineeringEventStrip",
      "GncMomentInspector",
      "GncNavigationDiagnostics",
      "GuidanceProgramEffectivePanel",
      "RunWarningsBanner",
    ]) {
      expect(panelSource).toContain(component);
    }
    for (const testId of [
      "gnc-analysis-dock",
      "gnc-interval-analysis",
      "gnc-chart-focus-workspace",
      "gnc-chart-tool-zoom",
      "gnc-chart-tool-pan",
      "gnc-chart-tool-reset",
      "gnc-focus-layer-select",
      "gnc-mission-reference-provenance",
      "fault-report-summary",
      "acceptance-provenance",
    ]) {
      expect(panelSource).toContain(testId);
    }
    expect(flowSource).toContain("GncSimSettingsGate");
    expect(flowSource).toContain("GncReviewCard");
    expect(flowSource).toContain('data-testid="gnc-command-strip"');
    // Floating-workbench shell — categories are summoned from one compact,
    // mouse-clickable shortcut hint; Review remains a distinct action.
    expect(flowSource).toContain('data-testid="gnc-shortcut-hint"');
    expect(flowSource).toContain('data-testid="gnc-shortcut-button"');
    expect(flowSource).toContain('data-testid="gnc-open-review"');
    expect(flowSource).toContain('data-layout-policy="floating-overlay"');
    expect(flowSource).not.toContain('data-testid="gnc-mode-rail"');
    expect(flowSource).not.toContain('data-testid="gnc-inspector-dock"');
  });

  it("pins Page 2.9 as the upstream mission-reference authority", () => {
    for (const anchor of [
      "generateReferenceTrajectory",
      "adoptGeneratedReferenceForGnc",
      "activeGncReferenceHash",
      "activeGncReferenceCaseId",
      "activeGncReferenceMissionSha256",
      "activeGncReferenceRuntimeAcceptance",
      "reference-package-completeness",
    ]) {
      expect(page26Source).toContain(anchor);
    }
    expect(flowSource).toContain("adoptedMissionReferenceBinding");
    expect(flowSource).toContain("lab.syncMissionReference(binding)");
    expect(flowSource).toContain("fetchGeneratedReferenceTrajectory");

    expect(inventory.trajectory_roles.map((role) => role.id)).toEqual([
      "mission-reference",
      "diagnostic-no-control-reference",
      "current-closed-loop",
    ]);
    for (const role of inventory.trajectory_roles) {
      expect(role.source_chain).toBeTruthy();
      expect(role.validity).toBeTruthy();
    }
  });

  it("forbids a second GNC Analysis or Dashboard route", () => {
    expect(routerSource).not.toMatch(
      /path:\s*["']\/stage\/gnc\/(?:analysis|dashboard)(?:\/|["'])/,
    );
    // J-GNC-NAV-COLLAPSE — still ONE Live Lab record; the optional `:mode`
    // segment carries the work mode so the stage stepper and the mode tabs
    // describe one location and a diagnosis is shareable by link.
    expect(routerSource).toContain(
      'path: "/stage/gnc/live-lab/:mode(readiness|compare|diagnose|evidence)?"',
    );
    expect(
      routerSource.match(/path:\s*"\/stage\/gnc\/live-lab/g) ?? [],
    ).toHaveLength(1);
    expect(routerSource).toContain("gncLegacyRedirects");
  });

  it("keeps unavailable telemetry honest and backed by named needs", () => {
    const byQuantity = new Map(
      inventory.wire_availability.map((entry) => [entry.quantity, entry]),
    );
    expect(byQuantity.get("recording status")).toMatchObject({
      gnc_live_lab: "unavailable",
      backend_need: "GNC-UI-BE-RECORDING-STATUS",
    });
    expect(byQuantity.get("power health")).toMatchObject({
      gnc_live_lab: "unavailable",
      backend_need: "GNC-UI-BE-POWER-TELEMETRY",
    });
    expect(byQuantity.get("link state / freshness")).toMatchObject({
      gnc_live_lab: "unavailable",
      owner: "GCS live",
      backend_need: null,
    });

    const namedNeeds = new Set(inventory.backend_needs.map((need) => need.id));
    for (const entry of inventory.wire_availability) {
      expect(entry.source, entry.quantity).toBeTruthy();
      expect(entry.timing_domain, entry.quantity).toBeTruthy();
      if (entry.backend_need)
        expect(namedNeeds.has(entry.backend_need)).toBe(true);
    }
    for (const need of inventory.backend_needs) {
      expect(need.need).toBeTruthy();
      expect(need.ui_policy).toMatch(/do not/i);
    }
  });

  it("declares window, denominator, sample count, source and unavailable behavior for every statistic", () => {
    const requiredMetricIds = [
      "command-miss",
      "command-apogee",
      "interval-mean",
      "interval-rate",
      "acceptance-eight",
      "performance-fps",
      "percentiles",
    ];
    expect(inventory.metric_contracts.map((metric) => metric.id)).toEqual(
      requiredMetricIds,
    );
    for (const metric of inventory.metric_contracts) {
      expect(metric.window, `${metric.id}.window`).toBeTruthy();
      expect(metric.numerator, `${metric.id}.numerator`).toBeTruthy();
      expect(metric.denominator, `${metric.id}.denominator`).toBeTruthy();
      expect(metric.sample_count, `${metric.id}.sample_count`).toBeTruthy();
      expect(metric.source, `${metric.id}.source`).toBeTruthy();
      expect(metric.unavailable, `${metric.id}.unavailable`).toBeTruthy();
    }
  });

  it("keeps every declared regression asset on disk", () => {
    for (const path of inventory.regression_assets) {
      expect(statSync(resolve(repoRoot, path)).isFile(), path).toBe(true);
    }
  });
});
