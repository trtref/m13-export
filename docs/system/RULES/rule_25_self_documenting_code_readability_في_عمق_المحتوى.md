> Rule #25 — Self-Documenting Code (Readability في عُمق المُحتَوى)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #25 — Self-Documenting Code (Readability في عُمق المُحتَوى)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم السادِس في يَوم واحِد عَن مَفهوم Readability. الـ audit كَشَفَ أنّ الـ overlap مَع Rule #22 Maintainability **~70%** (single-letter ban + descriptive naming + comment quality + function length + .clang-format كُلُّها مُغَطّاة). الـ **30% الفَريد** هو **عُمق المُحتَوى** (content depth)، لَيس الـ form: هَل الـ expression نَفسه يَشرَح نَفسه؟ هَل الـ literal numbers تَحمِل معنى؟ هَل الـ parameter names تَحمِل units؟ هَل الـ intermediate steps مُسَمّاة؟
>
> Rule #22 يَحرُس **شَكل الكود** (formatting، function length، comment-ratio، naming conventions). **Rule #25 يَحرُس عُمق التَعبير**: نَفس الـ function يَتبَع Rule #22 (snake_case، < 150 سَطر، header بِالكامِل) لَكِنّ يَنتَهِك Rule #25 لَو كانَت parametersه `(double a, double b)` بَدَل `(double base_command_g, double gain_dimensionless)` أَو يَحوي `0.5 * acc * dt * dt` بَدَل `kTrapezoidalCoeff * acc * dt * dt`.
>
> **scope ضَيِّق بِالقَصد** — لا تَكرار شُروط Rule #22. الـ 4 شُروط الإلزاميَّة هُنا هي ما لا يَفرِضه Rule #22.

#### القاعِدَة في سَطر واحِد

> **«الكود في DAL ≥ B يَجِب أن يَشرَح نَفسه قَبل أَيّ comment: (1) كُلّ scalar/vector يَحمِل unit suffix (`_m`، `_s`، `_kg`، `_g`، `_deg`، `_rad`، `_N`، `_Hz`، `_Pa`، `_K`، `_J`)، (2) كُلّ literal number في expression — غَير 0 / 1 / -1 / 2 — يَكون `constexpr` مُسَمّى مَع شَرح، (3) كُلّ compound expression بِـ > 3 operators تُقَسَّم إلى named intermediate variables، (4) كُلّ function parameter في public/exported API يَحمِل اسم وَصفِيّ + unit (لا `double a, double b` حَتّى لَو > 1 حَرف). الـ overlap مَع Rule #22 (single-letter ban، naming conventions، comment quality) لا يُكَرَّر هُنا.»**

#### الـ 4 شُروط الإلزاميَّة (الَّتي لا يُغَطّيها Rule #22)

| الحالَة | السُلوك |
|---|---|
| **Unit suffix** | كُلّ scalar/vector في DAL ≥ B يَحمِل suffix unit صَريح: distance `_m`/`_km`، time `_s`/`_ms`/`_us`/`_ns`، mass `_kg`/`_g`، acceleration `_m_s2`/`_g`، angle `_deg`/`_rad`، rotation `_rad_s`/`_dps`، force `_N`، pressure `_Pa`/`_kPa`، frequency `_Hz`، temperature `_K`/`_C`، energy `_J`/`_kJ`، power `_W`/`_kW`. **مَمنوع** `double mass` بَدَل `double mass_kg`، `double t` بَدَل `double t_s`، `double angle` بَدَل `double angle_deg`. الـ exception: math indices (`i`, `j`, `k` في loops)، tensor indices في formula implementation (مَع paper citation) |
| **Magic number → named constant** | كُلّ literal number في expression — **غَير** `0` / `1` / `-1` / `2` / `0.5` (لِلـ trapezoidal/midpoint) — يَكون `constexpr` مُسَمّى مَع شَرح القيمَة. **مَمنوع** `if (chi2 > 16.27) reject()` — يَجِب `constexpr double kChi2Threshold = 16.27; // 3σ for 6 DOF (Brown-Hwang §11.4)`. **مَمنوع** `radius * 6378137` — يَجِب `radius * math::wgs84::EARTH_RADIUS_M`. الـ exceptions: physics constants المُوَثَّقَة في paper citation comment، unit conversions صَريحَة (`deg * (M_PI/180)`)، small array sizes (`arr[4]`) |
| **Named intermediate variables** | كُلّ compound expression بِـ > 3 operators (`+`, `-`, `*`, `/`, `%`, `<<`, `>>`، function calls) تُقَسَّم إلى named intermediates مَع unit. **مَمنوع** `return a*b+(c-a)/2.0;` — يَجِب 3-line decomposition: `const auto feedback_term = a * b;` ثُمّ `const auto integrator_contribution = (c - a) * 0.5;` ثُمّ `return feedback_term + integrator_contribution;`. الـ exception: well-known math identities مَع paper reference (Joseph form Kalman update، quaternion multiplication، Rodrigues formula) |
| **Descriptive function parameters في public API** | لا parameter names بِلا معنى — حَتّى `> 1 char` غَير كافٍ. **مَمنوع** `compute(double a, double b, double c)` في public/exported API. **مَطلوب** `compute_blended_command(double base_command_g, double gain_dimensionless, double integrator_state_g)`. الـ exceptions: math API يَتبَع paper notation صَريحَة (`solve(Matrix A, Vector b)` لِـ `Ax=b`)، lambda short-lived (< 5 lines، body مَكشوف لِلقارِئ) |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: parameter بِلا unit (DAL ≥ B)
double compute_mass_flow(double pressure, double temperature, double area);
// ← يَجِب: compute_mass_flow(double pressure_Pa, double temperature_K, double area_m2)

// ❌ النَمَط 2: magic number في hot path
if (innovation_chi2 > 16.27) {
    reject_measurement();  // ← 16.27 = ?
}
// ← يَجِب: constexpr double kInnovationChi2Threshold = 16.27; // 3σ for 6 DOF (Brown-Hwang §11.4)
//          if (innovation_chi2 > kInnovationChi2Threshold) { ... }

// ❌ النَمَط 3: compound expression بِلا decomposition
return q.w()*r.w() - q.x()*r.x() - q.y()*r.y() - q.z()*r.z();
// ← يَجِب named intermediates أَو comment يُسَمّي الـ pattern (quaternion dot product Hamilton)

// ❌ النَمَط 4: cryptic parameter names في public API
double f(double a, double b, double c, double d);
// ← يَجِب: descriptive names + units، إن أَمكَن struct لِـ 4+ params
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: unit suffix discipline (مَوجود بِالفِعل في core_cpp/src/nav/ekf15.cpp:151-152)
Vector3 omega_rad_s = imu.gyro_rad_s - nominal_.gyro_bias_rad_s;
Vector3 acc_b_m_s2  = imu.accel_m_s2 - nominal_.accel_bias_m_s2;

// ✅ النَمَط 2: named constexpr مَع physics citation
// Brown-Hwang Introduction to Random Signals (4th ed) §11.4 Table 11.1:
// chi-squared upper bound at 99.7% (3σ) for 6 degrees of freedom.
constexpr double kInnovationChi2Threshold_6dof = 16.27;
if (innovation_chi2 > kInnovationChi2Threshold_6dof) {
    reject_measurement();
}

// ✅ النَمَط 3: named intermediate variables (المِثال الَّذي ضَرَبَه المُستَخدِم)
double compute_blended_command(
    double base_command_g,
    double gain_dimensionless,
    double integrator_state_g) {
    const double feedback_term_g           = base_command_g * gain_dimensionless;
    const double integrator_contribution_g = (integrator_state_g - base_command_g) * 0.5;
    return feedback_term_g + integrator_contribution_g;
}

// ✅ النَمَط 4: math API مَع paper notation (exception)
// Solve Ax = b via LDLT decomposition (Golub-Van Loan §4.2.6).
// Variable names match the paper: A is SPD, x is the unknown, b is the RHS.
Vector solve_spd(const Matrix& A, const Vector& b) {
    return A.ldlt().solve(b);
}
```

#### Anti-patterns الَّتي تَكشِفُها (overlap-aware: لا تَكرار Rule #22)

| ❌ خَطَأ | ✅ صَحيح | الـ Rule المَسؤولَة |
|---|---|---|
| `double a, double b` parameter names | `double base_command_g, double gain_dimensionless` | **#25** (Rule #22 يَمنَع `tmp/foo/bar` لَكِنّ يَسمَح `a/b`) |
| `if (x > 16.27)` بِدون constant | `constexpr kThreshold = 16.27;` + شَرح | **#25** فَقَط |
| `mass_dry: float` (لا unit) | `mass_dry_kg: float` | **#25** (Rule #22 single-letter rule لا تُغَطّي units) |
| `return a*b+(c-a)/2.0;` (compound) | 3-line decomposition بِـ named intermediates | **#25** فَقَط |
| `tmp = ...` أَو `double t = ...` | `cached_quaternion = ...` أَو `double sim_time_s` | **#22** (single-letter) + **#25** (unit suffix) |
| Function 300 سَطر | تَقسيم إلى 5 helpers | **#22** فَقَط |
| `// increment counter` فَوق `counter++` | حَذف الـ comment | **#22** فَقَط |

#### Pattern Reference (لِلتَقليد)

- **Unit suffix flagship**: `@/home/yoga/FULL/m13/core_cpp/src/nav/ekf15.cpp:151-152` — `imu.gyro_rad_s`، `imu.accel_m_s2`، `nominal_.accel_bias`. الـ pattern مَوجود في كُلّ EKF + UKF + CKF + dynamics + Pydantic schemas.
- **Pydantic unit suffix**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py` — `length_m`, `diameter_m`, `mass_dry_kg`, `wall_thickness_mm` — مُؤَكَّد في Rule #14 audit.
- **Named constant مَع citation**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/math/wgs84.hpp` — `OMEGA_E`, `EARTH_RADIUS_M`, `GRAV_GM` (constants مَنشورَة في NIMA TR8350.2).
- **Named intermediate variables**: المِثال الَّذي ضَرَبَه المُستَخدِم (`compute_blended_command`).
- **Math API exception**: `@/home/yoga/FULL/m13/core_cpp/src/math/dare.cpp` يَتبَع Bryson-Ho notation (`A, B, Q, R, P, K`) صَراحَةً مَع paper citation في الـ header.

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control,fdir,calibration,fleet}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/` (كُلّ ما يَطير)
- `py_glue/m13_py/server/{vehicles,missions,gnc_config,burn,sim_runner,...}.py` (DAL A-B Pydantic schemas + factories) — unit suffix على Pydantic Field names
- Public C++ API (`core_cpp/include/jihad/**/*.hpp` exported functions) — descriptive parameter names إلزاميَّة

لا تَنطَبِق على:
- **DAL D** modules (UI animations، theming، dashboard) — Rule #22 يَكفي
- **Design-only** modules (`covariance_homing.cpp`، `eigenstructure_assignment.cpp`، `stability_analyzer.cpp`) — math notation مَسموح
- **Test fixtures** + golden files — verbose بِالقَصد لِلـ readability المُختَلِفَة (test setup)
- **Generated code** (`*_generated.{py,hpp,ts,cpp}`) — codegen template مُستَثناة
- **Lambda short-lived** (< 5 سَطر، body مَكشوف لِلقارِئ) — context يُغني عَن descriptive names
- **Math API يَتبَع paper notation صَريحَة** مَع citation في الـ header (Bryson-Ho `A,B,Q,R`، Golub-Van Loan `solve(A, b)` لِـ `Ax=b`) — exception مُوَثَّقَة

#### Enforcement (مُجَدوَل J-R7.14.1 .. J-R7.14.2 — **2 sessions جَديدَة**)

**أَقَلّ مِن Rules #20-#24 لِأنّ الـ scope ضَيِّق + tooling مَوجود**:

- **J-R7.14.1** `tools/check_magic_numbers.py` (~3h): يَستَخدِم `clang-tidy readability-magic-numbers` لِـ C++ (مُجَدوَل في `.clang-tidy` بَعد J-R7.11.8) + `ruff PLR2004` (`magic-value-comparison`) لِـ Python + allow-list لِلـ exceptions (0, 1, -1, 2, 0.5، physics constants مَع citation comment). يُسَجِّل الـ ~50+ magic numbers الحاليَّة في `MOCK_DEBT.yaml::magic_number_debt`.
- **J-R7.14.2** `tools/check_unit_suffixes.py` (~4h): يَفحَص Pydantic Field names + C++ struct members + function signatures في DAL ≥ B لِكَشف scalars بِلا unit suffix. الـ heuristic: literal numeric Field/member بِدون suffix مِن الـ canonical list = warning. allow-list لِلـ dimensionless ratios (`pn_gain`, `mach_number`، `damping_ratio`). يُسَجِّل الـ unit-suffix gaps في `MOCK_DEBT.yaml::unit_suffix_debt`.

**ملاحَظَة**: الـ enforcement أَسهَل مِن Rules السابِقَة لِأنّ:
1. `clang-tidy readability-magic-numbers` جاهِز (J-R7.11.8 يُفَعِّله)
2. `ruff PLR2004` جاهِز (J-R7.11.9 ruff Phase 2)
3. الـ codebase **مُلتَزِم بِـ ~75-85%** أَصلاً — unit suffix discipline راسِخَة في `core_cpp/src/nav/`، الـ Pydantic schemas، الـ Rule #14 audit. الـ gap الأَكبَر في magic numbers (50+ instances).

#### العَلاقَة بِالـ rules الأُخرى — الـ overlap الصَريح

| Rule | المُهِمَّة | الـ overlap مَع #25 |
|---|---|---|
| **#22** Maintainability | شَكل الكود (formatting، function length، comment ratio، naming conventions، SPDX headers) | ~70% (single-letter ban، snake_case، comment quality كُلُّها هُنا) |
| **#25** Self-Documenting Code | عُمق المُحتَوى (units، magic numbers، named intermediates، parameter descriptiveness) | الـ 30% المُتَبَقّيَة |
| **#22 + #25** مَعاً = Readability كامِلَة | الـ form + الـ content | الـ Quality Quintet **+ Readability** = 6 rules |
| **#15** Root-Cause | لا band-aid | يَتَكامَل: `if (x > 16.27)` بِدون constant = symptom-fix لِـ readability hazard |
| **#12** Adversarial | NaN/Inf checks | يَتَكامَل: الـ chi2 threshold الَّذي يَطلُبه #12 يَجِب أن يَكون named constant عَبر #25 |

الـ rule **لا تَتَوَسَّع**: إذا الـ codebase طَبَّقَ Rule #22 (function 80 سَطر، snake_case، header كامِل) لَكِنّ بَقِيَ في DAL ≥ B `if (x > 16.27)` بِلا constant + `double mass` بِلا `_kg`، فَ Rule #22 راضِيَة لَكِنّ Rule #25 تَفشَل.

#### F21 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F21 | Hidden self-documentation debt (الكود يَتبَع Rule #22 بِالكامِل — function 80 سَطر، snake_case، header كامِل، naming conventions — لَكِنّ يَستَخدِم magic numbers بِلا constants، parameter names بِلا units، compound expressions بِلا decomposition، public API بِـ `double a, double b` — الـ reader بَعد 6 أَشهُر يَفهَم الـ structure لَكِنّ لا يَفهَم الـ semantics: «لِماذا 16.27؟»، «الـ mass kg أَم g؟»، «الـ angle deg أَم rad؟» — الـ Rule #12 chi2 threshold بِدون constant = ambiguity في DAL ≥ B، الـ Rule #14 schema `mass: float` بِدون `_kg` = unit drift hazard) | Rule #25 `tools/check_magic_numbers.py` (clang-tidy readability-magic-numbers + ruff PLR2004) + `tools/check_unit_suffixes.py` (Pydantic Field names + C++ struct members + function signatures في DAL ≥ B) + `MOCK_DEBT.yaml::{magic_number_debt, unit_suffix_debt}` (kinds جَديدَة لِلـ legacy debt) + cross-reference Rule #22 (لا تَكرار للـ overlap) + 6 Pattern References (ekf15.cpp:151-152 unit suffix + wgs84.hpp named constants + المِثال الَّذي ضَرَبَه المُستَخدِم) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-25` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
