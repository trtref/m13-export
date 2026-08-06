<!--
  J-CAT-VALIDATION (2026-06-21) — Aerodynamic-override validation panel.

  Renders the 3-tier output of `validateAeroOverride` (CA/CN/CM grid) as
  a single banner + collapsible issue lists, mirroring the style of
  CatalogDataStatusPanel so Page 1.5 reads as one visual idiom.

  Pure presentation — receives the validation result via prop. Does NOT
  re-run the validator; that lives on the parent so the same `result`
  drives both this panel and the save-button gate (single source of
  truth, no double computation, no risk of drift between displayed
  state and gating state).

  Banner colour:
    - GREEN   tier1=0, tier2=0, tier3=0 — clean override
    - BLUE    tier1=0, tier2=0, tier3>0 — advisories only
    - YELLOW  tier1=0, tier2>0 — warnings, save still allowed
    - RED     tier1>0 — save BLOCKED

  Each issue row is keyed by `key + machIdx + alphaIdx + channel` so
  Vue's diff handles re-validation without flicker.
-->
<script setup lang="ts">
import { computed, ref } from "vue";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Info,
  ShieldCheck,
  XCircle,
} from "lucide-vue-next";

import { useI18n } from "@/i18n/useI18n";
import type {
  AeroIssue,
  AeroIssueTier,
  AeroValidationResult,
} from "@/lib/aero/aeroOverrideValidator";

const props = defineProps<{
  result: AeroValidationResult;
}>();

const { t } = useI18n();

const tier1Open = ref<boolean>(true); // errors visible by default
const tier2Open = ref<boolean>(false);
const tier3Open = ref<boolean>(false);
const diffOpen = ref<boolean>(false);

const tier1 = computed<AeroIssue[]>(() =>
  props.result.issues.filter((i) => i.tier === "tier1"),
);
const tier2 = computed<AeroIssue[]>(() =>
  props.result.issues.filter((i) => i.tier === "tier2"),
);
const tier3 = computed<AeroIssue[]>(() =>
  props.result.issues.filter((i) => i.tier === "tier3"),
);

type BannerKind = "green" | "blue" | "yellow" | "red";

const bannerKind = computed<BannerKind>(() => {
  if (props.result.summary.tier1Count > 0) return "red";
  if (props.result.summary.tier2Count > 0) return "yellow";
  if (props.result.summary.tier3Count > 0) return "blue";
  return "green";
});

const bannerTheme = computed(() => {
  switch (bannerKind.value) {
    case "red":
      return {
        Icon: XCircle,
        border: "border-red-500/40",
        bg: "bg-red-500/[0.05]",
        iconCls: "text-red-500",
        title: t("aeroValidation.bannerRed"),
      };
    case "yellow":
      return {
        Icon: AlertTriangle,
        border: "border-amber-500/40",
        bg: "bg-amber-500/[0.05]",
        iconCls: "text-amber-500",
        title: t("aeroValidation.bannerYellow"),
      };
    case "blue":
      return {
        Icon: Info,
        border: "border-sky-500/40",
        bg: "bg-sky-500/[0.05]",
        iconCls: "text-sky-500",
        title: t("aeroValidation.bannerBlue"),
      };
    default:
      return {
        Icon: ShieldCheck,
        border: "border-emerald-500/40",
        bg: "bg-emerald-500/[0.05]",
        iconCls: "text-emerald-500",
        title: t("aeroValidation.bannerGreen"),
      };
  }
});

// Numeric formatting helpers — keep all locale-aware formatting in the
// component, not the validator (which stays pure / framework-free).
function fmt(n: unknown, digits = 3): string {
  if (typeof n !== "number" || !Number.isFinite(n)) return String(n);
  // Use a small fixed digit count so axis values + coefficients read
  // consistently across rows.
  const abs = Math.abs(n);
  if (abs !== 0 && (abs < 1e-3 || abs >= 1e4)) return n.toExponential(2);
  return n.toFixed(digits);
}

function fmtPercent(frac: unknown): string {
  if (typeof frac !== "number" || !Number.isFinite(frac)) return String(frac);
  return `${(frac * 100).toFixed(1)}%`;
}

function issueParams(issue: AeroIssue): Record<string, string> {
  // Flatten params into pre-formatted strings — the i18n layer only does
  // string substitution.
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(issue.params)) {
    if (k.toLowerCase().includes("frac") || k === "threshold") {
      out[k] = fmtPercent(v as number);
    } else if (typeof v === "number") {
      out[k] = fmt(v);
    } else {
      out[k] = String(v);
    }
  }
  return out;
}

function issueLabel(issue: AeroIssue): string {
  return t(`aeroValidation.issues.${issue.key}`, issueParams(issue));
}

function tierToggle(tier: AeroIssueTier): void {
  if (tier === "tier1") tier1Open.value = !tier1Open.value;
  if (tier === "tier2") tier2Open.value = !tier2Open.value;
  if (tier === "tier3") tier3Open.value = !tier3Open.value;
}

function tierOpen(tier: AeroIssueTier): boolean {
  if (tier === "tier1") return tier1Open.value;
  if (tier === "tier2") return tier2Open.value;
  return tier3Open.value;
}

function locationLabel(issue: AeroIssue): string {
  if (issue.machIdx === undefined && issue.alphaIdx === undefined) return "";
  const m = issue.params.mach ?? issue.params.machHigh ?? issue.params.machLow;
  const a =
    issue.params.alpha ??
    issue.params.alphaPos ??
    issue.params.alphaHigh ??
    issue.params.alphaLow;
  const mPart = m !== undefined ? `M=${fmt(m as number)}` : "";
  const aPart = a !== undefined ? `α=${fmt(a as number)}°` : "";
  return [mPart, aPart].filter(Boolean).join("  ·  ");
}
</script>

<template>
  <section
    class="rounded-lg border p-3"
    :class="[bannerTheme.border, bannerTheme.bg]"
    data-testid="aero-validation-panel"
    :data-banner-kind="bannerKind"
    aria-labelledby="aero-validation-title"
  >
    <!-- Banner ─────────────────────────────────────────────────── -->
    <div class="flex items-start gap-3">
      <component
        :is="bannerTheme.Icon"
        :size="18"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0"
        :class="bannerTheme.iconCls"
      />
      <div class="flex-1 space-y-2">
        <h3
          id="aero-validation-title"
          class="font-display text-sm font-medium"
          :class="bannerTheme.iconCls"
          data-testid="aero-validation-title"
        >
          {{ bannerTheme.title }}
        </h3>

        <!-- Tier chips ─────────────────────────────────────────── -->
        <div class="flex flex-wrap items-center gap-2">
          <span
            class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
            :class="
              result.summary.tier1Count > 0
                ? 'border-red-500/40 bg-red-500/[0.1] text-red-500'
                : 'border-line bg-graphite-surface/30 text-text-secondary'
            "
            data-testid="aero-validation-chip-tier1"
          >
            <XCircle :size="10" :stroke-width="1.8" />
            {{
              t("aeroValidation.chipErrors", {
                n: result.summary.tier1Count,
              })
            }}
          </span>
          <span
            class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
            :class="
              result.summary.tier2Count > 0
                ? 'border-amber-500/40 bg-amber-500/[0.1] text-amber-500'
                : 'border-line bg-graphite-surface/30 text-text-secondary'
            "
            data-testid="aero-validation-chip-tier2"
          >
            <AlertTriangle :size="10" :stroke-width="1.8" />
            {{
              t("aeroValidation.chipWarnings", {
                n: result.summary.tier2Count,
              })
            }}
          </span>
          <span
            class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
            :class="
              result.summary.tier3Count > 0
                ? 'border-sky-500/40 bg-sky-500/[0.1] text-sky-500'
                : 'border-line bg-graphite-surface/30 text-text-secondary'
            "
            data-testid="aero-validation-chip-tier3"
          >
            <Info :size="10" :stroke-width="1.8" />
            {{
              t("aeroValidation.chipAdvisories", {
                n: result.summary.tier3Count,
              })
            }}
          </span>
          <span
            v-if="result.cellDiff.length > 0"
            class="inline-flex items-center gap-1.5 rounded border border-line bg-graphite-surface/30 px-2.5 py-1 font-mono text-3xs uppercase tracking-wider text-text-secondary"
            data-testid="aero-validation-chip-diff"
          >
            <CheckCircle2 :size="10" :stroke-width="1.8" />
            {{
              t("aeroValidation.chipDiff", {
                cells: result.summary.modifiedCells,
                max: fmtPercent(result.summary.maxAbsDeltaFrac),
              })
            }}
          </span>
        </div>

        <p
          v-if="result.blockSave"
          class="text-xs leading-relaxed text-red-400"
          data-testid="aero-validation-block-notice"
        >
          {{ t("aeroValidation.blockSaveNotice") }}
        </p>
      </div>
    </div>

    <!-- Tier 1 ──────────────────────────────────────────────────── -->
    <div
      v-if="tier1.length > 0"
      class="mt-3 border-t border-red-500/30 pt-3"
      data-testid="aero-validation-tier1-section"
    >
      <button
        type="button"
        class="flex w-full items-center justify-between text-2xs font-medium uppercase tracking-wider text-red-500"
        data-testid="aero-validation-tier1-toggle"
        @click="tierToggle('tier1')"
      >
        <span>{{ t("aeroValidation.tier1Heading", { n: tier1.length }) }}</span>
        <component
          :is="tierOpen('tier1') ? ChevronUp : ChevronDown"
          :size="12"
          :stroke-width="2"
        />
      </button>
      <ul
        v-if="tierOpen('tier1')"
        class="mt-2 space-y-1.5 text-2xs leading-relaxed text-text-primary"
        data-testid="aero-validation-tier1-list"
      >
        <li
          v-for="(iss, idx) in tier1"
          :key="`t1-${iss.key}-${iss.channel}-${iss.machIdx ?? 'g'}-${iss.alphaIdx ?? 'g'}-${idx}`"
          class="flex items-start gap-2"
          :data-testid="`aero-validation-tier1-item-${iss.key}`"
        >
          <XCircle
            :size="12"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0 text-red-500"
          />
          <div class="flex-1">
            <div>{{ issueLabel(iss) }}</div>
            <div
              v-if="locationLabel(iss)"
              class="font-mono text-3xs text-text-secondary"
            >
              {{ locationLabel(iss) }}
              ·
              {{ t(`aeroValidation.channels.${iss.channel}`) }}
            </div>
          </div>
        </li>
      </ul>
    </div>

    <!-- Tier 2 ──────────────────────────────────────────────────── -->
    <div
      v-if="tier2.length > 0"
      class="mt-3 border-t border-amber-500/30 pt-3"
      data-testid="aero-validation-tier2-section"
    >
      <button
        type="button"
        class="flex w-full items-center justify-between text-2xs font-medium uppercase tracking-wider text-amber-500"
        data-testid="aero-validation-tier2-toggle"
        @click="tierToggle('tier2')"
      >
        <span>{{ t("aeroValidation.tier2Heading", { n: tier2.length }) }}</span>
        <component
          :is="tierOpen('tier2') ? ChevronUp : ChevronDown"
          :size="12"
          :stroke-width="2"
        />
      </button>
      <ul
        v-if="tierOpen('tier2')"
        class="mt-2 space-y-1.5 text-2xs leading-relaxed text-text-primary"
        data-testid="aero-validation-tier2-list"
      >
        <li
          v-for="(iss, idx) in tier2"
          :key="`t2-${iss.key}-${iss.channel}-${iss.machIdx ?? 'g'}-${iss.alphaIdx ?? 'g'}-${idx}`"
          class="flex items-start gap-2"
          :data-testid="`aero-validation-tier2-item-${iss.key}`"
        >
          <AlertTriangle
            :size="12"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0 text-amber-500"
          />
          <div class="flex-1">
            <div>{{ issueLabel(iss) }}</div>
            <div
              v-if="locationLabel(iss)"
              class="font-mono text-3xs text-text-secondary"
            >
              {{ locationLabel(iss) }}
              ·
              {{ t(`aeroValidation.channels.${iss.channel}`) }}
            </div>
          </div>
        </li>
      </ul>
    </div>

    <!-- Tier 3 ──────────────────────────────────────────────────── -->
    <div
      v-if="tier3.length > 0"
      class="mt-3 border-t border-sky-500/30 pt-3"
      data-testid="aero-validation-tier3-section"
    >
      <button
        type="button"
        class="flex w-full items-center justify-between text-2xs font-medium uppercase tracking-wider text-sky-500"
        data-testid="aero-validation-tier3-toggle"
        @click="tierToggle('tier3')"
      >
        <span>{{ t("aeroValidation.tier3Heading", { n: tier3.length }) }}</span>
        <component
          :is="tierOpen('tier3') ? ChevronUp : ChevronDown"
          :size="12"
          :stroke-width="2"
        />
      </button>
      <ul
        v-if="tierOpen('tier3')"
        class="mt-2 space-y-1.5 text-2xs leading-relaxed text-text-primary"
        data-testid="aero-validation-tier3-list"
      >
        <li
          v-for="(iss, idx) in tier3"
          :key="`t3-${iss.key}-${iss.channel}-${iss.machIdx ?? 'g'}-${iss.alphaIdx ?? 'g'}-${idx}`"
          class="flex items-start gap-2"
          :data-testid="`aero-validation-tier3-item-${iss.key}`"
        >
          <Info
            :size="12"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0 text-sky-500"
          />
          <div class="flex-1">
            <div>{{ issueLabel(iss) }}</div>
            <div
              v-if="locationLabel(iss)"
              class="font-mono text-3xs text-text-secondary"
            >
              {{ locationLabel(iss) }}
              ·
              {{ t(`aeroValidation.channels.${iss.channel}`) }}
            </div>
          </div>
        </li>
      </ul>
    </div>

    <!-- Diff summary (only when there's a baseline diff) ──────────── -->
    <div
      v-if="result.cellDiff.length > 0"
      class="mt-3 border-t border-line/40 pt-3"
      data-testid="aero-validation-diff-section"
    >
      <button
        type="button"
        class="flex w-full items-center justify-between text-2xs font-medium uppercase tracking-wider text-text-secondary"
        data-testid="aero-validation-diff-toggle"
        @click="diffOpen = !diffOpen"
      >
        <span>
          {{
            t("aeroValidation.diffHeading", {
              cells: result.summary.modifiedCells,
              ca: result.summary.channelCounts.ca,
              cn: result.summary.channelCounts.cn,
              cm: result.summary.channelCounts.cm,
            })
          }}
        </span>
        <component
          :is="diffOpen ? ChevronUp : ChevronDown"
          :size="12"
          :stroke-width="2"
        />
      </button>
      <ul
        v-if="diffOpen"
        class="mt-2 max-h-48 space-y-1 overflow-y-auto font-mono text-3xs"
        data-testid="aero-validation-diff-list"
      >
        <li
          v-for="(d, idx) in result.cellDiff"
          :key="`d-${d.channel}-${d.machIdx}-${d.alphaIdx}-${idx}`"
          class="flex items-center justify-between gap-2 rounded border border-line/30 px-2 py-1"
        >
          <span class="text-text-secondary">
            {{ t(`aeroValidation.channels.${d.channel}`) }}
            ·
            M={{ fmt(d.mach) }} α={{ fmt(d.alphaDeg) }}°
          </span>
          <span class="text-text-primary">
            {{ fmt(d.baseline) }} → {{ fmt(d.override) }}
          </span>
          <span
            class="font-medium"
            :class="
              Math.abs(d.deltaFrac) > 0.5
                ? 'text-amber-500'
                : 'text-text-secondary'
            "
          >
            {{ d.deltaFrac >= 0 ? "+" : "" }}{{ fmtPercent(d.deltaFrac) }}
          </span>
        </li>
      </ul>
    </div>
  </section>
</template>
