> Rule #85 — Visual-Physics Identity Coupling (UI Mesh ↔ In-Browser Sim Vehicle Identity)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #85 — Visual-Physics Identity Coupling (UI Mesh ↔ In-Browser Sim Vehicle Identity)

> أُسِّسَت **2026-06-05** بَعد الـ user طَلَبَ «فَحص أَعمَق» لِـ Cinema Live mode (F-EXPERT-1 catastrophic). الـ scenario المُكتَشَف: `Page44Cinema.vue` يَبني الـ 3D mesh مِن `vehicleDraftToSpec(useVehicleStore.draft)` (مَثَلاً AIM-9 Lite، 12.5 kg)، لَكِنّ `useSimLoop({ config: ... })` يُمَرَّر بِلا spec فَيَستَدعي `core.createDefaultSimulator(config)` الَّذي يُنشِئ `default_sim_factory.hpp` rocket (80 kg dry + 50 kg propellant). النَتيجَة: **الـ operator يَرى mesh الـ AIM-9 يَطير بِفيزياء default-factory** — visual identity ✅ + physics identity ❌ — لَكِنّ الـ joint output (الـ pair) يَكذِب.
>
> الـ rules الـ 84 السابِقَة كُلُّها تَفحَص identity لِـ **مَصدَر واحِد**:
>
> - **Rule #36** (Output Provenance): الـ visual mesh مَربوط بِـ `vehicle.draft` ✅، الـ physics snapshot مَربوط بِـ `live.snapshot` ✅. كِلاهُما لَه backend حَقيقيّ — لا fabrication.
> - **Rule #51** (KPI Truth Source): الـ KPIs مِن `flightStats` (frontend-derived مِن WASM snapshots بِـ 100Hz) ✅. الـ WASM = full-rate truth.
> - **Rule #73** (Run-Result Identity): scope = POST `/api/runs` snapshot، لا WASM in-browser ✅.
> - **Rule #80** (Run-Source Vehicle Provenance): scope = POST `/api/runs` `vehicle_id` field، لا WASM in-browser ✅.
> - **Rule #84** (Endpoint Dispatch Consistency): scope = pre-flight ↔ runtime endpoint agreement، لا cross-source identity ضِمن صَفحَة واحِدَة ✅.
>
> **لا rule واحِدَة تَفحَص أنّ الـ visual source + الـ physics source يُمَثِّلان نَفس الـ vehicle identity** — الـ pair identity = blind spot كامِل. هذا الـ pattern سَيَتَكَرَّر في كُلّ صَفحَة تُمَزِج 3D mesh authoring مَع in-browser physics simulation (Page 4.4 Cinema هي الـ founding instance، لَكِنّ Page 1.9 Review، Page 4.3 Map، Page 4.4 Cinema، Hardware Twin View — كُلُّها مُرَشَّحَة).

#### القاعِدَة في سَطر واحِد

> **«أَيّ UI surface في DAL ≥ B يَعرِض 3D vehicle mesh + يُشَغِّل physics simulation simultaneously (WASM in-browser عَبر `useSimLoop`، Web Worker، embedded sim، أَيّ in-process simulator) يَجِب أن يُؤَكِّد كِلا المَصدَرَيْن يَستَخدِمان نَفس الـ vehicle identity. الـ coupling يَتِمّ بِأَحَد 3 آليّات: (أ) `useSimLoop({ spec, ... })` يَأخُذ الـ vehicle spec في الـ constructor + `restart()` يَتَجاوَب مَع spec changes (preferred — single source of truth)، أَو (ب) `watch(vehicleStore.draft, (spec) => live.restart({ spec }))` reactive sync بَين الـ store وَ الـ sim loop، أَو (ج) visible advisory `<VisualPhysicsDecouplingBanner>` يُحَذِّر المُشَغِّل صَراحَةً («Live mode يَستَخدِم default factory rocket — لِمُعايَنَة تَصميمك استَخدِم Replay مَع Page 4.1 Run») عِندَ pre-existing physics-only sims. الـ pair بِلا أَيّ آليَّة + بِلا entry في `VISUAL_PHYSICS_BINDINGS.yaml` = blocker. كُلّ entry بِـ `status: decoupled` يَحمِل `tracker` (MOCK_DEBT id) + `remove_by_session: J-RX.Y.Z` صَريح.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Vue/TS file جَديد يَستَورِد `useSimLoop` (أَو equivalent in-browser physics simulator) **وَ** `buildRocket`/`vehicleDraftToSpec`/`fetchRocketSpec` (أَو equivalent 3D mesh builder) | entry إلزاميّ في `docs/system/VISUAL_PHYSICS_BINDINGS.yaml` مَع: `surface` (file::view/component path)، `mesh_source` (الـ expression الَّذي يَبني الـ mesh)، `physics_source` (الـ expression الَّذي يُحَرِّك الـ sim)، `status: coupled \| decoupled \| advisory_only`، `coupling_mechanism: spec_in_constructor \| reactive_restart_watcher \| advisory_banner \| null`، `founding_session` |
| `status: coupled` | يَتَطَلَّب grep proof لِأَحَد الـ 2 patterns: (أ) `useSimLoop({.*spec.*})` أَو `live.restart({ spec, ... })`، أَو (ب) `watch(() => vehicle\\\\.draft, ... live\\\\.restart\\\\(.*spec.*\\\\))` reactive watcher |
| `status: advisory_only` | يَتَطَلَّب visible `<VisualPhysicsDecouplingBanner>` (أَو equivalent labeled component يَحمِل `data-rule-85-banner` attribute) mounted **قَبل** الـ HUD/KPI section — الـ مُشَغِّل يَرى الـ warning قَبل النَتائِج |
| `status: decoupled` | يَتَطَلَّب `tracker` (MOCK_DEBT id) + `remove_by_session` صَريح (Rule #11 closure discipline) + الـ Rule #60 deadline registry يَتَلَقّى entry مُقابِل |
| ادّعاء «session complete» تَلمِس in-browser physics + mesh authoring في نَفس الصَفحَة | الـ closure note يُؤَكِّد: «Rule #85: visual-physics identity coupled via [mechanism] + entry في VISUAL_PHYSICS_BINDINGS.yaml + mount test يُؤَكِّد الـ spec يَصِل الـ sim loop» |

#### الـ 4 أَنماط مَحظورَة

```typescript
// ❌ النَمَط 1: الـ founding instance — mesh from user spec + sim from factory default
// Page44Cinema.vue (pre-J-CINEMA.RULE85.1):
import { useSimLoop } from '@/lib/wasm/useSimLoop'
import { vehicleDraftToSpec } from '@/composers/draftToSpec'
import { buildRocket } from '@/composers/buildRocket'

const vehicle = useVehicleStore()

// (a) Mesh from user's draft (AIM-9 Lite, 12.5 kg, etc.)
let spec = vehicleDraftToSpec(vehicle.draft)
built = buildRocket(spec, defaultRocketMaterials())

// (b) Sim from default factory (80 kg dry, 50 kg propellant, ALWAYS)
const live = useSimLoop({
 config: { dt: 0.01, duration: 9999, historyMinDt: 0.01 },
 // ← NO spec passed; useSimLoop calls core.createDefaultSimulator()
})

// النَتيجَة: الـ mesh لِـ AIM-9، الـ physics لِـ default factory. الـ operator
// يَرى AIM-9 يَطير بِـ apogee 12km — في الواقِع apogee لِـ 80kg rocket.

// ❌ النَمَط 2: silent split بِدون entry في الـ registry
// (نَفس الـ Page44Cinema، لَكِنّ الـ codebase يَحوي 5 صَفحات مُشابِهَة بِلا
// VISUAL_PHYSICS_BINDINGS.yaml entries — كُلُّها decoupled بِصَمت)

// ❌ النَمَط 3: advisory_only بِدون visible banner
// لَو الـ entry يَقول `status: advisory_only` لَكِنّ الـ Vue template
// لا يَحوي `<VisualPhysicsDecouplingBanner />`، الـ مُشَغِّل لا يَرى warning.

// ❌ النَمَط 4: decoupled entry بِدون tracker
- surface: stage4/Page44Cinema
 status: decoupled
 mesh_source: 'vehicleDraftToSpec(useVehicleStore.draft)'
 physics_source: 'useSimLoop default factory'
 # ← لا tracker، لا remove_by_session — silent debt
```

#### الـ 4 أَنماط مَسموحَة

```typescript
// ✅ النَمَط 1: coupled via spec في constructor (preferred — future API)
// Requires extending useSimLoop to accept spec:
//   export interface UseSimLoopOptions { spec?: DesignSpec; ... }
//   function rebuildSim(): void {
//     const fresh = opts.spec
//       ? core.createSimulatorFromSpec(opts.spec, config) // NEW
//       : core.createDefaultSimulator(config) // legacy
//     ...
//   }
const live = useSimLoop({
 spec: vehicleDraftToSpec(vehicle.draft), // ← single source of truth
 config: { dt: 0.01, duration: 9999, historyMinDt: 0.01 },
})

// ✅ النَمَط 2: reactive restart watcher (works with current useSimLoop API)
const live = useSimLoop({ config: { ... } })
watch(
 () => vehicleDraftToSpec(vehicle.draft),
 (spec) => {
 if (spec) live.restart({ spec }) // ← propagate spec changes to sim
 },
 { immediate: true },
)

// ✅ النَمَط 3: advisory banner (acceptable when spec wiring is deferred)
<template>
 <!-- visible BEFORE any HUD/KPI section -->
 <VisualPhysicsDecouplingBanner
 v-if="cinemaMode === 'live'"
 :mesh-source="`Your design: ${vehicle.draft.meta?.displayName}`"
 :physics-source="'Default factory rocket (80 kg dry, 50 kg propellant)'"
 :remediation="'For your design physics, use Replay mode + Page 4.1 Run'"
 data-rule-85-banner
 />
 <SimHud :snapshot="hudSnapshot" :mode="cinemaMode" />
 <!-- ... 3D canvas ... -->
</template>

// ✅ النَمَط 4: documented decoupling مَع tracker + sunset
// docs/system/VISUAL_PHYSICS_BINDINGS.yaml
- surface: stage4/Page44Cinema
 mesh_source: 'vehicleDraftToSpec(useVehicleStore.draft)'
 physics_source: 'useSimLoop default factory (createDefaultSimulator)'
 status: decoupled
 coupling_mechanism: null
 founding_session: J-CINEMA.RULE85.1
 founding_fault: F-EXPERT-1
 tracker: 'MOCK_DEBT::cinema-live-default-factory-physics'
 remove_by_session: J-CINEMA.RULE85.2 # wires spec-to-simloop via watcher
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Page44Cinema mesh = AIM-9، sim = default factory (silent) | إِمّا coupled (spec watcher) أَو advisory banner أَو decoupled+tracked | F-EXPERT-1 catastrophic — operator screenshot يَكذِب لِلـ certification reviewer |
| `useSimLoop({ config })` بِدون spec في صَفحَة تَستَورِد `buildRocket` | يَستَورِد spec OR mounts banner OR registers as decoupled | spec implicit = factory default، الـ mesh explicit = user design ⇒ identity mismatch |
| `VISUAL_PHYSICS_BINDINGS.yaml` entry بِـ `status: coupled` لَكِنّ الـ grep لا يُؤَكِّد آليَّة | إِمّا fix الـ wire أَو change status إلى decoupled مَع tracker | claim بِلا proof = false-positive Rule #85 ✅ |
| `status: advisory_only` بِدون `<VisualPhysicsDecouplingBanner>` mounted | إِمّا mount الـ banner أَو change status | الـ مُشَغِّل لا يَرى warning ⇒ effectively decoupled |
| `status: decoupled` بِدون `tracker` + `remove_by_session` | populate الـ tracker + الـ session ID (Rule #11) | silent debt — الـ deferred يُنسى بَعد أَشهُر |
| `handleCrashSave` يَكتُب `verdict.kpis` مِن frontend-derived `flightStats` بِينَما الـ visual-physics decoupled | الـ KPIs يَتَطَلَّبان identity coupling أَوَّلاً + الـ banner يُحَذِّر | F-EXPERT-5 cross-contamination — الـ Ed25519 signed verdict.kpis تَحمِل default-factory KPIs مَع AIM-9 label |
| Test mount يُؤَكِّد الـ live tick يَعمَل لَكِنّ لا يُؤَكِّد الـ spec يَصِل | إضافَة assertion: `expect(core.createSimulatorFromSpec).toHaveBeenCalledWith(userSpec, ...)` | الـ Rule #59 essential — الـ gate بِلا test = orphan |

#### Pattern Reference

- **Anti-pattern الحَيّ (الَّذي أَسَّسَ القاعِدَة)**: `@/home/yoga/FULL/m13/web/src/views/stage4/Page44Cinema.vue:155-157` (`useSimLoop({ config: { dt, duration, historyMinDt } })` بِلا spec) + `:300, :314` (`vehicleDraftToSpec(vehicle.draft)` ثُمّ `buildRocket(spec, ...)`) + `@/home/yoga/FULL/m13/web/src/lib/wasm/useSimLoop.ts:206` (`core.createDefaultSimulator(config)` factory-only، لا `createSimulatorFromSpec` API).
- **Pattern reference لِلتَقليد (مُسَتَقبَليّ)**: J-CINEMA.RULE85.2 يَنبَغي يُضيف `createSimulatorFromSpec(spec, config)` إلى `JihadCoreModule` + يُوَسِّع `UseSimLoopOptions::spec?: DesignSpec` + يَستَورِد الـ Cinema الـ spec عَبر النَمَط 1 أَعلاه.
- **Pattern reference قائِم (Replay path — لا تَنطَبِق Rule #85 عَلَيه)**: `Page44Cinema.vue::cinemaMode === 'replay'` يَستَهلِك `sim.telemetry` (مُنتَج مِن POST `/api/runs` الَّذي يَستَخدِم الـ user's vehicle) — كِلا الـ mesh + الـ physics مِن نَفس الـ vehicle ✅. الـ founding cascade تَحرُسها Rule #73 + Rule #80.
- **الـ founding registry (مُجَدوَل J-CINEMA.RULE85.1)**: `docs/system/VISUAL_PHYSICS_BINDINGS.yaml` بِـ schema versioned + taxonomy block (Rule #62) + 1 founding entry (Page 4.4 Cinema = `decoupled` مَع `tracker: MOCK_DEBT::cinema-live-default-factory-physics`).
- **CI gate (مُجَدوَل)**: `tools/check_visual_physics_identity.py` — AST/grep على كُلّ Vue/TS file يَستَورِد `useSimLoop` (أَو equivalent) + يَستَورِد `buildRocket`/`vehicleDraftToSpec`/`fetchRocketSpec`. لِكُلّ match: يَتَطَلَّب entry في `VISUAL_PHYSICS_BINDINGS.yaml` + verification لِلـ آليَّة المُعلَنَة.
- **Component reference (مُجَدوَل)**: `web/src/components/verify/VisualPhysicsDecouplingBanner.vue` — labeled component مَع `data-rule-85-banner` + 4 props (mesh_source + physics_source + remediation + active when condition) + amber background (matches Rule #34 estimate badge convention).

#### Scope

تَنطَبِق على:
- **`web/src/views/`** + **`web/src/components/`** — أَيّ Vue file يَستَورِد كِلا الـ in-browser physics simulator (`useSimLoop`، أَو `Worker(...)` لِـ Web Worker sim) + 3D vehicle mesh builder (`buildRocket`، `vehicleDraftToSpec`، `fetchRocketSpec`)
- Cinema (Page 4.4) — الـ founding instance
- مُحتَمَل: Page 1.9 Review لَو يُضيف live physics preview، Page 4.3 Map (لَو live mode يَستَخدِم WASM)، Hardware Twin View (لَو يَحوي in-browser physics)
- أَيّ صَفحَة مُسَتَقبَليّة تَدمِج `useSimLoop` (أَو descendant API) مَع `buildRocket` (أَو descendant mesh API)

لا تَنطَبِق على:
- **Replay-only surfaces** — الصَفحَة تَستَهلِك `sim.telemetry` (REST run result) فَقَط بِدون live in-browser physics. الـ Rule #73 + Rule #80 يُغَطّيان الـ identity هُناك.
- **Mesh-only surfaces** — Page 1.0-1.9 (vehicle wizard) تَعرِض 3D mesh بِدون physics. لا physics source = لا identity decoupling.
- **Physics-only surfaces** — Page 4.2 Charts (HUD KPIs بِلا 3D scene). لا visual identity = لا decoupling.
- **CinemaPane.vue في GCS path** — يَستَهلِك `useFlightStore.detail?.lastTelemetry` (WebSocket من real mission). الـ 3D mesh + الـ telemetry مِن نَفس الـ flight identity — coupled بِالتَصميم.
- DAL D pure UI (theming، sidebar، dashboard rendering)
- Generated code + test fixtures

#### Enforcement (مُجَدوَل J-CINEMA.RULE85.1 .. J-CINEMA.RULE85.3)

- **J-CINEMA.RULE85.1** (founding، هذا الـ session ✅): Rule #85 founded في AGENTS.md + F85 fault class + checklist question #77 + 1 founding entry في `VISUAL_PHYSICS_BINDINGS.yaml::Page44Cinema` (status: decoupled، tracker: `MOCK_DEBT::cinema-live-default-factory-physics`، remove_by_session: J-CINEMA.RULE85.2) + MOCK_DEBT entry جَديد.
- **J-CINEMA.RULE85.2** (~5h): إِمّا (أ) wire `createSimulatorFromSpec(spec)` في `JihadCoreModule` + `UseSimLoopOptions::spec` + `useSimLoop` constructor يَستَخدِمه + Page 4.4 Cinema يُمَرِّر spec — الـ النَمَط 1 الـ structural fix، أَو (ب) reactive watcher `watch(vehicle.draft → live.restart({ spec }))` — الـ النَمَط 2 الـ less-invasive fix بِلا تَوسيع الـ WASM bindings، أَو (ج) `<VisualPhysicsDecouplingBanner>` Vue component + mounted في Page 4.4 Cinema قَبل الـ SimHud — الـ النَمَط 3 الـ minimum-viable advisory fix.
- **J-CINEMA.RULE85.3** (~4h): `tools/check_visual_physics_identity.py` CI gate (AST extraction + registry validation + grep-for-coupling-mechanism + per-status verification) + 7+ unit tests (Rule #59 compliance: negative × 3 + positive × 3 + live-repo smoke × 1) + wired blocking في `.github/workflows/test.yml` بَعد J-CINEMA.RULE85.2 يُغلِق الـ founding decoupled entry.
- **J-CINEMA.RULE85.WIDER-SWEEP** (~6h): grep لِكُلّ Vue/TS file يَستَورِد كِلا `useSimLoop` + `buildRocket`/`vehicleDraftToSpec` + populate `VISUAL_PHYSICS_BINDINGS.yaml` بِكُلّ الـ instances الإضافيَّة (Page 1.9 Review، Page 4.3 Map، Hardware Twin View، أَيّ candidate آخَر).

#### 2026-07-31 strengthening — exact visual-clamp ratchet

- `tools/check_visual_clamp_ratchet.py --check --base-ref
  "$RULE_ENFORCEMENT_BASE_REF"` حاجب في GitHub CI إلى جانب envelope
  coverage.
- parser يعبر line breaks ويثبت هوية operand (`cfg/spec field`) مع occurrence
  ordinal؛ كشف 27 موقعاً حيّاً بدل 21 التي كان v1 line-local يراها.
- `VISUAL_CLAMP_BASELINE.yaml` schema v2 بلا slack: الإضافة أو استبدال clamp
  قديم بجديد مع ثبات العدد محجوبان. التخفيض يتطلب إزالة الهوية وhistory
  event واحد append-only.
- مقارنة قاعدة الحدث الموثوقة تمنع baseline bump/history rewrite عبر أي
  commit في الـPR أو الـpush.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #85 |
|---|---|
| **#36** Output Provenance | #36 يَفحَص الـ value مَربوط بِـ backend (لا fabrication). #85 يَفحَص أنّ الـ visual source + الـ physics source يُمَثِّلان نَفس الـ entity — حَتّى لَو كِلاهُما real backend. الـ pair identity ≠ individual identity |
| **#51** KPI Truth Source | الـ KPIs مِن WASM (full-rate) ✅ لِـ Rule #51، لَكِنّ الـ wrong vehicle ⇒ Rule #85 violation. الـ pair: «KPI source صَحيح + KPI vehicle خاطِئ» |
| **#73** Run-Result Identity | #73 scope = POST `/api/runs` snapshot، #85 scope = in-browser physics simulator. كِلاهُما يَفحَصان «هَل الـ KPIs لِـ vehicle الَّذي اعتَقَدَه المُشَغِّل؟» — Rule #73 لِلـ REST، Rule #85 لِلـ WASM. الـ pair يُغَطّي 2 truth sources |
| **#80** Run-Source Vehicle Provenance | #80 scope = `RunRequest.vehicle_id` ↔ signed vehicle، #85 scope = in-browser sim ↔ 3D mesh. الـ converse-cascade pattern مُكَمَّل: #80 لِلـ POST /runs (server-side)، #85 لِلـ WASM (client-side). الاثنان مَعاً = identity-coupled عَبر كُلّ run-time path |
| **#38** Inspection Verdict | #85 instance ثاني لِـ «consistency ≠ completeness» — الـ visual consistent مَع draft ✅ + الـ physics consistent مَع factory ✅ + الـ pair incomplete representation ❌ |
| **#11** Session Closure | الـ `decoupled` entries تَتَطَلَّب `tracker` + `remove_by_session` — لا silent debt |
| **#59** Test-the-Tester | الـ gate لَه ≥ 5 unit tests + mount test contract لِلـ banner + integration test لِلـ spec-to-simloop wire |
| **#62** Registry Taxonomy | الـ `VISUAL_PHYSICS_BINDINGS.yaml` يَحوي `schema_version: 1` + `taxonomy: {status: [coupled, decoupled, advisory_only]}` block |
| **#34** Approximation Fidelity | الـ `<VisualPhysicsDecouplingBanner>` يَتبَع نَفس النَمَط الـ visual كَ `<EstimateBadge>` (amber background) — كِلاهُما يُحَذِّران أنّ المَعروض ≠ الحَقيقَة الكامِلَة |
| **#58** Rule-system Self-Audit | **Rule #85 هو founding instance حادي عَشَر لِـ Rule #58 في cascade «D2 + D4 + Cinema deep-inspection»** — الـ pattern: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #85 يَفتَرِض «الـ visual + الـ physics مَن source واحِد» — هذا الافتِراض نَفسه يَحتاج حِراسَة. الـ founding session أَكَّدَ الـ Rule #58 cadence (audit-driven rule discovery) فِعّال |

#### F85 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F85 | Visual-Physics identity decoupling (UI surface يَعرِض 3D vehicle mesh + يُشَغِّل in-browser physics simulation simultaneously لَكِنّ كُلّ مِنهما يَستَخدِم vehicle identity مُختَلِف — الـ mesh مِن `vehicleDraftToSpec(useVehicleStore.draft)` (AIM-9 Lite، Falcon 9، إلخ)، الـ physics مِن `useSimLoop` الَّذي يَستَدعي `createDefaultSimulator()` (80 kg default factory rocket)؛ الـ operator يَرى الـ AIM-9 mesh يَطير بِـ apogee 12 km + max-G 3.2 بَينَما في الواقِع الـ trajectory + الـ KPIs لِـ 80 kg default rocket (apogee الفِعليّ لِـ AIM-9 سَيَكون 5 km مَع max-G 8.5)؛ الـ certification reviewer يَرى screenshot يَفتَرِض الـ visuals + الـ physics لِنَفس الـ rocket — DO-178C §6.4.4.2 (test results traceable to inputs) مَكسور بِنيَوياً؛ الـ Rule #36 يَقول «أَخضَر» لِأنّ كِلا الـ مَصدَرَيْن real backend (الـ visual مِن user draft، الـ physics مِن WASM)؛ الـ Rule #51 يَقول «أَخضَر» لِأنّ الـ WASM = full-rate truth (100Hz)؛ الـ Rule #73 + Rule #80 لا تَنطَبِقان لِأنّ scope-هما POST /api/runs، لا WASM in-browser؛ الـ Rule #84 لا تَنطَبِق لِأنّ scope-ها endpoint pair، لا in-process source pair؛ كُلّ الـ 84 rule «خَضراء» — لَكِنّ الـ pair output كَذِب structural. الـ سيناريو الثانَوِيّ الأَخطَر (cross-contamination): `handleCrashSave` في Page 4.4 Cinema يَكتُب `verdict.kpis` مِن `flightStats` (الَّتي مَحسوبَة مِن default-factory snapshots) — الـ Ed25519-signed verdict تَحمِل default-factory KPIs مَع AIM-9 label؛ Page 4.5 Review + الـ sign-off + الـ audit log + الـ certification report — كُلُّها تَستَهلِك الـ corrupted verdict؛ founding instance F-EXPERT-1 2026-06-05 في Cinema Live mode، اكتُشِفَ عَبر expert-lens inspection بَعد الـ rule-compliance inspection السابِق ادَّعى «أَخضَر»؛ النَمَط سَيَتَكَرَّر في كُلّ صَفحَة تَدمِج WASM/Worker physics مَع user-authored 3D mesh — الـ founding instance يُحَدِّد الـ pattern، الـ wider sweep يَكشِف الـ نِطاق الكامِل) | Rule #85 `docs/system/VISUAL_PHYSICS_BINDINGS.yaml` (registry surface → mesh_source + physics_source + status: {coupled\|decoupled\|advisory_only} + coupling_mechanism + tracker + remove_by_session، schema versioned + taxonomy block Rule #62) + `tools/check_visual_physics_identity.py` CI gate (AST extraction لِكُلّ Vue/TS file يَستَورِد `useSimLoop` + `buildRocket`/`vehicleDraftToSpec`/`fetchRocketSpec`، يَتَطَلَّب entry في الـ registry + verification لِلـ آليَّة المُعلَنَة عَبر grep) + `web/src/components/verify/VisualPhysicsDecouplingBanner.vue` (labeled component مَع `data-rule-85-banner` لِـ status: advisory_only) + الـ structural fix المُسَتَقبَليّ: `JihadCoreModule.createSimulatorFromSpec(spec, config)` + `UseSimLoopOptions::spec?: DesignSpec` + Page 4.4 Cinema يُمَرِّر `vehicleDraftToSpec(vehicle.draft)` في الـ constructor (J-CINEMA.RULE85.2) + 7+ unit tests Rule #59 compliance + cross-reference Rules #36/#38/#51/#73/#80/#84 (كُلُّها blind لِلـ pair identity) + founding instance #11 لِـ Rule #58 (cascade مَع D2 + D4 + Cinema deep-inspection) + Pattern References (`Page44Cinema.vue:155-157` + `:300, :314` + `useSimLoop.ts:206` كَ anti-pattern reference الحَيّ) |

#### السُؤال 77 في الـ checklist

**Visual-Physics Identity Coupling (Rule #85)** — هَل أَيّ Vue/TS file في `web/src/{views,components}/` يَستَورِد كِلا الـ in-browser physics simulator (`useSimLoop`، Web Worker sim، embedded sim) + 3D vehicle mesh builder (`buildRocket`، `vehicleDraftToSpec`، `fetchRocketSpec`) بِدون entry في `docs/system/VISUAL_PHYSICS_BINDINGS.yaml`؟ هَل أَيّ entry بِـ `status: coupled` بِدون grep proof لِأَحَد الـ 2 آليّات (spec في الـ constructor أَو reactive restart watcher)؟ هَل أَيّ `status: advisory_only` بِدون visible `<VisualPhysicsDecouplingBanner>` (أَو equivalent مَع `data-rule-85-banner` attribute) mounted قَبل الـ HUD/KPI section؟ هَل أَيّ `status: decoupled` بِدون `tracker` + `remove_by_session` صَريح (Rule #11 + Rule #60)؟ هَل أَيّ session تُغلَق بِـ «✅ complete» مَع in-browser physics + mesh authoring في نَفس الصَفحَة بِدون توثيق الـ identity coupling في الـ closure note؟ هَل `tools/check_visual_physics_identity.py` يَجتاز في الـ CI؟ هَل أَيّ test fixture يُؤَكِّد الـ spec يَصِل الـ sim loop (`expect(core.createSimulatorFromSpec).toHaveBeenCalledWith(userSpec, ...)`)؟ هَل الـ Cinema (Page 4.4) — الـ founding instance — مُغلَقَة عَبر J-CINEMA.RULE85.2 (spec-to-simloop wire) أَو لا تَزال `decoupled` في الـ registry مَع `tracker` فَعّال؟ هَل أَيّ صَفحَة جَديدَة في الـ codebase تَدمِج WASM physics مَع user-authored mesh بِدون entry فِعّال؟ السُؤال الحاسِم: «لَو المُشَغِّل يَأخُذ screenshot لِهذه الصَفحَة وَ يُرسِله لِلـ certification reviewer، هَل الـ trajectory + الـ KPIs المَعروضَة تَنتَمي لِـ الـ vehicle المَرسوم في الـ 3D scene، أَم لِـ vehicle آخَر؟ لَو الإجابَة «vehicle آخَر»، الـ pair identity مَكسور — Rule #85 violation».

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-85` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

### تَوصِيات meta — wider sweeps إلزاميَّة قَبل rule جَديد آخَر

> الـ Stage 2 deep inspection (2026-06-04) كَشَفَ أنّ **40% مِن الـ findings (D-MIS-1, 3, 6, 11) هي execution gaps لَيست rule gaps** — قَواعِد قائِمَة لَم تُطَبَّق على كُلّ المَواضِع المُماثِلَة. قَبل أَيّ rule founding جَديد بَعد #79، يَجِب إغلاق الـ 4 wider sweeps التالِيَة:

| Session | الـ rule القائِمَة | التَطبيق المُتَأَخِّر | الـ effort |
|---|---|---|---|
| **J-R7.RULE67.WIDER-SWEEP** | Rule #67 (Artifact Provenance) | `missions.py` + `burn.py` + `cert_pack.py` تَفتَقِر إلى `_build_sign_manifest` + `CatalogSnapshot` (مَوجود في `vehicles.py` فَقَط — D-MIS-1) | ~12h |
| **J-R7.RULE66.WIDER-SWEEP** | Rule #66 (Durable Evidence) | `missions.py::_load_all_from_db` يَفعَل silent skip على corruption — يَجِب raise loud (مَوجود في `audit.py` فَقَط — D-MIS-6) | ~4h |
| **J-R7.RULE70-71.MISSIONS** | Rules #70 + #71 (Workflow Atomicity + Mutation Concurrency) | `missions.py` بِلا `expected_version` على sign + بِلا `If-Match` على PATCH + shallow `_merge_patch` (Tier 1 critical في الفَحص السابِق — D-MIS-3) | ~13h |
| **J-R7.RULE29.ESSENTIAL-11** | Rule #29 (Test Priority) | إضافَة essential test #11 «concurrency coverage» — كُلّ store بِـ debounce + side-effect يَحوي tests لِـ race conditions (D-MIS-11) | ~3h |

**الـ meta gate**: **Rule #61 (Universal Scope Discipline) يَجِب أن تَنتَقِل مِن advisory إلى blocking** قَبل أَيّ rule founding جَديد. حالياً advisory (`--report`)، لِذَلِك الـ wider sweeps تُجَدوَل ثُمّ تُؤَجَّل بِلا deadline يَفرِضها CI — هذا الـ root cause لِـ 40% مِن الـ findings الـ Stage 2.

---
