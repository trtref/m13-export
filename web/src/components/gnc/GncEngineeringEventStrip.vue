<script setup lang="ts">
import { computed, ref } from "vue";
import { ChevronDown, ChevronRight } from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import type {
  GncEngineeringEvent,
  GncEngineeringEventCategory,
  GncEngineeringEventDomain,
} from "@/lib/gncEngineeringEvents";

type EventFilter = "all" | GncEngineeringEventCategory;

const props = withDefaults(
  defineProps<{
    events: ReadonlyArray<GncEngineeringEvent>;
    omittedTransitionCount?: number;
    activeEventId?: string | null;
    initiallyExpanded?: boolean;
    /**
     * Event domains the active work-mode preset asks about (J-GNC-UI-04).
     * Matching events keep their time order but gain a visual priority marker
     * so the strip answers the current question without reordering the
     * timeline or hiding other moments.
     */
    emphasizedDomains?: ReadonlyArray<GncEngineeringEventDomain>;
  }>(),
  {
    omittedTransitionCount: 0,
    activeEventId: null,
    initiallyExpanded: true,
    emphasizedDomains: () => [],
  },
);

const emit = defineEmits<{
  (event: "select", value: GncEngineeringEvent): void;
}>();

const expanded = ref(props.initiallyExpanded);
const activeFilter = ref<EventFilter>("all");
const filters: ReadonlyArray<EventFilter> = [
  "all",
  "landmark",
  "difference",
  "transition",
];
const visibleEvents = computed(() =>
  activeFilter.value === "all"
    ? props.events
    : props.events.filter((event) => event.category === activeFilter.value),
);

const emphasizedDomainSet = computed(
  () => new Set<GncEngineeringEventDomain>(props.emphasizedDomains),
);

function isEmphasized(event: GncEngineeringEvent): boolean {
  return emphasizedDomainSet.value.has(event.domain);
}

function categoryGlyph(category: GncEngineeringEventCategory): string {
  if (category === "landmark") return "L";
  if (category === "difference") return "Δ";
  return "T";
}

function formatValue(event: GncEngineeringEvent): string {
  if (event.kind === "phase-transition") {
    const from = event.fromPhase
      ? t(`gncLiveLab.engineeringEvents.phase.${event.fromPhase}`)
      : "—";
    const to = event.toPhase
      ? t(`gncLiveLab.engineeringEvents.phase.${event.toPhase}`)
      : "—";
    return `${from} → ${to}`;
  }
  if (
    event.kind === "guidance-mode-transition" ||
    event.kind === "control-mode-transition"
  ) {
    return `${event.fromMode ?? "—"} → ${event.toMode ?? "—"}`;
  }
  if (event.value === null || !Number.isFinite(event.value)) return "—";
  const rounded = event.value.toFixed(event.decimals);
  const sign =
    event.kind === "max-altitude-difference" && event.value > 0 ? "+" : "";
  return `${sign}${rounded}${event.unit ? ` ${event.unit}` : ""}`;
}

function runText(event: GncEngineeringEvent): string | null {
  return event.run
    ? t(`gncLiveLab.engineeringEvents.${event.run}Short`)
    : null;
}

function provenanceText(event: GncEngineeringEvent): string {
  const key = `gncLiveLab.engineeringEvents.provenance.${event.provenance}`;
  return t(key);
}

function sampleTimesText(event: GncEngineeringEvent): string | null {
  if (
    event.provenance !== "nearest-time-no-interpolation" ||
    event.currentSampleTimeS === undefined ||
    event.referenceSampleTimeS === undefined
  ) {
    return null;
  }
  return t("gncLiveLab.engineeringEvents.sampleTimes", {
    current: event.currentSampleTimeS.toFixed(3),
    reference: event.referenceSampleTimeS.toFixed(3),
  });
}

function eventLabel(event: GncEngineeringEvent): string {
  if (event.kind === "end-state" && event.endStateKind) {
    return t(`gncLiveLab.engineeringEvents.endState.${event.endStateKind}`);
  }
  return t(`gncLiveLab.engineeringEvents.label.${event.kind}`);
}

function domainText(event: GncEngineeringEvent): string {
  return t(`gncLiveLab.engineeringEvents.domain.${event.domain}`);
}

function compactRunIdentity(event: GncEngineeringEvent): string {
  return event.runIdentity.length > 26
    ? `${event.runIdentity.slice(0, 12)}…${event.runIdentity.slice(-8)}`
    : event.runIdentity;
}

function accessibleEventName(event: GncEngineeringEvent): string {
  return [
    t(`gncLiveLab.engineeringEvents.category.${event.category}`),
    eventLabel(event),
    runText(event),
    t("gncLiveLab.engineeringEvents.atTime", {
      time: event.timeS.toFixed(3),
    }),
    formatValue(event),
    provenanceText(event),
    event.sourceDisclosure,
    domainText(event),
    isEmphasized(event)
      ? t("gncLiveLab.engineeringEvents.emphasized")
      : null,
    event.runIdentity,
    event.timeBasis,
    sampleTimesText(event),
  ]
    .filter(Boolean)
    .join(" · ");
}

function isActive(event: GncEngineeringEvent): boolean {
  return props.activeEventId === event.id;
}

function selectEvent(event: GncEngineeringEvent): void {
  emit("select", event);
}
</script>

<template>
  <section
    class="shrink-0 overflow-hidden border-y border-line/45 bg-graphite-deeper/45"
    aria-labelledby="gnc-engineering-events-title"
    data-testid="gnc-engineering-event-strip"
  >
    <header class="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 py-1.5">
      <div class="flex min-w-0 items-center gap-2">
        <h4
          id="gnc-engineering-events-title"
          class="text-[10px] font-medium uppercase tracking-[0.14em] text-text-secondary"
        >
          {{ t("gncLiveLab.engineeringEvents.title") }}
        </h4>
        <span
          class="font-mono text-[10px] tabular-nums text-text-muted"
          data-testid="gnc-engineering-event-count"
        >
          {{ events.length }}
        </span>
      </div>

      <div
        class="order-3 flex w-full flex-wrap items-center gap-1 sm:order-none sm:w-auto"
        :aria-label="t('gncLiveLab.engineeringEvents.filters')"
      >
        <button
          v-for="filter in filters"
          :key="filter"
          type="button"
          class="h-6 rounded border px-2 text-[9px] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            activeFilter === filter
              ? 'border-accent/50 bg-accent/10 text-accent'
              : 'border-line/55 text-text-muted hover:border-line hover:text-text-secondary'
          "
          :aria-pressed="activeFilter === filter"
          :data-testid="`gnc-engineering-filter-${filter}`"
          @click="activeFilter = filter"
        >
          {{ t(`gncLiveLab.engineeringEvents.filter.${filter}`) }}
        </button>
      </div>

      <button
        type="button"
        class="ml-auto inline-flex h-6 items-center gap-1 rounded border border-line/55 px-1.5 text-[9px] text-text-muted transition-colors hover:border-accent/45 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
        :aria-expanded="expanded"
        aria-controls="gnc-engineering-events-region"
        data-testid="gnc-engineering-events-toggle"
        @click="expanded = !expanded"
      >
        <ChevronDown
          v-if="expanded"
          :size="11"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <ChevronRight
          v-else
          :size="11"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        {{
          expanded
            ? t("gncLiveLab.engineeringEvents.collapse")
            : t("gncLiveLab.engineeringEvents.expand")
        }}
      </button>
    </header>

    <div
      v-if="expanded"
      id="gnc-engineering-events-region"
      class="border-t border-line/35 px-2 py-1.5"
      data-testid="gnc-engineering-events-region"
    >
      <div
        v-if="visibleEvents.length > 0"
        class="max-w-full overflow-hidden"
        data-testid="gnc-engineering-events-viewport"
      >
        <div
          class="flex max-w-full gap-1.5 overflow-x-auto pb-1 [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-width:thin]"
          tabindex="0"
          :aria-label="t('gncLiveLab.engineeringEvents.scrollLabel')"
          data-testid="gnc-engineering-events-scroller"
        >
          <button
            v-for="event in visibleEvents"
            :key="event.id"
            type="button"
            :class="[
              'group min-w-[172px] max-w-[210px] shrink-0 border px-2 py-1.5 text-left transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent',
              isActive(event)
                ? 'border-accent bg-accent/12 text-text-primary'
                : event.category === 'landmark'
                  ? 'border-accent/30 bg-black/15 hover:border-accent/60'
                  : event.category === 'difference'
                    ? 'border-warning/35 bg-black/15 hover:border-warning/60'
                    : 'border-[#7782a3]/40 bg-black/15 hover:border-[#8995bb]/70',
            ]"
            :aria-label="accessibleEventName(event)"
            :aria-pressed="isActive(event)"
            :aria-current="isActive(event) ? 'true' : undefined"
            :data-event-id="event.id"
            :data-event-category="event.category"
            :data-event-domain="event.domain"
            :data-emphasized="isEmphasized(event) ? 'true' : undefined"
            :data-run-identity="event.runIdentity"
            :data-time-basis="event.timeBasis"
            :title="event.sourceDisclosure"
            @click="selectEvent(event)"
          >
            <span class="flex items-center gap-1.5">
              <span
                :class="[
                  'inline-flex h-4 w-4 shrink-0 items-center justify-center border font-mono text-[9px] font-semibold',
                  event.category === 'landmark'
                    ? 'border-accent/50 text-accent'
                    : event.category === 'difference'
                      ? 'border-warning/55 text-warning'
                      : 'border-[#8995bb]/60 text-[#aab4d2]',
                ]"
                aria-hidden="true"
              >
                {{ categoryGlyph(event.category) }}
              </span>
              <span class="font-mono text-[10px] tabular-nums text-accent">
                {{ event.timeS.toFixed(3) }} s
              </span>
              <span
                v-if="isEmphasized(event)"
                class="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                :title="t('gncLiveLab.engineeringEvents.emphasized')"
                data-testid="gnc-engineering-event-emphasis"
                aria-hidden="true"
              />
              <span
                class="ml-auto text-[8px] uppercase tracking-wide text-text-muted"
              >
                {{
                  domainText(event)
                }}
              </span>
            </span>
            <span
              class="mt-1 block truncate text-[10px] font-medium text-text-secondary"
            >
              {{ eventLabel(event) }}
              <span
                v-if="runText(event)"
                :class="[
                  'ml-1 font-mono text-[8px] uppercase tracking-wide',
                  event.run === 'current' ? 'text-accent' : 'text-amber-300',
                ]"
              >{{ runText(event) }}</span>
            </span>
            <span
              class="block font-mono text-[11px] tabular-nums text-text-primary"
            >
              {{ formatValue(event) }}
            </span>
            <span class="mt-1 block text-[8px] leading-tight text-text-muted">
              {{ provenanceText(event) }}
            </span>
            <span
              class="mt-0.5 block truncate font-mono text-[8px] text-text-tertiary"
              data-testid="gnc-engineering-event-identity"
            >
              {{ compactRunIdentity(event) }} · {{ event.timeBasis }}
            </span>
            <span
              v-if="sampleTimesText(event)"
              class="mt-0.5 block font-mono text-[8px] tabular-nums text-text-tertiary"
            >
              {{ sampleTimesText(event) }}
            </span>
          </button>
        </div>
      </div>

      <p
        v-else
        class="py-1 text-[10px] text-text-muted"
        data-testid="gnc-engineering-events-empty"
      >
        {{ t("gncLiveLab.engineeringEvents.empty") }}
      </p>

      <p
        v-if="omittedTransitionCount > 0"
        class="pt-1 text-[9px] text-text-muted"
        data-testid="gnc-engineering-events-omitted"
      >
        {{
          t("gncLiveLab.engineeringEvents.omitted", {
            count: omittedTransitionCount,
          })
        }}
      </p>
    </div>
  </section>
</template>
