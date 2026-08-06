> Rule #44 — No Unreachable / Useless Code (JSF-AV §4.24 AV 186-187)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #44 — No Unreachable / Useless Code (JSF-AV §4.24 AV 186-187)

> أُسِّسَت **2026-06-02** بَعد مُراجَعَة JSF-AV §4.24 Flow Control Structures (AV Rule 186 + AV Rule 187، https://www.stroustrup.com/JSF-AV-rules.pdf). النِظام أَخَذَ مِن §4.24 قَواعِد دِفاع الـ control flow (Rule #27 — switch default، if/else if، fall-through، goto/continue، FP loop counter، FP equality)، لَكِنّ **AV 186 (no unreachable code) + AV 187 (no non-null statements without side-effect) — بَقِيا غَير مُؤَسَّسَيْن صَراحَةً**.
>
> هاتان القاعِدَتان **بَسيطَتان جِدّاً لَكِنّهما تَكشِفان أَخطَر صِنف bugs**:
>
> 1. **AV 186** يَمنَع dead code — كود بَعد `return`/`throw`/`continue`، `if (true)` else فارِغ، `case` غَير قابِل لِلوُصول، function بِكامِلِها بِلا caller. الـ DO-178C §6.4.4.2(c) يَفرِضها صَراحَةً («Source code shall not contain dead code») لِكُلّ certification level. dead code = **bugs مَخفيَّة**: المُهَندِس يَفتَرِض «الكود مَوجود إذن مُهِمّ» فَيَبني logic جَديد عَلَيه، بَعد refactor الكود الحَيّ يَصير dead بِلا اكتِشاف.
>
> 2. **AV 187** يَمنَع statements بِلا أَثَر جانِبيّ — تَكشِف **typos قاتِلَة**: `x == y;` (مَقصود `x = y;` assignment) — السَطر يَبدو يَعمَل، الـ tests تَنجَح صُدفَةً، الـ bug يَظهَر في الـ field. هذا النَمَط شائِع في الـ EKF state updates، sensor reading، control output assignment.
>
> الـ Rule #44 **أَبسَط مِن Rule #42 وَ Rule #43** بِكَثير: لا allow-list YAML مَطلوب، لا 10 محظورات، لا 6 محظورات — فَقَط **2 شَرطان** + 2 compiler flags + `[[maybe_unused]]` attribute لِلاستِثناءات. لكِنّ الـ ROI عالي جِدّاً: يَكشِف bugs قائِمَة فَوراً + يَفتَح certification path سَريع + صِفر controversy.

#### القاعِدَة في سَطر واحِد

> **«في كود DAL ≥ B (`core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge}/` + `embedded/{drivers,runtime,rt,boards,bootloader,fc_stub}/` + `py_glue/bindings/`): ممنوع unreachable code (AV 186 — كود بَعد `return`/`throw`/`break`/`continue`، `if (constant_false)` branches، `case` بِقيمَة خارِج الـ enum، function بِلا caller)؛ ممنوع non-null statement بِلا أَثَر جانِبيّ (AV 187 — `x == y;` مَكان `x = y;`، `foo();` مَع `[[nodiscard]]` return بِلا استِخدام، `static_cast<T>(value);` بِلا assignment، expression بِلا تَأثير حقيقيّ). compiler flags `-Wunreachable-code -Wunreachable-code-aggressive -Wunused-result -Wunused-value -Wunused-expression -Wunused-function -Wunused-variable -Wunused-parameter` مَفروضَة كَ `-Werror` في كُلّ targets. الاستِثناءات تُعَلَّم بِـ `[[maybe_unused]]` C++17 attribute (لا YAML allow-list مَطلوب — الـ attribute نَفسه التَوثيق). الـ DO-178C §6.4.4.2(c) يَفرِض هذه القاعِدَة صَراحَةً لِكُلّ certification level (A/B/C).»**

#### الـ 2 شَرط الإلزاميَّة (الأَبسَط في الـ rule system)

| الحالَة | السُلوك | البَند |
|---|---|---|
| compiler flags في scope | `-Wunreachable-code -Wunreachable-code-aggressive -Wunused-result -Wunused-value -Wunused-expression -Wunused-function -Wunused-variable -Wunused-parameter` مَفروضَة كَ `-Werror` في كُلّ targets (host + ARM + WASM + Linux cross). + clang-tidy `bugprone-unused-return-value` + `misc-unused-using-decls` + `readability-redundant-control-flow` | AV 186 + AV 187 |
| استِخدام مُبَرَّر (rare) | `[[maybe_unused]]` C++17 attribute على الـ variable/parameter/function (لا YAML allow-list — الـ attribute في الكود نَفسه التَوثيق). الـ `(void)x;` C-style cast مَمنوع (يَكسِر #28) | AV 7 + C++17 idiom |

**ملاحَظَة**: مُقارَنَةً بِـ Rules #42 (4 شُروط + 10 محظورات + YAML registry) وَ #43 (4 شُروط + 6 محظورات + YAML registry)، Rule #44 الأَبسَط — **2 شُروط فَقَط** + `[[maybe_unused]]` لِلاستِثناءات.

#### الـ 4 أَنماط مَحظورَة (AV 186) + 4 مَسموحَة

```cpp
// ✗ AV 186 — dead code بَعد return
ResultType process(int x) {
    if (x < 0) {
        return ResultType::Invalid;
        log_error();                     // ← مُستَحيل تَعمَل — dead code
        cleanup_resources();             // ← dead أَيضاً
    }
    return ResultType::Ok;
}

// ✓ AV 186 — الكود الحَيّ قَبل الـ return
ResultType process(int x) {
    if (x < 0) {
        log_error();
        cleanup_resources();
        return ResultType::Invalid;
    }
    return ResultType::Ok;
}

// ✗ AV 186 — case بِقيمَة خارِج الـ enum
enum class Phase { Boost, Coast, Terminal };
switch (phase) {
    case Phase::Boost:    handle_boost();    break;
    case Phase::Coast:    handle_coast();    break;
    case Phase::Terminal: handle_terminal(); break;
    case Phase::Recovery: handle_recovery(); break;   // ← Recovery غَير مَوجود في enum!
}

// ✓ AV 186 — كُلّ case يُطابِق enum value فِعليّاً
switch (phase) {
    case Phase::Boost:    handle_boost();    break;
    case Phase::Coast:    handle_coast();    break;
    case Phase::Terminal: handle_terminal(); break;
    default: JIHAD_ASSERT(false); break;     // Rule #27 default clause
}

// ✗ AV 186 — function مُعَرَّفَة لَكِنّ لا أَحَد يَستَدعيها
namespace {
    double compute_legacy_metric(double x) {   // ← orphan (orphaned by refactor)
        return x * 1.5;
    }
}
// الـ -Wunused-function يَكشِفها

// ✓ AV 186 — اِحذِف الـ orphan أَو `[[maybe_unused]]` لَو حَتمياً مَطلوب
namespace {
    [[maybe_unused]] double compute_legacy_metric(double x);  // مُعَلَّم explicitly
}
// أَو الأَفضَل: اِحذِف الـ function كامِلَةً + commit message «remove orphan»
```

#### الـ 4 أَنماط مَحظورَة (AV 187) + 4 مَسموحَة

```cpp
// ✗ AV 187 — typo قاتِل (يَبدو يَعمَل، لَكِنّه دودَة)
void update_state(double new_x, double new_y) {
    state_.x == new_x;                   // ← فَحص مُساواة! النَتيجَة مَرميَّة
                                          //    المَقصود: state_.x = new_x; (assignment)
    state_.y = new_y;                    // هذا صَحيح
    // النَتيجَة: state_.x لا يَتَحَدَّث أَبَداً، الـ EKF يَفقُد updates صامِتاً
}

// ✓ AV 187 — assignment صَريح
void update_state(double new_x, double new_y) {
    state_.x = new_x;                    // assignment صَريح
    state_.y = new_y;
}

// ✗ AV 187 — function call بِنَتيجَة [[nodiscard]] مَرميَّة
[[nodiscard]] auto compute() -> Result;
void use_it() {
    compute();                           // ← الـ Result مَرميَّة بِالكامِل (Rule #28 + AV 187)
}

// ✓ AV 187 — أَخذ النَتيجَة أَو `(void)` صَريح مَع تَعليق
void use_it() {
    auto result = compute();
    if (!result) handle_failure();
}
// لَو فِعلاً التَجاهُل مَقصود (rare):
void use_it() {
    (void)compute();  // intentionally discarded — close() cannot recover
}

// ✗ AV 187 — comparison نَتيجَتها مَرميَّة
void check_invariant() {
    state_.value == kExpected;           // ← فَحص لَكِنّ النَتيجَة مَرميَّة
                                          //    المَقصود: assert(state_.value == kExpected);
}

// ✓ AV 187 — assertion صَريحَة
void check_invariant() {
    JIHAD_ASSERT(state_.value == kExpected);   // Rule #12 inline assertion
}

// ✗ AV 187 — static_cast بِلا assignment
void process(double x) {
    static_cast<int>(x);                 // ← الـ cast بِلا أَيّ تَأثير
                                          //    المَقصود: int i = static_cast<int>(x);
    log_value(x);
}

// ✓ AV 187 — استِخدام النَتيجَة فِعلياً
void process(double x) {
    const int i = static_cast<int>(x);
    log_value(i);
}
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `if (false) { ... }` (دائماً مَيِّت) | حَذف الـ branch أَو comment يَشرَح لِماذا debug-only | Dead code يُضَلِّل القارِئ + يَزيد maintenance |
| Code بَعد `return`/`throw`/`continue` | حَذف أَو إعادَة تَرتيب لِيَكون قَبل الـ return | unreachable = الـ compiler يَنبَّه + DO-178C يَرفُض |
| `case` بِقيمَة لا تَنتَمي لِلـ enum | تَطابُق switch مَع enum values فَقَط + `default: JIHAD_ASSERT(false);` | dead case = enum drift غَير مُلتَقَط |
| Function مُعَرَّفَة لَكِنّ بِلا caller | حَذفها (preferred) أَو `[[maybe_unused]]` مَع تَبرير | orphan = refactor residue، يَكسِر Rule #10 (consumer reach) ضِمنياً |
| Variable مُعَرَّف لَكِنّ بِلا قِراءَة | حَذفه أَو `[[maybe_unused]]` لَو debug-only | unused local = forget assignment أَو dead logic |
| Parameter مُعَرَّف لَكِنّ بِلا استِخدام | `[[maybe_unused]] T param` (لَو ضَروريّ لِلـ interface) | unused param = interface drift potential |
| `x == y;` (comparison مَرميَّة) | `JIHAD_ASSERT(x == y);` أَو `x = y;` | typo شبه مُؤَكَّد: assignment vs comparison |
| `foo();` مَع `[[nodiscard]]` return | `auto r = foo(); use(r);` أَو `(void)foo();` صَريح | Rule #28 يَطلُب فَحص result، #44 يُكَمِّل بِكَشف silent discard |
| `static_cast<T>(x);` بِلا استِخدام | `auto y = static_cast<T>(x); use(y);` | cast بِلا تَأثير = الـ semantic مَفقود |
| `if (x);` (semicolon زائِد) | حَذف الـ `;` أَو إضافَة `{}` صَريحَة | empty statement بَعد `if` — typo شائِع جِدّاً |

#### Pattern Reference

- **Pattern الصَحيح لِلـ `[[maybe_unused]]`**:
  ```cpp
  // core_cpp/src/sim/closed_loop_runner.cpp (مِثال نَموذَجيّ)
  void on_telemetry_tick([[maybe_unused]] int channel_id) {
      #ifdef JIHAD_TELEMETRY_VERBOSE
          log_channel(channel_id);
      #endif
      // في الـ production build، channel_id ما يُستَخدَم — الـ attribute يُوَثِّق الـ intent
  }
  ```
- **Pattern الصَحيح لِـ `JIHAD_ASSERT`**: `core_cpp/include/jihad/common/assert.hpp::JIHAD_ASSERT` — يَستَبدِل `x == y;` typos بِـ explicit runtime check (Rule #12 Holzmann Rule 5)
- **Pattern الصَحيح لِـ `[[nodiscard]]`**: Rule #28 + Holzmann Rule 7 — كُلّ function تُرجِع error/result تَحمِل `[[nodiscard]]`، Rule #44 يَكشِف الـ silent discard

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge,rt}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/bootloader/`، `embedded/fc_stub/`، `embedded/protocols/`
- `py_glue/bindings/jihad_py_module.cpp` (pybind C++ side)
- `core_cpp/include/jihad/**/*.hpp` (header library — orphan template instantiations يَكشِفها GCC)

لا تَنطَبِق على:
- **`apps/`** (DAL C/D) — CLI tools مَع orphan helpers لِلـ debug
- **`tools/*.py`** — Python (لا direct equivalent، الـ pylint W0612 `unused-variable` بَديل اختياريّ)
- **`tests/`** — debugging output + intentionally unused fixtures مَسموحَة
- **Vendor `_deps/`** — Eigen + nlohmann json + googletest + FreeRTOS + pybind11
- **Generated code** — `*_generated.{py,hpp,ts,cpp}` (codegen template يَتبَع الـ rule في الـ output)
- **`web/src/`** — TypeScript (الـ TS compiler عِندَه `noUnusedLocals` + `noUnusedParameters` مُنفَصِلَيْن)

#### Enforcement (مُجَدوَل J-R7.45.1 .. J-R7.45.3)

- **J-R7.45.0** (~1h): **audit أَوَّليّ** — تَفعيل `-Wunreachable-code -Wunused-*` على الـ host build الحاليّ + جَمع كُلّ warnings الناتِجَة + تَصنيفها (real bug vs cleanup vs needs `[[maybe_unused]]`). يُحَدِّد حَجم الـ debt الفِعليّ
- **J-R7.45.1** (~2h): تَفعيل compiler flags كَ `-Werror` في `core_cpp/CMakeLists.txt` + `embedded/CMakeLists.txt` + `embedded/cmake/arm-none-eabi.cmake` + sweep الـ violations الحَقيقيَّة (إصلاح أَو `[[maybe_unused]]`)
- **J-R7.45.2** (~1h): `tools/check_no_dead_code.py`:
  1. clang-tidy `bugprone-unused-return-value` + `misc-unused-using-decls` + `readability-redundant-control-flow` integration
  2. AST grep لِلأَنماط الَّتي لا تَلتَقِطها clang-tidy: `x == y;` standalone statement (comparison بِلا استِخدام)، `static_cast<T>(x);` بِلا assignment، `if (false)`/`if (0)` constants
  3. لِكُلّ hit: تَحَقَّق مِن وجود `[[maybe_unused]]` attribute — لَو غَير مَوجود → blocker
- **J-R7.45.3** (~0.5h): wire الـ gate في `.github/workflows/test.yml` كَ blocking + توثيق في `docs/system/CI_GATES.md`

**ملاحَظَة**: الـ enforcement أَسرَع بِكَثير مِن Rule #42 (6h) أَو #43 (8-9h) — **~4.5h إجماليّ**. لا YAML registry، لا allow-list معقد، فَقَط compiler flags + clang-tidy integration.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #44 |
|---|---|
| **#27** Defensive Branching | #27 يَحرُس switch default + if/else if + FP equality؛ #44 يُكَمِّل بِفَحص dead branches (`if (false)`) + dead cases (case خارِج enum) |
| **#28** Type Safety | #28 يَفرِض `[[nodiscard]]` على return values (Holzmann Rule 7)؛ #44 يَكشِف الـ silent discard (`foo();` بَدَل `auto r = foo();`) |
| **#10** Consumer Reach | #10 يَحرُس على مُستَوى algorithm/module (orphan algorithm بِلا consumer)؛ #44 يَحرُس على مُستَوى function/variable (orphan function بِلا caller) |
| **#15** Root Cause | #44 يَمنَع dead code يُضَلِّل root-cause analysis (الـ debugger يَتَتَبَّع dead branch بِالخَطَأ) |
| **#22** Maintainability | #44 يُكَمِّل #22 (TODO debt) بِكَشف refactor residue (dead functions after rename) |
| **#12** Adversarial | #44 يَكشِف الـ `assert(x == y);` المَكتوبَة كَ `x == y;` (typo يُلغي الـ adversarial check) |
| **DO-178C §6.4.4.2(c)** | "Source code shall not contain dead code" — Rule #44 يَفرِضها machine-checked بَدَل manual code review |

#### F39 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F39 | Unreachable/useless code (dead code بَعد `return`/`throw`/`continue` يُضَلِّل القارِئ + يَمنَع DO-178C certification؛ `if (false) { ... }` بَعد debugging مَتروك في الـ codebase؛ `case` بِقيمَة خارِج enum — enum drift غَير مُلتَقَط، الـ compiler يَنبَّه لَكِنّ بِدون `-Werror` يُتَجاهَل؛ function مُعَرَّفَة لَكِنّ بِلا caller (orphan after refactor) — يَكسِر Rule #10 ضِمنياً؛ variable/parameter مُعَرَّف لَكِنّ بِلا قِراءَة — refactor residue؛ **typo قاتِل** `x == y;` (comparison مَرميَّة) بَدَل `x = y;` (assignment) — السَطر يَبدو يَعمَل، الـ tests تَنجَح صُدفَةً، الـ bug يَظهَر في الـ field لِأنّ الـ state ما يَتَحَدَّث؛ `foo();` مَع `[[nodiscard]]` return بِلا استِخدام — silent discard يَكسِر Holzmann Rule 7 (Rule #28)؛ `static_cast<T>(x);` بِلا assignment — الـ semantic مَفقود؛ `if (x);` (semicolon زائِد) — empty statement بَعد if؛ كُلّ هذه الأَنماط يَكشِفها الـ compiler بِـ `-Wunreachable-code -Wunused-value -Wunused-result` لَكِنّ بِدون `-Werror` تُهمَل، وَ بِدون gate صَريح تَتَراكَم؛ الـ DO-178C §6.4.4.2(c) يَفرِض «Source code shall not contain dead code» صَراحَةً لِكُلّ certification level؛ Rule #15 root-cause analysis تَفشَل لِأنّ الـ debugger يَتَتَبَّع dead branches؛ Rule #10 consumer reach gap لِأنّ orphan functions = orphan modules) | Rule #44 compiler flags كَ `-Werror` (`-Wunreachable-code -Wunreachable-code-aggressive -Wunused-result -Wunused-value -Wunused-expression -Wunused-function -Wunused-variable -Wunused-parameter`) في كُلّ targets + `tools/check_no_dead_code.py` (clang-tidy `bugprone-unused-return-value` + `misc-unused-using-decls` + `readability-redundant-control-flow` + AST grep لِلـ standalone `x == y;` comparisons + `static_cast<T>(x);` بِلا assignment + `if (false)`/`if (0)` constants) + `[[maybe_unused]]` C++17 attribute لِلاستِثناءات (لا YAML allow-list مَطلوب — الـ attribute نَفسه التَوثيق) + cross-reference Rule #28 (`[[nodiscard]]` + Holzmann Rule 7) + cross-reference Rule #10 (orphan function = consumer reach gap) + cross-reference Rule #12 (`x == y;` typo = lost assertion) + DO-178C §6.4.4.2(c) compliance machine-checked |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-44` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
