> Rule #45 — Encapsulated Global Data (JSF-AV §4.26 AV 207)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #45 — Encapsulated Global Data (JSF-AV §4.26 AV 207)

> أُسِّسَت **2026-06-02** بَعد مُراجَعَة JSF-AV §4.26 Memory Allocation + AV Rule 207 (https://www.stroustrup.com/JSF-AV-rules.pdf). النِظام أَخَذَ مِن §4.26 AV 206 (no heap after init — Rule #26) لَكِنّ **AV 207 (Unencapsulated global data) — بَقِيَ غَير مُؤَسَّس كَقاعِدَة مُستَقِلَّة**.
>
> المَفهوم **مُغَطّى جُزئياً** في Rule #20 (Determinism): الـ rule تَمنَع `static` mutable variable في **hot paths فَقَط** (`core_cpp/src/{nav,gnc,dynamics}/`). لَكِنّ Rule #20 لا يَمنَع:
> - `namespace`-level `extern double g_altitude_m;` في headers
> - module-level mutable dict/list في Python `server/`
> - singleton patterns في `embedded/runtime/` (e.g. `HeapGuard::instance()`)
> - `static` mutable في files خارِج الـ hot path scope
>
> Rule #45 يَتَوَسَّع: **كُلّ unencapsulated global data في DAL ≥ B**، لَيس فَقَط hot paths. الـ JSF-AV يُؤَكِّد: «If multiple clients require access to a single resource, that resource **should be wrapped in a class** that manages access to that resource».
>
> هذه القاعِدَة هي **آخِر قاعِدَة مِن Tier 1 الأَصليّ** (الأَربَع قَواعِد العاجِلَة الَّتي حَدَّدها الـ audit في 2026-06-02). تُكَمِّل #42 (Forbidden Stdlib) + #43 (Integer Operator) + #44 (No Unreachable Code) لِتُغطّي الـ JSF-AV core safety rules لِـ flight code.
>
> **القيمَة الجَوهَريَّة لِـ JIHAD**:
> 1. **Test isolation** — الـ globals تَكسِر pytest/gtest parallel execution + flaky tests
> 2. **Thread safety** — JIHAD scheduler عِندَه 3 threads (HARD_RT 90، SOFT_RT 50، BEST_EFFORT) → أيّ global mutable بِلا mutex = data race يَكشِفه TSan nightly فَقَط
> 3. **DAL A certification** — DO-178C Level A يَفرِض formal data coverage analysis، globals = nightmare لِلـ coverage tools (لا clear ownership)
> 4. **Refactor safety** — الـ global يُعدِّله 5 ملَفّات، الـ refactor في ملَفّ واحِد يَكسِر الأَربَعَة الباقيَة صامِتاً

#### القاعِدَة في سَطر واحِد

> **«في كود DAL ≥ B (`core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge,rt}/` + `embedded/{drivers,runtime,rt,boards,bootloader,fc_stub,protocols}/` + `py_glue/m13_py/server/*.py` + `py_glue/bindings/`): مَمنوع `namespace`-level mutable variable (`extern double g_altitude_m;` ممنوع، `namespace { double g_state = 0.0; }` ممنوع — كُلّ state mutable يَكون في class instance مَع explicit getter/setter)؛ مَمنوع `static` mutable في function أَو file scope خارِج الـ allow-list (singleton patterns، logging factories، calibration tables المُجَمَّدَة)؛ مَمنوع module-level mutable في Python (e.g. `_sessions = {}` بِلا class wrapping). الـ `static constexpr` مَسموح (immutable). الـ `thread_local` مَسموح فَقَط لِـ scope tracking (لَيس shared state). الاستِثناءات تُسَجَّل في `docs/system/GLOBAL_STATE_ALLOW_LIST.yaml` مَع `file:` + `pattern:` + `justification:` + `thread_safety:` + `dal:` + (`permanent: true` أَو `remove_by_session: J-RX.Y.Z`). clang-tidy `cppcoreguidelines-avoid-non-const-global-variables` + `cert-err58-cpp` (static init order fiasco) مَفروضَة كَ `-Werror`. الـ pattern الصَحيح: **wrap في class** (controlled singleton مَع explicit lifecycle) أَو **pass كَ parameter** (Rule #20 RNG-by-reference pattern).»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك | البَند |
|---|---|---|
| `namespace`-level أَو file-level mutable variable في scope | يَجِب encapsulation في class instance مَع explicit ownership. الـ `static constexpr` (immutable) مَسموح. الـ `const` global بِـ inline storage (C++17 `inline const`) مَسموح | AV 207 + C++ Core Guidelines I.2 |
| `static` mutable داخِل function أَو في anonymous namespace | مَمنوع خارِج allow-list. الـ pattern الصَحيح: instance member في class مَع reset hook (Rule #20 caller-owned state pattern) | AV 207 + Rule #20 شَرط #3 |
| Python module-level mutable (dict، list، global var) | مَمنوع خارِج allow-list. الـ pattern الصَحيح: class instance مَع `__init__` + explicit lifecycle (e.g. FastAPI `Depends` injection بَدَل module-level globals) | AV 207 |
| استِخدام مُبَرَّر (singleton، factory، logger) | entry في `docs/system/GLOBAL_STATE_ALLOW_LIST.yaml` مَع: (أ) `file:` + `pattern:`، (ب) `justification:` (لِماذا class wrapping لا يَكفي)، (ج) `thread_safety:` (mutex/atomic/single-threaded)، (د) `dal:`، (ه) `permanent: true` أَو `remove_by_session: J-RX.Y.Z` | AV 7 (exception with documentation) |

#### الـ 4 أَنماط مَحظورَة + 4 مَسموحَة

```cpp
// ✗ النَمَط 1: extern global في header (أَخطَر نَمَط)
// core_cpp/include/jihad/nav/state.hpp
namespace jihad::nav {
    extern double g_current_altitude_m;     // ← أيّ ملَفّ يَقرَأ + يَكتُب
    extern int g_active_controller_id;       // ← نَفس المُشكِلَة
}
// usage في 5 ملَفّات مُختَلِفَة:
// ekf15.cpp:       g_current_altitude_m = filter_output;
// telemetry.cpp:   log(g_current_altitude_m);
// gnc.cpp:         if (g_current_altitude_m > kThreshold) trigger_alert();
// → impossible to trace who writes when + race condition بَين threads

// ✓ النَمَط 1: encapsulated في class
namespace jihad::nav {
    class AltitudeState {
    public:
        [[nodiscard]] static AltitudeState& instance();
        [[nodiscard]] double current_m() const noexcept;
        void update(double altitude_m, std::uint64_t timestamp_us);
    private:
        AltitudeState() = default;
        mutable std::shared_mutex mtx_;
        double altitude_m_ = 0.0;
        std::uint64_t last_update_us_ = 0;
    };
}
// usage: jihad::nav::AltitudeState::instance().update(h, ts);
// thread-safe، testable (mockable)، single owner

// ✗ النَمَط 2: static mutable في function
void update_counter() {
    static int counter = 0;              // ← hidden state بِلا reset hook
    counter++;
    if (counter > 100) trigger_alert();   // ← الـ test ما يَقدِر يُعيد set
}
// الـ pytest يُشَغِّل test_a (counter = 50)، ثُمّ test_b (counter يَتَجاوَز 100 صُدفَةً)

// ✓ النَمَط 2: instance member في class مَع reset
class CounterMonitor {
public:
    void reset() noexcept { counter_ = 0; }    // ← reset hook لِلـ test
    void increment() noexcept;
private:
    int counter_ = 0;
};
// test setup: CounterMonitor cm; cm.reset();

// ✗ النَمَط 3: Python module-level mutable
# py_glue/m13_py/server/session_handler.py
_active_sessions = {}                     # ← module-level dict
_session_counter = 0                       # ← module-level counter

def add_session(s):
    global _session_counter
    _active_sessions[s.id] = s
    _session_counter += 1
# المُشكِلَة: test_a يُضيف session، test_b يَفتَرِض _active_sessions فاضي → flake

# ✓ النَمَط 3: encapsulated في class
class SessionManager:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._counter: int = 0

    def add(self, session: Session) -> None:
        self._sessions[session.id] = session
        self._counter += 1

# في startup:
session_manager = SessionManager()        # ← single instance، injectable
# في FastAPI: @app.get(...) def get_sessions(sm: SessionManager = Depends(get_sm)): ...
# test: each test creates fresh SessionManager() — no flake

// ✗ النَمَط 4: thread_local لِـ shared state (شائع لَكِنّ خَطير)
namespace {
    thread_local int g_active_phase = 0;  // ← يَبدو safe لَكِنّه يُخفي race بَين threads مُختَلِفَة
                                           //    لَو threads تَتَعاوَن، الـ thread_local يَكسِر الـ synchronization
}

// ✓ النَمَط 4: thread_local مَسموح فَقَط لِـ scope tracking
namespace {
    thread_local int g_scope_depth = 0;   // ← هَل أَنا داخِل nested scope؟ — local query
                                           //    Pattern reference: heap_guard.cpp:22
}
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `extern double g_altitude;` في header | `class AltitudeState { ... }; static AltitudeState& instance();` | extern global = أيّ ملَفّ يَكتُب، لا ownership، DAL A reviewer يَرفُض |
| `namespace { int counter = 0; }` (anonymous namespace mutable) | class instance member مَع reset hook | anonymous namespace ≠ class — لا encapsulation حَقيقيَّة |
| `static std::map<...> g_cache;` في function | `class CacheManager { std::map<...> cache_; };` + Dependency Injection | الـ test ما يَقدِر يَكشِف الـ cache بَين tests → flake |
| Python: `_global_state = {}` على module level | `class StateManager:` مَع `__init__` | module-level mutable يَكسِر pytest parallel + test isolation |
| Python: `global x` داخِل function | encapsulation في class + dependency injection | `global` declaration = ownership غَير واضِح |
| `thread_local` لِـ shared state بَين threads | atomic primitives أَو explicit mutex على class member | thread_local يُخفي race conditions (الـ debugger يَراها بِشَكل مَختَلِف لِكُلّ thread) |
| Singleton مَع `static T instance;` (Meyers singleton) داخِل function | OK لَكِنّ مَع entry في allow-list + thread safety guarantee | acceptable pattern لَكِنّ يَجِب توثيقها |
| `inline static int counter = 0;` في class | `int counter_ = 0;` instance member | inline static = shared بَين كُلّ instances = global ضِمنياً |
| Module-level cached `_lru_cache` decorator في DAL ≥ B | explicit cache class مَع clear hook | الـ cache يَتَراكَم بَين tests، يَكسِر determinism |
| `os.environ` modification داخِل code (لَيس config) | explicit env override class مَع scope | يَكسِر #20 (Determinism) + #42 (Forbidden Stdlib JIHAD_* discipline) |

#### Pattern Reference

**`GLOBAL_STATE_ALLOW_LIST.yaml` المُقتَرَحَة (founding entries — بَعد audit أَوَّليّ)**:

```yaml
# docs/system/GLOBAL_STATE_ALLOW_LIST.yaml
# Each entry MUST justify (a) why class wrapping is insufficient,
# (b) thread-safety guarantee, (c) DAL impact assessment.

allow_list:
  # Meyers singleton — controlled access via instance() method
  - file: core_cpp/src/rt/heap_guard.cpp
    pattern: "static HeapGuard g; in HeapGuard::instance()"
    dal: B
    thread_safety: "thread_local scope_depth + atomic counters"
    justification: |
      Heap allocation guard requires single source of truth across the entire
      flight binary to track scope depth and violation count. The Meyers
      singleton pattern (static T local inside function) is the canonical
      thread-safe-init C++ idiom. Internal state uses thread_local for
      per-thread scope depth and std::atomic for cross-thread counters.
    permanent: true

  # thread_local for scope tracking (legitimate — per-thread query only)
  - file: core_cpp/src/rt/heap_guard.cpp
    pattern: "thread_local int g_scope_depth, thread_local char g_active_name[]"
    dal: B
    thread_safety: "per-thread state, never shared"
    justification: |
      Track NoAllocScope nesting depth per-thread. Each thread has its own
      depth counter; cross-thread shared state uses atomic counters separately.
      thread_local here is per-thread query, not shared state.
    permanent: true

  # Algorithm registry singletons — JIHAD_REGISTER_* macros
  - file: core_cpp/src/gnc/algorithm_registrations.cpp
    pattern: "static Registry& guidance_registry()"
    dal: B
    thread_safety: "init-time only (before the verified scheduler/task activation boundary), read-only after"
    justification: |
      JIHAD_REGISTER_* macros use Meyers singleton for algorithm registry
      (Rule #24 extensibility). Registry populated at static-init time before
      tick loop starts; thereafter read-only via find/create. No mutex needed
      because no writes during flight.
    permanent: true

  # Python: SessionManager singleton (initialized at startup, injected via Depends)
  - file: py_glue/m13_py/server/app.py
    pattern: "session_manager = SessionManager()"
    dal: A
    thread_safety: "asyncio single-threaded event loop"
    justification: |
      FastAPI app holds a single SessionManager instance, injected to endpoints
      via Depends. Single async event loop = no thread race. Test fixtures
      create fresh SessionManager per test via override_dependency.
    permanent: true

  # Audit logger singleton — append-only file handle
  - file: py_glue/m13_py/server/audit.py
    pattern: "_audit_log = AuditLogger(...)"
    dal: A
    thread_safety: "async lock + append-only file write"
    justification: |
      Audit log is append-only across the entire server lifetime; multiple
      endpoints write but never read. Single instance avoids file handle
      duplication and ensures ordering. async lock serialises writes.
    permanent: true

  # POSIX errno-related state (interaction with Rule #42 allow-list)
  - file: core_cpp/src/rt/posix_scheduler.cpp
    pattern: "errno inspection after POSIX calls (already in STDLIB_ALLOW_LIST)"
    dal: B
    thread_safety: "errno is thread-local on POSIX"
    justification: |
      errno is per-thread by POSIX standard (per IEEE Std 1003.1-2017
      §2.3 "Error Numbers"). Already permitted by STDLIB_ALLOW_LIST
      (Rule #42); cross-listed here for completeness.
    permanent: true
```

**Anchors**:
- Meyers singleton flagship: `core_cpp/src/rt/heap_guard.cpp:33-37` (canonical thread-safe init)
- Plugin registry pattern: `core_cpp/include/jihad/gnc/registry.hpp` (Rule #24 — init-time only، read-only after)
- thread_local scope tracking: `core_cpp/src/rt/heap_guard.cpp:22-23` (per-thread query، NOT shared state)
- Encapsulated state in class: `core_cpp/src/sim/closed_loop_runner.cpp` (Rule #26 ctor pre-allocation — instance member، NOT global)
- Anti-pattern reference (لو وُجِد): audit أَوَّليّ سَيَكشِف الـ legacy globals في `embedded/runtime/` + `py_glue/m13_py/server/`

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge,rt}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/bootloader/`، `embedded/fc_stub/`، `embedded/protocols/`
- `embedded/linux/`، `embedded/stm32/`، `embedded/rpi/`، `embedded/px4/` HAL factories
- `py_glue/m13_py/server/*.py` (DAL A/B endpoints + factories)
- `py_glue/bindings/jihad_py_module.cpp` (pybind C++ side)
- `core_cpp/include/jihad/**/*.hpp` (header library — `extern` declarations يُكتَشَفان هُنا)

لا تَنطَبِق على:
- **`apps/`** (DAL C/D) — CLI tools يَستَخدِمون globals لِـ argv state، signal handlers
- **`tools/*.py`** — Python (الـ module-level mutable في tools مَسموح، الـ tool يَنتَهي بَعد run واحِد)
- **`tests/`** — fixtures global مَسموحَة (الـ test framework يُدير الـ lifecycle)
- **Vendor `_deps/`** — Eigen + nlohmann json + googletest + FreeRTOS + pybind11
- **Generated code** — `*_generated.{py,hpp,ts,cpp}` (codegen template يَتبَع الـ rule في الـ output)
- **`web/src/`** — TypeScript/Vue (Pinia stores هي pattern الـ encapsulation، global state mutable مَحصور في Pinia)
- **`static constexpr` و C++17 `inline const`** — immutable، لا state يَتَغَيَّر، آمِن (مَحظور فَقَط الـ mutable)

#### Enforcement (مُجَدوَل J-R7.46.0 .. J-R7.46.3)

- **J-R7.46.0** (~1.5h): **audit أَوَّليّ** — grep `extern\s+(?!const)` + `^\s*static\s+\w+(?!\s+const)` + `^\s*namespace\s*\{` في scope لِجَمع كُلّ globals الحاليَّة. تَصنيف: (أ) singleton legitimate → allow-list، (ب) thread_local scope tracking → allow-list، (ج) refactor needed → cleanup. الـ Python: grep `^_[a-z]\w*\s*=` في `server/` لِكَشف module-level mutables
- **J-R7.46.1** (~2h): إنشاء `docs/system/GLOBAL_STATE_ALLOW_LIST.yaml` بِالـ founding entries (Meyers singletons في heap_guard + registries + SessionManager + audit logger) + schema validation script
- **J-R7.46.2** (~2.5h): `tools/check_global_state.py`:
  1. **C++ scan** — clang-tidy `cppcoreguidelines-avoid-non-const-global-variables` + `cert-err58-cpp` (static init order fiasco) + AST grep لِـ `extern` non-const + anonymous namespace mutable + `static` mutable في file/function scope
  2. **Python scan** — AST parse لِـ module-level assignments بِأَنواع mutable (`dict`, `list`, `set`, custom classes)، يَستَثني الـ `_NAME = ClassName()` (singleton instance pattern إذا في allow-list)
  3. لِكُلّ hit: تَحَقَّق مِن `GLOBAL_STATE_ALLOW_LIST.yaml` entry — لَو غَير مَوجود → blocker
  4. Allow-list entries مَع `remove_by_session` المُنتَهيَة → blocker (Rule #11 cross-reference)
- **J-R7.46.3** (~1h): تَفعيل clang-tidy flags كَ blocking في `.github/workflows/test.yml` + sweep الـ violations الحَقيقيَّة (إصلاح أَو allow-list) + توثيق في `docs/system/CI_GATES.md`

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #45 |
|---|---|
| **#20** Determinism | #20 يَحرُس `static` mutable في **hot path tick body فَقَط** (الـ scope ضَيِّق)؛ #45 يُوَسِّع إلى **كُلّ unencapsulated global في DAL ≥ B** (كُلّ scopes). الاثنان مَعاً = حِمايَة كامِلَة مِن hidden mutable state |
| **#29** Test Priority | #45 يَحمي test isolation — globals = flaky tests = developers يَتَخَلَّون عَن الـ tests (يَكسِر #29) |
| **#10** Consumer Reach | #45 يُكَمِّل بِفَرض clear ownership: globals = "أيّ ملَفّ يَقرَأ" = consumer reach غَير قابِل لِلـ trace |
| **#24** Extensibility | الـ registry pattern في #24 مَبنيّ على Meyers singleton (allow-listed) — #45 يُؤَكِّد هذا النَمَط مَع توثيقه |
| **#26** Real-Time Bounded | #45 يَحمي WCET: globals = lock contention = unbounded wait. الـ encapsulation في class يُتيح lock-free design (atomic members) |
| **#42** Forbidden Stdlib | `errno` (allow-listed في #42) هو globally mutable بِالتَصميم POSIX — #45 يَتقاطَع: errno = global لَكِنّ thread-local + mandatory POSIX، cross-listed في كِلا الـ allow-lists |
| **#7** Mock Debt | #45 يُضيف kind جَديد `global_state_waiver` لِلـ allow-list entries المُؤَقَّتَة |
| **DO-178C §6.3.3** | "Software architecture standards" يَتَطَلَّب data flow analysis machine-checked — #45 يَجعَله possible عَبر encapsulation |

#### F40 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F40 | Unencapsulated global state (`extern double g_altitude_m;` في header — أيّ ملَفّ يَقرَأ + يَكتُب بِلا audit trail، الـ refactor في ملَفّ واحِد يَكسِر 5 الباقيَة صامِتاً؛ `static std::map<...> g_cache;` في function — الـ test ما يَقدِر يَكشِف الـ cache بَين tests → flaky pytest/gtest؛ Python `_active_sessions = {}` على module level — test_a يُضيف entry، test_b يَفتَرِض الـ dict فاضي → false-positive pass؛ thread race في scheduler: HARD_RT thread يَكتُب `g_active_phase` بَينَما SOFT_RT يَقرَؤها بِلا mutex → data race يَكشِفه TSan فَقَط (nightly run، بَعد فوات الأَوان)؛ singleton بِلا thread-safety guarantee (Meyers singleton OK لَكِنّ بِلا allow-list = drift)؛ `thread_local` لِـ shared state بَين threads — يُخفي race conditions (الـ debugger يَراها بِشَكل مَختَلِف لِكُلّ thread)؛ `inline static int counter = 0;` في class header — shared بَين كُلّ instances = global ضِمنياً؛ module-level `@lru_cache` decorator يَتَراكَم بَين tests يَكسِر determinism؛ DO-178C Level A reviewer يَرفُض الـ globals لِأنّ formal data coverage analysis مُستَحيلَة بِدون clear ownership؛ Rule #20 يَحرُس hot path فَقَط، Rule #45 يُوَسِّع إلى كُلّ scope) | Rule #45 clang-tidy `cppcoreguidelines-avoid-non-const-global-variables` + `cert-err58-cpp` (static init order fiasco) كَ `-Werror` في كُلّ targets + `tools/check_global_state.py` (C++ AST grep لِـ `extern` non-const + anonymous namespace mutable + `static` mutable في file/function scope + Python AST parse لِـ module-level mutable assignments) + `docs/system/GLOBAL_STATE_ALLOW_LIST.yaml` (justified exceptions مَع `file:` + `pattern:` + `justification:` + `thread_safety:` + `dal:` + (`permanent: true` أَو `remove_by_session: J-RX.Y.Z`) — founding entries: Meyers singleton heap_guard + thread_local scope_depth + algorithm registries + SessionManager + audit logger + POSIX errno cross-list) + Pattern Reference: class encapsulation مَع instance member + Dependency Injection (FastAPI Depends) + Rule #26 SPSC ring لِـ lock-free design + cross-reference Rule #20 (hot path) + Rule #29 (test isolation) + Rule #10 (consumer reach via clear ownership) + DO-178C §6.3.3 data flow analysis machine-checked + audit أَوَّليّ مُجَدوَل في J-R7.46.0 لِتَحديد حَجم الـ debt الفِعليّ |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-45` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
