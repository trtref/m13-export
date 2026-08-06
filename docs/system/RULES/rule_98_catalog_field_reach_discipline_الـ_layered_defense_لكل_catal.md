> Rule #98 — Catalog Field Reach Discipline (الـ layered defense لِكُلّ catalog field)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #98 — Catalog Field Reach Discipline (الـ layered defense لِكُلّ catalog field)

> أُسِّسَت **2026-06-08** في session **J-RULE-FIX-2026-06-08** بَعد سُؤال المُستَخدِم «ما القاعدة الناقصة؟» إثر اكتِشاف 14 defect كُلُّها نَفس الـ pattern: catalog field يُقرَأ → dataclass يَحمِله → Pydantic يَقبَله → الـ runtime يَتَجاهَله. الـ founding cascade لِـ Rule #58 (#66-#97) كُلُّها كَشَفَت blind spots مُختَلِفَة لَكِنّ صِفر منها فَرَض أَنّ كُلّ catalog field لَه consumer مُسَجَّل بِالاسم. Rule #16 يَفرِض الـ runtime reach لِـ UI options فَقَط (الـ scope الأَصليّ). Rule #98 يُمَدِّد نَفس المَبدَأ إلى **catalog assets** (CSV columns + YAML blocks + companion files).
>
> الـ Rule #98 هي الـ **layered defense** الأَسرَع: تَفحَص الـ structural presence (هَل الحَقل يَصِل ctor parameter؟) لَكِنّها لا تَفحَص الـ behavioral effect (هَل الـ ctor يَستَخدِمه؟). الـ behavioral effect = Rule #99 (الأَعمَق).
>
> هذه ثامِنَة-عَشَر founding instance لِـ Rule #58 (cascade #66 → #67 → #68 → #70 → #71 → #72 → #73 → #82 → #83 → #84 → #85 → #86 → #87 → #88 → #89 → #90 → #91 → #92 → #93 → #94 → #95 → #96 → #97 → **#98**).

#### القاعِدَة في سَطر واحِد

> **«كُلّ حَقل يُقرَأ مِن catalog file في DAL ≥ B يَجِب أن يَكون لَه consumer مُسَجَّل في `docs/system/CATALOG_FIELD_REACH.yaml` عَبر transitive chain مُؤَكَّدَة بِالـ grep: (a) parser_file → dataclass_field (الحَقل مَوجود في الـ dataclass)، (b) dataclass_field → preset_builder (الـ preset يَنقُله)، (c) preset_builder → C++ ctor parameter أَو setter (الـ runtime يَستَلِمه). الـ chain تُغَطّي 3 axes: CSV columns + YAML blocks + companion files. الـ field بِدون consumer = blocker. الـ display-only metadata (provenance، envelope، seekers post-run audit) تُسَجَّل في `docs/system/CATALOG_FIELD_REACH_ALLOW_LIST.yaml` مَع `display_only_rationale` صَريح + audience marker. الـ rule تُكَمِّل Rule #16 (UI option → runtime) عَبر إضافَة catalog asset → runtime.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Catalog field جَديد (CSV column، YAML key، companion file) في DAL ≥ B | entry إلزاميّ في `CATALOG_FIELD_REACH.yaml` مَع: `id` + `axis: csv_column \| yaml_block \| companion_file` + `parser_file` + `parser_line` + `dataclass_field` + `runtime_consumer_path` + `consumer_kind: full_runtime \| stash_only \| display_only \| sign_time_provenance` + `status: wired \| display_only \| deprecated` + `closed_in_session` |
| Field display-only أَو sign-time-only (لا runtime consumption مَطلوبَة) | entry في `CATALOG_FIELD_REACH_ALLOW_LIST.yaml` مَع `display_only_rationale` صَريح (e.g. provenance block — sign-time فَقَط؛ envelope manifest — display فَقَط) |
| Field claims `consumer_kind: stash_only` (Rule #46 pattern) | يَجِب أَن يَكون لَه entry في `MOCK_DEBT.yaml::stash_only_pending` + `remove_by_session` صَريح يُحَوِّله إلى `full_runtime` |
| ادّعاء «session complete» تَلمِس catalog file أَو parser | الـ closure note يُؤَكِّد: «Rule #98: الـ field الجَديد لَه entry في CATALOG_FIELD_REACH.yaml + الـ chain مُؤَكَّدَة بِالـ grep» |

#### الـ 3 axes — تَفصيل

| Axis | المَكان | الـ scope الحاليّ | مَثال |
|---|---|---|---|
| **(a) CSV columns** | `web/public/data/rocket_models/*/*.csv` (7 ملَفّات × ~5 columns = ~35 entries) | aero_coeffs + thrust_curve + fin_deflection + damping_coeffs + roll_aero_coeffs + ca_3d_coeffs_motor_{on,off} | `damping_coeffs.csv::Cmq` → `AerodynamicsModel::cmq` ctor parameter |
| **(b) YAML blocks** | `web/public/data/rocket_models/*/rocket_properties.yaml` (~16 blocks) | meta + geometry + mass + fin_set + propellant + material + actuators + stability + mission_envelope + capabilities + envelope + validation + provenance + recommended_gnc + recommended_mission + seekers | `validation.reference_cep_m` → `_warnings.collect_validation_cep_drift_warnings` |
| **(c) Companion files** | `gain_table.json` × 8 controllers + `hardware.yaml` + `datasheet.yaml` + stage-level files | per-controller schedule + per-rocket sensor wiring + display metadata | `gain_table.json[lqr_controller]` → `LqrController::set_schedule` |

#### Anti-patterns + Patterns

```yaml
# ❌ CSV column في الـ catalog، الـ parser يَقرَؤه، الـ dataclass يَحمِله، الـ runtime يَتَجاهَله
# (الـ founding instance — damping_coeffs.csv 38/38 rockets)

# damping_coeffs.csv موجود ✅
# rockets._load_damping_coeffs() يُسَمّى ✅
# DampingCoefficients dataclass يَحمِل الـ grids ✅
# presets._make_aero() لا يُمَرِّر الـ grids إلى AerodynamicsModel ctor ❌
# → الـ ctor يَستَخدِم CMq_default = -5.0 ثابِت

# ✅ النَمَط الصَحيح:
# docs/system/CATALOG_FIELD_REACH.yaml:
- id: damping-cmq-grid
  axis: csv_column
  parser_file: py_glue/m13_py/server/rockets.py
  parser_line: 1842  # _load_damping_coeffs
  dataclass_field: DampingCoefficients.cmq
  runtime_consumer_path: |
    presets._make_aero → AerodynamicsModel ctor → cmq parameter
    → BoundedGridInterpolator → AerodynamicsModel::Cmq(Mach, alpha) called per tick
  consumer_kind: full_runtime
  status: wired
  closed_in_session: J-CATALOG-WIRE.1.DAMPING
```

```python
# ❌ YAML block مَوجود + لا consumer مُسَجَّل + لا allow-list entry
# (الـ founding pattern — recommended_gnc لا divergence warning)

class RocketProperties(BaseModel):
    recommended_gnc: Optional[RecommendedGnc] = None  # ← يُقرَأ
# but no _warnings collector reads it at runtime
# and no CATALOG_FIELD_REACH.yaml entry exists
# and no allow-list entry says "display-only by design"

# ✅ النَمَط الصَحيح: إِمّا wire الـ runtime consumer (Phase 5 of v1.1 plan)
# أَو add allow-list entry:
# docs/system/CATALOG_FIELD_REACH_ALLOW_LIST.yaml:
- id: recommended-mission-display-only
  axis: yaml_block
  field: rocket_properties.recommended_mission
  display_only_rationale: |
    Wizard-button-driven only; operator explicitly applies recommendation
    via "Apply recommended" button. Divergence warning would be redundant
    with the wizard UX (operator chose differently with intent).
  audience: operator_facing_display
```

#### Pattern Reference

- **الـ founding registry**: `docs/system/CATALOG_FIELD_REACH.yaml` (مُجَدوَل J-RULE98.1)
- **الـ allow-list registry**: `docs/system/CATALOG_FIELD_REACH_ALLOW_LIST.yaml` (مُجَدوَل J-RULE98.1)
- **الـ CI gate**: `tools/check_catalog_field_reach.py` (مُجَدوَل J-RULE98.1)
- **الـ sibling Rule #16** for UI options: `tools/check_runtime_reachability.py` + `docs/system/UI_RUNTIME_REACH.yaml`
- **الـ first wired pattern** (post-WIRE): `damping-cmq-grid` (closes J-CATALOG-WIRE.1.DAMPING in v1.1 Phase 1)
- **Anti-pattern reference**: every entry in `CATALOG_RUNTIME_WIRE_PLAN.md` §٢ Severity Matrix الَّتي تَحمِل `❌ لا يَدخُل أَبَداً` — الـ 14 defects تُغطّيها هذه الـ rule

#### Scope

تَنطَبِق على:
- كُلّ `web/public/data/rocket_models/*/` files (CSV + YAML + companion)
- كُلّ catalog asset في DAL ≥ B (catalog snapshot consumers في Rule #67 / #68 / #92)
- كُلّ `gain_table.json` (cross-references Rule #46)

لا تَنطَبِق على:
- Frontend rendering paths (Vue + TS) — Rule #49 يَحرُسها
- DAL D pure UI fields (theming، dashboard)
- Generated code + test fixtures
- One-shot migration scripts in `tools/`

#### Enforcement (مَبنيّ J-CATALOG-WIRE.6.RULE98، حاجب منذ 2026-07-31)

- ✅ **`tools/check_catalog_field_reach.py`** مَبنيّ: 5 contract checks (schema completeness + axis enum + parser_file existence + duplicate-id detection + stash_only ↔ MOCK_DEBT cross-link). 3 CLI modes (`--check` blocking، `--report` advisory، `--json` dashboard)
- ✅ **`docs/system/CATALOG_FIELD_REACH.yaml`** registry: 73 entries عَبر الـ 3 axes — 61 wired + 9 display_only + 3 stash_pending
- ✅ **`docs/system/CATALOG_FIELD_REACH_ALLOW_LIST.yaml`** allow-list: 9 entries (7 permanent + 2 temporarily-deferred مَع `mock_debt_id` + `remove_by_session`)
- ✅ **11 unit tests** (Rule #59 compliance — exceeds 5-floor): negative × 3 (missing fields، invalid axis، missing parser_file) + positive × 2 (registry + allow-list) + allow-list edge × 2 (missing permanent/debt، invalid audience) + cross-cutting × 2 (duplicate-id، stash_only requires MOCK_DEBT) + CLI exit codes × 1 + live-repo smoke × 1
- ✅ **CI wire**: strict `--check` في `.github/workflows/test.yml`؛ أي issue يسقط PR.
- ✅ **Rule #60 closure**: الموعد التاريخي محفوظ، و`status: flipped` +
  `blocking_mode: strict` منذ `J-RULE60-TEMPORAL-INTEGRITY`. فحص
  2026-07-31 أثبت 0 issues قبل القلب؛ لا تمديد شكلي.
- ✅ **Founding session**: J-CATALOG-WIRE.6.RULE98 (Phase 6 of `CATALOG_RUNTIME_WIRE_PLAN.md` v1.1)
- ✅ **structural pair**: Rule #99 (Input Influence Verification) — الـ 2 معاً = «الـ chain مَوصولَة» + «الـ chain تُؤَثِّر فِعلاً»

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف تَتَكامَل مَع #98 |
|---|---|
| **#16** Runtime Reachability (UI option → runtime) | الـ #98 الـ converse pair لِـ catalog asset → runtime. الاثنَتان مَعاً = كُلّ input source (UI + catalog) لَه runtime consumer |
| **#46** Scheduled Gains (stash-and-warn) | الـ #98 يَفرِض أَنّ `consumer_kind: stash_only` لَه `remove_by_session` صَريح |
| **#67** Artifact Provenance | الـ snapshot يُحَصِّن الـ bytes، الـ #98 يُحَصِّن أَنّ الـ bytes تَصِل الـ runtime |
| **#87** Pipeline E2E Chain Integrity | الـ #87 يَحرُس الـ 6 chain links، الـ #98 يَحرُس أَنّ الـ catalog field يَدخُل الـ link الأَوَّل (vehicle.sign) |
| **#96** Payload Delivery Completeness | الـ #96 يَحرُس server→board، الـ #98 يَحرُس catalog→server (الـ predecessor link) |
| **#99** Input Influence Verification | الـ #98 يَفحَص الـ structural presence، الـ #99 يَفحَص الـ behavioral effect — الـ pair يُغطّي كامِل الـ chain |

#### F98 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F98 | Catalog field structural drop (catalog asset مُعلَن، يُقرَأ، يَدخُل الـ Pydantic، لَكِنّ لا يَصِل الـ runtime ctor — الـ parser → dataclass chain مَوجودَة، الـ dataclass → ctor chain مَكسورَة. الـ rule #16 لا يَنطَبِق لِأنّ الـ scope هُناك «UI option» لا «catalog asset». الـ 14 defect في v1.1 plan كُلُّها instances لِهذا الـ class) | Rule #98 `tools/check_catalog_field_reach.py` (5 checks عَبر الـ 3 axes) + `CATALOG_FIELD_REACH.yaml` registry + `CATALOG_FIELD_REACH_ALLOW_LIST.yaml` exemptions + cross-reference Rules #16/#46/#67/#87/#96/#99 |

#### السُؤال 89 في الـ checklist

**انضِباط وُصول الـ catalog field (Rule #98)** — هَل أَيّ حَقل في `web/public/data/rocket_models/` (CSV column، YAML key، companion file) بِدون entry في `docs/system/CATALOG_FIELD_REACH.yaml` أَو `CATALOG_FIELD_REACH_ALLOW_LIST.yaml`؟ هَل أَيّ entry يَدَّعي `status: wired` بِدون مُؤَكِّد بِالـ grep أَنّ الـ chain (parser → dataclass → ctor) كامِلَة؟ هَل أَيّ `consumer_kind: stash_only` بِدون `remove_by_session` في MOCK_DEBT؟ هَل `tools/check_catalog_field_reach.py` يَجتاز؟ هَل أَيّ session تَلمِس catalog asset بِدون تَحديث الـ registry؟ السُؤال الحاسِم: «لَو حَذَفتُ هذا الـ CSV column مِن الـ catalog، هَل الـ runtime يَفشَل بِصَوت عالٍ، أَم يُكمِل بِـ default صامِت؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-98` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

---
