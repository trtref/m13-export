<script setup lang="ts">
/**
 * J-R7.21.15 — Launcher archetype 10-card picker (Page 2.3).
 *
 * Renders the 10 canonical launcher archetypes registered by
 * `JIHAD_REGISTER_LAUNCHER` in
 * `core_cpp/src/sim/launchers/launcher_registrations.cpp` and exposed
 * via the v2.1 schema endpoint (`GET /api/schema/v2_1_launcher`). The
 * card order mirrors `LAUNCHER_ARCHETYPES` in `web/src/types/rocket.ts`,
 * which is byte-identical to the C++ registry order — selecting a card
 * writes the canonical id straight to `mission.draft.launchMode.
 * launcher_type`.
 *
 * Rule #18 (Physics-Architecture Coupling) hook
 * ----------------------------------------------
 * The optional `disabled` Set lets a parent gray out archetypes a
 * specific rocket cannot use — e.g. a Stinger should not pick `tower`,
 * an SLV should not pick `tube`. The actual `meta.applicable_launcher_types`
 * declaration arrives in J-R7.21.19 (Phase E reviewer pass); this prop is
 * pre-wired so the filter "just works" the moment that data lands.
 *
 * Backend SSOT
 * ------------
 * Every archetype shown here is also registered with the runtime C++
 * registry, which means the per-archetype JSON Schema (consumed by the
 * J-R7.21.16 form generator) is fetchable through
 * `jihad_py.launchers.list()`. The wizard never invents archetype names.
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-TAX-001
 * @see /api/schema/v2_1_launcher (J-R7.21.13)
 * @see web/src/types/rocket.ts::LAUNCHER_ARCHETYPES (J-R7.21.14)
 */
import { computed } from "vue";
import {
  Wind,
  Move,
  CircleDashed,
  ArrowUpFromLine,
  Container,
  Building2,
  Truck,
  Building,
  Plane,
  PlaneTakeoff,
  CheckCircle2,
  CircleSlash2,
} from "lucide-vue-next";

import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from "@/types/rocket";
import { useI18n } from "@/i18n/useI18n";

const { t } = useI18n();

interface ArchetypeCard {
  value: LauncherArchetype;
  title: string;
  hint: string;
  icon: unknown;
}

/**
 * Card metadata — display name + one-line hint per archetype. Matches
 * the LAUNCHER_TAXONOMY §5.2 (LAUNCH_PLATFORM_PLAN.md) descriptions and
 * the BASELINE_REGISTRY anchor for each archetype. The `value` id and
 * `icon` stay literal (cross-language SSOT + the source-text spec asserts
 * `value: '<id>'` byte-identity); only the display `title`/`hint` flow
 * through `t()` (J-I18N.COMPONENTS wave 13 — `launcherTax` namespace).
 */
const CARDS = computed<ArchetypeCard[]>(() => [
  {
    value: "free_body",
    title: t("launcherTax.freeBodyTitle"),
    hint: t("launcherTax.freeBodyHint"),
    icon: Wind,
  },
  {
    value: "rail",
    title: t("launcherTax.railTitle"),
    hint: t("launcherTax.railHint"),
    icon: Move,
  },
  {
    value: "tube",
    title: t("launcherTax.tubeTitle"),
    hint: t("launcherTax.tubeHint"),
    icon: CircleDashed,
  },
  {
    value: "soft_tube",
    title: t("launcherTax.softTubeTitle"),
    hint: t("launcherTax.softTubeHint"),
    icon: ArrowUpFromLine,
  },
  {
    value: "canister_vls",
    title: t("launcherTax.canisterVlsTitle"),
    hint: t("launcherTax.canisterVlsHint"),
    icon: Container,
  },
  {
    value: "silo",
    title: t("launcherTax.siloTitle"),
    hint: t("launcherTax.siloHint"),
    icon: Building2,
  },
  {
    value: "tel",
    title: t("launcherTax.telTitle"),
    hint: t("launcherTax.telHint"),
    icon: Truck,
  },
  {
    value: "tower",
    title: t("launcherTax.towerTitle"),
    hint: t("launcherTax.towerHint"),
    icon: Building,
  },
  {
    value: "aircraft_pylon",
    title: t("launcherTax.aircraftPylonTitle"),
    hint: t("launcherTax.aircraftPylonHint"),
    icon: Plane,
  },
  {
    value: "aircraft_rail",
    title: t("launcherTax.aircraftRailTitle"),
    hint: t("launcherTax.aircraftRailHint"),
    icon: PlaneTakeoff,
  },
]);

const props = withDefaults(
  defineProps<{
    /** Currently selected archetype, or null while the user hasn't chosen yet. */
    selected: LauncherArchetype | null;
    /**
     * Set of archetypes the rocket cannot use (Rule #18 hook).
     * Empty by default; J-R7.21.19 populates it from
     * `meta.applicable_launcher_types`.
     */
    disabled?: Set<LauncherArchetype>;
    /** Archetypes recommended by the selected rocket catalog, if known. */
    recommended?: Set<LauncherArchetype>;
    /** Tooltip for disabled cards (defaults to a generic message). */
    disabledTooltip?: string;
    /** Disabled because the parent surface is read-only, not because the card is unavailable. */
    readOnlyDisabled?: boolean;
  }>(),
  {
    disabled: () => new Set<LauncherArchetype>(),
    recommended: () => new Set<LauncherArchetype>(),
    disabledTooltip: "This rocket cannot use this launcher (Rule #18).",
    readOnlyDisabled: false,
  },
);

const emit = defineEmits<{
  select: [value: LauncherArchetype];
}>();

/**
 * Card list — frozen by the import order on `LAUNCHER_ARCHETYPES`. A
 * mismatch between the canonical tuple and the metadata table is a
 * compile-time bug (the test
 * `web/tests/unit/launcher_type_picker.spec.ts` re-asserts byte-identity
 * at runtime).
 */
const cards = computed<ArchetypeCard[]>(() => {
  return LAUNCHER_ARCHETYPES.map((id) => {
    const card = CARDS.value.find((c) => c.value === id);
    if (!card) {
      throw new Error(
        `LauncherTypePicker: missing card metadata for archetype "${id}". ` +
          "Order tuple in `web/src/types/rocket.ts` must match CARDS in " +
          "this file.",
      );
    }
    return card;
  });
});

function onSelect(value: LauncherArchetype) {
  if (props.disabled.has(value)) return;
  emit("select", value);
}
</script>

<template>
  <div
    class="space-y-3"
    role="radiogroup"
    :aria-label="t('launcherTax.aria')"
    data-testid="launcher-type-picker"
  >
    <ul class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
      <li
        v-for="card in cards"
        :key="card.value"
      >
        <button
          type="button"
          role="radio"
          :aria-checked="selected === card.value"
          :aria-disabled="disabled.has(card.value)"
          :disabled="disabled.has(card.value)"
          :title="disabled.has(card.value) ? disabledTooltip : undefined"
          :data-testid="'launcher-card-' + card.value"
          :data-state="
            selected === card.value
              ? 'selected'
              : disabled.has(card.value)
                ? readOnlyDisabled
                  ? 'read-only'
                  : 'disabled'
                : recommended.has(card.value)
                  ? 'recommended'
                  : 'compatible'
          "
          class="group relative flex min-h-[9rem] w-full flex-col items-start gap-2.5 overflow-hidden rounded-lg border px-4 py-4 text-left transition-all duration-200"
          :class="
            selected === card.value
              ? disabled.has(card.value)
                ? readOnlyDisabled
                  ? 'cursor-not-allowed border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_30px_rgba(79,184,214,0.22)]'
                  : 'cursor-not-allowed border-accent/80 bg-gradient-to-b from-accent/[0.12] to-accent/[0.035] ring-2 ring-accent/45 opacity-90 shadow-none'
                : 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_30px_rgba(79,184,214,0.22)]'
              : disabled.has(card.value)
                ? readOnlyDisabled
                  ? 'cursor-not-allowed border-line/90 bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.24)] hover:border-line/90'
                  : 'cursor-not-allowed border-line/60 bg-graphite-deeper/30 opacity-60 grayscale shadow-none hover:border-line/60'
                : recommended.has(card.value)
                  ? 'border-accent/50 bg-gradient-to-b from-accent/[0.09] to-graphite-surface/25 shadow-[inset_0_1px_0_rgba(255,255,255,0.05),0_2px_12px_rgba(0,0,0,0.34)] hover:-translate-y-0.5 hover:border-accent/75 hover:from-accent/[0.12] hover:to-graphite-surface/35 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.07),0_0_22px_rgba(79,184,214,0.16)]'
                  : 'border-line bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.28)] hover:-translate-y-0.5 hover:border-text-muted/70 hover:from-graphite-elevated/80 hover:to-graphite-surface/40 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_20px_rgba(79,184,214,0.12)]'
          "
          @click="onSelect(card.value)"
        >
          <span
            v-if="selected === card.value"
            aria-hidden="true"
            class="absolute inset-x-0 top-0 h-0.5 bg-accent"
          />
          <div class="flex w-full items-start justify-between gap-3">
            <span
              class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 transition-colors"
              :class="
                selected === card.value
                  ? 'text-accent ring-accent/45'
                  : disabled.has(card.value)
                    ? 'text-text-muted ring-line'
                    : 'text-text-secondary ring-line group-hover:text-accent/80 group-hover:ring-accent/25'
              "
            >
              <component
                :is="card.icon as any"
                :size="18"
                :stroke-width="1.7"
              />
            </span>
            <span
              class="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-3xs"
              :class="
                selected === card.value
                  ? 'border-accent/60 bg-accent/[0.16] text-accent'
                : disabled.has(card.value)
                    ? readOnlyDisabled
                      ? 'border-warning/35 bg-warning/[0.06] text-warning'
                      : 'border-line/70 text-text-muted'
                    : recommended.has(card.value)
                      ? 'border-accent/40 bg-accent/[0.08] text-accent'
                      : 'border-line/80 bg-graphite-deeper/40 text-text-secondary'
              "
            >
              <CircleSlash2
                v-if="disabled.has(card.value) && selected !== card.value"
                :size="10"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <CheckCircle2
                v-else
                :size="10"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <span>
                {{
                  selected === card.value
                    ? t("launcherTax.selected")
                    : disabled.has(card.value)
                      ? readOnlyDisabled
                        ? t("launcherTax.readOnly")
                        : t("launcherTax.unavailable")
                      : recommended.has(card.value)
                        ? t("launcherTax.recommended")
                        : t("launcherTax.compatible")
                }}
              </span>
            </span>
          </div>
          <div class="min-w-0">
            <div
              class="font-display text-sm font-medium"
              :class="
                selected === card.value
                  ? 'text-accent'
                : disabled.has(card.value)
                    ? readOnlyDisabled
                      ? 'text-text-primary'
                      : 'text-text-muted'
                    : 'text-text-primary'
              "
            >
              {{ card.title }}
            </div>
            <div
              class="mt-1.5 line-clamp-4 text-2xs leading-relaxed"
              :class="
                disabled.has(card.value)
                  ? readOnlyDisabled
                    ? 'text-text-secondary'
                    : 'text-text-muted'
                  : 'text-text-secondary'
              "
              :title="card.hint"
            >
              {{ card.hint }}
            </div>
          </div>
        </button>
      </li>
    </ul>
  </div>
</template>
