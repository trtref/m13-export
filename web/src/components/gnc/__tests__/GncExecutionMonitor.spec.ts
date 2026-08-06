// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncExecutionMonitor from "@/components/gnc/GncExecutionMonitor.vue";
import {
  buildHostServiceTimingFacts,
  deriveGncExecutionMonitor,
} from "@/lib/gncExecutionMonitor";
import {
  GNC_CURRENT_RUN_OPERATION,
  type GncCurrentRunLifecycleEvent,
  type GncTimingDomain,
} from "@/types/gncOperatorInterface";

const REASONS: Record<GncTimingDomain, string> = {
  host_simulation_service: "No run has completed yet.",
  telemetry_transport: "Design-run has no live telemetry stream.",
  browser_render: "Render timing is not instrumented.",
  flight_target_wcet: "No traceable target evidence.",
};

function event(index: number): GncCurrentRunLifecycleEvent {
  const startedAtMs = 1_000_000 + index * 1_000;
  return {
    operationId: GNC_CURRENT_RUN_OPERATION,
    requestId: index + 1,
    startedAtMs,
    settledAtMs: startedAtMs + (index + 1) * 100,
    durationMs: (index + 1) * 100,
    outcome: "completed",
  };
}

function model(hostEvents: readonly GncCurrentRunLifecycleEvent[] = []) {
  return deriveGncExecutionMonitor({
    trigger: "stall",
    facts: buildHostServiceTimingFacts(hostEvents),
    unavailableReasons: REASONS,
  });
}

describe("GncExecutionMonitor", () => {
  it("renders the trigger reason", () => {
    const wrapper = mount(GncExecutionMonitor, { props: { model: model() } });
    expect(
      wrapper.get('[data-testid="gnc-execution-monitor-trigger"]').text(),
    ).toContain("Run stall");
  });

  it("omits flight_target_wcet entirely (no target evidence)", () => {
    const wrapper = mount(GncExecutionMonitor, { props: { model: model() } });
    expect(
      wrapper.find('[data-domain="flight_target_wcet"]').exists(),
    ).toBe(false);
  });

  it("shows an unavailable domain's reason as text (never a borrowed value)", () => {
    const wrapper = mount(GncExecutionMonitor, { props: { model: model() } });
    const host = wrapper.get('[data-domain="host_simulation_service"]');
    expect(host.attributes("data-available")).toBe("false");
    expect(
      host.get('[data-testid="gnc-execution-monitor-unavailable"]').text(),
    ).toContain("No run has completed yet.");
  });

  it("renders explicit percentile progress and no premature p50/p95/p99", () => {
    const wrapper = mount(GncExecutionMonitor, {
      props: { model: model([event(0), event(1), event(2)]) },
    });
    const host = wrapper.get('[data-domain="host_simulation_service"]');
    expect(host.attributes("data-available")).toBe("true");
    const aggs = host
      .findAll('[data-testid="gnc-execution-monitor-facts"] [data-agg]')
      .map((n) => n.attributes("data-agg"));
    expect(aggs).not.toContain("p50");
    expect(aggs).not.toContain("p95");
    expect(aggs).not.toContain("p99");
    expect(
      host.get('[data-testid="gnc-execution-monitor-percentile-progress"]')
        .text(),
    ).toContain("3/20");
    expect(host.text()).toContain("n=3/50");
    expect(
      host.findAll(
        '[data-testid="gnc-execution-monitor-domain-metadata"]',
      ),
    ).toHaveLength(1);
    expect(
      host.findAll(
        '[data-testid="gnc-execution-monitor-key-operation"]',
      ),
    ).toHaveLength(1);
    expect(
      host.text().split(GNC_CURRENT_RUN_OPERATION).length - 1,
    ).toBe(1);
    expect(
      host.find('[data-testid="gnc-execution-monitor-fact-table"]').exists(),
    ).toBe(true);
  });

  it("renders percentiles only when 20 settled lifecycle events exist", () => {
    const wrapper = mount(GncExecutionMonitor, {
      props: {
        model: model(Array.from({ length: 20 }, (_, index) => event(index))),
      },
    });
    const host = wrapper.get('[data-domain="host_simulation_service"]');
    const aggs = host
      .findAll('[data-testid="gnc-execution-monitor-facts"] [data-agg]')
      .map((node) => node.attributes("data-agg"));
    expect(aggs).toEqual(
      expect.arrayContaining(["p50", "p95", "p99"]),
    );
    expect(
      host
        .find('[data-testid="gnc-execution-monitor-percentile-progress"]')
        .exists(),
    ).toBe(false);
  });

  it("keeps SERVICE SLO explicitly unavailable because no policy is configured", () => {
    const wrapper = mount(GncExecutionMonitor, {
      props: { model: model([event(0)]) },
    });
    expect(
      wrapper.get('[data-testid="gnc-execution-monitor-service-slo"]').text(),
    ).toContain("Unavailable · not configured");
    expect(
      wrapper
        .get('[data-testid="gnc-execution-monitor-service-slo"] span')
        .attributes("data-service-slo-status"),
    ).toBe("unavailable");
  });
});
