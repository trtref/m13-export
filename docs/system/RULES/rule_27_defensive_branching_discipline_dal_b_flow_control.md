> Rule #27 — Defensive Branching Discipline (DAL ≥ B Flow Control)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #27 — Defensive Branching Discipline (DAL ≥ B Flow Control)

> أُسِّسَت **2026-05-22** بَعد فَحص JSF-AV §4.24 (Flow Control Structures) + §4.25 (Expressions). الـ JSF-AV يُعطي 8 قَواعِد لِلـ control flow (AV 189-201) — جَميعها about defensive coding: «لا تَدَع حالَة بِدون مُعالَجَة، لا تَدَع fall-through ضِمنيّ، لا تَختَبِر FP بِـ `==`». JIHAD لا rule يَكشِف هذا.

#### القاعِدَة في سَطر واحِد

> **«كُلّ control flow في DAL ≥ B يَجِب أن يَكون صَريحاً + مُغَطّياً لِكُلّ الحالات: (1) كُلّ `switch` يَحوي `default:` (حَتّى لَو `assert(false)`)، (2) كُلّ `if/else if` cascade يَنتَهي بِـ `else` (أَو comment يَشرَح لِماذا لا)، (3) كُلّ `case` يَنتَهي بِـ `break`/`return`/`[[fallthrough]]` صَريح، (4) لا `goto`/`continue`، (5) لا floating-point loop counter، (6) لا `==`/`!=` على `float`/`double` (اِستَخدِم `std::abs(a-b) < eps`).»**

#### الـ 6 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| `switch` بِلا `default` | **مَمنوع** في DAL ≥ B. كُلّ `switch` على enum يَحوي `default: assert(false); break;` (أَو حَدَث `unreachable_panic()`). كُلّ `switch` على integer يَحوي `default: handle_unknown_();` صَريح. الـ compiler flag `-Wswitch-enum` مَفروض |
| `if/else if` cascade بِلا `else` نِهائيّ | **مَمنوع** في DAL ≥ B. كُلّ `if/else if` يَنتَهي بِـ `else { ... }` أَو comment `// no else: precondition X guaranteed by caller` |
| `case` بِلا `break` صَريح | **مَمنوع** fall-through ضِمنيّ. اِستَخدِم `[[fallthrough]];` (C++17) صَراحَةً لَو fall-through مَقصود. compiler flag `-Wimplicit-fallthrough` مَفروض |
| `goto`/`continue` | **مَمنوع** كامِلاً. الاستِثناء الوَحيد: `goto cleanup;` في error path C-style (لا يَنطَبِق على C++ JIHAD لِأنّ RAII يُغني). `break` مَسموح في single-level loop فَقَط (لَيس nested) |
| Floating-point loop counter | **مَمنوع**. اِستَخدِم integer counter + multiply: `for (int i = 0; i < N; ++i) { double t = i * dt; }` بَدَل `for (double t = 0; t < T; t += dt)` (الـ FP loop counter يَتَراكَم rounding error → عَدَد iterations مُختَلِف عَبر منصَّات) |
| FP equality | **مَمنوع** `a == b` أَو `a != b` على `float`/`double`. اِستَخدِم `std::abs(a-b) < kEps` مَع `kEps` مُسَمّى. الاستِثناء: `if (x == 0.0)` لِفَحص explicit zero قَبل قِسمَة (مَع comment) |

#### الـ 6 أَنماط مَحظورَة + مَسموحَة

```cpp
// ❌ النَمَط 1: switch بِلا default                  ✅ مَع default صَريح
switch (state) {                                      switch (state) {
    case State::Idle:    handle_idle(); break;            case State::Idle:    handle_idle(); break;
    case State::Armed:   handle_armed(); break;           case State::Armed:   handle_armed(); break;
    case State::Burning: handle_burn(); break;            case State::Burning: handle_burn(); break;
}                                                         default:             assert(false); break;
                                                      }

// ❌ النَمَط 2: if/else if بِلا else نِهائيّ          ✅ مَع else
if (mode == Mode::Normal) { ... }                     if (mode == Mode::Normal) { ... }
else if (mode == Mode::Safe) { ... }                  else if (mode == Mode::Safe) { ... }
                                                      else { handle_unknown_mode_(mode); }

// ❌ النَمَط 3: fall-through ضِمنيّ                   ✅ مَع [[fallthrough]] صَريح
case State::A:                                        case State::A:
    setup();                                              setup();
case State::B:    // ← fall-through ضِمنيّ                [[fallthrough]];
    process();                                        case State::B:
    break;                                                process();
                                                          break;

// ❌ النَمَط 4: FP loop counter                       ✅ integer counter
for (double t = 0; t < 10.0; t += 0.01) {             for (int i = 0; i < 1000; ++i) {
    integrate(t);                                         const double t = i * 0.01;
}                                                         integrate(t);
                                                      }

// ❌ النَمَط 5: FP equality                            ✅ tolerance check
if (mach == 0.8) trigger_transonic();                 constexpr double kMachEps = 1e-3;
                                                      if (std::abs(mach - 0.8) < kMachEps)
                                                          trigger_transonic();

// ❌ النَمَط 6: goto + continue                       ✅ structured
for (auto& s : samples) {                             for (auto& s : samples) {
    if (s.invalid) continue;                              if (!s.invalid) {
    process(s);                                               process(s);
}                                                         }
                                                      }
```

#### Pattern Reference (لِلتَقليد)

- **switch + default**: `@/home/yoga/FULL/m13/core_cpp/src/gnc/guidance/proportional_navigation.cpp` — كُلّ `switch (Phase)` يَحوي `default: assert(false)`
- **if/else if + else**: `@/home/yoga/FULL/m13/core_cpp/src/nav/imm.cpp:317-340` — كُلّ branch يَنتَهي بِـ `else` صَريح
- **FP tolerance check**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/math/near.hpp` — `is_near(a, b, eps)` helper
- **Integer loop + FP scale**: `@/home/yoga/FULL/m13/core_cpp/src/sim/closed_loop_runner.cpp` — `for (int i; i < N; ++i) { sim_t = i * dt; }`

#### Scope + Enforcement

**Scope**: `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,bridge}/` + `embedded/{drivers,runtime,rt}/` + `py_glue/m13_py/server/{burn,missions,gnc_factories,sim_runner}.py` (DAL A/B).

**Enforcement** (مُجَدوَل J-R7.16.1 .. J-R7.16.2):
- **J-R7.16.1** (~3h): تَفعيل compiler flags `-Wswitch-enum -Wimplicit-fallthrough -Wfloat-equal -Wfloat-conversion` في كُلّ targets + sweep للـ existing violations
- **J-R7.16.2** (~4h): `tools/check_defensive_flow.py` (clang-tidy `bugprone-switch-missing-default-case` + `bugprone-fallthrough` + AST grep لِـ `goto`/`continue`/FP loop counter) + populate `MOCK_DEBT.yaml::defensive_flow_debt`

#### F23 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F23 | Hidden control-flow gap (switch بِلا default → enum value جَديد يُضاف غَداً وَ الـ code يَتَجاهَله صامِتاً → wrong state machine transition، if/else if بِلا else نِهائيّ → حالَة مَنسيَّة لا تُعالَج → state غَير مُحَدَّد، fall-through ضِمنيّ → نَمَط تَنفيذ غَير مَقصود، FP loop counter → عَدَد iterations يَختَلِف عَبر منصَّات بِسَبَب rounding، FP equality → تَطابُق فاشِل بِسَبَب rounding في الـ last bit → branch لا يُؤخَذ أَبَداً) | Rule #27 compiler flags (`-Wswitch-enum -Wimplicit-fallthrough -Wfloat-equal -Wfloat-conversion`) + `tools/check_defensive_flow.py` (clang-tidy + AST grep) + `MOCK_DEBT.yaml::defensive_flow_debt` |
