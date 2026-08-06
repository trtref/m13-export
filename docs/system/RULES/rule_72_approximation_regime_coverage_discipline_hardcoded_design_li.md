> Rule #72 — Approximation Regime Coverage Discipline (Hardcoded Design Literals Declared with Regime + Escape)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #72 — Approximation Regime Coverage Discipline (Hardcoded Design Literals Declared with Regime + Escape)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-8 — Static Margin Frozen at Mach 0.3: «`core_cpp/src/design/static_margin.cpp:127-129` — `c_wing = wing_contribution(spec.wing, /*mach=*/0.3, R.d_ref_m);`. Page 1.9 traffic-light يُحسَب عِندَ Mach 0.3 incompressible attached flow. LRASM-class بِـ cruise Mach 0.7 → wing CL_α أَعلى 14% → SM badge كاذِبَة. Mach 2 ATGM → wing CL_α أَقَلّ 50% → SM badge كاذِبَة بِالكامِل. transonic CP migration 0.5-2.0 cal غَير مَرئيّ.» — الـ Rule #34 (Approximation Fidelity Contract) كانَ يَفرِض الـ entry في `APPROXIMATION_REGISTRY.yaml` (وَ كانَ موجود)، لَكِنّ لا rule كانَت تَفرِض أنّ كُلّ **hardcoded physical literal داخِل الـ solver** يَكون مَذكور في الـ entry. الـ `/*mach=*/0.3` تَسَلَّل صامِتاً.
>
> Rule #34 يَفرِض الـ shape (كُلّ entry لَه truth_source + applicable_regimes + إلخ). **Rule #72 يَفرِض الـ converse**: كُلّ hardcoded `/*<param>=*/<literal>` في `core_cpp/src/design/*.cpp` يَجِب أن يَكون مُسَجَّل في الـ entry's `hardcoded_design_params` block مَع `param` + `location` + `valid_regime` + `outside_regime_behavior` + `escape_overload`/`escape_envelope` صَريح. الـ Rule #34 يَكتُب الـ contract لِلـ solver كَكُلّ؛ Rule #72 يَكتُب الـ contract لِكُلّ literal regime-defining داخِله.
>
> **سابِع founding instance لِـ Rule #58 في 24 ساعَة** (SG-1 → Rule #66؛ SG-2 → Rule #67؛ SG-3 → Rule #68؛ SG-4/5 → MOCK_DEBT لِـ Rule #69 المُستَقبَلِيَّة؛ SG-6 → Rule #70؛ SG-7 → Rule #71؛ SG-8 → Rule #72). الـ pattern يَتَّبِع نَفس الـ converse-discovery المُتَكَرِّر: Rule #16 يَحرُس الـ UI option → runtime consumer، Rule #47 يَحرُس الـ converse (Pydantic field operator → UI input). Rule #34 يَحرُس الـ approximation contract، Rule #72 يَحرُس الـ converse (hardcoded literals declared).

#### القاعِدَة في سَطر واحِد

> **«كُلّ hardcoded physical literal مَكتوب كَ `/*<param>=*/<literal>` داخِل `core_cpp/src/design/*.cpp` يَجِب أن يَكون مُسَجَّل صَراحَةً في الـ matching APPROXIMATION_REGISTRY entry's `hardcoded_design_params` block مَع 4 حُقول إلزاميَّة: `param` (الاسم وَ القيمَة)، `location` (الـ function call site)، `valid_regime` (المَدى الفيزيائيّ الَّذي الـ literal يَكون representative فيه)، `outside_regime_behavior` (ماذا يَحدُث لِـ vehicles خارِج المَدى — مَع escape hatch صَريح: overload يَأخُذ الـ param، envelope variant، wider-sweep ticket). الـ literal بِدون تَسجيل = blocker. الـ legacy debt يُسَجَّل في `MOCK_DEBT.yaml::hardcoded_design_param_undeclared` مَع `remove_by_session`.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| `/*<param>=*/<literal>` في `core_cpp/src/design/*.cpp` | يَجِب أن يَكون مَذكور في `APPROXIMATION_REGISTRY.yaml` عَبر entry مَع `approx_source` يُشير إلى الملَفّ، + `hardcoded_design_params` block يَحوي item بِالـ 4 حُقول الإلزاميَّة (`param`، `location`، `valid_regime`، `outside_regime_behavior`) |
| Solver عِندَه literal regime-defining (مَثَلاً `mach=0.3`، `altitude_m=10000`، `temperature_K=288.15`) | يَجِب أن يُوَفِّر escape hatch لِلـ caller: إِمّا (a) overload يَأخُذ الـ param صَريحاً، أَو (b) envelope variant يَسحَب على مَدى، أَو (c) wider-sweep ticket في `MOCK_DEBT` مَع `remove_by_session` |
| Helper-only files (الَّذي لا يَستَهلِكه operator-facing surface مُباشَرَةً، فَقَط solvers أُخرى) | يَجِب أن يَكون في `HELPER_ONLY_FILES` allow-list في `tools/check_approximation_hardcoded_params.py` |
| ادّعاء «session complete» تَلمِس design solver | الـ closure note يُؤَكِّد: «Rule #72: أَيّ hardcoded literal جَديد مُسَجَّل في `APPROXIMATION_REGISTRY` مَع regime + escape hatch + `check_approximation_hardcoded_params.py` يَجتاز» |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: hardcoded literal بِلا أَيّ توثيق (founding SG-8 pattern)
AeroContribution c_wing = wing_contribution(spec.wing, /*mach=*/0.3, R.d_ref_m);
// ← Mach=0.3 silent — vehicles operational at Mach 0.7/2.0 يَحصُلون SM
// مَحسوب عِندَ Mach 0.3، لا rule تَكشِف، لا escape hatch

// ❌ النَمَط 2: hardcoded literal بِدون escape hatch
double design_max_q = 50000.0; // 50 kPa — typical tactical missile
// ← لا overload يَقبَل الـ q، لا envelope variant، لا ticket لِلـ wider sweep

// ❌ النَمَط 3: literal مُغَطّى في entry بِـ schema ناقِص
hardcoded_design_params:
  - param: Mach baseline
    # missing: location, valid_regime, outside_regime_behavior

// ❌ النَمَط 4: literal جَديد بِدون تَحديث registry
// developer adds /*altitude=*/10000.0 to a solver — passes vue-tsc + builds
// + tests pass + Rule #34 still green — لَكِنّ #72 gate يَكشِفه (blocker)
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: hardcoded literal + escape overload + registry entry
double compute_static_margin(spec, frac, double mach = kDefaultDesignTimeMach) {
    auto c_wing = wing_contribution(spec.wing, mach, d_ref);  // ← caller controls
}
// registry:
// hardcoded_design_params:
//   - param: wing Mach baseline (kDefaultDesignTimeMach = 0.3)
//     location: compute_static_margin default arg
//     valid_regime: Mach 0.25-0.4 (incompressible band)
//     outside_regime_behavior: "off-baseline vehicles: pass mach to overload"
//     escape_overload: compute_static_margin(spec, frac, mach)
//     escape_envelope: compute_static_margin_envelope(spec, frac, M_lo, M_hi, N)

// ✅ النَمَط 2: envelope variant returns worst case across range
StaticMarginEnvelopeResult compute_static_margin_envelope(
    spec, frac, double mach_min, double mach_max, int n_samples = 11);

// ✅ النَمَط 3: helper-only file in HELPER_ONLY_FILES allow-list
// tools/check_approximation_hardcoded_params.py:
// HELPER_ONLY_FILES = { "core_cpp/src/design/internal_math_helper.cpp" }

// ✅ النَمَط 4: documented waiver for non-regime constants
hardcoded_design_params_waiver: "Earth radius (6,371,000 m) is a dimensional constant, not a regime knob"
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `/*mach=*/0.3` بِدون registry entry | overload `compute_static_margin(s, f, mach)` + envelope variant + entry | SG-8: silent Mach freeze، operational envelope ignored |
| Hardcoded literal في design solver بِلا escape hatch | overload أَو envelope variant — الـ caller MUST be able to override | لَو لا escape، الـ literal = de-facto policy لِكُلّ الـ codebase |
| `hardcoded_design_params:` item missing `valid_regime` | populate all 4 mandatory fields | الـ schema يَحرُس أنّ كُلّ literal مُوَثَّق بِما يَكفي لِـ informed decision |
| Helper file بِلا entry بِلا allow-list | إِمّا entry أَو HELPER_ONLY_FILES | يَترُك السائِل في tag "هل هذا solver أَو helper؟" |
| Adding new hardcoded literal بِدون updating registry | الـ check_approximation_hardcoded_params.py gate يَكشِف فَوراً | يَمنَع تَكرار SG-8 silently |
| `escape_overload: null` بِلا `escape_envelope` + بِلا `remove_by_session` waiver | إِمّا توفير escape، أَو waiver في MOCK_DEBT::hardcoded_design_param_undeclared | لَو الـ literal تَقتَرِب مِن canonical method constant (مَثَلاً Bode 1% perturbation)، توثيق ذَلِك صَريحاً |
| Registry entry مَع `applicable_regimes` ناقِص لِلـ wider Mach range | المُهَندِس يُوَثِّق الـ envelope الـ مُغَطّى + يَقتَرِح escape | بِدون regime declaration واضِح، الـ Page 1.9 badge يُظهِر «stable» لِأَيّ Mach |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/core_cpp/src/design/static_margin.cpp::compute_static_margin` (الـ `mach` parameter الجَديد، default `kDefaultDesignTimeMach`) + `::compute_static_margin_envelope` (الـ worst-case variant) + `@/home/yoga/FULL/m13/core_cpp/include/jihad/design/static_margin.hpp::StaticMarginResult.mach` (output provenance — Rule #36) + `@/home/yoga/FULL/m13/docs/system/APPROXIMATION_REGISTRY.yaml::static_margin_barrowman::hardcoded_design_params` (4-item block)
- **الـ test contract**: `@/home/yoga/FULL/m13/core_cpp/tests/test_wing_lift.cpp::Rule72_*` (8 tests — default bit-exact + Mach sensitivity + wingless invariance + envelope worst-case + envelope degenerate + result.mach output + convenience wrappers)
- **الـ CI gate**: `@/home/yoga/FULL/m13/tools/check_approximation_hardcoded_params.py` (regex-based AST scan + per-file entry check + per-item schema check + HELPER_ONLY_FILES allow-list + waiver support) + `@/home/yoga/FULL/m13/tools/tests/test_check_approximation_hardcoded_params.py` (8 tests covering Rule #59)
- **Acceptance metrics extension (legitimate canonical-method literals)**: `@/home/yoga/FULL/m13/docs/system/APPROXIMATION_REGISTRY.yaml::acceptance_three_loop::hardcoded_design_params` (Bode injection conventions — `setpoint=0`، `amplitude=0.01` — documented as canonical method constants، not regime knobs)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `static_margin.cpp:127-129` pre-J-R7.RULE72.1: `wing_contribution(spec.wing, /*mach=*/0.3, R.d_ref_m)` بِدون registry entry لِلـ literal، بِدون escape hatch، عَكس الـ wing_contribution نَفسه (الَّذي يَأخُذ Mach بِالفِعل)

#### Scope

تَنطَبِق على كُلّ hardcoded physical literal في `core_cpp/src/design/*.cpp` (الـ design helpers + solvers الَّذين يَستَهلِكهم operator-facing UI):
- **Static margin** (`static_margin.cpp` — closed J-R7.RULE72.1، the founding instance)
- **Control authority** (`control_authority.cpp` — قَد يَحوي hardcoded operating point، يَحتاج audit في الـ wider sweep)
- **Cross-stage coupling** (`cross_stage_coupling.cpp`)
- **Acceptance metrics** (`acceptance_metrics.cpp` — documented في J-R7.RULE72.1 مَع Bode-injection canonical literals)
- **Ballistic estimator** (`ballistic_estimator.cpp` — RK4 dt + atmosphere model already documented)
- **Q envelope** (`q_envelope.cpp`)
- **Thermal model** (`thermal_model.cpp`)
- **Wing lift** (`wing_lift.cpp` — Mach is parameter-driven بِالفِعل، لا hardcoded literals)
- **Mission awareness impact** (`mission_awareness_impact.cpp`)

لا تَنطَبِق على:
- **Flight-only modules** (`core_cpp/src/nav/`، `core_cpp/src/gnc/`، `core_cpp/src/dynamics/` — Rule #37 يُغَطّيها)
- **Test fixtures** (`core_cpp/tests/`)
- **Generated code** (`*_generated.{cpp,hpp}`)
- **Helper-only files** in `HELPER_ONLY_FILES` allow-list (currently empty — every file in design/ is treated as a solver until proven otherwise)
- **Dimensional constants** (Earth radius، gravitational accel — use `hardcoded_design_params_waiver`)

#### Enforcement

- **Backend** ✅ مَبنيّ J-R7.RULE72.1 — `compute_static_margin` Mach-aware overload + `compute_static_margin_envelope` worst-case variant + `StaticMarginResult.mach` output provenance
- **Registry** ✅ مَبنيّ J-R7.RULE72.1 — `APPROXIMATION_REGISTRY.yaml::static_margin_barrowman::hardcoded_design_params` (Mach baseline) + `::acceptance_three_loop::hardcoded_design_params` (Bode injection)
- **CI gate** ✅ مَبنيّ J-R7.RULE72.1 — `tools/check_approximation_hardcoded_params.py` (scan + match + schema + waiver) + 8 unit tests (Rule #59)
- **Tests** ✅ — 8 backend C++ tests (Rule72_* in test_wing_lift.cpp) + 8 gate tests
- **مُؤَجَّل لِـ J-R7.RULE72.2** (الـ wider sweep): Page 1.9 traffic-light + `tools/compute_rocket_stability.py` يُهاجَران إلى `compute_static_margin_envelope` بِـ mission Mach range؛ Rule #18 re-derivation
- **مُؤَجَّل لِـ J-R7.RULE72.3** (الـ wider audit): sweep بَقيَّة design solvers لِكَشف أَيّ hardcoded literals غَير مُسَجَّلَة (control_authority، q_envelope، thermal_model، mission_awareness_impact)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #72 |
|---|---|
| **#34** Approximation Fidelity Contract | #34 يَفرِض الـ entry shape (truth_source، parity_test، إلخ). #72 يَفرِض الـ converse — كُلّ hardcoded literal مَذكور |
| **#36** Output Provenance | `StaticMarginResult.mach` field يُسَمّي الـ Mach الَّذي حُسِبَ عِندَه (لِلـ UI تَرنِدر «+0.4 cal @ Mach 0.9») |
| **#37** Input-Derived Physics | #37 يُمنَع hardcoded literals في **production paths** (تَعتَمِد على run inputs). #72 يُمنَعها في **design helpers** بِدون regime declaration واضِح |
| **#20** Determinism | الـ default value (kDefaultDesignTimeMach = 0.3) يَحفَظ bit-exact backward compat لِكُلّ pre-fix callers |
| **#59** Test-the-Tester | الـ gate الجَديد يَأتي مَع 8 unit tests (negative + positive + schema + waiver + allow-list + edge + regex + live-repo smoke) |
| **#58** Rule-system self-audit | **Rule #72 هو سابِع founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ converse cascade لِلـ rules الإيجابيَّة (#1↔#10، #16↔#47، #34↔#72) |

#### F72 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F72 | Undeclared design regime literal (hardcoded `/*<param>=*/<literal>` داخِل design solver بِلا تَسجيل في `APPROXIMATION_REGISTRY.yaml::hardcoded_design_params` block — الـ literal يَنشُر regime ضِمنيّ على كُلّ الـ codebase، صامِتاً، بِلا escape hatch لِلـ caller الَّذي يَطير خارِج الـ regime؛ Rule #34 schema gate لا يَكشِفه لِأنّه يَفحَص entries المَوجودَة، لا الـ converse؛ Rule #37 لا يَكشِفه لِأنّه scope production paths لا design helpers؛ founding instance 2026-06-04 SG-8: `static_margin.cpp:127-129` `/*mach=*/0.3` hardcoded بِدون تَسجيل، الـ Page 1.9 traffic-light يَستَخدِم Mach 0.3 رَغم الـ vehicle's operational Mach 0.7/2.0، الـ Rule #18 classification (stable/marginal/unstable) يَعتَمِد على نَفس الـ misleading SM، LRASM-class بِـ cruise Mach 0.7 يَحصُل green badge بَينَما الـ SM الفِعليّ marginal، الـ ATGM Mach 2 يَحصُل red badge بَينَما الـ SM الفِعليّ super-stable، الـ transonic CP migration 0.5-2 cal غَير مَرئيّ لِلمُشَغِّل؛ CWE-1041 «Use of Redundant Code» + DO-178C §6.4.4.2 «verification of design» لِلـ envelope عَبر operational regime) | Rule #72 `compute_static_margin(spec, frac, mach=kDefaultDesignTimeMach)` Mach-aware overload + `compute_static_margin_envelope(spec, frac, M_lo, M_hi, N)` worst-case variant + `StaticMarginResult.mach` output provenance + `APPROXIMATION_REGISTRY.yaml::static_margin_barrowman::hardcoded_design_params` block (4 mandatory fields per item: param/location/valid_regime/outside_regime_behavior + escape_overload/escape_envelope/waiver) + `tools/check_approximation_hardcoded_params.py` CI gate (regex AST scan + per-file matching + per-item schema check + HELPER_ONLY_FILES allow-list + waiver support) + 8 backend C++ tests (Rule72_* in test_wing_lift.cpp) + 8 gate unit tests (Rule #59) + Pattern Reference (the founding `static_margin_barrowman` + the acceptance_three_loop canonical-Bode literals) + Anti-pattern reference الحَيّ (`static_margin.cpp:127-129` pre-J-R7.RULE72.1: silent Mach freeze without registry entry, escape hatch, or `applicable_regimes` mention) + composes with Rule #34 (shape) + Rule #36 (provenance) + Rule #37 (production paths) + Rule #18 wider sweep deferred to J-R7.RULE72.2 |

#### السُؤال 64 في الـ checklist

**Approximation Regime Coverage (Rule #72)** — هَل أَيّ `/*<param>=*/<literal>` في `core_cpp/src/design/*.cpp` بِدون entry في `APPROXIMATION_REGISTRY.yaml::hardcoded_design_params` block؟ هَل كُلّ entry's `hardcoded_design_params` items عِندَها الـ 4 حُقول إلزاميَّة (`param` + `location` + `valid_regime` + `outside_regime_behavior`)؟ هَل كُلّ regime-defining literal لَه escape hatch صَريح (`escape_overload`، `escape_envelope`، أَو `hardcoded_design_params_waiver` لِـ canonical method constants)؟ هَل الـ helper-only files في `HELPER_ONLY_FILES` allow-list في `tools/check_approximation_hardcoded_params.py`؟ هَل `tools/check_approximation_hardcoded_params.py` يَجتاز؟ هَل أَيّ new hardcoded literal أُضيف في الـ session تَلمِس design solver مَع تَسجيل في الـ registry قَبل closure؟ السُؤال الحاسِم: «لَو developer يُضيف `/*altitude=*/10000` في design solver، هَل النِظام يُجبِره يَكتُب regime + escape قَبل الـ merge؟ لَو لا — Rule #72 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-72` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
