<script setup lang="ts">
/**
 * Stage 1.1 — Mission Class (DESIGN_VISION §3.1).
 *
 * Selects ONLY staging structure: single-stage / two-stage / multi-stage.
 * Dynamics regime (glide/cruise/intercept) is determined by `family` on
 * Page 1.0 — see SR-DSN-TAXONOMY-002.
 */
import { computed, inject, ref, type Ref } from 'vue'
import { Rocket, Layers, Layers2, Lock } from 'lucide-vue-next'
import WizardPageHeader from '@/components/wizard/WizardPageHeader.vue'
import WizardFooter from '@/components/wizard/WizardFooter.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useToastStore } from '@/stores/useToastStore'
import { CLASS_META, MISSION_CLASSES, WIZARD_PAGES, type MissionClass, type StageSpec } from '@/types/vehicle'
import { deepClone } from '@/lib/deepClone'
import { useI18n } from '@/i18n/useI18n'

const vehicle = useVehicleStore()
const toast = useToastStore()
const { t, isRtl } = useI18n()
const isSigned = inject<Ref<boolean>>('wizardSigned', computed(() => false))
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? 'signedReadOnly' : 'readOnly',
)

// Icons keyed to staging structure. Driven by the canonical mission_classes
// list so a new entry in vehicle_taxonomy.yaml flows through automatically.
const ICONS: Record<MissionClass, unknown> = {
  'single-stage': Rocket,
  'two-stage': Layers2,
  'multi-stage': Layers,
}

// J-R7.7.5.21 — Rule #16 (Runtime Reachability Invariant) scaffold.
//
// Inaugural orphan set ('two-stage' + 'multi-stage') was closed in
// J-R7.7.5.15..21 — the live multi-stage path is wired end-to-end
// through `RocketPreset.stages` → `_mass_properties` → `_build_propulsion`
// → `Simulator::step` separation hook → `/api/runs` smoke verification.
//
// The empty set is intentional: keeping the scaffold (set + isOrphan +
// click guard + UI banner) means the next time a wizard option is
// added before its backend lands, a single-line edit re-arms Rule #16
// enforcement. Removing the scaffold would force the next contributor
// to re-discover the F12 fault class from scratch.
//
// History: see `git log -- src/views/stage1/Page11MissionClass.vue`
// for the J-R7.7.5.14..21 evolution; the original orphan declarations
// are preserved in the J-R7.7.5.14 commit.
//
// @req SR-DSN-TAXONOMY-002 + Rule #16 inaugural closure
const ORPHAN_MISSION_CLASSES: ReadonlySet<MissionClass> = new Set<MissionClass>()

function isOrphan(value: MissionClass): boolean {
  return ORPHAN_MISSION_CLASSES.has(value)
}

/** Localised value with fallback to the canonical CLASS_META text. */
function tr(key: string, fallback: string): string {
  const out = t(key)
  return out === key ? fallback : out
}

const classes = computed(() =>
  MISSION_CLASSES.map((id) => ({
    value: id,
    title: tr(`missionClassBody.label.${id}`, CLASS_META[id].label),
    summary: tr(`missionClassBody.summary.${id}`, CLASS_META[id].description),
    staging:
      CLASS_META[id].numStages === 1
        ? t('missionClassBody.stage1')
        : CLASS_META[id].numStages === 2
        ? t('missionClassBody.stage2')
        : t('missionClassBody.stageN', { n: CLASS_META[id].numStages }),
    Icon: ICONS[id],
    // Rule #16 — runtime-reach status. ui_orphan options are
    // visually disabled and refuse clicks until backend wiring lands.
    orphan: isOrphan(id),
  })),
)

const canContinue = computed(() => vehicle.draft.missionClass !== null)

// ── Stage-structure effect panel (J-FIX-PAGE11-VERTICAL-GAP, 2026-06-08) ──
//
// Pre-fix the left column ended at the radio grid (~220 px tall), while
// the right column carried the 3D viewer + 6 design-constraint badges
// (~700 px tall). The 480 px height gap made the wizard read as "half
// empty on the left, dense on the right" — Rule #94 condition #4
// (cognitive load) was nominally satisfied (only 3 options visible)
// but the operator's eye had no anchor in the lower-left quadrant.
//
// The fix surfaces the SAME data `pick()` already snapshots for the
// post-click Undo toast (`droppingPreview` + `hasAuthoredData`) as a
// pre-click context panel. The operator sees:
//   * Current stages (numbered + named) — connects the mission-class
//     radio to the concrete stages they have NOW.
//   * "Authored" chip on each stage carrying non-default propulsion /
//     mass / aero / thermal / canard data — flags what's at risk
//     before a destructive click.
//   * Single-line hint reminding them Undo is one click away.
//
// This converts dead space into Rule #94 #2 (immediate feedback) +
// #3 (guidance — operator sees the structure their selection produces)
// + #5 (mental model — radio choice ⇄ stages structure now visible).
//
// Rule #88 (disclosure proximity) — the panel lives RIGHT BELOW the
// radio cards, in the same visual region; no scroll, no peripheral.
//
// Rule #23 — `hasAuthoredData` is reused verbatim by `pick()`'s
// drop-detection path (no duplication).
//
// @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88
const stageEntries = computed(() =>
 vehicle.draft.stages.map((stage, idx) => ({
 index: idx,
 label: stage.name || t('missionClassBody.stageFallback', { n: idx + 1 }),
 authored: hasAuthoredData(stage),
 })),
)
const hasStages = computed(() => stageEntries.value.length > 0)
const usesTwoStageConfigurationSnapshots = computed(
  () => vehicle.draft.missionClass === 'two-stage' && stageEntries.value.length === 2,
)

// J-FIX-PAGE11-COUNT-DEDUP (2026-06-08) — the `CURRENT STAGES` header
// USED to render a `{count} stage(s)` chip on the right (via the
// removed `stageCountLabel` computed). User-reported visual evaluation
// noted that for the selected mission-class card this count was already
// surfaced THREE times in the same screen region:
// 1. Selected card highlight (blue border / accent fill)
// 2. The `c.staging` chip ON the selected card (e.g. "1 stage")
// 3. The header's `stageCountLabel` chip — IDENTICAL number
// + the numbered list below the header makes the count visible by row
// count anyway. The header chip was a Rule #15 band-aid that
// duplicated the same scalar in three places without adding info.
//
// Fix: removed the chip, the computed, and the three i18n keys
// (`missionClassBody.effect.summary1` / `summary2` / `summaryN`) from
// both EN + AR catalogues atomically — Rule #44 (no dead code), Rule
// #14 (parity preserved by atomic removal). The header now carries
// just the heading; the count survives implicitly via the numbered
// list (operator counts rows; screen readers announce `aria-setsize`
// when present, but the ol/li semantics communicate the cardinality).
//
// @req SR-DSN-TAXONOMY-002 Rule #15 + Rule #44 + Rule #14

// J-R7.7.5.14 — Route the click through `setMissionClass` so the store
// reconciles `draft.stages.length` with the canonical staging
// structure (`vehicle_taxonomy.yaml::mission_classes[].num_stages`).
//
// Until this session, `pick()` wrote *only* `missionClass`, leaving
// `stages` untouched — picking "Two-stage" left the rest of the
// wizard rendering a single stage. The store action keeps the
// invariant atomic (Rule #13 fail-loud guard at the boundary).
//
// J-R7.7.5.21 (Rule #16) — Reject orphan mission classes at the click
// boundary so `setMissionClass` is never called with a value the run
// pipeline does not consume. Defence in depth: today
// `ORPHAN_MISSION_CLASSES` is empty (multi-stage closure landed in
// J-R7.7.5.21), but the guard stays in place so the next contributor
// adding a wizard option before its backend lands cannot bypass it.
//
// @req SR-DSN-TAXONOMY-002
function hasAuthoredData(s: (typeof vehicle.draft.stages)[number]): boolean {
  if (s.massProperties != null) return true
  if (s.aerodynamics != null) return true
  if (s.thermal != null) return true
  if (s.canardGeom != null) return true
  if (!s.propulsion) return false
  if (s.propulsion.kind !== 'solid') return true
  const sol = s.propulsion.solid
  if (!sol) return false
  return !(sol.nominal_thrust_N === 5_000 && sol.isp_s === 240 && sol.burn_time_s === 30)
}

// ── Stage-switch preview panel (J-FIX-PAGE11-PREVIEW, 2026-06-08) ──
//
// User-reported visual evaluation (2026-06-08): the existing
// CURRENT STAGES panel shows what the draft has RIGHT NOW, but the
// operator only learns the CONSEQUENCES of a switch AFTER the click
// (via the Undo toast). This panel surfaces the same
// `setMissionClass` reconciliation math as a HOVER / FOCUS preview
// so the operator sees "Two-stage will keep Booster + add Sustainer"
// BEFORE clicking — Rule #94 condition #2 (immediate feedback on
// intent, not commit) + #3 (destructive ops named before commit) +
// #5 (mental model — radio hover ⇄ resulting stages visualised).
//
// Mirror of `setMissionClass` invariants (Rule #23 — single source
// of truth on the staging math, NO local fork):
//   * single-stage / two-stage → target = exact CLASS_META count
//   * multi-stage → target = max(currentCount, 3) (grow-only)
//
// Preview is hidden when:
//   * No radio is hovered / focused (idle)
//   * Hovered class === current class (no change to show)
//   * Hovered class is orphan (Rule #16 — pick() would refuse it)
//   * Draft is signed (pick() would refuse it)
//
// Rule #88 (disclosure proximity) — the panel sits BELOW the
// CURRENT STAGES panel, same visual region, no scroll, no
// peripheral. The operator's eye stays anchored on the lower-left
// quadrant while scanning the radio options at top-left.
//
// Rule #23 — reuses `hasAuthoredData` predicate from the toast
// drop-detection path + the existing `stageFallback` /
// `effect.authored` i18n keys. No duplicate predicate / no parallel
// state. Mirrors `makeFreshStage` (vehicle.ts:341-343) for the
// "added" stage names so a future rename there flows through here
// via the `freshStageName` indirection.
//
// @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88 + Rule #23
type PreviewKind = 'grow' | 'shrink' | 'identity'
interface StagePreviewEntry {
  label: string
  authored: boolean
}
interface PreviewData {
  kind: PreviewKind
  targetClass: MissionClass
  targetCount: number
  currentCount: number
  preserved: StagePreviewEntry[]
  added: StagePreviewEntry[]
  dropped: StagePreviewEntry[]
  hasAuthoredDrop: boolean
}

const hoveredClass = ref<MissionClass | null>(null)

// Fresh-stage names mirror `makeFreshStage` (vehicle.ts:341-343)
// EXACTLY: idx 1 = Booster, idx 2 = Sustainer, otherwise Stage N.
// Routed through the i18n catalogue so RTL operators see Arabic
// names in the preview. If a future refactor renames the defaults
// in `makeFreshStage`, the test contract
// `page11_mission_class.spec.ts::preview reuses makeFreshStage
// naming convention` trips immediately.
function freshStageName(index: number): string {
  if (index === 1) return tr('missionClassBody.preview.boosterName', 'Booster')
  if (index === 2)
    return tr('missionClassBody.preview.sustainerName', 'Sustainer')
  return t('missionClassBody.stageFallback', { n: index })
}

const preview = computed<PreviewData | null>(() => {
  const target = hoveredClass.value
  if (target === null) return null
  if (target === vehicle.draft.missionClass) return null
  if (isOrphan(target)) return null
  if (isSigned.value) return null

  const meta = CLASS_META[target]
  const currentStages = vehicle.draft.stages
  const currentCount = currentStages.length
  // Mirror setMissionClass:
  //   multi-stage → grow-only toward MINIMUM 3 (never shrinks)
  //   single/two  → exact CLASS_META count
  const targetCount =
    target === 'multi-stage'
      ? Math.max(currentCount, meta.numStages)
      : meta.numStages

  const preservedCount = Math.min(targetCount, currentCount)
  const preserved: StagePreviewEntry[] = currentStages
    .slice(0, preservedCount)
    .map((s, i) => ({
      label: s.name || t('missionClassBody.stageFallback', { n: i + 1 }),
      authored: hasAuthoredData(s),
    }))

  const added: StagePreviewEntry[] =
    targetCount > currentCount
      ? Array.from({ length: targetCount - currentCount }, (_, i) => {
          const idx = currentCount + i + 1
          return { label: freshStageName(idx), authored: false }
        })
      : []

  const dropped: StagePreviewEntry[] =
    currentCount > targetCount
      ? currentStages.slice(targetCount).map((s, i) => ({
          label:
            s.name ||
            t('missionClassBody.stageFallback', { n: targetCount + i + 1 }),
          authored: hasAuthoredData(s),
        }))
      : []

  const kind: PreviewKind =
    targetCount > currentCount
      ? 'grow'
      : targetCount < currentCount
        ? 'shrink'
        : 'identity'
  const hasAuthoredDrop = dropped.some((d) => d.authored)

  return {
    kind,
    targetClass: target,
    targetCount,
    currentCount,
    preserved,
    added,
    dropped,
    hasAuthoredDrop,
  }
})

const previewTargetLabel = computed<string>(() => {
  const p = preview.value
  if (!p) return ''
  return tr(
    `missionClassBody.label.${p.targetClass}`,
    CLASS_META[p.targetClass].label,
  )
})

const previewCountLabel = computed<string>(() => {
  const p = preview.value
  if (!p) return ''
  const word =
    p.targetCount === 1
      ? t('missionClassBody.preview.stage')
      : t('missionClassBody.preview.stages')
  return `${p.currentCount} → ${p.targetCount} ${word}`
})

// Hover + focus intent handlers. BOTH are wired because pointer-
// only skips keyboard users; focus-only skips mouse users who do
// not tab-navigate. The signed / orphan early-returns mirror the
// `preview` computed gates so the visual gate matches the data
// gate (no orphan / signed preview can sneak through a focus event
// even if the keyboard somehow lands on a disabled button).
function handleHoverEnter(value: MissionClass) {
  if (isSigned.value) return
  if (isOrphan(value)) return
  hoveredClass.value = value
}
function handleHoverLeave(value: MissionClass) {
  if (hoveredClass.value === value) hoveredClass.value = null
}

// J-R7.31.22 — Build a deep snapshot of the pre-mutation draft state
// for the Undo toast (Rule #34 §3 — "التَراجُع سَهل وَ مَوجود في كُلّ
// مَكان"). `deepClone` (JSON round-trip via `@/lib/deepClone`) walks
// every nested object (propulsion + massProperties + aerodynamics +
// thermal + canardGeom) so the snapshot is fully decoupled from the
// live draft — future mutations on `vehicle.draft.stages[i]` can't
// leak into the snapshot. We use `deepClone` and NOT `structuredClone`
// because Vue reactive Proxies cannot be cloned by V8's
// structuredClone (DataCloneError "could not be cloned" — Rule #31
// L1 footgun, founded 2026-05-31). The page11 source-text test
// `expect(src).not.toMatch(/\bstructuredClone\(/)` pins this.
//
// Why snapshot BEFORE `setMissionClass`: the store action mutates
// `draft.value.stages` in-place via `splice(target)` (Rule #13
// reconciliation), so calling `slice` after `setMissionClass` would
// only see the truncated head. The pre-mutation copy captures the
// tail that's about to be dropped.
function _snapshotDraftForUndo(): {
  missionClass: MissionClass | null
  stages: StageSpec[]
} {
  return {
    missionClass: vehicle.draft.missionClass,
    stages: vehicle.draft.stages.map((s) => deepClone(s)),
  }
}

function pick(value: MissionClass) {
  if (isSigned.value) return
  if (value === vehicle.draft.missionClass) return
  if (isOrphan(value)) {
    // eslint-disable-next-line no-console
    console.warn(
      `[Page11MissionClass] mission class "${value}" is a Rule #16 ` +
        `runtime-reach orphan — backend wiring is not yet in place. ` +
        `Click ignored; consult MOCK_DEBT.yaml + UI_RUNTIME_REACH.yaml.`,
    )
    return
  }
  // J-R7.31.22 — Rule #34 sandbox-UX closure: replace blocking
  // `window.confirm()` with snapshot-on-pre-mutation + non-blocking
  // toast carrying an "↺ Undo" action.
  //
  // Pre-fix flow:
  //   1. operator clicks "Single-stage" while 3 authored stages exist
  //   2. native `window.confirm()` freezes the UI ("هَل أَنتَ مُتَأَكِّد؟")
  //   3. OK → 2 stages dropped IRREVERSIBLY (no undo, no Trash)
  //   4. Cancel → no change (but the friction taught the operator to
  //      AVOID experimentation — opposite of sandbox philosophy)
  //
  // Post-fix flow:
  //   1. snapshot the pre-mutation `{missionClass, stages}` deep-clone
  //   2. apply `setMissionClass(value)` IMMEDIATELY (no block)
  //   3. if authored data was dropped, push a 12s warning toast with
  //      "↺ Undo" → restores both fields atomically via
  //      `vehicle.update({missionClass, stages})` on the snapshot
  //   4. the Rule #31.5 signed-draft guard inside `update()` rejects
  //      the Undo if the operator signs the draft between pick and
  //      click — defence in depth (impossible via the UI today but
  //      cheap to keep).
  //
  // The snapshot copy stored in the toast closure is deepClone'd
  // again on Undo apply so future operator clicks (or programmatic
  // mutations) cannot leak into the snapshot — Rule #20 deterministic
  // restoration. `deepClone` (not `structuredClone`) because the
  // snapshot stages may still be proxy-wrapped when read off the
  // closure (Rule #31 L1 — runtime crash on Proxy structuredClone).
  //
  // @req SR-DSN-TAXONOMY-002 Rule #34 + Rule #23 + Rule #20
  const target = CLASS_META[value].numStages
  const current = vehicle.draft.stages.length
  const droppingPreview = current > target
    ? vehicle.draft.stages.slice(target)
    : []
  const willDropAuthored = droppingPreview.some(hasAuthoredData)
  const snapshot = willDropAuthored ? _snapshotDraftForUndo() : null

  vehicle.setMissionClass(value)

  if (snapshot !== null && snapshot.missionClass !== null) {
    const droppedCount = droppingPreview.length
    const droppedNames = droppingPreview
      .map((s, i) => s.name || t('missionClassBody.stageFallback', { n: target + i + 1 }))
      .join(' + ')
    toast.push({
      kind: 'warning',
      title: t('missionClassBody.removedTitle', { count: droppedCount }),
      detail: t('missionClassBody.removedDetail', { names: droppedNames }),
      // 12 s is long enough for the operator to read the title +
      // reach for Undo on a moderately busy page, short enough to
      // not litter the screen. Material 3 snackbar-with-action
      // recommends 10 s; +2 s for the radio-click→visual-update
      // shift the operator's eyes have to track.
      duration: 12_000,
      action: {
        label: t('missionClassBody.undo'),
        onClick: () => {
          // Re-clone on apply so a future toast keeping the same
          // snapshot reference cannot leak into the new draft state.
          // `restoreFromSnapshot` is the dedicated atomic-write
          // action (J-R7.31.22) — replaces the legacy `update()`
          // path that the J-R7.7.5.14 contract forbids for direct
          // `missionClass` writes. The action honours the
          // signed-draft guard + replicates the Rule #13 invariant
          // check from `setMissionClass`.
          vehicle.restoreFromSnapshot({
            missionClass: snapshot.missionClass,
            stages: snapshot.stages.map((s) => deepClone(s)),
          })
          toast.success(
            t('missionClassBody.restoredTitle'),
            t('missionClassBody.restoredDetail', { count: droppedCount }),
          )
        },
      },
    })
  }
}
</script>

<template>
  <div class="space-y-12" :class="{ 'arabic-copy': isRtl }">
    <WizardPageHeader
      page="1.1"
      :title="t('stage1.page11.title')"
      description-class="max-w-lg text-regular font-normal leading-relaxed text-text-secondary"
    >
      {{ t('stage1.page11.subtitleLong') }}
    </WizardPageHeader>

    <div
      v-if="isSigned"
      class="flex items-start gap-2 rounded border border-warning/40 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
      data-testid="mission-class-readonly-notice"
    >
      <Lock :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <div class="font-medium">
          {{ t(`missionClassBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="mt-0.5 text-warning/85">
          {{ t(`missionClassBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <ul
      class="grid grid-cols-1 gap-3"
      :class="{
        'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35':
          isSigned,
      }"
      data-testid="mission-class-section"
      role="radiogroup"
      :aria-label="t('stage1.page11.sectionAria')"
    >
      <li v-for="c in classes" :key="c.value">
        <button
          class="group flex w-full items-start gap-4 rounded-lg border px-4 py-4 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200"
          :class="[
            c.orphan
              ? 'cursor-not-allowed border-line bg-graphite-surface/20 opacity-60'
              : vehicle.draft.missionClass === c.value
                ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
                : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40',
            isSigned && !c.orphan ? 'cursor-not-allowed' : '',
          ]"
          :data-testid="`mission-class-${c.value}`"
          role="radio"
          :aria-checked="vehicle.draft.missionClass === c.value"
          :aria-disabled="c.orphan || isSigned"
          :disabled="c.orphan || isSigned"
          :title="c.orphan ? t('missionClassBody.orphanTitle') : undefined"
          @click="pick(c.value)"
          @mouseenter="handleHoverEnter(c.value)"
          @mouseleave="handleHoverLeave(c.value)"
          @focus="handleHoverEnter(c.value)"
          @blur="handleHoverLeave(c.value)"
        >
          <span
            class="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 ring-line"
            :class="
              c.orphan
                ? 'text-text-muted'
                : vehicle.draft.missionClass === c.value
                  ? 'text-accent ring-accent/40'
                  : 'text-text-secondary'
            "
          >
            <component :is="c.Icon" :size="16" :stroke-width="1.5" />
          </span>
          <div class="flex-1">
            <div class="flex items-baseline justify-between gap-3">
              <span
                class="font-display text-sm font-medium"
                :class="
                  c.orphan
                    ? 'text-text-muted'
                    : vehicle.draft.missionClass === c.value
                      ? 'text-accent'
                      : 'text-text-primary'
                "
              >
                {{ c.title }}
              </span>
              <span class="text-2xs text-text-muted">{{ c.staging }}</span>
            </div>
            <!--
              Contrast parity (J-FIX-FAMILY-CARD-DESC-CONTRAST, 2026-06-08,
              Rule #94 condition #3 + WCAG AA + Rule #23). Mirrors the
              Page 1.0 family-card description lift: the body summary moves
              from `text-text-muted` (#62666d, ~2.9:1 over the card
              gradient — below the AA 4.5:1 floor) to `text-text-tertiary`
              (#8a8f98, ~4.6:1 — passes AA) so the two pickers share one
              legible body-text weight. The card title + staging tag keep
              their existing treatment.
            -->
            <div class="mt-1 text-xs leading-relaxed text-text-secondary">
              {{ c.summary }}
            </div>
            <!-- Rule #16 — orphan disclosure (replaces silent vaporware
                 with a visible WIP marker). Operators see the
                 limitation, not a button that lies. -->
            <div
              v-if="c.orphan"
              class="mt-2 inline-flex items-center gap-1.5 rounded-md border border-warning/30 bg-warning/[0.06] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-warning"
              :data-testid="`mission-class-${c.value}-orphan-banner`"
            >
              <span>{{ t('missionClassBody.wip') }}</span>
              <span class="opacity-60">·</span>
              <span class="opacity-80">{{ t('missionClassBody.wipPending') }}</span>
            </div>
          </div>
        </button>

      </li>
    </ul>

    <!--
      ════════════════════════════════════════════════════════════════
      EFFECT PANEL (J-FIX-PAGE11-VERTICAL-GAP, 2026-06-08)

      Pre-fix the left column ended at the radio grid (~220 px tall)
      while the right column carried 3D viewer + constraint badges
      (~700 px tall). The 480 px gap read as "half empty on the left,
      dense on the right" — Rule #94 #4 (cognitive load) nominally
      satisfied but the operator's eye had no anchor in the lower
      left quadrant.

      The panel reuses the SAME `hasAuthoredData` predicate `pick()`
      already runs for the Undo-toast drop detection (Rule #23 — no
      duplication). It surfaces:
        * Current stages numbered + named — connects the mission-class
          radio to the concrete stages the operator HAS right now.
        * "Authored" chip on each stage carrying non-default propulsion
          / mass / aero / thermal / canard data so the operator sees
          what's at risk BEFORE a destructive click.
        * Single-line hint reminding them Undo is one click away.

      Rule #94 #2 (immediate feedback — operator sees the structure
      their selection produces) + #3 (guidance — explicit recovery
      path) + #5 (mental model — radio choice ⇄ stages now visible).
      Rule #88 (disclosure proximity — panel sits right below the
      radio cards, no peripheral / no scroll).

      @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88 + Rule #23
      ════════════════════════════════════════════════════════════
    -->
    <section
      v-if="hasStages"
      class="rounded-lg border border-line bg-graphite-surface/20 p-4"
      data-testid="mission-class-effect-panel"
    >
 <!--
 J-FIX-PAGE11-COUNT-DEDUP (2026-06-08) — header reduced to a single
 `<h2>` (was `<header>` with a redundant count chip on the right).
 The count is now conveyed implicitly by the numbered `<ol>` below
 (operator counts rows; the selected radio card also carries the
 same number via its `c.staging` chip). See the matching script
 comment for the full rationale.
 -->
 <h2 class="mb-3 font-display text-2xs font-medium uppercase tracking-wider text-text-muted">
 {{ t('missionClassBody.effect.heading') }}
 </h2>

 <ol class="space-y-1.5" data-testid="mission-class-effect-stages">
        <li
          v-for="entry in stageEntries"
          :key="entry.index"
          class="flex items-baseline gap-2 text-xs"
        >
          <span class="font-mono text-2xs text-text-muted">{{ entry.index + 1 }}.</span>
          <span class="text-text-secondary">{{ entry.label }}</span>
          <span
            v-if="entry.authored"
            class="inline-flex items-center rounded border border-accent/30 bg-accent/[0.06] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-accent/90"
          >
            {{ t('missionClassBody.effect.authored') }}
          </span>
        </li>
      </ol>

      <p
        v-if="usesTwoStageConfigurationSnapshots"
        class="mt-3 rounded border border-accent/25 bg-accent/[0.05] px-2.5 py-2 text-2xs leading-relaxed text-text-secondary"
        data-testid="two-stage-snapshot-contract"
      >
        {{ t('missionClassBody.effect.twoStageSnapshotContract') }}
      </p>

      <p class="mt-3 text-2xs leading-relaxed text-text-tertiary">
        {{ t('missionClassBody.effect.hint') }}
      </p>
    </section>

    <!--
      ════════════════════════════════════════════════════════════════
      PREVIEW PANEL (J-FIX-PAGE11-PREVIEW, 2026-06-08)

      Surfaces the SAME `setMissionClass` reconciliation math the
      operator only sees AFTER the click (via the Undo toast) as a
      pre-commit HOVER / FOCUS preview. Visual contract:

        * Hidden by default (`v-if="preview"` — preview computed
          returns null when nothing is hovered, when the hovered
          class === current, when the option is orphan, or when the
          draft is signed).
        * Amber-bordered when the preview would DROP authored
          stages — eye-magnet on destructive ops BEFORE commit.
        * Accent-bordered for non-destructive grow / no-op
          previews (still informative, not alarming).
        * Per-stage row breakdown:
            - preserved (head of array kept verbatim, "kept" tag)
            - added (new stages with `makeFreshStage`-style names,
              "+ new" tag)
            - dropped (tail of array struck through, "drop" /
              "drop · authored" tag, ✗ marker)
        * Trailing hint adapts to the kind:
            grow → "fill them on Page 1.3"
            shrink (no authored drop) → "safe to drop"
            shrink + authored drop → "Undo brings it back"
            identity (multi-stage no-op) → "no change"

      Rule #94 #2/#3/#5, Rule #88 (panel sits below CURRENT STAGES,
      no scroll / no peripheral), Rule #23 (reuses hasAuthoredData
      + stageFallback + effect.authored copy).

      @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88 + Rule #23
      ════════════════════════════════════════════════════════════
    -->
    <section
      v-if="preview"
      class="rounded-lg border p-4 transition-colors"
      :class="
        preview.hasAuthoredDrop
          ? 'border-warning/40 bg-warning/[0.04]'
          : 'border-accent/30 bg-accent/[0.04]'
      "
      data-testid="mission-class-preview-panel"
    >
      <header class="mb-3 flex items-baseline justify-between gap-3">
        <h2
          class="font-display text-2xs font-medium uppercase tracking-wider"
          :class="preview.hasAuthoredDrop ? 'text-warning' : 'text-accent'"
        >
          {{ t('missionClassBody.preview.heading', { target: previewTargetLabel }) }}
        </h2>
        <span class="font-mono text-2xs text-text-tertiary">
          {{ previewCountLabel }}
        </span>
      </header>

      <ol class="space-y-1.5" data-testid="mission-class-preview-stages">
        <li
          v-for="(p, i) in preview.preserved"
          :key="`p-${i}`"
          class="flex items-baseline gap-2 text-xs"
        >
          <span class="font-mono text-2xs text-text-muted">{{ i + 1 }}.</span>
          <span class="text-text-secondary">{{ p.label }}</span>
          <span
            v-if="p.authored"
            class="inline-flex items-center rounded border border-accent/30 bg-accent/[0.06] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-accent/90"
          >
            {{ t('missionClassBody.effect.authored') }}
          </span>
          <span class="ml-auto font-mono text-[10px] uppercase tracking-wider text-text-muted/70">
            {{ t('missionClassBody.preview.kept') }}
          </span>
        </li>
        <li
          v-for="(a, i) in preview.added"
          :key="`a-${i}`"
          class="flex items-baseline gap-2 text-xs"
        >
          <span class="font-mono text-2xs text-accent">
            {{ preview.preserved.length + i + 1 }}.
          </span>
          <span class="text-text-primary">{{ a.label }}</span>
          <span class="ml-auto inline-flex items-center rounded border border-accent/40 bg-accent/[0.1] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-accent">
            + {{ t('missionClassBody.preview.added') }}
          </span>
        </li>
        <li
          v-for="(d, i) in preview.dropped"
          :key="`d-${i}`"
          class="flex items-baseline gap-2 text-xs"
        >
          <span class="font-mono text-2xs text-warning/80">✗</span>
          <span class="text-text-tertiary line-through">{{ d.label }}</span>
          <span
            v-if="d.authored"
            class="ml-auto inline-flex items-center rounded border border-warning/40 bg-warning/[0.1] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-warning"
          >
            {{ t('missionClassBody.preview.dropAuthored') }}
          </span>
          <span
            v-else
            class="ml-auto font-mono text-[10px] uppercase tracking-wider text-text-muted"
          >
            {{ t('missionClassBody.preview.drop') }}
          </span>
        </li>
      </ol>

      <p
        class="mt-3 text-2xs leading-relaxed"
        :class="preview.hasAuthoredDrop ? 'text-warning/80' : 'text-text-tertiary'"
      >
        <span v-if="preview.hasAuthoredDrop">
          {{ t('missionClassBody.preview.hintDropAuthored') }}
        </span>
        <span v-else-if="preview.dropped.length > 0">
          {{ t('missionClassBody.preview.hintDrop') }}
        </span>
        <span v-else-if="preview.kind === 'grow'">
          {{ t('missionClassBody.preview.hintGrow') }}
        </span>
        <span v-else>
          {{ t('missionClassBody.preview.hintIdentity') }}
        </span>
      </p>
    </section>

    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>
</template>

<style scoped>
.arabic-copy :where(.tracking-wider) {
  letter-spacing: 0;
}

.arabic-copy :where(.uppercase) {
  text-transform: none;
}
</style>
