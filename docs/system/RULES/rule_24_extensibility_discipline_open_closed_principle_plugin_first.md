> Rule #24 — Extensibility Discipline (Open-Closed Principle + Plugin-First)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #24 — Extensibility Discipline (Open-Closed Principle + Plugin-First)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم الخامِس في يَوم واحِد: «المُتَطَلَّبات تَتَغَيَّر مَع الزَمَن. الكود يَجِب أن يَستَوعِب تَغييرات صَغيرَة عَبر تَوسيع، لا إعادَة كِتابَة كامِلَة. تَستَطيع إضافَة controller جَديد (LQR ثُمّ NMPC) بِدون كَسر الـ PID القَديم. هَل القاعِدَة مَوجودَة؟». الـ audit كَشَفَ أنّ المَفهوم مَوجود ضِمنياً عَبر **7 مَواضِع** (`jihad::gnc::registry.hpp:10` comment صَريح «NO hardcoded if-else for algorithm selection» + 4 `JIHAD_REGISTER_*` macros لِـ guidance/control/navigation/allocation + Section 6.1 HAL convention + schema versioning مَع 2 migration tools + 200+ `Optional[]` discipline + `applicable_classifications`/`applicable_profiles` declarative tags + `BASELINE_REGISTRY.yaml` YAML-driven extension). الالتِزام الحاليّ **~65-75%** — أَعلى مِن Rules #22 (~50-60%) و #23 (~55-65%) لَكِنّ أَدنى مِن Rule #21 (~80%) لِأنّ الـ infrastructure C++ ناضِجَة جِدّاً (registry + macros + HAL + schema versioning) لَكِنّ **smoking gun واحِد قاتِل**: `py_glue/m13_py/server/gnc_factories.py` يَحوي **32 if-else dispatch branch على string id رَغم أنّ الـ registry مَوجود + الـ C++ comment صَريح بِمَنع هذا النَمَط بِالضَبط** — يَعني الـ Python glue هو exactly الـ anti-pattern الَّذي الـ C++ يَمنَعه explicit.
>
> Rule #23 يَسأَل: «هَل استَخرَجت الكود المُشتَرَك (DRY)؟». **Rule #24 يَسأَل: «هَل أَستَطيع إضافَة variant جَديد بِدون تَعديل الكود القائِم (OCP)؟»**. نَفس الـ mechanism (abstract interface + registry) يَخدُم الاثنَيْن، لَكِنّ السُؤال مُختَلِف: #23 يَنظُر لِلماضي («هَل كَرَّرنا؟»)، #24 يَنظُر لِلمُستَقبَل («هَل سَنَتَكَرَّر؟»). الـ 4 rules السابِقَة (#20-#23) تُكَمِّل ISO 25010 quality pillars، **#24 يُضيف مَبدَأ Meyer 1988 / Martin 2003** (Open-Closed Principle) كَ خامِس rule في الـ Quality Quintet.

#### القاعِدَة في سَطر واحِد

> **«إضافَة variant جَديد (algorithm، driver، sensor، vehicle class، board profile، wizard stage، mission type) يَجِب أن تَكون سَطر واحِد `JIHAD_REGISTER_*` macro أَو entry في YAML registry، **لا تَعديل لِكود قائِم**. الـ if-else cascade على string id ≥ 4 branches مَع registry مَوجود = blocker. الـ closed enum في hot path لِـ DAL ≥ B مَقصود فَقَط بِـ explicit `// CLOSED-ENUM:` policy comment + DAL safety rationale. الـ breaking API change يَتَطَلَّب deprecation lane (`AvailabilityStatus::Deprecated` + ≥ 1 release warning + entry في `docs/system/DEPRECATIONS.yaml`).»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Algorithm / driver / sensor / backend dispatch | عَبر registry (`jihad::gnc::registry`، `embedded::hal::driver_registry`، أَو نَظير). **مَمنوع** if-else cascade ≥ 4 branches على string id إذا كانَ الـ registry مَوجود لِلـ category. الـ Python factory + الـ TS store يَستَدعيان `registry.create(id, config)`، لا if-else manual dispatch |
| Schema evolution | الـ wire schema يَحمِل `version: {major, minor}` (مَوجود في `universal_spec_v2.json`) + migration tool عِندَ minor bump (`tools/migrate_*.py` pattern) + **Optional fields لِلـ forward-compat**: حُقول جَديدَة `Optional[T] = None` لا تَكسِر callers قائِمَة. **لِـ DAL ≥ B** (Rule #14 territory): `extra="forbid"` إلزاميّ مَع explicit coordinated TS+Python release. **لِـ DAL D experimental**: `extra="ignore"` مَع warning مَسموح، مَع entry في `MOCK_DEBT.yaml::forward_compat_waiver` |
| Closed enum في DAL ≥ B hot path | يَحمِل comment صَريح: `// CLOSED-ENUM (Rule #24): extending FrameType requires {list of N files} edits + DAL B review. Rationale: {N values cover X% of use cases; adding new = architectural decision}`. الـ enums **بِدون** comment = blocker بَعد J-R7.13.4 enforcement |
| Breaking API change | يَتَطَلَّب deprecation lane: (a) `AvailabilityStatus::Deprecated` على الـ algorithm/field/endpoint، (b) soft warning في logger/UI لِـ ≥ 1 release، (c) entry في `docs/system/DEPRECATIONS.yaml` مَع `removed_in_release: J-RX.Y.Z`، (d) migration tool لَو الـ wire format يَتَغَيَّر. الـ breaking change المُباشِر بِلا lane = blocker |
| New feature addition (algorithm، driver، wizard stage، schema field) | يَتَطَلَّب في الـ closure note إجابَة صَريحَة: «الـ feature يُضاف عَبر [registry macro / abstract interface implementation / Optional field / YAML entry]، صِفر edits في الكود القائِم خارِج الـ implementation + binding». الـ N-file edit لِإضافَة variant = entry في `MOCK_DEBT.yaml::extensibility_debt` مَع `remove_by_session` صَريح |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: if-else cascade على string id رَغم وجود registry (gnc_factories.py:225-263 الحاليّ)
def build_guidance_backend(name: str, *, params=None):
    g = (name or "passthrough").lower()
    if g == "passthrough": return m13_py.gnc.PassthroughGuidance()
    if g == "pn":          return m13_py.gnc.ProportionalNavigationGuidance(_make_pn_config(params))
    if g == "apn":         return m13_py.gnc.AugmentedPnGuidance(_make_pn_config(params))
    # ... 10 more `if g == "..."` branches ...
    raise ValueError(f"Unknown: {name}. Supported: passthrough, pn, ...")
    # ← adding new algorithm = edit dispatcher + docstring + error message
    # ← الـ jihad::gnc::registry مَوجود لَكِنّ هذا الـ caller يَتَجاهَله

# ❌ النَمَط 2: closed enum بِدون policy comment
enum class FrameType { ECI, ECEF, NED };
// ← adding FrameType::WGS84 = edit + كُلّ switch statement (grep ضَخم)
// ← لا توثيق لِلـ blast radius، لا rationale لِلـ closure

# ❌ النَمَط 3: breaking change بِلا deprecation lane
class VehicleDraft(BaseModel):
    # pid_kp: Optional[float] = None  ← removed في v3 silently
    control_params: ControlParams      ← الـ caller الَّذي يُرسِل pid_kp يَفشَل بِـ 422 غامِض
# لا warning، لا migration tool، لا DEPRECATIONS.yaml entry

# ❌ النَمَط 4: extra="forbid" + new TS field بِدون coordinated Python release
# TS side (deployed):     interface VehicleDraft { ..., newExperimentalField: number }
# Python side (not yet):  class VehicleDraft(_AliasModel):  # extra="forbid"
# الـ wizard يُرسِل { ..., newExperimentalField: 42 } → 422 + الـ user يَرى رسالَة Pydantic غامِضَة
# الإصلاح: إِمّا coordinated release، أَو extra="ignore" + warning + MOCK_DEBT entry
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: registry dispatch (1 سَطر، يَفتَح N options بِلا تَعديل)
def build_guidance_backend(name: str, *, params=None):
    config = _build_guidance_params(name, params)  # shared helper
    return m13_py.gnc.guidance_registry().create(name, config)
# Adding new algorithm = JIHAD_REGISTER_GUIDANCE(NewAlgo, "new", ...) فَقَط
# الـ factory أَعلاه يَكتَشِفه تِلقائياً عَبر static-init self-registration

# ✅ النَمَط 2: closed enum مَع explicit policy comment
// CLOSED-ENUM (Rule #24): adding FrameType requires:
//   - all switch statements (`grep "switch.*frame_type"` = 12 sites)
//   - dynamics/frame_transforms.cpp (rotation matrices + Jacobians)
//   - core_cpp/tests/test_frame_transforms.cpp (round-trip parity)
//   - DAL B reviewer pass (frame errors = catastrophic per SR-NAV-FRAME-001)
// Rationale: ECI/ECEF/NED/BODY cover 99% of use cases; adding new frame =
// architectural decision requiring SR + reviewer signoff, NOT casual extension.
enum class FrameType { ECI, ECEF, NED, BODY };

# ✅ النَمَط 3: deprecation lane (soft warn → migration tool → hard remove)
class VehicleDraft(_AliasModel):
    pid_kp: Optional[float] = Field(
        None,
        deprecated="Use control_params.pid_kp instead. Removed in v4 (J-R8.5.0).",
    )
    control_params: Optional[ControlParams] = None
# + docs/system/DEPRECATIONS.yaml entry:
#   - field: VehicleDraft.pid_kp
#     deprecated_in: J-R7.6.0
#     removed_in: J-R8.5.0
#     migration: tools/migrate_v3_pid_to_control_params.py

# ✅ النَمَط 4: Optional field لِلـ forward-compat بِدون كَسر extra="forbid"
class VehicleDraft(_AliasModel):
    # extra="forbid" يَبقى لِـ Rule #14 territory
    seeker_config: Optional[SeekerOverride] = None  # ← TS يَكتُبها OR يَتَجاهَلها
    # adding new seeker_config sub-field = Optional في SeekerOverride (Recursive)
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `if g == "pid": ... elif g == "lqr": ...` × 32 في `gnc_factories.py` | `registry.create(name, config)` | adding new controller = 1 macro line بَدَل 3-file edits (factory + binding + docstring) |
| `enum class FlightPhase { PRELAUNCH, BOOST, COAST, TERMINAL }` بِدون comment | `// CLOSED-ENUM (Rule #24): adding requires {sites}. Rationale: ...` | الـ blast radius مَخفِيّ، الـ extension تَفشَل صامِتاً عِندَ switch بِدون `default:` |
| Schema field removed مُباشَرَةً | `Deprecated` annotation + 1 release warning + migration tool | الـ callers الـ external (firmware، archives، replayed runs) تَفشَل صامِتاً |
| `extra="forbid"` + TS-only experimental field | إِمّا coordinated release، أَو DAL D `extra="ignore"` + MOCK_DEBT entry | الـ 422 رسالَة غامِضَة، الـ wizard يَبدو مَكسوراً، Rule #14 + Rule #13 تَنطَلِقان مَعاً |
| Adding 14th controller = 14th `JIHAD_REGISTER_GUIDANCE` ✅ + 14th if-branch في Python factory ❌ | الـ macro فَقَط، الـ factory يَستَخدِم registry | الـ work duplicated، الـ maintenance N-fold |
| Vue store dispatch بِـ `switch (kind)` × 13 case | lookup table `const HANDLERS = { kind1: ..., kind2: ... }` | adding new kind = 1 entry بَدَل case + break edit |
| New algorithm بِلا `applicable_profiles` (mcu/linux/accelerated) | declarative tag في `*.deps.yaml` + algorithm metadata | Rule #8 violation، wizard لا يَعرِف الـ filtering |
| `tools/migrate_*.py` غَير مُجَدوَل لِكُلّ schema minor bump | كُلّ `schema_version.minor` bump → migration tool في نَفس الـ commit | الـ user عِنده v2 archives يَفشَل بَعد deploy v3 |
| الـ AvailabilityStatus::Deprecated value مَوجود لَكِنّ 0 algorithm يَستَخدِمه | كُلّ algorithm سَيُحذَف يُعلَن Deprecated أَوَّلاً | الـ infrastructure مُهدَرَة، الـ breaking changes مُباشِرَة |
| Adding new wizard stage = 8 ملَفّات edit | `BaseWizardFooter/Nav.vue` (Rule #23) + registry-driven page list | Rule #23 + Rule #24 combined: extraction + OCP |
| Closed-set field validation (mission_class enum hardcoded في Python + TS + manifest) | canonical taxonomy في `shared/schemas/enums/` + codegen | Rule #14 enum parity + Rule #24 extensibility — adding new mission class = 1 YAML entry |

#### Pattern Reference (لِلتَقليد)

- **Plugin registry flagship**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/registry.hpp:1-280` — الأَكثَر نُضجاً في الـ codebase. comment صَريح في السَطر 10 «NO hardcoded if-else for algorithm selection». `JIHAD_REGISTER_GUIDANCE/CONTROL/NAVIGATION/ALLOCATION` macros + 4 thread-safe registries + `filter_by_capabilities()` + `AvailabilityStatus` (Available/Beta/Experimental/Deprecated) + `param_schema` JSON Schema. الـ instance المِثاليّ لِـ OCP في JIHAD.
- **HAL interfaces (Section 6.1)**: `@/home/yoga/FULL/m13/embedded/hal/i_imu.hpp` + 25 sibling interfaces. adding ICM-45686 driver = إنشاء `embedded/drivers/imu/icm45686/icm45686_driver.{hpp,cpp}` بِدون لَمس EKF/runtime/HAL factory base.
- **Schema versioning**: `@/home/yoga/FULL/m13/web/public/data/rocket_models/_schema/universal_spec_v2.json:15` — `schema_version: {major, minor}` + `tools/migrate_universal_spec_v2_to_v3.py` (~190 LOC، idempotent، 47/47 catalog files). نَفس الـ pattern لِكُلّ schema evolution.
- **`applicable_*` declarative tags**: `@/home/yoga/FULL/m13/AGENTS.md` Rule #18 (`applicable_classifications` لِكُلّ controller) + Rule #8 (`applicable_profiles` لِكُلّ algorithm). adding new vehicle class = 1 tag في `*.deps.yaml` بَدَل touching كُلّ algorithm.
- **`BASELINE_REGISTRY.yaml`**: `@/home/yoga/FULL/m13/docs/system/BASELINE_REGISTRY.yaml` (Rule #19). adding new algorithm baseline = 1 YAML entry + 1 CSV + 1 `.meta.yaml`، صِفر code edits.
- **`AvailabilityStatus::Deprecated`** (mechanism جاهِز، لَم يُستَخدَم على algorithm class بَعد): `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/registry.hpp:43-48` — الـ enum value مَوجود لَكِنّ 0 algorithm class يَستَخدِمه (الـ scheduler_usage lane أَدناه يُؤَسِّس الـ pattern بِشَكل مُختَلِف؛ algorithm-class deprecation سَيَتبَعه عِندَ أَوَّل breaking algorithm change).
- **Deprecation lane registry + gate** (✅ مَبنيّ J-GS.QNORM.F، 2026-06-02): `@/home/yoga/FULL/m13/docs/system/DEPRECATIONS.yaml` (canonical registry، schema مُوَثَّقَة في header) + `@/home/yoga/FULL/m13/tools/check_deprecation_lane.py` (CI gate، 8 tests في `tools/tests/test_check_deprecation_lane.py`). أَوَّل entry حَيّ: `three-loop-scheduler-classical-for-wide-envelope` — الـ classical `ThreeLoopScheduler` deprecated لِـ cruise/SAM/SRBM/HGV archetypes (q variation > 5×) لَكِنّ يَبقى valid لِـ A1_tactical. الـ install-time warning sink مَبنيّ في `@/home/yoga/FULL/m13/core_cpp/src/gnc/scheduler_deprecation.cpp` + wired في `@/home/yoga/FULL/m13/core_cpp/src/gnc/three_loop_autopilot.cpp::set_schedule` — يَنبَعِث رِسالَة `stderr` (نَمَط `heap_guard.cpp:64`) عِندَ install schedule بِـ q ratio > 5. هذا أَوَّل `kind: scheduler_usage` entry في الـ registry — Rule #24 archetype-scoped deprecation pattern لِكُلّ feature deprecated فقط لِسُبسِت مِن consumers، لَيس عالمياً.
- **Anti-pattern reference الحَيّ** (الَّذي أَسَّس القاعِدَة): `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_factories.py:225-263` — 13 `if g == "..."` في `build_guidance_backend` رَغم أنّ `m13_py.gnc.guidance_registry()` مَوجود. + `build_autopilot_backend:341-381` 10 branches. + `build_navigation_backend` ~5 branches. = 32 dispatch decisions يَجِب refactor إلى registry calls.

#### Scope

تَنطَبِق على:
- **Algorithm dispatch**: `py_glue/m13_py/server/gnc_factories.py` + كُلّ `*_factories.py` + `web/src/stores/*.ts` (Vue stores بِـ kind-based dispatch) + `core_cpp/src/gnc/algorithm_registrations.cpp` (الـ macros تَنتَشِر لِكُلّ algorithm جَديد)
- **Driver/sensor dispatch**: `embedded/hal/hal_driver_registry.cpp` + `embedded/drivers/*/*.cpp` (الـ self-registration pattern)
- **Schema evolution**: `web/public/data/rocket_models/_schema/*.json` + `shared/schemas/**` + كُلّ Pydantic model يَعبُر الـ wire (`py_glue/m13_py/server/{vehicles,missions,gnc_config,burn,...}.py`)
- **Closed enums في DAL ≥ B**: `core_cpp/include/jihad/**/types.hpp` + كُلّ `enum class` في flight code (130+ instances حالياً)
- **API endpoint deprecation**: `py_glue/m13_py/server/app.py` + كُلّ FastAPI router

لا تَنطَبِق على:
- DAL D pure UI (theming، animations، dashboard rendering) — الـ extensibility أَقَلّ أَهَمِّيَّة، الـ rapid prototyping مَقصود
- Test fixtures + golden files — الـ closed enum مَقصود (regression locked)
- Vendor 3rd-party deps في `_deps/` — خارِج JIHAD code
- Frozen reference `6DOF_v4_pure/` — لا يُحَدَّث
- One-shot scripts في `tools/` بِـ usage مَرَّة واحِدَة

#### Enforcement (مُجَدوَل J-R7.13.1 .. J-R7.13.4 — **4 sessions جَديدَة**)

- **J-R7.13.1** `tools/check_registry_dispatch.py` (~4h): يَفحَص `py_glue/m13_py/server/gnc_factories.py` + جَميع `*_factories.py` + Vue stores لِكَشف if-else cascade ≥ 4 branches على string id مَع registry مَوجود لِلـ category. allow-list لِـ state-machine dispatch (legitimate). يُسَجِّل الـ 32 cascade الحاليَّة كَ legacy debt في MOCK_DEBT.
- **J-R7.13.2** الـ refactor الفِعليّ (~6h): `gnc_factories.py:build_guidance_backend` + `build_autopilot_backend` + `build_navigation_backend` → سَطر واحِد عَبر `m13_py.gnc.{guidance,control,navigation}_registry().create(name, config)`. الـ params helper `_build_<kind>_params(name, params)` يَبقى لِـ Pydantic → C++ struct conversion، لَكِنّ الـ dispatch نَفسه يَنتَقِل لِلـ registry. + binding يَفتَح `*_registry()` لِـ Python (pybind11). + Adding pybind exposure لِـ `AvailabilityStatus`.
- **J-R7.13.3** `docs/system/DEPRECATIONS.yaml` schema جَديد (kind: api_field / endpoint / algorithm / config_key / schema_field / **scheduler_usage**) + `AvailabilityStatus::Deprecated` propagation إلى UI badges (wizard يَعرِض `[deprecated]` next to الـ algorithm — **مُؤَجَّل**) + soft warning logger في الـ Python factory (**مُؤَجَّل لِـ J-R7.33.x structured_logger**) + ✅ **`tools/check_deprecation_lane.py` مَبنيّ J-GS.QNORM.F (2026-06-02)** — يَفرِض schema completeness + valid kind + exactly-one-of-alias-pair (target/field، deprecated_in_release/deprecated_in، removed_in_release/removed_in، rationale/reason، tracker/owner) + الـ scheduler_usage contract (warning_emitted_at إلزاميّ) + duplicate-id catch. 8 tests في `tools/tests/test_check_deprecation_lane.py`. أَوَّل entry حَيّ: `three-loop-scheduler-classical-for-wide-envelope` (الـ classical three-loop scheduler deprecated لِـ cruise/SAM/SRBM/HGV envelopes حَيث q variation > 5×؛ الـ `ThreeLoopAutopilot::set_schedule` يَنبَعِث soft warning إلى stderr عَبر `jihad::gnc::deprecation::schedule_envelope_recommends_q_normalisation`). الـ UI badges + الـ Python factory soft warning يَبقَيان مُؤَجَّلَيْن (J-GS.QNORM.E + J-R7.33.x).
- **J-R7.13.4** `tools/check_closed_enum_policy.py` (~6h): يَفرِض `// CLOSED-ENUM (Rule #24):` comment + DAL rationale عَلى كُلّ `enum class` في `core_cpp/include/jihad/{nav,gnc,dynamics,estimator,fdir}/`. الـ enum بِلا comment = warning في DAL D، error في DAL ≥ B. + populate `MOCK_DEBT::extensibility_debt` بِالـ 130+ enum الحاليَّة كَ legacy debt مَع `remove_by_session` تَدريجيّ.

- **MOCK_DEBT entry** `extensibility_debt` kind لِكُلّ violation حاليّ:
  - `gnc-factories-cascade`: 32 if-else branches في `gnc_factories.py:225-470` رَغم وجود `jihad::gnc::registry` → J-R7.13.2
  - `closed-enum-no-policy`: 130+ enum class بِدون `// CLOSED-ENUM:` comment → J-R7.13.4
  - `deprecation-lane-unused`: `AvailabilityStatus::Deprecated` enum value مَوجود لَكِنّ 0 algorithm يَستَخدِمه — مَفصول الآن بَعد J-GS.QNORM.F (2026-06-02) عَن «الـ infrastructure غَير مَوجودَة» (الـ infrastructure ✅ مَبنيَّة: `DEPRECATIONS.yaml` registry + `check_deprecation_lane.py` gate + `scheduler_usage` kind + 1 entry حَيّ + soft warning at install boundary). الـ debt المُتَبَقّي هو فِعل وَضع `AvailabilityStatus::Deprecated` على algorithm class في الـ C++ registry (مَثَلاً deprecated estimator أَو guidance variant) — مُؤَجَّل لِ session مُسَتَقِلَّة عِندَ أَوَّل breaking algorithm change حَقيقيّ.
  - `vue-store-switch-cascades`: 5-13 switch cases per store عَبر 16 Vue stores → J-R7.13.2 sub-task

#### العَلاقَة بِالـ rules الأُخرى — Quality Quintet (ISO 25010 + OCP)

| Rule | المُهِمَّة | المَرحَلَة | Founded | Compliance |
|---|---|---|---|---|
| **#20** Reliability (Determinism) | نَفس inputs → نَفس outputs عَبر runs | temporal portability (زَمَن الـ run) | 2026-05-22 (00:00) | ~60-70% |
| **#21** Portability | نَفس code → عَبر compilers/منصَّات | spatial portability (مَكان الـ compile) | 2026-05-22 (13:25) | ~80% |
| **#22** Maintainability | نَفس الكود قابِل لِلفَهم بَعد ٦ أَشهُر | human-temporal portability (زَمَن البَشَر) | 2026-05-22 (14:00) | ~50-60% |
| **#23** Reusability (DRY) | pattern واحِد يَخدُم N consumer | scale portability (تَكرار البِنيَة) | 2026-05-22 (14:30) | ~55-65% |
| **#24** Extensibility (OCP) | إضافَة variant جَديد بِلا تَعديل قائِم | growth portability (نَمو البِنيَة) | 2026-05-22 (15:00) | ~65-75% |
| **#15** Root-Cause | لا band-aid، الإصلاح جَذريّ | يَتَكامَل: OCP fix = جَذريّ، if-else patch = band-aid |
| **#10** Consumer-Reach | لا orphan backend | يَتَكامَل: registry self-registration = consumer wiring تَلقائيّ |
| **#14** Schema Parity | TS ↔ Python field matching | يَتَكامَل: extra="forbid" يَحرُس parity لَكِنّ يَتَوَتَّر مَع Rule #24 — يُحَلّ بِـ coordinated release / DAL-D `ignore` policy |

الـ #23 و #24 توأمان (DRY + OCP، نَفس الـ mechanism — abstract interface + registry — زاويَة مُختَلِفَة). الـ 5 rules مَعاً = **«الكود يَعمَل في كُلّ زَمَن (#20) + كُلّ مَكان (#21) + يَفهَمه أَيّ مُهَندِس (#22) + pattern واحِد يَخدُم N consumer (#23) + يَنمو بِلا كَسر القائِم (#24)»** — الـ Quality Quintet الكامِل.

#### F20 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F20 | Hidden extensibility debt (الـ registry / abstract interface / plugin framework مَوجود وَ مُمتاز لَكِنّ caller code يَتَجاهَله بِنَمَط مُعَيَّن — if-else cascade على string id رَغم أنّ الـ registry يُوَفِّر `.create(name, config)`، closed enum بِدون policy comment يَخفي N-file blast radius عِندَ extension، breaking schema change بِلا deprecation lane يَكسِر callers external صامِتاً، `extra="forbid"` + TS-only experimental field يَخلِق 422 غامِض، 32 if-else dispatch في `gnc_factories.py:225-470` رَغم `jihad::gnc::registry.hpp:10` يَقول صَراحَةً «NO hardcoded if-else for algorithm selection» — الكود «يَعمَل» اليَوم لَكِنّ كُلّ algorithm/driver/sensor جَديد يُكَلِّف N-file edit بَدَل 1-macro، الـ deprecation infrastructure (AvailabilityStatus::Deprecated) مَوجودَة لَكِنّ 0 algorithm يَستَخدِمها، الـ velocity لِلـ feature الجَديدَة تَنخَفِض exponentially مَع كُلّ algorithm، الـ schema evolution تَكسِر callers قَديمَة صامِتاً) | Rule #24 `tools/check_registry_dispatch.py` (يَكشِف if-else cascade ≥ 4 branches مَع registry مَوجود) + `tools/check_closed_enum_policy.py` (يَفرِض `// CLOSED-ENUM:` comment + DAL rationale) + `tools/check_deprecation_lane.py` (يَفرِض breaking change = DEPRECATIONS.yaml entry + AvailabilityStatus::Deprecated + ≥ 1 release warning) + `docs/system/DEPRECATIONS.yaml` registry جَديد + `MOCK_DEBT.yaml::extensibility_debt` (kind جَديد لِلـ legacy debt: gnc-factories-cascade + closed-enum-no-policy + deprecation-lane-unused + vue-store-switch-cascades) + الـ refactor الفِعليّ في J-R7.13.2 (gnc_factories → registry) + Section 6.1 HAL convention enforcement |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-24` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
