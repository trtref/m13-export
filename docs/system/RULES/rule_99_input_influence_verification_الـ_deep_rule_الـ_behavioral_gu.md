> Rule #99 — Input Influence Verification (الـ deep rule — الـ behavioral guarantee)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #99 — Input Influence Verification (الـ deep rule — الـ behavioral guarantee)

> أُسِّسَت **2026-06-08** في session **J-RULE-FIX-2026-06-08**. الـ founding question (المُستَخدِم، 2026-06-08): «هذه فجوات غير عادية نهائيا ما سببها ما القاعدة الخاطئة ما القاعدة الناقصة؟» إثر اكتِشاف 14 defect كُلُّها تَجتاز الـ 97 قاعِدَة السابِقَة + الـ structural Rule #98 (الَّتي أُسِّسَت لِلتَوّ في نَفس الـ session) لَكِنّها تَتَّفِق عَلى pattern واحِد: **الـ data flow ≠ الـ data effect**. الـ field يَدخُل الـ chain بِشَكل صَحيح هَيكَلِيّاً، لَكِنّ لا أَحَد يَستَخدِم قيمَته فِعلياً — الـ ctor يَقبَلها وَيَتَجاهَلها (نَمَط `set_schedule + stash + warn but compute ignores` في 5 controllers)، أَو يَخزِنها لِلـ display فَقَط، أَو يُمَرِّرها لِـ method تُسقِطها.
>
> الـ 97 rule السابِقَة كُلُّها تَفحَص شَكلاً مِن أَشكال **الـ presence / structure / form**:
> - هَل الـ field مَوجود؟ (#1، #10)
> - هَل مُتَّصِل؟ (#16، #47، #98)
> - هَل مَوصول بِالـ chain؟ (#67، #87)
> - هَل الـ schemas مُتَّفِقَة؟ (#14، #64)
> - هَل الـ provenance سَليمَة؟ (#67، #68، #92)
> - هَل الـ atomicity مَحفوظَة؟ (#70، #71)
> - هَل الـ test مَوجود؟ (#29، #59)
>
> **صِفر منها تَفحَص الـ behavioral effect**: هَل تَغيير الـ field الحَقيقيّ يُغَيِّر الـ output؟ الـ field يُمكِن أَن يَكون: مَوجود ✅ + مُتَّصِل ✅ + في الـ chain ✅ + الـ schemas مُتَّفِقَة ✅ + الـ provenance سَليمَة ✅ + الـ atomicity مَحفوظَة ✅ + الـ test مَوجود ✅ — **وَ مَع ذَلِك تَغييره صِفر delta**. الـ field cosmetic، يَكذِب عَلى المُشَغِّل + المُفَتِّش + النِظام نَفسه.
>
> هذه تاسِعَة-عَشَر founding instance لِـ Rule #58.

#### القاعِدَة في سَطر واحِد

> **«كُلّ catalog field أَو operator knob أَو runtime parameter يُعلَن في DAL ≥ B + يَدَّعي التَأثير على الـ physics/behavior يَجِب أَن يَكون لَه **differential test** مُسَجَّل في `docs/system/INPUT_INFLUENCE_REGISTRY.yaml` يُثبِت أَنّ تَغيير قيمَته (داخِل الـ envelope المُعلَن في Rule #32) يُنتِج delta مَقيس في output observable واحِد على الأَقَلّ (KPI، trajectory point، classification، أَو behavior flag). الـ default threshold: `|delta| / |baseline| > 0.01` (1%) لِـ scalar KPIs. الـ field الَّذي تَغييره صِفر delta = silent backdoor — يَتَنَكَّر كَ functional parameter بَينَما هو cosmetic optionality. الـ rule مُكَمِّلَة لِـ Rule #98 (structural) — الـ #99 يُؤَكِّد behavioral. الـ field المُعفى مِن الـ verification يُسَجَّل في `INPUT_INFLUENCE_ALLOW_LIST.yaml` مَع `audience: design_time \| display_only \| deprecated` + rationale.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Field جَديد بِـ `audience: operator` (Rule #47) في DAL ≥ B | يَجِب differential test مُسَجَّل في `INPUT_INFLUENCE_REGISTRY.yaml` مَع: `field` + `baseline_scenario` + `perturbed_value` + `observable_kpi` + `expected_delta_threshold` + `test_path` |
| Catalog asset جَديد (CSV column أَو YAML block) يَدَّعي التَأثير على الـ physics | نَفس المُتَطَلَّب — differential test يُثبِت أَنّ swap الـ value يُغَيِّر الـ trajectory أَو الـ KPI |
| الـ differential test pattern | (a) baseline run بِالـ default value، (b) perturbed run بِـ alternative value، (c) assert `|output_delta| / |output_baseline| > threshold` لِـ observable واحِد على الأَقَلّ. الـ tolerance: قابِلَة لِلتَخصيص per-field |
| Field مُعفى (design_time / display_only / deprecated) | entry في `INPUT_INFLUENCE_ALLOW_LIST.yaml` مَع `audience` + `rationale` + (إن مُؤَقَّت) `remove_by_session` |
| ادّعاء «session complete» تُضيف operator-tagged field أَو catalog asset | الـ closure note يُؤَكِّد: «Rule #99: differential test مُضاف، الـ measured delta = X% > threshold Y%» — أَو entry exemption مَع rationale |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: Field بِـ audience: operator + الـ ctor يَتَجاهَله (الـ founding pattern لِـ 5 controllers)
class PIDCascadeAutopilot:
    def set_schedule(self, schedule):
        self._stashed_schedule = schedule  # ← stash
        emit_warn_once("schedule stashed but not yet consumed")  # ← warn
    def compute(self, state):
        return self._static_gains * state  # ← الـ static gains فَقَط، الـ stash مُتَجاهَل
# Rule #99: differential test يَفشَل لِأنّ swap الـ schedule لا يُغَيِّر الـ output

# ❌ النَمَط 2: Catalog field يُقرَأ + يَدخُل الـ dataclass + الـ runtime لا يَستَخدِمه
# damping_coeffs.csv موجود ✅
# DampingCoefficients.cmq carries 110 cells ✅
# AerodynamicsModel ctor يَأخُذ cmq=None ❌ (الـ default الـ ضِمنيّ)
# Rule #98 يَكشِفه structurally
# Rule #99 يَكشِفه behaviorally (swap الـ Cmq من +2 إلى -10 → الـ apogee يَتَغَيَّر صِفر%)

# ❌ النَمَط 3: Field يَكتُب لِلـ display فَقَط (لا hot path consumption)
class RunResponse(BaseModel):
    measured_cep_m: float
    # Rule #98: consumer = response payload ✅
    # Rule #99: changing measured_cep_m mid-run = no effect (display only)
    # → Rule #99 يَفرِض allow-list entry: audience: display_only

# ❌ النَمَط 4: differential test ضَعيف (يَستَخدِم same input مَرَّتَيْن)
def test_pn_gain_influence():
    r1 = run(pn_gain=4.0)
    r2 = run(pn_gain=4.0)  # ← bug: same value
    assert abs(r1.miss_distance_m - r2.miss_distance_m) > 0  # ← trivially false
# Rule #99 + Rule #59 (gate tests): الـ differential test gate نَفسه لَه ≥5 tests تُؤَكِّد الـ correctness
```

#### الـ 3 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: differential test يُثبِت الـ influence
# tests/test_input_influence_pn_gain.py
def test_pn_gain_changes_miss_distance():
    """Rule #99: PN gain (operator-tagged) must measurably affect miss distance."""
    scenario = AIM9_LITE_REFERENCE_SCENARIO

    baseline = run_sim(scenario, guidance_params={"pn_gain": 3.0})
    perturbed = run_sim(scenario, guidance_params={"pn_gain": 5.0})

    delta = abs(baseline.miss_distance_m - perturbed.miss_distance_m)
    relative_delta = delta / max(baseline.miss_distance_m, 1e-3)

    # Threshold from INPUT_INFLUENCE_REGISTRY.yaml::pn_gain.expected_delta_threshold
    assert relative_delta > 0.05, (
        f"Rule #99 violation: PN gain swap (3.0 → 5.0) produced only "
        f"{relative_delta*100:.2f}% delta in miss_distance_m (threshold 5%). "
        f"Field may be silently ignored by runtime."
    )

# ✅ النَمَط 2: registry entry
# docs/system/INPUT_INFLUENCE_REGISTRY.yaml:
- id: pn-gain-miss-distance
  field: guidance_params.pn_gain
  audience: operator  # cross-references Rule #47
  baseline_scenario: aim9_lite_reference
  baseline_value: 3.0
  perturbed_value: 5.0
  observable_kpi: miss_distance_m
  expected_delta_threshold: 0.05  # 5%
  test_path: py_glue/tests/test_input_influence_pn_gain.py
  status: verified
  test_runner: pytest
  test_selector: py_glue/tests/test_input_influence_pn_gain.py::test_pn_gain_changes_miss_distance
  closed_in_session: J-RULE99.PN-GAIN

# ✅ النَمَط 3: legitimate exemption لِـ display-only field
# docs/system/INPUT_INFLUENCE_ALLOW_LIST.yaml:
- id: provenance-display-only
  field: rocket_properties.provenance
  audience: display_only
  rationale: |
    Provenance block carries source citation + tested-at + verified-by
    metadata. Display-only by design (Rule #95 physical validation
    provenance trace). Changing the field mid-run = no behavioral effect
    expected. Rule #99 verification not applicable.
  permanent: true
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Field بِـ `audience: operator` + الـ ctor يَستَخدِم static default | swap الـ field + assert delta > threshold | الـ founding pattern (5 controllers stash-and-warn) |
| Catalog asset مَوصول structurally (Rule #98 ✅) + الـ runtime يَتَجاهَله | differential test يُثبِت الـ swap يُغَيِّر الـ trajectory | الـ damping defect (Rule #98 لا تَكفي وَحدها) |
| Test يَدَّعي «influence verified» لَكِنّ يَستَخدِم same value مَرَّتَيْن | الـ gate `check_input_influence` يَفحَص أَنّ `baseline_value != perturbed_value` | الـ false-positive يَخدَع الـ system |
| Field عَلى الـ allow-list بِدون rationale | كُلّ exemption يَتَطَلَّب `audience` + `rationale` + (إن مُؤَقَّت) `remove_by_session` | unfiltered exemptions تَتَحَوَّل إلى backdoor |
| `expected_delta_threshold: 0.0` (لا threshold) | يَجِب أَن يَكون > 0.0 (الـ default = 0.01) | exemption مُقَنَّعَة |

#### Pattern Reference

- **الـ founding registry**: `docs/system/INPUT_INFLUENCE_REGISTRY.yaml` (هذه الـ session)
- **الـ allow-list**: `docs/system/INPUT_INFLUENCE_ALLOW_LIST.yaml` (هذه الـ session)
- **الـ CI gate**: `tools/check_input_influence.py` (هذه الـ session — advisory mode أَوَّلاً)
- **الـ test pattern**: `py_glue/tests/test_input_influence_*.py` (per-field differential tests)
- **الـ sibling Rule #98** (structural): `tools/check_catalog_field_reach.py`
- **الـ anti-pattern reference**: 5 controllers في Rule #46 stash-and-warn pattern — الـ tests الـ "compute() unchanged" تُؤَكِّد bit-exact backward compat لَكِنّ هذا exactly الـ Rule #99 violation (الـ stash يَدخُل + الـ compute يَتَجاهَله)

#### Scope

تَنطَبِق على:
- كُلّ `audience: operator` Pydantic field في DAL ≥ B (Rule #47 cross-reference)
- كُلّ catalog CSV column / YAML block claiming physics effect (Rule #98 cross-reference)
- كُلّ `gain_table.json` schedule (Rule #46 cross-reference)
- كُلّ runtime parameter يَدخُل `RunRequest` أَو equivalent

لا تَنطَبِق على:
- `audience: display_only` fields (UI rendering فَقَط)
- `audience: design_time` fields (offline analysis، لا runtime impact)
- `audience: deprecated` fields (مَع `remove_by_session` صَريح)
- Sign-time metadata (provenance، timestamps، signatures)
- DAL D pure UI state

#### Enforcement (مُجَدوَل J-RULE99.1)

- `tools/check_input_influence.py`:
  1. يَقرَأ `INPUT_INFLUENCE_REGISTRY.yaml`
  2. لِكُلّ `status: verified`: يَفحَص أَنّ `test_path` مَوجود، وأنّ `test_selector` عقدة pytest آمنة مرتبطة بالملف، ثم يُشغّلها فعلياً في `--check`؛ وجود الاسم في الملف وحده لا يُعد دليلاً سلوكياً. `status: wired` حالة ترحيل بنيوية فقط.
  3. لِكُلّ `audience: operator` field في الـ Pydantic schemas (cross-reference Rule #47): يَفحَص أَنّ لَه entry في الـ registry أَو الـ allow-list
  4. Output modes: `--report` (advisory) / `--check` (blocking) / `--json` (dashboard)
- Founded في `--report` mode (advisory). Flip إلى blocking بَعد v1.1 Phase 4.5 يُغلِق الـ 5 stash-and-warn controllers (الـ first 5 tests الـ founding) — مُسَجَّل في `RULE_ADVISORY_DEADLINES.yaml` بِـ 90-day grace (Rule #60)
- 9+ gate tests (Rule #59 compliance)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف تَتَكامَل مَع #99 |
|---|---|
| **#16** Runtime Reachability | #16 + #98 يَفحَصان الـ structural reach. #99 يَفحَص الـ behavioral reach. الثَلاثَة مَعاً = «الـ field يَصِل + يَدخُل الـ chain + يُؤَثِّر فِعلاً» |
| **#46** Scheduled Gains (stash-and-warn) | الـ #99 يَكشِف الـ 5 stash-and-warn controllers الَّتي تَدَّعي `supports_scheduling: true` لَكِنّ الـ `compute()` يَتَجاهَل الـ schedule. الـ first instances الَّتي تُغلِقها الـ founding |
| **#47** UI Exposure (operator-tagged) | الـ #99 يَفرِض أَنّ كُلّ `audience: operator` field لَه differential test (وَ إلّا الـ tag يَكذِب) |
| **#83** Semantic Audience Audit | الـ #83 يَفحَص أَنّ الـ tag يُطابِق الـ wire (يَدخُل الـ payload). الـ #99 يَفحَص أَنّ الـ wire يُؤَثِّر فِعلاً. الـ #83 يَكشِف الـ structural lie، الـ #99 يَكشِف الـ behavioral lie |
| **#98** Catalog Field Reach | structural pair. #98 يَفحَص "الـ chain مَوصولَة"، #99 يَفحَص "الـ chain تُؤَثِّر" |
| **#100** Sim Path Convergence | الـ #100 يَفحَص أَنّ كُلّ paths تَستَهلِك نَفس الـ subset، الـ #99 يَفحَص أَنّ الـ subset المُستَهلَك فِعلياً مُؤَثِّر |

#### F99 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F99 | Silent backdoor — declared field has zero output influence. الـ field يَجتاز Rule #16/#47/#98 (structural reach كامِلَة) + الـ tests الـ unit الخاصَّة بِالـ algorithm تَنجَح + الـ certification chain تَجتاز — لَكِنّ swap الـ field لا يُغَيِّر الـ trajectory أَو الـ KPI. الـ operator يَعتَقِد أَنّه يُؤَثِّر، الـ certification reviewer يَفتَرِض الـ tag يَعكِس الـ reality، الـ wire-up effort مُهدَر، الـ cosmetic optionality تَكذِب على كُلّ المُستَهلِكين. الـ founding evidence: 5 controllers في Rule #46 stash-and-warn pattern (PID-cascade + INDI + SMC + Linear-MPC + L1-adaptive) — الـ schedule يَدخُل + الـ stash يَحدُث + الـ warn يَنبَعِث + الـ compute() يَتَجاهَل بِالكامِل. الـ 14 defects في v1.1 plan كُلُّها instances لِنَفس الـ class | Rule #99 `tools/check_input_influence.py` (3 checks: registry presence + test correctness + audience tag matching) + `INPUT_INFLUENCE_REGISTRY.yaml` registry + `INPUT_INFLUENCE_ALLOW_LIST.yaml` exemptions + differential test pattern (baseline vs perturbed، assert delta > threshold) + cross-reference Rules #16/#46/#47/#83/#98/#100 + 9+ gate unit tests (Rule #59) |

#### السُؤال 90 في الـ checklist

**تَحقُّق التَأثير الـ behavioral (Rule #99)** — هَل أَيّ `audience: operator` field في DAL ≥ B بِدون entry في `docs/system/INPUT_INFLUENCE_REGISTRY.yaml` أَو `INPUT_INFLUENCE_ALLOW_LIST.yaml`؟ هَل أَيّ entry يَدَّعي `status: verified` بِدون test path + selector مُنفّذ ناجح + `baseline_value != perturbed_value` + `expected_delta_threshold > 0`؟ هَل أَيّ catalog asset (CSV column، YAML block) يَدَّعي التَأثير على الـ physics بِدون differential test؟ هَل أَيّ allow-list entry بِدون `audience` + `rationale`؟ هَل أَيّ exemption مُؤَقَّت تَجاوَزَ `remove_by_session`؟ هَل `tools/check_input_influence.py` يَجتاز؟ السُؤال الحاسِم: «لَو غَيَّرتُ قيمَة هذا الـ parameter مِن X إلى Y، هَل الـ trajectory تَتَغَيَّر بِنِسبَة > 1%، أَم تَبقى bit-exact؟ لَو الـ answer 'تَبقى bit-exact'، الـ parameter cosmetic — يَكذِب على المُشَغِّل + المُفَتِّش + النِظام نَفسه.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-99` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

---
