import { describe, expect, it } from "vitest";
import { nextTick, ref } from "vue";

import { useGncExecutionTiming } from "../useGncExecutionTiming";
import {
  GNC_CURRENT_RUN_OPERATION,
  type GncCurrentRunLifecycleEvent,
} from "@/types/gncOperatorInterface";

function settled(
  requestId: number,
  outcome: "completed" | "failed" | "superseded" | "cancelled",
): GncCurrentRunLifecycleEvent {
  const startedAtMs = 1_000 + requestId * 1_000;
  return {
    operationId: GNC_CURRENT_RUN_OPERATION,
    requestId,
    startedAtMs,
    settledAtMs: startedAtMs + 250,
    durationMs: 250,
    outcome,
  };
}

describe("useGncExecutionTiming", () => {
  it("projects real lifecycle events without deriving from a shared elapsed clock", async () => {
    const events = ref<readonly GncCurrentRunLifecycleEvent[]>([]);
    const timing = useGncExecutionTiming({
      currentRunLifecycleEvents: events,
    });
    expect(timing.hostFacts.value).toEqual([]);
    expect(timing.sampleCount.value).toBe(0);

    events.value = [
      settled(1, "superseded"),
      settled(2, "failed"),
      settled(3, "completed"),
    ];
    await nextTick();

    expect(timing.sampleCount.value).toBe(3);
    expect(
      timing.hostFacts.value.find(
        (fact) => fact.unit === "superseded/cancelled",
      )?.value,
    ).toBe(1);
    expect(
      timing.hostFacts.value.some((fact) => fact.aggregation === "p50"),
    ).toBe(false);
  });
});
