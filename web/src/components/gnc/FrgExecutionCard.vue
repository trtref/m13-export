<script setup lang="ts">
/**
 * J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — Fused Reserve
 * Execution Identity card.
 *
 * Renders the post-run `frg_execution` block so the operator sees that the
 * reserve core ACTUALLY executed, proven from the runner trace + read back
 * from the executed FusedGnc instance — not echoed from the request:
 *
 *   Requested fused_reserve → Executed fused_reserve   ✓ match
 *   Core: fused-reserve / DirectFin (Single)           ✓ contract verified
 *   Direct fins on 240 / 240 ticks
 *
 * Presentational only: it takes the block as a prop, never touches a store and
 * never re-derives a verdict in the browser (Rule #57). `null` (non-reserve
 * run) renders nothing (Rule #36 — no reserve mode, no card).
 *
 * @req Rule #36 Rule #57 Rule #73 Rule #89 Rule #22
 */
import { computed } from "vue";

import type { FrgExecution } from "@/types/gnc";

const props = defineProps<{
  /** The run's execution identity; null on non-fused_reserve runs. */
  frgExecution?: FrgExecution | null;
}>();

const fe = computed<FrgExecution | null>(() => props.frgExecution ?? null);

/**
 * The single honest "the reserve mode truly executed" verdict, read straight
 * off the backend-derived fields (no re-computation): requested == executed ==
 * fused_reserve, the direct-fin authority fired, the executed core's contract
 * was verified, and it was all proven from a real trace.
 */
const executionVerified = computed<boolean>(() => {
  const value = fe.value;
  return (
    value != null &&
    value.requested_mode === "fused_reserve" &&
    value.executed_mode === "fused_reserve" &&
    value.has_fin_cmd_direct &&
    value.verified_from_trace &&
    value.core_contract_verified
  );
});

const modesMatch = computed<boolean>(
  () => fe.value != null && fe.value.requested_mode === fe.value.executed_mode,
);

function short(hash?: string | null): string {
  return hash ? `${hash.slice(0, 12)}…` : "—";
}
</script>

<template>
  <section
    v-if="fe"
    class="frg-exec-card"
    data-testid="frg-execution-card"
  >
    <header class="frg-exec-card__head">
      <h4 class="frg-exec-card__title">Fused Reserve — Execution Identity</h4>
      <span
        class="frg-exec-card__badge"
        :class="
          executionVerified
            ? 'frg-exec-card__badge--ok'
            : 'frg-exec-card__badge--warn'
        "
        data-testid="frg-execution-verdict"
      >
        {{ executionVerified ? "Verified execution" : "Unverified" }}
      </span>
    </header>

    <dl class="frg-exec-card__grid">
      <div class="frg-exec-card__row">
        <dt>Requested → Executed</dt>
        <dd data-testid="frg-execution-modes">
          <code>{{ fe.requested_mode }}</code>
          <span aria-hidden="true">→</span>
          <code>{{ fe.executed_mode }}</code>
          <span
            class="frg-exec-card__flag"
            :class="modesMatch ? 'is-ok' : 'is-warn'"
            >{{ modesMatch ? "match" : "mismatch" }}</span
          >
        </dd>
      </div>

      <div class="frg-exec-card__row">
        <dt>Topology</dt>
        <dd data-testid="frg-execution-topology">{{ fe.topology }}</dd>
      </div>

      <div class="frg-exec-card__row">
        <dt>Authority</dt>
        <dd>{{ fe.authority_owner }}</dd>
      </div>

      <div class="frg-exec-card__row">
        <dt>Executed core (read-back)</dt>
        <dd data-testid="frg-execution-core">
          <code>{{ fe.core_name ?? "—" }}</code>
          <span v-if="fe.core_output_domain"> / {{ fe.core_output_domain }}</span>
          <span v-if="fe.core_output_composition">
            ({{ fe.core_output_composition }})</span
          >
          <span
            class="frg-exec-card__flag"
            :class="fe.core_contract_verified ? 'is-ok' : 'is-warn'"
            >{{ fe.core_contract_verified ? "contract verified" : "unverified" }}</span
          >
        </dd>
      </div>

      <div class="frg-exec-card__row">
        <dt>Direct-fin authority</dt>
        <dd data-testid="frg-execution-fins">
          {{ fe.has_fin_cmd_direct ? "yes" : "no" }} —
          {{ fe.direct_fin_sample_count }} / {{ fe.gnc_sample_count }} ticks
        </dd>
      </div>

      <div class="frg-exec-card__row">
        <dt>Effective config hash</dt>
        <dd><code>{{ short(fe.frg_config_hash) }}</code></dd>
      </div>

      <div
        v-if="fe.reference_package_artifact_sha256"
        class="frg-exec-card__row"
      >
        <dt>Reference artifact</dt>
        <dd><code>{{ short(fe.reference_package_artifact_sha256) }}</code></dd>
      </div>
    </dl>

    <p class="frg-exec-card__note">
      Derived from the executed core and runner trace — not the request.
    </p>
  </section>
</template>

<style scoped>
.frg-exec-card {
  border: 1px solid var(--color-border, #2b3648);
  border-radius: 8px;
  padding: 0.75rem 1rem;
  background: var(--color-surface, #131a26);
}
.frg-exec-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
}
.frg-exec-card__title {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 600;
}
.frg-exec-card__badge {
  font-size: 0.72rem;
  font-weight: 600;
  padding: 0.1rem 0.5rem;
  border-radius: 999px;
  white-space: nowrap;
}
.frg-exec-card__badge--ok {
  background: rgba(34, 197, 94, 0.16);
  color: #22c55e;
}
.frg-exec-card__badge--warn {
  background: rgba(245, 158, 11, 0.16);
  color: #f59e0b;
}
.frg-exec-card__grid {
  display: grid;
  gap: 0.35rem;
  margin: 0;
}
.frg-exec-card__row {
  display: grid;
  grid-template-columns: minmax(9rem, 40%) 1fr;
  gap: 0.5rem;
  align-items: baseline;
}
.frg-exec-card__row dt {
  font-size: 0.75rem;
  color: var(--color-text-muted, #8ea0b5);
}
.frg-exec-card__row dd {
  margin: 0;
  font-size: 0.8rem;
}
.frg-exec-card__row code {
  font-size: 0.76rem;
}
.frg-exec-card__flag {
  margin-left: 0.4rem;
  font-size: 0.7rem;
  font-weight: 600;
}
.frg-exec-card__flag.is-ok {
  color: #22c55e;
}
.frg-exec-card__flag.is-warn {
  color: #f59e0b;
}
.frg-exec-card__note {
  margin: 0.5rem 0 0;
  font-size: 0.7rem;
  color: var(--color-text-muted, #8ea0b5);
  font-style: italic;
}
</style>
