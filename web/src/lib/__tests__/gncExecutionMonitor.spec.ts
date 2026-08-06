// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  buildHostServiceTimingFacts,
  deriveGncExecutionMonitor,
  type GncExecutionMonitorInput,
} from "@/lib/gncExecutionMonitor";
import type {
  GncCurrentRunLifecycleEvent,
  GncCurrentRunOutcome,
  GncTimingDomain,
  GncTimingFact,
} from "@/types/gncOperatorInterface";
import { GNC_CURRENT_RUN_OPERATION } from "@/types/gncOperatorInterface";

function fact(
  domain: GncTimingDomain,
  over: Partial<GncTimingFact> = {},
): GncTimingFact {
  return {
    timingDomain: domain,
    aggregation: "p50",
    value: 1.2,
    unit: "s",
    source: "test",
    windowStart: "2026-07-27T00:00:00Z",
    windowEnd: "2026-07-27T00:01:00Z",
    sampleCount: 5,
    targetProfile: null,
    runtimeBuildId: null,
    sloThreshold: null,
    ...over,
  };
}

const REASONS: Record<GncTimingDomain, string> = {
  host_simulation_service: "No run has completed yet.",
  telemetry_transport: "Design-run has no live telemetry stream.",
  browser_render: "Render timing is not instrumented.",
  flight_target_wcet: "No traceable target evidence.",
};

function input(over: Partial<GncExecutionMonitorInput> = {}): GncExecutionMonitorInput {
  return {
    trigger: "manual",
    facts: [],
    unavailableReasons: REASONS,
    ...over,
  };
}

describe("deriveGncExecutionMonitor", () => {
  it("passes the trigger through and reports no domains available when empty", () => {
    const model = deriveGncExecutionMonitor(input({ trigger: "stall" }));
    expect(model.trigger).toBe("stall");
    expect(model.anyAvailable).toBe(false);
  });

  it("omits flight_target_wcet entirely without traceable target evidence", () => {
    const model = deriveGncExecutionMonitor(input());
    expect(model.domains.map((d) => d.domain)).toEqual([
      "host_simulation_service",
      "telemetry_transport",
      "browser_render",
    ]);
    expect(
      model.domains.find((d) => d.domain === "flight_target_wcet"),
    ).toBeUndefined();
  });

  it("shows an unavailable domain with its reason (never a borrowed value)", () => {
    const model = deriveGncExecutionMonitor(input());
    const host = model.domains.find((d) => d.domain === "host_simulation_service")!;
    expect(host.available).toBe(false);
    expect(host.facts).toHaveLength(0);
    expect(host.unavailableReason).toBe("No run has completed yet.");
  });

  it("marks a domain available and carries its facts when present", () => {
    const model = deriveGncExecutionMonitor(
      input({
        facts: [
          fact("host_simulation_service", { aggregation: "p50", value: 0.8 }),
          fact("host_simulation_service", { aggregation: "p95", value: 1.9 }),
        ],
      }),
    );
    const host = model.domains.find((d) => d.domain === "host_simulation_service")!;
    expect(host.available).toBe(true);
    expect(host.unavailableReason).toBeNull();
    expect(host.facts.map((f) => f.aggregation)).toEqual(["p50", "p95"]);
    expect(model.anyAvailable).toBe(true);
  });

  it("shows flight_target_wcet ONLY when facts carry targetProfile + runtimeBuildId", () => {
    const model = deriveGncExecutionMonitor(
      input({
        facts: [
          fact("flight_target_wcet", {
            targetProfile: "nucleo-h743zi2",
            runtimeBuildId: "abc123",
          }),
        ],
      }),
    );
    const wcet = model.domains.find((d) => d.domain === "flight_target_wcet");
    expect(wcet).toBeDefined();
    expect(wcet!.available).toBe(true);
    expect(wcet!.facts).toHaveLength(1);
  });

  it("still omits flight_target_wcet when facts lack the runtime build id", () => {
    const model = deriveGncExecutionMonitor(
      input({
        facts: [
          fact("flight_target_wcet", {
            targetProfile: "nucleo-h743zi2",
            runtimeBuildId: null,
          }),
        ],
      }),
    );
    expect(
      model.domains.find((d) => d.domain === "flight_target_wcet"),
    ).toBeUndefined();
  });
});

describe("buildHostServiceTimingFacts", () => {
  function event(
    index: number,
    durationMs: number | null,
    outcome: GncCurrentRunOutcome | null = "completed",
    startMs = 1_000_000,
    stepMs = 1_000,
  ): GncCurrentRunLifecycleEvent {
    const startedAtMs = startMs + index * stepMs;
    return {
      operationId: GNC_CURRENT_RUN_OPERATION,
      requestId: index + 1,
      startedAtMs,
      settledAtMs: durationMs === null ? null : startedAtMs + durationMs,
      durationMs,
      outcome: durationMs === null ? null : outcome,
    };
  }

  it("returns no facts for an empty window (→ domain renders unavailable)", () => {
    expect(buildHostServiceTimingFacts([])).toEqual([]);
  });

  it("withholds p50/p95/p99 before 20 settled samples and publishes explicit progress metadata", () => {
    const facts = buildHostServiceTimingFacts([
      event(0, 1_000),
      event(1, 2_000),
      event(2, null),
    ]);
    expect(facts.some((f) => f.aggregation === "p50")).toBe(false);
    expect(facts.some((f) => f.aggregation === "p95")).toBe(false);
    expect(facts.some((f) => f.aggregation === "p99")).toBe(false);
    for (const f of facts) {
      expect(f.timingDomain).toBe("host_simulation_service");
      expect(f.sampleCount).toBe(2);
      expect(f.minimumPercentileSamples).toBe(20);
      expect(f.percentileWindowComplete).toBe(false);
      expect(f.windowMaxDispatches).toBe(50);
      expect(f.operationId).toBe(GNC_CURRENT_RUN_OPERATION);
      expect(f.source).toContain("client-observed");
      expect(f.source).toContain("includes transport");
    }
  });

  it("publishes nearest-rank p50/p95/p99 only at the 20-settled threshold", () => {
    const events = Array.from({ length: 20 }, (_, index) =>
      event(index, (index + 1) * 1_000),
    );
    const facts = buildHostServiceTimingFacts(events);
    const byAgg = Object.fromEntries(facts.map((f) => [f.aggregation, f.value]));
    expect(byAgg.p50).toBe(10);
    expect(byAgg.p95).toBe(19);
    expect(byAgg.p99).toBe(20);
    expect(facts.find((f) => f.aggregation === "p50")?.sampleCount).toBe(20);
    expect(
      facts.find((f) => f.aggregation === "p50")
        ?.percentileWindowComplete,
    ).toBe(true);
  });

  it("adds request and supersession rates only for a positive dispatch-timestamp denominator", () => {
    const spanning = buildHostServiceTimingFacts([
      event(0, 0, "superseded", 5_000, 60_000),
      event(1, 0, "completed", 5_000, 60_000),
      event(2, 0, "cancelled", 5_000, 60_000),
    ]);
    const rate = spanning.find((f) => f.aggregation === "rate");
    expect(rate).toBeDefined();
    expect(rate!.unit).toBe("dispatches/min");
    expect(rate!.denominator).toContain("dispatch timestamp span");
    expect(rate!.windowStart).toBe(new Date(5_000).toISOString());
    expect(rate!.windowEnd).toBe(new Date(125_000).toISOString());
    const supersededRate = spanning.find(
      (f) => f.aggregation === "error_rate",
    );
    expect(supersededRate).toMatchObject({
      unit: "superseded+cancelled/min",
      value: 1,
    });
    const supersededCount = spanning.find(
      (f) => f.unit === "superseded/cancelled",
    );
    expect(supersededCount?.value).toBe(2);

    const zeroSpan = buildHostServiceTimingFacts([
      event(0, null, null, 5_000, 0),
    ]);
    expect(zeroSpan.find((f) => f.aggregation === "rate")).toBeUndefined();
    expect(
      zeroSpan.find((f) => f.aggregation === "error_rate"),
    ).toBeUndefined();
  });

  it("publishes no rate for one completed request even when its settlement latency is positive", () => {
    const facts = buildHostServiceTimingFacts([
      event(0, 45_000, "completed", 10_000, 0),
    ]);
    expect(facts.some((fact) => fact.aggregation === "rate")).toBe(false);
    expect(facts.some((fact) => fact.aggregation === "error_rate")).toBe(
      false,
    );
  });

  it("publishes no rate when multiple dispatches share one timestamp", () => {
    const facts = buildHostServiceTimingFacts([
      event(0, 1_000, "completed", 10_000, 0),
      event(1, 50_000, "superseded", 10_000, 0),
    ]);
    expect(facts.some((fact) => fact.aggregation === "rate")).toBe(false);
    expect(facts.some((fact) => fact.aggregation === "error_rate")).toBe(
      false,
    );
  });

  it("does not let long settlement latency expand the dispatch-rate window", () => {
    const facts = buildHostServiceTimingFacts([
      event(0, 600_000, "completed", 10_000, 60_000),
      event(1, 1_000, "completed", 10_000, 60_000),
    ]);
    const rate = facts.find((fact) => fact.aggregation === "rate");
    expect(rate).toMatchObject({
      value: 2,
      windowStart: new Date(10_000).toISOString(),
      windowEnd: new Date(70_000).toISOString(),
    });
    expect(rate?.denominator).toContain("60 s dispatch timestamp span");
  });

  it("ignores invalid settled durations for percentile completeness", () => {
    const invalid = {
      ...event(0, 1_000),
      durationMs: Number.NaN,
    };
    const facts = buildHostServiceTimingFacts([invalid]);
    expect(facts[0]?.sampleCount).toBe(0);
    expect(facts.some((f) => f.aggregation === "p50")).toBe(false);
  });

  it("uses only the latest 50 dispatches for counts and percentile population", () => {
    const events = Array.from({ length: 61 }, (_, index) =>
      event(index, 500 + index),
    );
    const facts = buildHostServiceTimingFacts(events);
    expect(facts.find((f) => f.unit === "dispatches")?.value).toBe(50);
    expect(facts.find((f) => f.aggregation === "p50")?.sampleCount).toBe(50);
  });
});
