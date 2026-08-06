> Rule #43 — Integer Operator Safety (JSF-AV §4.21 AV 162-167)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #43 — Integer Operator Safety (JSF-AV §4.21 AV 162-167)

> أُسِّسَت **2026-06-02** بَعد مُراجَعَة JSF-AV §4.21 Operators (AV Rule 162-168، https://www.stroustrup.com/JSF-AV-rules.pdf). النِظام أَخَذَ مِن JSF-AV قَواعِد §4.13.4/4.16/4.22/4.23/4.24/4.26/4.27/4.28/4.5.1 (Rules #26، #27، #28، #30، #39، #40، #42)، لَكِنّ **§4.21 — سَلامَة عَمَليّات الأَرقام الصَحيحَة (signed/unsigned mixing، shift bounds، unary minus على unsigned، integer division behavior) — بَقِيَ غَير مُؤَسَّس كَقاعِدَة مُستَقِلَّة**.
>
> المَفهوم **غَير مُغَطّى تَقريباً**: Rule #28 يَحرُس على مُستَوى الـ cast الصَريح (`(T)x` → `static_cast<T>(x)`) + narrowing conversions الصَريحَة، لَكِنّ **لا rule تَحرُس على مُستَوى الـ operator نَفسه**. الـ `if (signed_var < unsigned_var)` لا يَحوي أيّ cast صَريح، لَكِنّه يُسَبِّب implicit conversion كارثيَّة: `-1` يَتَحَوَّل إلى `4,294,967,295` بِصَمت تامّ. نَفس الـ pattern في `<<`/`>>`/`-`/`/`.
>
> الـ JSF-AV خَصَّصَت **6 قَواعِد كامِلَة** لِهذا (AV 162 + 163 + 164 + 164.1 + 165 + 167) — نَفس الكَثافَة الَّتي خَصَّصَتها لِـ §4.16 Initialization (Rule #39) و §4.27 Fault Handling. هذا دَليل أنّ Lockheed Martin يَراها مَخاطِر **بِنَفس وَزن** uninitialized variables و exception handling.
>
> **القيمَة الجَوهَريَّة لِـ JIHAD**: هذه القاعِدَة تَحرُس **R2 4-axis parity** بِشَكل مُباشِر. كُلّ بَند مِن الـ 6 يُنتِج نَتيجَة مُختَلِفَة بَين compilers (GCC vs Clang vs Emscripten vs arm-none-eabi) → الـ host x86 يُعطي A، الـ ARM Cortex-M7 يُعطي B، الـ WASM يُعطي C → الـ parity tests تَفشَل بِـ `ULP > 4` بِلا تَفسير، وَ المُهَندِس يَقضي يَومَيْن يَبحَث عَن "numerical drift" بَينَما السَبَب الحَقيقيّ سَطر بَسيط فيه `if (signed < unsigned)` أَو `x >> shift` ما حَدّ شَكّ فيه.

#### القاعِدَة في سَطر واحِد

> **«في كود DAL ≥ B (`core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge}/` + `embedded/{drivers,runtime,rt,boards,bootloader,fc_stub}/` + `py_glue/bindings/`): مَمنوع خَلط signed مَع unsigned في أَيّ عَمَليّة حِسابيَّة أَو مُقارَنَة (AV 162)؛ مَمنوع `unsigned` arithmetic يُنتِج قيمَة سالِبَة مَنطِقياً مِثل `unsigned - unsigned` حَيث `a < b` (AV 163)؛ مَمنوع shift بِقيمَة خارِج `[0, bit_width-1]` على integer (AV 164)؛ مَمنوع right-shift على signed سالِب (AV 164.1)؛ مَمنوع unary minus `-` على unsigned expression (AV 165)؛ مَمنوع `sizeof` على expression بِأَثَر جانِبيّ (AV 166 — مُدمَجَة في #40 لَكِنّ تُذكَر صَراحَةً هُنا)؛ مَمنوع integer division مَع negative operand بِلا توثيق صَريح لِلسُلوك المُتَوَقَّع (AV 167). كُلّ تَحويل بَين signed وَ unsigned يَجِب أن يَكون `static_cast<T>(x)` صَريحاً (يُكَمِّل #28). كُلّ shift يَجِب أن يَكون على unsigned فَقَط مَع bounds check. compiler flags `-Wsign-compare -Wsign-conversion -Wshift-count-overflow -Wshift-count-negative -Wshift-overflow -Wshift-negative-value -Wconversion` مَفروضَة في كُلّ targets (host + ARM + WASM). الاستِثناءات تُسَجَّل في `docs/system/INTEGER_OPS_ALLOW_LIST.yaml` مَع `file:` + `pattern:` + `justification:` + `dal:` + `permanent: true` أَو `remove_by_session: J-RX.Y.Z`. السَبَب الجَذريّ: هذه الـ 6 مَحظورات تُعطي نَتائِج مُختَلِفَة بَين GCC/Clang/Emscripten/arm-none-eabi → تَكسِر R2 4-axis parity صامِتاً.»**

#### الـ 6 المَحظورات الإلزاميَّة (AV 162-167)

| # | المَحظور | AV | السَبَب الجَذريّ | البَديل في JIHAD |
|---|---|---|---|---|
| 1 | خَلط signed مَع unsigned في مُقارَنَة أَو حِسابَة | 162 | `(signed)-1 < (unsigned)100` → الـ -1 يَتَحَوَّل ضِمنياً إلى `UINT_MAX = 4,294,967,295` → الـ if = `false` (المَنطِق المَقصود: `true`). الـ if-gate يَنفَتِح/يَنغَلِق خَطَأً صامِتاً → الـ EKF يَقبَل/يَرفُض measurements بِشَكل عَكسيّ | `static_cast` صَريح لِكِلا الجانِبَيْن لِنَفس النَوع (signed) قَبل المُقارَنَة، أَو استِخدام `std::cmp_less/cmp_greater` (C++20) الَّتي تَتَجاهَل sign |
| 2 | `unsigned` arithmetic يُنتِج قيمَة سالِبَة مَنطِقياً | 163 | `unsigned a=5, b=10; auto diff = a-b;` → diff = `4,294,967,291` (wraparound) → `if (diff > 0)` دائماً `true` رَغم أنّ الـ subtraction "فَشَلَت" | استِخدام signed (`int32_t`/`int64_t`) لِأَيّ حِسابَة قَد تُنتِج قيمَة سالِبَة. الـ `unsigned` مَحفوظَة لِـ indices/sizes فَقَط (لا arithmetic) |
| 3 | shift بِقيمَة ≥ `bit_width` أَو < 0 | 164 | `int32_t x; x << 32;` → **Undefined Behavior** ([10] 5.8(1)). كُلّ compiler يُنتِج نَتيجَة مُختَلِفَة: GCC يُعطي 0، Clang يُعطي قيمَة عَشوائيَّة، arm-none-eabi يَستَخدِم 5 bits فَقَط مِن الـ shift count → R2 parity catastrophic | `if (shift >= 0 && shift < kBitWidth) y = x << shift;` صَريح + `kBitWidth = sizeof(T)*8` |
| 4 | right-shift على signed سالِب | 164.1 | `int x = -100; x >> 3;` → **Implementation-Defined**: قَد يَكون arithmetic shift (-13) أَو logical shift (536,870,899). نَفس الـ source code → 4 نَتائِج مُختَلِفَة عَبر المنصَّات | استِخدام `x / 8` (قِسمَة عاديَّة، مَضمونَة truncation toward zero في C++11+)، أَو cast لِـ unsigned أَوَّلاً لَو الـ bit-level shift مَقصود |
| 5 | unary minus `-` على unsigned | 165 | `unsigned x = 5; auto y = -x;` → y = `4,294,967,291` (= `2^32 - 5`)، وَلَيس `-5`. الـ "negation" على unsigned = wraparound | `int32_t y = -static_cast<int32_t>(x);` صَريح، مَع overflow check لَو الـ x كَبير جِدّاً |
| 6 | integer division/modulo على negative operand | 167 | قَبل C++11: `(-7)/2` قَد يَكون `-3` أَو `-4`، `(-7)%2` قَد يَكون `+1` أَو `-1` (implementation-defined). C++11+ مَضمونَة truncation toward zero، لَكِنّ ARM cross-compile قَد يَفقِد الـ guarantee في `-O3` aggressive optimization | استِخدام `std::div(a, b)` (مَضمونَة semantics) مَع توثيق صَريح في comment لِلسُلوك المُتَوَقَّع |

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك | البَند |
|---|---|---|
| C++ في scope (اِنظُر §Scope) | compiler flags `-Wsign-compare -Wsign-conversion -Wshift-count-overflow -Wshift-count-negative -Wshift-overflow -Wshift-negative-value -Wconversion` مَفروضَة كَ `-Werror` (لَيس فَقَط warning) في كُلّ target | AV 162-167 |
| تَحويل بَين signed وَ unsigned | `static_cast<T>(x)` صَريح في كُلّ مَوضِع — لا implicit conversion، لا C-style cast (#28 cross-reference). C++20 `std::cmp_less/greater/equal` مُفَضَّلَة لِلمُقارَنَة | AV 162 |
| Shift operator (`<<` / `>>`) | (أ) الـ operand الأَيسَر `unsigned` فَقَط (لا signed)؛ (ب) الـ operand الأَيمَن في `[0, sizeof(T)*8 - 1]` (مَضمون بِـ `constexpr` أَو runtime check + `JIHAD_ASSERT`) | AV 164 + 164.1 |
| استِخدام مُبَرَّر (legitimate POSIX/embedded/protocol patterns) | entry في `docs/system/INTEGER_OPS_ALLOW_LIST.yaml` مَع: `file:` path، `pattern:` (e.g. `static_cast<size_t>(int_val)`، `int_val >> shift_const`)، `justification:` (1-3 جُمَل)، `dal:`، `permanent: true` أَو `remove_by_session: J-RX.Y.Z` | AV 7 (exception with documentation) |

#### الـ 4 أَنماط مَحظورَة + مَسموحَة

```cpp
// ✗ النَمَط 1: signed/unsigned mixing in comparison (AV 162)
int32_t innovation_count = -1;          // sentinel = "first tick, no data"
uint32_t reject_threshold = 5;
if (innovation_count < reject_threshold) {   // ← -1 → UINT_MAX → 4 billion < 5 = false!
    accept_measurement();                      //    intended: -1 < 5 = true → accept
}                                              //    actual: never accepts first tick!

// ✓ النَمَط 1: explicit cast OR std::cmp_less (C++20)
if (std::cmp_less(innovation_count, reject_threshold)) {  // sign-safe comparison
    accept_measurement();
}
// OR pre-C++20:
if (innovation_count < static_cast<int32_t>(reject_threshold)) {
    accept_measurement();
}

// ✗ النَمَط 2: unsigned subtraction wraparound (AV 163)
uint32_t a = 5, b = 10;
uint32_t diff = a - b;                  // ← diff = 4,294,967,291 (wraparound)
if (diff > 0) handle_positive_delta(); // ← always true, even though a < b!

// ✓ النَمَط 2: signed for arithmetic that may be negative
int32_t a = 5, b = 10;
int32_t diff = a - b;                   // diff = -5 correct
if (diff > 0) handle_positive_delta(); // false, correct

// ✗ النَمَط 3: unbounded shift (AV 164)
int32_t value = 0xFF;
int32_t shift = some_runtime_value;    // ← could be 32, 64, -1
int32_t result = value << shift;       // ← UB! GCC: 0, ARM: uses low 5 bits, WASM: different

// ✓ النَمَط 3: bounded shift on unsigned
uint32_t value = 0xFFu;
constexpr int kMaxShift = sizeof(uint32_t) * 8 - 1;  // 31
JIHAD_ASSERT(shift >= 0 && shift <= kMaxShift);
uint32_t result = value << shift;       // well-defined

// ✗ النَمَط 4: unary minus on unsigned (AV 165)
uint32_t timeout_ms = 100;
uint32_t neg_timeout = -timeout_ms;     // ← 4,294,967,196 (wraparound), NOT -100

// ✓ النَمَط 4: cast to signed first
int32_t neg_timeout = -static_cast<int32_t>(timeout_ms);  // -100 correct
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `for (int i = 0; i < vec.size(); ++i)` | `for (std::size_t i = 0; i < vec.size(); ++i)` أَو `for (auto& item : vec)` | `int` vs `size_t` = sign-compare warning، الـ vector الكَبير قَد يُنتِج index > INT_MAX |
| `if (signed_var < unsigned_constant)` | `static_cast<T>` كِلا الجانِبَيْن لِنَفس النَوع، أَو `std::cmp_less` (C++20) | implicit conversion يُحَوِّل sign |
| `unsigned int diff = a_unsigned - b_unsigned;` | `int diff = static_cast<int>(a_unsigned) - static_cast<int>(b_unsigned);` | الـ wraparound يُخفي الـ negative semantically |
| `x << some_int_var;` بِلا bounds check | `JIHAD_ASSERT(shift < sizeof(T)*8); x << shift;` + الـ `T` يَكون `unsigned` | UB لَو `shift >= bit_width` |
| `signed_int >> n;` (right-shift على signed) | `static_cast<unsigned>(signed_int) >> n;` لَو الـ bit-level shift مَقصود، أَو `signed_int / (1<<n);` لَو الـ division مَقصودَة | implementation-defined behavior على signed shift |
| `-unsigned_var` | `-static_cast<int>(unsigned_var)` مَع overflow check | wraparound silent |
| `negative_int / positive_int` بِلا comment | `std::div(numerator, denominator)` مَع توثيق expected truncation | implementation-defined قَبل C++11، compiler-dependent بَعدها |
| C-style cast `(unsigned)x` على signed | `static_cast<unsigned>(x)` + Rule #28 cross-reference | C-style cast يُخفي الـ sign conversion |

#### Pattern Reference (لِلتَقليد + الـ allow-list الحاليَّة)

**`INTEGER_OPS_ALLOW_LIST.yaml` المُقتَرَحَة (founding entries — بَعد audit أَوَّليّ)**:

```yaml
# docs/system/INTEGER_OPS_ALLOW_LIST.yaml
# Each entry MUST justify (a) why signed/unsigned mix or shift pattern is needed,
# (b) why no alternative works, (c) bounded behavior assurance.

allow_list:
  # Vector/array index — std::size_t is unsigned, comparing with loop counter is idiomatic
  - pattern: "for (std::size_t i = 0; i < container.size(); ++i)"
    scope: all_targets
    dal: A-D
    justification: |
      Standard library containers use std::size_t (unsigned) for size(). Loop
      counters of matching type avoid the warning entirely. This is the C++
      Core Guidelines recommended pattern (ES.107).
    permanent: true

  # Eigen index types — Eigen::Index is signed (intentional design)
  - pattern: "Eigen matrix/vector index access via .rows()/.cols()"
    scope: core_cpp/src/{nav,gnc,dynamics,estimator}/
    dal: B
    justification: |
      Eigen uses ptrdiff_t (signed) for indices to allow negative offsets in
      block expressions. No implicit conversion happens. Documented in Eigen
      manual: https://eigen.tuxfamily.org/dox/group__TutorialMatrixClass.html
    permanent: true

  # Bit-level shifts on unsigned for protocol serialization
  - pattern: "static_cast<uint16_t>((value & MASK) >> SHIFT)"
    scope: embedded/protocols/
    dal: B
    justification: |
      Wire format serialization (bridge_v1.hpp, sensor packets). All shifts on
      unsigned operands with compile-time constant shift counts. Verified by
      `static_assert(SHIFT < sizeof(value)*8)`.
    permanent: true
```

**Anchors (بَعد audit الـ codebase)**:
- المُكتَشَف في J-R7.44.0 (الـ audit الأَوَّليّ — مُجَدوَل): grep أَنماط `signed < unsigned` + `unsigned - unsigned` + `<< runtime_var` + `>> negative` في `core_cpp/src/` لِسَنوّيرها في الـ allow-list أَو إصلاحها
- Pattern reference لِلـ correct usage: `core_cpp/src/sim/closed_loop_runner.cpp` (integer loop counter + `dt` multiplication — يَتَجَنَّب FP loop counter مِن Rule #27)
- Pattern reference لِلـ wire serialization: `embedded/protocols/bridge_v1.hpp` (يَستَخدِم `static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__)` + explicit byte-by-byte بِدون shift على signed — Rule #21)

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge}/` flight_essential + flight_optional (DAL ≥ B)
- `core_cpp/src/rt/` (heap_guard، posix_scheduler — مَع allow-list لِلـ POSIX errno comparisons)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/bootloader/`، `embedded/fc_stub/`
- `embedded/protocols/` (wire serialization — يَستَخدِم unsigned shift فَقَط)
- `py_glue/bindings/jihad_py_module.cpp` (pybind C++ side — `py::cast` بَين Python int (signed) وَ C++ types يَجِب أن يَكون صَريحاً)

لا تَنطَبِق على:
- **`apps/`** (DAL C/D) — CLI tools يَستَخدِمون `atoi` (Rule #42 allow-list) + الـ result مُقارَنَة مَع counters
- **`tools/*.py`** — Python (لا signed/unsigned distinction في Python)
- **`tests/`** — debugging patterns مَسموحَة (الـ tests نَفسها تَختَبِر edge cases مَقصودَة)
- **Vendor `_deps/`** — Eigen، nlohmann json، googletest، FreeRTOS، pybind11 (خارِج JIHAD code، Eigen يَستَخدِم signed Index بِالتَصميم)
- **Generated code** — `*_generated.{py,hpp,ts,cpp}` (codegen template يَتبَع الـ rule في الـ output)
- **`web/src/`** — TypeScript/Vue (DAL D، الـ `number` type واحِد فَقَط — لا signed/unsigned distinction)

#### Enforcement (مُجَدوَل J-R7.44.1 .. J-R7.44.4)

- **J-R7.44.0** (~2h): **audit أَوَّليّ** — تَفعيل `-Wsign-compare -Wsign-conversion -Wshift-*` على الـ host build الحاليّ + جَمع كُلّ warnings الناتِجَة + تَصنيفها (false-positive vs real bug vs needs allow-list). يُحَدِّد حَجم الـ debt الفِعليّ (سيناريو A: نَظيف، أَو سيناريو B: 30+ warnings)
- **J-R7.44.1** (~2h): إنشاء `docs/system/INTEGER_OPS_ALLOW_LIST.yaml` بِالـ founding entries (Eigen Index، std::size_t loop counters، protocol shifts) + schema validation script
- **J-R7.44.2** (~2-3h): تَفعيل compiler flags كَ `-Werror` في `core_cpp/CMakeLists.txt` + `embedded/CMakeLists.txt` + `embedded/cmake/arm-none-eabi.cmake` + sweep الـ violations الحَقيقيَّة (إصلاح أَو allow-list entry)
- **J-R7.44.3** (~2h): `tools/check_integer_operators.py`:
  1. **clang-tidy integration** — `bugprone-signed-char-misuse`، `bugprone-implicit-widening-of-multiplication`، `bugprone-narrowing-conversions`، `bugprone-misplaced-widening-cast`، `bugprone-too-small-loop-variable`
  2. **AST grep** لِلأَنماط الَّتي لا تَلتَقِطها clang-tidy: `static_cast<unsigned>` على negative literal، `0 - unsigned_var`، `-unsigned_expr`
  3. لِكُلّ hit: تَحَقَّق مِن `INTEGER_OPS_ALLOW_LIST.yaml` entry — لَو غَير مَوجود → blocker
  4. Allow-list entries مَع `remove_by_session` المُنتَهيَة → blocker (Rule #11 cross-reference)
- **J-R7.44.4** (~1h): wire الـ gate في `.github/workflows/test.yml` كَ blocking + توثيق في `docs/system/CI_GATES.md`

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #43 |
|---|---|
| **#28** Type Safety | #28 يَحرُس على مُستَوى الـ cast الصَريح (`(T)x` → `static_cast`)، #43 يَحرُس على مُستَوى الـ operator نَفسه (`<`, `<<`, `-`, `/`) الَّذي يُسَبِّب implicit conversion بِدون أيّ cast صَريح. الاثنان مَعاً = كُلّ تَحويل integer صَريح |
| **R2** 4-axis parity | #43 يَسُدّ السَبَب الجَذريّ #1 لِفَشَل الـ parity tests — كُلّ بَند مِن الـ 6 يُنتِج نَتائِج مُختَلِفَة بَين GCC/Clang/Emscripten/arm-none-eabi |
| **#20** Determinism | #43 يَتَكامَل: الـ implementation-defined behavior على signed shift يَكسِر determinism عَبر المنصَّات حَتّى لَو الـ inputs مُتَطابِقَة |
| **#21** Portability | #43 يُكَمِّل #21 (raw `int`/`long` ممنوع، `std::int*_t` صَريح) بِفَرض sign-explicit operations على الـ fixed-width types أَيضاً |
| **#27** Defensive Branching | #43 يَتَكامَل مَع #27 شَرط #5 (لا FP loop counter): الـ integer loop counter يَجِب أن يَكون نَفس النَوع كَ `size()` لِتَجَنُّب sign-compare warning |
| **#7** Mock Debt | #43 يُضيف kind جَديد `integer_ops_waiver` لِلـ allow-list entries المُؤَقَّتَة (بَدَل `permanent: true`) |
| **#40** Expression Order | overlap في AV 166 (`sizeof` على expression بِأَثَر جانِبيّ) — مُدمَجَة في #40 لَكِنّ تُذكَر هُنا لِلاكتِمال |

#### F38 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F38 | Integer operator silent UB (تَحويل ضِمنيّ بَين signed/unsigned يَقلِب الـ semantics — `-1 < 100u` يَفشَل لِأنّ `-1 → 4 billion`، `unsigned - unsigned` يُنتِج wraparound بَدَل سالِب، shift خارِج bit-width = UB يَختَلِف بَين compilers، right-shift على signed سالِب = implementation-defined، unary minus على unsigned = wraparound، integer division على negative = compiler-dependent — كُلّ بَند مِن الـ 6 يُنتِج نَتائِج مُختَلِفَة بَين GCC (host) وَ Clang (alternate) وَ Emscripten (WASM) وَ arm-none-eabi (Cortex-M7) → R2 4-axis parity يَفشَل صامِتاً بِـ `ULP > 4` بِلا تَفسير، الـ failure يَظهَر كَأنَّه "numerical drift" في الـ EKF math لَكِنّ السَبَب الحَقيقيّ سَطر بَسيط فيه implicit sign conversion، المُهَندِس يَقضي يَومَيْن في debug، Rule #28 لا يَكشِفه لِأنّ لا cast صَريح، Rule #20 لا يَكشِفه لِأنّ نَفس الـ inputs تُعطي نَفس outputs على نَفس المنصَّة) | Rule #43 compiler flags كَ `-Werror` (`-Wsign-compare -Wsign-conversion -Wshift-count-overflow -Wshift-count-negative -Wshift-overflow -Wshift-negative-value -Wconversion`) في كُلّ targets + `tools/check_integer_operators.py` (clang-tidy `bugprone-signed-char-misuse` + `bugprone-narrowing-conversions` + `bugprone-too-small-loop-variable` + AST grep لِلـ `-unsigned`/`0 - unsigned`/`static_cast<unsigned>(negative)`) + `docs/system/INTEGER_OPS_ALLOW_LIST.yaml` (justified exceptions مَع `pattern:` + `justification:` + DAL + `remove_by_session`) + Pattern References (`std::cmp_less/greater/equal` C++20 لِـ sign-safe comparison، `std::div` لِـ documented integer division semantics، unsigned-only shifts مَع `static_assert` على shift count) + cross-reference Rule #28 (cast level) + R2 4-axis parity gate (يَكشِف الـ violation lateral لَكِنّ #43 يَسُدّه upstream) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-43` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
