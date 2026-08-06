> Rule #79 — Opaque Field Discipline (Typed Schema for Dict[str, Any] Fields)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #79 — Opaque Field Discipline (Typed Schema for Dict[str, Any] Fields)

> أُسِّسَت **2026-06-04** بَعد Stage 2 deep inspection (D-MIS-9): الـ `SimulationScenarioDraft` يَحوي 4 حُقول opaque (`trajectory`, `environment`, `constraints`, `success_abort`) كُلُّها `Optional[Dict[str, Any]]`. الـ `extra="forbid"` لا يَنطَبِق داخِل dicts. **4 migrations historic** (`migrateLaunchWindowKeys` + `migrateMovingTargetManeuver` + `migrateSuccessAbortCasing` + windowKeys) دَليل أنّ الـ pattern يَتَكَرَّر بِلا حِراسَة — الـ Rule #14 wire-level parity tests لا تَكشِف drift في الـ inner keys لِأنّ `Any` تَقبَل كُلّ شَيء.
>
> **مَبنيَّة بِالكامِل في J-R7.RULE79.1 (2026-06-04 night)**: 4 Pydantic typed companions في `missions_inner_types.py` (TrajectoryDict + EnvironmentDict + ConstraintsDict + SuccessAbortDict، كُلُّها تَرِث `_InnerType` بِـ `extra="forbid"`) + 4 `@field_validator` hooks في `SimulationScenarioDraft` تُحَوِّل الـ ValidationError إلى HTTP 422 مَع `rule: "Rule #79"` ضِمنياً + `OPAQUE_FIELD_MIGRATIONS.yaml` registry (4 typed_companions + 8 historic migrations) + `tools/check_opaque_fields.py` CI gate (يَفحَص schema completeness + inner type strict + validator wired + inventory completeness) + 8 unit tests لِلـ gate (Rule #59) + 20 fault-injection tests في `test_missions_inner_types.py` (تَغطّي الـ 8 historic typos + envelope clamps + nullability + round-trip) + 2 founding allow-list entries (`SimulationScenarioDraft.target` discriminated union + `SimulationScenarioLaunchModeSpec.launcher_config` tracked-debt) + wired blocking في `.github/workflows/test.yml`.

#### القاعِدَة في سَطر واحِد

> **«كُلّ `Optional[Dict[str, Any]]` في DAL ≥ B Pydantic schema يَجِب أن: (1) يَحمِل companion Pydantic model في `<module>_inner_types.py` يَرِث `_InnerType` (الَّذي يَفرِض `extra="forbid"`)، (2) يَكون لَه `@field_validator` على الـ Pydantic model الأَصلِيَّة يُفَوِّض إلى `validate_<field>(raw)` مِن الـ inner-types module، (3) كُلّ migration historic أَو جَديدَة مُسَجَّلَة في `docs/system/OPAQUE_FIELD_MIGRATIONS.yaml` مَع `from_key` + `to_key` + `migration_function` + `from_session`. الـ `Optional[Dict[str, Any]]` بِلا typed companion وَلا entry في `OPAQUE_FIELD_ALLOW_LIST` = blocker — هذا exactly الـ pattern الَّذي D-MIS-9 كَشَفَ.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| `Optional[Dict[str, Any]]` field جَديد في DAL ≥ B Pydantic model | (أ) إنشاء/تَوسيع `<module>_inner_types.py` بِـ Pydantic class يَرِث `_InnerType` يَشرَح كُلّ key مُتَوَقَّع مَع type hints + bounds (Rule #32) + audience tag حَيث يَنطَبِق (Rule #47)، (ب) إضافَة `validate_<field>(raw)` helper، (ج) wire `@field_validator("<field>")` على الـ Pydantic model الأَصلِيَّة، (د) تَسجيله في `OPAQUE_FIELD_MIGRATIONS.yaml::typed_companions[]` |
| Inner key migration (rename، typo fix، backfill) | entry في `OPAQUE_FIELD_MIGRATIONS.yaml::migrations[]` مَع `id` + `status: enforced \| legacy` + `module` + `model` + `field` + `from_key` (null لِلـ backfill) + `to_key` + `migration_function` (الـ frontend `loadDraft` helper) + `from_session` + `rationale` |
| Opaque field يَستَحِقّ البَقاء loose (discriminated union، launcher-type-specific config، scratch field) | entry في `OPAQUE_FIELD_ALLOW_LIST` في `tools/check_opaque_fields.py` مَع `rationale` (لِماذا typed companion لا يَكفي) + (`permanent: true` أَو `mock_debt_id` + `remove_by_session`) |
| ادّعاء «session complete» يَضيف opaque field جَديد | الـ closure note يُؤَكِّد: «Rule #79: typed companion + validator wired + entry في OPAQUE_FIELD_MIGRATIONS.yaml + `check_opaque_fields.py` يَجتاز» |

#### الـ 4 أَنماط مَحظورَة + 4 مَسموحَة

```python
# ❌ النَمَط 1: opaque field بِلا typed companion (founding D-MIS-9 pattern)
class SimulationScenarioDraft(_AliasModel):
    trajectory: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    # ← extra="forbid" لا يَنطَبِق داخِل dicts، Any يَقبَل كُلّ شَيء
    # ← typo في key (missDistance_m بَدَل miss_distance_m) يَمُرّ صامِتاً
    # ← الـ run pipeline يَقرَأ الـ missing key + يَستَخدِم default

# ✅ النَمَط 1: typed companion + @field_validator (post-J-R7.RULE79.1)
class TrajectoryDict(_InnerType):  # _InnerType يَفرِض extra="forbid"
    active_gnc_reference_hash: Optional[str] = Field(
        None, alias="activeGncReferenceHash", pattern=r"^[0-9a-f]{64}$"
    )
    # ... كُلّ key مَعروف مُسَمّى صَراحَةً

class SimulationScenarioDraft(_AliasModel):
    trajectory: Optional[Dict[str, Any]] = Field(None, **audience("operator"))

    @field_validator("trajectory")
    @classmethod
    def _validate_trajectory_inner(cls, v):
        from . import missions_inner_types as _inner
        return _inner.validate_trajectory(v)  # ← typos تَرفُض ValueError → HTTP 422

# ❌ النَمَط 2: companion class يَرِث BaseModel بَدَل _InnerType
class FooDict(BaseModel):  # ← لا extra="forbid"، الـ typos تَمُرّ مَرَّة أُخرى
    key1: str
    # ← الـ CI gate يَكشِفها: "FooDict must inherit from _InnerType"

# ✅ النَمَط 2: ترث _InnerType
class FooDict(_InnerType):
    key1: str

# ❌ النَمَط 3: typed companion في الـ registry لَكِنّ بِدون @field_validator مَوصول
typed_companions:
  - module: missions
    model: SimulationScenarioDraft
    field: new_field
    inner_type_class: NewFieldDict
    validator_function: validate_new_field
# لَكِنّ SimulationScenarioDraft لا تَحوي @field_validator("new_field") → الـ CI gate يَفشَل

# ✅ النَمَط 3: الـ validator مَوصول
class SimulationScenarioDraft(_AliasModel):
    new_field: Optional[Dict[str, Any]] = Field(None)

    @field_validator("new_field")
    @classmethod
    def _validate_new_field_inner(cls, v):
        from . import missions_inner_types as _inner
        return _inner.validate_new_field(v)  # ← الـ CI gate يَجد الـ call

# ❌ النَمَط 4: opaque scratch field بِدون allow-list entry
class WidgetSpec(_AliasModel):
    config: Optional[Dict[str, Any]] = Field(None)  # ← لا typed companion، لا entry
    # ← الـ CI gate يَفشَل: "WidgetSpec.config لَه opaque shape بِلا companion"

# ✅ النَمَط 4: scratch field مُسَجَّل في allow-list
# tools/check_opaque_fields.py:
OPAQUE_FIELD_ALLOW_LIST = {
    "missions.WidgetSpec.config": {
        "rationale": "Widget-type-specific config (varies by widget kind)",
        "mock_debt_id": "opaque-widget-config-typed-union",
        "remove_by_session": "J-R7.RULE79.WIDGET",
    },
}
```

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**:
 - Typed companions: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions_inner_types.py` — 4 Pydantic classes (TrajectoryDict + EnvironmentDict + ConstraintsDict + SuccessAbortDict) كُلُّها تَرِث `_InnerType` بِـ `extra="forbid"` + 4 `validate_*` helpers + `_validate_against` shared private helper + `OPAQUE_FIELD_BINDINGS` registry tuple + `OPAQUE_INNER_OPAQUE_FIELDS` للـ inner-of-inner exemptions
 - Field validators: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions.py::SimulationScenarioDraft::_validate_{trajectory,environment,constraints,success_abort}_inner` — 4 `@field_validator` methods كُلُّها lazy-import الـ inner module + يُفَوِّضون إلى `validate_*(v)` helper
 - Registry: `@/home/yoga/FULL/m13/docs/system/OPAQUE_FIELD_MIGRATIONS.yaml` — 4 `typed_companions[]` + 8 `migrations[]` entries
 - CI gate: `@/home/yoga/FULL/m13/tools/check_opaque_fields.py` (AST-based introspection — يَفحَص schema + inner-type strict base + validator wired + inventory completeness عَبر INVENTORY_MODULES tuple، 2 founding allow-list entries)
- **Second founding instance (discriminated-union extension، J-G3.RULE79.LAUNCHER 2026-06-05)** + الإصلاح:
 - Typed companions: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions_launcher_inner_types.py` — 10 Pydantic classes (FreeBody/Rail/Tube/SoftTube/CanisterVls/Silo/Tel/Tower/AircraftPylon/AircraftRail `LauncherConfig`) كُلُّها تَرِث `_InnerType` بِـ `extra="forbid"` (الاسم مُتَطابِق مَع `missions_inner_types._InnerType` تَطبيقاً لِـ Rule #23 — الـ gate's AST check يَتَوَقَّع الـ identifier نَفسه) + shared `TriggerDict` لِلـ trigger sub-block + `validate_launcher_config(raw, launcher_type)` dispatcher يُمَيِّز عَلى الـ discriminator + `LAUNCHER_TYPE_TO_SCHEMA` map (single source of truth) + `OPAQUE_FIELD_BINDINGS` يَنشُر 20 entry (10 archetypes × 2 host specs)
 - Model validators: `SimulationScenarioLaunchModeSpec._validate_launcher_config_inner` (persistence، `missions.py`) + `LaunchModeSpec._validate_launcher_config_inner` (run-wire، `schemas.py`) — كِلاهُما `@model_validator(mode="after")` (لَيس `@field_validator`) لِأنّ الـ dispatch يَحتاج `self.launcher_type` discriminator
 - Registry extension: نَفس `OPAQUE_FIELD_MIGRATIONS.yaml` — 20 typed_companions جَديدَة (10 × 2 hosts) بِـ `field: launcher_config:<archetype>` لِكُلّ entry (الـ discriminator مَنحوت في الـ field slot كَي الـ `module.model.field` يَبقى فَريداً) + 1 migration landing entry (`launcher-config-typed-companion-landing`)
 - CI gate extension: `tools/check_opaque_fields.py::_has_field_validator` وُسِّعَت لِتَقبَل `@model_validator(mode="after")` مَع body يَذكُر الـ field name + validator function (الـ field validator pattern وَحده لا يَكفي لِـ discriminator-based dispatch). الـ `INVENTORY_MODULES` ضَمَّ `"schemas"`. الـ inventory walker يَستَخدِم `declared_field_bases` (strip-after-colon) لِيَعرِف أنّ `launcher_config:rail` يُغَطّي الـ underlying `launcher_config` field
 - Tests: `@/home/yoga/FULL/m13/py_glue/tests/test_missions_launcher_inner_types.py` — 68 fault-injection tests (per-archetype canonical × 2 hosts + per-archetype typo rejection × 2 hosts + envelope clamps + cross-archetype discriminator mismatch + unknown discriminator + nullability × 2 + round-trip × 2 + trigger sub-block × 2 + direct dispatcher entry + discriminator-Literal-coverage parity + G3 catastrophic reproduction)
 - Anti-pattern reference الحَيّ: `test_missions.py::test_patch_round_trips_launcher_type_snake_case` pre-fix كانَ يَكتُب `{tube_length_m: 7.0, cells: 8}` مَع `launcher_type='canister_vls'` (mixed-archetype garbage — `cells` لا يوجَد في أَيّ C++ parse_config) + الـ server كانَ يَقبَلها بِصَمت. الـ fix tightened it إلى canister-VLS-canonical payload + الـ Rule #79 الآن يَرفُض الـ pre-fix shape بِالـ marker (founding evidence أنّ الـ rule يَعمَل)
- **Test patterns**:
 - Gate tests (Rule #59): `@/home/yoga/FULL/m13/tools/tests/test_check_opaque_fields.py` — 8 tests (negative × 5 + positive × 1 + allow-list × 1 + live-repo smoke × 1 — الـ smoke counts مُحَدَّثَة في J-G3.RULE79.LAUNCHER إلى 24 typed companions + 9 migrations + 2 modules بَعد إضافَة الـ launcher discriminated union)
 - Pydantic fault-injection: `@/home/yoga/FULL/m13/py_glue/tests/test_missions_inner_types.py` — 20 tests (8 historic-typo rejection + envelope clamps + nullability + round-trip + direct helpers) + `@/home/yoga/FULL/m13/py_glue/tests/test_missions_launcher_inner_types.py` — 68 launcher-extension tests (per-archetype valid × 2 hosts + per-archetype typo × 2 hosts + envelope × 2 hosts + cross-archetype mismatch + unknown discriminator + nullability + round-trip + trigger sub-block + direct dispatcher + Literal-coverage parity + G3 catastrophic repro)
- **Anti-pattern reference الحَيّ (الَّذي أَسَّسَ القاعِدَة الأَصليَّة)**: `missions.py::SimulationScenarioDraft.{trajectory,environment,constraints,success_abort}` قَبل J-R7.RULE79.1 — 4 `Optional[Dict[str, Any]]` fields بِلا أَيّ inner validation. الـ 4 historic frontend migrations (`migrateLaunchWindowKeys` في `J-R7.21.21-F5`, `migrateMovingTargetManeuver` في Zarchan Ch.5/Ch.6, `migrateSuccessAbortCasing` في `J-MIS-CASING-CLEANUP` 2026-06-04 night) كُلُّها أُضيفَت reactively بَعد كَشف الـ drift — لِأنّ الـ Pydantic لَم يَكُن يَكشِفها server-side.
- **Anti-pattern reference (G3 — الَّذي أَسَّسَ الـ launcher discriminated-union extension، J-G3.RULE79.LAUNCHER 2026-06-05)**: `SimulationScenarioLaunchModeSpec.launcher_config` + `LaunchModeSpec.launcher_config` قَبل الـ fix — 2 `Optional[Dict[str, Any]]` يَعبُران للـ C++ ``jihad_py.launchers.create(launcher_type, launcher_config)`` → ``parse_config`` لِلـ 10 launcher archetypes. الـ C++ parser يَتَجاهَل unknown keys بِالتَصميم (forward-compat per Rule #24)، لِذَلِك أَيّ typo (`tube_lenght_m` بَدَل `tube_length_m`، `barrel_pressur_peak_Pa` بَدَل `barrel_pressure_peak_Pa`، `cells: 8` تَحت `launcher_type=canister_vls`) كانَ يَتَسَلَّل صامِتاً إلى الـ defaults الـ hard-coded. الـ pre-fix `test_patch_round_trips_launcher_type_snake_case` كانَ يَستَخدِم mixed-archetype garbage payload + يَنجَح — دَليل حَيّ أنّ الـ pattern تَسَلَّلَ حَتّى لِلـ tests. الـ field كانَ مُسَجَّل مُؤَقَّتاً في `OPAQUE_FIELD_ALLOW_LIST` (J-R7.RULE79.1 founding deferred it كَ tracked-debt) — الـ J-G3.RULE79.LAUNCHER closure يُحَوِّل الـ debt إلى enforced + يُغلِق الـ allow-list entry.

#### Scope

تَنطَبِق على:
- **`missions.py::SimulationScenarioDraft`** (founding، closed J-R7.RULE79.1) — 4 typed companions wired
- كُلّ Pydantic model في `py_glue/m13_py/server/*.py` يَحوي `Optional[Dict[str, Any]]` على module الـ DAL ≥ B (currently `missions` فَقَط في الـ `INVENTORY_MODULES` tuple)
- الـ wider sweep (J-R7.RULE79.WIDER-SWEEP — مُجَدوَل) يُوَسِّع إلى `vehicles.py` + `gnc_config.py` + `burn.py`

لا تَنطَبِق على:
- DAL D pure UI models (theming، sidebar)
- Generated code (`*_generated.{py,hpp,ts}`)
- Test fixtures (intentional opaque payloads لِـ fault-injection)
- Discriminated-union dicts الَّتي لَها dedicated validators (allow-listed مَع justification — مَثَلاً `SimulationScenarioDraft.target` يَستَخدِم `_validate_target_shape`)

#### Enforcement (الحالة 2026-06-05)

- **CI gate** ✅ مَبنيّ J-R7.RULE79.1 (مُوَسَّع J-G3.RULE79.LAUNCHER) — `tools/check_opaque_fields.py` wired blocking في `.github/workflows/test.yml`، يَفحَص: (أ) schema completeness في الـ registry، (ب) inner-type modules + classes موجودة، (ج) كُلّ inner-type class يَرِث `_InnerType` (extra="forbid")، (د) كُلّ companion لَه `@field_validator` أَو `@model_validator(mode="after")` مَوصول (الأَخير لِلـ discriminator-based dispatch — J-G3.RULE79.LAUNCHER extension)، (ه) كُلّ `Optional[Dict[str, Any]]` في الـ INVENTORY_MODULES لَه typed companion أَو entry في allow-list — مَع تَعَرُّف عَلى الـ `launcher_config:<archetype>` discriminator-split registry pattern
- **Registry** ✅ مَبنيّ — `docs/system/OPAQUE_FIELD_MIGRATIONS.yaml` — 24 typed_companions (4 founding SimulationScenarioDraft + 20 launcher discriminated-union × 2 hosts) + 9 migrations (8 founding + 1 launcher landing event)
- **Gate-tool unit tests** ✅ مَبنيّ — `tools/tests/test_check_opaque_fields.py` (8 tests، Rule #59 compliance؛ live-repo smoke counts مُحَدَّثَة 2026-06-05 إلى 24+9+2)
- **Pydantic fault-injection tests** ✅ مَبنيّ — `py_glue/tests/test_missions_inner_types.py` (20 tests، SimulationScenarioDraft inner types) + `py_glue/tests/test_missions_launcher_inner_types.py` (68 tests، launcher discriminated-union × 2 host specs)
- **Allow-list founding entries** ✅ — 1 entry في `OPAQUE_FIELD_ALLOW_LIST` (تَقَلَّصَت مِن 2 بَعد J-G3.RULE79.LAUNCHER):
  - `missions.SimulationScenarioDraft.target` (discriminated union — `permanent: true`)
  - ~~`missions.SimulationScenarioLaunchModeSpec.launcher_config`~~ — أُغلِقَ في J-G3.RULE79.LAUNCHER (typed companion كامِل عَبر `missions_launcher_inner_types.py`)
- **مَبنيّ ✅ J-G3.RULE79.LAUNCHER (2026-06-05، ~4h actual)**:
  - 10 per-archetype typed companions في `py_glue/m13_py/server/missions_launcher_inner_types.py` (مُطابِقَة لِكُلّ JSON key يَقرَؤه C++ ``parse_config``، مَع envelope bounds مُطابِقَة لِـ ``validate_config`` JIHAD_ASSERTs)
  - `@model_validator(mode="after")` عَلى الـ host spec الـ 2 (`SimulationScenarioLaunchModeSpec` + `LaunchModeSpec`) دافِعاً عَبر shared `validate_launcher_config(raw, launcher_type)` dispatcher
  - TS interface mirror ✅ أُغلِقَ في `J-RULE115.DISCRIMINATOR-TRANSITION-CLOSURE` (2026-07-22): `tools/generate_launcher_config_types.py` يُوَلِّد `web/src/types/launcherConfig.generated.ts` مِن `LAUNCHER_TYPE_TO_SCHEMA`، و`LaunchModeSpec`/run-wire/catalog types تَستَخدِم `LauncherSelection` discriminated union. التَصنيف القَديم «operator ergonomics فقط» كانَ خاطِئاً: الـbackend ظَلّ authoritative وكَشَفَ 422، لَكِنّ غِياب الارتباط في TS سَمَحَ لِلواجهة بِصِناعَة state مُختَلِطَة وَتَجميد تَقَدُّم المُشَغِّل؛ Rule #115 تُغَطّي الانتقال الزَمنيّ الَّذي لا تُغَطّيه #79 الساكنة.
- **مُؤَجَّل لِـ J-R7.RULE79.WIDER-SWEEP** (~10h): توسيع الـ `INVENTORY_MODULES` إلى `vehicles` + `gnc_config` + `burn` + كُلّ Pydantic surface أُخرى في DAL ≥ B + إضافَة typed companions لِكُلّ opaque dict تَكتَشِفها
- حُذف حقل `TrajectoryDict.selected_solution` مع تقاعد مسار
  `Solve trajectory`؛ مسار التأليف الوحيد هو حزمة المرجع المولّدة والمتحقق منها.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #79 |
|---|---|
| **#13** Fail-loud | الـ ValueError مِن validate_* يَصير HTTP 422 — لا silent drop لِـ typos |
| **#14** Schema parity (TS ↔ Python) | #14 يَفحَص الـ outer Pydantic shape (TS interface ↔ Python field names)؛ #79 يَفحَص الـ inner keys داخِل الـ opaque dicts — كانَ هذا الـ gap الَّذي D-MIS-9 كَشَفَ |
| **#15** Root-cause | الـ 4 historic migrations كانَت reactive؛ Rule #79 يُحَوِّل الـ pattern إلى proactive (typed companion قَبل أَيّ drift) |
| **#23** Reusability | `_InnerType` base class مُشتَرَك + `_validate_against` shared helper — لا copy-paste بَين الـ 4 validators |
| **#32** Physical envelope | الـ inner-type Pydantic Fields تَحمِل `ge=/le=` bounds (مَثَلاً `surface_temp_c: float = Field(15.0, ge=-80.0, le=60.0)`) — الـ envelope discipline يَمتَدّ إلى الـ inner keys |
| **#47** UI exposure (audience tags) | الـ wider sweep (J-R7.RULE79.WIDER-SWEEP) سَيُضيف audience tags لِكُلّ inner field — currently تَرِث الـ outer field's audience |
| **#58** Rule-system self-audit | Rule #79 هو founding instance ثامِن لِـ Rule #58 في الـ Stage 2 sweep — D-MIS-9 كَشَفَ فِئَة كامِلَة (opaque inner drift) كانَت خارِج الـ rule system رَغم 14 rule سابِقَة |
| **#74** Cross-field invariants | متعامِد — #74 يَفحَص العَلاقَة بَين 2+ field، #79 يَفحَص الـ inner keys في field واحِد opaque |

#### F79 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F79 | Opaque dict schema drift (`Optional[Dict[str, Any]]` field يَتَطَوَّر inner keys بِدون wire-level validation → typos في key names مَثَلاً `missDistance_m` بَدَل `miss_distance_m` تَمُرّ صامِتاً (الـ `extra="forbid"` لا يَنطَبِق داخِل dicts، الـ `Any` تَقبَل كُلّ شَيء) → الـ runtime يَستَخدِم default values → الـ migration helpers تَكتَشِف بَعد فَوات الأَوان — Stage 2 deep inspection D-MIS-9: 4 historic migrations في `missions.py::useSimulationScenarioStore.loadDraft` (`migrateLaunchWindowKeys` J-R7.21.21-F5 + `migrateMovingTargetManeuver` Zarchan Ch.5/Ch.6 + `migrateSuccessAbortCasing` J-MIS-CASING-CLEANUP + the implicit window-keys backfill) كُلّها reactive بَعد كَشف الـ drift في الـ wild — لِأنّ الـ Pydantic لَم يَكُن يَكشِفها server-side؛ الـ Rule #14 wire-level parity tests كانَت تَفحَص الـ outer shape فَقَط، لا الـ inner keys؛ السيناريو الكارثيّ: مُهَندِس يُعَدِّل اسم مفتاح، الـ Pydantic boundary يَمُرّ، الـ run pipeline يَقرَأ الـ missing key + يَستَخدِم default، النَتيجَة في الـ field تُخالِف ما كَتَبه المُشَغِّل) | Rule #79 `py_glue/m13_py/server/missions_inner_types.py` (4 Pydantic typed companions يَرِثون `_InnerType` بِـ `extra="forbid"` + 4 `validate_*` helpers) + 4 `@field_validator` hooks على `SimulationScenarioDraft` (lazy-import + يُفَوِّضون إلى inner validators، الـ ValidationError → HTTP 422 ضِمنياً) + `docs/system/OPAQUE_FIELD_MIGRATIONS.yaml` registry (typed_companions + migrations entries + schema versioned) + `tools/check_opaque_fields.py` CI gate (AST-based: schema completeness + inner-type strict base + validator wired + inventory completeness عَبر INVENTORY_MODULES + OPAQUE_FIELD_ALLOW_LIST لِلـ legitimate exceptions) + 8 unit tests `tools/tests/test_check_opaque_fields.py` (Rule #59 compliance) + 20 Pydantic fault-injection tests `py_glue/tests/test_missions_inner_types.py` (negative × 8 historic typos + envelope clamps × 3 + nullability × 2 + round-trip × 1 + direct-helper × 4 + non-dict × 2) + 2 founding allow-list entries (`SimulationScenarioDraft.target` discriminated union + `SimulationScenarioLaunchModeSpec.launcher_config` tracked-debt) + cross-reference Rules #13/#14/#15/#23/#32/#47/#58/#74 |

#### السُؤال 71 في الـ checklist

**Opaque field discipline (Rule #79)** — هَل أَيّ `Optional[Dict[str, Any]]` في DAL ≥ B Pydantic schema بِدون companion Pydantic model في `<module>_inner_types.py` يَرِث `_InnerType` (extra="forbid")؟ هَل الـ companion لَه `@field_validator` على الـ Pydantic model الأَصلِيَّة يُفَوِّض إلى `validate_<field>(raw)`؟ هَل كُلّ inner key مُسَتَخدَم في الـ codebase يَنتَمي إلى الـ typed schema (الـ CI gate يَكشِف unknown keys)؟ هَل أَيّ migration historic أَو جَديدَة مُسَجَّلَة في `OPAQUE_FIELD_MIGRATIONS.yaml::migrations[]` مَع `id` + `status` + `from_key` + `to_key` + `migration_function` + `from_session` + `rationale`؟ هَل كُلّ `typed_companions[]` entry لَه matching inner-type class + validator function + `@field_validator` wired؟ هَل أَيّ opaque field يَستَحِقّ البَقاء loose (discriminated union، scratch، launcher-type-specific) مُسَجَّل في `OPAQUE_FIELD_ALLOW_LIST` مَع `rationale` + (`permanent: true` أَو `remove_by_session`)؟ هَل `tools/check_opaque_fields.py` يَجتاز؟ هَل أَيّ unknown key في الـ inner-type tests (مَثَلاً `unknownKey: "anything"`) تَمُرّ بَدَل أن تَرفُض ValueError مَع `rule: "Rule #79"`؟ السُؤال الحاسِم: «لَو شَخص يُعَدِّل اسم مفتاح في trajectory/environment/constraints/success_abort صامِتاً، هَل الـ Pydantic يَرفُض على الـ PATCH أَم يُمَرِّر الـ drift إلى الـ run؟»

---
