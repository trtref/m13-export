<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ChevronLeft, ChevronRight } from 'lucide-vue-next'
import MultiDomainHero from '@/components/strategic/MultiDomainHero.vue'
import DisciplineDecisionField from '@/components/strategic/DisciplineDecisionField.vue'
import StageCommandTable from '@/components/strategic/StageCommandTable.vue'
import LiveEngineLinkField from '@/components/strategic/LiveEngineLinkField.vue'
import BeginCommandField from '@/components/strategic/BeginCommandField.vue'
import { useScenarioStore } from '@/stores/useScenarioStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useHomeSlideshow } from '@/composables/useHomeSlideshow'
import { useScrollReveal } from '@/composables/useScrollReveal'
import { useMagneticHover } from '@/composables/useMagneticHover'
import { useCountUp } from '@/composables/useCountUp'
import { useWizardEntryPoint, type StageProgress } from '@/composables/useWizardEntryPoint'
import { fetchHealth, type HealthResponse } from '@/api/health'
import { STAGES, TEST_GATE_STAGES, type StageId } from '@/types/stages'
import { t, useI18n } from '@/i18n/useI18n'

// Document direction (`ltr` / `rtl`) tracked from the i18n store so
// each slide's text content keeps its natural reading order even
// though the slideshow TRACK is force-pinned to LTR for layout
// positioning. See the track's docblock for why the track itself
// can't follow the document direction without breaking the
// translateX maths.
const { dir: documentDir } = useI18n()

/** Stage title localised via the i18n catalogue (Phase 2 — J-I18N.AR-EXPAND).
 *  Falls back through `pipeline.stages.<id>.title → en → key`, so the home
 *  page keeps rendering English even before the catalogue is fully filled. */
function stageTitle(id: StageId): string {
  return t(`pipeline.stages.${id}.title`)
}

const router = useRouter()
const scenarioStore = useScenarioStore()
// J-R7.RULE94.BLANK — the §5 'Start design' CTA below is the last of
// the 3 'Start blank' entry points to be wired through
// `vehicle.startBlankDraft()`. See the helper's docblock in
// useVehicleStore.ts for the full Rule #14/#23/#61/#77/#94 rationale.
const vehicleStore = useVehicleStore()

/**
 * §5 "Start design" CTA handler.
 *
 * J-R7.RULE94.BLANK — Pre-fix this CTA was an inline `@click="router.push(...)"`
 * which left the vehicle store untouched. Any operator returning after a
 * previous session that cloned a library rocket (Qabthah1, AIM-9 Lite, …)
 * landed on the wizard with the clone's frame + stages + mass + aero
 * fully populated — the CTA was lying about "start design = blank".
 *
 * The named handler now calls `vehicleStore.startBlankDraft()` (which
 * delegates to `reset()` + publishes the cross-tab events) before
 * navigating. See the helper's docblock for the full Rule
 * #14/#23/#61/#77/#94 cross-reference.
 */
function startDesign(): void {
  vehicleStore.startBlankDraft()
  void router.push({ name: 'stage.vehicle' })
}

// ─── Slideshow state machine (J-HOME-HORIZONTAL-NAV, 2026-06-08) ────
// The 5 sections (§1 Domains · §2 Discipline · §3 Stages · §4 Live link ·
// §5 CTA) are now laid out HORIZONTALLY in a single track. The operator
// advances slide by slide via the
// floating arrow buttons, the dot indicator, or the keyboard arrow
// keys (see `useHomeSlideshow`). Body scroll is locked while the
// home view is mounted so the page cannot scroll vertically — the
// founding operator complaint that motivated this refactor («لا اريدها
// ان تكون قابلة للتمرير للاسفل»).
const SLIDE_KEYS = ['domains', 'discipline', 'stages', 'link', 'nowBegin'] as const
type SlideKey = (typeof SLIDE_KEYS)[number]

const slideshow = useHomeSlideshow({
  total: SLIDE_KEYS.length,
})
const { index, total, canPrev, isLast, next, prev, goto } = slideshow
const { direction } = slideshow

/** Track offset in viewport widths — slide N sits at `N * 100vw`, so we
 *  translate the whole track by `-N * 100vw` to bring it into view. */
const trackTransform = computed(() => `translateX(-${index.value * 100}vw)`)
const trackTransition = computed(() =>
  direction.value === 0 ? 'transform 700ms cubic-bezier(0.16, 1, 0.3, 1)' : 'transform 760ms cubic-bezier(0.19, 1, 0.22, 1)',
)

/** Localised section names for the navigation deck's accessible labels. */
function slideLabel(key: SlideKey): string {
  return t(`home.slideshow.sections.${key}`)
}

function slideKeyAt(i: number): SlideKey {
  const clamped = Math.min(Math.max(0, Math.trunc(i)), total - 1)
  return SLIDE_KEYS[clamped] ?? SLIDE_KEYS[0]
}

function formatSlideNumber(n: number): string {
  return String(n).padStart(2, '0')
}

const activeSlideKey = computed(() => slideKeyAt(index.value))
const activeSlideLabel = computed(() => slideLabel(activeSlideKey.value))
const previousSlideLabel = computed(() => (canPrev.value ? slideLabel(slideKeyAt(index.value - 1)) : t('home.slideshow.prev')))
const nextSlideIndex = computed(() => (isLast.value ? 0 : index.value + 1))
const nextSlideLabel = computed(() => slideLabel(slideKeyAt(nextSlideIndex.value)))
const progressBarStyle = computed(() => ({
  width: `${((index.value + 1) / total) * 100}%`,
}))
const slideshowDirectionClass = computed(() => (direction.value < 0 ? 'home-slideshow--reverse' : 'home-slideshow--forward'))

// J-HOME-ENTRYPOINT — Rule #94 closure. Drives the §3 8-stages grid
// maturity dots from a single shared descriptor so the operator sees
// accurate progress instead of a decorative stage list.
const entry = useWizardEntryPoint()
const stageStateById = computed<Readonly<Record<StageId, StageProgress>>>(() => {
  const out = {} as Record<StageId, StageProgress>
  for (const row of entry.value.stageProgress) out[row.id] = row.state
  return out
})

const hasStageProgress = computed(() =>
  entry.value.stageProgress.some((row) => row.state !== 'idle'),
)

const homeStageMarkers = computed(() =>
  STAGES.map((stage) => ({
    id: stage.id,
    number: stage.number,
    title: stageTitle(stage.id),
    state: stageStateById.value[stage.id],
    gate: TEST_GATE_STAGES.has(stage.id),
  })),
)

function openStageFromHome(id: string): void {
  const stage = STAGES.find((row) => row.id === id)
  if (stage) void router.push({ name: stage.routeName })
}

// Engine link
const health = ref<HealthResponse | null>(null)
const linkOnline = ref<boolean | null>(null)

onMounted(async () => {
  // Engine probe + scenario list refresh can race — each feeds a
  // different downstream surface. A scenario refresh failure leaves
  // the home progress descriptor in first-visit shape, which is a
  // valid DAL-D fallback and never a blocking toast.
  const [healthResult] = await Promise.allSettled([
    fetchHealth(),
    scenarioStore.refresh().catch(() => {
      /* swallow — first-visit mode is a valid fallback (Rule #56) */
    }),
  ])

  if (healthResult.status === 'fulfilled') {
    health.value = healthResult.value
    linkOnline.value = true
  } else {
    linkOnline.value = false
  }
})

// Reveal hooks — IntersectionObserver still fires when each slide is
// translated into view via the track's `transform`, so the apple-style
// content reveal continues to work on horizontal navigation.
const { target: r1, revealed: r1v } = useScrollReveal({ threshold: 0.2 })
const { target: r2, revealed: r2v } = useScrollReveal({ threshold: 0.15 })
const { target: r3, revealed: r3v } = useScrollReveal({ threshold: 0.15 })
const { target: r4, revealed: r4v } = useScrollReveal({ threshold: 0.2 })
const { target: rDomains, revealed: rDomainsV } = useScrollReveal({
  threshold: 0.2,
})

// Magnetic CTA affordance for the final §5 action.
const { target: ctaFinal } = useMagneticHover(0.2)

// Counter animations (driven once Section 4 reveals)
const { value: presetAnim } = useCountUp(() => health.value?.presets?.length ?? 0, {
  duration: 1100,
  start: () => r3v.value && health.value !== null,
})
const { value: stageAnim } = useCountUp(() => STAGES.length, {
  duration: 1100,
  start: () => r3v.value,
})

/** Next-button label — Rule #56 (label semantic conditional): the
 *  affordance switches from "next" to "back to start" on the final
 *  slide so the operator has a clear loop-back action without a
 *  separate "restart" control. */
const nextButtonLabel = computed(() => (isLast.value ? t('home.slideshow.backToStart') : t('home.slideshow.next')))

function onNextClick(): void {
  if (isLast.value) {
    goto(0)
  } else {
    next()
  }
}
</script>

<template>
  <!--
    J-HOME-HORIZONTAL-NAV (2026-06-08) — the homepage is now a 5-slide
    horizontal slideshow instead of a vertical-scroll narrative. Body
    scroll is locked by `useHomeSlideshow` so the operator can NEVER
    scroll the page down; everything that used to live below the fold
    is reached by pressing the next-button (or ArrowRight / PageDown).
    The track is forced to LTR layout so slide 0 sits visually on the
    LEFT and the next-button advances toward the RIGHT — matching the
    operator's "ننتقل الى اليمين" wording verbatim in both EN and AR.
  -->
  <div
    class="home-slideshow relative h-[calc(100vh-3rem)] w-full overflow-hidden"
    :class="slideshowDirectionClass"
    role="region"
    :aria-roledescription="t('home.slideshow.hint')"
    :aria-label="t('home.slideshow.progress', { n: index + 1, total })"
  >
    <!-- ═══════════════════════════════════════════════════════════
         AMBIENT MESH GRADIENT — lives across the whole slideshow
         (sits behind the track so it does not move with the slides).
         ═══════════════════════════════════════════════════════ -->
    <div
      aria-hidden="true"
      class="pointer-events-none absolute inset-0 -z-30 overflow-hidden"
    >
      <div
        class="absolute -inset-[20%] animate-mesh-flow"
        style="
          background:
            radial-gradient(circle at 22% 35%, rgba(79, 184, 214, 0.14), transparent 40%),
            radial-gradient(circle at 78% 28%, rgba(122, 201, 223, 0.08), transparent 44%),
            radial-gradient(circle at 50% 80%, rgba(79, 184, 214, 0.06), transparent 52%),
            radial-gradient(circle at 12% 78%, rgba(60, 130, 170, 0.06), transparent 46%);
          filter: blur(20px);
        "
      />
    </div>

    <!-- ═══════════════════════════════════════════════════════════
         HORIZONTAL TRACK — width = total × 100vw.
         `dir="ltr"` forces the slide layout to LEFT-to-RIGHT regardless
         of the document direction. Absolute positioning with the
         PHYSICAL `left: 0` anchor (Tailwind's `left-0`, not the logical
         `start-0`) keeps slide 0 pinned to the physical left edge in
         BOTH EN and AR — without it the RTL document direction would
         anchor the overflowing track on the right, so the viewport
         would render the last slide at `translateX(0)` instead of
         slide 0. The translateX values stay in physical pixels, so
         the math is identical for both locales.
         ═══════════════════════════════════════════════════════ -->
    <div
      class="home-slideshow__track absolute inset-y-0 left-0 flex h-full will-change-transform"
      :style="{
        width: `${total * 100}vw`,
        transform: trackTransform,
        transition: trackTransition,
      }"
      dir="ltr"
      data-rule94-section="home-slideshow-track"
    >
      <!-- ─── SLIDE 0: §1 Multi-Domain Operations ──────────────── -->
      <section
        ref="rDomains"
        class="relative isolate flex h-full w-screen flex-shrink-0 items-center overflow-hidden transition-all duration-1000 ease-aerospace"
        :class="rDomainsV ? 'opacity-100' : 'opacity-0'"
        :dir="documentDir"
        :aria-label="slideLabel('domains')"
      >
        <div
          class="relative h-full w-full"
          style="
            background:
              radial-gradient(ellipse 70% 50% at 50% 60%, rgba(79, 184, 214, 0.08) 0%, transparent 70%),
              linear-gradient(180deg, #050708 0%, #060c14 45%, #050708 100%);
          "
        >
          <MultiDomainHero v-if="rDomainsV" />

          <!-- Editorial overlay (left side, absolute) -->
          <div
            class="pointer-events-none absolute inset-y-0 start-0 z-10 flex w-full max-w-2xl flex-col justify-center px-6 sm:px-12 md:max-w-xl lg:max-w-2xl lg:px-20"
          >
            <div class="text-2xs text-accent">
              {{ t('home.domains.eyebrow') }}
            </div>
            <h2
              class="mt-6 font-display font-light text-text-primary"
              style="font-size: clamp(2rem, 5.2vw, 4.4rem); line-height: 1.02; letter-spacing: -0.028em"
            >
              {{ t('home.domains.titleLine1') }}<br>
              <span class="text-text-secondary">{{ t('home.domains.titleAccent') }}</span>
            </h2>
            <p class="mt-7 max-w-sm text-md font-light leading-relaxed text-text-secondary">
              {{ t('home.domains.subtitle') }}
            </p>

            <ul class="mt-10 space-y-2.5 text-sm font-light">
              <li class="flex items-center gap-3">
                <span class="h-1 w-1 rounded-full bg-accent" />
                <span class="w-20 text-2xs tracking-widest text-text-muted">{{ t('home.domains.labels.space') }}</span>
                <span class="text-text-primary">{{ t('home.domains.bullets.space') }}</span>
              </li>
              <li class="flex items-center gap-3">
                <span class="h-1 w-1 rounded-full bg-accent" />
                <span class="w-20 text-2xs tracking-widest text-text-muted">{{ t('home.domains.labels.aircraft') }}</span>
                <span class="text-text-primary">{{ t('home.domains.bullets.aircraft') }}</span>
              </li>
              <li class="flex items-center gap-3">
                <span class="h-1 w-1 rounded-full bg-accent" />
                <span class="w-20 text-2xs tracking-widest text-text-muted">{{ t('home.domains.labels.drone') }}</span>
                <span class="text-text-primary">{{ t('home.domains.bullets.drone') }}</span>
              </li>
              <li class="flex items-center gap-3">
                <span class="h-1 w-1 rounded-full bg-accent" />
                <span class="w-20 text-2xs tracking-widest text-text-muted">{{ t('home.domains.labels.ground') }}</span>
                <span class="text-text-primary">{{ t('home.domains.bullets.ground') }}</span>
              </li>
              <li class="flex items-center gap-3">
                <span class="h-1 w-1 rounded-full bg-accent" />
                <span class="w-20 text-2xs tracking-widest text-text-muted">{{ t('home.domains.labels.maritime') }}</span>
                <span class="text-text-primary">{{ t('home.domains.bullets.maritime') }}</span>
              </li>
            </ul>
          </div>

          <!-- Bottom-edge mono caption — lifted above the navigation deck. -->
          <div
            class="pointer-events-none absolute inset-x-0 bottom-32 z-10 hidden items-center justify-between px-6 text-2xs text-text-muted sm:flex sm:px-12 lg:px-20"
          >
            <span>{{ t('home.domains.caption') }}</span>
            <span class="hidden sm:inline">{{ t('home.domains.conceptRender') }}</span>
          </div>
        </div>
      </section>

      <!-- ─── SLIDE 1: §2 Discipline ──────────────────────────── -->
      <section
        class="discipline-slide relative flex h-full w-screen flex-shrink-0 items-center justify-center overflow-hidden bg-graphite-deeper px-6"
        :dir="documentDir"
        :aria-label="slideLabel('discipline')"
      >
        <DisciplineDecisionField :active="index === 1" />

        <!-- Subtle vertical glow line -->
        <div
          aria-hidden="true"
          class="absolute left-1/2 top-0 h-32 w-px -translate-x-1/2"
          style="background: linear-gradient(180deg, rgba(79, 184, 214, 0.4), transparent)"
        />

        <div
          ref="r1"
          class="relative z-10 mx-auto max-w-4xl text-center transition-all duration-1000 ease-aerospace"
          :class="r1v ? 'translate-y-0 opacity-100' : 'translate-y-12 opacity-0'"
        >
          <div class="text-2xs text-accent">
            {{ t('home.discipline.eyebrow') }}
          </div>
          <h2
            class="mt-7 font-display font-light text-text-primary"
            style="font-size: clamp(2rem, 5.5vw, 4.5rem); line-height: 1.05; letter-spacing: -0.025em"
          >
            {{ t('home.discipline.titleLine1') }}<br>
            <span class="text-text-secondary">{{ t('home.discipline.titleAccent') }}</span>
          </h2>
          <p class="mx-auto mt-10 max-w-xl text-md font-light leading-relaxed text-text-secondary">
            {{ t('home.discipline.subtitle') }}
          </p>
        </div>
      </section>

      <!-- ─── SLIDE 2: §3 The 8 Stages ────────────────────────── -->
      <section
        class="stages-slide relative flex h-full w-screen flex-shrink-0 items-center overflow-hidden px-6"
        :dir="documentDir"
        :aria-label="slideLabel('stages')"
      >
        <StageCommandTable
          :active="index === 2"
          :stages="homeStageMarkers"
          @select="openStageFromHome"
        />

        <div
          ref="r2"
          class="stages-command-copy relative z-10 transition-all duration-1000 ease-aerospace"
          :class="r2v ? 'translate-y-0 opacity-100' : 'translate-y-12 opacity-0'"
        >
          <div class="text-2xs text-accent">
            {{ t('home.stages.eyebrow') }}
          </div>
          <h2 class="stages-command-copy__title mt-6 text-text-primary">
            {{ t('home.stages.titleLine1') }}<br>
            <span class="text-text-secondary">{{ t('home.stages.titleAccent') }}</span>
          </h2>

          <div
            class="stages-command-copy__meta"
            data-testid="home-stage-ops-board"
            aria-hidden="true"
          >
            <span>MISSION CHAIN</span>
            <span>{{ String(STAGES.length).padStart(2, '0') }} NODES</span>
            <span>{{ String(TEST_GATE_STAGES.size).padStart(2, '0') }} TEST GATES</span>
          </div>

          <div
            v-if="hasStageProgress"
            class="stages-command-copy__legend mt-8"
            data-testid="home-stage-legend"
          >
            <span class="stages-command-copy__legend-title">
              {{ t('home.stages.legend.title') }}
            </span>
            <span class="inline-flex items-center gap-1.5">
              <span
                class="h-2 w-2 rounded-full bg-accent"
                aria-hidden="true"
              />
              {{ t('home.stages.legend.started') }}
            </span>
            <span class="inline-flex items-center gap-1.5">
              <span
                class="h-2 w-2 rounded-full bg-emerald-400"
                aria-hidden="true"
              />
              {{ t('home.stages.legend.signed') }}
            </span>
            <span class="inline-flex items-center gap-1.5">
              <span
                class="h-2 w-2 rounded-full bg-amber-400 shadow-[0_0_4px_rgba(251,191,36,0.6)]"
                aria-hidden="true"
              />
              {{ t('home.stages.legend.locked') }}
            </span>
          </div>
        </div>
      </section>

      <!-- ─── SLIDE 3: §4 Live Link + telemetry numbers ────────── -->
      <section
        class="link-slide relative flex h-full w-screen flex-shrink-0 items-center overflow-hidden px-6"
        :dir="documentDir"
        :aria-label="slideLabel('link')"
      >
        <LiveEngineLinkField
          :active="index === 3"
          :online="linkOnline"
          :status="health?.status"
          :version="health?.version"
          :preset-count="health?.presets?.length ?? 0"
          :stage-count="STAGES.length"
        />
        <div
          ref="r3"
          class="link-command-copy relative z-10 transition-all duration-1000 ease-aerospace"
          :class="r3v ? 'translate-y-0 opacity-100' : 'translate-y-12 opacity-0'"
        >
          <div>
            <div class="text-2xs text-accent">
              {{ t('home.link.eyebrow') }}
            </div>
            <h2
              class="mt-7 font-display font-light text-text-primary"
              style="font-size: clamp(1.75rem, 4.6vw, 3.5rem); line-height: 1.06; letter-spacing: -0.025em"
            >
              {{ t('home.link.titleLine1') }}<br>
              <span class="text-text-secondary">{{ t('home.link.titleAccent') }}</span>
            </h2>
            <p class="mt-7 max-w-md text-md font-light leading-relaxed text-text-secondary">
              {{ t('home.link.subtitle') }}
            </p>

            <div class="link-command-copy__metrics">
              <div class="link-command-copy__metric">
                <div class="text-2xs text-text-muted">
                  {{ t('home.link.stages') }}
                </div>
                <div
                  class="mt-1 font-display tabular-nums text-text-primary"
                  style="font-size: 2.5rem; font-weight: 200; letter-spacing: -0.04em; line-height: 1"
                >
                  {{ Math.round(stageAnim) }}
                </div>
              </div>
              <div class="link-command-copy__metric">
                <div class="text-2xs text-text-muted">
                  {{ t('home.link.presets') }}
                </div>
                <div
                  class="mt-1 font-display tabular-nums text-text-primary"
                  style="font-size: 2.5rem; font-weight: 200; letter-spacing: -0.04em; line-height: 1"
                >
                  {{ String(Math.round(presetAnim)).padStart(2, '0') }}
                </div>
              </div>
              <div class="link-command-copy__metric link-command-copy__metric--wide">
                <div class="text-2xs text-text-muted">
                  {{ t('home.link.engine') }}
                </div>
                <div class="mt-1 inline-flex items-center gap-2 font-mono text-xs uppercase tracking-[0.16em]">
                  <span
                    class="h-2 w-2 transition-colors"
                    :class="
                      linkOnline === true
                        ? 'bg-success shadow-[0_0_12px_rgba(45,212,114,0.65)]'
                        : linkOnline === false
                          ? 'bg-danger'
                          : 'bg-text-muted'
                    "
                    aria-hidden="true"
                  />
                  <span :class="linkOnline === true ? 'text-success' : linkOnline === false ? 'text-danger' : 'text-text-muted'">
                    {{ linkOnline === true ? 'ONLINE' : linkOnline === false ? 'OFFLINE' : 'PROBE' }}
                    · {{ health?.status ?? '—' }}
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- ─── SLIDE 4: §5 CTA — Now, begin. ─────────────────────── -->
      <section
        class="begin-slide relative flex h-full w-screen flex-shrink-0 items-center overflow-hidden px-6"
        :dir="documentDir"
        :aria-label="slideLabel('nowBegin')"
      >
        <BeginCommandField :active="index === 4" />
        <div
          ref="r4"
          class="begin-command-copy relative z-10 transition-all duration-1000 ease-aerospace"
          :class="r4v ? 'translate-y-0 opacity-100' : 'translate-y-12 opacity-0'"
        >
          <div class="begin-command-copy__text">
            <span class="begin-command-copy__kicker">ENTRY GATE 01</span>
            <h2
              class="font-display font-light text-text-primary"
              style="font-size: clamp(2.75rem, 7vw, 6.4rem); line-height: 0.98; letter-spacing: -0.02em"
            >
              {{ t('home.nowBegin.eyebrow') }}
            </h2>
            <p class="mt-8 max-w-md text-md font-light leading-relaxed text-text-secondary">
              {{ t('home.nowBegin.subtitle') }}
            </p>
          </div>

          <div
            class="begin-command-panel"
            aria-label="Entry commands"
          >
            <button
              ref="ctaFinal"
              class="begin-command-action begin-command-action--primary"
              data-testid="home-cta-start-design"
              @click="startDesign"
            >
              <span class="begin-command-action__index">01</span>
              <span class="begin-command-action__body">
                <strong>{{ t('home.nowBegin.ctaPrimary') }}</strong>
                <small>vehicle identity · frame · stages</small>
              </span>
              <span class="begin-command-action__arrow">→</span>
            </button>
            <button
              class="begin-command-action"
              @click="router.push({ name: 'rocket-library' })"
            >
              <span class="begin-command-action__index">LIB</span>
              <span class="begin-command-action__body">
                <strong>{{ t('home.nowBegin.ctaSecondary') }}</strong>
                <small>catalog reference · signed variants</small>
              </span>
              <span class="begin-command-action__arrow">↗</span>
            </button>
          </div>
        </div>
      </section>
    </div>

    <!-- ═══════════════════════════════════════════════════════════
         NAV CHROME — floating prev/next arrows + dot indicator.
         Sits ABOVE the track (z-30) and BELOW the TopNav (z-50).
         The prev button is hidden on slide 0, the next button
         relabels as "back to start" on the last slide (Rule #56
         label-semantic conditional + Rule #94 condition #5 mental
         model: the operator always sees their next action).
         ═══════════════════════════════════════════════════════ -->

    <!-- Prev (physical LEFT, in both EN + AR — matches the LTR track) -->
    <button
      v-if="canPrev"
      type="button"
      class="home-slideshow__nav-button home-slideshow__nav-button--desktop home-slideshow__nav-button--prev fixed left-4 top-1/2 z-30 hidden h-12 w-12 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-graphite/70 text-white/75 shadow-lg backdrop-blur-md transition-all duration-300 hover:border-accent/50 hover:bg-graphite/90 hover:text-accent md:flex"
      :aria-label="t('home.slideshow.prev')"
      data-testid="home-slideshow-prev"
      @click="prev"
    >
      <ChevronLeft
        class="home-slideshow__nav-icon"
        :size="22"
        :stroke-width="1.6"
      />
    </button>

    <!-- Next (physical RIGHT — matches "ننتقل الى اليمين") -->
    <button
      type="button"
      class="home-slideshow__nav-button home-slideshow__nav-button--desktop home-slideshow__nav-button--next fixed right-4 top-1/2 z-30 hidden h-12 w-12 -translate-y-1/2 items-center justify-center rounded-full border border-accent/40 bg-accent/15 text-accent shadow-lg backdrop-blur-md transition-all duration-300 hover:border-accent/70 hover:bg-accent/25 md:flex"
      :class="{ 'home-slideshow__nav-button--loop': isLast }"
      :aria-label="nextButtonLabel"
      data-testid="home-slideshow-next"
      @click="onNextClick"
    >
      <!-- Use a "double-chevron" feel on last-slide so the loop-back
           affordance is visually distinct from the "advance" arrow. -->
      <component
        :is="isLast ? ChevronLeft : ChevronRight"
        class="home-slideshow__nav-icon"
        :size="22"
        :stroke-width="1.7"
      />
    </button>

    <div
      v-if="direction !== 0"
      :key="index"
      aria-hidden="true"
      class="home-slideshow__transition-sweep pointer-events-none fixed inset-y-0 z-20"
    />

    <!-- Professional navigation deck — section names + progress + commands. -->
    <div
      class="home-slideshow__deck fixed inset-x-0 z-30 px-3 sm:px-6"
      role="navigation"
      :aria-label="t('home.slideshow.progress', { n: index + 1, total })"
      data-testid="home-slideshow-deck"
    >
      <div class="home-slideshow__deck-shell">
        <button
          type="button"
          class="home-slideshow__deck-command home-slideshow__deck-command--prev"
          :disabled="!canPrev"
          :aria-label="t('home.slideshow.prev') + ' — ' + previousSlideLabel"
          @click="prev"
        >
          <ChevronLeft
            :size="17"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          <span>
            <small>{{ t('home.slideshow.prev') }}</small>
            <strong>{{ previousSlideLabel }}</strong>
          </span>
        </button>

        <div class="home-slideshow__deck-center">
          <div class="home-slideshow__deck-current">
            <span class="home-slideshow__deck-count">
              {{ formatSlideNumber(index + 1) }} /
              {{ formatSlideNumber(total) }}
            </span>
            <strong>{{ activeSlideLabel }}</strong>
          </div>

          <div
            class="home-slideshow__deck-progress"
            :aria-label="t('home.slideshow.progress', { n: index + 1, total })"
          >
            <span :style="progressBarStyle" />
          </div>

          <div
            class="home-slideshow__deck-steps"
            role="tablist"
          >
            <button
              v-for="(key, i) in SLIDE_KEYS"
              :key="key"
              type="button"
              role="tab"
              :aria-selected="i === index"
              :aria-label="t('home.slideshow.goto', { n: i + 1 }) + ' — ' + slideLabel(key)"
              :data-active="i === index"
              class="home-slideshow__deck-step"
              @click="goto(i)"
            >
              <span class="home-slideshow__deck-step-number">
                {{ formatSlideNumber(i + 1) }}
              </span>
              <span class="home-slideshow__deck-step-label">
                {{ slideLabel(key) }}
              </span>
            </button>
          </div>
        </div>

        <button
          type="button"
          class="home-slideshow__deck-command home-slideshow__deck-command--next"
          :aria-label="nextButtonLabel + ' — ' + nextSlideLabel"
          @click="onNextClick"
        >
          <span>
            <small>{{ nextButtonLabel }}</small>
            <strong>{{ nextSlideLabel }}</strong>
          </span>
          <component
            :is="isLast ? ChevronLeft : ChevronRight"
            :size="17"
            :stroke-width="1.8"
            aria-hidden="true"
          />
        </button>
      </div>
    </div>

    <!-- Progress text (screen-reader live region for slide changes) -->
    <div
      class="sr-only"
      role="status"
      aria-live="polite"
      aria-atomic="true"
    >
      {{ t('home.slideshow.progress', { n: index + 1, total }) }} —
      {{ activeSlideLabel }}
    </div>
  </div>
</template>

<style scoped>
.home-slideshow {
  /* The track uses absolute viewport units (vw) so it auto-responds to
     window resize without a JS handler. The transition lives inline so
     Vue's reactivity triggers a re-paint when `index` changes. */
  user-select: none;
}

.home-slideshow__nav-button {
  --nav-ring: rgba(79, 184, 214, 0.62);
  --nav-core: rgba(79, 184, 214, 0.18);
  --nav-sheen: rgba(222, 249, 255, 0.34);
  --nav-shadow: rgba(79, 184, 214, 0.28);
  isolation: isolate;
  overflow: hidden;
  outline: none;
  box-shadow:
    0 14px 38px rgba(0, 0, 0, 0.34),
    0 0 0 1px rgba(255, 255, 255, 0.035) inset,
    0 0 0 rgba(79, 184, 214, 0);
  transition:
    transform 240ms var(--ease-aerospace),
    border-color 240ms var(--ease-aerospace),
    background-color 240ms var(--ease-aerospace),
    color 240ms var(--ease-aerospace),
    box-shadow 240ms var(--ease-aerospace),
    filter 240ms var(--ease-aerospace);
}

.home-slideshow__nav-button::before,
.home-slideshow__nav-button::after {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  content: '';
  opacity: 0;
  pointer-events: none;
  transition:
    opacity 240ms var(--ease-aerospace),
    transform 420ms var(--ease-aerospace);
}

.home-slideshow__nav-button::before {
  background:
    radial-gradient(circle at 50% 50%, var(--nav-core), transparent 58%),
    conic-gradient(from 135deg, transparent 0deg, transparent 78deg, var(--nav-ring) 112deg, transparent 148deg, transparent 360deg);
  transform: rotate(-28deg) scale(1.12);
}

.home-slideshow__nav-button::after {
  background: linear-gradient(115deg, transparent 18%, var(--nav-sheen) 48%, transparent 72%);
  transform: translateX(-130%) skewX(-14deg);
}

.home-slideshow__nav-button--next {
  --nav-ring: rgba(122, 201, 223, 0.78);
  --nav-core: rgba(79, 184, 214, 0.26);
  --nav-shadow: rgba(79, 184, 214, 0.36);
}

.home-slideshow__nav-icon {
  position: relative;
  z-index: 1;
  filter: drop-shadow(0 0 0 rgba(79, 184, 214, 0));
  transition:
    transform 220ms var(--ease-aerospace),
    filter 220ms var(--ease-aerospace);
}

@media (hover: hover) and (pointer: fine) {
  .home-slideshow__nav-button:not(:disabled):hover,
  .home-slideshow__nav-button:focus-visible {
    border-color: rgba(122, 201, 223, 0.78);
    color: #bff4ff;
    filter: saturate(1.12);
    box-shadow:
      0 18px 46px rgba(0, 0, 0, 0.42),
      0 0 0 1px rgba(190, 244, 255, 0.12) inset,
      0 0 24px var(--nav-shadow),
      0 0 62px rgba(79, 184, 214, 0.16);
  }

  .home-slideshow__nav-button:not(:disabled):hover::before,
  .home-slideshow__nav-button:focus-visible::before {
    opacity: 0.72;
    transform: rotate(24deg) scale(1);
  }

  .home-slideshow__nav-button:not(:disabled):hover::after,
  .home-slideshow__nav-button:focus-visible::after {
    opacity: 0.95;
    transform: translateX(130%) skewX(-14deg);
  }

  .home-slideshow__nav-button--desktop:not(:disabled):hover,
  .home-slideshow__nav-button--desktop:focus-visible {
    transform: translateY(-50%) scale(1.08);
  }

  .home-slideshow__nav-button--mobile:not(:disabled):hover,
  .home-slideshow__nav-button--mobile:focus-visible {
    transform: translateY(-1px) scale(1.06);
  }

  .home-slideshow__nav-button--next:not(.home-slideshow__nav-button--loop):not(:disabled):hover .home-slideshow__nav-icon,
  .home-slideshow__nav-button--next:not(.home-slideshow__nav-button--loop):focus-visible .home-slideshow__nav-icon {
    transform: translateX(2px);
    filter: drop-shadow(0 0 9px rgba(79, 184, 214, 0.62));
  }

  .home-slideshow__nav-button--prev:not(:disabled):hover .home-slideshow__nav-icon,
  .home-slideshow__nav-button--prev:focus-visible .home-slideshow__nav-icon,
  .home-slideshow__nav-button--loop:not(:disabled):hover .home-slideshow__nav-icon,
  .home-slideshow__nav-button--loop:focus-visible .home-slideshow__nav-icon {
    transform: translateX(-2px);
    filter: drop-shadow(0 0 9px rgba(79, 184, 214, 0.62));
  }
}

.home-slideshow__nav-button:focus-visible {
  outline: 2px solid rgba(122, 201, 223, 0.76);
  outline-offset: 4px;
}

.home-slideshow__nav-button:disabled {
  cursor: not-allowed;
  filter: grayscale(0.25);
  box-shadow:
    0 10px 24px rgba(0, 0, 0, 0.22),
    0 0 0 1px rgba(255, 255, 255, 0.025) inset;
}

.home-slideshow__transition-sweep {
  width: min(28rem, 38vw);
  background: linear-gradient(
    90deg,
    transparent,
    rgba(79, 184, 214, 0.08) 24%,
    rgba(191, 244, 255, 0.34) 50%,
    rgba(245, 180, 67, 0.12) 72%,
    transparent
  );
  filter: blur(1px);
  mix-blend-mode: screen;
}

.home-slideshow--forward .home-slideshow__transition-sweep {
  left: -42vw;
  animation: slideshow-sweep-forward 760ms var(--ease-aerospace) both;
}

.home-slideshow--reverse .home-slideshow__transition-sweep {
  right: -42vw;
  animation: slideshow-sweep-reverse 760ms var(--ease-aerospace) both;
}

@keyframes slideshow-sweep-forward {
  from {
    opacity: 0;
    transform: translateX(0) skewX(-10deg);
  }
  18% {
    opacity: 0.7;
  }
  to {
    opacity: 0;
    transform: translateX(150vw) skewX(-10deg);
  }
}

@keyframes slideshow-sweep-reverse {
  from {
    opacity: 0;
    transform: translateX(0) skewX(10deg);
  }
  18% {
    opacity: 0.7;
  }
  to {
    opacity: 0;
    transform: translateX(-150vw) skewX(10deg);
  }
}

.home-slideshow__deck {
  bottom: max(1rem, env(safe-area-inset-bottom));
  pointer-events: none;
}

.home-slideshow__deck-shell {
  display: grid;
  grid-template-columns: minmax(9.5rem, 0.72fr) minmax(24rem, 2.45fr) minmax(9.5rem, 0.72fr);
  gap: 0.55rem;
  align-items: stretch;
  width: min(76rem, calc(100vw - 2rem));
  min-height: 5.35rem;
  margin: 0 auto;
  border: 1px solid rgba(190, 244, 255, 0.14);
  border-radius: 0.5rem;
  background:
    linear-gradient(180deg, rgba(7, 13, 15, 0.86), rgba(3, 7, 8, 0.78)),
    radial-gradient(circle at 50% 0%, rgba(79, 184, 214, 0.16), transparent 52%);
  box-shadow:
    0 22px 60px rgba(0, 0, 0, 0.42),
    0 0 0 1px rgba(255, 255, 255, 0.035) inset;
  padding: 0.62rem;
  pointer-events: auto;
  backdrop-filter: blur(18px);
}

.home-slideshow__deck-command,
.home-slideshow__deck-step {
  min-width: 0;
  border: 1px solid rgba(190, 244, 255, 0.11);
  border-radius: 0.375rem;
  color: rgba(230, 238, 240, 0.74);
  outline: none;
  transition:
    transform 200ms var(--ease-aerospace),
    border-color 200ms var(--ease-aerospace),
    background-color 200ms var(--ease-aerospace),
    color 200ms var(--ease-aerospace),
    box-shadow 200ms var(--ease-aerospace);
}

.home-slideshow__deck-command {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  justify-content: flex-start;
  background: rgba(2, 7, 9, 0.62);
  padding: 0.72rem 0.82rem;
  text-align: start;
}

.home-slideshow__deck-command--next {
  justify-content: flex-end;
  text-align: end;
}

.home-slideshow__deck-command span {
  display: grid;
  min-width: 0;
  gap: 0.18rem;
}

.home-slideshow__deck-command small,
.home-slideshow__deck-count,
.home-slideshow__deck-step-number {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 0.62rem;
  font-weight: 780;
}

.home-slideshow__deck-command small {
  color: rgba(245, 180, 67, 0.76);
}

.home-slideshow__deck-command strong,
.home-slideshow__deck-current strong,
.home-slideshow__deck-step-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-slideshow__deck-command strong {
  color: rgba(247, 248, 248, 0.94);
  font-size: 0.82rem;
  font-weight: 650;
}

.home-slideshow__deck-command:disabled {
  cursor: not-allowed;
  opacity: 0.35;
}

.home-slideshow__deck-center {
  display: grid;
  min-width: 0;
  gap: 0.52rem;
}

.home-slideshow__deck-current {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 0.9rem;
}

.home-slideshow__deck-count {
  flex: 0 0 auto;
  color: rgba(79, 184, 214, 0.92);
}

.home-slideshow__deck-current strong {
  color: rgba(247, 248, 248, 0.96);
  font-size: 0.92rem;
  font-weight: 680;
}

.home-slideshow__deck-progress {
  position: relative;
  height: 0.18rem;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
}

.home-slideshow__deck-progress span {
  position: absolute;
  inset-block: 0;
  inset-inline-start: 0;
  border-radius: inherit;
  background: linear-gradient(90deg, rgba(79, 184, 214, 0.86), rgba(245, 180, 67, 0.78)), rgba(79, 184, 214, 0.86);
  box-shadow: 0 0 16px rgba(79, 184, 214, 0.34);
  transition: width 520ms var(--ease-aerospace);
}

.home-slideshow__deck-steps {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 0.38rem;
}

.home-slideshow__deck-step {
  display: flex;
  min-height: 2rem;
  align-items: center;
  gap: 0.45rem;
  background: rgba(255, 255, 255, 0.035);
  padding: 0.42rem 0.5rem;
  text-align: start;
}

.home-slideshow__deck-step-number {
  color: rgba(245, 180, 67, 0.62);
}

.home-slideshow__deck-step-label {
  color: rgba(207, 214, 224, 0.76);
  font-size: 0.72rem;
  font-weight: 590;
}

.home-slideshow__deck-step[data-active='true'] {
  border-color: rgba(122, 201, 223, 0.56);
  background: rgba(79, 184, 214, 0.13);
  box-shadow:
    0 0 18px rgba(79, 184, 214, 0.12),
    inset 0 0 0 1px rgba(190, 244, 255, 0.045);
}

.home-slideshow__deck-step[data-active='true'] .home-slideshow__deck-step-number,
.home-slideshow__deck-step[data-active='true'] .home-slideshow__deck-step-label {
  color: rgba(239, 251, 255, 0.96);
}

.home-slideshow__deck-command:focus-visible,
.home-slideshow__deck-step:focus-visible {
  outline: 2px solid rgba(122, 201, 223, 0.76);
  outline-offset: 3px;
}

@media (hover: hover) and (pointer: fine) {
  .home-slideshow__deck-command:not(:disabled):hover,
  .home-slideshow__deck-step:hover {
    transform: translateY(-1px);
    border-color: rgba(122, 201, 223, 0.46);
    color: rgba(239, 251, 255, 0.96);
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.24);
  }

  .home-slideshow__deck-command--next:not(:disabled):hover {
    border-color: rgba(245, 180, 67, 0.5);
    background: rgba(245, 180, 67, 0.08);
  }
}

/* Background mesh — kept identical to the pre-J-HOME-HORIZONTAL-NAV
   feel, but the parallax scroll dependency is gone (body is locked). */
@keyframes mesh-flow {
  0%,
  100% {
    transform: translate3d(-3%, -3%, 0) scale(1.08);
  }
  50% {
    transform: translate3d(3%, 3%, 0) scale(1.12);
  }
}
.animate-mesh-flow {
  animation: mesh-flow 22s ease-in-out infinite;
}

.discipline-slide {
  background:
    radial-gradient(ellipse 80% 72% at 50% 58%, rgba(121, 151, 96, 0.06), transparent 68%),
    radial-gradient(ellipse 42% 38% at 72% 42%, rgba(245, 180, 67, 0.045), transparent 65%),
    linear-gradient(180deg, #020405 0%, #050708 48%, #020303 100%);
}

.stages-slide {
  background:
    radial-gradient(ellipse 70% 64% at 58% 48%, rgba(121, 151, 96, 0.065), transparent 68%),
    radial-gradient(ellipse 42% 46% at 82% 56%, rgba(245, 180, 67, 0.035), transparent 70%),
    linear-gradient(180deg, #020405 0%, #050707 52%, #020303 100%);
}

.link-slide {
  background:
    radial-gradient(ellipse 72% 62% at 62% 50%, rgba(79, 184, 214, 0.085), transparent 68%),
    radial-gradient(ellipse 36% 44% at 76% 55%, rgba(245, 180, 67, 0.04), transparent 70%),
    linear-gradient(180deg, #020405 0%, #050706 54%, #020303 100%);
}

.begin-slide {
  background:
    radial-gradient(ellipse 70% 62% at 67% 52%, rgba(79, 184, 214, 0.07), transparent 70%),
    linear-gradient(180deg, #020405 0%, #050706 56%, #020303 100%);
}

.begin-command-copy {
  position: absolute;
  inset-block-start: clamp(8rem, 22vh, 13.5rem);
  inset-inline: clamp(1.4rem, 7vw, 8.5rem) clamp(1.4rem, 6vw, 7rem);
  display: grid;
  grid-template-columns: minmax(22rem, 0.9fr) minmax(21rem, 0.72fr);
  gap: clamp(2rem, 8vw, 8rem);
  align-items: center;
}

.begin-command-copy__kicker {
  display: inline-flex;
  border-left: 1px solid rgba(245, 180, 67, 0.38);
  color: rgba(79, 184, 214, 0.86);
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 0.6rem;
  font-weight: 760;
  letter-spacing: 0.24em;
  padding-left: 0.72rem;
}

.begin-command-panel {
  display: grid;
  gap: 0.8rem;
  justify-self: end;
  width: min(34rem, 100%);
  border-top: 1px solid rgba(79, 184, 214, 0.22);
  border-bottom: 1px solid rgba(79, 184, 214, 0.16);
  background: linear-gradient(180deg, rgba(3, 8, 8, 0.52), rgba(2, 5, 5, 0.22));
  padding: 1rem 0;
}

.begin-command-action {
  position: relative;
  display: grid;
  grid-template-columns: 3.2rem minmax(0, 1fr) 2rem;
  align-items: center;
  gap: 0.9rem;
  border: 1px solid rgba(79, 184, 214, 0.28);
  border-radius: 0.18rem;
  background: linear-gradient(90deg, rgba(79, 184, 214, 0.075), transparent 0.8rem), rgba(4, 9, 9, 0.74);
  box-shadow:
    0 20px 50px rgba(0, 0, 0, 0.24),
    inset 0 0 0 1px rgba(255, 255, 255, 0.018);
  color: rgba(247, 248, 248, 0.92);
  padding: 1.05rem 1.1rem;
  text-align: start;
  transition:
    border-color var(--motion-base) var(--ease-aerospace),
    box-shadow var(--motion-base) var(--ease-aerospace),
    transform var(--motion-base) var(--ease-aerospace);
}

.begin-command-action::before,
.begin-command-action::after {
  position: absolute;
  width: 0.9rem;
  height: 0.9rem;
  content: '';
  pointer-events: none;
}

.begin-command-action::before {
  top: 0.36rem;
  left: 0.36rem;
  border-top: 1px solid rgba(245, 180, 67, 0.36);
  border-left: 1px solid rgba(245, 180, 67, 0.36);
}

.begin-command-action::after {
  right: 0.36rem;
  bottom: 0.36rem;
  border-right: 1px solid rgba(79, 184, 214, 0.32);
  border-bottom: 1px solid rgba(79, 184, 214, 0.32);
}

.begin-command-action:hover {
  transform: translateY(-2px);
  border-color: rgba(245, 180, 67, 0.62);
  box-shadow:
    0 24px 60px rgba(0, 0, 0, 0.34),
    0 0 36px rgba(245, 180, 67, 0.12),
    inset 0 0 0 1px rgba(255, 255, 255, 0.035);
}

.begin-command-action--primary {
  border-color: rgba(245, 180, 67, 0.42);
  background:
    linear-gradient(90deg, rgba(245, 180, 67, 0.11), transparent 0.9rem),
    linear-gradient(180deg, rgba(8, 13, 11, 0.86), rgba(3, 8, 8, 0.72));
}

.begin-command-action__index,
.begin-command-action__arrow,
.begin-command-action__body strong,
.begin-command-action__body small {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}

.begin-command-action__index {
  color: rgba(245, 180, 67, 0.9);
  font-size: 0.82rem;
  font-weight: 800;
  letter-spacing: 0.16em;
}

.begin-command-action__body {
  display: grid;
  gap: 0.18rem;
}

.begin-command-action__body strong {
  color: rgba(247, 248, 248, 0.95);
  font-size: 0.92rem;
  font-weight: 800;
  letter-spacing: 0.03em;
}

.begin-command-action__body small {
  color: rgba(201, 207, 190, 0.58);
  font-size: 0.58rem;
  letter-spacing: 0.08em;
}

.begin-command-action__arrow {
  color: rgba(79, 184, 214, 0.9);
  font-size: 1rem;
  justify-self: end;
}

.link-command-copy {
  position: absolute;
  inset-block-start: clamp(8rem, 20vh, 13rem);
  inset-inline-start: clamp(1.2rem, 7vw, 8.2rem);
  max-width: min(34rem, 38vw);
}

.link-command-copy__metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
  margin-top: 2.4rem;
  max-width: 26rem;
}

.link-command-copy__metric {
  border-left: 1px solid rgba(79, 184, 214, 0.28);
  background: linear-gradient(90deg, rgba(79, 184, 214, 0.065), transparent 0.55rem), rgba(3, 7, 7, 0.44);
  padding: 0.65rem 0.85rem 0.8rem;
}

.link-command-copy__metric--wide {
  grid-column: 1 / -1;
  border-left-color: rgba(245, 180, 67, 0.34);
}

.stages-command-copy {
  position: absolute;
  z-index: 3;
  inset-block-start: clamp(4rem, 10vh, 6.5rem);
  inset-inline-start: clamp(1rem, 4vw, 4.8rem);
  max-width: 42rem;
}

.stages-command-copy__title {
  font-family: var(--font-display-sans);
  font-size: 4.55rem;
  font-weight: 680;
  letter-spacing: 0;
  line-height: 0.96;
  text-wrap: balance;
}

.stages-command-copy__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.55rem;
  margin-top: 1.55rem;
  color: rgba(229, 233, 226, 0.78);
  font-family: var(--font-display-sans);
  font-size: 0.72rem;
  font-weight: 680;
  letter-spacing: 0;
  text-transform: uppercase;
}

.stages-command-copy__meta span {
  border-inline-start: 2px solid rgba(245, 180, 67, 0.48);
  background: linear-gradient(90deg, rgba(245, 180, 67, 0.075), rgba(4, 8, 8, 0.36));
  padding: 0.46rem 0.72rem 0.5rem;
}

.stages-command-copy__legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.65rem 1.15rem;
  color: rgba(207, 214, 224, 0.82);
  font-family: var(--font-ui-sans);
  font-size: 0.86rem;
  font-weight: 510;
}

.stages-command-copy__legend-title {
  color: rgba(229, 233, 226, 0.62);
  font-family: var(--font-display-sans);
  font-size: 0.72rem;
  font-weight: 680;
  letter-spacing: 0;
  text-transform: uppercase;
}

@media (max-width: 980px) {
  .home-slideshow__deck-shell {
    grid-template-columns: 2.75rem minmax(0, 1fr) 2.75rem;
    gap: 0.45rem;
    width: min(44rem, calc(100vw - 1.25rem));
    min-height: 4.7rem;
    padding: 0.5rem;
  }

  .home-slideshow__deck-command {
    justify-content: center;
    padding: 0;
  }

  .home-slideshow__deck-command span {
    display: none;
  }

  .home-slideshow__deck-current strong {
    font-size: 0.84rem;
  }

  .home-slideshow__deck-step {
    justify-content: center;
    padding-inline: 0.35rem;
  }

  .home-slideshow__deck-step-label {
    display: none;
  }
}

@media (max-width: 560px) {
  .home-slideshow__deck {
    bottom: max(0.65rem, env(safe-area-inset-bottom));
    padding-inline: 0.45rem;
  }

  .home-slideshow__deck-shell {
    width: 100%;
    min-height: 4.45rem;
  }

  .home-slideshow__deck-current {
    align-items: flex-start;
    flex-direction: column;
    gap: 0.16rem;
  }

  .home-slideshow__deck-current strong {
    max-width: 100%;
    font-size: 0.78rem;
  }

  .home-slideshow__deck-step {
    min-height: 1.8rem;
  }

  .home-slideshow__transition-sweep {
    width: 52vw;
  }
}

@media (max-width: 1023px) {
  .begin-command-copy {
    inset-inline: 1.2rem;
    grid-template-columns: 1fr;
    text-align: center;
  }

  .begin-command-copy__kicker {
    justify-self: center;
  }

  .begin-command-panel {
    justify-self: center;
  }

  .link-command-copy {
    inset-inline: 1.2rem;
    max-width: none;
    text-align: center;
  }

  .link-command-copy__metrics {
    margin-inline: auto;
  }

  .stages-command-copy {
    inset-inline: 1rem;
    max-width: none;
    text-align: center;
  }

  .stages-command-copy__title {
    font-size: 3.5rem;
  }

  .stages-command-copy__legend {
    justify-content: center;
  }
}

@media (max-width: 720px) {
  .stages-command-copy__title {
    font-size: 2.7rem;
  }
}

/* Respect reduced-motion: drop the parallax + slide transition to a
   simple cross-fade so the operator does not get motion-sick when
   tabbing through slides. */
@media (prefers-reduced-motion: reduce) {
  .home-slideshow .home-slideshow__track {
    transition: none !important;
  }
  .home-slideshow .animate-mesh-flow {
    animation: none;
  }
  .home-slideshow .home-slideshow__nav-button,
  .home-slideshow .home-slideshow__nav-button::before,
  .home-slideshow .home-slideshow__nav-button::after,
  .home-slideshow .home-slideshow__nav-icon,
  .home-slideshow .home-slideshow__deck-command,
  .home-slideshow .home-slideshow__deck-step,
  .home-slideshow .home-slideshow__deck-progress span {
    transition: none;
  }
  .home-slideshow .home-slideshow__nav-button::after {
    display: none;
  }
  .home-slideshow .home-slideshow__transition-sweep {
    display: none;
  }
}
</style>
