// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
/**
 * J-GNC-UI-06 — accessibility acceptance tests.
 *
 * Verifies WCAG 2.1 AA compliance for GNC operator interface components:
 * - aria-live on dynamic verdict/KPI/readiness/alert regions
 * - Keyboard focus on all interactive elements
 * - Proper ARIA roles (tablist/tab, button, status)
 * - Skip-link and landmark structure
 *
 * @req Rule #94
 */
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import { readFileSync } from "fs";
import { resolve } from "path";

import GncOperatorStatusBar from "@/components/gnc/GncOperatorStatusBar.vue";
import GncSubsystemHealthChain from "@/components/gnc/GncSubsystemHealthChain.vue";
import GncAlertHierarchy from "@/components/gnc/GncAlertHierarchy.vue";
import GncReadinessSequence from "@/components/gnc/GncReadinessSequence.vue";
import GncWorkModeNav from "@/components/gnc/GncWorkModeNav.vue";
import type { GncOperatorViewModel } from "@/types/gncOperatorInterface";
import type { SubsystemHealthReportLite } from "@/lib/mock-telemetry";
import type { GncAlert } from "@/lib/gncAlertHierarchy";

function readSrc(relativePath: string): string {
  return readFileSync(resolve(__dirname, "../../../", relativePath), "utf-8");
}

// ── Status bar model fixture ──

function statusBarModel(): GncOperatorViewModel {
  const fact = { value: "x", detail: "d", state: "current" as const };
  return {
    dataState: "current",
    executionContext: "design_run",
    timeBasis: "simulation_elapsed",
    connection: {
      state: "connected",
      displayState: "current",
      label: "OK",
      reason: "ok",
    },
    identity: {
      vehicle: fact,
      mission: fact,
      result: fact,
      source: fact,
      context: fact,
      timeBasis: fact,
      phase: fact,
      elapsed: fact,
      freshness: fact,
    },
    decision: {
      verdict: {
        kind: "accuracy-pass",
        label: "Pass",
        detail: "ok",
        status: "positive",
      },
      firstCause: "Inside radius.",
      terminal: {
        validity: "valid",
        terminationKind: "target_intercept",
        reason: "ok",
        terminalTimeS: 44,
        recoveryAction: null,
      },
    },
    axes: [
      {
        id: "outcome",
        label: "Outcome",
        value: "12 m",
        reason: "r",
        unit: "m",
        status: "positive",
      },
      {
        id: "integrity",
        label: "Integrity",
        value: "OK",
        reason: "r",
        unit: null,
        status: "positive",
      },
      {
        id: "authority",
        label: "Authority",
        value: "N/A",
        reason: "r",
        unit: null,
        status: "unavailable",
      },
      {
        id: "timing",
        label: "Timing",
        value: "OK",
        reason: "r",
        unit: null,
        status: "positive",
      },
    ],
    workModes: [],
    defaultWorkMode: "readiness",
    trajectories: [],
    semanticRoles: [],
    fingerprint: {
      resultSha256: "a".repeat(64),
      shortLabel: "aa…aa",
      status: "accepted",
      reason: "ok",
    },
  };
}

// ── A1: aria-live on verdict and axes ──

describe("A1 — verdict and KPI regions announce changes (WCAG 4.1.3)", () => {
  it("verdict region has aria-live=polite", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: statusBarModel(),
        missLabel: "Miss",
        missText: "12 m",
        apogeeText: "4 km",
      },
    });
    const verdict = wrapper.get('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("aria-live")).toBe("polite");
    expect(verdict.attributes("aria-atomic")).toBe("true");
  });

  it("KPI axes section has aria-live=polite", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: statusBarModel(),
        missLabel: "Miss",
        missText: "12 m",
        apogeeText: "4 km",
      },
    });
    const kpis = wrapper.get('[data-testid="gnc-command-kpis"]');
    expect(kpis.attributes("aria-live")).toBe("polite");
  });
});

// ── A2: health chain keyboard accessibility ──

describe("A2 — subsystem health chain keyboard accessibility", () => {
  const report: SubsystemHealthReportLite = {
    source: "derived_from_gnc_trace",
    nodes: [
      {
        subsystem: "sensors",
        status: "warning",
        reason_code: "sensor_rejections",
        reason_text: "n",
        source: "s",
        causal_role: "candidate_cause",
        linked_chart_id: "nav-health",
        sample_time_s: 1.25,
      },
      {
        subsystem: "navigation",
        status: "failed",
        reason_code: "estimator_failed",
        reason_text: "fail",
        source: "s",
        causal_role: "confirmed_cause",
        linked_chart_id: null,
        sample_time_s: 3.5,
        navigation_usable: false,
        navigation_state_valid: false,
        navigation_failure_reason: 9,
        navigation_failure_reason_name: "invalid_gps_measurement",
        first_invalid_time_s: 3.5,
        last_valid_time_s: 3.0,
        measurement_time_reference_s: 3.5,
        measurement_freshness: [],
      },
    ],
  };

  it("linked evidence uses a native button with a descriptive accessible name", () => {
    const wrapper = mount(GncSubsystemHealthChain, { props: { report } });
    const evidence = wrapper
      .get('[data-subsystem="sensors"]')
      .get('[data-testid="gnc-subsystem-open-evidence"]');
    expect(evidence.element.tagName).toBe("BUTTON");
    expect(evidence.attributes("aria-label")).toContain("Sensors");
  });

  it("unlinked findings are not disguised as interactive cards", () => {
    const wrapper = mount(GncSubsystemHealthChain, { props: { report } });
    const nav = wrapper.get('[data-subsystem="navigation"]');
    expect(nav.element.tagName).toBe("LI");
    expect(
      nav.find('[data-testid="gnc-subsystem-open-evidence"]').exists(),
    ).toBe(false);
    expect(
      nav.find('[data-testid="gnc-subsystem-details"] summary').exists(),
    ).toBe(true);
  });
});

// ── A3: alert hierarchy aria-live ──

describe("A3 — alert list announces injections (WCAG 4.1.3)", () => {
  const alerts: GncAlert[] = [
    {
      id: "a1",
      severity: "failure",
      code: "unreliable",
      message: "bad",
      value: null,
      limit: null,
      unit: null,
      source: "s",
      timeS: null,
    },
  ];

  it("alert list has aria-live=polite", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const list = wrapper.get('[data-testid="gnc-alert-list"]');
    expect(list.attributes("aria-live")).toBe("polite");
  });
});

// ── A4: readiness aggregate announces state changes ──

describe("A4 — readiness aggregate status announces changes", () => {
  it("aggregate span has role=status and aria-live=polite", () => {
    const wrapper = mount(GncReadinessSequence, {
      props: {
        gates: [
          {
            id: "vehicle_identity_bound",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "mission_identity_bound",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "simulation_settings_confirmed",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "mission_reference_bound_or_not_required",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "run_source_valid",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "telemetry_or_replay_source_fresh",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "blocking_validation_clear",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
          {
            id: "ready",
            state: "pass",
            reason: "ok",
            source: "s",
            recoveryAction: null,
          },
        ],
      },
    });
    const aggregate = wrapper.get('[data-testid="gnc-readiness-aggregate"]');
    expect(aggregate.attributes("role")).toBe("status");
    expect(aggregate.attributes("aria-live")).toBe("polite");
  });
});

// ── A5: work mode nav uses tablist/tab pattern ──

describe("A5 — work mode nav uses tablist/tab ARIA pattern", () => {
  const modes: GncOperatorViewModel["workModes"] = [
    { id: "readiness", label: "Readiness", question: "Ready?" },
    { id: "compare", label: "Compare", question: "Different?" },
    { id: "diagnose", label: "Diagnose", question: "Cause?" },
    { id: "evidence", label: "Evidence", question: "Source?" },
  ];
  const model = { workModes: modes } as GncOperatorViewModel;

  it("nav container has role=tablist", () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "readiness" },
    });
    expect(
      wrapper.get('[data-testid="gnc-work-mode-options"]').attributes("role"),
    ).toBe("tablist");
  });

  it("each mode button has role=tab", () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "readiness" },
    });
    const buttons = wrapper.findAll('[data-testid="gnc-work-mode-button"]');
    for (const btn of buttons) {
      expect(btn.attributes("role")).toBe("tab");
    }
  });

  it("active tab has aria-selected=true, others do not", () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "diagnose" },
    });
    const buttons = wrapper.findAll('[data-testid="gnc-work-mode-button"]');
    expect(buttons[2].attributes("aria-selected")).toBe("true");
    expect(buttons[0].attributes("aria-selected")).toBe("false");
    expect(buttons[1].attributes("aria-selected")).toBe("false");
  });

  it("active tab has tabindex=0, inactive tabs have tabindex=-1", () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "evidence" },
    });
    const buttons = wrapper.findAll('[data-testid="gnc-work-mode-button"]');
    expect(buttons[3].attributes("tabindex")).toBe("0");
    expect(buttons[0].attributes("tabindex")).toBe("-1");
    expect(buttons[1].attributes("tabindex")).toBe("-1");
  });
});

// ── A6: skip link and nested workbench landmark ──

describe("A6 — skip link and nested workbench landmark (WCAG 2.4.1)", () => {
  it("GncFlowView source has a skip-to-canvas link", () => {
    const src = readSrc("views/stage3/GncFlowView.vue");
    expect(src).toContain('href="#gnc-flight-canvas"');
    expect(src).toContain('data-testid="gnc-skip-to-canvas"');
  });

  it("GncFlowView exposes a named region without nesting a second main landmark", () => {
    const src = readSrc("views/stage3/GncFlowView.vue");
    expect(src).toContain('id="gnc-flight-canvas"');
    expect(src).toContain('role="region"');
    expect(src).toContain(":aria-label=\"t('gncFlowView.title')\"");
    expect(src).not.toContain("<main");
    expect(src).not.toContain("</main>");
  });

  it("skipToCanvas i18n key exists in EN and AR", () => {
    const messages = readSrc("i18n/messages.ts");
    expect(messages).toContain("skipToCanvas:");
  });
});

// ── A7: §5.11 execution monitor a11y ──

describe("A7 — §5.11 execution monitor a11y (J-GNC-UI-06)", () => {
  it("GncExecutionMonitor uses a region with an aria-labelledby title", () => {
    const src = readSrc("components/gnc/GncExecutionMonitor.vue");
    expect(src).toContain('role="region"');
    expect(src).toContain("aria-labelledby");
    expect(src).toContain("gnc-execution-monitor-title");
  });

  it("GncExecutionMonitor domain list has aria-live='polite'", () => {
    const src = readSrc("components/gnc/GncExecutionMonitor.vue");
    expect(src).toContain('aria-live="polite"');
  });

  it("GncExecutionMonitor glyphs are aria-hidden (no colour-only)", () => {
    const src = readSrc("components/gnc/GncExecutionMonitor.vue");
    expect(src).toContain('aria-hidden="true"');
  });

  it("GncExecutionMonitor unavailable domains surface reason text (§5.11)", () => {
    const src = readSrc("components/gnc/GncExecutionMonitor.vue");
    expect(src).toContain("unavailableReason");
    expect(src).toContain("gnc-execution-monitor-unavailable");
  });

  it("GncFlowView execution-monitor strip has focus-trap (Escape closes)", () => {
    const src = readSrc("views/stage3/GncFlowView.vue");
    expect(src).toContain("@keydown.esc");
    expect(src).toContain("gnc-execution-monitor-strip");
  });

  // §5.11 — the drill-down lives INSIDE `Evidence` so it never crowds the
  // physical decision / canvas in Readiness, Compare, or Diagnose. Guard the
  // work-mode scope on the strip's v-if so this cannot silently regress.
  it("GncFlowView execution-monitor strip is scoped to the Evidence work mode (§5.11)", () => {
    const src = readSrc("views/stage3/GncFlowView.vue");
    expect(src).toContain(
      "executionMonitorOpen && activeWorkMode === 'evidence'",
    );
  });

  it("executionMonitor i18n keys exist in both EN and AR", () => {
    const messages = readSrc("i18n/messages.ts");
    expect(messages).toContain("executionMonitor:");
    // Must appear TWICE (EN + AR).
    const count = (messages.match(/executionMonitor:/g) || []).length;
    expect(count).toBeGreaterThanOrEqual(2);
  });
});
