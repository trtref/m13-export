<script setup lang="ts">
/**
 * J-R7.21.16 — Per-archetype launcher configuration form (G4 closure).
 *
 * After the user picks a launcher archetype on
 * `LauncherTypePicker.vue`, this component renders the per-archetype
 * `launcher_config` editor. Every archetype's full JSON Schema is
 * registered at runtime by `JIHAD_REGISTER_LAUNCHER` and surfaces via
 * `jihad_py.launchers.list()` (see
 * `core_cpp/src/sim/launchers/launcher_registrations.cpp`).
 *
 * History
 * -------
 * * **J-R7.21.15** shipped a DISPLAY SHELL — the operator picked an
 *   archetype but had no UI knob over `launcher_config`. The shell
 *   showed the archetype name + summary + an "auto-sized to your
 *   rocket" note. Tracked in
 *   `MOCK_DEBT.yaml::launcher-config-form-deferred` (G4).
 * * **J-R7.21.21-F3** introduced server-derived dimensional starting
 *   values (`presets._resolve_launcher_config`).
 * * **J-R7.21.16 (this revision)** closes the MANUAL half — the
 *   wizard now embeds `LauncherConfigForm.vue`, the schema-driven
 *   form generator that fetches the C++ `param_schema` + the
 *   server-side auto-derived starting values, renders one input per
 *   property, and lets the operator override per-field with explicit
 *   Auto / Manual mode flips + a per-field revert. With this revision
 *   in place, `MOCK_DEBT.yaml::launcher-config-form-deferred` closes.
 *
 * What this component does now
 * ----------------------------
 * 1. Renders the archetype's display name + summary header (one
 *   visual voice across picker + form).
 * 2. Embeds `LauncherConfigForm.vue` — the schema-driven editor that
 *   reads `mission.draft.launchMode.launcher_config` + the C++
 *   `param_schema` from `/api/launchers` + the per-field auto-derived
 *   placeholders from `/api/launchers/{id}/derive`. The form writes
 *   back through `useSimulationScenarioStore.update`, so the diff badges + the
 *   debounced PATCH flow stay intact (Rule #23 — one store mutator
 *   for the whole mission draft).
 *
 * Two sources of truth — schema + derive — both come from the C++
 * registry / `presets.py` helper, so the wizard cannot drift from the
 * run pipeline (Rule #14 + Rule #23).
 *
 * IMPORTANT — auto config is captured as mission-owned config. The 3D preview rail
 * (`LaunchPlatformPreviewRail.vue`) calls `deriveLauncherConfigForRocket`
 * to auto-scale missing geometry fields to the rocket, but now passes the
 * operator's `mission.draft.launchMode.launcher_config` as explicit
 * overrides. So derived and manual values are live in BOTH places: the backend
 * launch model and the 3D preview. The schema-driven form
 * below emits ONLY validated values (clamped to the registry `param_schema`
 * bounds) so the C++ validator cannot 422.
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-TAX-001 Rule #16 Rule #23 Rule #34
 */
import { computed } from "vue";
import { SlidersHorizontal, Wrench } from "lucide-vue-next";
import LauncherConfigForm from "@/components/wizard/launchers/LauncherConfigForm.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useI18n } from "@/i18n/useI18n";
import type { LauncherArchetype } from "@/types/rocket";

const { t } = useI18n();

/**
 * Display name + technical summary per archetype. Mirrors the
 * `description` field set in
 * `core_cpp/src/sim/launchers/launcher_registrations.cpp` so the wizard
 * never invents prose. Kept short — long-form details live on the
 * archetype's BASELINE_REGISTRY entry. The display strings flow through
 * `t()` (J-I18N.COMPONENTS wave 13 — `launcherForm` namespace); the
 * English catalogue is byte-identical to the C++ `description` prose so
 * the mounted source-of-truth contract holds.
 */
const ARCHETYPE_INFO = computed<
  Readonly<Record<LauncherArchetype, { name: string; summary: string }>>
>(() =>
  Object.freeze({
    free_body: {
      name: t("launcherForm.freeBodyName"),
      summary: t("launcherForm.freeBodySummary"),
    },
    rail: {
      name: t("launcherForm.railName"),
      summary: t("launcherForm.railSummary"),
    },
    tube: {
      name: t("launcherForm.tubeName"),
      summary: t("launcherForm.tubeSummary"),
    },
    soft_tube: {
      name: t("launcherForm.softTubeName"),
      summary: t("launcherForm.softTubeSummary"),
    },
    canister_vls: {
      name: t("launcherForm.canisterVlsName"),
      summary: t("launcherForm.canisterVlsSummary"),
    },
    silo: {
      name: t("launcherForm.siloName"),
      summary: t("launcherForm.siloSummary"),
    },
    tel: {
      name: t("launcherForm.telName"),
      summary: t("launcherForm.telSummary"),
    },
    tower: {
      name: t("launcherForm.towerName"),
      summary: t("launcherForm.towerSummary"),
    },
    aircraft_pylon: {
      name: t("launcherForm.aircraftPylonName"),
      summary: t("launcherForm.aircraftPylonSummary"),
    },
    aircraft_rail: {
      name: t("launcherForm.aircraftRailName"),
      summary: t("launcherForm.aircraftRailSummary"),
    },
  }),
);

const props = defineProps<{
  /** Currently selected archetype. `null` ⇒ render an empty placeholder. */
  archetype: LauncherArchetype | null;
}>();

const info = computed(() => {
  if (props.archetype === null) return null;
  return ARCHETYPE_INFO.value[props.archetype];
});

// J-R7.21.16 — Resolve the rocket geometry the form needs for its
// per-field auto-derived starting values. Reads the LIVE vehicle draft
// (Rule #16 — UI option → runtime consumer). When the operator hasn't
// authored a frame yet (typical mid-wizard), the derive call returns
// an empty `fields` map and the form falls through to the placeholder-
// free branch (the C++ defaults apply). Mirrors the same
// `useVehicleStore.draft.frame.length_m` access path the run pipeline
// uses in `useSimStore.startMockRun`.
const vehicle = useVehicleStore();
const rocketLengthM = computed<number | null>(() => {
  const v = vehicle.draft.frame?.length_m;
  return typeof v === "number" && Number.isFinite(v) ? v : null;
});
const rocketDiameterM = computed<number | null>(() => {
  const v = vehicle.draft.frame?.diameter_m;
  return typeof v === "number" && Number.isFinite(v) ? v : null;
});
</script>

<template>
  <section
    v-if="archetype !== null && info !== null"
    data-testid="launcher-base-form"
    class="space-y-4 rounded-md border border-line/80 bg-graphite-surface/25 p-4"
    aria-live="polite"
  >
    <header class="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto]">
      <div class="flex items-start gap-3">
        <span
          class="mt-0.5 grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/35"
        >
          <Wrench :size="18" :stroke-width="1.65" />
        </span>
        <div class="flex-1 space-y-1">
          <div class="text-2xs uppercase tracking-wide text-text-muted">
            {{ t("launcherForm.launcherSettings") }}
          </div>
          <div class="font-display text-sm font-medium text-text-primary">
            {{ info.name }}
          </div>
          <p class="text-2xs leading-relaxed text-text-muted">
            {{ info.summary }}
          </p>
        </div>
      </div>
      <div
        class="inline-flex min-h-16 items-center gap-3 rounded-lg border border-accent/35 bg-gradient-to-b from-accent/[0.10] to-graphite-surface/25 px-4 py-3 font-mono text-2xs text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_18px_rgba(79,184,214,0.10)]"
        data-testid="launcher-backend-clamped-status"
        role="status"
      >
        <span
          class="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/35"
          aria-hidden="true"
        >
          <SlidersHorizontal :size="16" :stroke-width="1.7" />
        </span>
        <span>{{ t("launcherForm.backendClamped") }}</span>
      </div>
    </header>

    <!--
      J-R7.21.16 — Schema-driven per-field configuration editor (G4
      closure). Replaces the J-R7.21.15 display-only placeholder.
      Reads the C++ `param_schema` from `/api/launchers`, the auto-
      derived placeholders from `/api/launchers/{id}/derive` (Rule #23
      single source — same helper as `presets._resolve_launcher_
      config`), and writes back through `useSimulationScenarioStore.update` so the
      diff badges + the debounced PATCH flow stay intact.
    -->
    <LauncherConfigForm
      :archetype="archetype"
      :rocket-length-m="rocketLengthM"
      :rocket-diameter-m="rocketDiameterM"
    />
  </section>
</template>
