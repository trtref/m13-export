<script setup lang="ts">
/**
 * ApprovalGate — the read-and-confirm seal that closes every stage.
 *
 * Design doctrine (DESIGN_VISION §6, §15.4):
 *   1. The artifact is **read** in full above this gate.
 *   2. The user **acknowledges** the read with a deliberate checkbox.
 *   3. The signature is computed (`hashArtifact` + `softSign`) and committed
 *      to `useDependenciesStore`, capturing every upstream hash as a pin.
 *   4. The next stage in `STAGES` is auto-unlocked and (optionally) navigated to.
 *
 * Behaviour:
 *   - If upstreams aren't all approved → blocked with a tooltip.
 *   - If artifact has been edited since last sign → label flips to "Re-sign".
 *   - Disabled while the async hash + sign roundtrip runs.
 */
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import {
  ChevronRight,
  Lock,
  ShieldCheck,
  AlertTriangle,
} from "lucide-vue-next";
import { STAGES, STAGE_BY_ID, type StageId } from "@/types/stages";
import type { ServerSignResult } from "@/lib/signResult";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { hashArtifact, softSign } from "@/lib/hash";
import * as approvalsApi from "@/api/approvals";
import { t } from "@/i18n/useI18n";

type ApprovableStageId = Exclude<StageId, "execution" | "burn">;

const props = defineProps<{
  /** Which stage's artifact is being approved. */
  stageId: ApprovableStageId;
  /**
   * The artifact payload to sign. Hashed with stable key-sorted JSON so
   * signature is independent of object key order.
   *
   * When ``serverSign`` is supplied this payload is still rendered in
   * the gate header (live ``payloadHash`` for the operator to compare),
   * but the *committed* hash is whatever the server returns from
   * ``serverSign`` — that becomes the canonical artifact id in the
   * audit chain.
   */
  payload: unknown;
  /** Display name shown next to the signature; defaults to "engineer". */
  signedBy?: string;
  /** Auto-navigate to the next stage after a successful sign. Default: true. */
  autoAdvance?: boolean;
  /** Page-number string written into the audit ledger (e.g. "1.9"). */
  pageNumber: string;
  /** Short human-readable summary saved with the audit entry. */
  summary: string;
  /**
   * Optional server-side seal hook. When provided the gate calls it
   * *before* committing the dependency-store entry, then uses the
   * returned canonical hash as the artifact id everywhere downstream
   * (audit row, soft signature, dependency pin).
   *
   * Returns a ``ServerSignResult``: on ``{ ok: true }`` the gate commits
   * the carried ``hash``; on ``{ ok: false }`` it aborts and surfaces the
   * carried ``reason`` verbatim (the backend's "draft incomplete —
   * missing: …" envelope, a 409 "already signed", or a real network
   * message). Pre-fix this returned ``string | null`` and collapsed every
   * failure into a single null, which the gate rendered as a misleading
   * "check connectivity" message — the precise reason (sitting in the
   * store's ``lastError``) never reached the operator. Rule #13 + #15.
   */
  serverSign?: (summary: string) => Promise<ServerSignResult>;
  /**
   * The serverSign hook also owns the approval decision and durable audit row.
   *
   * Used by Stage 1 vehicle signing, whose server endpoint atomically checks
   * approver authority, validates the stored draft, seals it, and writes the
   * single approval event. When true, this component must not submit a second
   * generic `/approvals` mutation for the same click.
   */
  serverOwnsApproval?: boolean;
  /**
   * J-R7.RULE50.1 — D5 founding closure (Rule #50 Workflow Gate
   * Content-Awareness).
   *
   * Optional content-aware validator the gate calls on every render
   * to decide whether the current `payload` is signable. Pre-fix
   * `canSign` only checked the upstream-approval chain + the
   * read-and-acknowledge checkbox + the payload hash — semantically
   * BLIND to whether the artifact was actually fit to sign. An
   * operator could «I have read it» a Stage 4 run that violated
   * max-Q + carried `gain_margin_db = 4.2 dB` (under Jackson §VII
   * 6 dB) and the gate would seal it. The signed verdict then
   * flowed into the DO-178C evidence chain as "PASS".
   *
   * The validator returns `{ ok: false, reason }` to block the
   * signature AND tell the operator WHY (Rule #13 fail-loud +
   * Rule #36 honest reason). When omitted the gate behaves
   * bit-exactly as pre-fix (backward compatible — no caller is
   * forced to add a validator immediately).
   *
   * Validators live in `web/src/lib/workflowGateValidator.ts` so
   * the page wiring is one import + one prop pass.
   *
   * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-001 Rule #50 Rule #13 Rule #36
   */
  validator?: (payload: unknown) => { ok: boolean; reason?: string };
  /**
   * J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency).
   *
   * When the stage being approved is `gnc`, this flag is the operator's
   * explicit acknowledgement that the GNC draft is partial. Forwarded
   * into the approval request body so the backend Rule #82 gate can
   * either accept the partial sign (true) or refuse with 422 (false).
   * Other stages ignore this field. Default: false.
   */
  acknowledgePartial?: boolean;
}>();

const emit = defineEmits<{
  signed: [{ stageId: ApprovableStageId; hash: string; signature: string }];
}>();

const router = useRouter();
const deps = useDependenciesStore();
const auth = useAuthStore();

const stageMeta = computed(() => STAGE_BY_ID[props.stageId]);
const stageTitle = computed(() =>
  t(`approvalGate.stageNames.${props.stageId}`),
);
const stageTitleForAck = computed(() => stageTitle.value.toLocaleLowerCase());
const artifactState = computed(() => deps.get(props.stageId));

const accessible = computed(() => deps.isAccessible(props.stageId));
const upstreams = computed(() => deps.upstreamOf(props.stageId));
const blockedUpstreams = computed(() =>
  upstreams.value.filter((u) => deps.statusOf(u) !== "approved"),
);
const containedStage = computed(() =>
  (["execution", "burn"] as readonly StageId[]).includes(props.stageId),
);

const acknowledged = ref(false);
const signing = ref(false);
const errorMessage = ref<string | null>(null);
const currentHash = ref<string | null>(null);

// Track whether the payload has changed since the last approval — flips the
// CTA label from "Sign & Continue" to "Re-sign".
const payloadHash = ref<string | null>(null);
watch(
  () => props.payload,
  async (next) => {
    payloadHash.value = await hashArtifact(next);
  },
  { immediate: true, deep: true },
);

const isApproved = computed(() => artifactState.value.status === "approved");
const isInvalidated = computed(
  () => artifactState.value.status === "invalidated",
);
// Stale = approved, but the payload has been edited since it was signed.
//
// Root-cause fix (Rule #15): this MUST compare the live client hash
// (`payloadHash`, `hashArtifact(props.payload)`) against the CLIENT hash
// captured at sign time (`signedPayloadHash`) — both produced by the same
// `stableStringify` SHA-256. The previous code compared `payloadHash`
// against `artifactState.contentHash`, which for a server-sealed stage is
// the SERVER's canonical hash (`_draft_hash` over the Pydantic record).
// Those two functions hash different objects and never agree, so the gate
// falsely flagged "payload changed" the instant any artifact was signed —
// then refused to let the operator act on it (the dead-end below). When no
// client baseline exists (older persisted approval, or no client hash was
// passed at sign time) we treat the artifact as NOT stale: an approved
// record with no baseline is trusted, not perpetually "changed".
const isStale = computed(
  () =>
    isApproved.value &&
    payloadHash.value !== null &&
    artifactState.value.signedPayloadHash !== null &&
    artifactState.value.signedPayloadHash !== payloadHash.value,
);

// Finding #3b (Rule #13) — once the gate seals via the server, the committed
// artifact id is the SERVER's canonical hash (`artifactState.contentHash`,
// set from `serverSign`'s return), NOT the in-browser `payloadHash`
// (stableStringify, which `onSign` notes can drift from the backend's
// key-sorted JSON hash). Show the sealed server hash after approval and a
// "live" client fingerprint before — labelled distinctly so the operator
// never reads the pre-sign client hash as the sealed id.
const displayHash = computed(() =>
  isApproved.value ? artifactState.value.contentHash : payloadHash.value,
);
const displayHashLabel = computed(() =>
  isApproved.value
    ? t("approvalGate.sealedHash")
    : t("approvalGate.liveFingerprint"),
);

function invalidationReasonDisplay(reason: string): string {
  if (reason === "vehicle approval revoked: backend record is not signed") {
    return t("approvalGate.invalidationReasons.vehicleBackendUnsigned");
  }
  return reason;
}

const ctaLabel = computed(() => {
  if (signing.value) return t("approvalGate.ctaSigning");
  if (isInvalidated.value) return t("approvalGate.ctaResign");
  if (isStale.value) return t("approvalGate.ctaResignChanged");
  if (isApproved.value) return t("approvalGate.ctaApproved");
  return t("approvalGate.ctaSign");
});

// J-R7.RULE50.1 — D5 closure. Content-aware validator result. The
// validator runs on every render so a change to the payload (e.g. the
// operator re-runs the sim + the verdict status flips from `failed`
// to `pass`) immediately re-evaluates the gate. When no `:validator`
// prop is supplied the gate behaves bit-exactly as pre-fix (an
// unconditional pass) — backward compat for the stages whose
// validators ship in later sessions.
const validatorResult = computed(() =>
  props.validator ? props.validator(props.payload) : { ok: true },
);
const validatorBlocked = computed(() => !validatorResult.value.ok);
const validatorReason = computed(() => validatorResult.value.reason ?? null);

// The gate is signable when it is unsigned/invalidated, OR when it is
// approved-but-stale (the operator edited the payload after signing and the
// CTA flipped to "Re-sign · payload changed"). The previous `!isApproved`
// guard made re-signing impossible the moment a stage was approved, so the
// "Re-sign" label promised an action its own enable-logic forbade — a
// dead-end. Re-signing a stale artifact is now reachable (Rule #16).
//
// J-R7.RULE50.1 — D5 founding closure. The 4 pre-fix predicates
// (no-signing-in-flight + upstream-accessible + acknowledged checkbox +
// payload hash present + not-already-approved-or-stale) are necessary
// but NOT sufficient: a run with a max-Q qualification violation can
// satisfy all 4 yet must not seal the certification chain. The
// content-aware validator (`validatorResult.value.ok`) gates the sign
// on the actual payload semantics — Jackson §VII margins, envelope
// violation flags, fidelity caveats. See `web/src/lib/workflowGateValidator.ts`
// for the per-stage validator implementations.
const canSign = computed(
  () =>
    !signing.value &&
    !containedStage.value &&
    accessible.value &&
    acknowledged.value &&
    payloadHash.value !== null &&
    (!isApproved.value || isStale.value) &&
    validatorResult.value.ok,
);

const nextStage = computed(() => {
  const idx = STAGES.findIndex((s) => s.id === props.stageId);
  return idx >= 0 && idx < STAGES.length - 1 ? STAGES[idx + 1] : null;
});

async function onSign() {
  if (containedStage.value) {
    errorMessage.value = "flight_execution_v2_contained";
    return;
  }
  if (!canSign.value) return;
  signing.value = true;
  errorMessage.value = null;
  try {
    if (props.serverOwnsApproval && !props.serverSign) {
      throw new Error("serverOwnsApproval requires a serverSign callback");
    }
    // ── Server seal (Phase 10.5 J-14.4) ─────────────────────────────────
    // When the parent supplies a ``serverSign`` callback we run it
    // first. The returned hash becomes the canonical artifact id —
    // dependency pin, audit row, soft signature all share it. This
    // closes the Vehicle/Mission gap where the draft was committed
    // locally before the server had a chance to canonicalise the JSON
    // (the backend strips timestamps + sorts keys before hashing,
    // which can drift from the in-browser ``stableStringify``).
    // `clientHash` is the in-browser fingerprint of exactly what we are
    // signing now. It becomes the stale-detection baseline (passed to
    // `signArtifact` below) so a future edit compares like-for-like. It is
    // captured BEFORE `serverSign` reassigns `hash` to the server's
    // canonical (non-comparable) hash.
    const clientHash = payloadHash.value ?? (await hashArtifact(props.payload));
    let hash = clientHash;
    if (props.serverSign) {
      const result = await props.serverSign(props.summary);
      if (!result.ok) {
        // The backend refused the seal — surface the EXACT reason it
        // gave (draft incomplete + the missing fields, "already signed",
        // a validation error, or a genuine connectivity failure) and
        // bail out without polluting the dependency store. Rule #13: the
        // failure is loud AND correctly diagnosed — no more blanket
        // "check connectivity" for a draft that is simply incomplete.
        errorMessage.value = result.reason;
        return;
      }
      hash = result.hash;
    }
    const signedBy = props.signedBy ?? auth.user?.username ?? "engineer";
    let signature = await softSign(hash, signedBy);

    if (props.serverOwnsApproval) {
      // The server seal already performed the role check, content validation,
      // freeze, and one durable approval append. A second generic approval
      // request would recreate the duplicate-row/non-atomic Stage-1 bug.
      deps.commitArtifact(props.stageId, hash);
      deps.signArtifact(props.stageId, signedBy, signature, clientHash);
      currentHash.value = hash;
      acknowledged.value = false;
      emit("signed", { stageId: props.stageId, hash, signature });
      if ((props.autoAdvance ?? true) && nextStage.value) {
        router.push({ name: nextStage.value.routeName });
      }
      return;
    }

    // ── Strong-auth path (DAL ≥ B — backend-first per Rule #3) ──────────
    // Pre-J-R7.8.4 this used a try/catch that swallowed approval-API
    // failures and fell back to a "local-only" sign + best-effort
    // audit append. That violated:
    //
    //   • Rule #3  — DAL ≥ B requires sync confirm with backend.
    //   • Rule #13 — fail-loud, no silent fallback.
    //
    // The user-visible symptom: "Signed ✓" appeared in the dependency
    // store while the backend had no audit row — pure governance
    // theatre. Every active stage this gate fronts (vehicle, mission, gnc,
    // simulate, verify, hardware, validate) is DAL ≥ B; none of
    // them tolerate optimistic local commit.
    //
    // New contract: any backend rejection / network error throws into
    // the outer catch, errorMessage is surfaced to the operator, the
    // dependency store stays untouched, and there is no auto-advance.
    // The operator must reconnect or fix the rejection and retry.
    //
    const challenge = await approvalsApi.requestChallenge({
      stageId: props.stageId,
      pageNumber: props.pageNumber,
      artifactHash: hash,
      summary: props.summary,
      verdictSnapshot: props.payload,
      acknowledgePartial: props.acknowledgePartial ?? false,
    });
    // The dependency store retains the server-attested proof, not the old
    // deterministic browser hash. The backend verifies this Ed25519 intent
    // against every field below before recording approval.
    signature = challenge.assertion;
    const req: approvalsApi.ApprovalRequest = {
      stageId: props.stageId,
      pageNumber: props.pageNumber,
      challenge: challenge.challenge,
      assertion: signature,
      artifactHash: hash,
      summary: props.summary,
      // J-R7.RULE50.1 — D5 backend mirror. Ship the payload as the
      // server-side `verdictSnapshot` so the Rule #50 validator can
      // re-run against the same object the frontend gate validated.
      // Sent for every stage so the server has the full context;
      // unused stages ignore it. JSON-serialisable by construction
      // (every store .draft is plain data) — no Vue refs, no proxies
      // (Rule #31 §L1 anti-pattern category 1 already guards this).
      verdictSnapshot: props.payload,
      // J-R7.RULE82.GNC — forward the operator's explicit partial-sign
      // acknowledgement so the backend Rule #82 gate can accept or
      // refuse. Only read when stageId='gnc'; other stages ignore it.
      acknowledgePartial: props.acknowledgePartial ?? false,
    };
    await approvalsApi.submitApproval(req);

    // Backend confirmed. Now — and only now — pin the
    // dependency store and emit the signed event.
    deps.commitArtifact(props.stageId, hash);
    deps.signArtifact(props.stageId, signedBy, signature, clientHash);
    currentHash.value = hash;
    // Re-signing must require a fresh acknowledgment — drop the tick so a
    // later "Re-sign · payload changed" cannot be one-clicked on a stale
    // checkbox.
    acknowledged.value = false;
    emit("signed", { stageId: props.stageId, hash, signature });

    if ((props.autoAdvance ?? true) && nextStage.value) {
      router.push({ name: nextStage.value.routeName });
    }
  } catch (err) {
    // Rule #13 — surface the full failure to the operator, do not
    // silently degrade. The dependency store is intentionally not
    // touched; "approved" status only appears after a confirmed
    // backend round-trip.
    const e = err as Error & { response?: { data?: { detail?: unknown } } };
    const detail = e.response?.data?.detail;
    errorMessage.value =
      typeof detail === "string" && detail.length > 0
        ? t("approvalGate.signRejected", { detail })
        : t("approvalGate.signFailed", { msg: e.message ?? String(err) });
  } finally {
    signing.value = false;
  }
}

function shortHash(h: string | null): string {
  if (!h) return "—";
  return `${h.slice(0, 6)}…${h.slice(-4)}`;
}

</script>

<template>
  <section
    class="rounded-2xl border border-line bg-graphite-surface/40 p-7"
    :aria-label="t('approvalGate.aria')"
  >
    <!-- Header row -->
    <div class="flex items-start justify-between gap-6">
      <div class="space-y-2">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <span>{{ t("approvalGate.gateLabel") }}</span>
          <span class="opacity-40">·</span>
          <span>{{ stageTitle }}</span>
        </div>
        <h3
          class="font-display text-lg font-medium tracking-tight text-text-primary"
        >
          {{ t("approvalGate.readThenSign") }}
        </h3>
        <p
          class="max-w-xl text-2xs font-light leading-relaxed text-text-secondary"
        >
          {{ t("approvalGate.blurb") }}
        </p>
      </div>

      <!-- Status badge -->
      <div
        class="flex shrink-0 items-center gap-2 rounded-full border px-3 py-1.5 text-2xs"
        :class="
          isApproved
            ? 'border-success/30 bg-success/[0.08] text-success'
            : isInvalidated
              ? 'border-warning/30 bg-warning/[0.08] text-warning'
              : !accessible
                ? 'border-line text-text-muted'
                : 'border-line text-text-secondary'
        "
      >
        <ShieldCheck v-if="isApproved" :size="12" :stroke-width="1.6" />
        <AlertTriangle
          v-else-if="isInvalidated"
          :size="12"
          :stroke-width="1.6"
        />
        <Lock v-else-if="!accessible" :size="12" :stroke-width="1.6" />
        <span class="h-1.5 w-1.5 rounded-full bg-current" v-else />
        <span>{{
          isApproved
            ? t("approvalGate.statusSigned")
            : isInvalidated
              ? t("approvalGate.statusInvalidated")
              : !accessible
                ? t("approvalGate.statusLocked")
                : t("approvalGate.statusUnsigned")
        }}</span>
      </div>
    </div>

    <!-- Upstream block warning -->
    <div
      v-if="!accessible && blockedUpstreams.length > 0"
      class="mt-6 rounded-md border border-line bg-graphite-deeper/60 p-4"
    >
      <div class="text-2xs text-text-muted">
        {{ t("approvalGate.blockedBy") }}
      </div>
      <ul class="mt-2 space-y-1 text-2xs text-text-secondary">
        <li
          v-for="u in blockedUpstreams"
          :key="u"
          class="flex items-center gap-2"
        >
          <Lock :size="11" :stroke-width="1.6" class="text-text-muted" />
          <span>
            {{ STAGE_BY_ID[u].title }} —
            <span class="text-text-muted">{{ deps.statusOf(u) }}</span>
          </span>
        </li>
      </ul>
    </div>

    <!-- Invalidation reason -->
    <div
      v-if="isInvalidated && artifactState.invalidationReason"
      class="mt-6 rounded-md border border-warning/30 bg-warning/[0.06] p-4 text-2xs text-warning"
    >
      <div class="text-2xs">{{ t("approvalGate.revalidationRequired") }}</div>
      <p class="mt-1.5 leading-relaxed text-warning/85">
        {{ invalidationReasonDisplay(artifactState.invalidationReason) }}
      </p>
    </div>

    <!--
      J-R7.RULE50.1 — D5 founding closure (Rule #50 Workflow Gate
      Content-Awareness). When a `:validator` prop was supplied AND
      it rejects the payload, the gate surfaces the specific reason
      so the operator knows EXACTLY which rule blocks the sign. The
      CTA itself is already disabled via `canSign` — the banner is
      additive: it explains WHY the disable fired so the operator
      can fix the underlying problem (re-tune controller, re-run
      after raising the envelope, switch off the LOS-truth caveat,
      …) instead of guessing.

      Pre-fix the gate sealed with no banner. The text rendered now
      is the validator's own `reason` string — a single sentence the
      operator can act on. Rule #13 fail-loud extended to the
      operator surface.
    -->
    <div
      v-if="validatorBlocked"
      class="mt-6 rounded-md border border-danger/30 bg-danger/[0.06] p-4 text-2xs text-danger"
      data-testid="approval-gate-validator-block"
    >
      <div class="flex items-start gap-2">
        <AlertTriangle :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
        <div>
          <div class="font-medium">
            {{ t("approvalGate.blockedByContentRule") }}
          </div>
          <p
            class="mt-1.5 leading-relaxed text-danger/85"
            data-testid="approval-gate-validator-reason"
          >
            {{ validatorReason ?? t("approvalGate.payloadFailedGate") }}
          </p>
        </div>
      </div>
    </div>

    <!-- Hash row -->
    <dl class="mt-6 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
      <div>
        <dt class="text-2xs text-text-muted">
          {{ t("approvalGate.colStage") }}
        </dt>
        <dd class="mt-1 font-mono text-2xs text-text-primary">
          {{ String(stageMeta.number).padStart(2, "0") }} / {{ stageTitle }}
        </dd>
      </div>
      <div>
        <dt class="text-2xs text-text-muted">{{ displayHashLabel }}</dt>
        <dd class="mt-1 font-mono text-2xs tabular-nums text-text-primary">
          {{ shortHash(displayHash) }}
        </dd>
      </div>
      <div>
        <dt class="text-2xs text-text-muted">
          {{ t("approvalGate.signedAt") }}
        </dt>
        <dd class="mt-1 font-mono text-2xs text-text-primary">
          {{ artifactState.approvedAt?.slice(0, 19).replace("T", " ") ?? "—" }}
        </dd>
      </div>
      <div>
        <dt class="text-2xs text-text-muted">
          {{ t("approvalGate.signedByLabel") }}
        </dt>
        <dd
          class="mt-1 font-mono text-2xs text-text-primary"
          data-testid="approval-gate-signed-by"
        >
          {{
            artifactState.approvedAt ? (artifactState.approvedBy ?? "—") : "—"
          }}
        </dd>
      </div>
    </dl>

    <!-- Hairline -->
    <div class="my-7 h-px bg-line" />

    <!-- Acknowledge + Sign -->
    <div
      class="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between"
    >
      <label
        class="flex max-w-md cursor-pointer items-start gap-3 text-2xs leading-relaxed text-text-secondary"
        :class="
          !accessible || (isApproved && !isStale)
            ? 'cursor-not-allowed opacity-50'
            : ''
        "
      >
        <input
          v-model="acknowledged"
          type="checkbox"
          :disabled="!accessible || (isApproved && !isStale)"
          class="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-accent disabled:cursor-not-allowed"
        />
        <span>
          {{ t("approvalGate.ackText", { stage: stageTitleForAck }) }}
        </span>
      </label>

      <button
        class="group inline-flex shrink-0 items-center gap-2.5 self-start rounded-full bg-text-primary px-6 py-3 text-sm font-medium tracking-tight text-graphite-deeper shadow-[0_4px_18px_rgba(255,255,255,0.06)] transition-shadow duration-300 ease-aerospace hover:shadow-[0_8px_28px_rgba(255,255,255,0.14)] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none disabled:hover:shadow-none"
        :disabled="!canSign"
        @click="onSign"
      >
        <ShieldCheck :size="14" :stroke-width="1.8" />
        <span>{{ ctaLabel }}</span>
        <ChevronRight
          v-if="canSign"
          :size="14"
          :stroke-width="1.8"
          class="transition-transform duration-300 group-hover:translate-x-0.5"
        />
      </button>
    </div>

    <!-- Error -->
    <div
      v-if="errorMessage"
      class="mt-5 rounded-md border border-danger/30 bg-danger/[0.06] p-3 font-mono text-3xs text-danger"
    >
      {{ errorMessage }}
    </div>

  </section>
</template>
