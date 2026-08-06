> Rule #26 — Real-Time Bounded Execution (Hot Path Temporal Determinism)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #26 — Real-Time Bounded Execution (Hot Path Temporal Determinism)

> أُسِّسَت **2026-05-22** بَعد فَحص JSF-AV §4.13.4 + §4.26 + §4.27 (Lockheed Martin F-35 C++ Coding Standards، 2005). **مُحَدَّثَة 2026-05-23** بَعد فَحص Holzmann (NASA/JPL 2006) "The Power of Ten: Rules for Developing Safety Critical Code" — أُضيف شَرط #5 (loop bounds — Holzmann Rule 2). الـ Rule #20 يَحرُس **output determinism** (نَفس inputs → نَفس outputs bit-identical) لَكِنّ **لا rule** تَحرُس **temporal determinism** (نَفس inputs → نَفس وَقت تَنفيذ مَحدود): الكود قَد يُنتِج output صَحيح لَكِن يَستَغرِق 12 ms أَحياناً وَ 0.8 ms أَحياناً أُخرى → tick deadline 1 ms يُكسَر صامِتاً.
>
> JSF-AV يُعطي 3 قَواعِد قاتِلَة لِـ F-35 flight code: **AV Rule 206** (لا heap allocation بَعد init)، **AV Rule 119** (لا recursion)، **AV Rule 208** (لا exceptions). Holzmann يُضيف **Rule 2** (كُلّ loop لَه upper-bound مُثبَت) وَ**Rule 1** (لا recursion مُباشَرَة أَو غَير مُباشَرَة) — الـ combination يُثبِت: acyclic call graph + bounded loops + لا heap بَعد init = **كُلّ execution path مَحدود الطول وَالذاكِرَة**. جِزء مِنها مَوجود ضِمنياً في JIHAD (الـ ARM linker يُعَطِّل exceptions، الـ DARE solver أُخرِج مِن LqrController constructor عَبر Rule #6) لَكِنّ **لا CI gate** يَكشِف allocation جَديد يَتَسَرَّب إلى tick body أَو recursive helper يَنمو الـ stack أَو loop بِدون bound.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كود في hot path لِـ DAL ≥ B (ClosedLoopRunner::tick، ISR، control loop، sensor fusion callback، multi-rate scheduler) يَجِب أن يَكون لَه worst-case execution time (WCET) مَحدود وَ مَقيس: (1) لا heap allocation بَعد init (`new`/`malloc`/`std::vector::push_back`/`std::string` يَنمو)، (2) لا recursion مُباشَرَة أَو غَير مُباشَرَة، (3) لا exceptions تَعبُر hot path boundary (الـ ARM binary بِـ `-fno-exceptions`، الـ host code يُستَخدِم `std::expected`/`absl::StatusOr`)، (4) لا blocking calls (`std::mutex::lock`/`std::condition_variable::wait`/syscall) — اِستَخدِم lock-free primitives، (5) كُلّ loop لَه upper-bound مُثبَت statically (Holzmann Rule 2). كُلّ الذاكِرَة مُحَجَّزَة في الـ boot.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| **Heap allocation في hot path** | **مَمنوع** `new`/`new[]`/`malloc`/`calloc`/`realloc`/`std::make_unique`/`std::make_shared`/`std::vector::push_back`/`std::vector::reserve`/`std::string` يَنمو بَعد init. اِستَخدِم `std::array<T, N>` (compile-time size) أَو `core_cpp/include/jihad/util/static_vector.hpp` (planned، bounded capacity) أَو pre-allocated في الـ class ctor. الاستثناء: **boot phase فَقَط** قبل تفعيل scheduler/task tick الموثق؛ بعد دخول hot path = صفر allocation. لا يُربط العقد باسم orchestrator محذوف. |
| **Recursion** | **مَمنوع** أَيّ function تَستَدعي نَفسها مُباشَرَةً أَو غَير مُباشَرَةً في flight binary (`flight_essential` + `flight_optional`). الـ stack في STM32H7 ≤ 256KB لِكُلّ task، unbounded recursion = stack overflow → crash. حَوِّل إلى iterative + explicit stack (`std::array<Frame, N>`). الـ exception: **design_only** modules (Monte Carlo tree search، optimizer recursion) — لا يَطير |
| **Exceptions cross hot path boundary** | الـ ARM firmware يُبنى بِـ `-fno-exceptions` (مَفروض في linker config). الـ host C++ code في hot path يُستَخدِم `std::expected<T, E>` (C++23) أَو error-code returns بَدَل `throw`. الـ Python في `server/` يُمكِنه `raise HTTPException` (DAL D) لَكِنّ الـ `gnc_factories.py::build_*` (factory construction، خارج hot path) فَقَط — لا exception يَدخُل tick body Python wrapper |
| **Blocking calls في tick body** | **مَمنوع** `std::mutex::lock` (يُمكِن أن يَنتَظِر unbounded)، `std::condition_variable::wait`، blocking I/O (`read`/`write` بِلا `O_NONBLOCK`)، `std::this_thread::sleep_for`. اِستَخدِم: SPSC ring (R4.8.2 pattern في `core_cpp/include/jihad/bridge/`)، atomic flags، `std::atomic::compare_exchange`، lock-free queues. الـ Bridge Daemon `IServoHal` مِثال مَوجود |
| **Loop bounds (Holzmann Rule 2)** | **كُلّ loop** في flight binary يَجِب أن يَكون لَه upper-bound مُثبَت statically. `while (!converged)` بِدون حَدّ = **مَمنوع**. الـ pattern الصَحيح: `for (int iter = 0; iter < kMaxIter; ++iter) { if (converged) break; }` مَع `constexpr int kMaxIter = N;` + `assert(iter < kMaxIter)` أَو error return عِندَ تَجاوُز الحَدّ. الـ rationale (Holzmann 2006): «The absence of recursion and the presence of loop bounds prevents runaway code.» الـ exception: **non-terminating loops مَقصودَة** (scheduler tick loop، watchdog main loop) — يَجِب أن يَكون **statically provable أنّها لا تَنتَهي** (عَكس القاعِدَة). الـ CI gate `tools/check_loop_bounds.py` يَفحَص كُلّ `while`/`for` في `core_cpp/src/{nav,gnc,dynamics}/` + `embedded/{drivers,runtime,rt}/` لِـ absence of bound |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: allocation في tick body
void ClosedLoopRunner::tick() {
    auto sensor_buffer = std::vector<double>(1000);  // ← مَمنوع: heap alloc كُلّ tick
    auto* state = new NavState();                    // ← مَمنوع
    std::string log_msg = "tick " + std::to_string(t_);  // ← مَمنوع: string growth
}

// ❌ النَمَط 2: recursion في flight code
double quaternion_norm_squared(const Quat& q, int depth = 0) {
    if (depth > 3) return 0;
    return q.w()*q.w() + quaternion_norm_squared(q, depth+1);  // ← مَمنوع
}

// ❌ النَمَط 3: exception يَعبُر hot path boundary
void ekf_update(...) {
    if (chi2 > kThreshold) throw InnovationGateError();  // ← مَمنوع في DAL ≥ B
}

// ❌ النَمَط 4: blocking call في tick body
void tick() {
    std::lock_guard<std::mutex> lk(sensor_mutex_);  // ← مَمنوع: unbounded wait
    auto data = read(fd, buf, sizeof(buf));         // ← مَمنوع: blocking I/O
}

// ❌ النَمَط 5: loop بِلا upper-bound (Holzmann Rule 2)
while (!converged) {           // ← كَم iteration؟ لا أَحَد يَعرِف
    iterate_solver();          // ← لَو الـ solver يَتَباعَد = runaway code
}
```

#### الـ 5 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: pre-allocated في ctor، صِفر allocation في tick
class ClosedLoopRunner {
public:
    explicit ClosedLoopRunner(size_t max_steps)
      : log_buffer_(max_steps) {}                     // ← allocation مَرَّة في ctor
    void tick() {
        log_buffer_[step_idx_] = compute_telemetry_();  // ← لا alloc
        ++step_idx_;
    }
private:
    std::vector<Telemetry> log_buffer_;               // ← reserved في ctor
    size_t step_idx_ = 0;
};

// ✅ النَمَط 2: iterative بَدَل recursion
double quaternion_norm_squared(const Quat& q) {
    return q.w()*q.w() + q.x()*q.x() + q.y()*q.y() + q.z()*q.z();  // ← flat
}

// ✅ النَمَط 3: error code / std::expected بَدَل exception
struct InnovationResult { double chi2; bool accepted; };
InnovationResult ekf_update(...) {
    if (chi2 > kThreshold) return {chi2, /*accepted=*/false};
    return {chi2, true};
}

// ✅ النَمَط 4: lock-free SPSC ring (Bridge Daemon pattern)
void tick() {
    SensorSample sample;
    if (sensor_ring_.try_pop(sample)) {  // ← lock-free، bounded time
        update_filter_(sample);
    }
}

// ✅ النَمَط 5: loop مَع upper-bound مُثبَت (Holzmann Rule 2)
constexpr int kMaxDareIter = 200;  // ← bound مَكشوف + مُسَمّى
for (int iter = 0; iter < kMaxDareIter; ++iter) {
    iterate_dare_();
    if (converged_(tol)) return DareResult::kConverged;
}
return DareResult::kMaxIterExceeded;  // ← error path صَريح، لا صَمت
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `std::vector<T>` يَنمو في tick | `std::array<T, N>` + compile-time size | heap fragmentation → tick #1 = 0.8 ms، tick #1000 = 12 ms |
| `solve_dare()` في controller ctor | `gain_table.bin` + offline solver | DARE iteration count = unbounded → init time غَير مَعروف |
| `factorial(n)` recursive | iterative loop | stack frame = ~64 bytes × N → overflow عَلى Cortex-M بَعد N ≈ 4000 |
| `throw HTTPException(422)` في Python tick wrapper | error code return + log | exception unwinding عَلى ARM = O(stack depth) غَير مُحَدَّد |
| `std::mutex` في sensor callback | SPSC ring + atomic flag | mutex lock عَلى priority inversion = unbounded wait |
| `std::string::append` في log path | `std::array<char, 256>` + `snprintf` | string growth = realloc = heap fragmentation |
| `std::function<...>` في tick | template parameter / function pointer | type erasure = potential heap alloc + virtual call |
| `while (!converged) { iterate(); }` بِلا bound | `for (int i = 0; i < kMax; ++i) { if (converged) break; }` + error return | loop بِلا bound = WCET غَير مُثبَت، runaway code مُحتَمَل (Holzmann Rule 2) |

#### Pattern Reference (لِلتَقليد)

- **Pre-allocation flagship**: `@/home/yoga/FULL/m13/core_cpp/src/sim/closed_loop_runner.cpp:30-50` — كُلّ الـ state pre-allocated في الـ ctor، الـ tick body صِفر allocation (Track B closure 2026-05-10)
- **Lock-free SPSC**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/bridge/spsc_ring.hpp` (R4.8.2) — bounded-time push/pop، صِفر mutex
- **Gain table بَدَل DARE**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/control/gain_table.hpp` — pre-computed gains، lookup deterministic، لا runtime solver
- **No-exceptions config**: `@/home/yoga/FULL/m13/embedded/CMakeLists.txt` — `-fno-exceptions -fno-rtti` لِكُلّ ARM target
- **Iterative replacement**: `@/home/yoga/FULL/m13/core_cpp/src/math/dare.cpp` — fixed-point iteration بِـ max_iterations bound (لَيس recursion)

#### Scope

تَنطَبِق على:
- `core_cpp/src/sim/closed_loop_runner.cpp::tick()` + كُلّ helpers يَستَدعيها
- `core_cpp/src/{nav,gnc,dynamics}/` flight_essential + flight_optional (يُدعَى مِن tick)
- `embedded/drivers/` ISR handlers + sensor callbacks
- `embedded/runtime/` + `embedded/rt/` scheduler tick bodies
- `core_cpp/src/bridge/` + `embedded/fc_stub/` watchdog loops
- Python `py_glue/m13_py/server/sim_runner.py::run_sim` (الـ outer loop يَستَدعي C++ tick، الـ Python جُزء = factory construction فَقَط)

لا تَنطَبِق على:
- **Boot phase** (التهيئة الموثقة قبل تفعيل scheduler/task tick) — allocation مَسموح، single-shot
- **Design-only** modules (`covariance_homing.cpp`، `eigenstructure_assignment.cpp`، `stability_analyzer.cpp`) — host-side analysis
- **Test fixtures** + benchmarks — allocation مَسموح لِـ test setup
- **Server endpoints** outside tick (FastAPI handlers، factory construction، schema validation)

#### Enforcement (مُجَدوَل J-R7.15.1 .. J-R7.15.3 — **3 sessions جَديدَة**)

- **J-R7.15.1** `tools/check_no_alloc_in_hot_path.py` (~5h): يَستَخدِم `clang -fno-exceptions -ftime-trace` + AST grep لِـ `new`/`malloc`/`std::vector<.*>(` constructor + `.push_back`/`.reserve`/`std::make_unique`/`std::string +`. يَفحَص `closed_loop_runner.cpp::tick()` + كُلّ functions في الـ call graph (transitive). populate `MOCK_DEBT.yaml::hot_path_alloc_waiver` لِلـ legacy debt.
- **J-R7.15.2** `tools/check_no_recursion_in_flight.py` (~4h): يَستَخدِم `clang call-graph` لِفَحص cycles في `core_cpp/src/{nav,gnc,dynamics}/` + `embedded/{drivers,runtime,rt}/`. يَستَثني `design_only` modules. أَيّ cycle = blocker.
- **J-R7.15.3** `tools/check_no_blocking_in_tick.py` (~3h): grep `std::mutex::lock`/`std::lock_guard`/`condition_variable`/`std::this_thread::sleep_for`/blocking syscall في hot path files. allow-list لِلـ ISR-safe atomics. populate `MOCK_DEBT.yaml::hot_path_blocking_waiver` لِلـ legacy debt.
- **J-R7.15.4** `tools/check_loop_bounds.py` (~4h، Holzmann Rule 2): يَفحَص كُلّ `while` وَ `for` loop في `core_cpp/src/{nav,gnc,dynamics}/` + `embedded/{drivers,runtime,rt}/` لِلتَأَكُّد مِن وجود bound صَريح (compile-time constant أَو parameter + `assert`). allow-list لِلـ non-terminating loops المَقصودَة (scheduler، watchdog main). populate `MOCK_DEBT.yaml::loop_bound_waiver` لِلـ legacy debt.

**ملاحَظَة**: `-fno-exceptions` مَفروض بِالفِعل في الـ ARM linker — لا session جَديدَة لَه، فَقَط توثيق في `JSF_AV_DEVIATIONS.yaml` (host code يَستَخدِم exceptions في DAL D فَقَط).

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#26** Real-Time Bounded | نَفس inputs → نَفس **وَقت** تَنفيذ مَحدود | كُلّ tick (temporal guarantee) |
| **#20** Determinism | نَفس inputs → نَفس **outputs** bit-identical | كُلّ run (output guarantee) |
| **#6** Source-Set | flight vs design classification | يَتَكامَل: `design_only` يَملِك allocation/recursion، `flight_*` لا |
| **#13** Fail-Loud | فَشَل = audit + propagate | يَتَكامَل: error codes بَدَل exceptions في hot path |
| **#12** Adversarial | NaN/Inf survival | يَتَكامَل: bounded execution = no NaN propagation delays |

الـ 5 mَعاً = «الكود deterministic زَمَنياً وَ بِالنَتيجَة، يَنجو، يَتَكَلَّم، يُحَدَّد قابِليَّة الطَيران».

#### F22 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F22 | Hidden temporal non-determinism (heap allocation في tick → fragmentation → tick #1 = 0.8 ms، tick #1000 = 12 ms، تَجاوُز deadline 1 ms صامِتاً، الـ unit tests passing لِأنّ الـ output صَحيح لَكِنّ الـ real-time deadline يُكسَر في الـ field؛ recursion مُتَسَلِّلَة عَبر helper بَريء يَنمو الـ stack حَتّى overflow عَلى Cortex-M بَعد N ≈ 4000 frame؛ exception unwinding عَلى ARM يَأخُذ O(stack depth) غَير مُتَوَقَّع؛ mutex lock عَلى priority inversion = unbounded wait → watchdog reset؛ **loop بِلا upper-bound** يَتَباعَد فيه الـ solver → tick يَستَغرِق 100× المُتَوَقَّع — Holzmann Rule 2 violation) | Rule #26 `tools/check_no_alloc_in_hot_path.py` (clang AST grep على `new`/`malloc`/`std::vector::push_back`/`std::string` في tick call graph) + `tools/check_no_recursion_in_flight.py` (clang call-graph cycle detection على `core_cpp/src/{nav,gnc,dynamics}/` + `embedded/drivers/`) + `tools/check_no_blocking_in_tick.py` (mutex/cv/sleep grep) + `-fno-exceptions` ARM linker config (existing) + `MOCK_DEBT.yaml::{hot_path_alloc_waiver, hot_path_blocking_waiver}` (kinds جَديدَة) + Pattern References (closed_loop_runner.cpp ctor pre-allocation + SPSC ring + gain_table.bin) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-26` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
