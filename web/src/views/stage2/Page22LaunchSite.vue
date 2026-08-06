<script setup lang="ts">
/**
 * Stage 2.2 — Launch site (DESIGN_VISION §4).
 *
 * Lat / lon / altitude entry plus a small preset library. Cesium drag-to-pick
 * lands in 5c.4.
 *
 * R3.8.4 + R3.8.5 — Launch mode picker with dynamic Air-launch + Ship-launch
 * forms wired through `RunRequest.launch_mode` (consumed by the C++
 * `compute_*_launch_initial_state` pipeline on the server).
 *
 * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
 */
import { computed, inject, watchEffect, type Ref } from "vue";
import { MapPin, Plane, Ship, Mountain, Lock } from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import LaunchPlatformPoseVisualizer from "@/components/mission/LaunchPlatformPoseVisualizer.vue";
import { t } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { elevationProvenance, fetchElevation } from "@/api/elevation";
import { clampEventToBounds } from "@/lib/clampInput";
import {
  ATMOSPHERE_PROFILE_META,
  type AtmosphereProfileId,
} from "@/lib/atmosphere/defaults";
import {
  launchCountryDisplayName,
  launchSiteDisplayName,
} from "@/lib/launchSiteDisplay";
import {
  freshLaunchModeSpec,
  SIMULATION_SCENARIO_PAGES,
  type LaunchMode,
  type LaunchModeFields,
  type LaunchModeSpec,
  type LaunchSiteSpec,
} from "@/types/simulationScenario";
import { patchLaunchModeFields } from "@/composers/launcherTypeTransition";

const mission = useSimulationScenarioStore();
const rocket = useRocketStore();
const physics = useMissionVehicleBindingStore();
const isWizardLocked = inject<Ref<boolean>>(
  "wizardLocked",
  computed(() => mission.signedAt !== null),
);

// J-AIR.6.2 — surface the rocket's DERIVED air-launch envelope (empirical reach
// measured by tools/compute_rocket_mission_envelope.py — Rule #38 honest, not a
// stale reference). Shown read-only on the air-launch form so the operator sees
// the regime + release altitude + measured reach the weapon was characterised
// at, instead of guessing. Only rendered when the selected rocket actually has
// an air-launch envelope (launch_modes includes "air").
// J-FIX-FAMILY-AS-ID (2026-06-04) — Fallback is now `null`. Pre-fix the
// fallback was `'single_stage_tactical'` (a family alias, NOT a rocket
// id) which made every blank-draft mount of this page issue a 404
// `GET /api/rockets/single_stage_tactical/properties` (Rule #36
// fabricated input). Hides the air-launch envelope panel until a real
// rocket id resolves — the strictly correct behaviour.
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — route through the lineage-
// aware resolver so a family-default draft still pulls the rep's launch
// envelope without re-reading raw cloneSource (null on that arm).
// J-GAP18 — air-launch envelope from the Rule #75 bound vehicle.
const _envPresetId = computed<string | null>(
  () => physics.binding.rocketModelId,
);
watchEffect(() => {
  const id = _envPresetId.value;
  if (!id) return; // no rocket resolved yet — skip the fetch
  // Graceful: a failed fetch just hides the envelope panel (Rule #13 — no
  // unhandled rejection, no crash).
  rocket.propertiesFor(id).catch(() => {});
});
const airEnvelope = computed(() => {
  const id = _envPresetId.value;
  if (!id) return null;
  const env = rocket.propertiesById[id]?.mission_envelope ?? null;
  if (!env || !(env.launch_modes ?? []).includes("air")) return null;
  return env;
});
function _fmtKm(m: number | null | undefined): string {
  return m != null && Number.isFinite(m) ? `${(m / 1000).toFixed(1)} km` : "—";
}

// J-ENV-MSIS Phase 5F — Rule #88 disclosure: WHICH atmosphere column the
// cached envelope reach was measured through. A pre-algorithm-v2 block has no
// id ⇒ the honest "ISA (legacy measurement)" label, never a fabricated MSIS
// claim (Rule #36). Reads the SAME static meta table the Stage 2.6 picker +
// the Stage 4.5 provenance chip use (Rule #23).
const envelopeAtmosphereLabel = computed<string>(() => {
  const id = airEnvelope.value?.atmosphere_profile_id ?? null;
  if (!id) return t("launchSiteBody.envelopeAtmosphereLegacy");
  if (id === "isa_standard") return t("environmentAtmosphere.kpiChipIsa");
  const meta = ATMOSPHERE_PROFILE_META[id as AtmosphereProfileId];
  return meta ? `MSIS ${meta.latBand}/${meta.solar}` : id;
});

// J-OPERATOR-PRESETS-YEMEN (2026-06-05) — operator-requested preset list:
// «احداثية موقع الاطلاق هناك احداثيات جاهزة اريدها جميعا ان يتم افتراضها في اليمن»
// followed by «اكتب اسمائها بالانجليزية».
// The 6 presets below cover Yemen's full launch terrain envelope:
//   * 2 highlands (Sanaa central capital + Saada northern border) — for
//     concealment + low-density operating areas
//   * 1 desert plateau (Marib eastern) — for optimal-loft ballistic launches
//     with low population density downrange
//   * 3 coastal ports (Aden south on Gulf of Aden, Hodeidah west on Red Sea,
//     Mukalla east on Arabian Sea) — for over-water firing arcs + low altitude
// Coordinates are real-world city centers (WGS84, 4-decimal precision matching
// the prior pattern); altitudes are typical city-center elevations from public
// geographic data — operators tune them in the wizard inputs above if a more
// precise pad location is needed (the preset just seeds the form).
// Country code 'YE' is ISO-3166-1 alpha-2 (Yemen). Names are written using
// the most widely-recognized English (BGN/PCGN-style) transliterations so
// the surface label space matches the rest of the wizard's English UI.
type LaunchPreset = {
  name: string;
  country: string;
  lat: number;
  lon: number;
  alt: number;
};

const PRESETS: LaunchPreset[] = [
  { name: "Sanaa", country: "YE", lat: 15.3694, lon: 44.191, alt: 2250 },
  { name: "Aden", country: "YE", lat: 12.7794, lon: 45.0367, alt: 6 },
  { name: "Hodeidah", country: "YE", lat: 14.7978, lon: 42.9545, alt: 6 },
  { name: "Marib", country: "YE", lat: 15.4677, lon: 45.3253, alt: 1200 },
  { name: "Mukalla", country: "YE", lat: 14.5333, lon: 49.1333, alt: 10 },
  { name: "Saada", country: "YE", lat: 16.9402, lon: 43.7596, alt: 1800 },
];

const LAUNCH_MODES = computed<
  { value: LaunchMode; label: string; icon: typeof Mountain; blurb: string }[]
>(() => [
  {
    value: "ground",
    label: t("launchSiteBody.groundLabel"),
    icon: Mountain,
    blurb: t("launchSiteBody.groundBlurb"),
  },
  {
    value: "air",
    label: t("launchSiteBody.airLabel"),
    icon: Plane,
    blurb: t("launchSiteBody.airBlurb"),
  },
  {
    value: "ship",
    label: t("launchSiteBody.shipLabel"),
    icon: Ship,
    blurb: t("launchSiteBody.shipBlurb"),
  },
]);

watchEffect(() => {
  if (isWizardLocked.value) return;
  if (mission.draft.launchSite === null) {
    const defaults: LaunchSiteSpec = {
      country: null,
      siteName: t("launchSiteBody.defaultSiteName"),
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
    };
    mission.update({ launchSite: defaults });
  }
});

const site = computed<LaunchSiteSpec | null>(() => mission.draft.launchSite);
const launchMode = computed<LaunchModeSpec>(
  () => mission.draft.launchMode ?? freshLaunchModeSpec(),
);
const currentMode = computed<LaunchMode>(() => launchMode.value.mode);

// J-R7.59.5 — signed missions are frozen at the store layer (useSimulationScenarioStore
// .update() rejects once signedAt is set — the J-R7.53 guard, mirror of the
// Page 2.1/2.4 J-R7.54 disable). That guard was INVISIBLE here: the operator
// could type into a live-looking input and the value would silently bounce
// back. Surface it with a banner + a disabled <fieldset> so the whole editable
// surface (name + coords + presets + mode + air/ship forms) is visibly
// read-only — the one explicitly-frozen Sandbox exception (Rule #34).
const isSigned = computed(() => mission.signedAt !== null);
const isReadOnly = computed(() => isWizardLocked.value);

function patch(p: Partial<LaunchSiteSpec>) {
  if (isWizardLocked.value || site.value === null) return;
  const editsCoordinate = "lat_deg" in p || "lon_deg" in p || "alt_m" in p;
  mission.update({
    launchSite: {
      ...site.value,
      ...(editsCoordinate && !("altitudeMode" in p)
        ? { altitudeMode: "absolute" as const, elevationProvenance: null }
        : {}),
      ...p,
    },
  });
}

// J-MIS.ELEVATION-LOCAL — auto-fill altitude from the offline DEM when
// the operator manually edits lat or lon. Debounced so rapid typing
// fires only one backend call after the operator stops. The elevation
// is NOT overwritten if the operator has already typed a non-zero alt
// (we only auto-fill when alt_m is 0, the "unset" sentinel). A failed
// fetch silently keeps the existing value (Rule #13).
let _elevTimer: ReturnType<typeof setTimeout> | null = null;
watchEffect((onCleanup) => {
  const s = site.value;
  if (!s || isWizardLocked.value) return;
  // Only auto-fill when the operator hasn't set an altitude yet.
  if (s.alt_m !== 0) return;
  const lat = s.lat_deg;
  const lon = s.lon_deg;
  if (lat === 0 && lon === 0) return;
  if (_elevTimer) clearTimeout(_elevTimer);
  _elevTimer = setTimeout(async () => {
    const elev = await fetchElevation(lat, lon);
    if (
      elev !== null &&
      elev.authoritative &&
      site.value &&
      site.value.alt_m === 0
    ) {
      patch({
        alt_m: elev.alt_m,
        altitudeMode: "ground",
        elevationProvenance: elevationProvenance(elev),
      });
    }
  }, 600);
  onCleanup(() => {
    if (_elevTimer) clearTimeout(_elevTimer);
  });
});

// J-R7.59.3 — Rule #32 UI clamp: coerce coordinates to the server-side
// LaunchSiteSpec envelope so an out-of-range typed value can't reach the wire
// and 422 silently (the mission store swallows a 422 as `offline` — Rule #13/
// #36 at DAL D). HTML `min`/`max` on a number input are advisory only (they
// gate the spinner, not typed input), so the bound must be enforced in JS.
// Mirrors the Page18Thermal clamp pattern; bounds match the Pydantic Field
// constraints exactly (lat ±90, lon ±180, alt [-500, 10000] m). NaN (empty /
// partial input) → 0, preserving the previous `parseFloat(...) || 0` default.
//
// J-R7.59.7 (Rule #15) — the 16 air/ship sub-form inputs below carried the SAME
// root bug (bare `parseFloat(...) || 0`, only advisory HTML min/max) but were
// NOT clamped. They now use the reusable `clampEventToBounds` helper
// (`@/lib/clampInput`), which enforces each input's own `min`/`max` attribute
// (single-sourced from the markup, which mirrors MissionLaunchModeSpec). These
// three coordinate helpers stay name+literal-bound because they are pinned by
// `PHYSICAL_ENVELOPE::sim-launch-{altitude,latitude}`.
function clampLat(v: number): number {
  return Number.isFinite(v) ? Math.min(90, Math.max(-90, v)) : 0;
}
function clampLon(v: number): number {
  return Number.isFinite(v) ? Math.min(180, Math.max(-180, v)) : 0;
}
function clampAlt(v: number): number {
  return Number.isFinite(v) ? Math.min(10000, Math.max(-500, v)) : 0;
}

function patchLaunchMode(
  p: Partial<Omit<LaunchModeFields, "launcher_type" | "launcher_config">>,
) {
  if (isWizardLocked.value) return;
  // The server treats `null` and `mode: 'ground'` with default fields the
  // same way, but we keep an explicit object once the user has touched the
  // picker so the data round-trips through file save / load cleanly.
  mission.update({ launchMode: patchLaunchModeFields(launchMode.value, p) });
}

function selectMode(m: LaunchMode) {
  if (isWizardLocked.value) return;
  patchLaunchMode({ mode: m });
}

function applyPreset(p: LaunchPreset) {
  if (isWizardLocked.value) return;
  patch({
    siteName: p.name,
    country: p.country,
    lat_deg: p.lat,
    lon_deg: p.lon,
    alt_m: p.alt,
  });
}

const canContinue = computed(
  () => site.value !== null && site.value.siteName.length > 0,
);

function closeEnough(a: number, b: number): boolean {
  return Math.abs(a - b) < 0.0001;
}

function isPresetActive(p: LaunchPreset): boolean {
  if (site.value === null) return false;
  return (
    site.value.siteName === p.name &&
    closeEnough(site.value.lat_deg, p.lat) &&
    closeEnough(site.value.lon_deg, p.lon) &&
    Math.round(site.value.alt_m) === Math.round(p.alt)
  );
}

const fieldShellClass =
  "flex items-center gap-3 rounded-lg border border-line/80 bg-gradient-to-b from-graphite-elevated/50 to-graphite-surface/20 px-4 py-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.30)] transition-all duration-200 focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/40 focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_28px_rgba(79,184,214,0.18)]";
const siteInputClass =
  "w-full border-0 bg-transparent p-0 font-display text-2xl font-light text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-0 disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
const coordinateInputClass =
  "w-full border-0 bg-transparent p-0 font-display text-xl font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
const modeInputClass =
  "w-full rounded-md border border-line/80 bg-graphite-deeper/55 px-3 py-2 font-mono text-sm tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-200 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.2" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page22.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page22.subtitle") }}
      </p>
    </header>

    <section
      v-if="!site"
      class="rounded-md border border-warning/35 bg-warning/[0.06] p-4 text-sm text-warning"
      data-testid="launch-site-missing"
    >
      {{ t("launchSiteBody.missingCatalogInput") }}
    </section>

    <template v-else>
      <!-- J-R7.59.5 — signed/frozen indicator (the store guard made the page
         read-only but gave no visual cue). -->
      <div
        v-if="isSigned"
        data-testid="mission-signed-banner"
        class="flex items-center gap-2 rounded-md border border-accent/30 bg-accent/[0.06] px-4 py-2.5 text-xs text-text-secondary"
      >
        <Lock :size="14" :stroke-width="1.5" class="shrink-0 text-accent" />
        <span
          >{{ t("launchSiteBody.signedPre") }}
          <span class="font-medium text-text-primary">{{
            t("launchSiteBody.signedWord")
          }}</span>
          {{ t("launchSiteBody.signedPost") }}</span
        >
      </div>

      <div
        v-if="isReadOnly && !isSigned"
        data-testid="launch-site-readonly-notice"
        class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
        role="status"
        aria-live="polite"
      >
        <Lock
          :size="16"
          :stroke-width="1.8"
          class="mt-0.5 shrink-0 text-warning"
          aria-hidden="true"
        />
        <div class="space-y-1">
          <div class="font-medium text-warning">
            {{ t("launchSiteBody.readOnlyTitle") }}
          </div>
          <p class="leading-relaxed">
            {{ t("launchSiteBody.readOnlyBody") }}
          </p>
        </div>
      </div>

      <!-- The editable surface is wrapped in a <fieldset> so a single
         `:disabled` (when signed) natively + accessibly freezes every input +
         button inside (Rule #34 sandbox: signed is the one frozen exception).
         `min-w-0` keeps the inner grids from overflowing in the flex column. -->
      <fieldset
        :disabled="isWizardLocked"
        class="m-0 min-w-0 space-y-12 border-0 p-0"
        :class="
          isReadOnly
            ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
            : ''
        "
        data-testid="launch-site-readonly-surface"
      >
        <!-- ── Site name ─────────────────────────────────────────── -->
        <section class="space-y-2">
          <label class="text-2xs text-text-muted" for="site-name">{{
            t("launchSiteBody.name")
          }}</label>
          <div class="max-w-md" :class="fieldShellClass">
            <MapPin
              :size="18"
              :stroke-width="1.6"
              class="shrink-0 text-accent"
            />
            <input
              id="site-name"
              :value="site.siteName"
              type="text"
              autocomplete="off"
              :class="siteInputClass"
              @input="
                patch({ siteName: ($event.target as HTMLInputElement).value })
              "
            />
          </div>
        </section>

        <!-- ── Coordinates ───────────────────────────────────────── -->
        <section class="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div class="space-y-1.5">
            <label class="text-2xs text-text-muted" for="site-lat">{{
              t("launchSiteBody.latitude")
            }}</label>
            <div :class="fieldShellClass">
              <ModifiedBadge
                style="display: block"
                class="flex-1"
                field-path="launchSite.lat_deg"
                :label="t('launchSiteBody.latitude')"
              >
                <input
                  id="site-lat"
                  type="number"
                  step="0.0001"
                  min="-90"
                  max="90"
                  :value="site.lat_deg"
                  :class="coordinateInputClass"
                  @input="
                    patch({
                      lat_deg: clampLat(
                        parseFloat(($event.target as HTMLInputElement).value),
                      ),
                    })
                  "
                />
              </ModifiedBadge>
              <span class="font-mono text-sm text-text-muted">°N</span>
            </div>
          </div>
          <div class="space-y-1.5">
            <label class="text-2xs text-text-muted" for="site-lon">{{
              t("launchSiteBody.longitude")
            }}</label>
            <div :class="fieldShellClass">
              <ModifiedBadge
                style="display: block"
                class="flex-1"
                field-path="launchSite.lon_deg"
                :label="t('launchSiteBody.longitude')"
              >
                <input
                  id="site-lon"
                  type="number"
                  step="0.0001"
                  min="-180"
                  max="180"
                  :value="site.lon_deg"
                  :class="coordinateInputClass"
                  @input="
                    patch({
                      lon_deg: clampLon(
                        parseFloat(($event.target as HTMLInputElement).value),
                      ),
                    })
                  "
                />
              </ModifiedBadge>
              <span class="font-mono text-sm text-text-muted">°E</span>
            </div>
          </div>
          <div class="space-y-1.5">
            <label class="text-2xs text-text-muted" for="site-alt">{{
              t("launchSiteBody.altitude")
            }}</label>
            <div :class="fieldShellClass">
              <ModifiedBadge
                style="display: block"
                class="flex-1"
                field-path="launchSite.alt_m"
                :label="t('launchSiteBody.altitude')"
              >
                <input
                  id="site-alt"
                  type="number"
                  step="1"
                  min="-500"
                  max="10000"
                  :value="site.alt_m"
                  :class="coordinateInputClass"
                  @input="
                    patch({
                      alt_m: clampAlt(
                        parseFloat(($event.target as HTMLInputElement).value),
                      ),
                    })
                  "
                />
              </ModifiedBadge>
              <span class="font-mono text-sm text-text-muted">m MSL</span>
            </div>
          </div>
        </section>

        <!-- J-R7.59.6 — physics-reach honesty note (Rule #36 / #16). The coordinates
         do NOT all affect the flight equally; state exactly which physics each
         feeds so the "geographic origin of the trajectory" framing is not over-
         claimed. Latitude → body-force gravity (WGS84 Somigliana: equator
         g≈9.780 vs pole g≈9.832); altitude → atmosphere air-density offset;
         longitude → relative target geometry only (the 6-DOF model has no Earth
         rotation / Coriolis / magnetic-field term, and |g| is longitude-
         independent). -->
        <p
          class="-mt-6 max-w-xl text-2xs font-light leading-relaxed text-text-muted"
        >
          {{ t("launchSiteBody.physicsPre") }}
          <span class="text-text-secondary">{{
            t("launchSiteBody.physicsLatWord")
          }}</span>
          {{ t("launchSiteBody.physicsMid1") }}
          <span class="text-text-secondary">{{
            t("launchSiteBody.physicsAltWord")
          }}</span>
          {{ t("launchSiteBody.physicsMid2") }}
          <span class="text-text-secondary">{{
            t("launchSiteBody.physicsLonWord")
          }}</span>
          {{ t("launchSiteBody.physicsPost") }}
        </p>

        <!-- ── Presets ───────────────────────────────────────────── -->
        <section class="space-y-3 border-t border-line pt-6">
          <div class="text-2xs text-text-muted">
            {{ t("launchSiteBody.presets") }}
          </div>
          <ul class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <li v-for="p in PRESETS" :key="p.name">
              <button
                class="group flex w-full items-start gap-3 rounded-lg border px-4 py-3 text-left transition-all duration-200"
                :class="
                  isPresetActive(p)
                    ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/45 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_0_28px_rgba(79,184,214,0.20)]'
                    : 'border-line bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.28)] hover:-translate-y-0.5 hover:border-text-muted/70 hover:from-graphite-elevated/80 hover:to-graphite-surface/40 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_20px_rgba(79,184,214,0.12)]'
                "
                @click="applyPreset(p)"
              >
                <span
                  class="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 transition-colors"
                  :class="
                    isPresetActive(p)
                      ? 'text-accent ring-accent/45'
                      : 'text-text-secondary ring-line group-hover:text-accent/80 group-hover:ring-accent/25'
                  "
                >
                  <MapPin :size="15" :stroke-width="1.7" />
                </span>
                <div class="flex-1 space-y-0.5">
                  <div class="flex items-baseline justify-between">
                    <span
                      class="font-display text-sm font-medium"
                      :class="
                        isPresetActive(p) ? 'text-accent' : 'text-text-primary'
                      "
                    >
                      {{ launchSiteDisplayName(p.name) }}
                    </span>
                    <span class="text-2xs text-text-muted">
                      {{ launchCountryDisplayName(p.country) }}
                    </span>
                  </div>
                  <div class="font-mono text-2xs tabular-nums text-text-muted">
                    {{ p.lat.toFixed(3) }}°, {{ p.lon.toFixed(3) }}° ·
                    {{ t("launchSiteBody.altMeters", { v: p.alt }) }}
                  </div>
                </div>
              </button>
            </li>
          </ul>
        </section>

        <!-- ── Launch mode (R3.8.4 + R3.8.5) ─────────────────────── -->
        <section
          class="space-y-4 border-t border-line pt-6"
          data-testid="launch-mode-section"
        >
          <div class="space-y-1">
            <div class="text-2xs text-text-muted">
              {{ t("launchSiteBody.launchMode") }}
            </div>
            <p
              class="max-w-lg text-xs font-light leading-relaxed text-text-secondary"
            >
              {{ t("launchSiteBody.launchModeBlurb") }}
            </p>
          </div>

          <!-- Mode picker -->
          <div
            class="grid grid-cols-1 gap-2 sm:grid-cols-3"
            role="radiogroup"
            :aria-label="t('launchSiteBody.launchMode')"
          >
            <button
              v-for="m in LAUNCH_MODES"
              :key="m.value"
              type="button"
              role="radio"
              :aria-checked="currentMode === m.value"
              :data-testid="`launch-mode-${m.value}`"
              class="group flex min-h-32 flex-col items-start gap-2 rounded-lg border px-4 py-4 text-left transition-all duration-200"
              :class="
                currentMode === m.value
                  ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_30px_rgba(79,184,214,0.22)]'
                  : 'border-line bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.28)] hover:-translate-y-0.5 hover:border-text-muted/70 hover:from-graphite-elevated/80 hover:to-graphite-surface/40 hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_20px_rgba(79,184,214,0.12)]'
              "
              @click="selectMode(m.value)"
            >
              <span
                class="grid h-10 w-10 place-items-center rounded-md bg-graphite-deeper ring-1 transition-colors"
                :class="
                  currentMode === m.value
                    ? 'text-accent ring-accent/45 shadow-[0_0_18px_rgba(79,184,214,0.16)]'
                    : 'text-text-secondary ring-line group-hover:text-accent/80 group-hover:ring-accent/25'
                "
              >
                <component :is="m.icon" :size="20" :stroke-width="1.7" />
              </span>
              <span
                class="font-display text-sm font-medium"
                :class="
                  currentMode === m.value ? 'text-accent' : 'text-text-primary'
                "
              >
                {{ m.label }}
              </span>
              <span class="text-2xs leading-relaxed text-text-muted">{{
                m.blurb
              }}</span>
            </button>
          </div>

          <!-- Air-launch form (R3.8.4) -->
          <div
            v-if="currentMode === 'air'"
            data-testid="air-launch-form"
            class="grid grid-cols-1 gap-4 rounded-lg border border-accent/25 bg-gradient-to-b from-accent/[0.08] to-graphite-surface/20 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_24px_rgba(79,184,214,0.10)] sm:grid-cols-2"
          >
            <!-- J-MIS-PAGE22-LAUNCHMODE-BADGES (Rule #34 Sandbox visibility +
             Rule #31 cat 6 + Rule #23 reuse-without-coupling): every
             air-launch carrier input below is wrapped in <ModifiedBadge>
             so a value diverging from the per-rocket recommended_mission
             baseline surfaces the same 6 px amber dot + tooltip + revert
             button the launchSite lat/lon/alt inputs above use (Rule #34
             principle #2 "every change visible by clarity"). Pre-fix only
             the 4 launchSite fields carried the badge; the 9 air + 8 ship
             knobs did not — the operator could edit `carrier_altitude_m`
             from 6 km to 12 km and the UI showed nothing until the Stage
             2.10 review (Rule #38 inspection blind spot inside one page).
             Companion `<PageDiffPanel page-prefix="launchMode" />` lives
             at the bottom of the editable surface (after the </fieldset>)
             so the modified-knob count surfaces in one summary too. -->
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="air-carrier-altitude"
                >{{ t("launchSiteBody.carrierAltitudeLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.carrier_altitude_m"
                :label="t('launchSiteBody.carrierAltitude')"
              >
                <input
                  id="air-carrier-altitude"
                  type="number"
                  min="0"
                  max="50000"
                  step="100"
                  :value="launchMode.carrier_altitude_m"
                  data-testid="air-carrier-altitude"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      carrier_altitude_m: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="air-carrier-speed">{{
                t("launchSiteBody.carrierSpeedLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.carrier_speed_mps"
                :label="t('launchSiteBody.carrierSpeed')"
              >
                <input
                  id="air-carrier-speed"
                  type="number"
                  min="0"
                  max="1500"
                  step="10"
                  :value="launchMode.carrier_speed_mps"
                  data-testid="air-carrier-speed"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      carrier_speed_mps: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="air-carrier-heading"
                >{{ t("launchSiteBody.carrierHeadingLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.carrier_heading_deg"
                :label="t('launchSiteBody.carrierHeading')"
              >
                <input
                  id="air-carrier-heading"
                  type="number"
                  min="-360"
                  max="720"
                  step="1"
                  :value="launchMode.carrier_heading_deg"
                  data-testid="air-carrier-heading"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      carrier_heading_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="air-carrier-pitch">{{
                t("launchSiteBody.carrierPitchLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.carrier_pitch_deg"
                :label="t('launchSiteBody.carrierPitch')"
              >
                <input
                  id="air-carrier-pitch"
                  type="number"
                  min="-90"
                  max="90"
                  step="1"
                  :value="launchMode.carrier_pitch_deg"
                  data-testid="air-carrier-pitch"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      carrier_pitch_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="air-carrier-bank">{{
                t("launchSiteBody.carrierBankLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.carrier_bank_deg"
                :label="t('launchSiteBody.carrierBank')"
              >
                <input
                  id="air-carrier-bank"
                  type="number"
                  min="-90"
                  max="90"
                  step="1"
                  :value="launchMode.carrier_bank_deg"
                  data-testid="air-carrier-bank"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      carrier_bank_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="air-release-separation"
                >{{ t("launchSiteBody.releaseSeparationLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.release_separation_mps"
                :label="t('launchSiteBody.releaseSeparation')"
              >
                <input
                  id="air-release-separation"
                  type="number"
                  min="0"
                  max="20"
                  step="0.5"
                  :value="launchMode.release_separation_mps"
                  data-testid="air-release-separation"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      release_separation_mps: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <!-- J-R7.59.2 — release attitude offsets (consumed by
             compute_air_launch_initial_state: carrier_pitch + offset = rocket
             nose pitch at release; +ve = nose-up pop-up launch). -->
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="air-release-pitch-offset"
                >{{ t("launchSiteBody.releasePitchOffsetLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.release_pitch_offset_deg"
                :label="t('launchSiteBody.releasePitchOffset')"
              >
                <input
                  id="air-release-pitch-offset"
                  type="number"
                  min="-45"
                  max="45"
                  step="1"
                  :value="launchMode.release_pitch_offset_deg"
                  data-testid="air-release-pitch-offset"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      release_pitch_offset_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="air-release-heading-offset"
                >{{ t("launchSiteBody.releaseHeadingOffsetLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.release_heading_offset_deg"
                :label="t('launchSiteBody.releaseHeadingOffset')"
              >
                <input
                  id="air-release-heading-offset"
                  type="number"
                  min="-45"
                  max="45"
                  step="1"
                  :value="launchMode.release_heading_offset_deg"
                  data-testid="air-release-heading-offset"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      release_heading_offset_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <!-- J-AIR.4.1 (G5) — drop_delay_s is now CONSUMED by the run: the
             simulator holds the motor off (zero thrust) for this free-fall, then
             ignites with the thrust curve shifted by the delay
             (Simulator::set_drop_delay_s). Enabled end-to-end (Rule #16 wire).
             Closes MOCK_DEBT::air-launch-drop-delay-ignition. -->
            <div class="space-y-1">
              <label
                class="flex items-baseline gap-1.5 text-2xs text-text-muted"
                for="air-drop-delay"
              >
                {{ t("launchSiteBody.dropDelayLabel") }}
              </label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.drop_delay_s"
                :label="t('launchSiteBody.dropDelay')"
              >
                <input
                  id="air-drop-delay"
                  type="number"
                  min="0"
                  max="10"
                  step="0.5"
                  :value="launchMode.drop_delay_s"
                  data-testid="air-drop-delay"
                  :title="t('launchSiteBody.dropDelayTitle')"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      drop_delay_s: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
          </div>

          <LaunchPlatformPoseVisualizer
            v-if="currentMode === 'air'"
            :launch-mode="launchMode"
            :read-only="isReadOnly"
          />

          <!-- J-AIR.6.2 — derived air-launch envelope (read-only). The empirical
           reach the weapon was characterised at (compute_rocket_mission_envelope),
           shown so the operator authors within a REAL envelope, not a guess. -->
          <div
            v-if="currentMode === 'air' && airEnvelope"
            data-testid="air-launch-envelope"
            class="rounded-lg border border-accent/20 bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/20 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]"
          >
            <div class="mb-2 flex items-center gap-2">
              <span
                class="text-2xs font-medium uppercase tracking-wide text-text-secondary"
              >
                {{ t("launchSiteBody.derivedEnvelope") }}
              </span>
              <span
                class="rounded bg-graphite-deeper px-1.5 py-0.5 text-[10px] font-medium text-text-muted ring-1 ring-line"
                :title="t('launchSiteBody.derivedEstimateTitle')"
              >
                {{ t("launchSiteBody.derivedEstimate") }}
              </span>
            </div>
            <dl
              class="grid grid-cols-2 gap-x-6 gap-y-1.5 text-2xs sm:grid-cols-4"
            >
              <div>
                <dt class="text-text-muted">
                  {{ t("launchSiteBody.regime") }}
                </dt>
                <dd class="font-mono text-text-primary">
                  {{ airEnvelope.air_launch_regime ?? "—" }}
                </dd>
              </div>
              <div>
                <dt class="text-text-muted">
                  {{ t("launchSiteBody.releaseAlt") }}
                </dt>
                <dd class="font-mono tabular-nums text-text-primary">
                  {{ _fmtKm(airEnvelope.release_altitude_m) }}
                </dd>
              </div>
              <div>
                <dt class="text-text-muted">
                  {{ t("launchSiteBody.maxReach") }}
                </dt>
                <dd class="font-mono tabular-nums text-text-primary">
                  {{ _fmtKm(airEnvelope.max_range_m) }}
                </dd>
              </div>
              <div>
                <dt class="text-text-muted">
                  {{ t("launchSiteBody.maxAlt") }}
                </dt>
                <dd class="font-mono tabular-nums text-text-primary">
                  {{ _fmtKm(airEnvelope.max_altitude_m) }}
                </dd>
              </div>
            </dl>
            <!-- J-ENV-MSIS Phase 5F — Rule #88 disclosure: which atmosphere
                 column the reach above was measured through. Sits INSIDE the
                 envelope card, adjacent to the numbers it qualifies. -->
            <div
              class="mt-2 flex items-center gap-1.5 border-t border-line/40 pt-2 text-2xs"
              data-testid="air-launch-envelope-atmosphere"
              :title="t('launchSiteBody.envelopeAtmosphereTitle')"
            >
              <span class="text-text-muted">
                {{ t("launchSiteBody.envelopeAtmosphere") }}
              </span>
              <span class="font-mono text-text-secondary">
                {{ envelopeAtmosphereLabel }}
              </span>
            </div>
          </div>

          <!-- Ship-launch form (R3.8.5) -->
          <div
            v-if="currentMode === 'ship'"
            data-testid="ship-launch-form"
            class="grid grid-cols-1 gap-4 rounded-lg border border-accent/25 bg-gradient-to-b from-accent/[0.08] to-graphite-surface/20 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_24px_rgba(79,184,214,0.10)] sm:grid-cols-2"
          >
            <!-- J-MIS-PAGE22-LAUNCHMODE-BADGES — same Sandbox visibility wrap
             as the air-launch grid above. The 8 ship knobs are also
             diff-tracked end-to-end now; the companion `<PageDiffPanel
             page-prefix="launchMode" />` below the </fieldset> rolls
             them into a per-page summary. -->
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="ship-deck-altitude"
                >{{ t("launchSiteBody.deckAltitudeLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.deck_altitude_m"
                :label="t('launchSiteBody.deckAltitude')"
              >
                <input
                  id="ship-deck-altitude"
                  type="number"
                  min="0"
                  max="200"
                  step="1"
                  :value="launchMode.deck_altitude_m"
                  data-testid="ship-deck-altitude"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      deck_altitude_m: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="ship-canister-eject"
                >{{ t("launchSiteBody.canisterEjectLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.canister_eject_velocity_mps"
                :label="t('launchSiteBody.canisterEject')"
              >
                <input
                  id="ship-canister-eject"
                  type="number"
                  min="0"
                  max="80"
                  step="1"
                  :value="launchMode.canister_eject_velocity_mps"
                  data-testid="ship-canister-eject"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      canister_eject_velocity_mps: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="ship-vessel-heading"
                >{{ t("launchSiteBody.vesselHeadingLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.vessel_heading_deg"
                :label="t('launchSiteBody.vesselHeading')"
              >
                <input
                  id="ship-vessel-heading"
                  type="number"
                  min="-360"
                  max="720"
                  step="1"
                  :value="launchMode.vessel_heading_deg"
                  data-testid="ship-vessel-heading"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      vessel_heading_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="ship-vessel-speed">{{
                t("launchSiteBody.vesselSpeedLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.vessel_speed_mps"
                :label="t('launchSiteBody.vesselSpeed')"
              >
                <input
                  id="ship-vessel-speed"
                  type="number"
                  min="0"
                  max="30"
                  step="0.5"
                  :value="launchMode.vessel_speed_mps"
                  data-testid="ship-vessel-speed"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      vessel_speed_mps: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="ship-vessel-pitch">{{
                t("launchSiteBody.vesselPitchLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.vessel_pitch_deg"
                :label="t('launchSiteBody.vesselPitch')"
              >
                <input
                  id="ship-vessel-pitch"
                  type="number"
                  min="-30"
                  max="30"
                  step="0.5"
                  :value="launchMode.vessel_pitch_deg"
                  data-testid="ship-vessel-pitch"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      vessel_pitch_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label class="text-2xs text-text-muted" for="ship-vessel-roll">{{
                t("launchSiteBody.vesselRollLabel")
              }}</label>
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.vessel_roll_deg"
                :label="t('launchSiteBody.vesselRoll')"
              >
                <input
                  id="ship-vessel-roll"
                  type="number"
                  min="-45"
                  max="45"
                  step="0.5"
                  :value="launchMode.vessel_roll_deg"
                  data-testid="ship-vessel-roll"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      vessel_roll_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="ship-launcher-elevation"
                >{{ t("launchSiteBody.launcherElevationLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.launcher_elevation_deg"
                :label="t('launchSiteBody.launcherElevation')"
              >
                <input
                  id="ship-launcher-elevation"
                  type="number"
                  min="0"
                  max="90"
                  step="1"
                  :value="launchMode.launcher_elevation_deg"
                  data-testid="ship-launcher-elevation"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      launcher_elevation_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
            <div class="space-y-1">
              <label
                class="text-2xs text-text-muted"
                for="ship-launcher-azimuth"
                >{{ t("launchSiteBody.launcherAzimuthLabel") }}</label
              >
              <ModifiedBadge
                style="display: block"
                field-path="launchMode.launcher_azimuth_deg"
                :label="t('launchSiteBody.launcherAzimuth')"
              >
                <input
                  id="ship-launcher-azimuth"
                  type="number"
                  min="-360"
                  max="720"
                  step="1"
                  :value="launchMode.launcher_azimuth_deg"
                  data-testid="ship-launcher-azimuth"
                  :class="modeInputClass"
                  @input="
                    patchLaunchMode({
                      launcher_azimuth_deg: clampEventToBounds($event),
                    })
                  "
                />
              </ModifiedBadge>
            </div>
          </div>

          <LaunchPlatformPoseVisualizer
            v-if="currentMode === 'ship'"
            :launch-mode="launchMode"
            :read-only="isReadOnly"
          />
        </section>
      </fieldset>

      <!-- J-MIS.4.3 — per-page diff panel (Rule #23 reuse of the Page12Frame /
         Page32Navigation pattern). Outside the <fieldset> so it stays
         interactive on a signed mission; self-hides when no baseline is
         present, so safe to add unconditionally. -->
      <PageDiffPanel page-prefix="launchSite" />
      <!-- J-MIS-PAGE22-LAUNCHMODE-BADGES — companion panel that rolls the 17
         launch-mode knobs (9 air + 8 ship) into one summary, mirroring
         Page 2.3's twin-panel pattern (`launchSetup` + `launchMode` for
         the launcher_type field it owns). Without this the per-field
         badges above would surface dots but no aggregate count, breaking
         the Sandbox principle of "one place that lists every
         modification on this page" (Rule #34 #2). Self-hides when no
         launchMode knob diverges. -->
      <PageDiffPanel
        page-prefix="launchMode"
        :title="t('launchSiteBody.diffPanelTitle')"
      />

      <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
    </template>
  </div>
</template>
