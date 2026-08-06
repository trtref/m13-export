// SPDX-License-Identifier: Apache-2.0
/**
 * J-GNC-UI-05 §5.11 — host_simulation_service timing collector.
 *
 * Projects the store-owned, bounded per-dispatch lifecycle ledger into timing
 * facts. The store owns start/settle boundaries; this composable never infers
 * a request duration from a shared spinner clock.
 */
import { computed, type ComputedRef, type Ref } from "vue";

import { buildHostServiceTimingFacts } from "@/lib/gncExecutionMonitor";
import type {
  GncCurrentRunLifecycleEvent,
  GncTimingFact,
} from "@/types/gncOperatorInterface";

type Source<T> = Ref<T> | (() => T);

export interface ExecutionTimingSources {
  readonly currentRunLifecycleEvents: Source<
    readonly GncCurrentRunLifecycleEvent[]
  >;
}

export interface UseGncExecutionTiming {
  readonly hostFacts: ComputedRef<GncTimingFact[]>;
  readonly sampleCount: ComputedRef<number>;
}

function read<T>(source: Source<T>): T {
  return typeof source === "function" ? source() : source.value;
}

export function useGncExecutionTiming(
  sources: ExecutionTimingSources,
): UseGncExecutionTiming {
  const events = computed(() => read(sources.currentRunLifecycleEvents));
  const settledCount = computed(
    () =>
      events.value.filter(
        (event) =>
          event.outcome !== null &&
          event.settledAtMs !== null &&
          event.durationMs !== null,
      ).length,
  );

  return {
    hostFacts: computed(() => buildHostServiceTimingFacts(events.value)),
    sampleCount: settledCount,
  };
}
