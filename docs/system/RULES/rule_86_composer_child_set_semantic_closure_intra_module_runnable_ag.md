> Rule #86 — Composer Child-Set Semantic Closure (Intra-Module Runnable Agreement)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #86 — Composer Child-Set Semantic Closure (Intra-Module Runnable Agreement)

> أُسِّسَت **2026-06-05** بَعد المُستَخدِم اكتَشَفَ D6 — Composer Child-Set Drift: «`CHAIN_CHILD_BACKENDS` يَحوي offline post-flight smoothers». الـ `gnc_config.py:643-650` يُعَرِّف `CHAIN_CHILD_BACKENDS = frozenset({ekf15, ekf22, ukf15, ckf15, factor-graph, mht})` بَينَما `gnc_factories.py:351-361::NAV_NON_RUNNABLE_REASON` يَنُصّ صَراحَةً أنّ `factor-graph` هو "Offline post-flight batch smoother — not a real-time nav backend" وَ`mht` هو "Target tracker that feeds guidance — not a standalone nav backend". الـ chain composer arbiter بِالتَصميم يُجَمِّع real-time tick-by-tick estimators — admission `factor-graph` كَ child يَعني أنّ الـ chain runtime wrapper سَيَستَدعي `factor_graph.predict(imu, dt)` 100 Hz ضِدّ class تُعَرِّض فَقَط `solve(full_trajectory)` (الـ factor graph يَنتَظِر full sensor history، لا يَستَطيع per-tick update).
>
> الـ catastrophic scenario: مُهَندِس يَكتُب draft عَبر API direct (يَتَجاوَز الـ wizard) بِـ `navigation.chain.stages = [{backend: "ekf15", phase: "boost"}, {backend: "factor-graph", phase: "terminal"}]` — الـ Pydantic يَقبَل (الـ `NavigationChainStage._reject_unknown_child` يَفحَص الـ id ضِدّ `CHAIN_CHILD_BACKENDS` الَّتي كانَت تَحوي `factor-graph`)، الـ /validate يَردّ `valid: true`، الـ operator يُوَقِّع. عِندَ تَشغيل الـ C++ chain wrapper (J-12.5(b)، pending): runtime crash على أَوَّل tick أَو silent garbage output (الـ factor graph يُرجِع NaN لِأنَّ الـ trajectory partial). كُلّ rules 1-84 «خَضراء» — Rule #14 (no cross-language drift)، Rule #18 (Vehicle ↔ controller physics-architecture مُتَوافِق على primary backend)، Rule #84 (الـ chain itself مُسَجَّل كَ non-runnable في NAV_NON_RUNNABLE_REASON كَ "WIP: composer recorded server-side; C++ runner wrapper pending" — الـ Rule #84 يَكشِف ادّعاء `chain` كَ primary nav backend). لَكِنّ لا rule تَفحَص **intra-module agreement** بَين الـ registry (NAV_NON_RUNNABLE_REASON) وَ الـ composer (CHAIN_CHILD_BACKENDS) لِلـ **children list**.
>
> الـ rules السابِقَة تَحرُس **inter-module** و **inter-endpoint** و **inter-language**:
> - **Rule #14** (cross-language): TS ↔ Python field parity
> - **Rule #18** (physics-architecture): Vehicle ↔ controller compatibility
> - **Rule #84** (cross-endpoint): pre-flight ↔ runtime endpoint agreement
> - **Rule #23** (single source of truth): cross-module no copy-paste
>
> Rule #86 يُغلِق الفَجوَة: كُلّ composer class الَّذي يُعَرِّف `<NAME>_CHILD_BACKENDS` frozenset يَجِب أن يَكون subset مِن الـ runtime `RUNNABLE_*_BACKENDS` mirror الَّذي الـ composer سَيَدفَع dispatch ضِدّه — لِأنّ الـ composer real-time tick-by-tick consumer، وَ admission non-runnable child يَعني crash على dispatch أَوّل tick. الـ founding instance D6 = ثالِث founding instance لِـ Rule #58 في 2026-06-05 (post-D2/D3/D4/F-EXPERT-1/D5 cascade)، يُكَمِّل الـ converse-discovery pattern عَلى مُستَوى **intra-module registry ↔ composer agreement**.

#### القاعِدَة في سَطر واحِد

> **«كُلّ composer class في DAL ≥ B الَّذي يُعَرِّف `<NAME>_CHILD_BACKENDS` frozenset (real-time arbiter لِـ sibling implementations مِن نَفس الـ interface — مَثَلاً `EstimatorChain` ↔ `RUNNABLE_NAVIGATION_BACKENDS`) يَجِب أن يَكون الـ child set **strict subset** مِن الـ runtime `RUNNABLE_*_BACKENDS` mirror الَّذي الـ composer سَيَدفَع dispatch ضِدّه (real-time consumer ⇒ children real-time). الـ exemptions يَجِب أن تُسَجَّل صَراحَةً في `docs/system/COMPOSER_CHILD_SETS.yaml::exemptions` مَع `rationale` (لِماذا الـ child يَستَطيع الـ dispatch contract رَغم عَدَم وُجوده في الـ runtime set) + `tracker` (MOCK_DEBT id) + `remove_by_session` (Rule #11 closure discipline). الـ `tools/check_composer_child_set_closure.py` CI gate يَفرِض الـ 3-layer closure: (1) YAML children mirrors runtime frozenset، (2) strict subset ضِدّ runnable mirror، (3) D6 anti-pattern leak check (يَكشِف non-runnable id literals في الـ composer source — الـ founding offender كانَ الـ literal string `"factor-graph"` داخِل `CHAIN_CHILD_BACKENDS` body).»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Composer class جَديد في DAL ≥ B يُعَرِّف `<NAME>_CHILD_BACKENDS` frozenset | entry إلزاميّ في `COMPOSER_CHILD_SETS.yaml` مَع: `id` + `status: enforced\|deferred` + `composer: {file, class, validator_attribute, child_set_constant, child_set_file}` + `children: [list]` + `runnable_mirror: {file, constant}` + `closure_check: {enforce: subset\|subset_with_exemptions, exemptions: []}` + `founding_session` + `founding_fault` |
| Status `enforced` بِـ `closure_check.enforce: subset` | كُلّ id في `children` يَجِب أن يَكون في الـ runnable mirror frozenset (loaded عَبر importlib كَ ground-truth). الـ YAML `children` يَجِب أن يَكون exact mirror لِلـ composer's runtime frozenset (لا drift). لا non-runnable id literal في الـ composer source body (الـ founding D6 anti-pattern) |
| Status `enforced` بِـ `closure_check.enforce: subset_with_exemptions` | كُلّ id في `children` إِمّا في الـ runnable mirror OR في `exemptions[]` مَع 4 حُقول إلزاميَّة: `id` + `rationale` + `tracker` (MOCK_DEBT id) + `remove_by_session` (Rule #11 closure discipline) |
| Status `deferred` | يَتَطَلَّب `tracker` (MOCK_DEBT id) + `remove_by_session: J-RX.Y.Z` صَريح + الـ Rule #60 deadline registry يَتَلَقّى entry مُقابِل |

#### الـ 3 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: composer يَحوي non-runnable id literal (founding D6 instance)
# gnc_config.py:643-650
CHAIN_CHILD_BACKENDS: frozenset[str] = frozenset({
    "ekf15", "ekf22", "ukf15", "ckf15",
    "factor-graph",   # ← offline post-flight smoother — NOT real-time
    "mht",            # ← target tracker — NOT vehicle-state
})
# gnc_factories.py:351-361
NAV_NON_RUNNABLE_REASON = {
    "factor-graph": "Offline post-flight batch smoother — not a real-time nav backend.",
    "mht":          "Target tracker that feeds guidance — not a standalone nav backend.",
    "chain":        "WIP: composer recorded server-side; C++ runner wrapper pending",
}
# ↑ الـ chain composer real-time + الـ 2 children NOT real-time = crash على dispatch

# ❌ النَمَط 2: composer child set بِدون runtime mirror cross-check
# Pseudo code — لا closure invariant:
CHAIN_CHILD_BACKENDS = frozenset({...})  # ← hand-written، لا relationship مَع RUNNABLE_*
# ↓ الـ مُهَندِس يُضيف "ekf26" إلى الـ chain لَكِنّ يَنسَى تَسجيله في RUNNABLE_NAVIGATION_BACKENDS
# ↓ الـ Pydantic يَقبَل الـ chain، الـ C++ wrapper يَفشَل عَلى dispatch

# ❌ النَمَط 3: exemption بِدون rationale + tracker (Rule #11 violation)
# COMPOSER_CHILD_SETS.yaml
exemptions:
  - id: factor-graph  # ← لِماذا exempt؟ لا rationale، لا tracker، لا remove_by_session
# ← silent debt، الـ exemption يُنسَى، الـ closure invariant يَنحَرِف
```

#### الـ 3 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: strict subset — composer children ⊆ runnable mirror
# gnc_config.py post-J-D6.RULE86.1
CHAIN_CHILD_BACKENDS: frozenset[str] = frozenset({
    "ekf15", "ekf22", "ukf15", "ckf15",  # ← الـ 4 real-time vehicle-state estimators
})
# 3 contract requirements (Rule #86):
#   (1) real-time — produces state estimate every tick (1-100 Hz)
#   (2) vehicle-state — estimates missile pos/vel/att, NOT target (mht's job)
#   (3) standalone — accepts sensor inputs, returns state, without depending on
#       another estimator's output (factor-graph needs full sensor history)
# All 4 children are in RUNNABLE_NAVIGATION_BACKENDS — strict subset closure ✅

# ✅ النَمَط 2: subset_with_exemptions — child outside runtime mirror مَع justification
# COMPOSER_CHILD_SETS.yaml (hypothetical future composer)
- id: design_time_replay_chain
  status: enforced
  composer:
    file: py_glue/m13_py/server/design_replay.py
    class: ReplayChainStage
    child_set_constant: REPLAY_CHAIN_CHILDREN
    child_set_file: py_glue/m13_py/server/design_replay.py
  children: [ekf15, ekf22, factor-graph]
  runnable_mirror:
    file: py_glue/m13_py/server/gnc_factories.py
    constant: RUNNABLE_NAVIGATION_BACKENDS
  closure_check:
    enforce: subset_with_exemptions
    exemptions:
      - id: factor-graph
        rationale: |
          design_time_replay_chain is a post-flight analysis composer that
          DOES feed full trajectories to its children (not per-tick). The
          factor-graph contract (`solve(full_trajectory)`) is honored. The
          chain CAN admit factor-graph because the dispatch path is NOT
          real-time — it's a batch replay against recorded MCAP data.
        tracker: MOCK_DEBT::design-time-replay-chain-pending
        remove_by_session: J-DESIGN-REPLAY.1
  founding_session: J-DESIGN-REPLAY.1
  founding_fault: F86

# ✅ النَمَط 3: deferred — known gap مَع tracker
- id: phase_driven_guidance
  status: deferred
  composer:
    file: py_glue/m13_py/server/gnc_factories.py
    class: PhaseDrivenGuidance
    # (no documented frozenset yet — dispatch happens per-child at runtime
    # via build_guidance_backend, which is Rule #84 territory)
    child_set_constant: null
    child_set_file: null
  children: []
  runnable_mirror:
    file: py_glue/m13_py/server/gnc_factories.py
    constant: RUNNABLE_GUIDANCE_BACKENDS
  closure_check:
    enforce: subset
    exemptions: []
  tracker: MOCK_DEBT::phase-driven-guidance-explicit-child-set-pending
  remove_by_session: J-PHASE-GUIDANCE-CHILDREN.1
  founding_session: J-D6.RULE86.1
  founding_fault: F86
  notes: |
    PhaseDrivenGuidance currently accepts a list of inner backend ids and
    delegates to build_guidance_backend for each — the runnable check happens
    per-child at runtime (Rule #84). When the composer publishes a documented
    PHASE_GUIDANCE_CHILD_BACKENDS frozenset, promote to enforced.
```

#### Pattern Reference

- **Composer flagship (post-J-D6.RULE86.1)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_config.py::CHAIN_CHILD_BACKENDS` — 4-entry strict subset of `RUNNABLE_NAVIGATION_BACKENDS` + extensive docstring explaining the 3 contract requirements + cross-reference to Rule #86 + the founding D6 history
- **Runtime mirror SSOT**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_factories.py::RUNNABLE_NAVIGATION_BACKENDS` + `NAV_NON_RUNNABLE_REASON` (the registry that, in tandem, defines the runtime-runnable subset of the catalog enum)
- **Pydantic validator that enforces the child set**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_config.py::NavigationChainStage._reject_unknown_child` — rejects with `ValueError("backend '{id}' not allowed as a chain child; valid children: {sorted(CHAIN_CHILD_BACKENDS)}")` BEFORE the bytes reach the would-be C++ chain wrapper
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_composer_child_set_closure.py` — 3-layer closure (YAML mirror + strict subset + D6 leak check) + 11 unit tests in `@/home/yoga/FULL/m13/tools/tests/test_check_composer_child_set_closure.py` (Rule #59 compliance)
- **Registry**: `@/home/yoga/FULL/m13/docs/system/COMPOSER_CHILD_SETS.yaml` — schema versioned + taxonomy block (Rule #62) + 1 founding entry (`chain_navigation`)
- **Wire-level D6 regression suite**: `@/home/yoga/FULL/m13/py_glue/tests/test_chain_child_set_closure_d6.py` — 17 tests covering: Rule #86 invariant + post-D6 membership pin + D6 founding offenders rejected + 4 valid children accepted + 5 excluded backends matrix + full-config integration
- **Anti-pattern reference الحَيّ (الَّذي أَسَّسَ القاعِدَة)**: `gnc_config.py::CHAIN_CHILD_BACKENDS` قَبل J-D6.RULE86.1 — كانَ `frozenset({ekf15, ekf22, ukf15, ckf15, factor-graph, mht})` رَغم وُجود الـ 2 المَحذوفَيْن في `NAV_NON_RUNNABLE_REASON` كَ غَير-real-time. الـ Pydantic كانَ يَقبَل، الـ C++ chain wrapper (pending) كانَ سَيَنفجِر عَلى dispatch.

#### Scope

تَنطَبِق على:
- كُلّ composer class في DAL ≥ B (`py_glue/m13_py/server/*.py`) الَّذي يُعَرِّف `<NAME>_CHILD_BACKENDS` frozenset لِأَطفال يَدفَع dispatch ضِدّهم real-time
- `gnc_config.py::CHAIN_CHILD_BACKENDS` (EstimatorChain) — الـ founding instance
- Future composers (وَ مُجَدوَلَة في الـ COMPOSER_CHILD_SETS.yaml comments): `PhaseDrivenGuidance` (إذا/عِندَما يَنشُر child set مُوَثَّق)، `composite` control backend (إذا لانَدَ)، أَيّ class arbiter جَديد بَين sibling implementations

لا تَنطَبِق على:
- Composers يُقَبَلون list مِن backend ids + يُفَوِّضون لِـ `build_*_backend(name)` لِكُلّ id (الـ runnable check يَحدُث per-child في runtime — Rule #84 territory، لَيس Rule #86)
- Classes تَتَلَقّى single backend (لَيس composer)
- Read-only registries بِدون runtime dispatch
- DAL D pure UI surfaces
- Test fixtures + generated code

#### Enforcement (الحالة 2026-06-05)

- **CI gate** ✅ مَبنيّ J-D6.RULE86.1 — `tools/check_composer_child_set_closure.py` (يَفرِض الـ 3-layer closure: YAML mirror + strict subset + D6 leak check، blocking في `.github/workflows/test.yml`)
- **Registry** ✅ مَبنيّ — `docs/system/COMPOSER_CHILD_SETS.yaml` (1 founding entry `chain_navigation`، schema versioned + taxonomy block)
- **Gate unit tests** ✅ — 11 tests في `tools/tests/test_check_composer_child_set_closure.py` (Rule #59 compliance: 5 negative + 1 positive + 2 exemption + 1 edge + 1 live-repo + 1 helper)
- **Wire-level tests** ✅ — 17 tests في `py_glue/tests/test_chain_child_set_closure_d6.py` (cover الـ Rule #86 invariant + post-D6 membership pin + D6 founding offenders rejected + 4 valid children accepted + 5 excluded backends matrix + full-config integration)
- **Blocking-from-day-one**: الـ founding shipped clean (1 entry ✅، 11+17 tests خَضراء، 0 legacy debt في `MOCK_DEBT.yaml::composer_child_set_closure` لِأنّ النَمَط مُتَقَيِّد بِـ 1 instance مُغلَق)
- **مُؤَجَّل لِـ J-R7.RULE86.WIDER-SWEEP** (~3h): فَحص باقي composer-like patterns في الـ codebase (`PhaseDrivenGuidance` ↔ guidance backends، أَيّ class arbiter جَديد) لِكَشف intra-module closure violations إضافيَّة وَ تَسجيلهم كَ enforced/deferred. مُتَوَقَّع الـ scope الحاليّ مَحدود (`PhaseDrivenGuidance` لا يُعَرِّف explicit frozenset حالياً، delegate per-child via build_guidance_backend → Rule #84 territory)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #86 |
|---|---|
| **#14** Schema parity (TS ↔ Python) | #14 يَحرُس cross-language، #86 يَحرُس intra-module داخِل Python (registry ↔ composer agreement). الاثنان مَعاً يُغَطّيان الـ 2-D consistency matrix |
| **#18** Physics-architecture coupling | #18 يَحرُس Vehicle ↔ controller compatibility (primary picker). #86 يَحرُس composer ↔ children compatibility (compositional picker). الاثنان مَعاً يَضمَنان semantic agreement عَلى المُستَوى الـ primary + الـ compositional |
| **#23** Reusability (single source of truth) | الـ runnable mirror SSOT في الـ runtime module + الـ composer يَستَورِد منه (الـ Rule #86 invariant الأَساسيّ — `from .gnc_factories import RUNNABLE_NAVIGATION_BACKENDS` لَو الـ composer يَريد derive children مِن الـ mirror programmatically) |
| **#84** Endpoint dispatch consistency | #84 يَحرُس cross-endpoint agreement على ما هو runnable (الـ primary picker). #86 يَحرُس intra-module agreement على ما هو runnable كَ child (الـ composer picker). الـ 2 rules مَعاً يَحرُسان الـ runnable subset عَبر inter-endpoint AND intra-module boundaries |
| **#11** Session Closure | الـ `deferred` entries + الـ `subset_with_exemptions` exemptions تَتَطَلَّب `tracker` + `remove_by_session` — لا silent debt |
| **#58** Rule-system self-audit | **Rule #86 هو founding instance ثانٍ-عَشَر لِـ Rule #58** (post-D2 + D3 + D4 + F-EXPERT-1 + D5 + D6 cascade) — يُكَمِّل الـ converse-discovery pattern عَلى مُستَوى intra-module agreement. الـ pattern الـ hierarchical: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #86 يَفتَرِض «الـ composer child set يَتَّسِق مَع registry» — هذا الافتِراض نَفسه يَحتاج حِراسَة |
| **#59** Test-the-tester | الـ gate لَه 11 unit tests (تَجاوُز الـ 5 الإلزاميَّة) |
| **#60** Advisory sunset | غَير مَطلوب — الـ gate blocking from day one (1 entry ✅) |
| **#62** Registry taxonomy | الـ `COMPOSER_CHILD_SETS.yaml` يَحوي `schema_version: 1` + `taxonomy: {status: [enforced, deferred], closure_check: [subset, subset_with_exemptions]}` block — مُتَّسِق مَع schema discipline |
| **#82** Completion-Ratio Transparency | الـ Rule #82 يَحرُس operator-awareness (هَل المُشَغِّل قَرَأ كُلّ pages؟)، الـ Rule #86 يَحرُس technical agreement (هَل الـ composer + الـ registry مُتَّفِقان عَلى ما هو runnable كَ child؟). الاثنان مَعاً يُحَصِّنان الـ sign-off chain |

#### F86 fault class

اِنظُر الـ summary table في `### Hidden Fault Classes Summary` أَدناه — Rule #86 يَحرُس الـ **Composer child-set semantic violation** (composer class يَحوي frozenset يَنُصّ على الـ backends المَقبولَة كَ أَطفال، لَكِنّ الـ frozenset يَحوي ids مُسَجَّلَة كَ غَير-real-time في الـ registry السِيَامَيَّة — الـ Pydantic يَقبَل، الـ runtime wrapper يَنفجِر عَلى dispatch؛ الـ founding instance D6 2026-06-05).

#### السُؤال 77 في الـ checklist

**Composer Child-Set Semantic Closure (Rule #86)** — هَل أَيّ composer class في DAL ≥ B (`py_glue/m13_py/server/*.py`) يُعَرِّف `<NAME>_CHILD_BACKENDS` frozenset لِأَطفال يَدفَع dispatch ضِدّهم real-time بِدون entry في `docs/system/COMPOSER_CHILD_SETS.yaml`؟ هَل أَيّ entry بِـ `status: enforced` + `closure_check.enforce: subset` يَحوي id في `children` لَيس في الـ runnable mirror frozenset (loaded عَبر importlib كَ ground-truth)؟ هَل الـ YAML `children` exact mirror لِلـ composer's runtime frozenset (لا drift)؟ هَل أَيّ composer source body يَحوي non-runnable id كَ string literal (الـ founding D6 anti-pattern)؟ هَل أَيّ `closure_check.enforce: subset_with_exemptions` entry يَحوي exemption بِدون 4 حُقول إلزاميَّة (`id` + `rationale` + `tracker` + `remove_by_session`)؟ هَل أَيّ `status: deferred` entry بِدون `tracker` + `remove_by_session` (Rule #11 violation)؟ هَل `tools/check_composer_child_set_closure.py` يَجتاز في الـ CI؟ هَل أَيّ test fixture في `test_chain_child_set_closure_d6.py` لِلـ D6 catastrophic scenario يَكشِف pre-fix Pydantic-accepts vs post-fix Pydantic-rejects فَرق؟ السُؤال الحاسِم: «لَو شَخص هَنى `factor-graph` في `chain.stages[].backend` عَبر curl، هَل الـ Pydantic يَرفُضه قَبل reach، أَم الـ C++ wrapper يَنفجِر بَعد dispatch؟»

#### السياق التاريخيّ — لِماذا الآن؟

- المُستَخدِم اكتَشَفَ (2026-06-05) D6 — Composer Child-Set Drift في فَحص deep `gnc_config.py::CHAIN_CHILD_BACKENDS` vs `gnc_factories.py::NAV_NON_RUNNABLE_REASON`: الـ `factor-graph` + `mht` كانا في الـ child set رَغم وُجودهما في الـ non-runnable reason map. الـ scenario كارثيّ لِأنّ:
 - الـ Pydantic يَقبَل الـ chain payload مَع الـ 2 (الـ child set يَحويهما)
 - الـ /validate يَردّ `valid: true + isReady: true`
 - الـ /runs يَردّ 422 بِالـ Rule #84 dispatch check (الـ chain primary backend non-runnable) — لَكِنّ هذا يَكشِف الـ chain id فَقَط، لا الـ children
 - **عِندَ تَشغيل الـ C++ chain wrapper (J-12.5(b)، pending)** كانَ سَيُحاوِل dispatch `factor_graph.predict(imu, dt)` ضِدّ class تُعَرِّض فَقَط `solve(full_trajectory)` → runtime crash أَو silent NaN على أَوَّل tick
- المُستَخدِم سَأَل: «اشرح»، شَرَحتُ، ثُمّ طَلَبَ «نفذ الحل الجذري والصحيح والمتوافق»
- الإصلاح خَمسيّ:
 1. **Composer fix**: حَذف `factor-graph` + `mht` مِن `CHAIN_CHILD_BACKENDS` + docstring مُوَسَّع يَشرَح الـ 3 contract requirements (real-time + vehicle-state + standalone) + cross-reference Rule #86 + the founding D6 history
 2. **Registry**: `docs/system/COMPOSER_CHILD_SETS.yaml` جَديد مَع founding entry `chain_navigation` + schema versioned + taxonomy block
 3. **CI gate**: `tools/check_composer_child_set_closure.py` يَفرِض الـ 3-layer closure (YAML mirror + strict subset + D6 leak check) — 460 سَطر بِالكامِل
 4. **Gate tests**: 11 unit tests Rule #59 compliance — 5 negative + 1 positive + 2 exemption + 1 edge + 1 live-repo + 1 helper
 5. **Wire-level regression**: 17 tests في `test_chain_child_set_closure_d6.py` — cover الـ Rule #86 invariant + post-D6 membership pin + D6 founding offenders rejected + 4 valid children accepted + 5 excluded backends matrix + integration
- Rule #86 هو **founding instance ثانٍ-عَشَر لِـ Rule #58 في الـ post-Stage-2 cascade** (cascade الكامِل: F66 durability → F67 provenance → F68 integrity → F70 sign atomicity → F71 mutation concurrency → F72 approximation regime coverage → F73 run-result identity → F82 operator awareness → F83 semantic vs structural reach → F84 cross-endpoint dispatch agreement → F85 visual-physics identity decoupling → **F86 composer child-set semantic violation**):
 - الـ pattern: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #86 يَفتَرِض «الـ composer child set يَتَّسِق مَع registry» — هذا الافتِراض نَفسه يَحتاج حِراسَة
- الالتِزام الحاليّ: 1 founding entry ✅ (post-J-D6.RULE86.1)، 11 gate tests + 17 wire-level tests = 28 tests خَضراء، الـ D6 anti-pattern تَنفَجِر الآن في الـ Pydantic بَدَل الـ C++ runtime (لا تَصِل لِلـ wrapper أَبَداً). الـ wider sweep (`J-R7.RULE86.WIDER-SWEEP`) سَيُغَطّي composer-like patterns أُخرى في الـ codebase

---
