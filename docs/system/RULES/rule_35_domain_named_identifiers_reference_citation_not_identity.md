> Rule #35 — Domain-Named Identifiers (Reference = Citation, not Identity)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #35 — Domain-Named Identifiers (Reference = Citation, not Identity)

> أُسِّسَت **2026-05-29** بِطَلَب صَريح مِن المُستَخدِم بَعد أن لاحَظَ أنّ verification harness سُمِّيَ `zarchan_engagement_2d` (باسم المُؤَلِّف Zarchan + رَقم الفَصل Ch.2). القَواعِد السابِقَة تَحرُس **صِحَّة** الكود (هل يَطير؟ يَنجو؟ deterministic؟ portable؟ maintainable؟). Rule #35 تَحرُس **هُوِيَّة التَسمية**: المرجع (مُؤَلِّف / كِتاب / فَصل) هو **مَصدَر المَعرِفَة**، يُذكَر كَـ **استِشهاد (citation)** فَقَط — وَلا يَصير **اسم** الكود.

#### القاعِدَة في سَطر واحِد

> **«لا يَجوز أن يُسَمَّى أَيّ مُعَرِّف كود (file / namespace / class / struct / function / variable / SR-id / test-suite / baseline-fixture file / registry-entry id) باسم مُؤَلِّف أَو عُنوان كِتاب أَو رَقم فَصل/listing. المُعَرِّفات تُسَمَّى بِالمَفهوم الهَندَسيّ الصَحيح (ما يَفعَله الكود). المرجع يُذكَر كَـ citation (provenance) فَقَط في: تَعليق `// Reference:`، نَصّ الـ SR، `meta.yaml::source.citation`، `BASELINE_REGISTRY::source.citation`. الاستِثناء الوَحيد: المَعايير/النَماذِج الَّتي اسمُها القانونيّ هو المُصطَلَح الهَندَسيّ نَفسه (US Standard Atmosphere 1976، WMM، WGS84، NACA-1135، ISO/MIL-STD/DO-178C، IEEE 754، RFC 6455) — هذه أَسماء domain صَحيحَة، لا أَسماء مُؤَلِّفين.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالة | السلوك |
|---|---|
| تَسمية مُعَرِّف كود يُستَفاد من مرجع | يُسَمَّى بِالمَفهوم (`engagement_2d`، `pn_maneuver_accel`، `first_order_iir`)، **لا** بِالمُؤَلِّف/الكِتاب/الفَصل (`zarchan_engagement_2d`، `bryson_ho_double_integrator`، `*_ch2`) |
| الاستِفادة من المعلومة | المعلومة (المعادلة/المنهجيّة) تُطَبَّق بِأَسمائها الهَندَسيَّة الصَحيحة؛ المرجع يُوَثَّق كَـ provenance في تَعليق/SR/meta/registry — وُجوب الاستِشهاد (Rule #19) يَبقى |
| baseline fixture (CSV) + registry entry id | يُسَمَّى بِالسيناريو/المَفهوم (`pn_engagement_2d.csv`، `lqr_double_integrator.csv`، `three_loop_mach3_alpha10.csv`)؛ المصدر المنشور في `meta.yaml::source` + `registry::source.citation` |
| مِعيار/نموذج اسمُه القانونيّ = المُصطَلَح | مَسموح كَما هو (`us_standard_1976`، `wmm`، `wgs84`، `naca_1135`) — ليس اسم مُؤَلِّف، بل اسم المِعيار |

#### التمييز الجَوهَريّ — Citation ≠ Identity

| | المُؤَلِّف / الكِتاب / الفَصل | المَفهوم الهَندَسيّ |
|---|---|---|
| **يَعيش في** | تَعليق `// Reference:`، SR `text`، `meta.yaml::source`، `BASELINE_REGISTRY::source` | اسم الملَفّ / الـ class / الـ function / الـ SR-id / الـ baseline file / الـ registry id |
| **مِثال** | `// Reference: Zarchan, Tactical & Strategic Missile Guidance, Ch.2` | `engagement_2d.hpp`، `Engagement2DConfig`، `pn_maneuver_accel` |
| **السَبَب** | المرجع قد يَتَغَيَّر/يَتَعَدَّد (مصدر ثانٍ لِنَفس المفهوم)؛ هو provenance | المفهوم ثابِت؛ يَصِف ما يَفعَله الكود — يَفهَمه أَيّ مُهَندِس بِلا الكِتاب |

#### الـ 3 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: ملف/رمز باسم المُؤَلِّف + الفَصل
// zarchan_engagement_2d.hpp
struct ZarchanEngagement2DConfig { ... };
double zarchan_maneuver_accel(...);          // ← اسم مُؤَلِّف في function

// ❌ النَمَط 2: SR id / test suite باسم الفَصل
// @req SR-DSN-ZARCHAN-CH2-001
TEST(ZarchanCh2, ...) { ... }

// ❌ النَمَط 3: baseline fixture / registry id باسم المُؤَلِّف
// core_cpp/tests/baselines/lqr_controller/bryson_ho_double_integrator.csv
// BASELINE_REGISTRY: - id: lqr-bryson-ho-1975-applied-optimal-control
```

#### الـ 3 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: مفهوم في الاسم + مرجع في تعليق
// engagement_2d.hpp
// Reference: Zarchan, "Tactical and Strategic Missile Guidance", Ch.2 — the
// 2-D point-mass engagement methodology this harness reproduces.
struct Engagement2DConfig { ... };
double pn_maneuver_accel(...);               // PN closed-form, concept-named

// ✅ النَمَط 2: SR id / test بِالمفهوم
// @req SR-DSN-ENGAGEMENT-2D-001  (text يَستَشهِد بِـ Zarchan كَمصدر)
TEST(Engagement2D, ...) { ... }

// ✅ النَمَط 3: baseline بِالسيناريو + المصدر في meta/registry source
// core_cpp/tests/baselines/lqr_controller/lqr_double_integrator.csv
// BASELINE_REGISTRY: - id: lqr-double-integrator
//                      source: { citation: "Bryson & Ho 1975, Applied Optimal Control, Example 5.1.1" }
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `zarchan_engagement_2d.hpp` | `engagement_2d.hpp` + `// Reference: Zarchan Ch.2` | الاسم يَصِف المفهوم؛ المرجع citation |
| `SR-DSN-ZARCHAN-CH2-001` | `SR-DSN-ENGAGEMENT-2D-001` (text يَذكُر Zarchan) | الـ SR id مفهوميّ؛ المصدر في الـ text |
| `bryson_ho_double_integrator.csv` | `lqr_double_integrator.csv` + meta source = Bryson-Ho | الـ fixture بِالسيناريو؛ المصدر في meta |
| `id: pn-zarchan-2012-...` | `id: pn-engagement-2d` + `source.citation` | الـ registry id مفهوميّ؛ المصدر حَقل صَريح |
| حَذف ذِكر المرجع تَماماً | إبقاء `// Reference:` + meta `source` | المعلومة مِن مرجع — توثيق المصدر إلزاميّ (Rule #19) |
| `us_standard_1976` (يُظَنّ خَطَأً مُؤَلِّفاً) | يَبقى — هو اسم المِعيار القانونيّ | المعايير ≠ مُؤَلِّفون |

#### Pattern Reference (لِلتَقليد)

- **founding instance + الإصلاح**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/design/engagement_2d.hpp` (كانَ `zarchan_engagement_2d.hpp`) — مفهوميّ الاسم، Zarchan في تَعليق `// Reference:` + الـ SR text + الـ baseline `meta.yaml::source`.
- **التَمييز الصَحيح أصلاً**: أَسماء الخوارزميات مفهوميَّة دائماً (`three_loop_autopilot.cpp`، `lqr_controller.cpp`، `proportional_navigation`) — المُؤَلِّف يَظهَر فَقَط في `BASELINE_REGISTRY::source.citation`. هذا هو النَمَط المَطلوب تَعميمه على الـ baseline ids + الـ fixture files.
- **الاستِثناء (مِعيار)**: `core_cpp/tests/baselines/atmosphere/us_standard_1976_table_iii.csv` + `wmm`/`wgs84` — أَسماء معايير قانونيَّة، تَبقى.

#### Scope

تَنطَبِق على كُلّ مُعَرِّفات الكود في المشروع: `core_cpp/`، `embedded/`، `py_glue/`، `web/src/`، أَسماء ملَفّات + namespaces + classes + functions + variables + SR ids (`docs/system/SRS.yaml`) + test suites + baseline fixture file names + `BASELINE_REGISTRY.yaml` entry ids + `APPROXIMATION_REGISTRY.yaml` ids.

لا تَنطَبِق على: التَعليقات + نُصوص الـ SR + `meta.yaml::source` + `registry::source` (هذه مَوضِع الاستِشهاد المَطلوب) + المعايير القانونيَّة (US Standard/WMM/WGS84/NACA/ISO/MIL-STD/DO/IEEE/RFC) + المراجع الخارِجيَّة في `docs/references/` + `6DOF_v4_pure/` المُجَمَّد.

#### Enforcement (J-R7.38.1 ✅ — gate built + wired + green)

- **CI gate** `tools/check_reference_naming.py` ✅ (wired blocking في `.github/workflows/test.yml`) — يَفحَص: (1) أَسماء الملَفّات تَحت `core_cpp/`، `embedded/`، `py_glue/{m13_py,tests,bindings}`، `web/src/`؛ (2) `- id:` في `BASELINE_REGISTRY.yaml` + `APPROXIMATION_REGISTRY.yaml`؛ (3) `scenario:` في baseline `*.meta.yaml`؛ (4) **الرموز المُعَلَنَة** (`def`/`class`/`struct`/`namespace`/`TEST`/`using`) — tokenize عَبر snake + camelCase — ضِدّ author-surname tokens (zarchan، bryson، jackson، markley، sola، crassidis، arasaratnam، haykin، shoemake، stevens، stengel، …) + chapter tokens (`chN`/`listing`). allow-list لِلمعايير (us/standard/1976/wmm/wgs84/naca/noaa/nima/iso/mil/std/do/ieee/rfc/agard/icao/apl). أَيّ token مُؤَلِّف/فَصل في مُعَرِّف = fail (إلّا entry في `MOCK_DEBT.yaml::reference_naming_debt` مَع `identifier:` + `remove_by_session`).
- **J-R7.38.1 migration ✅**: الـ founding instance + كُلّ الـ analogs مُهاجَرَة (0 debt entries): `zarchan_engagement_2d`→`engagement_2d`، `ZarchanEngagement2DConfig/Result`→`Engagement2D*`، `zarchan_{heading_error,maneuver}_accel`→`pn_*`، `ZarchanSample`→`EngagementSample`، `SR-DSN-ZARCHAN-CH2-*`→`SR-DSN-ENGAGEMENT-2D-*`؛ baselines: `zarchan_ch2_engagement`→`pn_engagement_2d`، `zarchan_ch1_step_response`→`first_order_iir_step_response`، `jackson_apl_mach3_alpha10`→`three_loop_mach3_alpha10`، `bryson_ho_double_integrator`→`lqr_double_integrator`، `shoemake_slerp_basis`→`quaternion_slerp_basis`؛ registry ids: `ekf15-markley`→`ekf15-mekf`، `ekf15-sola`→`ekf15-error-state-ins`، `ekf22-markley`→`ekf22-mekf`، `ukf15-crassidis-markley`→`ukf15-usque`، `ckf15-arasaratnam-haykin`→`ckf15-cubature`؛ test/helper symbols: `FirstOrderIirZarchanCh1`→`FirstOrderIirStepResponse`، `test_zarchan_gap6_*`→`test_oversized_dt_*`، `_stevens_4_13_body`→`_stability_margin_body`. كُلّ الاستِشهادات (Zarchan/Jackson/Bryson-Ho/Markley/…) بَقِيَت في `// Reference:` + SR text + `meta.source` + `registry.source`.

#### العَلاقَة بِـ Rule #19 (Industry-Benchmark Anchoring)

لا تَعارُض: Rule #19 يَفرِض **الاستِشهاد بِالمصدر** في `source.citation` (provenance إلزاميّ) — Rule #35 يَفرِض أنّ هذا الاستِشهاد يَعيش في حَقل `source`/تَعليق، لا في **اسم** المُعَرِّف. الاثنان مَعاً: «الـ baseline مَربوط بِمصدر مَنشور (#19) + المُعَرِّف مُسَمّى بِالمفهوم وَالمصدر في حَقل source (#35)».

#### F29 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F29 | Reference-as-identifier (مُعَرِّف كود مُسَمّى باسم مُؤَلِّف/كِتاب/فَصل بَدَل المفهوم الهَندَسيّ — يَربُط هُوِيَّة الكود بِمصدر واحِد، يَنكَسِر عِندَ إضافَة مصدر ثانٍ لِنَفس المفهوم، يُخفي **ما يَفعَله** الكود خَلف اسم كِتاب) | Rule #35 `tools/check_reference_naming.py` + allow-list لِلمعايير + `MOCK_DEBT.yaml::reference_naming_debt` + التمييز citation-vs-identity (المصدر في `// Reference:` / SR text / meta.source / registry.source فَقَط) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-35` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
