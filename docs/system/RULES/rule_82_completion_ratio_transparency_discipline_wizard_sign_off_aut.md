> Rule #82 — Completion-Ratio Transparency Discipline (Wizard Sign-Off Authoring Coverage)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #82 — Completion-Ratio Transparency Discipline (Wizard Sign-Off Authoring Coverage)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ D-MIS-5: «Mission يُمكِن تَوقيعها بِدون visit لِـ 5 صَفحات». الـ `missions.py::_check_completeness` يَفحَص فَقَط 3 mandatory items (`mission_type` + `launch_site` + `target_type`) + regime↔target consistency. الـ 5 صَفَحات الأُخرى في Stage 2 (`launch_setup` + `trajectory` + `environment` + `constraints` + `success_abort`) تُعتَبَر «optional / advisory» — لَكِنّ الـ wizard nav حُرّ، الـ `canContinue` لا يَفرِض زيارَتها، وَ الـ readiness checklist يَعرِض ✅ على الـ 3 الإلزاميَّة. النَتيجَة الكارثيَّة:
>
> 1. المُشغِّل يَفتَح Stage 2، يَزور Pages 2.1 + 2.2 + 2.4 فَقَط
> 2. يَنقُر «Continue» إلى Page 2.10 (الـ wizard nav لا يَفرِض الترتيب)
> 3. الـ readiness checklist يَعرِض ✅ على الـ 3 الإلزاميَّة
> 4. يُوَقِّع → mission مَوَقَّعَة بِـ:
>    - `launch_setup: null` ⇒ الـ run يَستَخدِم family-default attitude (90° vertical لِـ TBM)
>    - `trajectory: null` ⇒ لا engagement solve، الـ run يَطير ballistic بِلا lead angle
>    - `environment: null` ⇒ ISA defaults
>    - `constraints: null` ⇒ 0 abort triggers (sandbox)
>    - `success_abort: null` ⇒ لا miss_distance gate، لا ToF limit
> 5. المُشغِّل يَظُنّ «وَقَّعتُ mission كامِلَة» — في الحَقيقَة وَقَّعَ skeleton
> 6. الـ certification reviewer يَرى تَوقيع شَرعيّ + يَفتَرِض أنّ كُلّ صَفحَة قَد رُوجِعَت
>
> الـ rules السابِقَة تَفحَص schema completeness (هَل الحَقل مَوجود؟ هَل الـ relationship مَنطِقيّ؟ هَل الـ vehicle dependency مُوَقَّعَة؟ هَل الـ catalog مُحَصَّن؟) لَكِنّ **لا rule تَفحَص هَل المُشغِّل قَرَأ + قَبِلَ الـ implications** — فِئَة كامِلَة (Operator Awareness / UX Provenance) خارِجَة عَن الـ rule system. الـ Rules #66 + #67 + #68 + #70 + #71 (الـ blind-spot cascade مِن 2026-06-04) حَرَسَت كُلُّها **technical provenance** (سِجِلّ يَنجو، manifest يَلتَقِط، snapshot يُحَصِّن، sign atomic، PATCH OCC). Rule #82 تَحرُس **operator-awareness provenance** — هَل المُشغِّل يَعرِف ما يُوَقِّعه؟

#### القاعِدَة في سَطر واحِد

> **«كُلّ wizard sign-off في DAL ≥ B يَتَأَلَّف مِن N authoring pages يَجِب أن: (1) يَتَتَبَّع `visited_pages: List[str]` على الـ draft عَبر page mounts، (2) يَحسُب `completion_ratio = visited/total` في الـ sign manifest، (3) يَرفُض الـ sign بِـ HTTP 422 + Rule #82 envelope (يَحوي الـ visited + skipped + ratio) لَو `ratio < 1.0` وَ الـ caller لَم يُمَرِّر `acknowledge_partial=true` صَريحاً، (4) يَحفَظ الـ projection في `SimulationScenarioSignManifest.completion_ratio` لِيَكون جُزءاً مِن الـ signed_hash (الـ تَلاعُب بِالـ visited list بَعد التَوقيع يَكسِر الـ hash)، (5) يَنشُر `completion=N/total skipped=[...] acknowledged=<bool>` في الـ audit row لِيَستَطيع الـ certification reviewer التَصفية بِسُهولَة. الـ checkbox-only sign-off الَّذي لا يَكشِف الـ scope الفِعليّ لِلتَأليف = blocker.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Wizard لَه N authoring pages + sign-off endpoint | الـ draft يَحوي `visited_pages: List[str]` (operator-tagged، Rule #47)، validator يَرفُض slugs خارِج الـ canonical taxonomy (Rule #14 + Rule #62) + يُطَبِّع لِـ sorted-uniq (Rule #20 deterministic projection) |
| كُلّ authoring page (Vue) | يَستَدعي `useXxxStore.recordVisit(slug)` تِلقائياً (إِمّا في `onMounted` لِكُلّ صَفحَة، أَو central `watch(() => route.meta.wizardSlug)` في الـ wizard layout — Rule #23 single-helper بَدَل N copies) |
| Sign endpoint | يَحسُب `_build_completion_ratio(draft)` قَبل بِناء الـ manifest. لَو `ratio < 1.0` AND `acknowledge_partial=false` → HTTP 422 مَع `rule: "Rule #82"` + envelope كامِل (`visited_pages` + `skipped_pages` + `total_pages` + `ratio` + `remediation`) |
| Sign manifest | يَحوي `completion_ratio: Optional[CompletionRatio]` (الـ 4 حُقول الإلزاميَّة) — frozen في الـ signed_hash. الـ `manifest_version` يَبمب لَو الـ field present (3 لِـ missions: vehicle pin + completion projection) |
| Audit row | يَحوي `completion=N/total` صَريح + `skipped=[<sorted slugs>] acknowledged=<bool>` لَو الـ ratio < 1.0 — post-hoc reviewer يَستَطيع التَصفية بِـ grep بَدَل المَشي عَبر كُلّ manifest |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: checkbox-only sign-off (founding D-MIS-5 pattern)
def sign_simulation_scenario(mid, body):
    rec = _STORE.get(mid)
    gaps = _check_completeness(rec.draft)  # ← only 3 mandatory + regime↔target
    if gaps:
        raise HTTPException(400, ...)
    rec.signed_hash = _draft_hash(rec.draft)  # ← no visit projection
    return rec
# operator visits Pages 2.1 + 2.2 + 2.4 only → signed in skeleton state

# ❌ النَمَط 2: visited_pages without validator (taxonomy escape)
class SimulationScenarioDraft(...):
    visited_pages: List[str] = Field(default_factory=list)
    # ← no validator → typos + the `review` slug (which IS the sign action)
    # ← pass through → ratio is meaningless

# ❌ النَمَط 3: silent partial sign (no acknowledge required)
def sign_simulation_scenario(...):
    ratio = _build_completion_ratio(rec.draft)
    rec.signed_manifest.completion_ratio = ratio  # ← stored but not gated
    # ← operator can sign with ratio=0/9 + nothing surfaces

# ❌ النَمَط 4: completion_ratio not in signed_hash
class SimulationScenarioSignManifest(_AliasModel):
    completion_ratio: Optional[CompletionRatio] = Field(None, exclude=True)
    # ← excluded from serialization → not part of the SHA-256 → operator
    #   can tamper with `visited_pages` after sign without breaking the hash
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: visited_pages with taxonomy validator
class SimulationScenarioDraft(_AliasModel):
    visited_pages: Optional[List[str]] = Field(default_factory=list, **audience("operator"))

    @field_validator("visited_pages")
    @classmethod
    def _validate_visited_pages(cls, v):
        if v is None: return None
        unknown = [s for s in v if s not in SIMULATION_SCENARIO_AUTHORING_PAGES]
        if unknown:
            raise ValueError(f"unknown slugs: {unknown}")
        return sorted(set(v))  # ← deterministic projection

# ✅ النَمَط 2: sign gate with explicit acknowledgement
def sign_simulation_scenario(mid, body):
    completion_ratio = _build_completion_ratio(rec.draft)
    if completion_ratio.ratio < 1.0 and not body.acknowledge_partial:
        raise HTTPException(422, detail={
            "rule": "Rule #82 — Completion-Ratio Transparency",
            "visited_pages": completion_ratio.visited_pages,
            "skipped_pages": completion_ratio.skipped_pages,
            "ratio": completion_ratio.ratio,
            "remediation": "open the skipped pages OR re-issue with acknowledgePartial=true",
        })
    manifest = _build_sign_manifest(rec.draft, completion_ratio=completion_ratio)
    # ← projection frozen into signed_hash

# ✅ النَمَط 3: central page-visit recorder (Rule #23 — one helper, N pages)
// MissionWizardLayout.vue:
watch(
    () => route.meta?.wizardSlug as string | undefined,
    (slug) => {
        if (!slug || !AUTHORING_SLUG_SET.has(slug)) return
        mission.recordVisit(slug as SimulationScenarioAuthoringPageSlug)
    },
    { immediate: true },
)
// ← no per-page mount hook needed

# ✅ النَمَط 4: audit row carries the projection
completion_note = f"completion={len(ratio.visited_pages)}/{ratio.total_pages}"
if ratio.skipped_pages:
    completion_note += f" skipped=[{','.join(ratio.skipped_pages)}] acknowledged={ack}"
audit.append_internal(notes=f"... {completion_note}")
# ← reviewer can grep `acknowledged=True` to find every partial sign
```

#### Pattern Reference

- **Founding instance + الإصلاح**:
  - Backend: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions.py::SIMULATION_SCENARIO_AUTHORING_PAGES` (frozenset of 9 slugs) + `SimulationScenarioDraft.visited_pages` + `CompletionRatio` schema + `SignRequest.acknowledge_partial` + `_build_completion_ratio` + `sign_simulation_scenario` Rule #82 gate + manifest_version bump 2 → 3
  - Frontend store: `@/home/yoga/FULL/m13/web/src/stores/useSimulationScenarioStore.ts::recordVisit + completionRatio + signDraftServer(summary, acknowledgePartial)`
  - Frontend page: `@/home/yoga/FULL/m13/web/src/views/stage2/MissionWizardLayout.vue` (central `watch(route.meta.wizardSlug)`) + `@/home/yoga/FULL/m13/web/src/views/stage2/Page210Review.vue` (CompletionMeter + ApprovalGate validator)
  - UI component: `@/home/yoga/FULL/m13/web/src/components/verify/MissionCompletionMeter.vue` (progress bar + skipped pages list + acknowledgement checkbox)
  - TS types: `@/home/yoga/FULL/m13/web/src/types/simulationScenario.ts::SimulationScenarioAuthoringPageSlug + SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS + SimulationScenarioDraft.visitedPages`
  - API: `@/home/yoga/FULL/m13/web/src/api/simulationScenarios.ts::CompletionRatio + SimulationScenarioSignManifest.completionRatio + signSimulationScenario(id, summary, expectedVersion, acknowledgePartial)`
- **Tests**:
  - Backend wire (16 tests): `@/home/yoga/FULL/m13/py_glue/tests/test_missions_completion_ratio.py`
  - Frontend mount (5 tests): `@/home/yoga/FULL/m13/web/src/stores/__tests__/useSimulationScenarioStore.spec.ts` (Rule #82 block)
  - Rule #14 schema parity: `@/home/yoga/FULL/m13/tools/check_ts_python_schema_parity.py` (CompletionRatio entry — 34 pairs total)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `missions.py::_check_completeness` pre-J-R7.RULE82.MISSIONS — يَفحَص 3 mandatory فَقَط، الـ 5 صَفَحات الأُخرى تَنسلِب صامِتاً إلى الـ signed record كَ defaults. The wizard's `canContinue` lets the operator skip them without warning. The signed manifest carries no record of which pages were visited.

#### Scope

تَنطَبِق على كُلّ wizard sign-off في DAL ≥ B الَّذي يَتَأَلَّف مِن N authoring pages:
- **Mission sign** (`useSimulationScenarioStore::signDraftServer` + `missions.py::sign_simulation_scenario` — الـ founding instance، closed J-R7.RULE82.MISSIONS)
- **Vehicle sign** (`useVehicleStore::signDraftServer` — يَحتاج نَفس الـ pattern، الـ wider sweep)
- **GNC sign** (`useGncStore::signDraftServer` — لَو الـ wizard لَه N pages)
- **أي wizard sign بديل مستقبلي للأحداث/العمليات** إذا تألف من N authoring pages؛ أرشيف burn الحالي لا يملك wizard sign producer.

لا تَنطَبِق على:
- Single-page workflows (cert pack release، lock — لا N صَفحَة لِتَتَبُّعها)
- Read-only endpoints (`GET /...`)
- API-only callers (CLI/notebook — لا UI wizard، لَكِنّ السُؤال لا يَزال صالِحاً: هَل المُسَتَخدِم وَعى ما يُوَقِّعه؟ → answer: الـ CLI caller يُمَرِّر `acknowledge_partial=true` صَراحَةً)
- DAL D pure UI flows

#### Enforcement

- **Sign gate** ✅ مَبنيّ J-R7.RULE82.MISSIONS — `sign_simulation_scenario` يَفحَص `_build_completion_ratio` + يَرفُض بِـ 422 + Rule #82 envelope لَو `ratio < 1.0 AND !acknowledge_partial`
- **Manifest projection** ✅ مَبنيّ — `SimulationScenarioSignManifest.completion_ratio` (Optional) + `manifest_version=3` لَمّا present + frozen في الـ signed_hash
- **Frontend store** ✅ مَبنيّ — `recordVisit` + `completionRatio` computed + `signDraftServer(summary, acknowledgePartial)` 2nd arg
- **Frontend UI** ✅ مَبنيّ — `<MissionCompletionMeter>` + Page 2.10 mount + ApprovalGate validator (Rule #50)
- **Schema parity** ✅ مَبنيّ — `CompletionRatio` Schema pair في `check_ts_python_schema_parity.py` (Rule #14)
- **Tests** ✅ — 16 backend wire + 5 frontend mount + 1 Rule #14 parity entry
- **Audit row** ✅ مَبنيّ — `completion=N/total skipped=[...] acknowledged=<bool>` في الـ notes
- **مُؤَجَّل لِـ J-R7.RULE82.WIDER-SWEEP** (~12h): تَطبيق الـ pattern على Vehicle sign (Stage 1 — 9 pages) + GNC sign (Stage 3 — 7 pages) وأي wizard sign بديل فعّال؛ لا يوجد Burn sign في Phase 0B.
- **مُؤَجَّل لِـ J-R7.RULE82.GATE** (~4h): `tools/check_completion_ratio_transparency.py` CI gate — يَفحَص كُلّ wizard في DAL ≥ B لَه N pages + sign endpoint + `visited_pages` tracking + `acknowledge_partial` field

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #82 |
|---|---|
| **#11** Session Closure | الـ closure note يَتَطَلَّب توثيق Rule #82 acknowledged-partial decision لَو الـ session تَلمِس wizard sign |
| **#13** Fail-Loud | الـ 422 envelope يَحوي `rule: "Rule #82"` + reason + remediation — لا silent partial sign |
| **#14** Schema Parity | `CompletionRatio` في الـ wire — TS↔Python parity مَكفولَة |
| **#16** Runtime Reach | الـ `visited_pages` field لَه consumer (sign gate + manifest projection + audit row) — لا orphan |
| **#20** Determinism | الـ projection sorted-uniq → نَفس draft يُنتِج نَفس `completion_ratio` بِغَضّ النَظَر عَن visit order |
| **#23** Reusability | `recordVisit` central في layout بَدَل N copies — single source |
| **#34** Approximation Fidelity | الـ skipped-pages list هي «advisory» (الـ defaults قَد تَكون صَحيحَة)، لَكِنّ الـ Rule #82 يَتَطَلَّب الـ operator يَعرِف صَراحَةً ما الَّذي يَتَرُكه لِلـ defaults |
| **#36** Output Provenance | الـ KPI «N/M visited» مَربوط بِالـ backend's `_build_completion_ratio` — لا fabricated count |
| **#38** Inspection Verdict | الـ Rule #82 يَفرِض «اتّساق ≠ اكتمال» على الـ wizard: 3-of-9 visited = إكتِمال جُزئيّ، لَيس إكتِمال |
| **#47** UI Exposure | الـ `visited_pages` field `audience: operator` — wizard يَكتُبها، لا UI input لِلـ operator يُحَدِّدها يَدَوياً |
| **#50** Workflow Gate Content | الـ ApprovalGate validator يَرفُض الـ CTA لَو ratio < 1 + unacknowledged — Rule #82 يُكَمِّل Rule #50 (الـ validator يَحرُس الـ content، #82 يَحرُس الـ scope) |
| **#58** Rule-system Self-Audit | **Rule #82 هو founding instance ثامِن لِـ Rule #58 في الـ Stage 2 sweep** — الـ 73 rule السابِقَة كانَت تَفحَص schema completeness، لا UX awareness completeness |
| **#67** Artifact Provenance | الـ `completion_ratio` في الـ manifest يَرتَبِط بِـ Rule #67's signed_hash — تَلاعُب بِالـ visited list بَعد التَوقيع يَكسِر الـ hash |
| **#70 + #71** Workflow Atomicity + Mutation Concurrency | الـ `recordVisit` يُمَرَّر عَبر الـ deep watcher → ordinary PATCH path (Rule #71 OCC) → flush() check before sign (Rule #70) — لا race-window |
| **#75** Cross-Stage Pin | الـ `vehicle_pin` (Rule #75) + `completion_ratio` (Rule #82) كِلاهُما في الـ manifest — كُلّ منهما يَحرُس بُعداً مُختَلِفاً (vehicle dependency vs operator authoring scope) |

#### F82 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F82 | Checkbox-only wizard sign (wizard لَه N authoring pages لَكِنّ sign endpoint يَفحَص فَقَط 3 mandatory + الـ N-3 الأُخرى تَنسلِب صامِتاً إلى الـ signed record كَ defaults؛ الـ readiness checklist يَعرِض ✅ على الـ 3 فَقَط، الـ operator يَظُنّ «وَقَّعتُ كامِلَة» وَ في الحَقيقَة وَقَّعَ skeleton؛ الـ certification reviewer يَرى تَوقيع شَرعيّ + يَفتَرِض أنّ كُلّ صَفحَة قَد رُوجِعَت؛ founding instance D-MIS-5 2026-06-04: `missions.py::_check_completeness` يَفحَص فَقَط `mission_type`/`launch_site`/`target_type`، الـ 5 صَفَحات `launch_setup`/`trajectory`/`environment`/`constraints`/`success_abort` يَتَجاهَلها — التَوقيع يَختِم على Sandbox defaults (`attitude=90°` لِلـ TBM، 0 abort triggers، لا miss_distance gate) دون أَيّ audit-visible signal؛ كُلّ rules 1-73 تَفحَص schema completeness، لا واحِدَة تَفحَص هَل المُشغِّل قَرَأ + قَبِلَ الـ implications؛ فِئَة كامِلَة (Operator Awareness / UX Provenance) خارِجَة عَن الـ rule system) | Rule #82 `SIMULATION_SCENARIO_AUTHORING_PAGES` constant (frozenset of 9 slugs، canonical taxonomy) + `SimulationScenarioDraft.visited_pages: Optional[List[str]]` (operator-tagged، validator يَرفُض unknown slugs + يُطَبِّع لِـ sorted-uniq) + `CompletionRatio` Pydantic schema (4 fields: visited + total + skipped + ratio) + `SignRequest.acknowledge_partial: bool = False` (explicit operator opt-in) + `_build_completion_ratio(draft)` helper + `sign_simulation_scenario` Rule #82 gate (422 + envelope مَع visited + skipped + ratio + remediation) + `SimulationScenarioSignManifest.completion_ratio` (Optional، frozen في signed_hash) + `manifest_version` bump 2 → 3 + audit row notes (`completion=N/total skipped=[...] acknowledged=<bool>`) + frontend `useSimulationScenarioStore::recordVisit` + `completionRatio` computed + `signDraftServer(summary, acknowledgePartial)` 2nd arg + central `watch(route.meta.wizardSlug)` في `MissionWizardLayout` (Rule #23 single source) + `<MissionCompletionMeter>` Vue component (progress bar + skipped pages list + acknowledgement checkbox) + Page 2.10 ApprovalGate validator (Rule #50 — refuses CTA on partial + unacknowledged) + 16 backend wire tests (`test_missions_completion_ratio.py`) + 5 useSimulationScenarioStore Rule #82 mount tests + 6 `<MissionCompletionMeter>` mount tests (`web/src/components/verify/__tests__/MissionCompletionMeter.spec.ts`: full ratio + partial ratio + checkbox emit + controlled prop + disabled state + a11y progressbar) + 9 CI gate unit tests (`tools/check_completion_ratio_transparency.py` + `tools/tests/test_check_completion_ratio_transparency.py`) + `docs/system/COMPLETION_RATIO_REGISTRY.yaml` (4 entries: mission-sign wired + vehicle-sign + gnc-sign pending → J-R7.RULE82.WIDER-SWEEP + mission-lock exempt) + Rule #14 schema parity entry (CompletionRatio pair) + Pattern References (founding implementation + tests + Rule cross-references) |

#### السُؤال 74 في الـ checklist

**Completion-Ratio Transparency (Rule #82)** — هَل أَيّ wizard sign-off في DAL ≥ B لَه N authoring pages بِدون `visited_pages` tracking على الـ draft + `acknowledge_partial` field على الـ sign request + `completion_ratio` projection في الـ signed manifest؟ هَل الـ `visited_pages` validator يَرفُض slugs خارِج الـ canonical taxonomy (Rule #14 + Rule #62)؟ هَل الـ sign endpoint يَرفُض partial sign بِـ HTTP 422 + Rule #82 envelope (`visited` + `skipped` + `total` + `ratio` + `remediation`) لَو `ratio < 1.0` AND `!acknowledge_partial`؟ هَل الـ `completion_ratio` في الـ signed_hash (frozen، لا تَلاعُب)؟ هَل الـ audit row يَحوي `completion=N/total skipped=[...] acknowledged=<bool>`؟ هَل الـ wizard layout يَستَخدِم central `watch(route.meta.wizardSlug)` لِـ `recordVisit` (Rule #23 — single source بَدَل N per-page mounts)؟ هَل `<MissionCompletionMeter>` (أَو ما يُكافِئه) mounted قَبل الـ ApprovalGate في الـ review page؟ هَل الـ ApprovalGate `validator` prop يَحرُس الـ CTA (Rule #50)؟ السُؤال الحاسِم: «لَو المُشغِّل زار 3 مِن 9 صَفَحات وَ ضَغَطَ Sign، هَل النِظام يَكشِف الـ scope الفِعليّ لِلتَأليف، أَم يُوَقِّع silently على skeleton؟»

---
