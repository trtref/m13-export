> Rule #22 — Maintainability Discipline (Human-Temporal Portability)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #22 — Maintainability Discipline (Human-Temporal Portability)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم الثالِث في يَوم واحِد: «الكود مَكتوب بِشَكل مُتَّسِق، قابِل لِلقِراءَة، بَسيط في التَصميم، سَهل الـ debug. بَعد ٦ أَشهُر، تَستَطيع قِراءَة كودك وَفَهمه في دَقيقَة. مُهَندِس آخَر (لَيس أَنت) يَستَطيع تَعديله بِأَمان. هَل القاعِدَة مَوجودَة؟». الـ audit كَشَفَ أنّ الـ codebase **نَظيف بِالحِسّ المُهَندِسيّ** (0 generic naming antipatterns، 17.7% comment ratio، 1 TODO فَقَط في `core_cpp/src`، SPDX + `@req SR-` + `CATEGORY:` headers مُنتَشِرَة)، لَكِنّ **infrastructure الـ tooling مَفقودَة بِالكامِل تَقريباً**: لا `.clang-format`، لا `.clang-tidy`، لا `.prettierrc`، لا `.editorconfig`، الـ `ruff` يَتَجاهَل `E501` (line length)، الـ `eslint` يُعَطِّل كُلّ `@typescript-eslint/*` rules صَراحَةً، لا function-length CI gate، لا complexity gate. **77 function > 100 سَطر** في JIHAD code، **6 منها > 200 سَطر** (الأَطوَل `_camel()` بِـ 306 سَطر، `_load_real_boards()` بِـ 300 سَطر، `step()` في `simulator.cpp` بِـ 256 سَطر). الالتِزام الحاليّ **~50-60%** — أَدنى مِن Rule #20 (~60-70%) وَ Rule #21 (~80%) لِأنّ الـ tooling غَير مَوجود.
>
> Rule #20 يَحرُس **temporal portability** (نَفس inputs → نَفس outputs عَبر runs). Rule #21 يَحرُس **spatial portability** (نَفس code → يَعمَل عَبر compilers/منصَّات). Rule #22 يَحرُس **human-temporal portability**: نَفس الكود قابِل لِلفَهم بَعد ٦ أَشهُر، مِن مُهَندِس آخَر، بِدون مُؤَلِّفه الأَصليّ. الـ 3 rules مُتَناظِرَة مَع 3 أَنواع portability.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كود JIHAD يَجِب أن يَكون قابِلاً لِلقِراءَة + التَعديل + الـ debug بِواسِطَة مُهَندِس آخَر بَعد ٦ أَشهُر بِدون استِشارَة المُؤَلِّف الأَصليّ. الـ enforcement: auto-formatter مَفروض في CI، function-length مَحدود (80 DAL A / 150 DAL B / 250 DAL C-D — Holzmann Rule 4)، cyclomatic complexity مَحدود، TODO/FIXME مَربوط بِـ MOCK_DEBT.yaml، naming تَبَع conventions صَريحَة، كُلّ ملَفّ يَحمِل SPDX + @req + CATEGORY headers، كُلّ data object في أَصغَر scope مُمكِن (Holzmann Rule 6).»**

#### الـ 7 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| File-level headers | كُلّ `.cpp`/`.hpp` في DAL ≥ B يَحوي: (a) `// SPDX-License-Identifier: Apache-2.0`، (b) path comment يُطابِق المَوقِع الفِعليّ، (c) `// @req SR-XXX-NNN` لِكُلّ SR يُغطِّيه الملَفّ، (d) `// CATEGORY: flight_essential\|flight_optional\|design_only` (Rule #6). كُلّ `.py` في `server/` يَحوي docstring مُختَصَر يَشرَح الغَرَض. كُلّ `.vue` في wizard يَحوي top-level comment يَشرَح الـ stage + الـ store dependencies |
| Function length | **لا function > 80 سَطر في DAL A** (flight-critical: `burn.py`، `missions.py`، `audit.py`، `security.py`، firmware build path — Holzmann Rule 4 يَقول 60، نَستَخدِم 80 كَ حَلّ وَسَط واقِعيّ). **لا function > 150 سَطر في DAL B** (`core_cpp/src/{nav,gnc,dynamics,estimator}/` + `embedded/{drivers,runtime,rt}/`). **لا function > 250 سَطر في DAL C/D** (`server/`، `tools/`، `web/src/views/`). الاستِثناءات: codegen مُولَّد (`*_generated.{py,hpp}`)، Pydantic alias generators (`_camel`)، schema migrations — يَجِب أن تَكون مَوسومَة بِـ `# noqa: maintainability/function-length` + entry في `MOCK_DEBT.yaml::function_length_waiver` |
| Cyclomatic complexity | **لا function بِـ complexity > 15** في DAL ≥ B، **> 25** في DAL C/D. الـ nested-if forests تُكسَر عَبر early-return / dispatch table / strategy pattern. الـ rule-based diagnostic functions (`_rule_*` في `diagnostic.py`) مُستَثناة لَو كُلّ branch لَها unit test مُنفَصِل |
| Naming conventions | C++: `snake_case` لِلـ functions/variables، `CamelCase` لِلـ classes/structs، `UPPER_SNAKE_CASE` لِلـ constants. Python: PEP-8 (snake_case functions، CamelCase classes، UPPER لِلـ constants). TS/Vue: camelCase variables/functions، PascalCase components/interfaces. **مَمنوع** single-letter في DAL ≥ B إلّا لِـ loop counters (`i`، `j`، `k`)، math indices في formula implementation (`x`، `y`، `z` في 3D vectors)، أَو math symbols مُوَثَّقَة في الـ paper المُراجِع (`P`، `Q`، `R` لِـ Kalman covariances). **مَمنوع** `tmp`، `foo`، `bar`، `do_thing`، `_x`، `data2` في كُلّ الكود |
| TODO/FIXME debt | كُلّ `TODO`/`FIXME`/`XXX`/`HACK` يَجِب أن يَحمِل: (a) رابِط لِـ `MOCK_DEBT.yaml::<entry_id>` أَو session ID (`J-RX.Y.Z`)، (b) `remove_by_session` صَريح. **مَمنوع** TODO بِدون owner + ticket. الـ `tools/check_todo_debt.py` (مُجَدوَل) سَيَفرِض هذا |
| Auto-formatter + linter | (a) `.clang-format` (Google style + JIHAD overrides) مَفروض عَلى `core_cpp/` + `embedded/` بِـ CI gate. (b) `.clang-tidy` بِـ subset مُحَدَّد (`readability-*`، `bugprone-*`، `cert-*`) مَفروض. (c) `.prettierrc` + `.editorconfig` لِـ `web/src/`. (d) `ruff` Phase 2 (`B + UP + C4 + SIM + PIE + RUF`) + `E501` مَفعَّل بِـ line-length=100. (e) `eslint` typescript-eslint `recommended` لِلـ web. كُلّ الـ formatters مُؤَتمَتَة عَبر pre-commit hook |
| **Smallest scope (Holzmann Rule 6)** | كُلّ data object يُعلَن في **أَصغَر scope مُمكِن**. **مَمنوع** تَعريف مُتَغَيِّر في بِدايَة الـ function لَو لا يُستَخدَم إلّا داخِل `if` block أَو loop body — يُعرَّف داخِل الـ block. **مَمنوع** إعادَة استِخدام نَفس المُتَغَيِّر لِأَغراض مُختَلِفَة (`double temp = compute_x(); ... temp = compute_y();` — اِستَخدِم اسمَين مُختَلِفَين). الـ rationale (Holzmann 2006): «if an object is not in scope, its value cannot be referenced or corrupted. Similarly, if an erroneous value has to be diagnosed, the fewer the number of statements where the value could have been assigned, the easier it is.» clang-tidy `readability-function-cognitive-complexity` + `misc-unused-variables` + `cppcoreguidelines-init-variables` يَكشِفون الـ violations |

#### الـ 5 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: function طَويلَة جِدّاً (> 150 سَطر في DAL ≥ B)
void Simulator::step() {                    // ← currently 256 lines (J-R7.11.10 follow-up)
    // 250+ lines of mixed concerns:
    //   - propagate dynamics
    //   - update sensors
    //   - check stage separation
    //   - log telemetry
    //   - check termination
}                                            // ← يَجِب تَقسيمها إلى 5-6 functions

// ❌ النَمَط 2: نَموذَج «cargo-cult» — copy-paste بَين controllers
// pid_controller.cpp:42  → quat_error = compute_quat_error(q_cmd, q_meas);
// lqr_controller.cpp:51  → quat_error = compute_quat_error(q_cmd, q_meas);  // duplicate
// hinf_controller.cpp:38 → quat_error = compute_quat_error(q_cmd, q_meas);  // duplicate
// → يَجِب نَقل compute_quat_error إلى shared header (مَوجود فِعلاً كَ `quat_error_axis`)

// ❌ النَمَط 3: comment يَشرَح الـ "what" لَيس "why"
int x = 5;                                  // ← set x to 5 (USELESS)
counter++;                                  // ← increment counter (USELESS)

// ❌ النَمَط 4: TODO بِدون owner + ticket
void burn_propellant() {
    // TODO: handle ablation properly         ← مَمنوع
    // TODO(carlos): handle ablation by J-R8.3 ← مَسموح
    // FIXME: see MOCK_DEBT::burn-ablation-WAV ← أَفضَل
}

// ❌ النَمَط 5: عُنف naming (single letter بِدون justification)
double a, b, c, d;                          // ← مَمنوع في DAL ≥ B
double tmp = compute_something();           // ← مَمنوع
auto x_ = old_value;                        // ← مَمنوع (trailing underscore بِلا قَصد)
```

#### الـ 5 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: function مُقَسَّمَة، single responsibility
bool Simulator::step() {
    propagate_dynamics_();                  // 30 lines
    update_sensor_models_();                // 25 lines
    if (check_stage_separation_()) {        // 15 lines
        execute_separation_();
    }
    log_telemetry_();                       // 20 lines
    return check_termination_();            // 10 lines
}
// كُلّ helper function < 50 سَطر، single concern، testable مُستَقِلَّة

// ✅ النَمَط 2: shared helper بَدَل copy-paste
// core_cpp/include/jihad/gnc/control.hpp (quat_error_axis declared here):
inline Vec3 quat_error_axis(const Quat& q_cmd, const Quat& q_meas) noexcept {
    Quat qe = q_cmd * q_meas.conjugate();
    if (qe.w() < 0) qe.coeffs() *= -1;      // double-cover handling
    return 2.0 * qe.vec();
}
// pid/lqr/hinf/smc/lmpc/nmpc controllers كُلُّها تَستَدعي الـ helper

// ✅ النَمَط 3: comment يَشرَح الـ "why" + رابِط لِـ paper/SR
// Use Joseph form (I-KH)P(I-KH)^T + KRK^T instead of (I-KH)P
// because the naive form loses PSD over thousands of ticks
// (Brown & Hwang §5.7.4). Critical for DAL B navigation.
P = T * P * T.transpose() + K * R * K.transpose();

// ✅ النَمَط 4: TODO + owner + session
// TODO(team): J-R8.3 - integrate ablation model into burn pipeline
//             tracker: MOCK_DEBT.yaml::burn-ablation-pending
//             blocker: requires R10.2 air-breathing combustor model

// ✅ النَمَط 5: descriptive naming
double thrust_at_burnout_N;                 // ← clear unit + condition
double sigma_gyro_bias_dps;                 // ← clear unit
auto previous_state = current_state;        // ← clear intent
for (int stage_idx = 0; stage_idx < n_stages; ++stage_idx) {  // ← loop counter ok
    // stage_idx is canonical, not 'i'
}
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `void update() { /* 300 lines */ }` | تَقسيم إلى 5 helpers × 60 سَطر كُلّ مِنها | الفَهم بَعد 6 أَشهُر يَتَطَلَّب reading 5 names بَدَل 300 سَطر |
| Copy-paste `quat_error` في 7 controllers | shared `quat_error_axis` helper | الـ bug يُصلَح في 1 مَوضِع لا 7 — Rule #15 + Rule #22 |
| `// increment counter` فَوق `counter++` | حَذف الـ comment (الكود يُعَبِّر عَن نَفسه) أَو شَرح الـ semantic context | Useless comment = noise، يُخَفِّض الـ signal-to-noise ratio |
| `// TODO: fix later` | `// TODO(carlos): J-R8.3 — refactor` + MOCK_DEBT entry | TODO orphan = silent debt يُنسَى |
| `tmp`، `x`، `data2` في DAL ≥ B | `cached_quaternion`، `position_eci_m`، `sensor_payload` | الـ name يَشرَح الـ unit + الـ context + الـ intent |
| no `.clang-format` | `.clang-format` + pre-commit hook | كُلّ diff يَخلِط formatting changes مَع semantic changes → code review صَعب |
| `eslint` لا rule مُفَعَّل | `eslint:recommended` + `@typescript-eslint/recommended` | warnings كَثيرَة في الأَوَّل، لَكِن semantic bugs تُكشَف |
| Magic number `if (counter > 16.27)` | `constexpr double kChi2Threshold = 16.27;  // 3σ for 6 DOF` | الـ reader بَعد 6 أَشهُر لا يَعرِف لِماذا 16.27 |
| Class بِـ 10+ public methods + 50+ members | تَقسيم إلى classes أَصغَر بِـ single responsibility | God class = اختِبارها + فَهمها صَعب |
| Nested-if 5+ مُستَويات | early-return / dispatch table | cyclomatic complexity > 15 = حالات مَنسيَّة في الـ tests |

#### Pattern Reference (لِلتَقليد)

- **File-level header كامِل**: `@/home/yoga/FULL/m13/core_cpp/src/nav/ekf15.cpp:1-50` (SPDX + path + @req SR-... × N + CATEGORY + Eigen audit comment + design rationale)
- **Function decomposition**: `@/home/yoga/FULL/m13/core_cpp/src/sim/closed_loop_runner.cpp:45-110` — `step()` مُقَسَّمَة إلى 5 numbered steps (1. snapshot conversion، 2. nav update، 3. guidance، 4. autopilot، 5. allocator) كُلّ خَطوَة < 15 سَطر مَع تَعليق يَشرَح الـ "why"
- **shared helper بَدَل copy-paste**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/control.hpp` — `quat_error_axis()` يَستَخدِمه PID + LQR + H∞ + SMC + LMPC + NMPC (J-R7.6.4 closure). Quaternion canonical math (exp/log/multiply/conjugate/R↔q) lives in `@/home/yoga/FULL/m13/core_cpp/include/jihad/math/quaternion.hpp`
- **Naming conventions C++**: `@/home/yoga/FULL/m13/core_cpp/src/nav/ekf15.cpp` كُلُّه snake_case، `@/home/yoga/FULL/m13/core_cpp/include/jihad/control/gain_table.hpp:74-89` — `CamelCase` classes + `UPPER_SNAKE_CASE` constants + `kCamelCase` لِلـ inline constexpr
- **Comment quality (why not what)**: `@/home/yoga/FULL/m13/embedded/drivers/power/ina226/ina226_driver.cpp:14-20` — يَشرَح «INA226 16-bit registers are big-endian on the wire (datasheet Table 7-1 + §7.5). PX4 uses `__builtin_bswap16()` for the same purpose» (الـ why + الـ provenance)
- **TODO debt linkage (proposed)**: لا instance حَيّ بَعد، الـ pattern يَأتي مَع `tools/check_todo_debt.py` في J-R7.11.10

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control,fdir,calibration,fleet}/` + headers في `core_cpp/include/jihad/` — DAL ≥ B
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/protocols/`، `embedded/bootloader/`، `core_cpp/src/bridge/`، `embedded/fc_stub/` — كُلّ ما يَطير + الـ ground-side أَدوات
- `py_glue/m13_py/server/*.py` (DAL A-D server)، `py_glue/m13_py/mdb/*.py`، `tools/*.py` — server + CI
- `web/src/{components,views,stores,composers,lib,types,api}/**/*.{ts,vue}` — DAL C/D wizard
- كُلّ ملَفّ تَعديل (`.cmake`، `.yaml` config، `.toml`) — heuristic style فَقَط، لا linter

لا تَنطَبِق على:
- Generated code (`*_generated.{py,hpp,ts,cpp}`، `tools/*_codegen.py` output) — مُستَثناة مِن formatter
- Vendor 3rd-party deps في `_deps/` (nlohmann json، googletest، FreeRTOS، Eigen)
- Frozen reference (`6DOF_v4_pure/`) — مُجَمَّد، لا يُحَدَّث
- Test fixtures (`*_fixture.cpp`، `*_anchor.json`) — قَد تَكون verbose بِالقَصد

#### Enforcement (مُجَدوَل J-R7.11.7 .. J-R7.11.11 — **5 sessions جَديدَة**)

- **J-R7.11.7** `.clang-format` config (Google base + JIHAD overrides: 100 col + Allman braces لِلـ namespaces) + CI gate `tools/check_clang_format.py` + formatting sweep عَلى `core_cpp/src` + `embedded/` (~10 ساعات: 4 سَاعَات سَوَيب + 6 سَاعَات CI integration + diff review)
- **J-R7.11.8** `.clang-tidy` config (subset: `readability-*`, `bugprone-*`, `cert-*`, `modernize-use-*`، performance-* selectively) + CI gate + سَوَيب cleanup pass (~12 ساعَة: 6 ساعات config + 6 ساعات إصلاح warnings الأَكثَر خُطورَة)
- **J-R7.11.9** `.prettierrc` + `.editorconfig` + `eslint:recommended` + `@typescript-eslint/recommended` (relaxed subset) + سَوَيب على `web/src/` + integration في CI (~6 ساعات)
- **J-R7.11.10** `tools/check_function_length.py` + `tools/check_cyclomatic_complexity.py` (يَستَخدِم `radon` لِـ Python، `clang-tidy readability-function-size` لِـ C++) + populate `MOCK_DEBT.yaml::function_length_waiver` لِلـ 77 long-function الحاليَّة + remove_by_session لِكُلٍّ (~8 ساعات: 3 tooling + 5 cataloging)
- **J-R7.11.11** `tools/check_todo_debt.py` يَفحَص كُلّ `TODO`/`FIXME`/`XXX`/`HACK` في الـ codebase + يَتَطَلَّب `(name)` + reference إلى `MOCK_DEBT.yaml::<id>` أَو `J-RX.Y.Z` session + populate الـ ~37 TODO الحاليّ في الـ register (~4 ساعات)

**ruff Phase 2 (P0.8.1)** — مَوجود في pyproject.toml كَ comment، يُغلَق ضِمن J-R7.11.9 (تَوسيع الـ select لِيَشمَل `B + UP + C4 + SIM + PIE + RUF` + إعادَة تَفعيل `E501`).

- **MOCK_DEBT entry** `maintainability_debt` kind لِكُلّ violation حاليّ مَع `remove_by_session` صَريح

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#20** Determinism | نَفس inputs → نَفس outputs عَبر runs | temporal portability (زَمَن الـ run) |
| **#21** Portability | نَفس code → يَعمَل عَبر compilers/منصَّات | spatial portability (مَكان الـ compile) |
| **#22** Maintainability | نَفس الكود قابِل لِلفَهم بَعد ٦ أَشهُر، مِن مُهَندِس آخَر | human-temporal portability (زَمَن البَشَر) |
| **#15** Root-Cause | لا band-aid، الإصلاح جَذريّ | يَتَكامَل: maintainability code أَسهَل في root-cause analysis |
| **#6** Source-Set | `CATEGORY:` header مَفروض | يَتَكامَل: Rule #22 يَفرِض الـ header في كُلّ ملَفّ |

الـ 3 portability rules + الـ root-cause discipline = «الكود يَعمَل في كُلّ مَكان (Rule #21) + يُنتِج نَفس النَتائِج عَبر الأَزمِنَة (Rule #20) + يَفهَمه أَيّ مُهَندِس بَعد 6 أَشهُر (Rule #22) + لا band-aid تَرقيعيّ (Rule #15)».

#### F18 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F18 | Hidden maintainability debt (functions طَويلَة بِلا تَقسيم 200+ سَطر، cyclomatic complexity > 25 nested-if forests، copy-paste pattern عَبر 5+ ملَفّات، TODO بِلا owner + session ID، magic numbers بِلا constant + شَرح، naming غَير مُتَّسِق، formatting drift بَين الـ مُؤَلِّفين، missing SPDX/CATEGORY headers، useless comments تَشرَح what لا why، **data objects مُعرَّفَة في scope أَكبَر مِن المَطلوب + مُتَغَيِّرات تُعاد استِخدامُها لِأَغراض مُختَلِفَة (Holzmann Rule 6)** — الكود «يَعمَل» اليَوم لَكِنّ بَعد 6 أَشهُر مُهَندِس جَديد يَستَغرِق 2 يَوم لِفَهم function واحِدَة، كُلّ تَعديل يَكسِر شَيئاً، الـ debt تَتَراكَم صامِتاً) | Rule #22 `.clang-format` + `.clang-tidy` + `.prettierrc` + `.editorconfig` + `tools/check_function_length.py` (max 80 DAL A، 150 DAL B، 250 DAL C/D — Holzmann Rule 4) + `tools/check_cyclomatic_complexity.py` (max 15 DAL ≥ B، 25 DAL C/D) + `tools/check_todo_debt.py` (TODO يَحمِل owner + ticket) + ruff Phase 2 (`E501` مَفعَّل + `B + UP + C4 + SIM + PIE + RUF`) + eslint recommended + clang-tidy `misc-unused-variables` + `cppcoreguidelines-init-variables` (Holzmann Rule 6) + `MOCK_DEBT.yaml::maintainability_debt` لِلـ 77 long functions + 37 TODOs الحاليَّة (legacy debt) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-22` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
