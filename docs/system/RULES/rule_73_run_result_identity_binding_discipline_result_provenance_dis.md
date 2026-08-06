> Rule #73 — Run-Result Identity Binding Discipline (Result Provenance + Display Atomicity)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #73 — Run-Result Identity Binding Discipline (Result Provenance + Display Atomicity)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-9 — Wizard Nav-Back During Running Sim: «runReq snapshot في وَقت POST. C++ يَستَمِرّ بِـ mass=50. المُشَغِّل يَفتَح Page 1.6، يُعَدِّل mass=60، يَعود لـ Stage 4، يَرى نَتائِج. النَتائِج لِـ mass=50، الـ UI يَعرِض mass=60 — مُشَغِّل يَظُنّ النَتائِج لِـ 60». الـ Rule #70/#71 يَحرُسان الـ writes (sign / PATCH atomicity) — لَكِنّ **لا rule يَحرُس الـ reads-as-display**: الـ result الَّذي يَنزِل عَلى الشاشَة، الـ UI الَّذي يُعرَض بِجانِبه، هَل هُما يُمَثِّلان نَفس الـ source state؟
>
> الـ pattern مُكَمِّل لِلـ converse-cascade:
> - #1 ↔ #10 (vaporware/orphan)
> - #16 ↔ #47 (UI option/operator field)
> - #34 ↔ #72 (approximation contract/hardcoded literal)
> - **#67 ↔ #73** (signed artifact provenance / runtime result provenance)
>
> Rule #67 يَفرِض الـ signed records تَحمِل snapshot الـ catalog الَّذي بُنيَت مِنه (لِيَكون reproducible). **Rule #73 يَفرِض الـ run results تَحمِل snapshot الـ draft الَّذي حُسِبَت مِنه** (لِيَكون detectable إذا الـ draft تَغَيَّر بَعدها). كُلّ rule تَحرُس قَناة مُختَلِفَة (sign-time vs run-time) لَكِنّ نَفس المَبدَأ: «الـ output يَحمِل بَصمَة الـ input، الـ UI يَستَطيع كَشف الـ drift».
>
> **ثامِن founding instance لِـ Rule #58 في 24 ساعَة** — الـ blind-spot cascade الـ كامِل الآن:
> 1. SG-1 → Rule #66 (Durability — السِجِلّ يَنجو)
> 2. SG-2 → Rule #67 (Provenance — الـ hash يُغَطّي الـ catalog)
> 3. SG-3 → Rule #68 (Integrity — الـ catalog لا يُتَلاعَب بِه)
> 4. SG-4/5 → Rule #69 deferred (Completeness)
> 5. SG-6 → Rule #70 (Sign atomicity)
> 6. SG-7 → Rule #71 (Mutation concurrency)
> 7. SG-8 → Rule #72 (Approximation regime coverage)
> 8. **SG-9 → Rule #73 (Run-Result identity binding)**

#### القاعِدَة في سَطر واحِد

> **«كُلّ run-time computation in DAL ≥ B الَّذي يُنتِج نَتائِج مَعروضَة لِلمُشَغِّل (POST /api/runs أَو equivalent simulation/analysis endpoint) يَجِب أن: (1) يَقبَل draft version fields في الـ request body (`vehicle_draft_version`، `mission_draft_version`)، (2) يَحسُب SHA-256 hash deterministic لِلـ canonical-JSON request body عَلى الـ server، (3) يُرجِع الـ `run_snapshot` block في الـ response (`request_hash` + echoed versions + capture timestamp)، (4) الـ frontend store يَلتَقِط الـ snapshot عِندَ POST + يَكشِف الـ divergence عَبر computed `runResultIsStale` getter، (5) كُلّ UI surface يَعرِض الـ result يَستَورِد `<RunStalenessBanner>` يَفحَص الـ getter + يُحَذِّر المُشَغِّل عِندَ الـ stale state. الـ surface بِدون stale-check = blocker على operator-facing results.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| Run endpoint جَديد في DAL ≥ B يُنتِج operator-facing results | يَقبَل `vehicle_draft_version: Optional[int]` + `mission_draft_version: Optional[int]` كَ optional fields في الـ RunRequest (Rule #14 backward compat). يَحسُب `SHA-256(canonical-JSON(request))` + يَرجِع `run_snapshot` block (`request_hash` + echoed versions + `captured_at` ISO-8601). كُلّ field optional — الـ snapshot نَفسه دائماً present (server populates) |
| Frontend store يَستَهلِك الـ endpoint | يُمَرِّر `useXxxStore.serverVersion` مَع كُلّ POST. يَلتَقِط الـ `run_snapshot` بَعد success إلى `lastRunSnapshot` state. يَعرِض `runResultIsStale: ComputedRef<boolean>` يُقارِن `lastRunSnapshot.vehicleVersionAtRun` (أَو ما يُكافِئ) مَع الـ live store version |
| كُلّ UI surface يَعرِض run result (Page 4.5 Review، Page 4.6 Compare، Page 4.4 Cinema، Page 8.x sign-off، إلخ) | يَستَورِد `<RunStalenessBanner>` (أَو ما يُكافِئ لِلـ specific surface) + يَمنَحه prop لِلـ getter. الـ banner يَكون mounted **قَبل** أَيّ KPI لِلتَأَكُّد المُشَغِّل يَراه أَوَّلاً |
| تَوقيت الـ snapshot capture | عَبر `useXxxStore.serverVersion` (Rule #71 OCC version)، لَيس عَبر `localStorage` (يَتَأَخَّر) أَو الـ live draft hash (مَوضوع لاحِق). الـ Rule #71's serverVersion هو الـ source-of-truth الـ atomic لِكُلّ writes successful — الـ Rule #73 يَستَهلِكه كَ snapshot identity |
| ادّعاء «session complete» تَلمِس run-endpoint scope | الـ closure note يُؤَكِّد: «Rule #73: الـ endpoint يَقبَل draft version fields + يَرجِع run_snapshot + الـ frontend store يَلتَقِط + الـ UI banner يَكشِف divergence + 7+ tests cover the SG-9 reproduction» |

#### الـ 4 أَنماط مَحظورَة

```typescript
// ❌ النَمَط 1: run endpoint بِلا snapshot identity (founding SG-9 pattern)
@app.post("/api/runs", response_model=RunResponse)
def run_sim(req: RunRequest) -> RunResponse:
    # ... heavy simulation ...
    return RunResponse(preset=..., duration=..., kpis=...)  # ← لا run_snapshot
// المُشَغِّل لا يَستَطيع تَمييز result-for-v3 مِن result-for-v5

// ❌ النَمَط 2: frontend يَستَهلِك RunResponse بِلا snapshot tracking
const result = await api.post('/runs', body)
this.lastRunResult = result.data  // ← لا lastRunSnapshot
// الـ Page 4.5 يَعرِض الـ result مَع `<VehicleSidePanel>` الـ live → SG-9 silent confusion

// ❌ النَمَط 3: UI surface يَعرِض KPI بِلا staleness check
<template>
  <KPI :value="runResult.kpis.apogee_m" />
  <VehicleSidePanel :vehicle="liveVehicleStore.draft" />  ← الـ live، لا snapshot
</template>
// الـ operator يَفتَرِض الـ result + الـ side panel يُمَثِّلان نَفس الـ state

// ❌ النَمَط 4: snapshot يَلتَقِط `localStorage` بَدَل `serverVersion`
const snapshot = JSON.parse(localStorage.getItem('vehicle.draft'))  // ← stale
// الـ Rule #71's `serverVersion` هو الـ atomic source — `localStorage` يَتَأَخَّر
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: server يَحسُب الـ snapshot في الـ endpoint
import hashlib, json
from datetime import datetime
@app.post("/api/runs", response_model=RunResponse)
def run_sim(req: RunRequest) -> RunResponse:
    req_canonical = json.dumps(
        req.model_dump(mode="json", by_alias=True, exclude_none=False),
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    run_snapshot = RunSnapshot(
        request_hash=hashlib.sha256(req_canonical).hexdigest(),
        vehicle_draft_version=req.vehicle_draft_version,
        mission_draft_version=req.mission_draft_version,
        captured_at=datetime.utcnow().isoformat() + "Z",
    )
    # ... heavy simulation ...
    return RunResponse(..., run_snapshot=run_snapshot)
```

```typescript
// ✅ النَمَط 2: frontend يُمَرِّر الـ version + يَلتَقِط الـ snapshot
const runReqWithVersion = {
  ...runReq,
  vehicle_draft_version: useVehicleStore().serverVersion ?? null,
}
const run = await simApi.runSim(runReqWithVersion)
if (run.run_snapshot) {
  lastRunSnapshot.value = {
    requestHash: run.run_snapshot.request_hash,
    vehicleVersionAtRun: run.run_snapshot.vehicle_draft_version,
    missionVersionAtRun: run.run_snapshot.mission_draft_version,
    capturedAt: run.run_snapshot.captured_at,
  }
}

// ✅ النَمَط 3: computed getter يَكشِف الـ divergence
const runResultIsStale = computed<boolean>(() => {
  const snap = lastRunSnapshot.value
  if (!snap || snap.vehicleVersionAtRun == null) return false
  const live = useVehicleStore().serverVersion
  if (live == null) return false
  return live > snap.vehicleVersionAtRun
})

// ✅ النَمَط 4: UI surface يَستَورِد الـ banner
<template>
  <RunStalenessBanner @re-run="onRerunRequested" />
  <KPI :value="runResult.kpis.apogee_m" />
  <VehicleSidePanel :vehicle="vehicleStore.draft" />
</template>
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Run endpoint بِلا snapshot fields | يَقبَل version fields + يَرجِع run_snapshot | SG-9: silent staleness، operator decisions على wrong state |
| Frontend يَتَجاهَل الـ snapshot في الـ response | يَلتَقِطه في store + يَعرِض computed getter | الـ banner لا يَستَطيع يُحَذِّر بِدون لِما يُقارِنه |
| UI surface بِدون staleness check | يَستَورِد `<RunStalenessBanner>` قَبل KPIs | الـ operator يَنظُر إلى KPI أَوَّلاً، الـ banner يَجِب يَلتَقِط نَظَره |
| الـ snapshot يَستَخدِم `localStorage` بَدَل `serverVersion` | يَستَخدِم Rule #71's atomic source-of-truth | localStorage يَتَأَخَّر، لا يَعكِس الـ atomic state |
| الـ banner يَستَخدِم `!=` بَدَل `>` | يَستَخدِم `>` (live > snapshot) | `!=` يَلوِّك client-ahead-of-server (replay scenarios) لا lock-out |
| Required `vehicle_draft_version` field | Optional مَع `Optional[int]` Pydantic | يَكسِر Rule #14 backward compat لِـ external API clients |
| الـ snapshot بِلا `captured_at` | يَحوي ISO-8601 wall-clock timestamp | لا يُمكِن لِلـ banner يَعرِض "captured 47 s ago" بِدون مَرجِع زَمَنيّ |
| Server بِلا snapshot على failed runs | يَحسُب الـ snapshot قَبل أَيّ raise/exception | لَو الـ run يَفشَل، الـ frontend لا يَزال يَحتاج يَعرِض الـ failure مَع identity context |
| التَمييز بَين `vehicle_draft_version=None` (legacy) و `=0` (impossible) | Pydantic `ge=1` يَرفُض 0 بِـ 422 صَريح | `None` = legacy client، `0` = bug، الـ envelope must distinguish |
| المُشَغِّل لا يَستَطيع re-run مِن الـ banner | الـ banner يُصدِر `re-run` event + الـ parent يَوصِله | Recovery yet not actionable = الـ banner مُجَرَّد noise |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/schemas.py::RunSnapshot` (4-field model) + `RunRequest.vehicle_draft_version + .mission_draft_version` (optional fields) + `RunResponse.run_snapshot` (echoed back) + `@/home/yoga/FULL/m13/py_glue/m13_py/server/app.py::run_sim` (server-side hash + populate) + `@/home/yoga/FULL/m13/web/src/api/sim.ts::RunSnapshot` interface (TS mirror) + `@/home/yoga/FULL/m13/web/src/api/sim.ts::buildRunRequestPayload` (wire-forward) + `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::lastRunSnapshot + .runResultIsStale` (store + getter) + `@/home/yoga/FULL/m13/web/src/components/verify/RunStalenessBanner.vue` (UI component) + `@/home/yoga/FULL/m13/web/src/views/stage4/Page45Review.vue` (mount point + re-run handler)
- **Composition with Rule #71**: الـ `useVehicleStore.serverVersion` هو الـ Rule #71 OCC version. الـ Rule #73 يَستَهلِكه كَ snapshot identity. الـ two rules مُؤَلَّفان: #71 يُنشِئ + يَحفَظ الـ atomic version عَلى writes، #73 يَستَخدِمه كَ stamp عَلى reads
- **الـ test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_run_snapshot_identity.py` (8 backend wire tests — snapshot present + determinism + sensitivity + version echo + legacy compat + SG-9 reproduction + Pydantic validation) + `@/home/yoga/FULL/m13/web/src/components/verify/__tests__/RunStalenessBanner.spec.ts` (9 frontend mount tests — hidden states + visible states + plural edit count + re-run emission + customization + legacy snapshot graceful)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `RunResponse` pre-J-R7.RULE73.1 — every kpi/sidecar/verdict field was present، لَكِنّ لا identity binding على ما-كانَت-عَلَيه الـ inputs. SG-9 reproduction: operator hits Run (mass=50)، نَيف 1.6 (mass=60)، يَعود إلى Stage 4، الـ run result يَعرِض (apogee=12km مَحسوب لِـ mass=50) بَجانِب الـ side panel الَّذي يَعرِض mass=60 — لا banner، لا warning، الـ operator يَوَقّع certification report مَع الـ زَوج الخاطِئ

#### Scope

تَنطَبِق على كُلّ run-time computation endpoint في DAL ≥ B الَّذي يُنتِج operator-facing results:
- **`POST /api/runs`** (founding instance — closed J-R7.RULE73.1)
- **`POST /api/runs/montecarlo`** (Monte-Carlo — needs same snapshot at the aggregate-result level — مُجَدوَل J-R7.RULE73.2)
- **`POST /api/runs/compare`** (multi-scenario — needs per-scenario snapshots — مُجَدوَل J-R7.RULE73.2)
- **`POST /ws/telemetry start`** (WebSocket sim stream — needs equivalent snapshot capture — مُجَدوَل J-R7.RULE73.2)
- **`POST /api/verify/*`** (Stage 5 verify endpoints — مُجَدوَل J-R7.RULE73.4)
- **أَيّ future endpoint** يَستَهلِك draft state + يُنتِج displayable result

لا تَنطَبِق على:
- **CRUD endpoints** (Rule #71's OCC suffices — every PATCH already protects)
- **Read-only `GET /api/...`** (no result is "computed" — just returns the current state)
- **Sign endpoints** (Rule #70's `expectedVersion` is the equivalent identity check — different purpose: pre-write check vs post-read display)
- **External API clients** (opt-in: they skip the version fields → snapshot lacks them → banner stays hidden gracefully)

#### Enforcement

- **Backend** ✅ مَبنيّ J-R7.RULE73.1 — `RunRequest.vehicle_draft_version + .mission_draft_version` + `RunSnapshot` model + `RunResponse.run_snapshot` + server-side `_run_snapshot` capture in `run_sim`
- **Frontend store** ✅ مَبنيّ — `useSimStore.lastRunSnapshot` + `runResultIsStale` computed + `runReqWithVersion` forwarding `useVehicleStore.serverVersion`
- **Frontend UI** ✅ مَبنيّ — `<RunStalenessBanner>` component + mounted on Page 4.5 Review with re-run handler
- **Tests** ✅ — 8 backend wire tests + 9 frontend mount tests
- **مُؤَجَّل لِـ J-R7.RULE73.2** (الـ wider UI sweep): mount `<RunStalenessBanner>` on Page 4.3 Map + Page 4.4 Cinema + Page 4.6 Compare + Page 8.x sign-off; wire mission_draft_version when `useSimulationScenarioStore` exposes `serverVersion`
- **مُؤَجَّل لِـ J-R7.RULE73.3** (الـ Monte-Carlo + WebSocket): apply same snapshot pattern to `/api/runs/montecarlo` + `streamTelemetry` so MC dispersion CEP + live telemetry replay carry identity too
- **مُؤَجَّل لِـ J-R7.RULE73.4** (الـ Stage 5 Verify): extend pattern to `/api/verify/*` endpoints + the certification PDF generator (so the signed PDF carries the snapshot identity in the audit row)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #73 |
|---|---|
| **#36** Output Provenance | #36 يَفرِض الـ displayed value tracks to backend source (not fabricated). #73 يَفرِض الـ displayed source tracks to the request body (not stale). The pair = "displayed value backed by computed result + computed result identified by its source" |
| **#67** Artifact Provenance | #67 على الـ sign-time (signed_hash covers catalog). #73 على الـ run-time (run_snapshot covers request). الـ converse pair: sign-time vs run-time identity |
| **#70** Workflow Atomicity | #70 يَحرُس الـ sign action waits for pending mutations. #73 يَكشِف الـ result display divergence — كِلاهُما يَحرُسان consistency بَين user-visible state و system state، في فترات زَمَنيَّة مُختَلِفَة |
| **#71** Mutation Concurrency | #71 يُنشِئ + يَحفَظ الـ atomic `serverVersion` على كُلّ successful PATCH. #73 يَستَهلِكه كَ snapshot identity — Rule #73 يَعتَمِد بِالكامِل على Rule #71's version counter |
| **#14** Schema Parity | الـ wire shape (RunSnapshot + version fields) يَتبَع snake_case (الـ existing RunResponse convention) — لا alias generator، نَفس الـ pattern. Wire round-trip verified by the 8 backend tests |
| **#20** Determinism | `request_hash` deterministic عَبر sort_keys + separators. Test الـ "identical body → identical hash" يُؤَكِّد |
| **#58** Rule-system self-audit | **Rule #73 هو ثامِن founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ hierarchical blind-spot cascade + الـ converse-discovery pattern |

#### F73 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F73 | Run-result identity loss (run-time computation endpoint يُنتِج result + يَرجِعه إلى UI، لَكِنّ بِلا identity binding على ما-كانَت-عَلَيه الـ inputs؛ الـ UI يَعرِض الـ result بِجانِب الـ live draft side panel، الـ operator يَفتَرِض الـ زَوج يُمَثِّل نَفس الـ state — وَ الـ result تَمَّ حِسابها لِـ snapshot أَسبَق؛ الـ SG-9 scenario: operator hits Run بِـ mass=50، يَفتَح Page 1.6، يُغَيِّر إلى mass=60، يَعود لِـ Stage 4، يَرى apogee=12km مَحسوب لِـ mass=50 بَجانِب «Vehicle: 60 kg» في side panel، يَوَقّع certification report مَع الـ زَوج الخاطِئ، الـ field test يَطير صاروخ mass=60 وَ يَصِل apogee=8km لا 12km؛ الـ Rule #67/#68/#70/#71 stays green — الـ signed_hash لا يَخلَط، الـ catalog لا يُتَلاعَب، الـ sign atomic، الـ PATCH OCC-checked — لَكِنّ الـ engineering decision pinned to numbers الـ visible UI لا تُمَثِّلها؛ لا rule سابِقَة تَحرُس الـ display layer consistency بَين the result + الـ live state بِجانِبه؛ الـ Rule #36 يَحرُس الـ displayed value tracks to backend source (not fabricated) لَكِنّ لا يَفحَص هَل الـ source يُمَثِّل الـ same state الـ visible؛ CWE-345 «Insufficient Verification of Data Authenticity» + DO-178C §6.3.3 «test results shall be traceable to inputs» مَكسور) | Rule #73 `RunRequest.vehicle_draft_version + .mission_draft_version` (Optional[int] Pydantic, ge=1) + `RunSnapshot` Pydantic model (4 fields: request_hash + echoed versions + captured_at) + `RunResponse.run_snapshot` (Optional, always populated by server post-J-R7.RULE73.1) + server-side `hashlib.sha256(json.dumps(req.model_dump(mode="json", by_alias=True, exclude_none=False), sort_keys=True, separators=(",", ":")))` deterministic hash (Rule #20) + `useSimStore.lastRunSnapshot` state + `runResultIsStale` computed getter (compares `vehicleVersionAtRun` to live `useVehicleStore.serverVersion` with `>` — tolerant of client-ahead replay scenarios) + `useSimStore.runSim` forwards `useVehicleStore().serverVersion ?? null` in request body + `<RunStalenessBanner>` Vue component (severity-styled warning + edit count + capture age + re-run button) + Page 4.5 Review mounted with `@re-run` handler routing to Page 4.1 + 8 backend wire tests in `test_run_snapshot_identity.py` (presence + determinism + sensitivity + echo + legacy compat + SG-9 reproduction + Pydantic) + 9 frontend mount tests in `RunStalenessBanner.spec.ts` (hidden + visible + pluralisation + re-run emission + customization + legacy graceful + null-live + custom title) + Pattern References (`schemas.py::RunSnapshot` + `app.py::run_sim` snapshot capture + `useSimStore::runResultIsStale` + `RunStalenessBanner.vue`) + Anti-pattern reference الحَيّ (`RunResponse` pre-fix: every kpi/sidecar field present + zero identity binding) + composes with Rule #71 (#71 creates `serverVersion`, #73 consumes it as snapshot identity) + Rule #67 converse-pair (#67 sign-time provenance, #73 run-time provenance) |

#### السُؤال 65 في الـ checklist

**Run-Result Identity Binding (Rule #73)** — هَل أَيّ run-time computation endpoint في DAL ≥ B (`/api/runs`, `/api/runs/montecarlo`, `/api/runs/compare`, `/ws/telemetry`, future `/api/verify/*`) بِدون `vehicle_draft_version` + `mission_draft_version` optional fields في الـ request body؟ هَل يَحسُب الـ server `SHA-256(canonical-JSON(request))` deterministic (sort_keys + tight separators)؟ هَل الـ `RunResponse.run_snapshot` block populated بِالـ 4 حُقول (`request_hash` + echoed `vehicle_draft_version` + echoed `mission_draft_version` + `captured_at` ISO-8601)؟ هَل الـ Pydantic يَرفُض `vehicle_draft_version=0/-1` بِـ 422 (Rule #14 ge=1)؟ هَل الـ frontend store (`useSimStore`/equivalent) يُمَرِّر `useXxxStore.serverVersion ?? null` في الـ request body؟ هَل يَلتَقِط الـ `run_snapshot` بَعد success إلى `lastRunSnapshot` state؟ هَل عِنده `runResultIsStale: ComputedRef<boolean>` يَستَخدِم `>` (لا `!=`) لِتَجَنُّب client-ahead lock-out؟ هَل كُلّ operator-facing surface (Page 4.5، Page 4.3/4.4 Map/Cinema، Page 4.6 Compare، Page 8.x sign-off) يَستَورِد `<RunStalenessBanner>` mounted **قَبل** أَيّ KPI؟ هَل الـ banner يَعرِض edit count + age + re-run button + emits `re-run`؟ هَل الـ tests تُغَطّي: snapshot presence + determinism + sensitivity + version echo + legacy compat + SG-9 reproduction (backend) + hidden states + visible state + pluralisation + re-run emission + customization + legacy graceful + null-live + custom title (frontend)؟ السُؤال الحاسِم: «لَو الـ operator يَنقُر Run، يَفتَح Page 1.6 يُعَدِّل mass، يَعود لِـ Stage 4، هَل الـ نَتائِج تَأتي مَع warning banner أَم تَبدو طَبيعيَّة؟ لَو الثاني — Rule #73 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-73` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-73` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
