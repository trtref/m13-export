> Rule #83 — Semantic Audience Audit Discipline (Operator-Tagged = Execution Consumer)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #83 — Semantic Audience Audit Discipline (Operator-Tagged = Execution Consumer)

> أُسِّسَت **2026-06-05** بَعد فَحص عَميق D2 كَشَفَ أنّ `NavigationConfig.q` و `.r` (15-element EKF covariance diagonal + 6-element measurement diagonal) عَلَيهما `audience("operator")` وَ مُسَجَّلَتان في `UI_RUNTIME_REACH.yaml::gnc-ekf-qr-diag` كَ `status: wired` — رَغم أنّ:
>
> 1. الـ run-wire يَستَخدِم schema مُختَلِفَة (`NavigationParams.ekf_q_diag` بِـ 4 عَناصِر = process-noise spectral densities، لا covariance variances). الـ representations غَير قابِلَة لِلتَحويل (no faithful covariance ↔ density mapping).
> 2. الـ `useSimStore.startMockRun` **deliberately** لا يُمَرِّر `navigation.q/.r` (الـ comment block في الـ store يَشرَح: «routing q/r verbatim made every run 422»).
> 3. الـ regression guard `web/src/stores/__tests__/gnc_param_wireup.spec.ts` يَتَأَكَّد صَراحَةً: «The covariance diagonal must NOT have leaked into the run-wire».
> 4. الـ default seed كانَ يَحوي 6 أَصفار في bias states (singular Q لَو نُفِّذَ — الـ Kalman gain على bias subspace يَنهار).
> 5. الـ Ed25519-signed YAML على Page 3.7 يَحوي الـ q/r، الـ certification reviewer يَفتَرِض أنّها قَرارات تَصميميَّة فِعليَّة.
>
> الـ 82 قاعِدَة كُلُّها فاتَتها هذه الفَجوَة:
>
> - **Rule #16** (Runtime Reachability) يَفحَص «هَل الـ field لَه consumer؟» — الـ q لَها 3 consumers (persist + display + signature). يَعتَبِرها `wired`.
> - **Rule #14** (Schema Parity) يَفحَص أنّ الـ TS interface يُطابِق الـ Pydantic — مُؤَكَّد، الاثنان عِندَهما `q: List[float]`.
> - **Rule #47** (UI Exposure / Audience) يَفحَص وُجود الـ `audience` tag وَ شُروطه (Vue input + ModifiedBadge + UI_RUNTIME_REACH entry). كُلُّها مُحَقَّقَة بَنيَوياً.
> - **Rule #79** (Opaque Field) يَفحَص `Dict[str, Any]` — الـ `q: List[float]` typed، لا تَنطَبِق.
>
> **الفَجوَة الفِئَويَّة**: الـ 82 قاعِدَة تَفحَص **structural reachability** (هَل الـ wire مَوصول؟ هَل الـ schemas مُتَّفِقَة؟). **لا قاعِدَة تَفحَص semantic execution** (هَل الـ data الَّتي تَمُرّ في الـ wire تُحَوَّل إلى decision يُؤَثِّر على الـ runtime؟). الـ `audience("operator")` يَعني ضِمنياً «المُشَغِّل يَتَّخِذ قَرار يُؤَثِّر على الـ flight». في حالَة `q/r`، الـ معنى مَكسور: المُشَغِّل يُعَدِّل رَقَماً لا أَثَر لَه على أَيّ tick.
>
> Rule #83 يُغلِق الفَجوَة. هي مُكَمِّلَة لِـ Rule #47 (الَّتي تَحرُس الـ structural conditions لِلـ tag) — Rule #83 تَحرُس **الـ semantic correctness لِلـ tag نَفسه**.

#### القاعِدَة في سَطر واحِد

> **«كُلّ Pydantic field بِـ `audience("operator")` يَجِب أن يَكون لَه **execution consumer**: قِيمَة الـ field تَمُرّ مِن الـ wire (إِمّا `RunRequest` POST body، أَو pybind binding، أَو `ClosedLoopRunner::tick` input parameter) إلى decision يُؤَثِّر على trajectory/control/navigation. الـ persist + display + signature consumers لا تَكفي وَحدها — لِأنّها لا تُحَوِّل القيمَة إلى flight behavior. الـ field الَّذي يَخزِنه الـ catalog لَكِنّ الـ runner لا يَستَهلِكه semantically يَجِب إِمّا (أ) تَغيير tag إلى `design_time` أَو `deprecated`، أَو (ب) تَوصيل الـ runtime consumer في نَفس الـ session، أَو (ج) entry في `MOCK_DEBT.yaml::semantic_audience_drift` مَع `remove_by_session` صَريح.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Pydantic field جَديد بِـ `audience("operator")` في DAL ≥ B run-time path | يَجِب tracing الـ value مِن الـ persist/Pydantic إلى ≥ 1 execution consumer (grep في `gnc_factories.py` + `app.py::run_sim` + `useSimStore::startMockRun` + `jihad_py_module.cpp` pybind + `closed_loop_runner.cpp::tick`). الـ persist + display + signature consumers لا تُحتَسَب |
| Field مَوجود بِـ `operator` لَكِنّ بِلا execution consumer | (أ) retag إلى `audience("design_time")` لَو الـ field مَقصود تَصميمياً، أَو (ب) retag إلى `audience("deprecated")` + MOCK_DEBT entry لَو يَنبَغي إزالَته، أَو (ج) أَضِف execution consumer (wiring) في نَفس الـ commit |
| Field بِـ `operator` يَدخُل الـ wire لَكِنّ الـ runner يَتَجاهَله | entry في `MOCK_DEBT.yaml::semantic_audience_drift` مَع `remove_by_session` (الـ wire-up الفِعليّ مُجَدوَل) |
| ادّعاء «session complete» تَلمِس Pydantic schema بِـ `operator`-tagged fields | الـ closure note يُؤَكِّد: «Rule #83: N operator-tagged fields scanned + كُلّها لَها execution consumer مُؤَكَّد بِالـ grep + 0 semantic-audience-drift entries جَديدَة» |

#### الـ 3 أَنماط مَحظورَة + مَسموحَة

```python
# ❌ النَمَط 1: operator-tagged + persist-only (founding D2 instance)
class NavigationConfig(StrictModel):
    q: List[float] = Field(default_factory=list, **audience("operator"))
    # consumers: gncDraftToYaml + SQLite persist + Ed25519 signature ONLY
    # NO consumer in gnc_factories / RunRequest / pybind / C++ tick

# ✅ النَمَط 1: retag إلى design_time (الـ صَحيح لِـ q/r)
class NavigationConfig(StrictModel):
    q: List[float] = Field(default_factory=list, **audience("design_time"))

# ❌ النَمَط 2: operator-tagged + wire forward + runner يَتَجاهَل
class GuidanceConfig(StrictModel):
    impact_angle_n2: Optional[float] = Field(
        None, ge=2.0, le=10.0, **audience("operator")
    )
    # يَدخُل RunRequest.guidance_params.impact_angle_n2
    # gnc_factories.build_guidance_backend يَستَلِمه
    # لَكِنّ ImpactAngleGuidance C++ class لا يَستَخدِمه (TODO comment)
    # → MOCK_DEBT entry إلزاميّ

# ✅ النَمَط 2: retag + entry في MOCK_DEBT (الـ صَحيح لِلـ stub consumer)
class GuidanceConfig(StrictModel):
    impact_angle_n2: Optional[float] = Field(
        None, ge=2.0, le=10.0, **audience("operator")
    )  # MOCK_DEBT::semantic-audience-impact-angle-n2-pending → J-...

# ❌ النَمَط 3: operator-tagged لَكِنّ الـ Vue UI يَعرِض read-only (operator لا يَستَطيع تَعديل)
class NavigationConfig(StrictModel):
    chain: Optional[NavigationChainConfig] = Field(None, **audience("operator"))
    # الـ Vue chain composer block deleted (2026-06-01)
    # operator لا يَستَطيع تَعديل chain — `operator` tag كاذِب

# ✅ النَمَط 3: retag إلى design_time + MOCK_DEBT لِلـ wire-up المُسَتَقبَليّ
class NavigationConfig(StrictModel):
    chain: Optional[NavigationChainConfig] = Field(None, **audience("design_time"))
    # → MOCK_DEBT::nav-chain-runner-pending (re-promote إلى operator
    #   عِندَ wire-up الـ C++ EstimatorChain runner)
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `q: List[float] = Field(..., **audience("operator"))` بِدون `useSimStore` forwarding | retag إلى `design_time` + شَرح في docstring | الـ tag يَدَّعي «operator يَتَّخِذ decision» — لَكِنّ الـ decision لا يَصِل الـ flight |
| Field operator-tagged بِـ Vue input مَوجود لَكِنّ runner يَستَخدِم default ثابِت | (أ) wire الـ runner، أَو (ب) retag، أَو (ج) MOCK_DEBT | الـ wizard knob = UI theatre، الـ test يَنجَح لِأنّ الـ default صَحيح صُدفَةً |
| Field بِـ `operator` + UI يَعرِض read-only badge | retag إلى `design_time` | الـ operator لا يَستَطيع التَعديل ⇒ لا يُمكِن أن يَكون عَلَيه decision |
| Field بِـ `operator` + Vue input ✅ + persist ✅ + signature ✅ + لا grep في `gnc_factories.py`/`app.py::run_sim`/`useSimStore` POST body | إِمّا wire-up أَو retag | الـ 3 شُروط الـ Rule #47 مُحَقَّقَة بَنيَوياً، لَكِنّ الـ semantic مَكسور |
| Default value لِـ operator-tagged orphan فيه قِيَم فيزيائياً مَعطوبَة (الـ q كانَت 6 أَصفار) | إصلاح الـ default إلى قِيَم مَعقولَة + retag | لَو الـ field يُوقَّع في الـ certification YAML، الـ reviewer يَفتَرِض أنّها قَرارات هَندَسيَّة |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_config.py::NavigationConfig.q` + `.r` + `.chain` (post-J-D2.RULE83.1) — retagged مِن `operator` إلى `design_time` مَع docstring يَشرَح الـ consumer graph + 6 zeros default replaced بِـ MEMS-tactical bias variances (1e-8 + 1e-12)
- **TS mirror**: `@/home/yoga/FULL/m13/web/src/types/gnc.ts::defaultNavigationSpec` + `NavigationSpec.q` docstring — يَذكُر Rule #83 founding + design_time tag
- **UI explainer**: `@/home/yoga/FULL/m13/web/src/views/stage3/Page32Navigation.vue` (filter-covariance-reference card) — يَذكُر `audience="design_time"` + Rule #47 + Rule #83 + الـ legacy `operator` lie
- **UI_RUNTIME_REACH entry**: `@/home/yoga/FULL/m13/docs/system/UI_RUNTIME_REACH.yaml::gnc-navigation-q-r-persist-design-reference` (status: design_time_only) + `gnc-navigation-chain-design-reference` (status: design_time_only)
- **Anti-pattern reference الحَيّ (الَّذي أَسَّسَ القاعِدَة)**: `gnc_config.NavigationConfig.q` قَبل J-D2.RULE83.1 — `audience("operator")` + default يَحوي 6 أَصفار + الـ `UI_RUNTIME_REACH.yaml::gnc-ekf-qr-diag` (الـ legacy entry) يَدَّعي `runtime_consumer` كاذِباً («forwards gnc.draft.navigation.q/.r as ekf_q_diag/ekf_r_diag») رَغم أنّ الـ store يَستَخدِم `navSpec.ekfQDiag` (حَقل مُنفَصِل) + الـ test الصَريح يَتَأَكَّد عَدَم التَسرُّب
- **Registry**: `@/home/yoga/FULL/m13/docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml` — 3 founding entries (`navigation_config_q` + `navigation_config_r` + `navigation_config_chain`)
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_semantic_audience.py` — يَفحَص كُلّ `operator`-tagged field في scope لَه ≥ 1 execution consumer (grep في `gnc_factories.py` + `app.py::run_sim` + `useSimStore::startMockRun` + `jihad_py_module.cpp` pybind binding signatures)

#### Scope

تَنطَبِق على كُلّ Pydantic field بِـ `audience("operator")` في:
- `py_glue/m13_py/server/gnc_config.py` (الـ founding scope — D2 يَنفَجِر هُنا)
- `py_glue/m13_py/server/schemas.py` (الـ run-wire schemas — `RunRequest`, `NavigationParams`, `ControlParams`, `GuidanceParams`)
- `py_glue/m13_py/server/vehicles.py` (vehicle drafts + sub-models)
- `py_glue/m13_py/server/missions.py` (mission drafts + sub-models)
- `py_glue/m13_py/server/burn.py` + `cert_pack.py` (sign-off paths)
- أَيّ `*_overrides.py` جَديد

الـ taxonomy of valid execution consumers (≥ 1 يَكفي):
1. **Run-wire forward**: الـ field يَدخُل `POST /api/runs` request body عَبر `useSimStore::startMockRun` (TS) + يُمَرَّر إلى Python `RunRequest`
2. **Factory consumption**: `gnc_factories.build_*_backend(name, params=...)` يَستَخدِم الـ value (لَيس فَقَط يَقبَله)
3. **App pipeline**: `app.py::run_sim` أَو `_build_full_simulator_from_request` يُحَوِّل الـ value إلى C++ struct
4. **Pybind binding**: `jihad_py_module.cpp` يُمَرِّر الـ value إلى C++ constructor / setter
5. **Tick body**: `closed_loop_runner.cpp::tick` أَو callees في `core_cpp/src/{nav,gnc,dynamics}/` يَستَهلِك الـ value في تَحَكُّم/تَنبُّؤ/قَرار

لا يُحتَسَب كَ execution consumer:
- SQLite/JSON persist (Rule #66 storage)
- Display rendering (Vue templates، YAML preview، Page 3.7 review)
- Signature inclusion (Ed25519 sign manifest — Rule #67)
- Audit logging (Rule #33)
- `/validate` endpoint (just shape-check، لا execution)

لا تَنطَبِق على:
- DAL D pure UI fields (theme، sidebar، dashboard render config) — لا يُتَوَقَّع منها flight impact
- Generated code (`*_generated.{py,hpp,ts,cpp}`)
- Test fixtures
- Fields بِـ `audience("expert")` أَو `audience("design_time")` أَو `audience("deprecated")` — الـ tag بِالفِعل يَعتَرِف بِالـ non-runtime semantic

#### Enforcement (حاجب منذ 2026-07-31)

- **`tools/check_semantic_audience.py --ratchet`** ✅ حاجب في CI: يجمّد
  هويات **349** error حالية وبصمتها في `RULE_ADVISORY_DEADLINES.yaml`.
  أي إضافة، أو تبديل دين قديم بدين جديد مع ثبات العدد، أو إصلاح بلا خفض
  موثق للخط الأساس في التغيير نفسه يفشل. `--report` تشخيص محلي فقط،
  و`--check` هو الوضع النهائي عند بلوغ الصفر:
 1. AST parse Pydantic models في scope (`gnc_config.py`، `schemas.py`، `vehicles.py`، `missions.py`، `burn.py`)
 2. لِكُلّ Field بِـ `audience("operator")`: استَخرِج اسم الحَقل (snake_case + الـ alias لَو مَوجود)
 3. grep الـ field name في الـ execution-consumer files:
 - `gnc_factories.py` (factory functions يَستَهلِكه)
 - `app.py::run_sim` + `_build_full_simulator_from_request`
 - `web/src/stores/useSimStore.ts::startMockRun` body (forward إلى POST /api/runs)
 - `py_glue/bindings/jihad_py_module.cpp` (pybind binding signatures)
 4. لَو 0 hits في الـ 4 → flag كَ orphan
 5. الـ orphan: يَجِب أن يَكون في `SEMANTIC_AUDIENCE_AUDIT.yaml::orphan` (مَع `proposed_retag` + `rationale`) أَو `MOCK_DEBT.yaml::semantic_audience_drift` (مَع `remove_by_session`)
- **`docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml`** ✅ — registry بِـ 3 founding entries (q + r + chain)
- **8 unit tests** `tools/tests/test_check_semantic_audience.py` (Rule #59 compliance): negative × 3 (orphan detected) + positive × 2 (wired execution consumer accepted) + allow-list × 1 (SEMANTIC_AUDIENCE_AUDIT entry honored) + MOCK_DEBT × 1 + live-repo smoke × 1
- **MOCK_DEBT entry** `semantic_audience_drift` kind (Rule #62 taxonomy extension): لِكُلّ field operator-tagged + execution wiring مُؤَجَّل
- **Rule #60**: الحالة `flipped` و`blocking_mode: ratchet` منذ
  2026-07-31؛ تاريخ 2026-07-15 محفوظ كموعد أصلي غير قابل لإعادة الكتابة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #83 |
|---|---|
| **#47** UI Exposure | #47 يَحرُس الـ structural conditions لِلـ `audience` tag (Vue input + ModifiedBadge + UI_RUNTIME_REACH entry). #83 يَحرُس الـ **semantic correctness** لِلـ tag نَفسه. الاثنان مَعاً = «الـ tag مَوضوع صَحيحاً + يَعكِس الفِعل الحَقيقيّ» |
| **#16** Runtime Reachability | #16 يَفحَص «هَل الـ field لَه consumer؟» (أَيّ نَوع consumer). #83 يَتَطَلَّب **execution consumer** بِالتَحديد (لَيس persist/display/signature) |
| **#13** Fail-Loud | #83 يَمنَع silent semantic drift — الـ field الَّذي يَدَّعي «operator يُؤَثِّر» لَكِنّه لا يُؤَثِّر = كَذِب صامِت في الـ taxonomy |
| **#15** Root-Cause | الـ founding incident D2 = symptom كَشَفَ semantic-vs-structural gap عام. #83 يَسُدّ الـ gap على كُلّ fields مُسَتَقبَلِيَّة |
| **#62** Registry Taxonomy | `semantic_audience_drift` kind جَديد في `MOCK_DEBT.yaml` taxonomy enum |
| **#58** Rule-system Self-Audit | **Rule #83 هو founding instance تاسِع لِـ Rule #58 (post-Stage-2 sweep)** — أَضافَ بُعد جَديد لِفَحص الـ rules نَفسها: الـ tag الصَحيح structurally لَكِنّ كاذِب semantically. الـ rule-system لَم تَكشِف هذا حَتّى الـ D2 deep inspection |
| **#67** Artifact Provenance | الـ q/r تَدخُل الـ signed YAML — Rule #67 يَفرِض الـ provenance، Rule #83 يَفرِض أنّ ما يُوَقَّع يَعكِس runtime decisions حَقيقيَّة |
| **#7** Mock Debt | `semantic_audience_drift` kind يَتَكامَل مَع `MOCK_DEBT.yaml` لِلـ pending wire-ups |

#### F83 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F83 | Semantic audience drift (Pydantic field بِـ `audience("operator")` يَجتاز كُلّ شُروط Rule #47 البَنيَويَّة — Vue input مَوجود + ModifiedBadge + UI_RUNTIME_REACH entry — وَ الـ Rule #16 يَعتَبِره `wired` لِأنّ لَه consumer (persist + display + signature)، لَكِنّ لا execution consumer يُحَوِّل الـ value إلى flight decision؛ المُشَغِّل يُعَدِّل الـ knob في الـ UI، يَرى تَأثيراً في الـ YAML preview وَ في الـ signed artifact، يَفتَرِض أنّ الـ knob يُؤَثِّر — لَكِنّ كُلّ run يَستَخدِم default ثابِت أَو schema مُنفَصِلَة؛ الـ certification reviewer يَقرَأ الـ signed YAML بَعد سَنَوات، يَرى الـ value، يَفتَرِض أنّها قَرار هَندَسيّ مَقصود، يُوَقِّع — لَكِنّ الـ value لَم يُؤَثِّر على أَيّ flight؛ الـ DO-178C §11.13 يَتَطَلَّب trace مِن كُلّ design parameter في الـ signed evidence إلى الـ runtime behavior — هُنا الـ trace مَكسور؛ الـ MIL-STD-882E §4.3.7 يَتَطَلَّب change-control على safety-critical parameters — لَكِنّ الـ change بِلا أَثَر، فَلِماذا الـ control؟؛ founding instance 2026-06-05 D2: `NavigationConfig.q + .r` 15+6 element covariance diagonal، `audience("operator")` تاريخياً، الـ run-wire يَستَخدِم `NavigationParams.ekf_q_diag` (schema مُنفَصِلَة بِـ 4 elements PSDs)، الـ `useSimStore` يَتَجاهَل q/r صَراحَةً (مَع test يَحرُسه)، الـ default يَحوي 6 أَصفار سُمّ فيزيائيّ (singular Q لَو نُفِّذَ)، الـ Ed25519-signed YAML يَحوي القِيَم لِلـ reviewer؛ الـ 82 قاعِدَة فاتَتها لِأنّ كُلُّها تَفحَص structural reach، لا semantic execution؛ فِئَة كامِلَة (semantic vs structural reach) خارِجَة عَن الـ rule system) | Rule #83 `tools/check_semantic_audience.py` (AST parse Pydantic models + grep field name في 4 execution-consumer files: gnc_factories.py + app.py::run_sim + useSimStore.ts::startMockRun + jihad_py_module.cpp pybind binding) + `docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml` (registry بِـ founding entries: navigation_config_q + navigation_config_r + navigation_config_chain، schema versioned + taxonomy block) + 8 unit tests `tools/tests/test_check_semantic_audience.py` (Rule #59 compliance) + `MOCK_DEBT.yaml::semantic_audience_drift` (kind جَديد لِلـ pending wire-ups مَع remove_by_session) + Pattern References (NavigationConfig.q/.r/.chain post-J-D2.RULE83.1 + default seed corrected from 6 zeros to MEMS-tactical bias variances + UI_RUNTIME_REACH entries split into `gnc-navigation-q-r-persist-design-reference` (design_time_only) و `gnc-ekf-qr-densities-runwire` (wired) + Page 3.2 explainer updated to cite Rule #83) + Rule #60 advisory deadline (flip_to_blocking_by 2026-07-15 بَعد wider sweep) + cross-reference Rules #13/#15/#16/#47/#58/#62/#67 |

> **حالة الحارس الحالية (تعلو الوصف التاريخي في صف F83):**
> `check_semantic_audience.py --ratchet` حاجب منذ 2026-07-31
> بخط أساس 349 وبموعد أصلي محفوظ؛ لم تعد البوابة advisory.

#### السُؤال 75 في الـ checklist

**Semantic Audience Audit (Rule #83)** — هَل أَيّ Pydantic field بِـ `audience("operator")` في DAL ≥ B run-time path (`gnc_config.py`، `schemas.py`، `vehicles.py`، `missions.py`، `burn.py`) بِدون execution consumer مُؤَكَّد بِالـ grep في أَحَد الـ 4 files (`gnc_factories.py` + `app.py::run_sim` + `useSimStore::startMockRun` + `jihad_py_module.cpp` pybind)؟ هَل الـ persist + display + signature consumers هي وَحدها (Rule #83 violation)؟ هَل أَيّ orphan operator-tagged field بِدون entry في `docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml` (مَع `proposed_retag` + `rationale`) أَو `MOCK_DEBT.yaml::semantic_audience_drift` (مَع `remove_by_session`)؟ هَل الـ field الـ orphan يَعرِض UI knob يَجعَل المُشَغِّل يَعتَقِد أنّه يُؤَثِّر بَينَما لا تَأثير له؟ هَل الـ default seed لِلـ orphan field فيزيائياً مَعقول (لا أَصفار سُمّ تَكسِر الـ runtime لَو فِعلاً وُصِلَ)؟ هَل الـ certification YAML الَّذي يَحوي الـ field يَعكِس runtime decisions حَقيقيَّة، أَم design references (design_time tag)؟ هَل `tools/check_semantic_audience.py` يَجتاز؟ هَل أَيّ entry في `SEMANTIC_AUDIENCE_AUDIT.yaml` تَجاوَزَت deadline (Rule #60 advisory sunset)؟ السُؤال الحاسِم: «لَو المُشَغِّل غَيَّرَ هذا الـ knob في الـ UI ثُمّ ضَغَطَ Run، هَل الـ trajectory تَتَغَيَّر؟ لَو لا — الـ tag كاذِب، يَحتاج retag.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-83` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

### تعديل سلطوي 2026-08-04 — operator ليس board consumer

تُنسخ أي صياغة أقدم تقول إن كل operator-tagged input يجب أن يصل إلى الطيران.
التدقيق يبدأ بـ`authority_domain`: design operator له simulation consumer
وبرهان must-not-change للـboard؛ release operator له package compiler؛ flight
operator له GCS OperationalMission prelaunch؛ board runtime له typed loader
وhot-path consumer. يفشل التدقيق عند وصول design field إلى GCS sign/board أو
ظهور operational target في Stage 2 أو استعمال Mission بلا qualifier.
