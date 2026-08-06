# JIHAD Rules — Historical Context

> هذا الملَفّ يَحوي السِياق التاريخيّ («لِماذا الآن؟») لِكُلّ rule مُؤَسَّسَة في `AGENTS.md`. أُفصِلَ مِن الملَفّ الرَئيسيّ لِتَخفيف حَجمه دون فِقدان المُحتَوى التاريخيّ. الـ rule body نَفسه يَبقى في `AGENTS.md` — هذا الملَفّ تَوثيق تاريخيّ فَقَط.
>
> **مرجع**: `AGENTS.md` هو الـ canonical reference لِلـ rule definitions + enforcement + checklist. هذا الملَفّ تَكميليّ.

---

## Index

- [Rule #17 — Acceptance-Metric Completeness (Verify Stage, DAL ≥ B)](#rule-17)
- [Rule #18 — Physics-Architecture Coupling (Vehicle ↔ Controller compatibility)](#rule-18)
- [Rule #19 — Industry-Benchmark Anchoring (DAL ≥ B Algorithms)](#rule-19)
- [Rule #20 — Determinism Discipline (Reliability for DAL ≥ B)](#rule-20)
- [Rule #21 — Portability Discipline (DAL ≥ B + Wire Formats)](#rule-21)
- [Rule #22 — Maintainability Discipline (Human-Temporal Portability)](#rule-22)
- [Rule #23 — Reusability Discipline (Shared-Helper-First)](#rule-23)
- [Rule #24 — Extensibility Discipline (Open-Closed Principle + Plugin-First)](#rule-24)
- [Rule #25 — Self-Documenting Code (Readability في عُمق المُحتَوى)](#rule-25)
- [Rule #26 — Real-Time Bounded Execution (Hot Path Temporal Determinism)](#rule-26)
- [Rule #29 — Test Priority Discipline (Essential vs Optional, Profile-Based)](#rule-29)
- [Rule #32 — Physical Envelope Validation (Domain Range Discipline)](#rule-32)
- [Rule #33 — Observability & Structured Logging Discipline](#rule-33)
- [Rule #34 — Approximation Fidelity Contract (Design-Time Estimate ≠ Runtime Truth)](#rule-34)
- [Rule #35 — Domain-Named Identifiers (Reference = Citation, not Identity)](#rule-35)
- [Rule #36 — Output Provenance (صِدق المُخرَجات المعروضة — DAL D included)](#rule-36)
- [Rule #37 — Input-Derived Physics (No Hardcoded Stand-ins for Computed Quantities)](#rule-37)
- [Rule #41 — Operator-Commanded Quantity Handoff Continuity (Physical OR UX-State)](#rule-41)
- [Rule #42 — Forbidden Standard Library in DAL ≥ B (JSF-AV §4.5.1 AV 16-25)](#rule-42)
- [Rule #43 — Integer Operator Safety (JSF-AV §4.21 AV 162-167)](#rule-43)
- [Rule #44 — No Unreachable / Useless Code (JSF-AV §4.24 AV 186-187)](#rule-44)
- [Rule #45 — Encapsulated Global Data (JSF-AV §4.26 AV 207)](#rule-45)
- [Rule #47 — UI Exposure Discipline (Backend Param Audience Taxonomy + Rule #16 Backward)](#rule-47)
- [Rule #49 — UI Surface Reach (Function-Level Converse of Rule #16)](#rule-49)
- [Rule #67 — Artifact Provenance Discipline (Sign-Off Hash Covers Every Reproducibility Input)](#rule-67)
- [Rule #68 — Source-of-Truth Integrity Discipline (Catalog / Library / Reference Data Tamper Detection)](#rule-68)
- [Rule #70 — Workflow Atomicity Discipline (Side-Effect Actions Wait for Pending Mutations)](#rule-70)
- [Rule #71 — Mutation Concurrency Discipline (Optimistic Concurrency on Every State Mutation)](#rule-71)
- [Rule #72 — Approximation Regime Coverage Discipline (Hardcoded Design Literals Declared with Regime + Escape)](#rule-72)
- [Rule #73 — Run-Result Identity Binding Discipline (Result Provenance + Display Atomicity)](#rule-73)
- [Rule #74 — Cross-Field Invariant Discipline (Pairwise / N-ary Physical Consistency)](#rule-74)
- [Rule #83 — Semantic Audience Audit Discipline (Operator-Tagged = Execution Consumer)](#rule-83)
- [Rule #84 — Endpoint Dispatch Consistency (Pre-Flight vs Runtime Agreement)](#rule-84)
- [Rule #85 — Visual-Physics Identity Coupling (UI Mesh ↔ In-Browser Sim Vehicle Identity)](#rule-85)
- [Rule #95 — Physical Validation Provenance Discipline (Reality Gap — Sim ↔ Hardware Validation Ladder)](#rule-95)

---

## Rule #17 — Acceptance-Metric Completeness (Verify Stage, DAL ≥ B)


- Jackson Page 20 يُعطي Ka/Ki/Kr **بِالأَرقام** لِصاروخ Mach 3 / α=10°. JIHAD يَستَطيع نَسخها كَ regression fixture مَجّاناً.
- Stevens tracker (10/11 closed) يَكشِف نَفس الفَجوَة: عِنده performance gates، لَيس عِنده **completeness gate**
- 4 سَنَوات مِن CTL releases في JIHAD بِلا report مُوَحَّد لِلـ 8 metrics. أَوَّل release يَستَخدِم Rule #17 سَيَكشِف بِالتَأكيد ≥ 1 controller بِـ GM < 6 dB لَم نَنتَبِه إِلَيه


---

## Rule #18 — Physics-Architecture Coupling (Vehicle ↔ Controller compatibility)


- Jackson §I (Stability and Control) يَجعَل static margin **الـ first-order discriminator** لِاختيار الـ controller class
- Stevens textbook Chapter 4 + 7 يُؤَكِّد نَفس الـ taxonomy (statically stable vs. unstable rockets) كَ pre-requisite لِـ pole placement / LQR / H∞ design
- JIHAD حالياً عِنده 28 fleet rockets + 8 controllers + 4 estimators = **224 combo**. لا أَحَد فَحَصها فيزيائياً. Rule #18 يُحَوِّل الـ matrix إلى declared compatibility table قابِلَة لِلـ CI gating
- **التَعديل (2026-05-21)**: المُستَخدِم سَأَل: «خَصائِص الاستِقرار سَتُعرَف مِن المُواصَفات الأُخرى وَالبَيانات الإيروديناميكيَّة المَوجودَة، لِماذا نَكتُبها بِاليَد؟». التَصميم الأَوَّليّ كانَ يَفرِض hand-written field — يَكسِر Rule #15 (declares derived data). الإصلاح يُحَوِّل الـ rule مِن «declare» إلى «derive + cache + verify». الـ Barrowman implementation مَوجود بِالفِعل في `core_cpp/src/design/static_margin.cpp` مُنذ R5.x — يَكفي أن نَلُفّه في tool + parity gate
- التَطبيق يُكَمِّل Rule #17: الـ 8 metrics تَكشِف لَو الـ design سَيِّئ بَعد الـ run، Rule #18 يَمنَع الـ design السَيِّئ قَبل الـ run
- التَطبيق يَتَّسِق مَع Rule #15 (no band-aid): بَدَل أن نَطلُب مِن المُستَخدِم كِتابَة الفيزياء بِاليَد (band-aid لِتَخَطّي حِسابها)، نَحسُبها مَرَّة وَنَحرُسها


---

## Rule #19 — Industry-Benchmark Anchoring (DAL ≥ B Algorithms)


- Jackson Page 20 يُعطي **Ka=0.50، Ki=2.30، Kr=0.80** لِصاروخ Mach 3 / α=10°. fixture مَجّانيّ لِلـ `three_loop_autopilot.cpp` — لَو JIHAD يُعطي 0.6/2.5/0.7 → الـ baseline gate يَفشَل، نَكتَشِف لَنا bug رياضيّ في غُضون دَقائِق بَدَل أَن نَكتَشِفه في الطَيران الحَقيقيّ
- Stevens & Lewis، Stengel، Klein، Brian Steven — كُلُّهم نَشَروا fixtures قابِلَة لِلنَسخ
- 30/35 backends نَشطة في Track B (PROGRESS Section 4) — أَيّ مِنها يُعطي رياضيَّات مُختَلِفَة عَن industry norm؟ **لا أَحَد يَعرِف**. Rule #19 يُجَوِّب
- Stevens tracker (`PROGRESS.md`) أَغلَقَ 10/11 deliverables بِـ G6 word-length فَقَط مُتَبَقٍّ — لَكِنّ كُلّ deliverable كانَ مُقَيَّماً بِـ JIHAD-internal metrics. Rule #19 يُكَمِّل الـ tracker بِـ external-anchored تَقييم


---

## Rule #20 — Determinism Discipline (Reliability for DAL ≥ B)


- المُستَخدِم سَأَل (2026-05-22): «نَفس input → نَفس output دائماً (deterministic). هَل هذه القاعِدَة مَوجودَة وَهَل النِظام مُلتَزِم بِها؟»
- الـ audit كَشَفَ: المَفهوم مَوجود في **5 مَواضِع مُتَفَرِّقَة** (Section 2 FP flags، R2 4-axis parity، R5.13.12 replay، Section 6.1b RNG، Rule #12 isfinite) بِلا rule مُوَحَّدَة
- الـ codebase **مُلتَزِم جُزئياً** (~60-70%): لا `rand()` في الـ flight binary، الـ sensor models تُمَرِّر RNG بِالـ reference، الـ FP flags مَوجودَة. لَكِنّ **4 فَجَوات إنفاذ صَريحَة**:
  1. لا حارِس CI عَلى `std::random_device` في hot paths
  2. لا حارِس CI عَلى `chrono::system_clock::now()` في control flow
  3. لا «Test Determinism» rule (الـ tests قَد تَستَخدِم `random_device` بِلا اكتِشاف)
  4. لا deterministic-build gate لِلـ firmware (SOURCE_DATE_EPOCH + SHA-256 round-trip)
- Rule #20 تُوَحِّد المَفهوم + تُغلِق الـ 4 فَجَوات
- المِثال الَّذي ضَرَبه المُستَخدِم (`if (chi2 > generate_random())`) كانَ سَيُكتَشَف بِـ Rule #20 شَرط #1 + شَرط #6 (4-pattern check)


---

## Rule #21 — Portability Discipline (DAL ≥ B + Wire Formats)


- المُستَخدِم سَأَل (2026-05-22): «الكود يَعمَل عَلى compilers / linkers / منصَّات مُختَلِفَة بِدون تَغيير. هَل القاعِدَة مَوجودَة؟»
- الـ audit كَشَفَ: المَفهوم مَوجود في **6 مَواضِع مُتَفَرِّقَة** (Rule #6 source-set، Rule #8 target profile، Section 2 R2 parity، Section 6.1 toolchain files، `gain_table.hpp` comment، `bridge_v1.hpp` static_assert) بِلا rule مُوَحَّدَة
- الـ codebase **مُلتَزِم بِـ ~80%** (أَعلى مِن Rule #20 عِندَ founding): `std::int*_t` كامِل، 0 `__builtin_*` في JIHAD code، 0 `__attribute__((packed))`، `CMAKE_CXX_EXTENSIONS OFF` مَفروض، 8 ملَفّات بِها `static_assert(sizeof)` pattern. لَكِنّ **6 فَجَوات إنفاذ صَريحَة**:
  1. لا CI gate يَمنَع raw `int sensor_value` في hot path
  2. لا CI gate يَمنَع `__builtin_*` بِدون fallback
  3. لا CI gate يَفحَص `static_assert(sizeof+alignof+endianness)` عَلى wire formats
  4. لا CI gate يَفحَص `CMAKE_CXX_EXTENSIONS OFF` في كُلّ target
  5. لا CI gate يَمنَع `-fpermissive`
  6. لا rule صَريحَة باسم Portability
- الـ R2 4-axis parity gate تَلتَقِط أَكثَر الـ violations ضِمنياً (لَو الكود غَير portable، الـ WASM/ARM يَفشَل) — لَكِنّ هذا «late catch»، الـ CI gate الصَريح أَسرَع وَ أَوضَح في الـ diagnostic
- Rule #21 تُوَحِّد المَفهوم + تُغلِق الـ 6 فَجَوات + تُكَمِّل Rule #20 (Determinism)


---

## Rule #22 — Maintainability Discipline (Human-Temporal Portability)


- المُستَخدِم سَأَل ثَلاث أَسئِلَة في يَوم واحِد (2026-05-22): Reliability (Rule #20)، Portability (Rule #21)، Maintainability (Rule #22). هذا الـ pattern يَكشِف أنّ المُستَخدِم يَخطو خَطوَة في كُلّ مَرَّة عَبر «code-quality pillars» (الـ ISO 25010 traditional list).
- الـ audit كَشَفَ: المَفهوم مَوجود ضِمنياً عَبر **5 مَواضِع** (AGENTS.md §3 Code style + Rule #15 grep لِـ copy-paste + ruff config + eslint config + SPDX/`@req`/`CATEGORY` headers في الكود) لَكِنّ **infrastructure الـ tooling مَفقودَة بِالكامِل تَقريباً**.
- الـ codebase **مُلتَزِم بِـ ~50-60%** — أَدنى مِن Rules #20 + #21 لِأنّ:
  - **عَلامات إيجابيَّة**: 0 generic naming antipatterns، 17.7% comment ratio (صِحِّيّ)، 1 TODO فَقَط في `core_cpp/src`، SPDX coverage مُنتَشِر، `@req SR-` و `CATEGORY:` headers مَفروضَة في الـ flight code، Rule #6 source-set check يَعمَل
  - **عَلامات سَلبيَّة**: لا `.clang-format` (كُلّ مُهَندِس بِأُسلوبه)، لا `.clang-tidy`، لا `.prettierrc`، ruff يَتَجاهَل `E501`، eslint typescript-eslint disabled، 77 function > 100 سَطر، 6 منها > 200 سَطر، الـ تَحَلُّل الـ TODO debt غَير مُسَجَّل في register
- Rule #22 تُوَحِّد المَفهوم + تُجَدوِل 5 sessions enforcement (J-R7.11.7..11) + تُسَجِّل debt الحاليّ في `MOCK_DEBT.yaml::maintainability_debt` بِـ `remove_by_session` صَريح
- الـ 3 سُؤال في يَوم واحِد دَليل عَلى **acceleration** في rule-system maturity: 19 rule في 6 أَيام بِينَ #15 و #22 (2026-05-21 إلى 2026-05-22)


---

## Rule #23 — Reusability Discipline (Shared-Helper-First)


- المُستَخدِم سَأَل **4 أَسئِلَة في يَوم واحِد** (2026-05-22): Reliability (Rule #20)، Portability (Rule #21)، Maintainability (Rule #22)، Reusability (Rule #23). هذا يُكَمِّل الـ 4 رُكن الكلاسيكيَّة لِـ ISO 25010 software quality model (Functional Suitability + Performance Efficiency + Compatibility + Security + Usability هي الـ 5 رُكن الباقيَة، كُلُّها مُغَطّاة ضِمنياً في الـ rules الحاليَّة).
- الـ audit كَشَفَ: المَفهوم مَوجود ضِمنياً عَبر **6 مَواضِع** + ~20 ذِكر «reuse» في PROGRESS كَ نَتيجَة إيجابيَّة. الـ codebase **مُلتَزِم بِـ ~55-65%**:
  - **عَلامات إيجابيَّة**: 193 .hpp في `core_cpp/include/jihad/` (domain-organised)، 26 HAL interfaces (كُلّ driver يَرِث)، 17 composables + 20 composers (Vue reuse)، `quat_error_axis` shared بَين 6 controllers (مُؤَكَّد بِالـ grep)، `jihad::gnc::registry` plugin framework (DAL ≥ B algorithm dispatch)، `sensor_model_common.hpp` (sensor model utilities)، `_AliasModel` partial application في 2 ملَفّ
  - **عَلامات سَلبيَّة**: 8 wizard footers تَكرار 95% (370 LOC duplication مُؤَكَّدَة بِالـ `diff -u`)، 8 wizard navs تَكرار 85% (~600 LOC)، 8 `*-yaml.ts` بِنَفس `yaml.dump` config، `_camel()` × 2 (vehicles.py + missions.py، كِلا المُؤَلِّفَيْن يَعرِفان بِالتَكرار!)، 30+ Pydantic `populate_by_name=True, extra="forbid"` boilerplate في 8 ملَفّات (16+ في gnc_config.py وَحده)، لا `py_glue/m13_py/lib/` أَو `utils/` shared module
  - **عَلامات إنفاذ سَلبيَّة**: لا `jscpd` لِـ TS/Vue، لا `tools/check_py_duplication.py`، لا `clang-tidy bugprone-*` لِـ C++ (مَحجوب لِأنّ `.clang-tidy` نَفسه غَير مَوجود — مُجَدوَل J-R7.11.8)، لا maintainability index gate، لا rule صَريحَة بِاسم "Reusability"
- Rule #23 تُوَحِّد المَفهوم + تُجَدوِل 4 sessions enforcement (J-R7.12.1..4) + تُسَجِّل debt الحاليّ في `MOCK_DEBT.yaml::reusability_debt` بِـ `remove_by_session` صَريح
- **الـ 4 أَسئِلَة في يَوم واحِد** = الأَعلى مُنذ بِدايَة الـ rule system. acceleration واضِحَة: 20 rule في 7 أَيام بَين #15 (2026-05-21) وَ #23 (2026-05-22). الـ ISO 25010 4-pillar set مُغطّى الآن بِالكامِل (Reliability + Portability + Maintainability + Reusability)


---

## Rule #24 — Extensibility Discipline (Open-Closed Principle + Plugin-First)


- المُستَخدِم سَأَل **5 أَسئِلَة في 15 ساعَة** (2026-05-22 00:00 إلى 15:00): Reliability (#20) + Portability (#21) + Maintainability (#22) + Reusability (#23) + Extensibility (#24). تَجاوَزَ الـ ISO 25010 4-pillar الكلاسيكيّ بِإضافَة Meyer 1988 / Martin 2003 Open-Closed Principle كَ خامِس quality dimension. الـ acceleration الأَعلى في تاريخ الـ rule system: **5 rules في 15 ساعَة**.
- الـ audit كَشَفَ: المَفهوم مَوجود ضِمنياً عَبر **7 مَواضِع** (الأَكثَر مِن Rule #23 لِأنّ الـ infrastructure أَنضَج). الـ codebase **مُلتَزِم بِـ ~65-75%** — أَعلى مِن Rules #22/#23:
  - **عَلامات إيجابيَّة قَوِيَّة**: `jihad::gnc::registry` plugin framework ناضِج بِالكامِل (4 registries + JIHAD_REGISTER_* macros + AvailabilityStatus + JSON Schema + thread-safe + filter_by_capabilities + comment صَريح «NO hardcoded if-else»)، 26 HAL interfaces (كُلّ driver يَرِث)، schema versioning مَع 2 migration tools (`migrate_universal_spec_v2_to_v3.py` + `migrate_v1_family_to_canonical.py`)، 200+ `Optional[]` discipline في Pydantic models، declarative `applicable_classifications/applicable_profiles` tags (Rule #18 + #8)، `BASELINE_REGISTRY.yaml` YAML-driven extension (Rule #19)
  - **عَلامات سَلبيَّة قاتِلَة**: **smoking gun واحِد** — `gnc_factories.py:225-470` يَحوي **32 if-else dispatch branch** رَغم أنّ الـ `jihad::gnc::registry` مَوجود + الـ comment صَريح بِمَنع هذا النَمَط بِالضَبط. هذا الـ Python glue هو exactly الـ anti-pattern الَّذي الـ C++ يَمنَعه explicit. + 130+ closed enum بِدون policy comment + `AvailabilityStatus::Deprecated` enum value مَوجود لَكِنّ 0 algorithm يَستَخدِمه + 16 Vue stores مَع 5-13 switch cases each + لا `tools/check_registry_dispatch.py` CI gate + لا `DEPRECATIONS.yaml` registry + لا rule صَريحَة بِاسم "Extensibility"
- Rule #24 تُوَحِّد المَفهوم + تُجَدوِل 4 sessions enforcement (J-R7.13.1..4) + تُسَجِّل debt الحاليّ في `MOCK_DEBT.yaml::extensibility_debt` بِـ `remove_by_session` صَريح
- **الـ 5 أَسئِلَة في يَوم واحِد** = تَجاوُز كُلّ سَوابِق الـ acceleration. 21 rule في 7 أَيام بَين #15 (2026-05-21) وَ #24 (2026-05-22). الـ Quality Quintet مُكتَمِل: Reliability + Portability + Maintainability + Reusability + **Extensibility**


---

## Rule #25 — Self-Documenting Code (Readability في عُمق المُحتَوى)


- المُستَخدِم سَأَل **السُؤال السادِس في يَوم واحِد** (2026-05-22): Reliability (#20) + Portability (#21) + Maintainability (#22) + Reusability (#23) + Extensibility (#24) + **Readability (#25)**. هذا أَوَّل سُؤال يَتَداخَل بِنِسبَة قَوِيَّة (~70%) مَع rule سابِقَة (#22).
- الـ honest audit حَدَّدَ **3 خيارات** (A: rule مُسَتَقِلَّة بِـ scope ضَيِّق، B: تَوسيع #22، C: subsume في #22). الـ user قال «اعمل ما هو مناسب» — مُفَوِّضاً الـ assistant. الاختيار: **Option A** بِـ scope ضَيِّق + cross-reference صَريح إلى Rule #22 + 2 sessions enforcement فَقَط (بَدَل 4) لِأنّ الـ tooling جاهِز.
- الالتِزام الحاليّ **~75-85%** — الأَعلى عَبر كُلّ الـ rules المُؤَسَّسَة في يَوم واحِد. السَبَب: unit suffix discipline راسِخَة في الـ flight code (`ekf15.cpp:151-152`، Pydantic schemas، Rule #14)، الـ gap الأَكبَر في magic numbers (50+ instances) + بَعض الـ Vue/Python يَستَخدِم naming بِلا units (`pn_gain`، `accel_cmd_max`).
- **6 rules في 15.5 ساعَة** — acceleration الجَديدَة. 22 rule في 7 أَيام بَين #15 (2026-05-21) وَ #25 (2026-05-22). الـ Quality Quintet (#20-#24) تَوَسَّعَ إلى **Quality Sextet**: Reliability + Portability + Maintainability + Reusability + Extensibility + **Readability** (Form + Content).


---

## Rule #26 — Real-Time Bounded Execution (Hot Path Temporal Determinism)


- JSF-AV §4.13.4 (AV 119)، §4.26 (AV 206)، §4.27 (AV 208) كُلُّها أَساس DO-178B Level A لِـ F-35
- JIHAD لَدَيه infrastructure جُزئيّ: `-fno-exceptions` مَفروض على ARM، `solve_dare` أُخرِج مِن ctor (Rule #6)، closed_loop_runner pre-allocates state، Bridge Daemon SPSC ring مَوجود — لَكِنّ **0 CI gate** يَكشِف regression
- الـ session J-R7.10 (acceptance metrics) أَضافَت rise_time/settling/overshoot — مَفقود: **command_to_motion_lag_ms مَع WCET bound**. Rule #26 يَكسِب 8/8 الـ Jackson metrics
- مُكَمِّل لِـ Rule #20: «نَفس inputs → نَفس outputs» + «نَفس inputs → نَفس وَقت» = full determinism
- **مُحَدَّث 2026-05-23** بَعد فَحص Holzmann (NASA/JPL 2006) "The Power of Ten: Rules for Developing Safety Critical Code": أُضيف شَرط #5 (loop bounds — Holzmann Rule 2) + أُدمِج Holzmann Rule 1 (لا recursion) وَ Rule 3 (لا dynamic allocation بَعد init) مَع الشُروط المَوجودَة. الـ 3 rules الأَساسيَّة مِن Holzmann (1+2+3) تَتَكامَل لِإثبات: كُلّ execution path مَحدود (لا recursion → acyclic call graph)، كُلّ loop مَحدود (loop bounds → static termination proof)، كُلّ memory مَحجوزَة (لا heap بَعد init → WCET لا يَتَأَثَّر بِالـ allocator)


---

## Rule #29 — Test Priority Discipline (Essential vs Optional, Profile-Based)


- المُستَخدِم سَأَل (2026-05-22): «أَتَأَخَّر في بِناء النِظام بِسَبَب شُروط مِثل شُروط الاختبارات. هَناك اختبارات مِن الضَروريّ عَملها وَهَناك اختبارات غَير هامَّة»
- الـ honest audit أَظهَر:
  - الـ 28 rule السابِقَة تَفرِض tests، لَكِنّ لا rule يُجَدوِلهم — كُلّ session تَتَصارَع مَع decision «هَل أُشَغِّل property thorough الآن؟»
  - Hypothesis profiles `quick=100/ci=1000/thorough=10000` مَوجودَة بِالفِعل في `pytest.ini` (R5.10) لَكِنّ غَير مَنشورَة كَ policy
  - Monte Carlo studio يَأخُذ `--samples` لَكِنّ defaults تَختَلِف بَين sessions
  - 91 MCAP regression files تُشَغَّل في كُلّ PR (~2-3 min) — كافٍ لِلـ smoke لَكِنّ overkill لِكُلّ commit
  - Wizard e2e: `*.smoke.spec.ts` patterns غَير مُوَثَّقَة
  - CI workflow واحِد (لا split) — كُلّ شَيء يُشَغَّل في كُلّ PR → developers يَنتَظِرون 30+ دَقيقَة
  - 100+ session مُغلَقَة بِدون «tests:» block صَريح → لا يُمكِن audit أَيّ test profile كانَ مُستَخدَماً
- Rule #29 **لا تُلغي** أَيّ من الـ 28 rule السابِقَة. تُجَدوِلهم. الـ 9 essential = استِخراج مُباشِر مِن Rules #5/#12/#13/#14/#17/#18/#19/#20/R2 — لا rule جَديد يَدخُل الـ essential set
- الـ effect المُتَوَقَّع: session typical تَنزِل مِن 30-45 دَقيقَة tests إلى 5-10 دَقيقَة بِنَفس الـ coverage الفِعليّ. الـ thorough sweep يَحدُث في nightly + release-gate بِلا blocking لِلـ PR
- الـ 7 أَسئِلَة في يَوم واحِد (Reliability + Portability + Maintainability + Reusability + Extensibility + Readability + Test Priority) = الأَعلى في تاريخ الـ rule system. 26 rule في 7 أَيام بَين #15 (2026-05-21) و #29 (2026-05-22)


---

## Rule #32 — Physical Envelope Validation (Domain Range Discipline)


- قِراءَة تَقرير Ariane 5 Flight 501 (Lions Report، ESA/IB-X-1819، 1996) بِتاريخ 2026-05-24 كَشَفَت أنّ **السَبَب الجَذريّ** لِأَغلى فَشَل بَرمَجيّ في تاريخ الفَضاء ($370M) كانَ قيمَة **صَحيحَة عَدَدياً، بِوِحدَة صَحيحَة، لَكِنَّها خارِج النِطاق الفيزيائيّ** — وَلَم تُوَثَّق الحُدود
- الـ audit كَشَفَ أنّ النَمَط مَوجود **جُزئياً** في JIHAD: `valid_range.cpp` (design_only) يُطَبِّقه بِدِقَّة، `aerodynamics.cpp` (flight_essential) يَحوي `MIN_AIRSPEED_FOR_AERO` لَكِنّ بِلا assertion عِندَ الدُخول. القَواعِد #12 + #25 تُغَطّي الـ «هَل الرَقَم رَقَم؟» وَ«ما وِحدَته؟» لَكِنّ **لا rule تُغَطّي «هَل الرَقَم مُنطَقيّ فيزيائياً؟»**
- Rule #32 تُوَحِّد المَفهوم وَتُعطيه اسماً وَ CI gate وَ registry وَ reference bounds table


---

## Rule #33 — Observability & Structured Logging Discipline


- المُستَخدِم سَأَل (2026-05-24): «ما القَواعِد الهامَّة الَّتي يَجِب أن تُضاف إلى هُنا [AGENTS.md]؟»
- الـ honest audit حَدَّدَ 8 candidate rules (P0/P1/P2 prioritization)، الـ Observability كانَت **#1 في P0** لِأنّ:
  - **Smoking gun قَويّ**: `partition_builder.py:394, 418` يَستَخدِم `print()` (drift صَريح في DAL B path)
  - **Infrastructure مَفقودَة بِالكامِل**: 0 hits لِـ `TelemetrySchema`/`LogEntry`/`EventType`/`correlation_id`/`StructuredLogger` في الـ codebase
  - **91 MCAP regression files** (R5.13.12) مَوجودَة لَكِنّ بِدون structured payload → الـ post-flight analyzability مَكسورَة
  - **Rule #20 يَتَطَلَّب** logs deterministic (sim time)، لَكِنّ ~15 ملَفّ يَستَخدِم `logger.exception()` الَّذي يَلتَقِط `datetime.now()` ضِمنياً → replay tests قَد تَفشَل sporadically
  - **DO-178C §11.13** (software life cycle data) يَفرِض structured logs لِلـ certification evidence — الـ free-text لا يَكفي
- المُستَخدِم اختارَ هذه الـ rule صَراحَةً («نعم») بَعد عَرض 8 candidates + شَرح مُبَسَّط لِـ Rule #33
- الالتِزام الحاليّ **~30-40%** — الـ pattern `logger = logging.getLogger(__name__)` مَوجود لَكِنّ الـ schema + الـ infrastructure + الـ CI gates كُلُّها مَفقودَة. الـ 4 sessions (J-R7.33.1-4) تُغلِق الفَجوَة بِالكامِل عَبر ~21 ساعَة عَمَل تَراكُميَّة


---

## Rule #34 — Approximation Fidelity Contract (Design-Time Estimate ≠ Runtime Truth)


- المُستَخدِم سَأَل (2026-05-25): «أُريد قاعدة جديدة حَتّى لا أَقَع في مِثل هذه الأَخطاء»
- الـ honest audit كَشَفَ أَنّ الـ problem **لَيست** schema drift أَو runtime gap أَو silent failure — بَل promotion drift: approximation honest في header، لَكِنّ contract غير موجود
- founding instance: `ballistic_estimator` design-time solver مُعلَن `Forward Euler`, `±15%`, ثُمّ استُهلِكَ في UI review surfaces
- القَواعِد السابِقَة تَمنَع الكَذِب البِنيَوِيّ، أَمّا هذه فَتَمنَع **الكَذِب الدَرَجيّ**: مَتى يَصير estimate أَكثر مِن estimate


---

## Rule #35 — Domain-Named Identifiers (Reference = Citation, not Identity)


- المُستَخدِم (2026-05-29): «لماذا في الكود نفسه يذكر المرجع؟ أريد المعلومة من المراجع، لا أن تُسمّى أكوادي بِشَباتر [الفُصول]» ثُمّ «اكتب قاعدة في النظام: عند الاستفادة من المراجع لا أريد أن تكون الأكواد بأسماء المؤلفين أو اسم الكتاب — أريد الاستفادة من المعلومات بِمُسمّياتها الصحيحة».
- founding instance: `zarchan_engagement_2d` (J-R7.37.1) — سُمِّيَ باسم المصدر لإبراز المرجعيَّة، فَخَلَطَ «مصدر المعرفة» بِـ «هُوِيَّة الكود».
- المبدأ الهَندَسيّ: المُعَرِّف يَصِف **ما يَفعَله** الكود (يَفهَمه أَيّ مُهَندِس بِلا الكِتاب)؛ المرجع provenance يُوَثَّق في حَقل مُخَصَّص. هذا يُكمِّل Rule #25 (self-documenting) + #22 (maintainable): الاسم المفهوميّ أَوضَح + لا يَنكَسِر عِندَ تَعَدُّد المصادِر.


---

## Rule #36 — Output Provenance (صِدق المُخرَجات المعروضة — DAL D included)


- المُستَخدِم سَأَل بَعد فَحص Ch.3 (2026-05-30): «لماذا هذا الخطأ موجود رغم التخطيط الجيّد والقواعد الصارمة؟». التحليل الجذريّ (Rule #15، 5-Whys) كَشَفَ أنّ **MAJOR-1 عَرَض لـ MAJOR-2**: الـ backend لا يَحسِب miss، فعِندَ وَصل المسار الحيّ احتاجَت البِطاقة رَقَماً فبَقِيَ ثابِت المرحلة التجريبيّة.
- النِقاط العَمياء الأربع المُتراكِبَة: DAL D خارِج نطاق القواعد العدديّة/الأمانة، Rule #16 gate registry-driven (يُدقّق المُعلَن فقط)، Rule #7 grep token-based (يُمسِك المُسمّى فقط)، ولا قاعدة output-provenance متناظرة مع قواعد المُدخلات.
- الدَرس: النِظام مُحَصَّن حَول **المُدخلات + كود الطيران**؛ المُخرجات المعروضة (read-only KPIs في DAL D) كانت السَطح غَير المحروس. Rule #36 يُغلِق التَناظُر.


---

## Rule #37 — Input-Derived Physics (No Hardcoded Stand-ins for Computed Quantities)


- المُستَخدِم اكتَشَفَ (2026-05-31) على الشاشة الحَيَّة أَوجاً ‎50.8 كم لِمَدى ‎3 كم، ثُمّ سَأَل: «لِماذا هذه مُثَبَّتَة في الكود؟ لا أُريد شَيئاً يُثَبَّت هكذا يُعطي نَتيجَة غَير مَحسوبَة — هَل هُناك قاعِدَة تَمنَع ذلك؟». الجَواب الأَمين: المَبدَأ كانَ مَوجوداً جُزئياً (#18 stability، #15 no-band-aid، #36 provenance) لَكِنّ لا قاعِدَة تُعَمِّمه على كُلّ كَمّيَّة دالَّة في المُدخَلات.
- `burnout_altitude_m = 50000` كانَ placeholder مِن MVP (Phase 3.5.1) — مَعقول لِـ ICBM، كارِثيّ لِلتَكتيكيّ. أُصلِحَ، وَأُسِّسَت Rule #37 لِمَنع تَكراره.


---

## Rule #41 — Operator-Commanded Quantity Handoff Continuity (Physical OR UX-State)


- المُستَخدِم (2026-06-01) سَأَل عَن علاقة زاوية الإطلاق بِالـ pitch program، فَتَبَيَّن أنّهما مُنفَصِلان، ثُمّ سَأَل: «لماذا لم تُكشَف الفجوة، هل القواعد ناقصة؟». الـ honest audit أَكَّدَ: نَعَم — صِنف فجوة غَير مُغَطّى (تَسليم كَمّيَّة فيزيائيَّة مُشتَرَكَة بَين ميزتَيْن)، مُتَعامِد على المحاور الـ 40.
- founding instance: launch-angle → pitch-program — كُلّ جانِب اجتازَ Rule #16 + Rule #31 single-page (موثَّق حرفياً في `UI_RUNTIME_REACH.yaml::mission-launch-attitude-azimuth`، Finding 2)، لَكِنّ التَسليم بَينَهما لا مالِك لَه.
- Rule #41 + Rule #31 category 10 يُغلِقان التَناظُر: #41 يَملِك سِجلّ التَسليمات، وَ category 10 يَجعَل الفَحص عابِراً-للصَفحات بَدَل صَفحَة-واحِدَة.
- **التَوسيع 2026-06-04 (J-STAGE3-CONSISTENCY.RULE41-EXT)**: `/stage/gnc` operator-walkthrough audit كَشَفَ 3 instances (G7 + G8 + G9) لِنَفس الـ pattern لَكِن على **UX-state** بَدَل فيزياء. الـ Honest audit (Rule #15 + Rule #38): الـ rule كانَت تَستَوعِب الـ pattern مَفهومياً لَكِنّ الـ scope الـ literal كانَ يَقول «physical quantity»، فَالـ subagents كانوا يَتَخَطّونها لِغَير الفيزياء. الـ extension تُوَسِّع الـ scope إلى «operator-commanded quantity» + تُضيف `kind:` enum بِـ 3 قِيَم لِيَستَطيع كُلّ session تَصنيف الـ handoff الَّذي يُضيفه. الـ choice = Rule #24 open-closed (لا rule جَديد، لا rule number bump، الـ existing CI gate يَنطَبِق فَوراً عَلى entries جَديدَة بِـ `kind: ux_state_handoff` لِأنّ الـ schema validation يَقبَل الـ enum). الـ founding sessions: G7 (sensor matrix ↔ nav backend)، G8 (readiness checklist ↔ draft sections)، G9 (cruise altitude ↔ propulsion).


---

## Rule #42 — Forbidden Standard Library in DAL ≥ B (JSF-AV §4.5.1 AV 16-25)


- المُستَخدِم سَأَل (2026-06-02): «هل المكاتب هذه مستخدمة في نظامي؟» — الـ audit الفِعليّ كَشَفَ أنّ الـ codebase **مُلتَزِم بِـ ~95% ضِمنياً** (0 `setjmp`/`longjmp`، 0 `offsetof`/`setlocale`، 0 `atoi`/`atof` في `core_cpp/src/`، 0 `signal` في flight code، `print()` مَحصور في `partition_builder.py` المُسَجَّل بِالفِعل في F27)
- الـ violations الحَقيقيَّة المُكتَشَفَة: **6 × `std::fprintf(stderr)`** في boot-init paths (`flight_tasks.cpp` + `freertos_scheduler.cpp`) + legitimate POSIX `errno` usage في POSIX scheduler + `embedded/linux/` HAL + `std::snprintf` مَع buffer محدد في `bit.cpp`/`wcet_monitor.cpp` + `time.time()` في `burn.py` لِـ audit timestamps + `os.environ.get` لِـ `JIHAD_*` config في 13 ملَفّ
- الـ Rule #42 **لا تُنَظِّف debt كَبير** (الـ codebase نَظيف أَصلاً) — هي **gate دِفاعيّ يَمنَع المُستَقبَل**: أَيّ subagent يَأتي وَ يُضيف `printf` أَو `atoi` أَو `time(NULL)` جَديد، الـ gate يَرفُض قَبل المُراجَعَة
- القيمَة الثانيَة: **توثيق ما هو مَسموح فِعلياً** — الـ `STDLIB_ALLOW_LIST.yaml` يَخلِق contract واضِح لِـ POSIX usage في `posix_scheduler` و `embedded/linux/` بَدَل «اتِّفاق غَير مَكتوب»
- القيمَة الثالِثَة: **certification audit ready** — DO-178C reviewer يَجِد الـ gate report + الـ allow-list مَع justifications بَدَل manual code review لِكُلّ ملَفّ
- الـ infrastructure مَوجودَة بِالفِعل: Rule #33 (structured_logger) يُوَفِّر البَديل لِـ `printf`، Rule #13 (audit_log + raise) يُوَفِّر البَديل لِـ `abort()`، Rule #20 (sim clock) يُوَفِّر البَديل لِـ `time(NULL)`. Rule #42 يَجعَل استِخدام البَدائِل **إلزامياً** بَدَل اختياريّاً


---

## Rule #43 — Integer Operator Safety (JSF-AV §4.21 AV 162-167)


- المُستَخدِم سَأَل (2026-06-02): «ما القاعدة الثانية الهامة التي يجب أن تضاف؟» بَعد إغلاق Rule #42 (Forbidden Stdlib)
- الـ Tier 1 السابِق (4 قَواعِد عاجِلَة) كانَ: #42 (Forbidden Stdlib) ✅، **#43 (Integer Operator Safety)** ← هُنا، #44 (No Unreachable Code)، #45 (Encapsulated Global Data)
- الاختيار: Rule #43 الثانيَة لِسَبَبَيْن:
  1. **حِمايَة R2 4-axis parity مُباشَرَة**: JIHAD يَعتَمِد جَذرياً على parity بَين C++/Python/WASM/ARM (ULP ≤ 4). الـ 6 مَحظورات في AV 162-167 كُلّها تُنتِج نَتائِج مُختَلِفَة بَين compilers → الـ parity tests تَفشَل صامِتاً وَ السَبَب الحَقيقيّ مَخفِيّ في `if (signed < unsigned)` أَو `x >> shift_var`
  2. **يُكَمِّل #28 بِشَكل مُتَناظِر**: #28 يَحرُس على مُستَوى الـ cast الصَريح (`(T)x`)، #43 يَحرُس على مُستَوى الـ operator نَفسه (`<`, `<<`, `-`). كَثير مِن bugs الـ integer ما عِندَها أَيّ cast صَريح — تَتَسَلَّل عَبر implicit conversion في الـ operator
- الـ JSF-AV خَصَّصَت **6 قَواعِد كامِلَة** (AV 162-167) — دَليل أنّ Lockheed Martin يَراها مَخاطِر بِنَفس وَزن §4.16 Initialization (Rule #39) و §4.27 Fault Handling
- مَعَ Rule #42 (#stdlib) + Rule #43 (#integer ops)، النِظام يُغطّي **15 AV rule** مِن JSF-AV (مِن أَصل 221) — التَركيز على الـ flight-critical rules الَّتي تُسَبِّب silent UB أَو portability bugs
- الالتِزام الحاليّ غَير مَعروف بِدُقَّة — يَتَطَلَّب **audit أَوَّليّ** (J-R7.44.0) قَبل تَفعيل الـ `-Werror`. الـ scenarios المُتَوَقَّعَة:
  - **سيناريو A** (مُماثِل لِـ #42): الـ codebase نَظيف تَقريباً (≤ 5 warnings مُبَرَّرَة) — Rule #43 = gate دِفاعيّ + R2 protection
  - **سيناريو B** (مُحتَمَل بِسَبَب استِخدام Eigen + sensor counters): 30-50 warnings — Rule #43 = urgent cleanup + قَد يَكشِف لِماذا R2 parity tests كانَت flaky تاريخياً


---

## Rule #44 — No Unreachable / Useless Code (JSF-AV §4.24 AV 186-187)


- المُستَخدِم سَأَل (2026-06-02): «ما القاعدة التالية التي يجب أن تضاف؟» بَعد إغلاق Rules #42 (Forbidden Stdlib) وَ #43 (Integer Operator Safety)
- الـ Tier 1 المُتَبَقّي: #44 (No Unreachable Code) ← هُنا، #45 (Encapsulated Global Data)
- الاختيار: Rule #44 الثالِثَة لِـ 4 أَسباب:
  1. **أَسرَع تَطبيق** (~4.5h إجماليّ) — أَقَلّ مِن نِصف وَقت Rule #42 أَو #43
  2. **يَكشِف bugs قائِمَة فَوراً** — typos مِثل `x == y;` بَدَل `x = y;` بِنَفس الـ severity كَ memory corruption (الـ state ما يَتَحَدَّث صامِتاً)
  3. **صِفر controversy** — لا أَحَد يُدافِع عَن dead code (عَكس Rule #45 حَيث البَعض يُدافِع عَن singletons)
  4. **DO-178C certification quick win** — §6.4.4.2(c) صَريحَة، الـ reviewer أَوَّل شَيء يَبحَث عَنه
- الـ JSF-AV خَصَّصَت **2 قاعِدَتَيْن** فَقَط لِهذا (AV 186 + 187) — أَقَلّ مِن #42 (10 محظورات) أَو #43 (6 محظورات)، لَكِنّ الـ ROI نِسبَة لِلجُهد عالٍ جِدّاً
- مَعَ Rules #42 + #43 + #44، النِظام يُغطّي **18 AV rule** مِن JSF-AV (مِن أَصل 221) — التَركيز على الـ flight-critical rules الَّتي تُسَبِّب silent UB، portability bugs، أَو dead code rejection
- الـ codebase **مُتَوَقَّع نَظيف بِـ ~90%+ ضِمنياً** — `-Wunreachable-code` و `-Wunused-*` يَظهَران في الـ default GCC warnings لَو فَعَّلتَهما، وَ الـ codebase يَترجِم cleanly اليَوم → غالِبية الـ violations بِالفِعل غَير مَوجودَة، الـ Rule #44 = gate دِفاعيّ لِلمُستَقبَل + cleanup سَريع لِأَيّ 5-10 violations مُتَبَقّيَة


---

## Rule #45 — Encapsulated Global Data (JSF-AV §4.26 AV 207)


- المُستَخدِم سَأَل (2026-06-02): «ما القاعدة التالية التي يجب أن تضاف؟» بَعد إغلاق Rules #42 + #43 + #44 — كُلُّها في نَفس اليَوم
- الـ Tier 1 الأَصليّ (4 قَواعِد عاجِلَة): #42 ✅، #43 ✅، #44 ✅، **#45 ← هُنا (آخِر قاعِدَة مِن Tier 1)**
- الاختيار: Rule #45 الرابِعَة لِـ 4 أَسباب:
  1. **آخِر قاعِدَة مِن Tier 1** — بَعد إغلاقها، يَكتَمِل الـ JSF-AV core safety coverage لِـ flight code
  2. **يُكَمِّل #20 بِزاويَة مُتَناظِرَة** — #20 يَحرُس hot path tick body، #45 يُوَسِّع إلى كُلّ scope في DAL ≥ B (architectural cleanliness vs runtime determinism)
  3. **DAL A certification value** — DO-178C §6.3.3 data flow analysis يَتَطَلَّب clear ownership، globals = nightmare لِلـ coverage tools
  4. **يَحمي test isolation** — globals = flaky tests = developers يَتَخَلَّون عَن الـ tests (يَكسِر #29)
- الـ JSF-AV خَصَّصَ **قاعِدَة واحِدَة** فَقَط لِهذا (AV 207) — لَكِنّها مُؤَكَّدَة بِـ C++ Core Guidelines I.2 (Avoid non-const global variables) + DO-178C §6.3.3 + MISRA C++ 0-1-3 (يَتَطَلَّب encapsulation)
- مَعَ Rules #42 + #43 + #44 + **#45**، النِظام يُغطّي **19 AV rule** مِن JSF-AV (مِن أَصل 221) — التَركيز على الـ flight-critical rules الَّتي تُسَبِّب silent UB، portability bugs، dead code، أَو hidden mutable state
- الالتِزام الحاليّ غَير مَعروف بِدُقَّة — يَتَطَلَّب **audit أَوَّليّ** (J-R7.46.0) قَبل تَفعيل الـ clang-tidy. الـ scenarios المُتَوَقَّعَة:
  - **سيناريو A** (مُحتَمَل لِلـ embedded layer): الـ heap_guard + registries + scheduler يَستَخدِمون Meyers singletons legitimate — Rule #45 = gate دِفاعيّ + allow-list founding
  - **سيناريو B** (مُحتَمَل لِلـ Python layer): الـ `server/*.py` يَحوي عِدَّة module-level mutables (cache، sessions، loggers) — Rule #45 = refactor واسِع نِسبياً + dependency injection cleanup
- **اكتِمال Tier 1 السابِق**: مَع #45، الـ JSF-AV-derived rules تَصير 8 (#26، #27، #28، #30، #39، #40، #42، #43، #44، **#45**) — تُغطّي 19 AV rule مِن JSF-AV. الـ ROI لِكُلّ قاعِدَة تَناقَصَ تَدريجياً (#42 = 6h لِـ 10 محظورات، #43 = 8-9h لِـ 6 محظورات، #44 = 4.5h لِـ 2 محظورات، #45 = 7-8h لِـ 1 محظور + architectural impact)


---

## Rule #47 — UI Exposure Discipline (Backend Param Audience Taxonomy + Rule #16 Backward)


- 2026-06-02: 20-وكيل audit مُتَوازٍ كَشَفَ ~367 backend params بِلا UI knob. الـ 5-Whys analysis (Rule #15) أَظهَر أنّ الـ root cause لَيس "missing UI" بَل "missing taxonomy"
- الـ matrix الـ 4-quadrant:
  - UI exists + Backend exists ⇒ Rule #16 (reach) ✅ مَحروسَة
  - UI exists + Backend missing ⇒ Rule #1 (vaporware) ✅ مَحروسَة
  - UI missing + Backend missing ⇒ Rule #10 (orphan) ✅ مَحروسَة
  - **UI missing + Backend exists** ⇒ **❌ NOT GUARDED** — هذا هو الـ 367 quadrant
- Rule #47 يَسُدّ الـ quadrant الرابِع بِـ taxonomy + CI gate + essential test #10
- التَوقيت: قَبل تَنفيذ `UI_PARAMETER_REACH_PLAN.md` (87 session, 402h) — Rule #47 + retroactive audit (28h) يَختَصِران الخطّة من 87 إلى ~25-30 session (operator-only) بِـ effort ~130h. توفير ~270h + لا debt يَتَراكَم في المُستَقبَل (root-cause fix per Rule #15)
- الـ 4 audience buckets مُستَلهَمَة من ISO 25010 user-role taxonomy + DO-178C "audience" concept في certification artefacts
- الـ Rule #38 (consistency ≠ completeness) يَنطَبِق بِشَكل عَكسيّ هُنا: الـ audit الأَصليّ عامَل كُلّ Cat A كَ bug (over-counted scope) بَدَل التَمييز عَبر audience — Rule #47 يُغلِق هذا النَوع من over-counting لِلمُستَقبَل


---

## Rule #49 — UI Surface Reach (Function-Level Converse of Rule #16)


- المُستَخدِم سَأَل (2026-06-04): «انت تفصح القواعد فقط» بَعد فَحص `/stage/gnc` rule-compliance قُلتُ فيه «~95% مُتَّسِق»
- المُستَخدِم طَلَبَ فَحص product-focused → اكتُشِفَت 10 gaps، 3 منها كانَت «backend exists، UI button missing» (G1 + G2 + G3 من تَقريري السابِق)
- المُستَخدِم سَأَلَ: «لماذا لم تفحص هذا الفحص من البداية هل هناك تضارب بين قواعدك؟»
- الـ honest audit (5-Whys + Rule #38): القَواعِد الـ 48 وُلِدَت مِن defect-postmortems (يَطير، يَنجو، deterministic، portable...) — لا واحِدَة وُلِدَت مِن product-usability postmortem. الـ blind spot في الـ rule system، لَيس في تَطبيقه
- الـ 4-quadrant analysis: 3 quadrants مَحروسَة (#1، #10، #16 + #47)، الـ 4th (Backend exists + UI button missing عَلى مُستَوى function/endpoint) **غَير مَحروس**
- الـ founding implementation ادَّعَى أنّ الـ gate نَفى G1 (`RecommendedGncCard.vue` mounted في Page 3.7) — لَكِنّ المُستَخدِم أَكَّدَ في 2026-06-04 لَيلاً أنّ الـ button مازال غَير مَوجود فِعلياً، فَجَلسَة `J-GNC.G1` اللاحِقَة أَنشَأَت `RecommendedGncCard.vue` لِأَوَّل مَرَّة وَ mounted-ها في Page 3.7. الدَرس المُعَدَّل (Rule #38): الـ machine-checked gate يُمكِن أن يُعطي **false-negative** (يَدَّعي وُجود عُنصُر غَير مَوجود فِعلياً)؛ المُستَخدِم الَّذي يَقول «الـ button لَيس على شاشَتي» يَفوز عَلى الـ gate. الـ Rule #49 يَبقى مُفيداً لِكَشف الـ orphans، لَكِنّه يَحتاج converse-check: «هَل الـ component المَزعومَة مَوجودَة فِعلياً عَلى القُرص؟»
- الـ rule تَتَجاوَز الـ 47 السابِقَة بِتَناظُر مَع #47: #47 يُغلِق الـ 4th quadrant عَلى مُستَوى schema field، #49 يُغلِقه عَلى مُستَوى exported function. الـ pair يُغلِقان الـ matrix الكامِل
- **Note (2026-06-04)**: Rule #48 «Skill-First Discipline» كانَت قَد أُسِّسَت في نَفس اليَوم صَباحاً ثُمّ أُزيلَت لَيلاً بِطَلَب صَريح مِن المُستَخدِم. Rule #49 بَقِيَ — هي سُلوكيَّة على الـ exported surface (تَحرُس الـ "boundary contract" بِـ machine-checked gate)، لا تَعتَمِد على ceremony مَطلوب مِن الـ subagent.


---

## Rule #67 — Artifact Provenance Discipline (Sign-Off Hash Covers Every Reproducibility Input)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد 4 ساعات مِن SG-1 closure) SG-2 في فَحص deep `vehicles.py`: `_draft_hash` يَهش الـ VehicleDraft JSON فَقَط، `cloneSource: "Qabthah1"` هو string بِدون أَيّ hash لِلـ catalog content، الـ catastrophic implication: re-clone بَعد catalog edit = نَفس signed_hash + different trajectory + DO-178C §11.14 FAILED + التَزوير يَصير غَير مَرئيّ
- المُستَخدِم سَأَل: «اشرح ووضح هذا ببساطة» — اكتُشِفَ أنّ الـ rule system كانَ blind لِفِئَة كامِلَة ثانيَة في يَوم واحِد (الديمومَة في الصَباح مَع SG-1، الـ provenance في الظَهر مَع SG-2). Rule #20 يَحرُس الـ runtime، #66 يَحرُس الـ ديمومَة، لَكِنّ لا rule يَحرُس الـ provenance (هَل الـ outputs قابِلَة لِلإِنتاج بَعد تَغَيُّر المَنابِع الخارِجيَّة)
- المُستَخدِم طَلَبَ: «اصلح هذا بشكل كامل» — الإصلاح الجَذريّ (Rule #15) ثُلاثيّ مَرَّة أُخرى:
 1. **الـ code fix**: `SignManifest` + `CatalogSnapshot` + `BuildEnvironment` schemas + `_build_catalog_snapshot` + `_build_sign_manifest` + `_manifest_hash` + `verify_provenance` endpoint في `vehicles.py` — مَنسوخ الـ pattern مِن sibling SQLite-backed services (Rule #23). الـ `cloneSource` string يَبقى لَكِنّ الآن يُرافِقه snapshot كامِل
 2. **الـ tests**: 31 tests جَديدَة في `test_vehicles_provenance.py` تُغَطّي snapshot determinism (نَفس catalog = نَفس root hash) + per-file drift detection (modify/add/delete) + sign-time integration (HTTP 422 على missing/empty catalog) + verify endpoint (6 حالات) + offline verifier round-trip (canonical-JSON ⇒ hash matches)
 3. **الـ rule**: Rule #67 (هذا) — يَفرِض الـ pattern على كُلّ certification artifact مُستَقبَليّ، يَمنَع تَكرار النَمَط في `missions.py` أَو `burn.py` أَو `cert_pack.py` أَو `mission_file.py`
- Rule #67 هو **ثاني founding instance لِـ Rule #58** (rule-system self-audit) في يَوم واحِد — يُثبِت أنّ الـ meta-audit يَعمَل بِشَكل reliable. الـ pattern: SG-1 → Rule #66 (الديمومَة) → SG-2 → Rule #67 (الـ provenance). كِلاهُما اكتُشِف عَبر سُؤال المُستَخدِم العَميق، كِلاهُما أَغلَقَ فِئَة كامِلَة كانَت خارِج الـ 65/66 rule السابِقَة
- الالتِزام الحاليّ في الـ codebase: `vehicles.py` ✅ (بَعد J-R7.RULE67.1) = 1/N signed artifact مُحَصَّن. الـ inventory الكامِل (`PROVENANCE_INVENTORY.yaml`، مُجَدوَل J-R7.RULE67.4) يُحَدِّد الـ N الفِعليّ + يَكشِف الـ gaps المُتَبَقّيَة (missions.sign، burn.sign، cert_pack، mission_file.lock — كُلُّها مُحتَمَلَة)

---


---

## Rule #68 — Source-of-Truth Integrity Discipline (Catalog / Library / Reference Data Tamper Detection)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد ٤ ساعات مِن SG-2 closure) SG-3 في فَحص deep `tools/check_rocket_ssot.py`: الـ gate يَحرُس paths فَقَط (legacy roots banned + SSOT folder location)، صِفر hits لِـ `sha256`/`integrity`/`signature`/`hash`/`checksum`. الـ `index.json` يَحوي metadata بِلا أَيّ hash fields. الـ catastrophic implication: attacker / mis-edit يُعَدِّل `aero_coeffs.csv` بَين CI وَ runtime، الـ Rule #67 يَلتَقِط الـ tampered file كَ truth في الـ snapshot، verify-provenance يَقول `ok=true` دائِماً → الـ tampering غَير مَرئيّ بِالكامِل → MIL-STD-882E §4.3.7 (hazard control tamper) مَكسور
- المُستَخدِم سَأَل: «اشرح هذا ببساطة» — اكتُشِفَ أنّ الـ rule system blind لِفِئَة كامِلَة **ثالِثَة** في يَوم واحِد. الـ pattern الـ هَرَميّ يَتَأَكَّد:
 - **الطَبَقَة 1** (Rule #20): الـ runtime يُنتِج نَفس outputs (يَفتَرِض الـ inputs مَعروفَة)
 - **الطَبَقَة 2** (Rule #66): السِجِلّ يَنجو بَعد restart (يَفتَرِض الـ catalog مَوثوق)
 - **الطَبَقَة 3** (Rule #67): الـ signed_hash يَغطّي catalog snapshot (يَفتَرِض الـ snapshot يَلتَقِط truth)
 - **الطَبَقَة 4** (Rule #68 — هذا): الـ catalog نَفسه — الـ source-of-truth — مَوثوق وَ غَير مُتَلاعَب بِه (لا rule سابِقَة)
- المُستَخدِم طَلَبَ: «اصلح هذا بشكل كامل» — الإصلاح الجَذريّ (Rule #15) ثُلاثيّ:
 1. **الـ code fix**: `py_glue/m13_py/server/catalog_integrity.py` (shared helper، 386 سَطر) + `tools/build_catalog_manifest.py` (CLI builder، 128 سَطر) + `tools/check_catalog_integrity.py` (CI gate، 100 سَطر) + `vehicles._build_catalog_snapshot()` extended بِـ `catalog_integrity.verify_rocket_integrity()` call + `sign_vehicle` يُترجِم `CatalogTamperedError` إلى HTTP 422 + `CatalogManifestMissingError` إلى HTTP 503 (strict mode)
 2. **الـ tests**: 30 tests جَديدَة في `test_catalog_integrity.py` تُغَطّي manifest determinism + walk skip dotfiles + JSON sidecar exclusion + drift detection × 5 kinds + load round-trip + JSON malformed + runtime hook clean/tampered/unsealed + strict-mode toggle + sign-endpoint integration × 4 + CLI tool integration × 4 + canonical disk format
 3. **الـ rule**: Rule #68 (هذا) — يَفرِض الـ pattern (build-time generation + pre-merge gate + runtime verify) على كُلّ source-of-truth في DAL ≥ B (catalog، libraries، baselines، schemas، taxonomy registries)
- Rule #68 هو **ثالِث founding instance لِـ Rule #58 (rule-system self-audit) في يَوم واحِد** — يُؤَكِّد أنّ الـ meta-audit يَكشِف فِئات هَرَمِيَّة كامِلَة. الـ pattern: SG-1 (الديمومَة) → SG-2 (الـ provenance) → SG-3 (الـ source-of-truth integrity). كُلّ مَرَّة الـ rule الجَديدَة تَفتَرِض الطَبَقَة الَّتي تَحتها مَوثوقَة، وَ الطَبَقَة الَّتي تَحتها تَتَّضِح أنّها هي نَفسها بِحاجَة إلى حِراسَة
- الالتِزام الحاليّ في الـ codebase: catalog ✅ (بَعد J-R7.RULE68.1) = 1/N source-of-truth folder مُحَصَّن. الـ wider sweep (`J-R7.RULE68.2`) سَيُغَطّي baselines + schemas + taxonomy registries

---


---

## Rule #70 — Workflow Atomicity Discipline (Side-Effect Actions Wait for Pending Mutations)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد ساعَتَيْن مِن SG-3/Rule #68 closure) SG-6 في فَحص deep `web/src/stores/useVehicleStore.ts:578-649`: الـ `signDraftServer` يَستَدعي `await flush()` ثُمّ `signOnce()` بِلا فَحص؛ الـ `flush()` كانَت `Promise<void>` تَبتَلِع 422 + تَكتُب toast فَقَط؛ الـ caller يُكمِل، الـ sign يَختِم على pre-PATCH state. الـ catastrophic implication: الـ Ed25519 signature شَرعيّ تَقنياً + الـ Rule #67/#68 خَضراء + الـ Rule #66 audit chain تَحوي «approve» row — كُلّ الـ certification chain خَضراء، لَكِنّ السِجِلّ يُمَثِّل bytes لَم يَرها المُشَغِّل عَلى شاشَته
- المُستَخدِم سَأَل: «اشرح ووضح هذا ببساطة واختصار» ثُمّ «اصلح هذا بشكل كامل» — الإصلاح الجَذريّ (Rule #15) ثُلاثيّ:
 1. **الـ code fix (frontend)**: `flush(): Promise<boolean>` + `signDraftServer` يَفحَص `flushOk` + workflow-level error message + `signVehicle(id, summary, expectedVersion?)` 3rd arg
 2. **الـ code fix (backend defense-in-depth)**: `SignRequest.expected_version: Optional[int]` Pydantic + `sign_vehicle` HTTP 409 check مَع full envelope (message + reason + rule + stored_version + expected_version)
 3. **الـ tests**: 9 backend wire tests + 3 frontend mount tests + 3 existing tests مُصَحَّحَة (الـ Rule #70 gate كَشَفَت أنّها كانَت تَخفي silent flush failure)
 4. **الـ rule**: Rule #70 (هذا) — يَفرِض الـ pattern على كُلّ side-effect-emitting action في DAL ≥ B
- Rule #70 هو **خامِس founding instance لِـ Rule #58 في 24 ساعَة** — يُؤَكِّد أنّ الـ meta-audit يَكشِف نَمَط هَرَميّ ثابِت. الـ pattern: كُلّ مَرَّة الـ rules السابِقَة تَفتَرِض الـ step-level integrity كافٍ، وَ يَتَّضِح أنّ الـ sequence-level atomicity مَفقودَة. الـ pattern: SG-1 (الديمومَة) → SG-2 (الـ provenance) → SG-3 (الـ source-of-truth integrity) → SG-4/5 (schema completeness — tracked كَ MOCK_DEBT) → SG-6 (workflow atomicity)
- الالتِزام الحاليّ في الـ codebase: vehicles ✅ (بَعد J-R7.RULE70.1) = 1/N workflow surface مُحَصَّن. الـ wider sweep (`J-R7.RULE70.2`) سَيُغَطّي missions + burn + cert_pack

---


---

## Rule #71 — Mutation Concurrency Discipline (Optimistic Concurrency on Every State Mutation)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد ساعَتَيْن مِن SG-6/Rule #70 closure) SG-7 في فَحص deep `web/src/stores/useVehicleStore.ts` + `py_glue/m13_py/server/vehicles.py:patch_vehicle_draft`: 0 hits لِـ `If-Match`/`ETag`/`expected.+version` في endpoint مَسؤول عَن كُلّ tab-driven draft edits. الـ `_merge_patch` كانَ shallow بِلا أَيّ deep merge، فَالـ partial PATCH `{"frame": {"length": 1.5}}` كانَ يَدوس diameter + wallThickness + finenessRatio بِالكامِل. Two-tab scenario: Tab A يَكتُب length=2 → Tab B (لا يَعرِف) يُرسِل `{frame: {length: 1.5, diameter: 0.15}}` → Tab A's length=2 يُمحى → Tab A يَستَمِرّ يَعرِض length=2 (لا re-fetch) → لَو وَقَّعَ Tab A، الـ Rule #70 يَكشِف stale-version لِلـ SIGN، لَكِنّ الـ data ضاعَت قَبل ذَلِك. CWE-362 + ANSI SQL-92 lost-update anomaly.
- المُستَخدِم سَأَل: «اشرح ووضح هذا ببساطة» ثُمّ «اصلح هذا بشكل كامل» — الإصلاح الجَذريّ (Rule #15) خَمسيّ:
 1. **الـ code fix (backend)**: `_deep_merge(base, patch)` recursive (RFC 7396 subset) + `patch_vehicle_draft` `If-Match` header optional + HTTP 409 مَع envelope كامِل + tolerant على client-ahead + accept quoted/bare ETag
 2. **الـ code fix (frontend)**: `patchVehicleDraft(id, patch, expectedVersion?)` 3rd arg + `flush()` passes `serverVersion` + `isStaleVersion()` discriminator + `refetchAfterStaleVersion()` recovery helper
 3. **الـ tests**: 12 backend wire tests + 4 frontend mount tests + 1 legacy test updated for the 3-arg patch signature (الـ Rule #71 gate كَشَفَ الـ legacy test كانَ يَفحَص strict 2-arg call)
 4. **الـ rule**: Rule #71 (هذا) — يَفرِض الـ OCC + deep merge pattern على كُلّ state-mutating endpoint في DAL ≥ B
 5. **الـ التَكامُل**: مَع Rule #70 — #71 يَحرُس mutation atomicity، #70 يَحرُس seal atomicity. الـ refetchAfterStaleVersion يَرجِع `false` لِيُكَمِّل #70 sign-time `flushOk` check (لَو الـ recovery حَدَث، الـ local mutations ضاعَت، الـ sign يَجِب أن يَفشَل)
- Rule #71 هو **سادِس founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ hierarchical blind-spot cascade المُكتَمِلَة: SG-1 (الديمومَة Rule #66) → SG-2 (الـ provenance Rule #67) → SG-3 (الـ source-of-truth integrity Rule #68) → SG-4/5 (schema completeness Rule #69 deferred) → SG-6 (sign-time atomicity Rule #70) → SG-7 (mutation concurrency Rule #71). كُلّ rule جَديدَة كانَت تَفتَرِض الـ writes تَتَكامَل بِشَكل sequential — Rule #71 هو الـ rule الَّذي يَكشِف أنّ الـ الافتِراض نَفسه يَحتاج حِراسَة.
- الالتِزام الحاليّ في الـ codebase: vehicles ✅ (بَعد J-R7.RULE71.1) = 1/N mutation surface مُحَصَّن. الـ wider sweep (`J-R7.RULE71.2`) سَيُغَطّي missions + gnc_config + burn + parameters

---


---

## Rule #72 — Approximation Regime Coverage Discipline (Hardcoded Design Literals Declared with Regime + Escape)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد ~20 دَقيقَة مِن SG-7/Rule #71 closure) SG-8 في فَحص deep `core_cpp/src/design/static_margin.cpp:127-129`: `c_wing = wing_contribution(spec.wing, /*mach=*/0.3, R.d_ref_m);` — الـ Mach hardcoded لِكُلّ vehicle، بِغَضّ النَظَر عَن الـ operational Mach. الـ catastrophic implication: Page 1.9 traffic-light (أَحمَر/أَخضَر) + Rule #18 classification (stable/marginal/unstable) كِلاهُما يَعتَمِد على هذا الـ SM. LRASM-class بِـ cruise Mach 0.7: wing CL_α أَعلى 14% (Prandtl-Glauert) → CP forward → الـ SM الفِعليّ +0.5 cal (marginal) بَدَل +1.5 cal (stable) الَّذي الـ badge يَعرِضه. Rule #18 يَفلتَر LQR (يَعتَبِره over-engineered لِـ stable) → المُهَندِس يَختار PID → في الـ field الصاروخ على Mach 0.7 marginal → PID لا يَكفي → فِقدان التَحَكُّم. ATGM Mach 2: عَكسيّ — wing CL_α أَقَلّ 50% → SM فِعليّ super-stable، الـ badge يَعرِض unstable → المُهَندِس يَختار LQR (over-engineered) بَدَل PID البَسيط الكافي → wasted complexity. Transonic CP migration 0.5-2 cal (Mach 0.85-1.15) غَير مَرئيّ بِالكامِل.
- المُستَخدِم سَأَل: «اشرح ووضح هذا ببساطة» ثُمّ «اصلح ذلك بشكل كامل» — الإصلاح الجَذريّ (Rule #15) خَمسيّ:
 1. **الـ code fix (backend)**: `compute_static_margin` يَقبَل `mach` parameter (default `kDefaultDesignTimeMach = 0.3` لِبَيت-exact backward compat) + `wing_contribution(spec.wing, mach, d_ref)` يَستَخدِم الـ Mach الفِعليّ + `compute_static_margin_envelope(spec, frac, M_lo, M_hi, N)` worst-case variant + `StaticMarginResult.mach` field لِـ Rule #36 output provenance + 4 convenience wrappers (`_full_tank`/`_dry` backward-compat + `_full_tank_at_mach`/`_dry_at_mach` new)
 2. **الـ pybind binding**: `mach` parameter optional في `compute_static_margin` + new `compute_static_margin_envelope` + 4 convenience wrappers + `StaticMarginEnvelopeResult` class
 3. **الـ registry update**: `static_margin_barrowman::hardcoded_design_params` block جَديد يُوَثِّق الـ Mach baseline + escape overload + escape envelope + `acceptance_three_loop::hardcoded_design_params` يُوَثِّق Bode injection canonical literals (setpoint=0 + amplitude=0.01)
 4. **الـ CI gate**: `tools/check_approximation_hardcoded_params.py` يَفحَص كُلّ `/*<param>=*/<literal>` في `core_cpp/src/design/*.cpp` لَه matching entry في الـ registry + 8 unit tests (Rule #59)
 5. **الـ tests**: 8 backend C++ tests (default bit-exact + Mach sensitivity + wingless Mach-invariance + envelope worst-case + envelope degenerate + result.mach provenance + convenience wrappers match overload)
 6. **الـ rule**: Rule #72 (هذا) — يَفرِض الـ pattern على كُلّ design solver
 7. **الـ التَكامُل**: مَع Rule #34 (shape) — #72 يَفرِض الـ converse (every literal declared)؛ مَع Rule #36 (provenance) — الـ `mach` field يَنشُر الـ regime؛ مَع Rule #37 (production paths) — #72 يَمتَدّ إلى design helpers
- Rule #72 هو **سابِع founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ hierarchical blind-spot cascade المُكتَمِلَة + الـ converse-discovery pattern: SG-1 (الديمومَة Rule #66) → SG-2 (الـ provenance Rule #67) → SG-3 (الـ source-of-truth integrity Rule #68) → SG-4/5 (schema completeness Rule #69 deferred) → SG-6 (sign-time atomicity Rule #70) → SG-7 (mutation concurrency Rule #71) → SG-8 (approximation regime coverage Rule #72). الـ converse cascade: #1↔#10 (vaporware/orphan)، #16↔#47 (UI option/operator-tagged field)، #34↔#72 (approximation contract/hardcoded literal)
- الالتِزام الحاليّ في الـ codebase: static_margin ✅ (بَعد J-R7.RULE72.1) = 1/N design solver مُحَصَّن. الـ wider sweep (`J-R7.RULE72.3`) سَيُغَطّي بَقيَّة design solvers (control_authority، q_envelope، thermal_model، mission_awareness_impact). الـ Page 1.9 + Rule #18 migration إلى envelope variant مُجَدوَل في `J-R7.RULE72.2`

---


---

## Rule #73 — Run-Result Identity Binding Discipline (Result Provenance + Display Atomicity)

### السياق التاريخيّ (1/2)


- المُستَخدِم اكتَشَفَ (2026-06-04، بَعد ~15 دَقيقَة مِن SG-8/Rule #72 closure) SG-9 في فَحص deep `web/src/stores/useSimStore.ts::runSim`: الـ `runReq snapshot` يُلتَقَط عِندَ POST، الـ C++ backend يَستَمِرّ في الـ calculation مَع snapshot mass=50. الـ operator يَفتَح Page 1.6 + يُغَيِّر mass=60 + يَعود لِـ Stage 4. الـ simulation تَنتَهي، C++ يُرجِع results لِـ mass=50. الـ wizard UI يَعرِض apogee + max_q + trajectory (مَحسوبَة لِـ mass=50) بَجانِب `<VehicleSidePanel>` يَعرِض «Vehicle: 60 kg» (الـ live state). الـ operator يَفتَرِض الـ زَوج يُمَثِّل نَفس الـ state — وَ يَكتُب في الـ design review report.
- الـ catastrophic implication: certification reviewer يَرى الـ زَوج «60 kg + 12 km apogee» في الـ screenshot، يَوافِق. الـ صاروخ الفِعليّ في الـ field بِـ mass=60 يَصِل apogee مُختَلِف (مَثَلاً 8 km لِأنّ الـ mass أَعلى). Mission fails.
- الـ blind-spot الـ exact: الـ Rule #67/#68 يَحرُسان الـ sign-time provenance (الـ catalog snapshot + الـ integrity)، الـ Rule #70/#71 يَحرُسان الـ write-time atomicity (sign + PATCH). لَكِنّ لا rule يَحرُس الـ display-time consistency — هَل الـ result + الـ live UI side panel يُمَثِّلان نَفس الـ state؟
- المُستَخدِم سَأَل: «اشرح ووضح ببساطة واختصار» ثُمّ «اصلح ذلك بشكل كامل» — الإصلاح الجَذريّ (Rule #15) سَداسيّ:
 1. **الـ Pydantic schema (backend)**: `RunRequest.vehicle_draft_version + .mission_draft_version` (Optional[int], ge=1) + new `RunSnapshot` model (4 fields) + `RunResponse.run_snapshot` (Optional, always populated)
 2. **الـ endpoint logic (backend)**: `run_sim` يَحسُب `hashlib.sha256(json.dumps(req.model_dump(by_alias=True, exclude_none=False), sort_keys=True, separators=(",", ":")))` deterministic + populates `RunSnapshot` + returns it
 3. **الـ TS interfaces (frontend)**: `RunSnapshot` interface في `web/src/api/sim.ts` + `RunResponse.run_snapshot` optional + `RunRequest.vehicle_draft_version + .mission_draft_version` optional + `buildRunRequestPayload` forwards both
 4. **الـ store (frontend)**: `useSimStore.lastRunSnapshot` ref + `runResultIsStale` computed getter + `runSim` forwards `useVehicleStore().serverVersion ?? null` + captures snapshot after success
 5. **الـ UI component**: `<RunStalenessBanner>` Vue 3 component مَع severity styling + edit count + age display + re-run button + emit
 6. **الـ Page 4.5 mount**: import + mount banner before any KPI + wire `@re-run` handler to route to Page 4.1
 7. **الـ tests**: 8 backend wire tests + 9 frontend mount tests
 8. **الـ rule**: Rule #73 (هذا)
- Rule #73 هو **ثامِن founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ hierarchical blind-spot cascade الـ كامِل: SG-1 (الديمومَة Rule #66) → SG-2 (الـ provenance Rule #67) → SG-3 (الـ source-of-truth integrity Rule #68) → SG-4/5 (schema completeness Rule #69 deferred) → SG-6 (sign-time atomicity Rule #70) → SG-7 (mutation concurrency Rule #71) → SG-8 (approximation regime coverage Rule #72) → SG-9 (run-result identity binding Rule #73). الـ converse-cascade pattern مُكتَمِل: #1↔#10، #16↔#47، #34↔#72، **#67↔#73** (sign-time vs run-time provenance)
- الالتِزام الحاليّ في الـ codebase: `/api/runs` ✅ + Page 4.5 ✅ (بَعد J-R7.RULE73.1) = 1/N run-time endpoint + 1/N display surface مُحَصَّن. الـ wider sweeps (`J-R7.RULE73.2..4`) سَيُغَطّون: Page 4.3/4.4/4.6 + Page 8.x mount points (J-R7.RULE73.2)، Monte-Carlo + WebSocket endpoints (J-R7.RULE73.3)، Stage 5 Verify endpoints + certification PDF (J-R7.RULE73.4)

---

### السياق التاريخيّ (2/2)


- المُستَخدِم اكتَشَفَ (2026-06-04) SG-1 في فَحص deep `audit.py`: `_ENTRIES: List[AuditEntry] = []` على module level مَع 0 sqlite/persist hits + 5 catastrophic implications (restart يَمحو الـ history، chain يَنكَسِر، DO-178C §11.13 FAILED، التَزوير يَصير سَهلاً، Rule #45 قَبِلَه كَ allow-listed)
- المُستَخدِم سَأَل: «القاعدة موجودة اشرح لي هذا الخطأ بلغة مبسطة» — اكتَشَفنا أنّ الـ rule system كانَ blind لِلفِئَة كامِلَةً (الديمومَة). Rule #20 يَحرُس الـ run، #26 يَحرُس الـ tick، #29 يَحرُس الـ session، #45 يَحرُس الـ memory hygiene — لا واحِدَة سَأَلَت «ماذا يَنجو بَعد الإيقاف؟»
- المُستَخدِم طَلَبَ: «اصلح هذا بشكل كامل» — الإصلاح الجَذريّ (Rule #15) ثَلاثيّ:
 1. **الـ code fix**: SQLite + WAL في `audit.py` (J-R7.RULE66.1) — مَنسوخ مِن الـ proven pattern في `vehicles.py` + `missions.py` (Rule #23)
 2. **الـ tests**: 12 tests جَديدَة في `test_audit_durability.py` تُغَطّي restart + counter continuity + chain link survival + signature survival + corrupt-row detection + partial-write rollback + first-boot empty + env override
 3. **الـ rule**: Rule #66 (هذا) — يَفرِض الـ pattern على كُلّ certification record مُستَقبَليّ، يَمنَع تَكرار النَمَط في `approvals.py` أَو `cert_pack.py` أَو `mcap_archive.py` أَو `flight_state.py`
- Rule #66 هو **founding instance لِـ Rule #58** (rule-system self-audit) — اكتِشاف فِئَة كامِلَة خارِج النِظام = exactly الـ pattern الَّذي Rule #58 founded لِكَشفه. الـ entry في `RULE_SYSTEM_AUDIT.yaml` (مُجَدوَل لاحِقاً) يُسَجِّل أنّ الـ proactive audit الأَوَّليّ (2026-06-04) كَشَفَ هذه الفِئَة عَبر سُؤال المُستَخدِم
- الالتِزام الحاليّ في الـ codebase: `vehicles.py` ✅ + `missions.py` ✅ + `audit.py` ✅ = 3/5 سِجِلّ رَسميّ مُحَصَّن. الـ wider sweep (J-R7.RULE66.WIDER-SWEEP، 2026-06-04 — D-MIS-6 closure) رَفَعَت missions + vehicles مِن silent-skip إلى Rule #66 hardened: `SimulationScenarioRecordCorruptError` + `VehicleRecordCorruptError` subclasses لِـ `_record_durability.RecordCorruptError` (Rule #23 shared base)، `_load_all_from_db` يَرفَع على per-row corruption + يُمَرِّر `sqlite3.Error` لِلـ caller (لا silent empty store)، `_simulate_restart_for_tests` mirrors `audit.py`، 22 fault-injection tests في `test_missions_durability.py` + `test_vehicles_durability.py`. الـ 2 stores الباقيَة في `pending_stores`: `cert_pack.py` (different fix shape — glob-based read loop، يَحتاج `CertBundleCorruptError` + visible-corruption response field — J-R7.RULE66.CERT-PACK) + `burn.py` (one level deeper — in-memory only، يَحتاج SQLite migration كامِلَة — J-R7.RULE66.BURN). الـ inventory الكامِل في `DURABLE_EVIDENCE_INVENTORY.yaml` (3 hardened + 2 pending) + CI gate `tools/check_durable_evidence.py` blocking + 8 unit tests `tools/tests/test_check_durable_evidence.py` (Rule #59).

---


---

## Rule #74 — Cross-Field Invariant Discipline (Pairwise / N-ary Physical Consistency)


- المُستَخدِم سَأَل (2026-06-04): «SG-10: Cross-field validators تَنقُص — 11 سيناريو silent — High systematically. Rule #32 (PHYSICAL_ENVELOPE) per-quantity فَقَط. صِفر cross-field invariants عَلى: cg_x_m ≤ frame.length_m... كُلّها تَمُرّ كُلّ القَواعِد، الـ trajectory يُكمِل بِـ status='pass' على garbage فيزياء.»
- الـ honest audit (5-Whys + Rule #58 self-audit lens) كَشَفَ:
 - الـ 73 rule كانَت تَفحَص الـ field واحِداً أَو الـ message واحِداً أَو الـ run واحِداً — **صِفر منها تَفحَص العَلاقَة بَين 2+ scalar في نَفس الـ model**
 - الـ pattern مَوجود في الكود بِشَكل عَفويّ (3 `@model_validator` instances في `vehicles.py` قَبل J-R7.RULE74.1) لَكِنّ بِلا registry، بِلا predicate library، بِلا CI gate
 - كُلّ rule founding سابِق (#66-#73) كانَت تُغطّي **temporal** أَو **structural** integrity (audit durability، artifact provenance، workflow atomicity، concurrency)؛ Rule #74 يُغطّي **spatial/algebraic** integrity داخِل الـ model نَفسه
- الـ founding scope مُحَدَّد بِدِقَّة: 4 enforced (الأَكثَر catastrophic) + 7 deferred (الأَكثَر complexity). الـ wider sweep (J-R7.RULE74.2) يُغلِق الـ 7 deferred. الـ frontend mirror (J-R7.RULE74.3) يُضيف live validation. الـ broader scope (J-R7.RULE74.4) يَفحَص SimulationScenarioDraft + RunRequest + كُلّ Pydantic model بِـ 2+ field مُتَرابِط
- Rule #74 هو **founding instance ثانٍ لِـ Rule #58** بَعد Rule #66 — اكتِشاف فِئَة كامِلَة (cross-field) بِسُؤال المُستَخدِم، الـ rule system كانَ blind لِها رَغم 73 rule سابِقَة. الـ entry في `RULE_SYSTEM_AUDIT.yaml` (مُجَدوَل ضِمن Rule #58 cadence) يُسَجِّل الـ pattern

---


---

## Rule #83 — Semantic Audience Audit Discipline (Operator-Tagged = Execution Consumer)


- المُستَخدِم اكتَشَفَ (2026-06-05) D2 في فَحص deep `gnc_config.py`: `NavigationConfig.q` (15 elements) + `.r` (6 elements) عَلَيهما `audience("operator")` + الـ default يَحوي 6 أَصفار في bias states. الـ catastrophic implications:
 - **Schema mismatch**: persist 15-element vector ≠ run 4-element vector (incompatible representations، no faithful conversion)
 - **Mathematical poison**: الـ 6 أَصفار في الـ default ⇒ singular Q ⇒ filter divergence لَو نُفِّذ
 - **Certification lie**: Ed25519-signed YAML يَحوي الـ values، الـ reviewer يَفتَرِض runtime impact، الـ DO-178C §11.13 trace مَكسور
 - **Rule coverage gap**: 82 قاعِدَة تَفحَص structural reach، لا واحِدَة تَفحَص semantic execution
- المُستَخدِم سَأَل: «اشرح بالعربي لكن شرح تقني» ثُمّ «اصلح ذلك بشكل نِهائيّ وَ جَذريّ» — الإصلاح الـ جَذريّ (Rule #15) خَمسيّ:
 1. **Retag**: `q + r + chain` مِن `operator` إلى `design_time` في `gnc_config.py` + TS mirror
 2. **Default fix**: استِبدال 6 أَصفار بِـ MEMS-tactical bias variances (BMI088 + ADIS16470 datasheet class): accel-bias 1e-8 (m/s²)² + gyro-bias 1e-12 (rad/s)²
 3. **UI relabel**: Page 3.2 explainer يَذكُر Rule #83 + design_time + الـ legacy operator lie
 4. **UI_RUNTIME_REACH split**: الـ legacy entry `gnc-ekf-qr-diag` تَفصيل إلى 3 entries (runwire densities wired + persist q/r design_time_only + chain design_time_only)
 5. **Rule #83 founding**: هذا الـ section + CI gate + registry + 8 unit tests
- Rule #83 هو **founding instance تاسِع لِـ Rule #58 في الـ post-Stage-2 sweep** — يُكَمِّل الـ hierarchical blind-spot cascade: F66 (durability) → F67 (provenance) → F68 (integrity) → F70 (sign atomicity) → F71 (mutation concurrency) → F72 (approximation regime coverage) → F73 (run-result identity) → F82 (operator awareness) → **F83 (semantic vs structural reach)**. كُلّ rule جَديدَة في الـ cascade تَكشِف أنّ الـ rules السابِقَة تَفحَص بُعد بِنيَوياً أَو structural، لَكِنّ تَترُك بُعد آخَر (semantic، execution، meaning) مَكشوفاً
- الالتِزام الحاليّ: D2 founding instance ✅ (post-J-D2.RULE83.1) = 3 founding entries في الـ registry (q/r/chain). الـ wider sweep (`J-R7.RULE83.WIDER-SWEEP`) سَيُغَطّي بَقيَّة الـ operator-tagged fields في `gnc_config.py` + `vehicles.py` + `missions.py` + `schemas.py` لِكَشف الـ orphans الباقيَة

---


---

## Rule #84 — Endpoint Dispatch Consistency (Pre-Flight vs Runtime Agreement)


- المُستَخدِم اكتَشَفَ (2026-06-05) D4 — Chain Backend Dual-Endpoint Drift في فَحص deep `gnc.py::validate_config` + `gnc_factories.py::build_navigation_backend`: الـ `chain` يَجتاز /validate (`valid: true + isReady: true`) لَكِنّ /runs يَرفَض 422. الـ scenario كارثيّ لِأنّ:
 - الـ wizard يُغَطّي الـ id بِـ grey-out (الـ frontend يَعرِف)
 - الـ local migration `migrateChainBackend` يُحَوِّل draft قَديم إلى ekf15 (الـ frontend يَعرِف)
 - الـ runtime يَرفَع 422 مَع رِسالَة واضِحَة (الـ runtime يَعرِف)
 - **الـ /validate وَحده لا يَعرِف** — يَقبَل الـ Pydantic Literal بِدون فَحص runnability
- المُستَخدِم سَأَل: «اشرح بدون مصطلحات انجليزية»، شَرَحتُ، ثُمّ طَلَبَ «اصلح ذلك بشكل كامل»
- الإصلاح خَمسيّ:
 1. **Move SSOTs to runtime module**: `RUNNABLE_CONTROL_BACKENDS` + `CONTROL_NON_RUNNABLE_REASON` نُقِلَت مِن `gnc.py` إلى `gnc_factories.py` (الـ Rule #23 invariant الـ gate يَفرِضه)
 2. **Pre-flight imports**: `gnc.py::validate_config` يَستَورِد الـ 4 SSOTs (`RUNNABLE_NAVIGATION_BACKENDS` + `NAV_NON_RUNNABLE_REASON` + `RUNNABLE_CONTROL_BACKENDS` + `CONTROL_NON_RUNNABLE_REASON`) عَبر `from .gnc_factories import ...`
 3. **Helper**: `_check_dispatch_consistency(cfg)` يَفحَص الـ 2 fields + يَرجِع structured errors
 4. **Wire**: `validate_config` يَستَدعي الـ helper بَعد Pydantic + يُحَوِّل الـ result إلى `valid=false + errors[] + readiness gap`؛ `compile_to_sim` يَستَدعيها + يَرفَع HTTP 422 مَع Rule #84 envelope
 5. **Runtime fail-loud quotes**: `_raise_adaptive_error` يَقتَبِس `CONTROL_NON_RUNNABLE_REASON["adaptive"]` كي يَرى الـ operator نَفس الـ message في /validate وَ في /runs error logs (Rule #13 cross-boundary consistency)
- Rule #84 هو **founding instance عاشِر لِـ Rule #58 في الـ post-Stage-2 cascade**:
 - F66 (durability) → F67 (provenance) → F68 (integrity) → F70 (sign atomicity) → F71 (mutation concurrency) → F72 (approximation regime coverage) → F73 (run-result identity) → F82 (operator awareness) → **F83 (semantic vs structural reach)** → **F84 (cross-endpoint dispatch agreement)**
 - الـ pattern: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #84 يَفتَرِض «الـ endpoints مُتَّفِقَة على ما هو valid» — هذا الافتِراض نَفسه يَحتاج حِراسَة
- الالتِزام الحاليّ: 4 founding pairs ✅ (post-J-D4.RULE84.1)، 15 wire-level tests + 9 gate tests = 24 tests خَضراء، 4 pre-fix dispatch drifts (chain/factor-graph/mht/adaptive) تَنفَجِر الآن في /validate بَدَل /runs. الـ wider sweep (`J-R7.RULE84.WIDER-SWEEP`) سَيُغَطّي endpoint pairs أُخرى في الـ codebase

---


---

## Rule #85 — Visual-Physics Identity Coupling (UI Mesh ↔ In-Browser Sim Vehicle Identity)


- المُستَخدِم سَأَلَ (2026-06-05): «افحص نظام Cinema Live Mode بشكل كامل» — الـ inspection الأَوَّليّ تَبَع Rule #31 (8-layer round-trip + 10 categories) وَ ادَّعى «أَخضَر بِنيَوياً، 4 gaps الـ small severity» (Rules #73 + #80 banner deferred، Rule #51 watch-point، Rule #49 candidate، F52 enum drift).
- المُستَخدِم رَدَّ: «ما هذا الفحص البسيط — أريد فحص أعمق، ذلك النوع من الفحص الذي يفحصه الخبراء ولا تستطيع قواعدك فحصه». الـ honest audit (Rule #38 + Rule #58) كَشَفَ أنّ الـ rule-compliance inspection بِنيَوياً صَحيح لَكِنّ يَترُك فِئَة كامِلَة (semantic + emergent + domain-expertise) بِلا حِراسَة.
- الـ expert lens الـ 12 (real-time graphics، flight test، cinematography، replay determinism، operator UX، Cesium correctness، race conditions، security، mathematical correctness، certification implications، i18n، numerical accuracy، test coverage gaps) كَشَفَت 12 finding، الأَخطَر **F-EXPERT-1**: Cinema Live mode يُحَرِّك default-factory rocket بَينَما يَعرِض الـ user's 3D mesh. الـ 80+ rule «أَخضَر» على هذا الـ pattern بِالكامِل.
- الإصلاح الـ rule-level (هذا الـ session ✅): تَأسيس Rule #85 يَفرِض identity coupling أَو advisory banner أَو tracked-decoupled entry — يَمنَع الـ pattern مِن التَكرار في صَفحات مُسَتَقبَلِيَّة + يُجَدوِل closure لِلـ Cinema founding instance.
- Rule #85 هو **founding instance حادي عَشَر لِـ Rule #58 في cascade الـ post-Stage-2** بَعد:
 - F66 (durability) → F67 (provenance) → F68 (integrity) → F70 (sign atomicity) → F71 (mutation concurrency) → F72 (approximation regime coverage) → F73 (run-result identity) → F82 (operator awareness) → F83 (semantic vs structural reach) → F84 (cross-endpoint dispatch agreement) → **F85 (visual-physics identity coupling)**
- الـ pattern الـ hierarchical يَتَأَكَّد مَرَّة أُخرى: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #85 يَفتَرِض «الـ visual + الـ physics في صَفحَة واحِدَة مِن source واحِد» — هذا الافتِراض نَفسه يَحتاج حِراسَة.
- الـ converse-cascade مُكتَمِل لِـ identity sources:
 - **#80 (server-side run vehicle)** + **#73 (run-time staleness)** + **#85 (in-browser sim ↔ 3D mesh)** = كُلّ identity boundaries مَحروسَة في الـ run + visualization paths.
- الـ unique meta-observation: الـ founding session تَمَّ عَبر expert-lens inspection بَعد الـ rule-compliance inspection ادَّعى «أَخضَر». هذا يُؤَكِّد أنّ الـ Rule #58 cadence + Rule #38 honest verdict + الـ user-driven deep inspection requests كُلُّها essential لِكَشف الـ rule-system blind spots. الـ rule نَفسه (Rule #85) لا يُمكِن أن يَكون اكتُشِفَ تِلقائياً مِن الـ codebase — يَتَطَلَّب expert lens يَنظُر إلى الـ joint visual+physics output كَ certification artifact.

---

## Rule #95 — Physical Validation Provenance Discipline (Reality Gap — Sim ↔ Hardware Validation Ladder)

- **2026-06-07** المُستَخدِم سَأَلَ سُؤالاً جَوهَريّاً نادِراً: «ما هو اكبر خطأ في النظام خطأ لن نكتشفه الى بعد عام كامل». الـ deep-inspection answer كَشَفَت أَنّ الـ 94 قاعِدَة السابِقَة جَميعها تَحرُس **الـ digital envelope** (code ↔ schema ↔ runtime ↔ chain ↔ operator ↔ UX) وَ **صِفر قاعِدَة تَحرُس الـ digital envelope ↔ physical reality**. الـ نِظام بَنى cathedral رَقميَّة كامِلَة (38 صاروخاً + 4 boards + 957 C++ tests + 1141 Python tests + 91 MCAP regression + Ed25519 chains + DO-178C-style evidence) لَكِنَّها تَطفو عَلى افتِراضات لَم تُلامِس wind tunnel أَو fabricated PCB أَو HIL bench أَو air.
- الـ Rule #5 ladder (rung 1=sim / 2=instrumented-host / 3=HIL / 4=field) يَعتَرِف بِالـ ladder بِنيَوياً لَكِنّ rung 1 مَقبول كَ default + لا alarm يَحسُب «كَم mission signed عَلى rung 1 قَبل ما الـ ladder يَتَقَدَّم». الـ Rule #19 (Industry Baseline) أَقرَب لِلواقِع لَكِنّه يَستَخدِم paper figures + published simulations — لَيس wind tunnel runs أَو fabricated boards أَو flown rockets. الـ Rule #34 (Approximation Fidelity) يَفحَص parity مَع truth source — لَكِنّ الـ "truth source" هو sim آخَر. الـ Rule #67/#68/#92 (Catalog Provenance/Integrity) يَحرُسون content + tamper-detection — لَيس validity (tampered = bad، synthetic = OK، الـ rules تَتَجاهَل الـ source-of-truth-vs-reality gap).
- النَتيجَة بَعد 12 شَهراً (السيناريو الَّذي أَسَّسَ الـ rule بِشَكل proactive): 200 signed mission + 200 cert_pack released + 0 hardware hour. الـ trigger الخارِجيّ (DO-178C external audit، insurance review، first range slot، procurement reviewer asking "أَرني صاروخ يَطير") يَكشِف بِالتَتابُع: wind tunnel يُؤَكِّد Cd خاطئ بِـ 25-40%، Allan-variance يُؤَكِّد الـ Gaussian IMU bias model لا يُطابِق الـ MEMS الفِعليّ، PCB fab لِـ badr3-h753 يَكشِف 2-3 pin assignment errors، HIL bench لِلـ controller المُختار يُظهِر saturation عَلى الـ q_dyn الـ 30% أَعلى مِن sim، first field flight يَكشِف trajectory drift 30% + EKF divergence بَعد 4s. كُلّ 200 signed cert تَفقُد قيمَتها — recovery = 6 أَشهُر مِن CFD + tunnel + fab + HIL + re-sign الـ chain كامِلَةً.
- الـ founding instance **fundamentally different** عَن كُلّ founding instances #66-#94 السابِقَة: تِلكَ كانَت **reactive** (defect حَيّ مَكشوف، rule بَعدها لِيَمنَع تَكراره). Rule #95 **proactive** (rule قَبل الـ defect لِأنّ الـ defect لَم يَحدُث بَعد — لِأنّ الـ field test لَم يَحدُث بَعد). هذا أَوَّل founding instance لِـ Rule #58 يَأتي مِن سُؤال «ما الَّذي لَن نَكتَشِفه؟» بَدَل «ما الَّذي اكتَشَفناه». الـ rule تَسبِق الـ defect.
- الـ taxonomy الـ 7-level (catalog_only → cfd_validated → wind_tunnel_validated → pcb_fabricated → hil_bench_tested → sub_scale_flown → full_scale_flown) مُستَنبَطَة مِن الـ aerospace certification practice (DO-178C §11.14 + MIL-STD-882E §4.3.7 + ARP4754A). الـ DAL minimum levels (DAL-D ≥ 1، DAL-C ≥ 2، DAL-B ≥ 3، DAL-A sign ≥ 4، DAL-A release ≥ 5، field ≥ 7) مُتَدَرِّجَة لِتَتَجَنَّب الـ catastrophic "release blocked على الفَور لِأنّ 100% catalog_only" + لِتَجعَل الـ ladder progression visible.
- الـ release-gate alarm (max_catalog_only_pct=50) يَخلِق pressure نَحو الـ rung 2/3 progression بَدَل ما تَبقى schedule كَلام. الـ wider sweep (J-R7.RULE95.2..4) يُغَطّي الـ Pydantic + TS schema parity (Rule #14) + الـ CI gate (advisory 6-month grace via RULE_ADVISORY_DEADLINES.yaml) + cross-reference Rule #87 chain integrity.
- Rule #95 هو **founding instance خامِس-عَشَر لِـ Rule #58** في cascade 2026-06-04→07:
  - F66 (durability) → F67 (provenance) → F68 (integrity) → F70 (sign atomicity) → F71 (mutation concurrency) → F72 (approximation regime coverage) → F73 (run-result identity) → F82 (operator awareness) → F83 (semantic vs structural reach) → F84 (cross-endpoint dispatch agreement) → F85 (visual-physics identity coupling) → F86 (composer child-set semantic closure) → F87 (pipeline chain integrity) → F88-F94 (additional cascade) → **F95 (reality gap)**
- الـ الالتِزام الحاليّ (post-J-R7.RULE95.1): الـ rule مُؤَسَّسَة، `PHYSICAL_VALIDATION_LEVELS.yaml` registry مُكتَمِل (~50 founding entries: 36 vehicles + 4 boards + 5 sensors + 1 actuator + 1 aero exemplar)، MOCK_DEBT aggregate entry مُسَجَّل (`physical-validation-aggregate-catalog-only`)، الـ wider closure (J-R7.RULE95.2..4) مُجَدوَل عَبر 3 sessions لِـ ~14h.

---

## Rule #16 — Behavioral-Diff Coupling Strengthening (J-RULE-FIX-2026-06-08)

- **2026-06-08** المُستَخدِم سَأَلَ سُؤالاً ثُلاثيّاً مُتَتالِياً عَلى الـ rule system نَفسه: «هذه فجوات غير عادية نهائيا ما سببها ما القاعدة الخاطئة ما القاعدة الناقصة؟؟؟؟» (نَهارَ نَفس اليَوم الَّذي v1.1 plan كَشَفَت فيه 14 catalog-to-runtime defects). الـ deep-inspection answer كَشَفَ أنّ Rule #16 (Runtime Reachability) الـ original كانَت تَفترِض ضِمنياً أنّ «الـ data flow = الـ data effect» — هذا الافتِراض كاذِب بِنيَوياً.
- Rule #16 enforcement كانَ AST-grep فَقَط: يَفحَص أنّ الـ field يَصِل ctor parameter عَبر الـ chain. لَكِنّ الـ ctor قَد يَقبَل الـ parameter وَيَتَجاهَله بِالكامِل (الـ 5 controllers في Rule #46 stash-and-warn pattern = الـ canonical instance). الـ field يَجتاز Rule #16 ✅ + يَكذِب behaviorally ❌.
- الـ strengthening (مُضاف في نَفس Rule #16 body كَ subsection `#### 2026-06-08 strengthening`): توضيح صَريح أنّ Rule #16 لَم تَعُد تَكفي وَحدها لِـ `audience: operator` fields في DAL ≥ B. تُكَمَّل بِـ Rule #99 (Input Influence Verification) الَّتي تَفحَص الـ behavioral effect. الـ jadwal الـ 2-axis explicit:
  - **UI option / API field**: Rule #16 (structural) + Rule #99 (behavioral)
  - **Catalog CSV column / YAML block / companion**: Rule #98 (structural) + Rule #99 (behavioral)
- الـ strengthening لا يَكسِر backward compat — هي توضيحيَّة فَقَط. الـ enforcement الفِعليّ لِلـ behavioral diff يَأتي مِن Rule #99 (gate جَديد، advisory 90-day). الـ Rule #16 الأَصليَّة تَبقى blocking كَما هي.

---

## Rule #98 — Catalog Field Reach Discipline (J-RULE-FIX-2026-06-08)

- **2026-06-08** في session J-RULE-FIX-2026-06-08. الـ founding question: «ما القاعدة الناقصة؟» إثر اكتِشاف 14 defect كُلُّها نَفس الـ pattern: catalog field يُقرَأ → dataclass يَحمِله → Pydantic يَقبَله → الـ runtime يَتَجاهَله.
- Rule #16 (Runtime Reachability) scope = UI options + API fields. الـ catalog assets (CSV columns داخِل `web/public/data/rocket_models/`، YAML blocks في `rocket_properties.yaml`، companion files مِثل `gain_table.json`) كانَت خارِج الـ scope. الـ 5 v1.1 aero defects (damping + fin Cl_d/CH_d + roll + CA 3D) كُلُّها structural drops في الـ parser → dataclass → ctor chain لِـ catalog fields، لا UI fields.
- Rule #98 يَفرِض registry (`CATALOG_FIELD_REACH.yaml`) عَبر 3 axes:
  - **(a) CSV columns** (~35 entries المُتَوَقَّعَة: 7 CSV files × ~5 cols/file)
  - **(b) YAML blocks** (~16 blocks في `rocket_properties.yaml`)
  - **(c) Companion files** (`gain_table.json` × 8 controllers + `hardware.yaml` + `datasheet.yaml` + stage-level files)
- الـ rule الـ structural pair لِـ Rule #99 (الـ behavioral). الـ pair الأَكمَل: #98 يَفحَص "الـ chain مَوصولَة" + #99 يَفحَص "الـ chain تُؤَثِّر".
- الـ founding session يَكتُب الـ rule body كامِلَة في AGENTS.md، لَكِنّ الـ registry + الـ CI gate (`tools/check_catalog_field_reach.py`) مُجَدوَلان في v1.1 Phase 6 (الـ "Rule #96" الـ original في الـ v1.1 plan renamed إلى "Rule #98" بَعد الـ canonical #96 = Payload Delivery Completeness أُسِّسَت في J-BPI.1.3 يَوم 2026-06-07).
- Rule #98 هو **founding instance ثامِن-عَشَر لِـ Rule #58** في cascade 2026-06-04→08.

---

## Rule #99 — Input Influence Verification (J-RULE-FIX-2026-06-08)

- **2026-06-08** الـ deep rule. الـ founding question: «ما القاعدة الناقصة؟» في نَفس الـ session. الـ insight الجَوهَريّ: الـ 97 قاعِدَة السابِقَة كُلُّها تَفحَص شَكلاً مِن أَشكال **الـ presence / structure / form** (هَل الـ field مَوجود؟ هَل مُتَّصِل؟ هَل الـ schemas مُتَّفِقَة؟ هَل الـ provenance سَليمَة؟ هَل الـ atomicity مَحفوظَة؟). صِفر منها تَفحَص الـ **behavioral effect**.
- الـ canonical instance الـ مُؤَسِّسَة: Rule #46 stash-and-warn pattern. 5 controllers (PID-cascade + INDI + SMC + Linear-MPC + L1-adaptive) تَدَّعي `supports_scheduling: true` في `MDB.yaml`. الـ `set_schedule(IGainScheduler const&)` يُسَتدَى. الـ stash يَستَقبِل. الـ warn يَنبَعِث. الـ manifest يَختِم. وَ الـ `compute()` يَتَجاهَل الـ stash بِالكامِل — يَستَخدِم الـ static gains في كُلّ tick. الـ field يَجتاز Rule #16 (AST-grep) + Rule #47 (audience tag) + Rule #98 (catalog reach) + كُلّ الـ structural rules. الـ field يَكذِب behaviorally.
- الـ rule في سَطر واحِد: «كُلّ catalog field أَو operator knob أَو runtime parameter يُعلَن في DAL ≥ B + يَدَّعي التَأثير على الـ physics/behavior يَجِب أن يَكون لَه differential test مُسَجَّل في `INPUT_INFLUENCE_REGISTRY.yaml` يُثبِت أَنّ تَغيير قيمَته يُنتِج delta مَقيس في output observable واحِد على الأَقَلّ.»
- الـ differential test pattern: (a) baseline run بِالـ default value، (b) perturbed run بِـ alternative value، (c) assert `|output_delta| / |output_baseline| > threshold` (الـ default = 1%، قابِل لِلتَخصيص per-field).
- الـ founding registry (`INPUT_INFLUENCE_REGISTRY.yaml`) يَحوي 9 pending entries: 5 لِلـ Rule #46 stash-and-warn controllers + 3 لِلـ v1.1 aero defects (damping + roll + CA 3D) + 1 لِلـ `validation.reference_cep_m` post-run check. الـ allow-list (`INPUT_INFLUENCE_ALLOW_LIST.yaml`) يَحوي 5 founding entries: provenance (sign-time-only) + envelope (display-only) + validation.source (citation) + meta.display_name (UI label) + seekers (post-run audit، transitional).
- الـ CI gate (`tools/check_input_influence.py`) جاهِز مَع 3 modes (`--check` / `--report` / `--json`) + 14 unit tests (Rule #59) + advisory mode في `.github/workflows/test.yml` (`continue-on-error: true`). الـ `RULE_ADVISORY_DEADLINES.yaml::rule_99` يُسَجِّل الـ 90-day grace (flip blocking 2026-09-06 بَعد v1.1 Phase 4.5).
- Rule #99 هو **founding instance تاسِع-عَشَر لِـ Rule #58**. الـ deep rule — لا يَكشِف "هَل الـ field يَصِل" بَل "هَل الـ field يُؤَثِّر".

---

## Rule #100 — Sim Path Convergence Discipline (J-RULE-FIX-2026-06-08)

- **2026-06-08** الـ architectural root cause. الـ founding insight: الـ 14 defects في v1.1 plan كُلُّها تَنبُع مِن **مَسارَيْن مُتَوازِيَيْن لِبِناء الـ simulator** نَمَيا مُستَقِلَّيْن:
  - C++ `rocket_simulator_factory.hpp` (consumed by `apps/fleet_runner` + C++ tests) — يَستَخدِم كُلّ الـ 7 CSV tables + كُلّ الـ YAML blocks
  - Python `_make_aero` / `_build_preset_from_entry` (consumed by wizard `POST /api/runs` — الـ production cert pipeline path) — يَستَخدِم 3 CSV tables فَقَط
- Rule #23 (Reusability) يَفحَص الـ code-level copy-paste لَكِنّ لا يَفحَص الـ architectural-level parallel paths consuming different subsets. الـ 14 defects = 14 different symptoms of the SAME architectural divergence.
- Rule #100 يَفرِض registry (`SIM_PATH_REGISTRY.yaml`) لِـ كُلّ simulator construction path في DAL ≥ B + الـ symmetric difference computation عَبر الـ pairs. الـ allow-list (`SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml`) يَحمِل الـ documented divergences مَع `divergence_rationale`.
- الـ founding registry يَحوي 4 paths: `cpp_fleet_runner` (fleet_runner) + `python_wizard_runs` (production) + `python_mc_harness` (production_secondary) + `embedded_build_catalog_pack` (embedded_build). الـ allow-list يَحوي 12 entries: 10 transitional لِلـ v1.1 wider sweep (damping + fin + roll + CA 3D) + 2 permanent لِلـ embedded build (الـ board يَقرَأ الـ catalog مِن NVM لا مِن الـ build pack).
- الـ CI gate (`tools/check_sim_path_convergence.py`) جاهِز + يَجتاز اليَوم في `--check` mode (78 divergences كُلُّها allow-listed) + 12 unit tests (Rule #59). الـ `RULE_ADVISORY_DEADLINES.yaml::rule_100` يُسَجِّل الـ 90-day grace (الـ gate blocking-ready اليَوم، لَكِنّ الـ 10 transitional entries تُحَوَّل إلى wired عَبر v1.1 Phases 1-4).
- Rule #100 هو **founding instance عِشرون لِـ Rule #58**. الـ structural root cause — الـ rule الَّتي كانَت سَتَكشِف الـ 14 defects كَ symptom واحِد قَبل أَيّ منها يَحدُث.

---

## J-RULE-FIX-2026-06-08 — Triple founding summary

الـ 3 rules (#98 + #99 + #100) + Rule #16 strengthening = الـ canonical answer لِلسُؤال «ما القاعدة الخاطئة ما القاعدة الناقصة». الـ 3 rules مَنشورَة في session واحِد لِأنّها inter-dependent:

| Rule | الـ scope | الـ depth |
|---|---|---|
| **#98** Catalog Field Reach | كُلّ catalog field يَدخُل runtime | structural (cheap, fast) |
| **#99** Input Influence Verification | كُلّ declared field يُؤَثِّر على output | behavioral (expensive, deep) |
| **#100** Sim Path Convergence | كُلّ parallel paths مُتَّفِقَة على نَفس الـ catalog subset | architectural (root cause) |
| **#16** strengthening | الـ Rule #16 + Rule #99 معاً = UI option full coverage | clarification (zero-impact) |

الـ founding cascade لِـ Rule #58 وَصَلَ الـ 20 founding instances (#66 → #67 → #68 → #70 → #71 → #72 → #73 → #82 → #83 → #84 → #85 → #86 → #87 → #88 → #89 → #90 → #91 → #92 → #93 → #94 → #95 → #96 → #97 → #98 → #99 → **#100**). الـ pattern مُستَمِرّ: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَ افتِراضاً ضِمنياً.

الـ unique meta-observation: هذه أَوَّل founding session تُؤَسِّس 3 rules مُتَوازِيَة في cascade واحِد. الـ user's question كانَ سُؤال جَوهَريّ ("ما القاعدة الناقصة؟") لا سُؤال spot-fix ("أَصلِح الـ defect X"). الـ rule-system audit (Rule #58) فِعّال بِشَكل واضِح — الـ proactive scope وَصَلَ مَرحَلَة الـ multi-rule founding sessions.

---

## Rule #102 — Meaning-Contract Discipline (2026-06-09)

- **2026-06-09** تأسست بعد سؤال المستخدم المتكرر حول مسار الـ GNC المرجعي: هل المسار الذي يُرسم عند دخول واجهة GNC هو المسار الذي يُضبط التحكم على أساسه، أم أنه محاكاة بدون تحكم؟ المستخدم طلب صراحةً ألا تكون القاعدة مخصصة لهذا المثال فقط، بل للفئة العامة من الخطأ.
- الـ founding insight: القواعد السابقة تحرس الوجود، والـ backend، والـ reach، والـ behavioral effect، والـ sim↔board equivalence. لكنها قد تترك فجوة دلالية: artifact حقيقي وموصول ومختبر، لكن اسمه أو legend أو status يدّعي معنى هندسياً أقوى من دوره الفعلي.
- المثال المؤسس: `referenceTrajectory` في GNC Live Comparison يمكن أن يكون no-control comparison anchor، لا commanded/control reference. الخطأ ليس أن المسار fake؛ الخطأ أن كلمة `reference` قد تجعل المُشغّل يعتقد أنه مسار ضبط التحكم. إذن الفجوة ليست mock ولا missing endpoint، بل semantic-role/claim drift.
- Rule #102 يفرض Meaning Contract لكل concept في DAL ≥ B يؤثر على قرار هندسي أو تشغيلي: `semantic_role`, `means`, `does_not_mean`, `source_of_truth`, `producer`, `consumer_or_evaluator`, `allowed_operator_decisions`, `forbidden_interpretations`, `evidence`.
- الـ semantic_contract_test يضيف بعداً جديداً فوق قواعد #16/#98/#99/#101: فحص positive يثبت أن الـ consumer/evaluator الصحيح يستخدم artifact للدور المعلن، وفحص negative يمنع التأويل الخاطئ مثل baseline يُعرض كـ command، أو schema-valid يُعرض كـ flight-valid، أو sim-ready يُعرض كـ flight-ready.
- Rule #102 هي founding instance جديدة من Rule #58 لنمط: **الشيء صحيح بنيوياً وسلوكياً، لكنه كاذب دلالياً بسبب اسم أو claim غير مضبوط**. هذه فئة مختلفة عن silent backdoor (#99) وعن sim-flight divergence (#101): قد يكون السلوك صحيحاً تماماً، لكن القرار البشري المبني على المصطلح خاطئ.
- النتيجة العملية: أي مصطلح قوي مثل `reference`, `target`, `actual`, `validated`, `ready`, `safe`, `certified`, `complete`, `baseline`, `telemetry`, `prediction`, `phase` لا يدخل DAL ≥ B بلا عقد معنى. إذا كان المصطلح مشتركاً بين معنيين، يُقسم الاسم أو يُمنع claim حتى تُثبت الدلالة.

---

## Rule #103 — Mode-Invariant Domain Surface Discipline (2026-06-30)

- **2026-06-30** تأسست بعد سؤال المستخدم عن `canonical family` في كتالوج الصواريخ: لماذا تظهر كـ dropdown مغلق في catalog-reference، مع أنّها ليست قابلة للتعديل؟ ثم صعّد المستخدم النقطة: الاقتراح الأولي جعل locked/fork يبدوان كواجهتين مستقلتين، وهذا يكسر وحدة النظام.
- الـ founding insight: قواعد #94 و#102 تحرسان قابلية القرار ومعنى المصطلح، لكنها لا تمنع نمطاً أدق: نفس حقيقة الـ domain تُعرض كـ control مختلف حسب mode، فيتكوّن mental model خاطئ أن locked/fork/edit منتجات أو واجهات مختلفة لا صلاحيات فوق نفس الحقيقة.
- Rule #103 يفرض أن حقائق identity/provenance/classification/source/status/readiness تحافظ على نفس التمثيل الأساسي عبر locked/catalog-reference/signed/fork/edit. الوضع يغيّر الأفعال المتاحة (`Change`, `Refine`, `Fork to edit`) ولا يغيّر representation الحقيقة.
- الـ founding anti-pattern هو disabled dropdown كـ read-only display لحقيقة domain. النمط الصحيح: shared domain fact row + action منفصل للتغيير، مع `mode_surface_contract_test` يثبت أن surface semantics ثابتة وأن الاختلاف action availability فقط.
- Rule #103 هي founding instance جديدة من Rule #58 لفئة: **mode-split domain surface drift**. الخطر ليس backend missing ولا semantic claim drift فقط، بل تمثيل UI يجعل نفس الحقيقة تبدو كأشياء مختلفة عبر الأوضاع.

---

## Rule #110 — Evaluation–Execution Causal Separation (2026-07-14)

- **2026-07-14** تأسست (J-RULE-CAUSAL-HARDENING) بعد حادثة إسقاط `acceptance.success_radius_m` (evaluation threshold — نصف قطر دقّة/CEP) إلى `StationaryTargetSpec.radius_m` (physical geometry / termination surface) في مسار كاتالوج Qabthah1. نفس القيمة (100 م) أصبحت شرط إنهاء المحاكاة (سطح دخول ينهي الـ run) وحدَّ قبول في آن واحد، فنتج حكم دائري: `100 <= 100` دائماً صحيح لأن السطح الذي أنهى الرحلة هو نفسه السطح الذي يُقاس ضده.
- الـ founding insight: النظام يحرس **وجود** البيانات (#14 schema)، و**وصولها** (#16/#98)، و**تأثيرها** (#99 «أي تأثير»)، و**مصدرها** (#36)، و**مطابقة اسمها لدورها** (#102) — لكن لا حارس عام لـ **اتجاه التدفق السببي** بين قياسٍ ومعيارِ تقييمه. كل البوابات البنيوية كانت خضراء لأن أياً منها لا يسأل: هل عتبة التقييم causally downstream من الظاهرة المقاسة، أم أنها تدخل الـ dynamics/termination الذي أنتج القياس؟
- المعيار الحاسم الذي أرسته القاعدة: **تغيير حدّ التقييم وحده لا يجوز أن يغيّر الظاهرة المقاسة أو مسار المحاكاة أو زمن/سبب انتهائها** — إلا إذا صرّح العقد أنه شرط تشغيل فيزيائي (`termination_condition`/`safety_abort_threshold`)، وعندها يُفصَل verdict الحدث الفيزيائي عن verdict الدقة، ولا تُنتحَل قيمة سطح الحدث كقياس دقة (CPA) مستقل.
- الاكتشاف المهم أثناء التنفيذ: كود الإنتاج **كان قد صحّح** الـ fan-out المؤسس بالفعل — `success_radius_m` (CEP، evaluation_threshold، تقييم بحت) و`target_radius_m` (البصمة الفيزيائية التي تُغذّي نصف قطر الاعتراض/الإنهاء عبر `_runner_intercept_radius_m`، وهي الاستثناء الفيزيائي المُصرَّح به) و`success_tof_s` و`min_terminal_velocity_mps` صاروا حقول `RunRequest` مستقلة، مع `MissReport.metric_kind ∈ {cpa, target_entry, ballistic_impact}` كـ provenance. النمط الضار يعيش الآن فقط كـ fixtures خبيثة مجمّدة في اختبارات البوابة.
- Rule #110 هي القاعدة المعيارية للحظر؛ الطبقات المساندة: **#99 v2** (يُرقّى من «أي تأثير» إلى «توقيع تأثير»: must_change/may_change/must_not_change + A→B→A)، **#102** (يُوسَّع لتغطية composers/adapters/mappers)، **#17** (`evaluation_status` يمنع verdict دائري)، **#54** (observation window + termination_dependencies)، **#36** (يرتقي إلى causal-provenance).
- الإنفاذ: `SEMANTIC_ROLE_REGISTRY.yaml` (taxonomy مغلقة 12-دور + flow_matrix) + `SEMANTIC_ROLE_ALLOW_LIST.yaml` (استثناءات موقّتة بـ `remove_by_session`) + `EVALUATION_CAUSAL_CONTRACTS.yaml` (عقد لكل decision-KPI) + بوابتا CI `check_semantic_role_flow.py` و`check_evaluation_causality.py` + برهان metamorphic حقيقي `test_evaluation_non_interference.py` (A→B→A عبر النواة الحقيقية) + توسعة `check_input_influence.py` بتوقيع التأثير.
- Rule #110 هي founding instance جديدة من Rule #58 لفئة: **evaluation–execution causal coupling** — الحكم يبدو صحيحاً وكل الأرقام حقيقية والحقول موصولة، لكن القياس ليس مستقلاً عن سبب توقّفه، فيصير الـ verdict دائرياً بينما كل بوابات الشكل/الوصول/التأثير خضراء.

---

## Rule #111 — Accepted-Domain Consumption Discipline (2026-07-15)

- **2026-07-15** تأسست (J-RULE111.ACCEPTED-DOMAIN) بعد اكتشاف أن loader يحتفظ بصفوف `alpha_deg < 0` في جداول الإيروديناميك بينما runtime كان يطوي الاستعلام إلى `abs(alpha)` ويعيد الإشارة خارج الجدول. المثال المؤسس `rocket_canard_single_ba_s`: القيمة المؤلفة `CM(-20°)=-19.69147` تحولت إلى `+19.69147`، بفارق `39.38294`، من دون crash أو NaN.
- الـ founding insight: Rule #98 تثبت وصول الجدول، وRule #99 تثبت تأثير الجدول ككل، لكن الصفوف الموجبة تجعل الاختبار field-level أخضر حتى لو كانت partition السالبة accepted dead data. Rule #111 تفرض local influence + non-interference لكل partition/row/channel/phase مستقلة.
- العقد المغلقة: `direct_signed`, `magnitude_even`, `magnitude_odd`, `direct_indexed`. أي `abs/clamp/round/fold/projection` غير injective يحتاج equivalence contract متحققاً عند boundary؛ وإلا تُرفض البيانات fail-loud.
- الإنفاذ المؤسس: توسعة `INPUT_INFLUENCE_REGISTRY.yaml` بـ `granularity: partition`، وتوسعة `check_input_influence.py` للتحقق من العقد وtarget/isolation assertions، وخمسة اختبارات gate وفق Rule #59، وبرهانا runtime في `test_aerodynamics.cpp` للـ static CM والـ signed Cnq.
- Rule #111 هي founding instance جديدة من Rule #58 لفئة **accepted-domain collapse**: input مركب صحيح ومؤثر ككل، لكن المستهلك يسقط تمييزاً داخلياً authorable؛ نتيجة deterministic وfinite لكنها خاطئة دلالياً.

---

## Rule #112 — Simulation-Oracle Isolation Discipline (2026-07-15)

- **2026-07-15** تأسست (J-RULE112.ORACLE-ISOLATION) بعد فحص EKF المشترك بين المحاكاة والطيران: `SimSnapshot` يستطيع حمل plant position/velocity/quaternion، وكانت مواصفات SRS القديمة تأمر صراحةً بتهيئة estimator من الحقيقة. هذا يجعل الملاحة تبدو دقيقة حتى لو كانت سلسلة الحساسات/المحاذاة معطلة.
- الـ founding insight: الفصل source-set وحده (#6) لا يكفي؛ قد يكون estimator مشروعاً داخل flight archive لكن interface الذي يغذيه يحمل جواب المحاكاة. المطلوب حراسة **مصدر المعلومة**: physical measurement / authorized initialization مقابل plant oracle.
- الإنفاذ المؤسس: `ORACLE_ISOLATION_CONTRACTS.yaml` + exact-token transitional allow-list + `check_simulation_oracle_isolation.py` + عشرة اختبارات للبوابة، وفحص `FlightNavInput` وCMake flight source-set وboard dispatch وSRS وruntime guards وبراهين type-isolation/fail-closed.
- صُححت `SR-NAV-EKF22-001` و`SR-RT-EKF-ON-SCHED-001` وأضيفت `SR-NAV-ORACLE-ISO-001` حتى لا تعيد مواصفة stale إدخال truth bootstrap بعد إصلاح الكود.
- Rule #112 هي founding instance جديدة من Rule #58 لفئة **simulation-oracle leakage**: الخوارزمية finite وحتمية وقد تنجح كل اختبارات الدقة، لكنها نجحت لأنها رأت ground truth لا لأنها قدّرت الحالة من evidence متاح في الواقع.

---
