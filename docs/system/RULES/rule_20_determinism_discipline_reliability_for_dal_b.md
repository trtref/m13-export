> Rule #20 — Determinism Discipline (Reliability for DAL ≥ B)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #20 — Determinism Discipline (Reliability for DAL ≥ B)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم: «نَفس input → نَفس output دائماً (deterministic). لا يُغَيِّر سُلوكه بِناءً على الحَظ أَو timing أَو state خَفِيّ. هَل هذه القاعِدَة مَوجودَة وَهَل النِظام مُلتَزِم بِها؟». الجَواب: المَفهوم كانَ مُوَزَّعاً عَلى 5 مَواضِع (Section 2 FP flags، R2 4-axis parity، R5.13.12 replay audit، Section 6.1b RNG pattern، Rule #12 isfinite checks) بِلا rule مُوَحَّدَة. الـ 4 فَجَوات كانَت ظاهِرَة: لا حارِس عَلى `std::random_device` في flight binary، لا حارِس عَلى `chrono::system_clock::now()` في control flow، لا «test must be deterministic» rule، لا deterministic-build gate لِلـ firmware.
>
> Rules السابِقَة تَحرُس **الإخراج**: #12 (input سَيِّئ → no crash)، #13 (failure → loud)، #17 (output → industry threshold)، #19 (math → industry baseline). Rule #20 تَحرُس **الإدخال + الـ flow**: «بِنَفس الـ input، الكود يَنتِج نَفس الـ output. أَيّ مَصدَر لا-حَتميّ (random_device، wall clock، thread interleaving، uninitialised memory) في DAL ≥ B = blocker».

#### القاعِدَة في سَطر واحِد

> **«كُلّ كود DAL ≥ B (flight_essential + flight_optional + هَر controller/estimator/guidance/dynamics) يَجِب أن يَكون deterministic بالكامِل: نَفس inputs + نَفس seeds → نَفس outputs bit-identical عَبر runs، builds، أَجهِزَة. كُلّ مَصدَر لا-حَتميّ (RNG seed مَخفِيّ، wall clock في control flow، hidden global state، thread-order dependency، fast-math optimization) = blocker.»**

#### الـ 6 شُروط الإلزاميَّة لِلـ DAL ≥ B

| الحالَة | السُلوك |
|---|---|
| استِخدام RNG | يُمَرَّر `std::mt19937_64& rng` بِالـ reference — الـ caller يَملِك الـ seed. **مَمنوع** `std::random_device`، `std::default_random_engine` بِدون seed، `rand()`، `srand(time(NULL))` |
| استِخدام wall-clock في control flow | **مَمنوع** `std::chrono::system_clock::now()`، `time(NULL)`، `gettimeofday()` لِأَيّ قَرار يُغَيِّر state. `chrono::steady_clock` مَسموح لِلـ **diagnostics فَقَط** (logging، WCET trace، latency measurement) — لَيس لِلـ branching |
| Tests | كُلّ test في `core_cpp/tests/`، `py_glue/tests/`، `web/tests/`، `embedded/tests/` يَجِب أن يَستَخدِم seed ثابِت مَكشوف. **مَمنوع** `std::random_device` في الـ tests، **مَمنوع** time-dependent assertions (`expect(t < 100ms)` يَستَخدِم mocked clock، لَيس wall clock) |
| Build flags | `-ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math` إلزاميّة في كُلّ flight target (C++ host + WASM + ARM). **مَمنوع** `-Ofast` أَو `-ffast-math` أَو `-funsafe-math-optimizations` في `core_cpp/`، `embedded/`، `web/public/wasm/` |
| Hidden state | كُلّ algorithm DAL ≥ B بِـ state داخِليّ (`static` variable، module-level `g_*`، singleton mutable) = blocker إلّا لَو explicitly justified + reset hook. الـ state يَجِب أن يَكون في الـ class instance (caller-owned) |
| Thread ordering | الـ tick loop يَجِب أن يَكون single-threaded أَو يَستَخدِم explicit barrier/sync points. **مَمنوع** الاعتِماد عَلى thread-pool execution order. Race conditions تُكتَشَف بِـ TSan في CI (`/tsan` slash command مَوجود) |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: hidden RNG seed
std::random_device rd;          // ← مَمنوع في flight code
std::mt19937 gen(rd());          // ← الـ seed مَخفِيّ، الـ run غَير قابِل لِلتَكرار
double x = std::uniform_real_distribution<>(0, 1)(gen);

// ❌ النَمَط 2: wall-clock في control flow
auto now = std::chrono::system_clock::now();   // ← مَمنوع لِلـ branching
if (now - last_update_ > std::chrono::seconds(1)) {  // ← قَرار يَعتَمِد عَلى system time
    reset_filter();                              // ← run #1 ≠ run #2
}

// ❌ النَمَط 3: hidden global state
static int g_call_count = 0;     // ← مَمنوع: شَفافيَّة مَكسورَة
double compute(double x) {
    g_call_count++;
    if (g_call_count > 100) return 0;  // ← الـ output يَعتَمِد عَلى history مَخفِيَّة
    return x * x;
}

// ❌ النَمَط 4: non-deterministic threshold
double random_threshold = generate_random();         // ← مَمنوع
if (chi2 > random_threshold) reject_measurement();   // ← الـ gate نَفسها لا-حَتميَّة
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: caller-owned RNG seed
ImuModel(ImuConfig cfg, std::mt19937_64& rng);   // ← الـ caller يَملِك الـ seed
// usage:
std::mt19937_64 rng(/*seed=*/42);                // ← seed مَكشوف في الـ test/config
ImuModel imu(cfg, rng);
imu.corrupt(truth, rng);                          // ← نَفس seed → نَفس output

// ✅ النَمَط 2: sim-time في control flow (لَيس wall clock)
const double sim_t = sim_.time();                 // ← يَتَقَدَّم بِـ dt ثابِت
if (sim_t - last_update_t > 1.0) {                // ← deterministic
    reset_filter();
    last_update_t = sim_t;
}

// ✅ النَمَط 3: caller-owned state
class IirFilter {
public:
    IirFilter(double tau) : tau_(tau) {}
    void reset() { y_prev_ = 0.0; }                // ← reset hook
private:
    double tau_;
    double y_prev_ = 0.0;                          // ← instance state، لَيس global
};

// ✅ النَمَط 4: deterministic constant threshold
constexpr double kChiSquaredThreshold = 16.27;    // ← 3-sigma لِـ 6 DOF
if (chi2 > kChiSquaredThreshold) reject();        // ← نَفس الـ gate كُلّ مَرَّة
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `std::random_device rd; std::mt19937 g(rd());` في `core_cpp/src/{nav,gnc,dynamics}/` | `std::mt19937_64& rng` parameter يُمَرَّر مِن الـ caller | الـ seed مَخفِيّ = الـ run غَير قابِل لِلتَكرار = bug-hunt مُستَحيل |
| `if (chrono::system_clock::now() - t0 > 1s) trigger();` في control flow | استِخدام `sim_.time()` أَو `tick_count_ * dt` | wall clock يَتَأَثَّر بِـ NTP، DST، system load — الـ run #1 ≠ run #2 |
| `static double s_last_value = 0;` داخِل function | instance member في الـ class | hidden state يَكسِر encapsulation + يَمنَع parallel runs |
| `EXPECT_LT(elapsed_ms, 100)` في test يُقاس بِـ wall clock | mocked clock أَو `sim_clock::tick(100ms)` | الـ test يَفشَل عَلى CI تَحت load (flaky) |
| `-Ofast` أَو `-ffast-math` في الـ flight target | `-O2 -ffp-contract=off -fno-fast-math` | fast-math يُعيد تَرتيب الحِسابات → الـ host ≠ الـ ARM ≠ الـ WASM |
| `std::shuffle(v.begin(), v.end(), rng)` بِدون seed مَكشوف | الـ caller يُمَرِّر الـ rng instance | لا تَكرار = لا debug |
| `std::thread t([&]{ run_step(); });` بِدون barrier | single-threaded tick أَو explicit sync | thread order يُغَيِّر الـ output |
| Test يَستَخدِم `std::random_device` لِـ «coverage» | seed parameterized: `TEST_P(Algo, Seed42), TEST_P(Algo, Seed1337)` | seed عَشوائيّ = الـ test يَفشَل مَرَّة في 100 run بِلا تَفسير |

#### Pattern Reference (لِلتَقليد)

- **RNG by reference**: `@/home/yoga/FULL/m13/core_cpp/src/sim/sensor_models/imu_model.cpp:11-39` — `std::mt19937_64& rng` يُمَرَّر بِالـ reference، الـ caller يَملِك الـ seed، الـ tests تَستَخدِم seed=42 ثابِت
- **Sim time للـ control flow**: `@/home/yoga/FULL/m13/core_cpp/src/sim/closed_loop_runner.cpp:51-56` — `sim_.time()` يَتَقَدَّم بِـ `dt` deterministic. `chrono::steady_clock::now()` (سَطر 46-47) يُستَخدَم لِـ `step_micros_` diagnostic فَقَط
- **FP determinism flags**: `core_cpp/CMakeLists.txt` + `embedded/build-micoair-host/.../flags.make` — flags مَوجودَة في كُلّ target حالياً
- **Replay determinism**: `@/home/yoga/FULL/m13/tools/mcap_replay_audit.py` + 11 replay tests + 91 MCAP regression (R5.13.12) — round-trip SHA-256 audit
- **Seed-dependent test**: `@/home/yoga/FULL/m13/core_cpp/src/sim/sensor_models/imu_model.cpp:31-34` — تَعليق صَريح يَشرَح لِماذا الـ gyro-before-accel order مَحفوظ «to keep seed-dependent regression test bit-identical»

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim}/` flight_essential + flight_optional
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/` (كُلّ ما يَطير)
- `py_glue/m13_py/server/{sim_runner,gnc_factories,burn,missions}.py` (DAL B+ — وَإن كانَت Python، الـ factory + RNG construction)
- `web/public/wasm/` (الـ WASM يَجِب أن يَكون deterministic مُقابِل host)
- **Tests** كُلّها (`core_cpp/tests/`، `py_glue/tests/`، `web/tests/unit/`، `embedded/tests/`) — seed ثابِت إلزاميّ

لا تَنطَبِق على:
- **DAL D modules** (UI animations، dashboard rendering، theming) — wall clock مَسموح، RNG mockable
- **Host-side stochastic campaigns** (`POST /api/runs/montecarlo`) — تَستَخدِم RNG بِالتَصميم لِـ exploration؛ الـ seed مَكشوف + reproducible run
- **Bridge/WS relay** (`bridge_daemon.cpp`، `ws_relay.cpp`) — DAL C، الـ wall clock مَسموح لِـ network timeouts (لَيس flight decisions)
- **Performance benchmarks** (`bench/`) — يَقيسون wall time بِالتَصميم

#### Enforcement (حاجب آلياً في CI)

- **CI gate جَديد** `tools/check_determinism.py`:
  1. grep `std::random_device` + `default_random_engine` + `rand\(\)` في `core_cpp/src/{nav,gnc,dynamics,estimator,sim}/` + `embedded/drivers/` + `embedded/runtime/` → fail
  2. grep `chrono::system_clock` + `time\(NULL\)` + `gettimeofday` في hot-path files → fail (allow-list لِلـ diagnostic files مَوجود)
  3. grep `-Ofast` + `-ffast-math` + `-funsafe-math-optimizations` في الـ CMakeLists + flags.make → fail
  4. grep `static\s+\w+\s+\w+\s*=` (mutable static) في `core_cpp/src/{nav,gnc,dynamics}/` → fail (allow-list لِلـ `static constexpr` مَوجود)
- **CI gate جَديد** `tools/check_test_determinism.py`:
  1. grep `random_device` في كُلّ `tests/` → fail
  2. grep `EXPECT_LT.*chrono` + `EXPECT_GT.*chrono` (wall-clock assertions) → fail (use mocked clock)
  3. Hypothesis profiles يَجِب أن تَستَخدِم seed param (لَيس default)
- **Reproducible build gate** `tools/check_reproducible_firmware.py`:
  1. `SOURCE_DATE_EPOCH` مُدخل صريح ومُتطابق بين cache والبيئة في كل
     استدعاء للـ firmware CMake؛ الاستدعاء اليدوي الناقص يفشل بصوت مرتفع.
  2. مسارات البناء الإنتاجية تعطل ccache وتثبت locale/timezone وتزيل هوية
     مساري source/build من مخرجات المترجم.
  3. تُحلّ مهمة MCU فعلية (`EKF15 + LQR`) وتُبنى صورة `pixhawk-6x`
     `mission_firmware` مرتين في شجرتين معزولتين.
  4. المقارنة byte-for-byte وSHA-256؛ اختلاف بايت واحد، artifact فارغ،
     preflight masquerade، أو فقدان عقد المدخل الزمني يسقط CI.
  5. البوابة حاجبة في job مستقل، واختبارات Rule #59 تغطي النجاح والفشل
     والمدخلات الحدّية وانجراف عقد المصدر.
- **TSan integration**: `/tsan` slash command مَوجود بِالفِعل — يُشَغَّل في CI nightly عَلى الـ closed-loop runner لِكَشف race conditions
- **MOCK_DEBT entry** — `nondeterminism_waiver` kind لِأَيّ استِثناء (e.g. legacy `static` variable لَم يُهَجَّر بَعد) مَع `remove_by_session`

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#20** Determinism | هَل نَفس الـ input يُعطي نَفس الـ output؟ | كُلّ run (foundation guarantee) |
| **#12** Adversarial | هَل الكود يَنجو مِن input سَيِّئ؟ | عِندَ NaN/Inf/zero |
| **#13** Fail-Loud | لَو فَشِل، هَل يَتَكَلَّم بِصَوت عالٍ؟ | عِندَ exception |
| **#19** Industry Benchmark | هَل الرياضيَّات صَحيحَة؟ | قَبل الـ design |

الأَربَعَة مَعاً = «الكود deterministic + يَنجو + يَتَكَلَّم + يُطابِق الصِناعَة».

#### F16 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F16 | Hidden non-determinism (RNG seed مَخفِيّ، wall clock في control flow، static mutable state، fast-math، thread-order dependency — الـ run #1 ≠ run #2 صامِتاً، bug hunt مُستَحيل، parity tests تَفشَل sporadically، CI flaky) | Rule #20 `check_determinism.py` (`std::random_device` + `chrono::system_clock` + `-Ofast` في hot paths) + `check_test_determinism.py` (`random_device` في tests) + `check_reproducible_firmware.py` (SOURCE_DATE_EPOCH + SHA-256 round-trip) + TSan nightly + `MOCK_DEBT.yaml::nondeterminism_waiver` لِلـ legacy debt |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-20` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
