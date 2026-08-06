> Rule #74 — Cross-Field Invariant Discipline (Pairwise / N-ary Physical Consistency)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #74 — Cross-Field Invariant Discipline (Pairwise / N-ary Physical Consistency)

> أُسِّسَت **2026-06-04** بَعد فَحص deep `vehicles.py` كَشَفَ أنّ كُلّ rule في النِظام (32 + 36 + كُلّ شَيء قَبلها) تَفحَص **حَقلاً مُنفَرِداً** ضِدّ envelope مُنفَرِد: Rule #32 (PHYSICAL_ENVELOPE) per-quantity bounds، Rule #14 (Schema Parity) per-field shape، Rule #16 (Runtime Reach) per-field consumer. **لا rule واحِدَة تَسأَل عَن العَلاقَة بَين حَقلَيْن أَو أَكثَر**. النَتيجَة: 11 سيناريو SG-10 كَشَفَتها audit المُستَخدِم — كُلّ سيناريو فيه حَقلان (أَو أَكثَر) كُلّ مِنهما **صَحيح وَحدَه** لَكِنّ **العَلاقَة بَينهما مُستَحيلَة فيزيائياً**.

> النَمَط الكلاسيكيّ: `cg_x_m=10 m` صَحيح (في envelope ≥ 0)، `frame.length_m=1 m` صَحيح (في envelope 0.1-50)، لَكِنّ CG = 10× length ⇒ مَركَز ثِقَل خارِج الجِسم بِالكامِل. الـ Pydantic يَقبَل، الـ Barrowman يَستَهلِك القِيَم، الـ trajectory يَنتَهي بِـ status='pass' عَلى garbage فيزياء. الـ SG-10 audit وَجَدَ 11 instance لِنَفس النَمَط في `VehicleDraft` وَحدَه.

#### القاعِدَة في سَطر واحِد

> **«كُلّ Pydantic model في DAL ≥ B run-time path يَحوي 2+ field يَرتَبِطان فيزيائياً (CG ضِمن الجِسم، wall داخِل radius، payload ضِمن wet mass، propellant ↔ kind، stage timing chain، multi-stage role aggregation، inertia tensor condition number) يَجِب أن يَحمِل `@model_validator(mode="after")` يَفحَص العَلاقَة، يَستَدعي predicate مُشتَرَك مِن `_invariants.py`، يَجمَع الـ violations عَبر `collect_violations()`، يَرفُض بِـ `ValueError` (يَتَحَوَّل إلى HTTP 422 + رِسالَة مَفهومَة لِلمُشغِّل). كُلّ invariant مُسَجَّل في `docs/system/CROSS_FIELD_INVARIANTS.yaml` مَع `status: {enforced \| deferred}` + `predicate` + `enforcement_site` (file::class::method) — الـ deferred يَحمِل `remove_by_session` صَريح. CI gate `tools/check_cross_field_invariants.py` يَفرِض الـ schema + يَتَحَقَّق مِن وُجود الـ `@model_validator` بِالـ grep.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Pydantic model جَديد بِـ 2+ field فيزيائياً مُتَرابِطان | `@model_validator(mode="after")` يَستَدعي predicate(s) مِن `_invariants.py` ويَجمَع الـ violations عَبر `collect_violations()` |
| Invariant جَديد يُضاف لِلكود | entry في `CROSS_FIELD_INVARIANTS.yaml` مَع: `id` (kebab/snake_case) + `status: enforced` + `predicate` + `enforcement_site` + `model` + `fields` + `rationale` + `founding_sg` |
| Invariant مَعلوم لَكِن مُؤَجَّل (يَحتاج multi-model wiring أَو complex aggregation) | entry بِـ `status: deferred` + `predicate: null` + `enforcement_site: null` + **`remove_by_session: J-RX.Y.Z`** إلزاميّ (Rule #11 cross-reference) |
| ادّعاء «session complete» يَلمِس Pydantic model عَلى DAL ≥ B run-time path | يَتَطَلَّب grep لِـ pairs of fields ⇒ إِمّا (أ) أَضِف cross-field validator، أَو (ب) أَضِف deferred entry، أَو (ج) وَثِّق صَراحَةً «لا cross-field invariant مَطلوب» في الـ closure note |

#### الـ 4 founding invariants (J-R7.RULE74.1)

| # | Invariant | Predicate | Enforcement site | Founding scenario |
|---|---|---|---|---|
| 1 | CG داخِل الجِسم | `cg_within_frame(cg_x_m, length_m)` | `VehicleDraft::_validate_cross_field_invariants` | `cg=10 m` على `length=1 m` يَمُرّ في الـ pre-Rule-74 |
| 2 | Wall أَنحَف مِن radius | `wall_under_radius(wall_mm, diameter_m)` | `FrameSpec::_validate_cross_field_invariants` | `wall==radius` يَمُرّ + يَستَهلِك Barrowman + بَعدها `structural_model.cpp:73` يَنفجِر |
| 3 | Payload ≤ wet mass | `payload_within_wet_mass(payload, wet)` | `VehicleDraft::_validate_cross_field_invariants` | `payload=100 000 kg` على `wet=12.5 kg` يَمُرّ |
| 4 | Propellant ↔ kind | `propellant_kind_consistent(kind, prop_kg)` | `VehicleDraft::_validate_cross_field_invariants` | `kind='solid'` + `prop_kg=0` يَمُرّ في catalog path |

#### الـ 7 deferred invariants (J-R7.RULE74.2 wider sweep)

| # | Invariant | Why deferred |
|---|---|---|
| ignition_delay_bounded_by_prev_burn | يَحتاج pair-wise stage iteration + access to prev stage's `burn_time_s` | Multi-stage cross-reference complexity |
| multistage_requires_non_boost_role | يَحتاج aggregation عَبر كُلّ الـ stages لِفَحص role mix | List comprehension + role enum logic |
| inertia_condition_number_bounded | يَحتاج numpy/eigenvalue تَحليل عَلى `_MassAnchor.inertia_kgm2` | Heavier dependency + condition-number tolerance |
| cg_shift_direction_aft_to_forward | يَحتاج فَهم semantic لِـ "tail-mounted propellant" | Configuration-dependent invariant |
| cg_under_90_percent_length | محافِظ — قَد يَمنَع legitimate edge cases (CG at tail design study) | Needs operator override knob (Rule #47 expert) |
| mission_target_within_vehicle_capability | يَحتاج cross-model wiring vehicle ↔ mission + Rule #34 estimator | Bridges 2 drafts — much larger scope |
| wing_aspect_ratio_bounded | يَحتاج K-factor calibration vs vehicle family (glider vs missile) | Needs operator-tagged constant per family |

كُلّ deferred entry يَحمِل `remove_by_session: J-R7.RULE74.2` صَريح — Rule #11 + Rule #60 (advisory sunset) يَفرِضان أَنّها لن تُنسى.

#### Anti-patterns ✗ + Patterns ✓

```python
# ✗ النَمَط 1: per-field validator فَقَط (Rule #32 envelope) بِلا cross-check
class FrameSpec(_AliasModel):
 length_m: float = Field(..., ge=0.1, le=50.0)   # OK individually
 diameter_m: float = Field(..., ge=0.01, le=5.0)  # OK individually
 wall_thickness_mm: float = Field(..., ge=0.1, le=50.0)  # OK individually
 # ← لا cross-field check — wall = 50 mm + diameter = 0.10 m (radius 50 mm)
 # ← يَمُرّ، الـ structural_model.cpp:73 يَنفجِر لاحِقاً

# ✓ النَمَط 1: cross-field validator يَستَدعي shared predicate
class FrameSpec(_AliasModel):
 length_m: float = Field(..., ge=0.1, le=50.0)
 diameter_m: float = Field(..., ge=0.01, le=5.0)
 wall_thickness_mm: float = Field(..., ge=0.1, le=50.0)
 @model_validator(mode="after")
 def _validate_cross_field_invariants(self) -> "FrameSpec":
 from ._invariants import collect_violations, wall_under_radius
 violations = collect_violations([
 ("wall_under_radius",
 wall_under_radius(self.wall_thickness_mm, self.diameter_m),
 f"wall_thickness_mm={self.wall_thickness_mm} mm leaves no "
 f"inner cavity for diameter_m={self.diameter_m} m"),
 ])
 if violations: raise ValueError("; ".join(violations))
 return self

# ✗ النَمَط 2: invariant مُعَرَّف في الكود لَكِن غَير مُسَجَّل في الـ registry
@model_validator(mode="after")
def _my_cross_check(self) -> "MyModel":
 if self.a > self.b:
 raise ValueError("a must be <= b")  # ← ad-hoc، الـ gate لا يَعرِفها
 return self

# ✓ النَمَط 2: invariant مُسَجَّل في CROSS_FIELD_INVARIANTS.yaml + predicate في _invariants.py
# docs/system/CROSS_FIELD_INVARIANTS.yaml:
# - id: a_under_b
#   status: enforced
#   predicate: a_under_b   # ← function في _invariants.py
#   enforcement_site: my_module.py::MyModel::_my_cross_check
#   model: MyModel
#   fields: [a, b]
#   rationale: "a must not exceed b — explanation"

# ✗ النَمَط 3: deferred invariant بِلا remove_by_session
- id: complex_invariant
  status: deferred
  predicate: null
  enforcement_site: null
  # ← لا remove_by_session — silent debt الـ gate يَرفُض

# ✓ النَمَط 3: deferred + tracked
- id: complex_invariant
  status: deferred
  predicate: null
  enforcement_site: null
  remove_by_session: J-R7.RULE74.2  # ← Rule #11 + Rule #60 cross-reference
```

#### Pattern Reference

- **flagship predicate library**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/_invariants.py` (4 founding predicates، pure functions، testable مُستَقِلَّة، Rule #20 deterministic)
- **flagship registry**: `@/home/yoga/FULL/m13/docs/system/CROSS_FIELD_INVARIANTS.yaml` (4 enforced + 7 deferred)
- **enforcement instance #1**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::FrameSpec::_validate_cross_field_invariants` (wall_under_radius)
- **enforcement instance #2-#4**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::VehicleDraft::_validate_cross_field_invariants` (cg + payload + propellant-kind)
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_cross_field_invariants.py` + `tools/tests/test_check_cross_field_invariants.py` (8 unit tests — Rule #59 compliance)
- **invariant tests**: `@/home/yoga/FULL/m13/py_glue/tests/test_vehicles_cross_field_invariants.py` (11 tests — 2 per founding invariant + 1 baseline + 1 aggregation + 1 SG-10 reproduction)

#### Scope

تَنطَبِق على:
- كُلّ Pydantic model في `py_glue/m13_py/server/*.py` يَحوي 2+ field يَرتَبِطان فيزيائياً
- كُلّ Pydantic model في DAL ≥ B run-time path الَّذي يَستَهلِك runtime physics (vehicles.py، missions.py، schemas.py::RunRequest sub-models، gnc_config.py)
- إضافات `audience: operator` Pydantic fields الَّتي تَرتَبِط بِـ field آخَر فيزيائياً (Rule #47 cross-reference)

لا تَنطَبِق على:
- DAL D pure UI models (theming، sidebar — لا فيزياء)
- Per-quantity bounds (Rule #32 يَتَكَفَّل بِها — لا تُكَرَّر هُنا)
- Schema shape parity (Rule #14)
- Generated code (الـ generator يَفرِض الـ contract في الـ template)
- Test fixtures (intentional violations لِـ adversarial testing)

#### Enforcement (مُجَدوَل بَعد J-R7.RULE74.1)

- **CI gate** `tools/check_cross_field_invariants.py` — wired blocking في `.github/workflows/test.yml` (founded blocking لا advisory — الـ founding scope صَغير + الـ 4 invariants أُنشِئَت مَع 116 vehicle tests passing فَلا legacy debt حاليّ)
- **`docs/system/CROSS_FIELD_INVARIANTS.yaml`** — schema versioned (`schema_version: 1`) + 4 enforced + 7 deferred
- **`MOCK_DEBT.yaml::cross-field-invariant-deferred-7`** — يُسَجِّل الـ 7 invariants المُتَبَقّيَة بِـ `remove_by_session: J-R7.RULE74.2` (Rule #62 taxonomy + Rule #11 closure discipline)
- **session closure note** يَتَطَلَّب: «Rule #74: N invariants added (X enforced + Y deferred) + grep أَكَّدَ لا cross-field pairs بِلا check»

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #74 |
|---|---|---|
| **#32** Physical Envelope | per-quantity bounds | #74 يُكَمِّل: #32 يَفحَص كُلّ scalar وَحدَه، #74 يَفحَص العَلاقَة بَين 2+ scalar |
| **#14** Schema Parity | TS ↔ Python shape | #74 يَفحَص الـ relationship بَعد ما #14 يَتَأَكَّد مِن الـ shape |
| **#16** Runtime Reach | UI option → consumer | #74 يَمنَع الـ consumer مِن استِهلاك pairs غَير مُمكِنَة فيزيائياً |
| **#13** Fail-loud | الفَشَل يَخرُج | #74 يَستَخدِم `ValueError` → HTTP 422 + رِسالَة مَفهومَة لِلمُشغِّل |
| **#15** Root-Cause | لا band-aid | #74 يَسُدّ الـ root cause لِكُلّ silent-pass-on-garbage-physics scenario |
| **#23** Reusability | shared helper بَدَل copy-paste | predicate library مُشتَرَكَة بَين الـ validators (Rule #23 compliance) |
| **#59** Test-the-Tester | كُلّ gate لَه ≥5 tests | CI gate لَه 8 unit tests + الـ 4 enforced invariants لَها 11 invariant test |
| **#62** Registry Taxonomy | كُلّ registry لَها taxonomy | الـ `CROSS_FIELD_INVARIANTS.yaml` يَحوي `taxonomy` ضِمنياً عَبر `status` enum |
| **#58** Rule-system self-audit | meta-rule | #74 founding instance لِـ #58 — اكتِشاف فِئَة كامِلَة (cross-field) بِسُؤال المُستَخدِم |

الـ 9 rules مَعاً = «الـ field صَحيح وَحدَه (#32) + الـ shape مُتَّفِق (#14) + الـ consumer يَستَهلِكه (#16) + الـ relationship مَع غَيره فيزيائيَّة (#74) + لَو فَشَل يَخرُج بِصَوت (#13) + الإصلاح جَذريّ (#15) + الكود مُشارَك (#23) + الـ gate مُختَبَر (#59) + الـ registry مَحكومَة (#62) + الـ rule system نَفسه ناضِج (#58)».

#### F74 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F74 | Cross-field invariant gap (Pydantic model يَحوي 2+ field يَرتَبِطان فيزيائياً، كُلّ field يَجتاز per-quantity bounds Rule #32 وَحدَه، لَكِنّ العَلاقَة بَينهما مُستَحيلَة فيزيائياً — `cg=10 m` على `length=1 m`، `wall==radius`، `payload > wet mass`، `propellant > 0` على `kind='warhead'`، إلخ — الـ Pydantic يَقبَل، الـ trajectory simulator يَستَهلِك القِيَم، الـ run يَنتَهي بِـ `status='pass'` عَلى garbage فيزياء، الـ operator يَوَقِّع عَلى نَتائِج كاذِبَة، الـ certification reviewer يَحصُل عَلى DO-178C evidence مَبنيَّة عَلى inputs مُستَحيلَة — 11 سيناريو وَجَدَهم SG-10 audit في `VehicleDraft` وَحدَه، نَفس النَمَط يَتَكَرَّر في `SimulationScenarioDraft` + `RunRequest` + كُلّ Pydantic model بِـ 2+ field مُتَرابِط) | Rule #74 `py_glue/m13_py/server/_invariants.py` (shared predicate library — pure functions، testable مُسَتَقِلَّة) + `docs/system/CROSS_FIELD_INVARIANTS.yaml` (registry بِـ status enforced/deferred + remove_by_session لِلـ deferred) + `tools/check_cross_field_invariants.py` (CI gate — schema completeness + predicate exists + enforcement_site greps + deferred-has-remove_by_session) + 8 unit tests `tools/tests/test_check_cross_field_invariants.py` (Rule #59 compliance) + 11 invariant tests `py_glue/tests/test_vehicles_cross_field_invariants.py` (negative+positive لِكُلّ founding invariant + multi-violation aggregation + SG-10 full reproduction) + 4 founding enforced (cg_within_frame + wall_under_radius + payload_within_wet_mass + propellant_kind_consistent) + 7 deferred tracked في `MOCK_DEBT.yaml::cross-field-invariant-deferred-7` مَع `remove_by_session: J-R7.RULE74.2` + cross-reference Rules #13/#15/#23/#32/#47/#58/#59/#62 |
| **F75** | **Cross-stage pin drift** (sign-off لِـ artifact يَعتَمِد على آخَر بِلا pin → الـ dependency يَتَغَيَّر بَعد التَوقيع → certification chain تَنكَسِر صامِتاً، الـ verify endpoint لا يَكشِف لِأنّه لا يَملِك pins يُقارِنها — Stage 2 mission deep inspection D-MIS-2 founding: `missions.py::sign_simulation_scenario` 0 vehicle pin checks، الـ Page 2.10 يَدَّعي «pins its hash against the signed vehicle artifact» كَ documentation-only) | Rule #75 `dependency_pins: Dict[artifact_kind, str]` field في كُلّ signed record + sign endpoint validation (raise 409 لَو dependency unsigned) + `verify-chain` endpoint لِكَشف drift + `tools/check_dependency_pins.py` CI gate + cross-reference Rules #1/#10/#16/#47/#49/#67/#75 |
| **F76** | **Unvalidated authority reference** (authority endpoint يَقبَل string entity ID بِلا فَحص وُجود/seal → الـ lock يُوَقَّع على entity وَهميَّة (`control_id = "FAKE_CONTROLLER"`، `board_id = "nonexistent"`، `rocket_id = "deleted_rocket"`) → الـ burn pipeline يَفشَل لاحِقاً أَو يَبني firmware بِـ default fallback → certification chain غَير قابِلَة لِلتَحَقُّق — Stage 2 deep inspection D-MIS-4 + D-MIS-10: `lock_simulation_scenario_selection` كانَ يَفحَص فَقَط أنّ السَلاسِل سَلاسِل (1-64 chars)، الـ comment يُبَرِّر «نَتَجَنَّب enum لِنَنجو مِن rename» — false economy؛ الـ existing test fixtures نَفسها (`optimal_pn` + `pseudo_inverse`) كانَت تَستَخدِم IDs غَير مُسَجَّلَة وَ تَنجَح، دَليل حَيّ على الـ silent backdoor؛ **closed J-R7.RULE76.MISSIONS 2026-06-04** — الـ lock surface ✅، الـ burn + cert_pack ⏳ deferred ضِمن MOCK_DEBT) | Rule #76 `_authority_validators.py` shared module (Rule #23 reusability) + `validate_rocket_exists` + `validate_board_exists` + `validate_algorithm_exists(kind)` + DEPRECATIONS lane (Rule #24) + `gnc_factories.list_*_backends()` inventory helpers pinned للـ runnable SSOT (Rule #16) + HTTP 422 envelope مُوَحَّد (`{message, reason, rule, field, invalid_value, kind}`) + 21 wire tests + 261/261 mission + vehicle sweep |
| **F77** | **Cross-tab silent state drift** (Wizard A's state يَتَغَيَّر صامِتاً عِندَ تَعديل المُشغِّل لِـ wizard B في tab آخَر → الـ badges تَظهَر وَ تَختَفي بِلا تَفسير → المُشغِّل يَفقُد الثِقَة بِالـ UI أَو يَتَخَذ قَرار خاطِئ على state غَير مُحَدَّث — Stage 2 deep inspection D-MIS-7: `MissionWizardLayout.vue` يَستَخدِم `useVehicleStore().draft.cloneSource` reactive كَ baseline key، تَغييره في tab آخَر يُغَيِّر الـ baseline في الـ tab الحاليّ بِلا warning) | Rule #77 `BroadcastChannel('wizard-state-change')` infrastructure في `web/src/lib/cross-tab.ts` (shared helper — Rule #23) + toast notifications مَع timestamp + implication + baseline snapshot في signedHash (Rule #75 cross-reference) + `CROSS_TAB_STATE.yaml` registry + `tools/check_cross_tab_coherence.py` |
| **F78** | **Hash drift under schema evolution** (Pydantic schema يَتَطَوَّر — إضافَة default، rename field — الـ stored records تُعاد تَهيئَتها بِالـ new schema عِندَ الـ load → الـ `_draft_hash` مَع `exclude_none=True` يَستَخدِم الـ new default → الـ hash يَتَغَيَّر → verify السابِق يَفشَل صامِتاً → المُفَتِّش يَرى «mismatch» رَغم أنّ المُشغِّل لَم يَلمَس شَيئاً — Stage 2 deep inspection D-MIS-8: `missions.py::_HASH_EXCLUDE = {"createdAt", "lastEditedAt"}` بِلا `schema_version` field في الـ payload + بِلا migration safety + بِلا CI fixtures) **✅ closed J-R7.RULE78.1 (2026-06-04)** | Rule #78 versioned dispatching: `_hash_stability.py` shared module (Rule #23) بِـ `compute_draft_hash_v1` + `compute_manifest_hash_v1` + dispatchers مَع `UnknownDraftHashAlgorithmError`/`UnknownManifestHashAlgorithmError` (Rule #13) + Record-level `signed_hash_algorithm_version` + `lock_hash_algorithm_version` Pydantic fields (default 1، Rule #47 operator-tagged) + sign endpoints stamp explicit + verify endpoints dispatch on captured version + `HASH_STABILITY_FIXTURES.yaml` (4 founding exemplars: 2 mission + 2 vehicle) + `tools/check_hash_stability.py` CI gate (blocking في pr-fast + release-gate) + 9 unit tests (Rule #59) + 15 critical-scenario tests + `tools/migrate_hash_schema.py` skeleton template + TS parity fields (`signedHashAlgorithmVersion` + `lockHashAlgorithmVersion`، 34/34 SCHEMA_PAIRS pass Rule #14). Design: الـ version على الـ Record (لا داخل الـ Manifest body) فَ adding it = pure no-op على wire = 270/270 existing tests passing بِلا migration |
| **F79** | **Opaque dict schema drift** (`Optional[Dict[str, Any]]` field يَتَطَوَّر inner keys بِدون wire-level validation → typos في key names مَثَلاً `missDistance_m` بَدَل `miss_distance_m` تَمُرّ صامِتاً (الـ `extra="forbid"` لا يَنطَبِق داخِل dicts، الـ `Any` تَقبَل كُلّ شَيء) → الـ runtime يَستَخدِم default values → الـ migration helpers تَكتَشِف بَعد فَوات الأَوان — Stage 2 deep inspection D-MIS-9: 4 historic migrations في `missions.py` `loadDraft` (`migrateLaunchWindowKeys` + `migrateMovingTargetManeuver` + `migrateSuccessAbortCasing` + windowKeys) كُلّها reactive بَعد كَشف الـ drift) | Rule #79 TypedDict companion في `<module>_inner_types.py` لِكُلّ `Optional[Dict[str, Any]]` (TypedDict + type hints + audience tag — Rule #47) + `OPAQUE_FIELD_MIGRATIONS.yaml` registry مَع `from_key` + `to_key` + `migration_function` + `from_session` + `tools/check_opaque_fields.py` CI gate (يَفحَص: كُلّ Dict[str, Any] لَه TypedDict + كُلّ inner key مُسَتَخدَم مُسَجَّل + كُلّ migration مُسَجَّلَة) |

#### السُؤال 66 في الـ checklist

**Cross-field invariant discipline (Rule #74)** — هَل كُلّ Pydantic model جَديد في DAL ≥ B run-time path يَحوي 2+ field يَرتَبِطان فيزيائياً لَه `@model_validator(mode="after")` يَستَدعي predicate(s) مُشتَرَكَة مِن `_invariants.py`؟ هَل كُلّ invariant جَديد مُسَجَّل في `docs/system/CROSS_FIELD_INVARIANTS.yaml` مَع `id` + `status: {enforced \| deferred}` + `predicate` + `enforcement_site` + `model` + `fields` + `rationale` + `founding_sg`؟ هَل كُلّ `status: deferred` entry يَحمِل `remove_by_session: J-RX.Y.Z` صَريح (Rule #11 + Rule #60 cross-reference)؟ هَل `tools/check_cross_field_invariants.py` يَجتاز (schema + predicate-exists + enforcement_site-greps + deferred-has-remove_by_session)؟ هَل كُلّ `@model_validator` يَستَدعي `collect_violations()` بَدَل raise مَنفَرِد (لِجَمع كُلّ الـ failures في رِسالَة واحِدَة، Rule #13 + UX consideration)؟ هَل `_invariants.py` predicates pure functions (لا I/O، لا global state — Rule #20 deterministic، Rule #23 reusable)؟ هَل أَيّ Pydantic model جَديد بِـ 2+ field يَفلِت بِدون cross-field check؟ هَل أَيّ existing model يَحوي pair جَديد مُضاف لاحِقاً بِدون cross-field validator؟ السُؤال الحاسِم: «هَل أَيّ زَوج/ثُلاث/N حُقول يُمكِن تَهيئَتها بِقِيَم كُلّ مِنها صَحيحَة وَحدَها لَكِنّ التَركيب مُستَحيل فيزيائياً؟ → invariant جَديد إِمّا enforced أَو deferred + tracked»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-74` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
