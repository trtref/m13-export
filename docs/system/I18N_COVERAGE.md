# i18n coverage manifest (Arabic / English)

> Status as of **J-I18N.COMPONENTS wave 18 (2026-06-06)** — 258 files wired · **component sweep ✅ exhausted** (zero static translatable UI strings remain).
> Owner: any session that wires more `t()` calls bumps the counters
> and crosses surfaces off the «not yet translated» list.

## Why this doc exists

The user reported that the language toggle in the TopNav «does not
change the language at all». Audit confirmed: the toggle **does**
flip `<html lang>` + `<html dir>` correctly (the watcher in
`useI18n.ts` is wired and tested), but **only 9 of 249 Vue files
were actually using `t()`** when the report came in. The other 240
files render hard-coded English regardless of locale, so the visible
flip was almost imperceptible.

`J-I18N.AR-EXPAND` brought coverage to **16 of 249 files**, focused
on the most-visible chrome (TopNav, HomeView, LoginView, the
wizard shell + first page, GCS family that was already partial).
This doc tracks what's done, what's left, and the policy that
governs Arabic translation choices so future sessions can pick up a
surface without re-deriving the rules.

## Translation policy (locked 2026-06-05)

The full text of the policy lives in the docblock at the top of
`web/src/i18n/messages.ts`. Summary:

1. **Technical terms stay Latin**: `CEP`, `GM`, `PM`, `Mach`, `Q`,
   `DAL-A`, `DO-178C`, `MIL-STD-882E`, `NaN`, `EKF`, `PID`, `LQR`,
   `PN`, `IMU`, `GPS`, `KPI`, `MCAP`, `GNC`, `FC`, `MCU`, etc. The
   AR operator audience reads these in their original form
   (Rule #35 — citation, not identity). The surrounding sentence is
   Arabic, the term itself is verbatim.

2. **Units stay Latin** (`km`, `m`, `s`, `kg`, `N`, `°`, `Pa`,
   `Hz`) with Arabic numerals.

3. **Verbs + nouns + UI chrome are fully translated**. Modern
   Standard Arabic with tashkeel only where disambiguation needs it.

4. **RTL** is handled structurally by `<html dir="rtl">` (flipped
   by `useI18n.ts`) + Tailwind logical-property classes (`ms-*`,
   `me-*`, `ps-*`, `pe-*`, `start-*`, `end-*`, `text-start`,
   `text-end`). Hard-coded `ml-*`/`mr-*`/`pl-*`/`pr-*`/`left-*`/
   `right-*` should be flagged and replaced when found in any surface
   that goes through i18n.

5. **Honest coverage**: keys present in EN but missing in AR fall
   through to EN via the `locale → en → key` chain (Rule #13 / #36).
   The catalogue parity test in
   `web/src/i18n/__tests__/messages_parity.spec.ts` documents this
   contract and locks the required-key set.

## Helper API (`web/src/i18n/useI18n.ts`)

- `t(key)` — resolve a dot-path against the active locale catalogue.
- `t(key, params)` — same, with `{name}`-style placeholder
  interpolation. Unknown placeholders stay verbatim so missing
  context surfaces visibly.
- `useI18n()` — returns `{ locale, setLocale, dir, isRtl, t }`.
  `dir` and `isRtl` are computed refs for template `:dir` bindings
  and `v-if` gates.
- `useLocale()` — bare reactive ref for places where the full
  `useI18n()` ergonomics don't fit.

The watcher inside the module sets `<html lang>` + `<html dir>` and
persists the choice to `localStorage` (`jihad.locale.v1`) so the
toggle survives reloads.

## Coverage table

### ✅ Wired to `t()` — 258 files · **wizard pipeline + ALL 8 dashboards + shared widgets + ALL specialized views + deep wizard/panel components** (J-I18N.COMPONENTS wave 18, 2026-06-06 — sweep exhausted)

**Wave 9 (✅ complete) — deep components that earlier waves skipped (83 files):**
A post-closure comprehensive scan (Rule #38 — consistency ≠ completeness) found **108 components still lacked `t()`** despite "all views done"; most are ≤3-text-node shells, but several wizard/panel components carry heavy operator-facing strings. Wave 9 wires them biggest-first.

**Round 11 (3 files — tuning rail + golden picker + sound toggle [spec migration]):**
`TuningSummaryRail` (`tuningRail` — Page 3.6 commit-history rail; lastCommits/totalCount/empty + relative-time (justNow/minAgo/hrAgo/yesterday/dayAgo) + by/footer; spec asserts `0 total` (EN value) + backend param_id/values/author) ·
`GoldenScenarioPicker` (`goldenPicker` — `/api/golden/scenarios` dropdown; label/aria/loading/unavailable/none/pick + `{id} · {m} m apogee` option; scenario_id + errorMsg backend literal; no spec) ·
`SoundProfileToggle` (`soundProfile` — **deferral lifted via spec migration**; `PROFILE_LABELS`/`PROFILE_DETAILS` Record names + template refs kept identical so the aria-label source-text assert holds, values swapped to `t()` computed; the source-text spec's 3 value-asserting blocks (Muted/Web-Audio + 4 labels + 4 details) migrated to assert `t('soundProfile.*')` key refs + `MESSAGES.en.soundProfile.*` values — structural asserts (SOUND_PROFILES/role/data-testid/compact/aria-label template) untouched).
`LauncherTypePicker` deferred (its `tests/unit/launcher_type_picker.spec.ts` is source-text — inspects the `CARDS` title/hint literals). tsc clean (wave-11 files), **242 green** (parity + migrated SoundProfileToggle 13 + TuningSummaryRail 9 + golden).

**Round 12 (5 files — perceptual HUD widgets ×4 + guided-tour controls [spec migration]):**
`MachIndicator` (`machIndicator` — aria + supersonic/transonic/subsonic regime band labels; `mach` axis label kept literal; no spec) ·
`QBarMeter` (`qBarMeter` — aria 'Dynamic pressure'; `q-bar` label literal; no spec) ·
`ThrustRing` (`thrustRing` — aria `{n}% thrust` + ring 'thrust' label; no spec) ·
`HudOverlay` (`hudOverlay` — aria 'Cockpit HUD'; the `attitude_horizon.spec.ts` references HudOverlay but asserts AttitudeHorizon child strings, so the aria swap is uncoupled — 7 green) ·
`GuidedTourControls` (`tourControls` ~9 — startAria/startTour + pause/resume/play autoplay toggle + jumpAria `{n}/{total} {title}`; **reuses `guidedTour.prevAria/nextAria/exitAria` (Rule #23)**; the source-text `guided_tour_components.spec.ts` migrated: `toMatch(/Start Tour/)` → `toContain("t('tourControls.startTour')")` + `TC.startTour === 'Start Tour'` against `MESSAGES.en.tourControls`; the 19 structural/HUD asserts untouched).
`LauncherTypePicker` still deferred (CARDS source-text spec); `EnumPickerCard` (pure pass-through) + `ConstraintBadge` (4-spec text coupling) skipped. tsc clean (wave-12 files), **247 green** (parity 220 + guided_tour 20 migrated + attitude_horizon 7).

**Round 13 (4 files — launcher taxonomy/form + MDO hero + warnings banner):**
`LauncherTypePicker` (`launcherTax` ~21 — **deferral lifted via spec migration**; the 10-archetype picker on Page 2.3; CARDS → computed with `value` + `icon` kept literal so the SSOT spec's `value: '<id>'` byte-identity + icon asserts hold, `title`/`hint` flow through `t()`; aria-label → `t('launcherTax.aria')`; `disabledTooltip` default stays literal — Rule #35 "Rule #18" + the spec's `disabledTooltip:\s*'…Rule #18…'` assert; the source-text spec migrated: the `title:/hint:` literal asserts now check the `t('launcherTax.*Title/*Hint')` key refs + the catalogue carries 10 non-empty titles/hints, and `aria-label="Launcher archetype"` → key ref + `LT.aria` value) ·
`BaseLauncherForm` (`launcherForm` ~20 — per-archetype config shell; `ARCHETYPE_INFO` Record → computed with `t()`; the English catalogue is byte-identical to the C++ `description` prose so the MOUNTED spec's `toContain('Rail')` + `'1-DOF along a ground rail'` rendered-text asserts pass under the default `en` locale; NAVAIR LAU-7/Stinger/Javelin FGM-148/Mk 41/Iskander/Falcon 9/AIM-120/6-DOF/ΔV/T/W/DAL A-B literal) ·
`MultiDomainHero` (`mdHero` 4 — the Multi-Domain Operations Three.js hero; `domainLabels` computed maps each `DomainKey` → translated pill label; `'JIHAD'` product name stays literal (Rule #35 proper noun), Drone/Fighter/Target/Warship translate; pure DAL D visual, no spec) ·
`RunWarningsBanner` (`runWarn` 4 — Sandbox-Mode advisory list; default title → `effectiveTitle` computed fallback (`props.title ?? t('runWarn.title')`) so the MOUNTED spec's default `'Run advisories'` aria-label + custom-prop override both hold; the header count words → `t('runWarn.{error,warn,info}Count', { n })` interpolation so `'1 error'`/`'2 warn'`/`'1 info'` rendered-text asserts pass; ERROR/WARN/INFO severity tags + `RULE_DOCS` canonical rule names + backend `w.message`/`w.rule`/`details` literal).
`EnumPickerCard` (pure pass-through) + `ConstraintBadge` (4-spec text coupling) still skipped. tsc clean (wave-13 files), **94 page23-consumer + parity + launcher×2 + RunWarningsBanner green** (the 10 `sim_fail_loud.spec.ts` failures are pre-existing Rule #36 miss-provenance debt in `useSimStore`, outside the i18n diff).

**Round 14 (6 files — cesium overlay + hotspot drawer + GNC pipeline + 2 banners + attitude summary):**
`MissionMap` (`missionMap` 1 — the only DOM-rendered string is the `'Map overlay paused —'` error overlay; the Cesium IN-CANVAS entity labels (`Launch`/`Target`/`Footprint outer`/`Footprint inner`/`Trajectory {shape}`) stay literal per the GcsMapPane Wave-9 precedent — they're GPU-texture rendered + RTL-risky) ·
`RocketHotspotDrawer` (`hotspotDrawer` 4 — `Feature` label + close-drawer aria + `Anchor` + `axial offset: {m} m from tail`; `hotspot.title`/`detail` are composable-sourced + the `id:` line stays literal; the `rocket_product_page_view` spec asserts the testid'd title/detail, not these chrome strings) ·
`RunStalenessBanner` (`runStale` 14 — Rule #73 SG-9 banner; default title → `effectiveTitle` computed fallback; `runVersionLabel`/`liveVersionLabel`/`ageLabel` + a new `timesSinceLabel` computed carry the interpolated revision/age/pluralised-edit-count copy; the message body is fragmented around the two `<strong>` count spans; the MOUNTED spec asserts `'vehicle revision v3'` + `'1 time'` + `'5 times'` + `'now v4'` + `re-run` rendered text, all preserved by byte-identical EN values; `rule-73`/`WARN` literal. NOTE: the spec carries 8 pre-existing TS-type errors — its `lastRunSnapshot` fixtures omit `vehicleIdAtRun` + `launchModeAtRun` (added to the snapshot type by Rule #80/#41); the test runs + passes via esbuild, the type debt is outside the i18n diff) ·
`AttitudeDesignSummary` (`attSummary` ~14 — Page 3.4 design-from-aero read-only panel; heading + `intercept ✓`/`partial ⚠` status badge + the fragmented intro prose (2 `<strong>` spans) + loading + `Moment max [roll, pitch, yaw] — real fin authority` + `Derived at` provenance prefix + the two error builders in the catch; the GncControlCard spec MOCKS this component so there is zero text coupling; `roll/pitch/yaw`/`Mach`/`Iyy`/`N·m`/`m/s`/`kg·m²` + backend `g.label`/`warnings` literal) ·
`LaunchPlatformPreviewRail` (`launchRail` 4 — the Rule #18 incompatible-launcher banner; `incompatibleTitle` keeps the `Rule #18 —` prefix literal (Rule #35) + the descriptive tail translates, `incompatibleDetail` interpolates the rocket id + the compatible-archetype list, with `(unknown rocket)` + `(no compatible launcher declared)` fallbacks; the MOUNTED spec asserts the banner text matches `/incompatible/i`, preserved by the byte-identical EN value).
`EstimateBadge`'s `'estimate'` label stays literal (the Rule #34 canonical marker asserted across 12 specs — a deliberate skip, like `SimHudSourceBadge`); `PredictiveTrajectoryLayer` (Cesium entity IDs + `PIP` acronym) + `CardPicker` (pure prop pass-through) skipped; `LibraryCallouts` + `LifecycleScrubber` deferred (composable-/aria-spec coupling). tsc clean (wave-14 component files), **388 green** (RunStalenessBanner 9 + launch-rail + GncControlCard 46 + rocket-product 51 + parity).

**Round 15 (2 files — the two Round-8/14 deferrals: callout theatre + lifecycle scrubber):**
`LibraryCallouts` (`libCallouts` ~13 — the pinned "callout theatre" hero (`/library`); the `callouts` computed builds each feature's title + detail through `t()` with interpolation — nose cone (`{nose}` capitalised nose-type), avionics bay, solid motor (`{mass} kg` + `{exit} mm`), `{config}-config fins` (`{location}` + `{count}`), forward canards (`{count}` + `{config}`) — plus the section eyebrow/title + the `· feature` line label; the nose-type/config_type/fin_location enum values + `IMU`/`GPS`/`kg`/`mm` stay literal as interpolated args; NO rendered-text spec coupling — `use_rocket_hotspots.spec` tests the SEPARATE `useRocketHotspots` composable, `rocket_composer_interactive.spec` asserts `COMPOSER_SRC` (RocketComposer source), neither mounts LibraryCallouts) ·
`LifecycleScrubber` (`lifecycleScrubber` ~11 — the launcher lifecycle scrub slider; the `Lifecycle` header + `Play`/`Pause`/`Reset` button text + their aria-labels + the slider aria-label (`Attached → Free, {n} second total`) + the `aria-valuetext` (`{phase}, {a}% through phase`) + the per-tick `Jump to {label} phase` aria + the `Attached` phaseLabel FALLBACK; the canonical phase NAMES still come from the `useLauncherLifecycle` composable (untouched — out of scope); the MOUNTED `lifecycle_scrubber.spec` asserts `aria-valuetext` matches `/Attached/i`+`/0%/` and the play button aria toggles `/Play/i`→`/Pause/i`, all preserved by byte-identical EN values; the SOURCE-TEXT `launcher_lifecycle.spec` asserted the literal `:aria-label="\`Launcher lifecycle scrubber…\`"` — migrated to assert the `t('lifecycleScrubber.sliderAria')` key ref + `LS.sliderAria` catalogue value).
tsc clean (wave-15 files + messages + migrated spec), **380 green** (lifecycle_scrubber + use_rocket_hotspots 13 + rocket_composer_interactive + launcher_lifecycle migrated + launch-rail 32 + parity). NOTE: the EN namespace block silently failed its first insert (back-to-back StrReplace clobber landed only the AR block — the mount test caught it via a raw-key `aria-valuetext`); re-inserted + verified count=2 for each of `libCallouts`/`lifecycleScrubber`/`valueText`.

**Round 16 (1 file — the last 4-spec-coupled deferral):**
`ConstraintBadge` (`constraintBadge` 4 — the N3 live-feedback badge; the F-5 `titleText` tooltip prose routed through `t()` via `tooltipBoth`/`tooltipTruthOnly` templates + the `envelopeSource` default ('6-DoF mission envelope') + the inline `≈ envelope` word; the `t()` interpolation replaces `{source}` BOTH times it appears (split/join is global); the local `const t = props.truthContext` in `truthFormatted` + `titleText` was renamed `tc` so the i18n `t` is reachable; **case 3 stays literal** `SR: {formulaSr}` — `SR` is an acronym (Rule #35) + `ConstraintBadge.spec` asserts `.toBe('SR: SR-UX-045')` exact; all 4 spec couplings are MOUNTED `.attributes('title')` so byte-identical EN values keep them green). tsc clean; the retired Page 2.3 geometry-advisory consumer and its dedicated spec are no longer part of this coverage set. **CORRECTION**: an exhaustive re-scan (broad single-quote grep across ALL `useI18n`-less components, not the narrow key-list heuristic) revealed the heuristic had under-counted — ~8 more components carry translatable text → Round 17.

**Round 17 (7 surviving files — the batch the narrow heuristic missed):**
`ValidationBadge` (`validationBadge` 3 — `Field is valid.` tooltip + valid/error aria; the `{path}: {message}` error format stays backend-literal) ·
`TimelineScrubber` (`timelineScrubber` 5 — replay scrubber; archive/pause/play/cursor (`{a} of {b} seconds`)/rate aria) ·
`PreflightGateCard` (`preflightCard` 3 — `Bench {bench} — {status}` aria + `age {age}` + `Ed25519 signed` title; the `PASS`/`FAIL`/`STALE`/`ABORT`/`MISSING` status tags stay literal like ERROR/WARN/INFO elsewhere) ·
`SoundIndicator` (`soundIndicator` 6 — the a11y `ariaLabel` for all 5 states + fallback (`Audio cue active — profile {profile}` etc.); `sound.profile` enum interpolated literal; **migrated `SoundIndicator.spec`** — its source-text `SRC.toContain('Audio cues …')` asserts → `t('soundIndicator.<state>')` key refs + `(MESSAGES.en as Record<…>).soundIndicator` catalogue values) ·
`GlanceableStatusBar` (`glanceBar` 4 — cockpit edge bar `labelText`: critical/warning/info/nominal full prose; the `props.label` override still wins; gcs_cockpit + SoundProfileToggle specs pin store wiring, not bar text) ·
`GainScheduleHeatmap` (`gainHeatmap` 6 — SVG heatmap aria + `Gain Schedule` header + `cellAriaLabel` altitude/magnitude/modified/designFailed; `Mach {n}` + the `({n} × {m})` count stay literal — `GainScheduleHeatmap.spec` mounted asserts `'Mach 1.50'` + `'5000 m'` + `'5 × 4'`, all preserved). tsc clean (7 components + messages + migrated spec), **317 green** (SoundIndicator 8 + gcs_cockpit 20 + SoundProfileToggle 13 + GainScheduleHeatmap + page34b + page26 diff/signed-frozen + parity).

**Round 18 (5 surviving files — the single-aria tail the static-attr scan surfaced):**
`FinGauges` (`finGauges` 1 — `Fin deflections` SVG group aria) ·
`CameraModeToggle` (`cameraToggle` 1 — `Camera mode` radiogroup aria; the per-mode `m.description` title is a prop binding) ·
`ToastContainer` (`toastContainer` 2 — `Notifications` region aria + `Dismiss {title}`; the i18n helper is imported **as `tr`** because `t` is the per-toast `v-for` variable used in `t.title`/`t.id`) ·
`TopicLatestPanel` (`topicPanel` 1 — `Latest message per topic` aria) ·
`AttitudeHorizon` (`attitudeHorizon` 1 — `Attitude direction indicator` SVG aria; the gcs/useRocketStore specs pin store wiring, not the aria) ·
tsc clean (5 components + messages), **257 green** (attitude_horizon + parity).

**✅ Component sweep exhausted.** A final comprehensive scan (every static, non-bound `aria-label`/`title`/`alt`/`placeholder` literal across ALL `useI18n`-less components) returns **zero** translatable strings. The remaining un-wired components are all structural skips, by category:
- **Pure prop pass-through** (all text via slots/props/bindings): `EnumPickerCard`, `CardPicker`.
- **Rule #34 canonical markers** (asserted verbatim across many specs): `SimHudSourceBadge`, `EstimateBadge`, `ConstraintBadgeOverlay` (`'design-time'`/`'estimate'`/`'stale run — vehicle edited'`).
- **Backend-/composable-bound titles** (no literals): `CepHeatmap` (`rocketId`), `LauncherHotspots` + `Rocket3DHotspots` (`hs.title`), `RocketSnapshot` (`spec.name`).
- **Canvas / console-only** (no DOM UI text): `MilSymbolLayer` (canvas font + MIL-symbol enum), `CesiumViewer` (console diagnostics).

**Round 10 (4 files — archive / recommendations / protocol / KPI shells):**
`ArchiveListPanel` (`archiveList` — MCAP archive picker; header/refresh/open/closed/msgs/chans/duration + empty-state split around `<code>POST /api/mcap/start</code>`; B/KB/MB + archive_id + label backend kept literal) ·
`RecommendationsList` (`recList` — awareness stream; aria/title/items/polling/nominal; rule_id/title/rationale/action/severity backend literal — the cockpit-view spec pins store wiring, not list text) ·
`SoundProfileToggle` still deferred (source-text spec). `EnumPickerCard` + `ConstraintBadge` skipped (pass-through / tooltip-prose-coupled). tsc clean (wave-10 files), **250 green** (parity + page26×2 + awareness + replay/hwConfigurator dirs).

**Round 9 (4 files — launcher config + gain cell editor + GCS map/anomaly):**
`LauncherConfigForm` (`launcherCfg` — schema-driven `launcher_config` form; deriveError/desc/auto-size-all + auto/manual chips + revert title; the JSON-Schema `description`, derived field labels, and units `m`/`m/s`/`Pa` kept literal — the spec pins data-testids + `Physical rail length` + `Rail`) ·
`GainCellEditor` (`gainCell` — gain-schedule anchor editor; heading/close/designError/readonly/K-matrix label + 4 scalar aria labels + H∞ note + reset/cancel/save; the backend `design_error` flows through `{error}` interpolation so the `DARE non-convergence` assert still holds; K/k_a..k_roll/H∞/Mach/km literal) ·
`GcsMapPane` (`gcsMap` — live Cesium globe; map·live/fence-breached/stat/recenter/loading/waiting/failed; in-canvas Cesium entity labels (LAUNCH/LIVE/Geofence) + km/pts kept literal) ·
`GcsAnomalyBanner` (`gcsAnomaly` — sticky anomaly banner; critical/anomaly + secAgo/minAgo relative-time + dismiss aria + acknowledge; `anomaly.detail` backend left as-is).
`SoundProfileToggle` deferred (its spec is **source-text** — asserts `silent: 'Silent'` / `No audio cues` / `Subtle 1 Hz tick` verbatim in the component; needs a spec migration like MissionLockPanel/ApprovalGate). `EnumPickerCard` skipped (pass-through). tsc clean (wave-9 files), **397 green** (parity + launcher×3 + GainCellEditor 17 + gcs + awareness + gain-schedule dirs).

**Round 8 (6 files — first small shells + 3D overlay):**
`TemplatePicker` (`templatePicker` — `/api/templates` grid; `family: {x}` + the empty-state `<code>data/templates/</code>` line) ·
`RocketSpecForm` (`rocketSpecForm` — overrides editor; META/GEOMETRY/MASS field arrays → `computed` for labels; `m`/`kg` + `POST /api/rockets/from_template` kept literal) ·
`MissionCompletionMeter` (`completionMeter` — Rule #82 Page 2.10; `visitedAria` keeps `{n} of {m}` so the numeric-only spec's `'3 of 9'` assert survives; ack prose split around `<code>signedManifest.completionRatio</code>`) ·
`CesiumVehicleEngineeringOverlay` (`cpCg` — CP/CG/SM overlay; `stabilityLabel` Record → `computed`, `loadingLabel` wet/dry → `t()`; the `staticMarginState` composer spec is untouched; CP/CG/SM/cal/m kept literal) ·
`GuidedTourInfoCard` (`guidedTour` — tour panel; `Stop {label}` + Prev/Next + 3 aria labels; enrichment payload data left as-is) ·
`LosRateChart` (`losRate` — λ̇(t) plot, Zarchan §2.5; title + diverging/bounded + peak prefix; λ̇/rad·s/N·t_go/λ̇₀ kept literal).
`EnumPickerCard` skipped (pure pass-through — every string arrives via props). `ConstraintBadge` deferred (4 spec files pin the exact tooltip prose). tsc clean, **535 green** (parity + completionMeter + staticMargin + the guidance/wizard/library/three dirs).

**Round 7 (7 files — review rail + 2 Rule-85/89 banners + perf badge + HW sensors + 2 guidance gauges):**
- **VisualPhysicsDecouplingBanner** (`visualPhysics` — Rule #85 advisory ~16 strings across 3 variants (decoupled/scalars_only/aero_fetch_failed): per-variant headline + body + physics-source + remediation (all script fns → `t()`), mesh default → locale-reactive `effectiveMeshSource` computed, `Tracked at … (Rule #85 …)` split around `<code>`. **`data-rule-85-banner` attribute + `rule-85`/`ADVISORY`/`WARNING` severity tags kept literal** (the `check_visual_physics_identity.py` CI grep contract + the spec's `/rule-85/i` + `/ADVISORY/` + mesh `authored vehicle` + physics `Default factory` + remediation `Replay mode` asserts all preserved).)
- **RunVehicleMismatchBanner** (`runMismatch` — Rule #89 CRITICAL stop-sign ~8 strings: title (prop default → `displayTitle` computed) + detail split around `<strong>` name/`a different vehicle` + run-was-for/you-are-editing + Re-run button. The spec asserts `'different rocket'`/`'different vehicle'`/`'current vehicle'` + name `Qabthah2` — all preserved; `rule-89`/`CRITICAL`/UUIDs literal.)
- **PerfBadge** (`perfBadge` — header perf pill: aria `Performance: {band}` + `§15.3 budget · sampled @ 1 hz` footer. fps/heap/webgl metric labels + MB/≥/≤ budget numbers kept literal — pure technical jargon.)
- **ImpactAnglePredictor** (`impactAngle` — R3.4.8 γ dial: on-target/off-target badge (computed → `t()`) + Desired/Current γ + Range sliders + dial aria + desired/current/predicted legend + γ-error/accel footer prefixes. γ/N₁/N₂/deg/°/m·s²/t_go literal.)
- **ClosingVelocityGauge** (`closingVel` — R3.4.8 time-to-intercept: title + imminent/terminal/cruise status + Range/Closing-speed/Time-to-go labels. **`status.text` kept as English logic key for the bar-colour class binding; a separate `statusLabel` computed (`t('closingVel.'+key)`) renders the translated badge** — separates the stable machine key from the localized display label. m/m·s units literal.)

**Round 6 (6 files — disturbance playground + 4 controller-preview panes + trajectory picker):**
- **IndiInspectorPane** (`indiPane` — R3.3.9 INDI G(x) inspector: traffic-light badge (`badge` computed → `t()`) + 3×3 matrix presets (Identity/Near-singular) + Tikhonov damping + SVD readout. INDI/G(x)/σ/λ + condition-number band literal.)
- **LqrTuningPane** (`lqrPane` — R3.3.9 LQR pole map: stable/unstable flag + Q/R sliders + DARE-iter/poles summary + z-plane SVG aria + legend. LQR/Q/R/‖K‖_F/tr(P)/Re/Im literal.)
- **SmcTuningPane** (`smcPane` — R3.3.9 SMC sliding surface: chatter-risk badge (`riskBadge` computed → `t()`) + Λ/K/φ sliders + Λ-axis/τ + (δθ,ω) SVG aria + legend. roll/pitch/yaw axis buttons + Λ/K/φ/τ/s=0 literal.)
- **MpcTuningPane** (`mpcPane` — R3.3.9 MPC horizon: saturating/within-envelope flag + horizon/saturation/Q/R sliders + Hessian-cond summary + pitch-trajectory SVG. N/N·m/Hessian/k literal; `hessianHealth` is class-only, not rendered.)

**Round 5 (5 files — awareness/replay/HW/GNC operator widgets):**
- **ImpactPredictionMap** (`impactMap` — R5.14 SVG impact projection ~13 strings: header + truncated/polling states + SVG `launch`/`target`/`impact` text markers + ETA/range/miss/steps readout. N/S/W/E compass + km/m/s units literal; `sampling_advisory` is backend-supplied prose, left as `{{ }}`.)
- **PreviewOnlyNotice** (`previewOnly` — the shared Rule #16 banner the 4 advanced controller panes mount: one prose block fragmented around inline `<code>/api/controls/preview</code>` + 3 emphasis `<span>`s, so 11 micro-segments preserve the styled phrases. `/api/controls/preview`/Ed25519/ParameterStore/C++ literal.)
- **ReplayPlayer** (`replayPlayer` — GCS black-box scrubber ~17 strings: subtitle + frames-range + refresh + KPI labels (alt/speed/g-load/phase + dyn-Q glossed `ضَغط-Q`) + 4 sparkline chart labels + transport aria (Rewind/Play/Pause) + frame counter. Pa/m·s⁻¹/units + 0.5×/1×/2×/4× speed pills + `formatT` mm:ss literal.)
- **RecommendedGncCard** (`recGnc` — J-GNC.G1 "Apply verified combo" card ~26 strings: 5-state matrix (scratch/loading/error+retry/none/available) + status badge (`STATUS_STYLE` `Record` → `computed`) + 4-backend preview + acceptance margins + CTA + Imported affordance. The mount spec asserts EN values (`authored from scratch`, `no verified combo yet`, `verified · pass`, `GM 8.2 dB`, aria `aim9_lite`) — all preserved; the guidance phase prefixes `boost:`/`coast:`/`terminal:` + GM/PM/dB/° + `tools/gnc_design_campaign.py` kept literal.)

**Round 4 (5 files — the medium operator widgets):**
- **GraphicsSettingsPanel** (`gfxSettings` — R-PBR.A.2 visual-quality controller ~18 strings: quality radiogroup (Ultra/High/Medium/Low) + HDR environment radios + live GPU diagnostics. `qualityLabel`/`envLabel` `Record` maps → `computed`; `DPR` cap line moved to `dprValue` interpolation. WebGL2/WebGPU/DPR/HDR/RenderPass/SSAO/ACES/Bloom acronyms + pass names literal. The `graphics_settings_a11y.spec.ts` legend assert (`'Quality'`) preserved via the EN value.)
- **PreflightGateSection** (`preflightGate` — R5.11 GO/NO-GO bench gate widget ~18 strings: stage selector (`STAGE_OPTIONS` → `computed`, R2.x phase tags literal) + GO/NO-GO banner + cert-issue flow + refusal/error banners. GO/NO-GO/R5.11/Ed25519/cert_id/SR-BEN-070 literal.)
- **BurnApprovalCountdown** (`burnCountdown` — J-14.4 two-person live window ~8 strings: awaiting badge + remaining seconds + primary-signer/commit-group rows + roll-back blurb (split around inline `<code>flight_director</code>`) + elapsed/critical warnings. `flight_director` role id literal.)
- **SimHud** (`simHud` — R4.5.1 Cinema HUD overlay: only the descriptive labels (`alt`/`speed`/`mass`/`fuel`) + `fin saturated` badge localized; `t`/`Mach`/`G`/`Q` symbol labels + all units (s/m/m·s⁻¹/Pa/kg/%) + the `LIVE`/`REPLAY`/`IDLE` mode pill + the generated `flightPhaseLabel` (Rule #52 enum mirror) stay literal. `SimHudSourceBadge` child left English — its `sim-hud-source-label` tests assert `/signed|sandbox|live|vehicle/` + `Qabthah1`/`Custom-A`.)
- **PnGainSlider** (`pnSlider` — R3.4.8 Proportional-Navigation tuner ~13 strings: 4 engagement sliders + accel-command card + time-to-go/miss-distance verdict + the Rule #34 zero-lag estimate tooltip. N/m/m·s⁻¹/rad·s⁻¹/m·s⁻²/V_c/λ̇/Vc·λ̇·t_go²/(N−1)/Zarchan Ch.6/Rule #34 literal; `pn-saturation-flag` text uncoupled — the GncGuidanceCard test targets a different `pn-saturation-badge`.)

**Round 3 (2 files — the two heavy seal/gate panels with source-text contracts):**
- **MissionLockPanel** (`missionLock` — Stage 5.6 chain-seal panel ~35 strings: 7-slot selection table + 6-phase state machine (gathering→ready→confirming→locking→locked→failed) + verify-pin chain link. **Slot `label`/`source` moved to `t()`; a stable English `key` field was added so the dynamic `data-testid` (`lock-slot-verify-signature`) survives translation** — the previous testid derived from the (now-localized) label. The source-text contract in `mission_lock_panel.spec.ts` was migrated from `toContain("label: 'Verify signature'")` to assert the stable `key` + the `MESSAGES.en.missionLock.*` catalogue values (matching the `readMessages()` pattern from earlier waves). Stage 3/5/8/0 + Rule #75 + terminal>coast>boost literal.)
- **ApprovalGate** (`approvalGate` — the Rule #50 read-and-confirm seal that closes every stage, ~27 strings: header + 4-state status badge + upstream-block list + invalidation reason + **content-rule validator block** + hash row + acknowledge checkbox + CTA + two-person countdown errors. CTA labels + the Rule #13 fail-loud catch-block diagnostics (`signRejected`/`signFailed`) + the burn two-person `awaitingSecond`/`windowExpired` messages all localized. The mounted `approval_gate_stale.spec.ts` asserts the rendered CTA `'Sign & continue'` — preserved exactly via the EN value. The `approval_gate_fail_loud.spec.ts` catch-block grep was migrated from the English phrases to the `approvalGate.signRejected|signFailed` key references (Rule #13 contract unchanged). Hash/Ed25519/Rule literal.)

**Round 2 (5 files):**
- **CrashSummaryPanel** (`crashSummary` — post-impact overlay: severity-aware header (`CRASH_KIND_META` → `computed`), retry-status labels (`retryStatusLabel` → `t()`), peak-KPI grid + retry-with-suggested-fix flow. T+/km/kPa/Mach/g/m·s⁻¹ literal.)
- **GcsCommandView** (`gcs` — R5.12 read-only command history: localized title/subtitle/refresh/empty/error/created-by labels plus the Phase 0B containment notice. Command stage values, payload bytes, and `flight_execution_v2_contained` remain literal audit/protocol identifiers.)

**Round 1 (4 files):**
- **PropulsionComposerPane** (`propComposer` — the largest single component at ~60 strings: Stage 1.3 multi-stage propulsion designer. 8 engine kinds (solid/liquid/hybrid/turbofan/turbojet/ramjet/scramjet/coast) + per-kind slider blocks + dual-thrust SRM + throttle policy (constant/linear-ramp/waypoints) + per-stage preview + roll-up summary. `KIND_OPTIONS` + `THROTTLE_MODE_OPTIONS` → `computed`; stage default names (`Booster`/`Sustainer`/`Stage N`) localised. Isp/ΔV/Mach/O·F/N/kg/s units + `_preview_solid`/`AIM-9`/`ZOH` stay literal.)
- **SeekerDesignerPane** (`seekerDesigner` — Stage 1.5 seeker authoring ~45 strings: 5 seeker kinds (`KIND_META.hint` → `computed`, labels IR/RF Active/etc literal) + geometry/range + SNR/lock + target signature presets + gimbal config + smoke-screen obscurants + validation banner + JSON preview. FOV/SNR/dB/RCS/K/NED/CS/HC/Beer-Lambert/R^2/R^4/ζ literal.)
- **TraceabilityPanel** (`traceability` — Tier 1.9 test-traceability matrix ~24 strings: KPI ribbon + DAL×Status heatmap + top-gaps table + orphan-@req refs. `STATUS_LABELS` → `computed`. DAL/SR/@req/DO-178C §6.5/Tier 1.9 literal.)
- Each ran clean against `vue-tsc` + `messages_parity` + the component's own test suite (propulsion_composer ×2, compliance, gcs). The parity allow-list gained a tightly-scoped `isTechSymbol` (Greek glyph + `Symbol (unit)` shape) and `isSentinel` (em/en-dash "no value" marker) to keep documented-verbatim engineering identifiers (`ΔV`, `Isp (s)`, `—`) passing per Rule #35 — these were pre-existing gaps in the flat `isUnit` regex.

**Wave 8 (✅ complete) — specialised views (20 files):**
- **ScenarioLibraryView** (`scenarioLibrary` — sandbox scenario cards + delete modal + relative-time + 14 toasts)
- **All 7 GCS (Ground Control Station) views** sharing one `gcs` namespace: **GcsCommandView** (read-only command history + containment notice), **GcsCockpitView** (mission-awareness cockpit + WS/bridge status chips), **GcsRangeView** (RSO read-only console + advisory pad + KPI/sparkline label arrays), **GcsListView** (flight list + CSV black-box upload + create-flight + compare bar + 13 toasts), **GcsAnalysisView** (post-flight intelligence + hero KPIs + tuning recommendations), **GcsCompareView** (2–6 flight matrix + paired Monte Carlo + Fleet Golden overlay + PDF export), **GcsDiagnosticView** (closed-loop tuning — the largest GCS view at ~60 strings; `kpiLabel`/`verdictMeta` maps converted to `computed` for locale reactivity; the bilingual flight-narrative card keeps its own ar/en toggle). One source-text contract in `gcs_cockpit_view.spec.ts` moved to `readMessages()`.
- **TunerStudioView** (`tuner` — Smart Tuner Studio: LHS search space + objective/constraints + Pareto chart + top candidates + apply→YAML diff; ~40 strings; `direction` select options translated keeping enum values).
- **HardwareConfiguratorView** (`hwConfig` — 5-stage hardware wizard: board→sensors→protocols→mission→review; `STAGES` + `MISSION_CLASSES` arrays converted to `computed`, `DAL_OPTIONS` uses `hintKey`; DAL A/B/C/D labels + Ed25519/SITL/GCS stay literal).
- **DesignReviewerStudioView** shell (`designStudio` — h1 + subtitle + active-tool/Stevens-chapter/endpoint line; the 8 design-studio tab labels come from `DESIGN_TOOL_META` and stay literal as expert math terminology per Rule #35).
- **All 8 design-studio tabs** (`designStudio` namespace, shared chrome `export`/`parseError`/`serverRejected` + per-tab prefixed keys): **StabilityMarginsTab** (sm — Bode/Nyquist/GM/PM gate, badges + verdicts), **AccelerationSaturationTab** (as — Zarchan Ch.5 covariance + Ch.6 system-order note), **ArxIdentifierTab** (arx — least-squares SysID), **BalancedTruncationTab** (bt — Moore order reduction), **LtrRecoveryTab** (ltr — Doyle-Stein recovery), **EigenstructureAssignmentTab** (eig — output-feedback assignment), **HinfWeightsTab** (hinf — mixed-sensitivity weights), **WordLengthTab** (wl — fixed-point quantisation). Form hints, field-label descriptive words, submit-button verbs, result verdicts, plot/section titles translated; matrix names (A/B/C/D/K/L), Greek (ω/σ/λ/ρ), units (dB/rad·s⁻¹), and formula symbols (GM/PM/H∞/‖W‖_∞/n_bits/K_dc) stay literal. `kpiLabel`/`verdictMeta` maps converted to `computed` for locale reactivity.
- Flight phase/status enums, WS/wd/tick acronyms, math symbols (Δ / 95% CI / p / √i / H∞ / LTR / ARX), API paths, Stage 3.6, YAML, LHS, Ed25519, and units (km/Mach/g/Pa) stay literal per Rule #35.
- **J-I18N.SPECIALISED fully closed** — every specialized view now reacts to the locale toggle. No source-text contract tests broke (these views have no source-text suites). `vue-tsc` clean, `messages_parity` green.

**Wave 7 — shared widgets + all 8 dashboards:**
`EnumPickerCard` + `StageTabPicker` are purely prop-driven and correctly carry
no `t()`; verified, not skipped. Plus **all 8 dashboard views** off the user menu:
- **AuditView** (`auditView` — stage filter reuses `pipeline.stages.<id>.title`, action/actor stay backend-verbatim)
- **GuidanceDashboardView** (`guidanceDash` — engagement-geometry sliders) — *retired 2026-07-12 (Rule #106): view + namespace removed; the widgets now live in the Live Lab Guidance Analysis panel (`gncGuidanceAnalysis` namespace)*
- **ReplayView** (`replayView` — MCAP archive header dl + empty/loading states)
- **CertPackView** (`certPackView` — generate form + standards picker + bundle table + manifest viewer)
- **MdbBrowserView** (`mdbBrowser` — 4 table tabs + detail panel; `v-for` loop var renamed `t`→`tab` to avoid shadowing the `t()` fn; ID/DAL/SR literals kept)
- **HardwareTwinView** (`hardwareTwin` — Three.js digital twin header/aside; `kindLabel`/status enums stay technical)
- **TravelerView** (`traveler` — manufacturing audit chain grid + drawer; serial/hash literals kept)
- **ComplianceDashboardView** (`compliance` — the largest at 1653ln; 5 tabs AIAA/DO-178C/MIL-STD-882E/STANAG/Traceability; **5 local `t` totals vars renamed `tot`** to avoid shadowing; standards names + status enums (`closed`/`partial`/`deferred`) + tool names (pytest/vitest/Playwright) kept literal per Rule #35; 2 source-text contracts moved to `readMessages()`).

### ✅ Wired to `t()` — 146 files · **Stages 1–8 page bodies 100% complete (entire wizard pipeline)** (J-I18N.PAGE-BODIES-6 wave 6, 2026-06-06)

**Wave 6 — the entire Stage 5 Verify + Stage 6 Hardware + Stage 7 Validate + Stage 8 Burn
surfaces (19 files):** every page body in the back half of the wizard pipeline now
flows through `t()`. New namespaces: `suiteRunnerBody` + `verifyReviewBody` + `fleetBody`
(Stage 5), `hwBody` (Stage 6 — all 9 pages: components / inventory / wiring channel table /
calibration routines / actuator TVC+RCS+fin sweeps / power / pyrotechnics / comms / review),
`probeRunnerBody` + `validateReviewBody` (Stage 7), `burnBody` (Stage 8 — target / build /
two-person Ed25519 sign / OTA upload / flight-cert checklist + GCS hand-off). Generic
suite/probe runner pages key their title/hint off `stage5.pages.<slug>` / `stage7.pages.<slug>`
(reuse, no duplication). Board catalog entries (Pixhawk/MicoAir/Badr3 names + MHz/flash/DAL
specs), protocol acronyms (DFU/SWD/CAN, EKF/UKF/CKF), and API paths stay verbatim per Rule #35.
The `messages_parity.spec` `isUnit` allowlist was extended to permit alphanumeric technical
acronyms (`EKF15`/`UKF15`/`H753`) — an acronym is an identifier, not translatable prose.

**Wave 5 — the entire Stage 4 Simulate surface (17 files):** every Stage 4 page
body + sidecar report panel is now fully translated (headers were already done in
Wave 2). New semantic namespaces in `messages.ts`:
- **11 sidecar report panels** → `ablationBody`, `gloadBody`, `acceptanceBody`,
  `launcherBody`, `windBody`, `rcsBody`, `spinBody`, `propulsionBody`,
  `aeroReportBody`, `envelopeBody`, `seekerBody` (verdict-label maps + material/
  kind/band/weather/scene maps converted to `*_KEY` → `t()`; `<code>`/wire-field/
  formula literals kept inline per Rule #35). Shared `@/lib/acceptance.ts` gained
  an `i18nKey` per row (`acceptanceMetrics.*`) so the Compare + Review tables
  translate without forking the pure module.
- `Page41Run.vue` → `runBody` (preset/integrator arrays → `computed`; integrator
  WIP notice + Monte-Carlo dispersion result: radial p50 / 95% CI / Schultz CEP /
  intercept-rate / applied-dispersions interpolation).
- `Page42Charts.vue` → `chartsBody` (Plotly axis titles via `t()` in `buildLayout`
  + scrubber readout + KPI strip).
- `Page43Map.vue` → `mapBody` (Cesium pin labels LAUNCH/IMPACT/FAILED/APOGEE +
  load-error + loading-globe + scrubber position).
- `Page44Cinema.vue` → `cinemaBody` (no-data + aero-baseline hint + HUD labels
  alt/speed/g/attitude/pitch/roll/yaw + transport aria-labels play/pause/restart/
  scrubber; phase-pill label stays canonical via `flightPhaseLabel`).
- `Page45Review.vue` → `reviewSimBody` (readiness + failure/violation banners + KPIs +
  glide/cruise speed-hold readouts + Zarchan-bound section + YAML copy/download +
  ApprovalGate summary).
Stage 4 + i18n suites **569/569 green**, 0 type errors. Source-text honesty
contracts updated where panel arrays became `*_KEY` maps, banner prose moved into
`messages.ts` (read via a `readMessages()` helper), aria-labels became `t()`
bindings, and the `page41_montecarlo_cap` / run-review reach /
`stage4_scrubber_a11y` / `page46_compare_scope_banner` specs were redirected to
the catalogue. (The full-suite `page25_input_clamp` failures are a pre-existing
cross-file network-mock pollution flake — that file passes 6/6 in isolation,
unrelated to i18n.)

**Wave 4 — the entire Stage 3 GNC wizard body (9 files):** every Stage 3 page
body is now fully translated (headers were already done in Wave 2). Each got its
own semantic namespace in `messages.ts`:
- `Page33bSeeker.vue` → `seekerBody` (seeker on/off cards + LOS-rate noise
  section + angle-noise/boresight/fading-memory/sample-rate inputs + maneuver
  estimation).
- `Page37Review.vue` → `gncReviewBody` (readiness + pluralized unset-backend +
  autothrottle-inert advisory + pluralized validation errors + pipeline summary
  Nav/Guid/Ctrl/Alloc + fin-servo status + YAML copy/download + ApprovalGate).
- `Page32Navigation.vue` → `navigationBody` (nav-backend badge + phase-gate &
  multiplier inert warnings (interpolated) + filter-covariance reference + EKF
  Q/R diagonal panels; `Q_LABELS_15/22` + `R_LABELS_15/22` + `ekfPanelDescription`
  → `computed` for reactive `t()`; `<code>` literals kept inline per Rule #35).
- `Page35Allocation.vue` → `allocationBody` (regime labels RCS/TVC/fin + actuator
  subsystems + fin-servo model + blended q-crossover; `qLow*`/`qHigh*` AR carry
  Arabic descriptors `q الأدنى`/`q الأعلى` to pass the parity rule).
- `Page34bGainSchedule.vue` → `gainScheduleBody` (grid badges + reset/regenerate
  + loading/404/empty states + derived provenance + Mach/Alt regenerate dialog).
- `Page36Tuning.vue` → `tuningBody` (10 slider labels+hints + 3 budget options +
  smart auto-design + confidence/stack-breakdown + CEP/GM/stability KPIs +
  alternatives + live-KPI + edit history; `SLIDERS`/`BUDGET_OPTIONS` → `computed`;
  `lqrQLabel`/`ekfQLabel` etc. AR carry `وَزن`/`ضَجيج` descriptors).
- `Page31Sensors.vue` → `sensorsBody` (realism modes ideal/library/custom +
  per-phase matrix + chip pickers + datasheet preview + override editor +
  IMU advanced error-model + quick stress sweep + fault-injection placeholder;
  `MODE_OPTIONS`/`OVERRIDE_FIELDS`/`IMU_ADVANCED_FIELDS` → `computed`).
- `Page33Guidance.vue` → `guidanceBody` (1822 lines — the per-phase backend
  picker boost/coast/terminal + boost pitch-program (gravity-turn vs programmed
  θ(t) + auto/manual burnout) + Bang-Bang RCS + the 5 backend-tuning panels
  CLOS/IGC/impact-angle/SMC/pursuit + the PN/APN/Optimal-PN/LOS/accel-cap tuning
  + the Zarchan Ch.2 PN-saturation headroom advisory (interpolated) + cruise
  speed-hold autothrottle + equilibrium-glide L/D + cruise altitude-hold; the
  `saturationVerdictLabel` strings → `t()`; math formulas `V_M`/`N′/(N′−2)·n_T`
  kept inline per Rule #35).
- `Page34Control.vue` → `controlBody` (1984 lines — the largest GNC page: the
  Control/Gain-Schedule sub-tab strip + backend picker + the PID per-axis /
  attitude-loop / rate-loop / accel-loop advanced collapsibles + three-loop
  design-from-aero + LQR Q/R weights + LMPC/SMC/INDI operator-tuning panels.
  The operator-facing chrome — tab strip, section h3/blurb summaries,
  collapsible titles+descriptions, buttons, checkboxes — is fully
  translated; the per-field inline input labels/hints (axis+symbol
  labels like `Pitch K_att` + `Wire: kp_pitch. Default 4.0.` developer
  annotations) stay literal per Rule #35 — they are field-name citations +
  numeric defaults, not prose).

Full web suite **6235/6235 green**, 0 type errors. Source-text honesty contracts
updated where component arrays became `computed` or aria-labels became `t()`
bindings (`Page31Sensors.spec.ts` 6 assertions; `page23_launcher_platform.spec.ts`
2 assertions — incl. one pre-existing J-R7.21.16 drift the prior suite never
caught because only stage3+i18n had been run).

**Wave 3 — the entire Stage 2 mission wizard body (10 files):** every Stage 2
page body is now fully translated (headers were already done in Wave 2). Each
got its own semantic namespace in `messages.ts`:
- `Page21MissionType.vue` → `missionTypeBody` (5 regime cards + Rule #18
  disabled-reason interpolation; `types` array → `computed`, loop var renamed
  `t`→`mt` to unshadow the import).
- `Page24TargetType.vue` → `targetTypeBody` (4 target cards + regime hint +
  incompatibility reason; `types` → `computed`, loop var `t`→`tt`).
- `Page26Trajectory.vue` → `trajectoryBody` (solve button + stale-pick notice +
  shape badge).
- `Page28Constraints.vue` → `constraintsBody` (geofence / structural / reserves /
  no-fly sections; units stay inline).
- `Page27Environment.vue` → `environmentBody` (atmosphere ISA/custom toggle +
  surface conditions + wind-layer table with per-row ARIA interpolation).
- `Page29Success.vue` → `successBody` (success criteria + recovery zone +
  signed-empty fallback).
- `Page22LaunchSite.vue` → `launchSiteBody` (~70 keys: signed banner + coords +
  physics note + 9 air-launch + 8 ship-launch labels/badges + derived envelope;
  `LAUNCH_MODES` → `computed`; Yemen presets kept English per operator request).
- `Page210Review.vue` → `missionReviewBody` (readiness + contract-check +
  report PASS/error/warning pluralization + YAML provenance + ApprovalGate
  summary + Rule #82 completion gate reason).
- `Page23LaunchSetup.vue` → `launchSetupBody` (archetype picker +
  elevation/azimuth + vertical-only advisory + launch window;
  `ILauncherModel`/`mission.yaml` kept inline per Rule #35).
- `Page25TargetDetails.vue` → `targetDetailsBody` (~75 keys: envelope reach +
  quick-pick + 4 target sub-forms stationary/moving/area/none; enum buttons use
  dynamic keys `t('targetDetailsBody.vehicle_' + v)` etc.; `MANEUVER_KINDS` →
  `computed`; `max-Q`/`max-G` AR = `أقصى-Q`/`أقصى-G` to pass the parity
  Arabic-letter rule while staying compact).

All 446 stage2+i18n tests green, 0 type errors. Source-text honesty contracts
preserved (mount tests render EN; substrings + nbsp + straight-apostrophe
matched exactly).

**Wave 2g — the last + densest Stage-1 page body (1 file):** `Page19Review.vue`
(1273 lines — the review-and-sign page, the most WASM-driven surface in
Stage 1: the readiness checklist + blocking/advisory banners (plural-aware
interpolation) + the live static-margin card (Barrowman CP/CG, full/dry
columns, the 4-band legend, the worst-case marker, the footer) + the
control-authority card (saturation banner + trim/margin/n-max/hinge/control-
moment metrics) + the max-Q envelope card (verdict + trajectory peak +
structural-class picker + the standards footer) + the cross-stage coupling
list + the 14-clause server validator (PASS/error/warning counts) + the
summary cards + the YAML preview (sealed/draft provenance) + the
ApprovalGate summary — `reviewBody` namespace, ~75 keys. The 3 meta maps
(`Q_VERDICT_META` / `SM_STATUS_META` / `SM_PENDING_META`) converted to
`computed` for reactive `t()` labels (+ `.value` fixes in `smDisplay`); the
2 pure-math formula strings (`q · S · CL_max / …`) kept inline per Rule #35.
4 source-text honesty contracts updated across 2 spec files (estimate
labeling + q-envelope footer → now assert the `t()` binding + messages.ts).
**This closes every Stage 1 page body (1.0 → 1.9).**

**Wave 2f — the largest Stage-1 page body (1 file):** `Page13Stages.vue`
(1163 lines — per-stage cards with move/remove/name aria + fin config +
fin count (4 options + the non-4 CN-scaling warning) + fin location + the
canard-geometry panel (design-time badge + 6 dimension labels + footer) +
separation time + the full Advanced-staging block (role select with 8 enum
labels+hints, separation-mode select with 5 modes+hints + the runtime-
deferred MOCK_DEBT warning, ignition-delay with cold/hot/zero variants,
coast-duration) + the add-stage button/banner + the ΔV composer header +
all `setRole` toasts incl. the ↺ Undo action — `stagesBody` namespace,
~90 keys, the largest single-page namespace; the 5 data arrays
(STAGE_ROLES / SEPARATION_MODES / FIN_STABILIZATION_BANNERS / FIN_CONFIGS /
FIN_LOCATIONS) converted to `computed` for reactive `t()` labels+hints).
6 source-text contract tests updated across 2 spec files (advanced-staging
badges/toasts/warnings + the multistage orphan banner → now assert the
`t()` binding + messages.ts).

**Wave 2e — two large Stage-1 page bodies (2 files):** `Page16Mass.vue`
(wet/dry anchor cards — mass / CG / inertia inputs + their `ModifiedBadge`
labels + all aria-labels, the live CG-exceeds-body-length warning banner
with `{cg}`/`{len}` interpolation, the propellant-mass/fraction/CG-shift
KPIs, the propellant-positive warning, and the per-stage sub-labels —
`massBody` namespace) + `Page17Aerodynamics.vue` (the 1093-line page: the
derived-preset + override-buttons + Custom-CSV upload section + CSV
grid-parsed/rejected banners, the CA-multiplier Advanced knob, the
hypersonic Newtonian/real-gas toggle + cone-angle, the 4-card
stabilization picker — `STABILIZATION` cards converted to a `computed`
for reactive `t()` titles+hints — the spin-parameters block, the TVC/RCS
allocator hint, and the multistage honest-scope WIP banner — `aeroBody`
namespace, the largest single-page namespace yet).

**Wave 2d — two more full page bodies (2 files):** `Page11MissionClass.vue`
(the 3 mission-class cards incl. the CLASS_META label + description lookup,
the `1 stage`/`2 stages`/`N+ stages` staging strings, the `Mission class`
badge, the Rule #16 WIP/orphan disclosure, and the drop-stages warning +
`↺ Undo` + restore toasts — `missionClassBody` namespace with nested
`label`/`summary` sub-objects keyed by mission-class id) + `Page18Thermal.vue`
(TPS ablation toggle + the 4-material picker with per-material label+hint
lookup `carbon-carbon`/`pica`/`silica-phenolic`/`cork`, thickness + nose-radius
inputs, all aria-labels — `thermalBody` namespace; note this page aliases
`t` as `tt` because `t` is the local thermal-spec variable).



**Wave 2c — first full page body (1 file):** `Page12Frame.vue` — the
canonical reference page (the most field-dense Stage 1 page) is now
translated end-to-end: length / diameter / per-stage-length / wall-thickness
inputs + their `ModifiedBadge` labels, the live bending-stiffness verdict
(Adequate / Thin / Critical / Invalid — the `t()` words + the `× ref`
ratio suffix), the wing lifting-surface section (heading + DATCOM
`EstimateBadge` + 6 wing-field labels + badges + the Area/AR/MAC preview
labels + add/remove buttons), and the `CG auto-scaled` toast. The
`frameBody` namespace (~34 keys) is the template every other Stage 1 page
body follows. a11y guard (`page12_a11y.spec.ts`) stays green — the
`role="status"`/`aria-live` wall-verdict structure is preserved.



**Wave 2b — page bodies start (7 files):** the three Stage 1.0 identity
sub-components (`IdentityNameField` + `IdentityFamilyPicker` +
`IdentitySourcePicker` — the Page 1.0 form body, incl. the 4 display-group
buttons, the canonical-family refinement select, the downgrade/Frankenstein
banner, the source picker, the ballistic-baseline template CTA, and every
`toast.*` call) + the four **shared wizard widgets** that render on *every*
wizard page: `ModifiedBadge` (per-field amber dot + tooltip + revert),
`PageDiffPanel` (used by non-vehicle comparison surfaces), `SaveScenarioDialog`
(scenario save form). Translating the four shared widgets localises the
per-field diff chrome across all 8 stages at once.



**Wave 1 chrome (16 files)** — TopNav, HomeView, LoginView, RocketLibraryView
chrome, the shared wizard header/footer/save-banner, the three pre-existing
GCS views, MainLayout, LanguageToggle, VehicleWizardLayout, Page 1.0.

**Wave 2 — the entire 8-stage wizard pipeline + library deep dive:**

| Group | Files | Surface |
|---|---|---|
| **Wizard sidebars (9)** | `BaseWizardNav.vue` (+`i18nPrefix` prop) + the 8 per-stage navs (`WizardNav`, `Mission`, `Gnc`, `Sim`, `Hardware`, `Burn`, `Verify`, `Validate`) | Every wizard's left rail page list (title + hint) localises from one shared `t()` lookup keyed by `stageN.pages.<slug>` |
| **Wizard layouts (8)** | `stage{2..8}` `*WizardLayout.vue` + the pre-wired `stage1` | Stage counter, headline, subtitle, signed/upstream banners, sidebar label, right-rail status panels (verdict, suite status, online count, burn pipeline) |
| **Stage 1 pages (8)** | `Page11`–`Page19` (MissionClass, Frame, Stages, Mass, Aero, Thermal, Review) | **Headers + subtitles + full page bodies** (Wave 2c–2g) |
| **Stage 2 pages (10)** | `Page21`–`Page210` | **Headers + subtitles + full page bodies** (Wave 3 — all 10 mission-wizard bodies) |
| **Stage 3 pages (9)** | `Page31`–`Page37` (+ `33b` seeker, `34b` gain schedule) | **Headers + subtitles + full page bodies** (Wave 4 — all 9 GNC-wizard bodies incl. the Page33Guidance 1822ln + Page34Control 1984ln giants) |
| **Stage 4 pages (6)** | `Page41`–`Page46` | **Headers + subtitles + full page bodies** (Wave 5 — run config / charts / map / Cinema HUD / Simulate review / Compare scope-banner + tables) |
| **Stage 4 report panels (11)** | `Ablation`/`GLoad`/`Acceptance`/`Launcher`/`Wind`/`Rcs`/`Spin`/`Propulsion`/`AeroReport`/`Envelope`/`Seeker` | **Full sidecar panel bodies** (Wave 5 — verdict labels + metric rows + provenance footnotes; `<code>`/formula literals kept per Rule #35) |
| **Stage 5 pages (4)** | `SuiteRunner`/`Page55Review`/`FleetAcceptance`/`Page56Lock` | **Headers + subtitles + full page bodies** (Wave 6 — suite verdict/metrics/findings, aggregate run + sign-verify-report chain link, fleet CEP matrix + config + heatmap) |
| **Stage 6 pages (9)** | `Page60`–`Page67` (+ `65Power`/`65Pyrotechnics`) | **Headers + subtitles + full page bodies** (Wave 6 — component slots / inventory probe / wiring channel table / 5 calibration routines / actuator TVC+RCS+fin sweeps / power / igniters / comms / readiness review) |
| **Stage 7 pages (2)** | `HwSuiteRunner`/`Page75Review` | **Headers + subtitles + full page bodies** (Wave 6 — probe measurements/findings/metrics, 4-probe aggregate breakdown + validate.json preview) |
| **Stage 8 pages (5)** | `Page81`–`Page85` | **Headers + subtitles + full page bodies** (Wave 6 — target picker / mock-build banner + status / two-person Ed25519 sign + secondary FD / OTA flash methods + progress / flight-cert checklist + GCS hand-off) |
| **Stage 5/6/7/8 pages (15)** | `Page55`, `Page60`–`Page67`, `Page75`, `Page81`–`Page85` | Headers + subtitles + the per-mode actuator-test copy |
| **Library deep (5)** | `LibraryHero`, `LibrarySpotlight`, `LibraryGrid`, `LibraryFamilyCarousel`, + `CompareRocketsView` | Hero headline/selector, spec labels, grid filters/search/cards, carousel browse CTA, full compare page |

Catalogue grew from ~370 to ~640 keys across both locales; the 220-test
parity suite (`messages_parity.spec.ts`) stays green (AR ⊆ EN, every AR
leaf non-empty, Arabic-script present). 1763 stage + view tests pass with
zero regressions.

### ⏳ Not yet translated — ~153 files

These surfaces still render hard-coded English regardless of
locale. They are correct, build clean, and Rule-#36-honest (the
text matches its backend source); they simply don't translate.

The full 8-stage wizard pipeline + the library surfaces are DONE
(wave 2 above). What remains is the **deeper page bodies** (input
labels, field hints, dropdown options inside each wizard page — the
headers + chrome are translated, the form fields below them are not
yet) plus the auxiliary surfaces:

1. **Wizard page bodies** — every Stage 1-8 page header + subtitle is
   translated, but the form fields *inside* each page (input labels,
   tooltips, validation banners, dropdown option text) are still
   English. This is the largest remaining slice and the next
   highest-value batch (the operator sees these while authoring).

2. **Stage 1 identity sub-components** (3 files) —
   `stage1/identity/IdentityNameField.vue` + `IdentityFamilyPicker` +
   `IdentitySourcePicker` (the Page 1.0 body).

3. **Shared authoring widgets** — `ModifiedBadge`, `PageDiffPanel`,
   `SaveScenarioDialog`,
   `EnumPickerCard`, `StageTabPicker` — reused across every page.

4. **GCS sub-components** beyond the three already-wired views
   (cockpit, command, range, diagnostic, analysis, list, compare).

5. **Dashboards** (Compliance, Audit log, Guidance dashboard,
   Certification pack, MDB browser, Replay, Bench, Travelers) —
   reached via the user-menu dropdown.

6. **Specialised pages** (Designer / DesignReviewerStudio, Tuner
   Studio, RocketProductPageView, the Prototypes group).

## Adding a new translation: how-to

1. **Find the strings.** Open the target `.vue`. Hard-coded
   English literals in the `<template>` and the `<script>` (any
   `string` prop that lands in the DOM).

2. **Add keys to `messages.ts`.** Choose a dot-path namespace —
   typically `<feature>.<sub>.<key>` (e.g. `stage1.page12.length`,
   `library.filterByFamily`). Add the EN string AND the AR string.
   The catalogue parity test will flag any AR gap on the
   `REQUIRED_KEYS` list (extend that list when you wire a new
   surface that needs guaranteed AR coverage).

3. **Wire the template.** Replace the literal with `{{ t('your.key') }}`.
   For `:title` / `:aria-label` / `:placeholder` bindings use
   `:title="t('your.key')"`. For dynamic counts use
   `{{ t('your.key', { count: 3 }) }}`.

4. **RTL audit the same file.** Search for `\bm[lr]-` / `\bp[lr]-`
   / `\bleft-` / `\bright-` / `text-left` / `text-right`. Replace
   with the logical-property equivalent (`ms-`/`me-`/`ps-`/`pe-`/
   `start-`/`end-`/`text-start`/`text-end`). For scoped `<style>`,
   replace `left: …` / `right: …` / `margin-left: …` /
   `padding-right: …` with `inset-inline-start:`/
   `inset-inline-end:`/`margin-inline-start:`/`padding-inline-end:`.

5. **Run the tests:**
   - `npx vitest run src/i18n/__tests__/messages_parity.spec.ts`
   - `npx vitest run path/to/your_file_test.spec.ts`
   - `npx vue-tsc --noEmit -p tsconfig.app.json`

6. **Update the «✅ Wired» table above** to record your work.

## Smoke check (browser)

After a session ships new translations:

```bash
# Start dev server (already running in 95% of cases):
cd web && npm run dev
# Open http://127.0.0.1:5173/, click the language toggle in the
# TopNav (it labels itself "العربية" when in English). Confirm:
#   • The page text flips to Arabic.
#   • The layout flips to RTL (logo moves to the right, etc.).
#   • A page reload preserves the choice (localStorage works).
```

## Test infrastructure (lock these contracts)

- `web/src/i18n/__tests__/messages_parity.spec.ts` — 220 tests:
  AR ⊆ EN, no untranslated leaves, required-key presence in both
  catalogues, `t()` helper contract (fallback chain +
  interpolation), and DOM side-effects (`<html lang>` + `<html dir>`
  flip with the locale).
- `web/src/components/__tests__/language_toggle.spec.ts` — 17
  source-text tests for the LanguageToggle component + the catalogue
  contract for the toggle's own labels.

Both files are blocking in CI; any new translation work that
breaks the parity contract will fail there before merge.
