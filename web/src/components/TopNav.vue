<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  FileClock,
  LogOut,
  Menu,
  Package,
  ShieldCheck,
  User,
  XCircle,
} from "lucide-vue-next";
import { STAGES, type StageId } from "@/types/stages";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useGncStore } from "@/stores/useGncStore";
import { useCouplingCheck } from "@/lib/wasm/useCouplingCheck";
import { t } from "@/i18n/useI18n";
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";
import { defaultMissionSummary, defaultGncSummary } from "@/lib/wasm/types";
import CouplingDrawer from "@/components/composer/CouplingDrawer.vue";
import LanguageToggle from "@/components/LanguageToggle.vue";

const router = useRouter();
const route = useRoute();
const deps = useDependenciesStore();
const auth = useAuthStore();

const vehicle = useVehicleStore();
const missionStore = useSimulationScenarioStore();
const gncStore = useGncStore();
const coupling = useCouplingCheck();
const drawerOpen = ref(false);

const couplingIssueCount = computed(
  () => coupling.errorCount.value + coupling.warnCount.value,
);

const couplingStatus = computed<"error" | "warning" | "ok">(() => {
  if (coupling.errorCount.value > 0) return "error";
  if (coupling.warnCount.value > 0) return "warning";
  return "ok";
});

const couplingStatusIcon = computed(() => {
  if (couplingStatus.value === "error") return XCircle;
  if (couplingStatus.value === "warning") return AlertTriangle;
  return CheckCircle2;
});

const couplingStatusClass = computed(() => {
  if (couplingStatus.value === "error") return "text-danger hover:bg-danger/10";
  if (couplingStatus.value === "warning")
    return "text-warning hover:bg-warning/10";
  return "text-success hover:bg-success/10";
});

const couplingSummaryLabel = computed(() => {
  const errors = coupling.errorCount.value;
  const warnings = coupling.warnCount.value;
  const errorLabel = t("reviewBody.errorCount", {
    n: errors,
    errors: t(
      errors === 1 ? "reviewBody.errorSingular" : "reviewBody.errorPlural",
    ),
  });
  const warningLabel = t("reviewBody.warningCount", {
    n: warnings,
    warnings: t(
      warnings === 1
        ? "reviewBody.warningSingular"
        : "reviewBody.warningPlural",
    ),
  });

  return `${t("nav.couplingDrawerOpen")} · ${errorLabel} · ${warningLabel}`;
});

// Re-run coupling check when any store changes
watch(
  [() => vehicle.draft, () => missionStore.draft, () => gncStore.draft],
  () => {
    const spec = vehicleDraftToDesignSpec(vehicle.draft);
    if (!spec) return;

    // Build MissionSummary from draft
    const md = missionStore.draft;
    const ms = {
      ...defaultMissionSummary(),
      launch_angle_deg: md.launchSetup?.elevation_deg ?? 90,
      has_target: md.target != null,
      target_moving: md.target?.type === "moving",
      target_range_m: 0,
    };

    // Build GncSummary from draft
    const gd = gncStore.draft;
    const gs = {
      ...defaultGncSummary(),
      has_guidance_terminal:
        gd.guidance?.perPhase?.terminal === "pn" ||
        gd.guidance?.perPhase?.terminal === "apn",
      uses_canards: gd.allocation?.backend === "blended",
      control_bandwidth_hz: 0,
      pn_gain: gd.guidance?.pnGain ?? 3,
    };

    coupling.check(spec, ms, gs);
  },
  { deep: true, immediate: true },
);

const menuOpen = ref(false);
function toggleMenu() {
  menuOpen.value = !menuOpen.value;
}
function closeMenu() {
  menuOpen.value = false;
}

// Primary menu — collapses the previously-inline 14-link strip into a
// single hamburger trigger + popover panel. Reduces visual noise in the
// header chrome (Rule #94 §4 — cognitive load discipline: ≤ ~7 surfaces
// visible at rest) while keeping every route one click away.
const mainMenuOpen = ref(false);
function toggleMainMenu() {
  mainMenuOpen.value = !mainMenuOpen.value;
}
function closeMainMenu() {
  mainMenuOpen.value = false;
}
function openLink(name: string) {
  closeMainMenu();
  router.push({ name });
}

// Outside-click + Esc close every `[data-topnav-dropdown]` block at once
// (primary menu + user menu — any future dropdown gets the behaviour for
// free by adding the data-attribute marker).
function onDocClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null;
  if (!target) return;
  if (!target.closest("[data-topnav-dropdown]")) {
    closeMenu();
    closeMainMenu();
  }
}
function onDocKey(e: KeyboardEvent) {
  if (e.key === "Escape") {
    closeMenu();
    closeMainMenu();
  }
}

async function logout() {
  await auth.logout();
  closeMenu();
  await router.push({ name: "login" });
}

function goAudit() {
  closeMenu();
  router.push({ name: "audit" });
}

function goCompliance() {
  closeMenu();
  router.push({ name: "compliance.dashboard" });
}

function goCertPack() {
  closeMenu();
  router.push({ name: "cert.pack" });
}

// Become opaque after slight scroll — Apple-style glass nav.
const scrolled = ref(false);
function onScroll() {
  scrolled.value = window.scrollY > 12;
}
onMounted(() => {
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });
  document.addEventListener("click", onDocClick);
  document.addEventListener("keydown", onDocKey);
});
onUnmounted(() => {
  window.removeEventListener("scroll", onScroll);
  document.removeEventListener("click", onDocClick);
  document.removeEventListener("keydown", onDocKey);
});

// TopNav links — every production route is reachable from here.
// `Docs` is a future route — rendered as a disabled placeholder
// inside the panel (Rule #36 honest output: don't hide what's coming).
//
// J-I18N.AR-EXPAND (2026-06-05) — `label` becomes `labelKey` (i18n
// dot-path resolved at render via `t()`), so `<html lang>` flips
// translate the nav reactively. The route `name` stays in Latin
// script because it's a router identifier, not display text. The
// `match` predicate keys off `labelKey` (stable across locales) for
// the active-link highlight so the highlight survives locale flips.
const regularLinks = [
  {
    labelKey: "nav.library",
    name: "rocket-library",
    match: (n: string) => n === "rocket-library",
  },
  // J-R7.34.8 — Sandbox Mode scenario library (saved {vehicle, mission,
  // gnc} bundles). Sits next to the rocket Library so operators see
  // both catalog + their own variants in the same nav cluster.
  {
    labelKey: "nav.scenarios",
    name: "scenarios.library",
    match: (n: string) => n.startsWith("scenarios."),
  },
  {
    labelKey: "nav.landmarks",
    name: "landmarks.catalog",
    match: (n: string) => n.startsWith("landmarks."),
  },
  {
    labelKey: "nav.pipeline",
    name: "stage.vehicle",
    match: (n: string) => n.startsWith("stage."),
  },
  // R3.2 — UniversalSpec v2 wizard (was reachable only via direct URL).
  {
    labelKey: "nav.designer",
    name: "rocket.designer",
    match: (n: string) => n === "rocket.designer",
  },
  // GCS section — list is the entry point; sub-views (commands / cockpit)
  // are surfaced as their own top-level links so operators can jump
  // straight to either without going through the flight list.
  {
    labelKey: "nav.gcs",
    name: "gcs.list",
    match: (n: string) =>
      n === "gcs.list" ||
      (n.startsWith("gcs.") && n !== "gcs.commands" && n !== "gcs.cockpit"),
  },
  // R5.12 — 5-stage command tracker.
  {
    labelKey: "nav.commands",
    name: "gcs.commands",
    match: (n: string) => n === "gcs.commands",
  },
  // R5.14 — Mission awareness cockpit (recommendations + impact map).
  {
    labelKey: "nav.cockpit",
    name: "gcs.cockpit",
    match: (n: string) => n === "gcs.cockpit",
  },
  // R5.0 — Hardware digital twin (FC + servos + sensors + buses 3D view).
  {
    labelKey: "nav.bench",
    name: "bench.twin",
    match: (n: string) => n.startsWith("bench."),
  },
  // R6.x — Manufacturing traveler database (per-rocket QC / ATP traceability).
  {
    labelKey: "nav.travelers",
    name: "manufacturing.travelers",
    match: (n: string) => n.startsWith("manufacturing."),
  },
  // R3.15.9 — MDB Browser (parameters / commands / algorithms catalog).
  {
    labelKey: "nav.mdb",
    name: "mdb.browser",
    match: (n: string) => n.startsWith("mdb."),
  },
  // R5.13 — MCAP archive replay (post-mortem).
  {
    labelKey: "nav.replay",
    name: "mission.replay",
    match: (n: string) => n === "mission.replay",
  },
  // J-R7.5.3 — Design Reviewer Studio (Stevens.G* design tools).
  {
    labelKey: "nav.design",
    name: "design.studio",
    match: (n: string) => n.startsWith("design."),
  },
] as const;

const activeLink = computed(() => {
  const n = (route.name as string) ?? "";
  // Match by labelKey (locale-invariant) — the visible label is
  // `t(labelKey)` and flips with the toggle, but the highlight
  // identity stays the same.
  return regularLinks.find((l) => l.match(n))?.labelKey ?? null;
});

// Show the pipeline strip only when in a stage route
const inPipeline = computed(
  () => (route.name as string | undefined)?.startsWith("stage.") ?? false,
);

// Route identity, rather than hover or approval state, owns the persistent
// "you are here" label. Nested stage routes (for example Cinema) inherit the
// nearest stage route prefix so the pipeline stays legible throughout a stage.
const currentPipelineStageId = computed<StageId | null>(() => {
  const routeName = (route.name as string | undefined) ?? "";
  const current = STAGES.find(
    (stage) =>
      routeName === stage.routeName ||
      routeName.startsWith(`${stage.routeName}.`),
  );
  return current?.id ?? deps.activeStageId ?? null;
});

function isCurrentPipelineStage(id: StageId): boolean {
  return currentPipelineStageId.value === id;
}

function dotClass(id: StageId): string {
  const status = deps.statusOf(id);
  switch (status) {
    case "approved":
      return "bg-success";
    case "active":
      return "bg-accent ring-2 ring-accent/30";
    case "invalidated":
      return "bg-warning";
    case "pending":
      return "bg-text-muted";
    case "locked":
    default:
      return "bg-line";
  }
}

function tooltipFor(id: StageId): string {
  const meta = STAGES.find((s) => s.id === id);
  if (!meta) return "";
  // `pipeline.stages.<id>.title` falls back to English via the i18n
  // chain, so this works even for partly-translated catalogues.
  const title = t(`pipeline.stages.${id}.title`);
  const status = t(`pipeline.status.${deps.statusOf(id)}`);
  return `${title} · ${status}`;
}

/** Short-label for the pipeline strip dot caption. */
function shortLabelFor(id: StageId): string {
  return t(`pipeline.stages.${id}.shortLabel`);
}
</script>

<template>
  <nav
    class="fixed inset-x-0 top-0 z-50 transition-all duration-300 ease-aerospace"
    :class="
      scrolled || inPipeline
        ? 'border-b border-white/[0.05] bg-graphite/85 backdrop-blur-2xl backdrop-saturate-150'
        : 'border-b border-transparent bg-transparent'
    "
    aria-label="Primary"
  >
    <div
      class="mx-auto flex h-12 min-w-0 max-w-screen-2xl items-center px-3 sm:px-6"
    >
      <!-- Brand -->
      <button
        class="group flex shrink-0 items-center gap-2"
        @click="router.push({ name: 'home' })"
      >
        <span
          class="font-display text-sm font-semibold tracking-tight text-text-primary"
        >
          {{ t("nav.brand") }}
        </span>
        <span
          class="hidden text-2xs text-text-muted opacity-0 transition-opacity duration-300 group-hover:opacity-100 md:inline"
        >
          {{ t("nav.brandTagline") }}
        </span>
      </button>

      <!-- Primary menu — one trigger keeps the production routes reachable
           from a compact popover (Rule #94 §4 cognitive-load discipline).
           Active-link highlight is preserved inside the panel via the
           same `activeLink` computed, so the operator still sees where
           they are after opening it.

           Visible at every viewport (no `md:` gate) — the inline `<ul>`
           was `md:flex` only, which left mobile / narrow viewports with
           no nav at all. Collapsing to a single button + popover fixes
           that gap too. -->
      <div class="ms-2 min-w-0 sm:ms-6 relative" data-topnav-dropdown>
        <button
          type="button"
          class="flex items-center gap-1.5 rounded-md px-2 py-1 font-display text-2xs font-medium text-text-secondary transition-colors hover:text-text-primary"
          :class="mainMenuOpen ? 'text-text-primary bg-white/[0.04]' : ''"
          :aria-haspopup="'menu'"
          :aria-expanded="mainMenuOpen"
          :aria-label="t('nav.menuOpen')"
          data-test="nav-menu-trigger"
          @click.stop="toggleMainMenu"
        >
          <Menu :size="14" :stroke-width="1.6" />
          <span>{{ t("nav.menu") }}</span>
          <ChevronDown
            :size="10"
            :stroke-width="1.8"
            class="transition-transform"
            :class="mainMenuOpen ? 'rotate-180' : ''"
          />
        </button>

        <Transition
          enter-active-class="transition duration-150 ease-aerospace"
          enter-from-class="opacity-0 -translate-y-1"
          leave-active-class="transition duration-100 ease-aerospace"
          leave-to-class="opacity-0 -translate-y-1"
        >
          <div
            v-if="mainMenuOpen"
            role="menu"
            :aria-label="t('nav.primary')"
            class="absolute start-0 top-full mt-1 w-60 overflow-hidden rounded-md border border-white/[0.06] bg-graphite/95 backdrop-blur-xl"
          >
            <!-- Production links; Docs remains a disabled placeholder below. -->
            <button
              v-for="link in regularLinks"
              :key="link.labelKey"
              role="menuitem"
              class="flex w-full items-center justify-between border-b border-white/[0.03] px-3 py-2 text-start text-2xs transition-colors hover:bg-white/[0.04]"
              :class="
                activeLink === link.labelKey
                  ? 'bg-white/[0.04] text-text-primary'
                  : 'text-text-secondary hover:text-text-primary'
              "
              @click="openLink(link.name)"
            >
              <span>{{ t(link.labelKey) }}</span>
              <span
                v-if="activeLink === link.labelKey"
                class="text-[9px] uppercase tracking-widest text-accent"
                aria-hidden="true"
                >·</span
              >
            </button>

            <!-- Docs placeholder — kept disabled until the route exists, but
                 still visible so the operator knows it's planned (Rule #36 —
                 honest output: don't hide what's coming). -->
            <a
              href="#"
              class="flex cursor-default items-center border-t border-white/[0.06] px-3 py-2 text-2xs text-text-muted opacity-50"
              tabindex="-1"
              aria-disabled="true"
              @click.prevent
            >
              {{ t("nav.docs") }}
            </a>
          </div>
        </Transition>
      </div>
      <!-- Pipeline strip — visible only inside /stage/* routes -->
      <div
        v-if="inPipeline"
        class="ms-4 hidden min-w-0 flex-1 items-center border-s border-white/[0.05] ps-4 lg:flex"
        role="group"
        data-testid="pipeline-region"
        :aria-label="
          t('pipeline.stripLabel', {
            done: deps.approvedCount,
            total: STAGES.length,
          })
        "
      >
        <span
          class="shrink-0 text-2xs tabular-nums text-text-muted"
          :title="
            t('pipeline.stripLabel', {
              done: deps.approvedCount,
              total: STAGES.length,
            })
          "
        >
          {{
            t("nav.pipelineCounter", {
              done: deps.approvedCount,
              total: STAGES.length,
            })
          }}
          <span v-if="deps.invalidatedCount > 0" class="ms-1 text-warning">
            ·
            {{ t("nav.pipelineInvalidated", { count: deps.invalidatedCount }) }}
          </span>
        </span>
        <ol
          class="mx-4 flex min-w-0 max-w-3xl flex-1 items-center justify-between"
          data-testid="pipeline-sequence"
        >
          <li
            v-for="s in STAGES"
            :key="s.id"
            class="flex min-w-0 flex-1 justify-center"
          >
            <button
              class="group flex min-w-7 max-w-20 flex-1 flex-col items-center justify-center gap-1 px-1 py-1"
              :title="tooltipFor(s.id)"
              :aria-label="tooltipFor(s.id)"
              :aria-current="isCurrentPipelineStage(s.id) ? 'step' : undefined"
              :data-current-stage="
                isCurrentPipelineStage(s.id) ? 'true' : undefined
              "
              data-testid="pipeline-stage-button"
              @click="router.push({ name: s.routeName })"
            >
              <span
                class="block h-1.5 w-6 rounded-full transition-colors"
                :class="dotClass(s.id)"
                aria-hidden="true"
              />
              <span
                class="whitespace-nowrap font-mono text-[10px] leading-none transition-colors"
                :class="
                  isCurrentPipelineStage(s.id)
                    ? 'inline text-accent'
                    : 'inline text-text-muted group-hover:text-text-secondary'
                "
                data-testid="pipeline-stage-label"
              >
                {{ shortLabelFor(s.id) }}
              </span>
            </button>
          </li>
        </ol>

      </div>

      <!-- One aggregate integrity surface replaces the three repeated
           Vehicle / Mission / GNC badges. It deliberately sits outside the
           lg-only sequence so the same single trigger remains reachable on
           narrow screens without adding a second header row. -->
      <button
        v-if="inPipeline"
        type="button"
        class="ms-auto flex h-7 min-w-7 shrink-0 items-center justify-center gap-1 rounded-md border border-white/[0.06] px-1.5 font-mono text-[10px] transition-colors lg:ms-3"
        :class="couplingStatusClass"
        :aria-label="couplingSummaryLabel"
        :aria-expanded="drawerOpen"
        :title="couplingSummaryLabel"
        :data-coupling-status="couplingStatus"
        aria-controls="coupling-drawer"
        data-testid="coupling-summary-button"
        @click="drawerOpen = true"
      >
        <component
          :is="couplingStatusIcon"
          :size="13"
          :stroke-width="1.7"
          aria-hidden="true"
        />
        <span
          v-if="couplingIssueCount > 0"
          class="font-semibold tabular-nums"
        >
          {{ couplingIssueCount }}
        </span>
      </button>

      <!-- Right cluster — language + user read as one account surface -->
      <div
        class="flex shrink-0 items-center"
        :class="inPipeline ? 'ms-1 sm:ms-2' : 'ms-auto'"
      >
        <div
          class="flex items-center gap-1 rounded-full border border-white/[0.05] bg-white/[0.025] px-1 py-0.5"
        >
          <!-- Language toggle — visible on every route (incl. /login) so a
               first-visit Arabic operator can flip before signing in. -->
          <LanguageToggle />
          <div class="relative" data-topnav-dropdown>
            <button
              class="flex items-center gap-2 rounded-full px-2 py-1 text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
              :aria-label="t('nav.userMenu')"
              @click.stop="toggleMenu"
            >
              <User :size="14" :stroke-width="1.5" />
              <span
                v-if="auth.user"
                class="hidden text-2xs tracking-wider text-text-muted sm:inline"
              >
                {{ auth.user.username }}
              </span>
              <ChevronDown
                :size="10"
                :stroke-width="1.8"
                class="transition-transform"
                :class="menuOpen ? 'rotate-180' : ''"
              />
            </button>
            <Transition
              enter-active-class="transition duration-150 ease-aerospace"
              enter-from-class="opacity-0 -translate-y-1"
              leave-active-class="transition duration-100 ease-aerospace"
              leave-to-class="opacity-0 -translate-y-1"
            >
              <div
                v-if="menuOpen"
                class="absolute right-0 top-full mt-1 w-44 overflow-hidden rounded-md border border-white/[0.06] bg-graphite/95 backdrop-blur-xl"
              >
                <button
                  v-if="auth.user"
                  class="flex w-full items-center gap-2 px-3 py-2 text-start text-2xs text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
                  @click="goAudit"
                >
                  <FileClock :size="12" :stroke-width="1.6" />
                  <span>{{ t("nav.auditLog") }}</span>
                </button>
                <button
                  v-if="auth.user"
                  class="flex w-full items-center gap-2 border-t border-white/[0.04] px-3 py-2 text-start text-2xs text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
                  data-test="nav-compliance"
                  @click="goCompliance"
                >
                  <ShieldCheck :size="12" :stroke-width="1.6" />
                  <span>{{ t("nav.compliance") }}</span>
                </button>
                <button
                  v-if="auth.user"
                  class="flex w-full items-center gap-2 border-t border-white/[0.04] px-3 py-2 text-start text-2xs text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
                  data-test="nav-cert-pack"
                  @click="goCertPack"
                >
                  <Package :size="12" :stroke-width="1.6" />
                  <span>{{ t("nav.certificationPack") }}</span>
                </button>
                <button
                  v-if="auth.user"
                  class="flex w-full items-center gap-2 border-t border-white/[0.04] px-3 py-2 text-start text-2xs text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
                  @click="logout"
                >
                  <LogOut :size="12" :stroke-width="1.6" />
                  <span>{{ t("nav.signOut") }}</span>
                </button>
                <button
                  v-else
                  class="flex w-full items-center gap-2 px-3 py-2 text-start text-2xs text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary"
                  @click="
                    router.push({ name: 'login' });
                    closeMenu();
                  "
                >
                  <span>{{ t("nav.signIn") }}</span>
                </button>
              </div>
            </Transition>
          </div>
        </div>
      </div>
    </div>
  </nav>

  <CouplingDrawer
    :violations="coupling.violations.value"
    :open="drawerOpen"
    @close="drawerOpen = false"
  />
</template>
