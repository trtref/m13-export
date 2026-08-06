> Rule #42 — Forbidden Standard Library in DAL ≥ B (JSF-AV §4.5.1 AV 16-25)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #42 — Forbidden Standard Library in DAL ≥ B (JSF-AV §4.5.1 AV 16-25)

> أُسِّسَت **2026-06-02** بَعد مُراجَعَة JSF-AV §4.5 Libraries + §4.5.1 Standard Libraries (AV Rule 16 + AV Rules 17-25، https://www.stroustrup.com/JSF-AV-rules.pdf). النِظام أَخَذَ مِن JSF-AV قَواعِد §4.13.4/4.16/4.22/4.23/4.24/4.26/4.27/4.28 (Rules #26، #27، #28، #30، #39، #40)، لَكِنّ **§4.5.1 — حَظر دَوالّ المَكتَبَة القياسيَّة الَّتي يُعرَف عَنها أنّها locale-specific أَو unspecified أَو undefined أَو implementation-defined — بَقِيَ غَير مُؤَسَّس كَقاعِدَة مُستَقِلَّة**.
>
> المَفهوم **مُلامَس لا مَفروض**: #13 يَمنَع silent failure (`abort()`/`exit()` يَكسِره صامِتاً)، #20 يَمنَع wall clock في control flow (`time.h` يُمَثِّله جُزئياً)، #26 يَمنَع unbounded execution (`setjmp`/`longjmp` يَكسِره)، #33 يَفرِض structured logging (`stdio.h` يَنافِسه). لَكِنّ **لا rule واحِدَة تَحظُر هذه الـ APIs بِالاسم** — كُلّ rule تَحرُس جُزءاً، وَ بَنداً واحِداً مَحظوراً (مَثَلاً `atoi("abc") → 0`) يَمُرّ بَين الجَميع.
>
> الـ audit الفِعليّ (2026-06-02): الـ codebase **مُلتَزِم بِـ ~95% ضِمنياً**: 0 `setjmp`/`longjmp` في JIHAD code، 0 `offsetof`/`setlocale`، 0 `atoi`/`atof` في `core_cpp/src/`، 0 `signal()` في `core_cpp/src/` (موجود فَقَط في `apps/bridge_daemon` لِـ graceful shutdown). الـ violations الحَقيقيَّة: **6 `fprintf(stderr)` في `embedded/runtime/flight_tasks.cpp` + `embedded/rt/freertos/freertos_scheduler.cpp`** (boot-init error reporting) + `errno` في POSIX wrappers (`posix_scheduler.cpp` — mandatory). القاعِدَة تُحَوِّل الالتِزام الضِمنيّ إلى gate صَريح + allow-list مُسَجَّلَة.

#### القاعِدَة في سَطر واحِد

> **«في كود DAL ≥ B (flight_essential + flight_optional + `py_glue/m13_py/server/` DAL A/B endpoints): ممنوع استِخدام 10 مَجموعات مِن دَوالّ المَكتَبَة القياسيَّة الَّتي JSF-AV §4.5.1 يَحظُرها لِأنّها locale-specific / unspecified / undefined / implementation-defined / async-signal-unsafe / silent-failure-prone. كُلّ بَند مَحظور لَه بَديل مُحَدَّد في النِظام (e.g. `printf` → `structured_logger.info(event_type=..., payload={...})`، `atoi` → `std::from_chars` / Pydantic، `abort/exit` → `audit_log + return FAILED`، `time(NULL)` → `sim_clock.now_us()`). الاستِثناءات تُسَجَّل بِالاسم في `docs/system/STDLIB_ALLOW_LIST.yaml` مَع justification + DAL + `remove_by_session` لَو مُؤَقَّتَة.»**

#### الـ 10 المَحظورات الإلزاميَّة (مُطابِقَة لِـ AV 17-25 + توسيع `stdio.h`)

| # | المَحظور | AV | السَبَب الجَذريّ | البَديل في JIHAD |
|---|---|---|---|---|
| 1 | `errno` + `<errno.h>` / `<cerrno>` | 17 | global mutable عَبر threads — race condition + state خفيّ يَكسِر Rule #20 (hidden state) + #13 (لَو ما فُحِصَ صَح، الـ error يَضيع) | `std::expected<T, E>` (C++23) أَو error-enum return، أَو `JIHAD_ASSERT` لِلـ programming errors |
| 2 | `offsetof` + `<stddef.h>` macro | 18 | layout الـ struct implementation-defined، يَكسِر #21 (host vs ARM يَحسِبانها مُختَلِف) | `static_assert(offsetof(...) == N)` لِلـ wire formats مَع explicit byte-by-byte serialisation |
| 3 | `<locale.h>` / `<clocale>` / `setlocale` | 19 | يُغَيِّر سُلوك `printf`، `scanf`، `strcmp` بِناءً على إعدادات المُستَخدِم — يَكسِر #20 (نَفس الكود → سُلوك مُختَلِف عَبر منصَّات) | C locale ضِمنيّ كافٍ — لا تَخصيص ضِروريّ في flight code |
| 4 | `<setjmp.h>` / `<csetjmp>` / `setjmp` / `longjmp` | 20 | يَقفِز فَوق stack بِلا cleanup → يَكسِر RAII destructors، `JIHAD_ASSERT` traps، Rule #26 WCET غَير مَحدود | error-code return + structured rollback، أَو `std::expected` |
| 5 | `<signal.h>` / `<csignal>` / `signal` / `raise` / `sigaction` | 21 | async control flow في أَيّ وَقت → يَكسِر #20 (non-deterministic) + Rule #26 (unbounded interruption) | sigterm handler في `apps/bridge_daemon` فَقَط (allow-listed) — لا signals داخِل flight binary |
| 6 | `<stdio.h>` / `<cstdio>` (`printf`, `fprintf`, `sprintf`, `scanf`, `fopen`, `fclose`, إلخ) | 22 | free-text بِدون structure، unbuffered، wall-clock timestamps ضِمنيَّة، يُنافِس Rule #33 structured logger | `structured_logger.{info,warn,error}(event_type=..., payload={...})` — Rule #33 |
| 7 | `atof` / `atoi` / `atol` / `atoll` | 23 | يُرجِع 0 بِصَمت عِندَ فَشَل التَحويل (`atoi("abc") == 0`) — يَكسِر #13 (silent fallback). + لا حُدود range checking | C++: `std::from_chars` (C++17، يَرجِع `std::from_chars_result` مَع `errc`). Python: Pydantic parsing مَع `extra="forbid"` |
| 8 | `abort` / `exit` / `_Exit` / `quick_exit` / `getenv` / `setenv` / `system` | 24 | `abort/exit` ⇒ إنهاء صامِت بِلا audit (يَكسِر #13)؛ `getenv/setenv` ⇒ runtime config drift (يَكسِر #20)؛ `system()` ⇒ shell command = catastrophic security + DAL A blocker | `audit_log + raise/return FAILED` بَدَل `abort/exit`. `JIHAD_*` env vars عَبر allow-list فَقَط. `subprocess.run([...])` بِـ explicit argv بَدَل `system()` |
| 9 | `<time.h>` / `<ctime>` (`time`, `gmtime`, `mktime`, `localtime`, `ctime`, `difftime`, `gettimeofday`) | 25 | wall clock يَتَأَثَّر بِـ NTP/DST/timezone — يَكسِر Rule #20 (نَفس الـ run يُنتِج output مُختَلِف). + `localtime` غَير thread-safe | `sim_clock.now_us()` (deterministic، يَتَقَدَّم بِـ dt ثابِت)، أَو `chrono::steady_clock` لِلـ **diagnostics فَقَط** (لَيس control flow) — اِنظُر Rule #20 شَرط #2 |
| 10 | `unsafe stdio` (`gets`, `sprintf` بِلا حَدّ، `strcpy`, `strcat`) | (مُكَمِّل لِـ AV 22) | buffer overflow معروف — يَكسِر #28 (type safety) + memory corruption | `std::span` + `snprintf(buf, sizeof(buf), ...)` ضِمن allow-list (bounded) أَو `std::string` C++ |

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك | البَند |
|---|---|---|
| C++ في scope (اِنظُر §Scope) | لا `#include` لِأَيّ مِن الـ 10 headers أَعلاه، وَ لا استِدعاء لِأَيّ مِن الـ ~30 الدالَّة المَحظورَة، إلّا عَبر entry صَريح في `STDLIB_ALLOW_LIST.yaml` | AV 16 + AV 17-25 |
| Python في `py_glue/m13_py/server/` (DAL A/B) | لا `print()` (Rule #33)، لا `os.system()` (يَستَخدِم `subprocess.run([...])` مَع explicit argv)، لا `os.environ.get(...)` لِمُتَغَيِّر لا يَبدَأ بِـ `JIHAD_*` (naming convention)، `time.time()`/`datetime.now()` فَقَط في audit/timestamp paths (لَيس control flow) | AV 16 + AV 21 + AV 22 + AV 24 |
| استِخدام مُبَرَّر (POSIX layer، embedded HAL، boot diagnostics) | entry إلزاميّ في `docs/system/STDLIB_ALLOW_LIST.yaml` مَع: (أ) `file:` path، (ب) `function/header:` المُسَتَخدَم، (ج) `dal:` المُسَتَوى، (د) `justification:` السَبَب (1-3 جُمَل)، (ه) `remove_by_session: J-RX.Y.Z` لَو مُؤَقَّت أَو `permanent: true` مَع DAL B+ reviewer signoff لَو دائِم | AV 7 (exception with documentation) |
| ادّعاء «session complete» يَلمِس scope | الـ closure note يُؤَكِّد: «بَحَثتُ بِـ `tools/check_forbidden_stdlib.py` → 0 violations جَديدَة، أَو N violations مُسَجَّلَة في `STDLIB_ALLOW_LIST.yaml` مَع justification» | AV 6 + Rule #11 |

#### أَنماط مَحظورَة ✗ / مَسموحَة ✓

```cpp
// ✗ atoi — silent fail (يَرجِع 0 لِأَيّ string غَير صالِح)
double launch_pitch = std::atoi(user_input);
// لَو user_input = "abc" → launch_pitch = 0.0 → الصاروخ عَموديّ بِصَمت!

// ✓ std::from_chars — error-explicit
int value = 0;
auto [ptr, ec] = std::from_chars(user_input, user_input + len, value);
if (ec != std::errc{}) {
    return tl::unexpected(ParseError::InvalidInteger);
}

// ✗ setjmp/longjmp — يَكسِر RAII + Rule #26
jmp_buf env;
if (setjmp(env) == 0) {
    auto guard = std::lock_guard(mtx);  // ← destructor ما يَعمَل
    do_thing();
    longjmp(env, 1);  // ← stack unwinding بِلا cleanup
}

// ✓ structured rollback
{
    auto guard = std::lock_guard(mtx);
    if (auto result = do_thing(); !result) {
        return result.error();  // ← RAII يَعمَل، Rule #13 يُحتَرَم
    }
}

// ✗ abort() — silent termination، لا audit
void on_error() { std::abort(); }

// ✓ audit + propagate (Rule #13)
void on_error(const ErrorContext& ctx) {
    audit_log(EventType::FATAL_ERROR, ctx);
    throw FlightAbortError(ctx);  // host: caught at task boundary → FAILED
}                                  // ARM: JIHAD_ASSERT → __builtin_trap → watchdog → safe state

// ✗ time(NULL) في control flow — يَكسِر Rule #20
if (std::time(nullptr) - last_update > 1) {  // ← wall clock!
    reset_filter();
}

// ✓ sim clock في control flow
if (ctx.sim_time_us - last_update_us > kResetIntervalUs) {
    reset_filter();
    last_update_us = ctx.sim_time_us;
}

// ✗ printf — free-text، لا event_type، لا correlation_id
std::printf("EKF rejected chi2=%f\n", chi2);

// ✓ structured_logger (Rule #33)
kLog.warn(obs::EventType::InnovationRejected, ctx.sim_time_us, ctx.correlation_id,
          {{"chi2", chi2}, {"threshold_3sigma", kInnovationChi2Threshold_6dof}});
```

```python
# ✗ os.environ.get بِلا allow-list
debug_mode = os.environ.get("DEBUG_MODE", "0") == "1"  # ← أَيّ var name

# ✓ JIHAD_* naming convention + allow-list في STDLIB_ALLOW_LIST.yaml
FLIGHT_MODE = os.environ.get("JIHAD_PARAMETERS_FLIGHT_MODE", "0") == "1"

# ✗ atoi-style silent parse
value = int(user_input) if user_input else 0  # ← ValueError silently ignored?

# ✓ Pydantic مَع explicit validation
class Config(BaseModel):
    value: int = Field(..., ge=0, le=100)
# الـ caller: Config.model_validate({"value": user_input}) — يَرفَع ValidationError صَريحَة

# ✗ print() في flight code
print(f"Built partition for {board}")  # ← partition_builder.py:394 — F27 violation

# ✓ structured logger
logger.info(event_type=EventType.PARTITION_BUILT,
            payload={"board": board, "size_bytes": partition.size})
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `std::fprintf(stderr, "[runtime] failed ...")` | `kLog.error(EventType::INIT_FAILED, ...)` | free-text لا يَدخُل MCAP، لا يُحَلَّل آلياً، يَكسِر #33 |
| `atoi(argv[1])` في CLI tool | `std::from_chars` + explicit error | atoi("abc") = 0 silently — لَو الـ CLI tool في DAL B path = kill switch |
| `std::abort()` على fatal error | `audit_log + JIHAD_ASSERT_FAIL` (يَستَخدِم `__builtin_trap` على ARM، exception على host) | abort = silent termination، لا audit، لا diagnostic |
| `std::time(nullptr)` في `if/while` condition | `ctx.sim_time_us` (deterministic) | wall clock يَتَأَثَّر بِـ NTP — يَكسِر #20 |
| `getenv("MY_FLAG")` بِدون `JIHAD_*` prefix | allow-list في `STDLIB_ALLOW_LIST.yaml` + `JIHAD_*` naming | runtime config drift، لا audit، يَكسِر #20 + #14 |
| `setjmp/longjmp` لِـ "error handling" | `std::expected` / `tl::expected` / error enum + early return | يَكسِر RAII، Rule #26 unbounded execution |
| `signal(SIGINT, handler)` في core_cpp/src | في `apps/` فَقَط (DAL C، allow-listed) | async interruption يَكسِر #20 + #26 |
| `errno` فَحص بَعد POSIX call | في allow-list `posix_scheduler.cpp` + `embedded/linux/` فَقَط | mandatory لِـ POSIX layer لَكِنّ يَجِب أن يَكون مَحصور |

#### Pattern Reference (لِلتَقليد + الـ allow-list الحاليَّة)

**`STDLIB_ALLOW_LIST.yaml` المُقتَرَحَة (founding entries)**:

```yaml
# docs/system/STDLIB_ALLOW_LIST.yaml
# Each entry MUST justify (a) why the forbidden API is needed,
# (b) why no alternative works, (c) DAL impact assessment.

allow_list:
  # POSIX layer — errno is mandatory for pthread_*, mlockall, sched_setscheduler
  - file: core_cpp/src/rt/posix_scheduler.cpp
    forbidden: errno
    dal: B
    justification: |
      POSIX system calls (pthread_setschedparam, mlockall, prctl) report errors
      exclusively via errno. The scheduler must inspect errno immediately after
      each call to fall back gracefully (graceful_degradation pattern in §file).
      No alternative POSIX API exists.
    permanent: true

  - file: embedded/linux/linux_can.cpp
    forbidden: errno
    dal: B
    justification: SocketCAN read()/write() error reporting via errno (Linux ABI).
    permanent: true

  - file: embedded/linux/linux_serial.cpp
    forbidden: errno
    dal: B
    justification: termios + read()/write() error reporting via errno.
    permanent: true

  # heap_guard — std::abort in JIHAD_HEAP_CHECK_STRICT debug mode only
  - file: core_cpp/src/rt/heap_guard.cpp
    forbidden: std::abort
    dal: B
    justification: |
      Heap violation in strict debug mode is a programming error that must
      terminate immediately to preserve the violation context for the debugger.
      Guarded by `#if defined(JIHAD_HEAP_CHECK_STRICT)` — never compiled into
      production flight binary. Mirror of Rule #12 JIHAD_ASSERT pattern.
    permanent: true

  # bridge_daemon — signal() for graceful shutdown (ground-side, DAL C)
  - file: apps/bridge_daemon/main.cpp
    forbidden: signal
    dal: C
    justification: |
      SIGINT/SIGTERM handler for graceful WS shutdown. apps/bridge_daemon is
      ground-side daemon (DAL C), not flight binary. Pattern: set atomic flag,
      main loop polls and drains.
    permanent: true

  # snprintf — bounded format string for embedded diagnostic messages
  - file: embedded/runtime/bit.cpp
    forbidden: std::snprintf
    dal: B
    justification: |
      Built-in test result messages are written into fixed-size buffers
      (sizeof(result.detail) = 64 bytes). snprintf with explicit buffer size
      is the only bounded-output formatter in the standard. The unbounded
      `sprintf` variant remains forbidden.
    permanent: true

  - file: embedded/runtime/wcet_monitor.cpp
    forbidden: std::snprintf
    dal: B
    justification: WCET violation reason strings into fixed reason buffer (kReasonCap).
    permanent: true

  # fprintf — boot-init diagnostics (temporary, migrating to structured_logger)
  - file: embedded/runtime/flight_tasks.cpp
    forbidden: std::fprintf
    dal: B
    justification: Boot-init error reporting before structured_logger ready. Migrating to logger.
    remove_by_session: J-R7.33.4  # bundled with Rule #33 sweep

  - file: embedded/rt/freertos/freertos_scheduler.cpp
    forbidden: std::fprintf
    dal: B
    justification: Scheduler add_task/start error reporting before logger ready. Migrating.
    remove_by_session: J-R7.33.4

  # Python: time.time() for audit timestamps (NOT control flow)
  - file: py_glue/m13_py/server/burn.py
    forbidden: time.time
    dal: A
    lines: [683, 748, 788, 1087]
    justification: |
      Audit timestamps (started_at, finished_at, signed_at) record real-world
      wall-clock for compliance log — not control flow. Determinism (Rule #20)
      protects sim_time_us; audit timestamps are externally observable events
      and MUST be wall-clock.
    permanent: true

  # Python: os.environ.get for JIHAD_* config (allow-listed by prefix)
  - prefix_pattern: "JIHAD_*"
    files:
      - py_glue/m13_py/server/audit.py        # JIHAD_AUDIT_SIGNING_KEY
      - py_glue/m13_py/server/hw_build.py     # JIHAD_AUDIT_SIGNING_KEY
      - py_glue/m13_py/server/hardware.py     # JIHAD_HW_MOCK_OPT_IN
      - py_glue/m13_py/server/verify.py       # JIHAD_SANITIZER_*
      - py_glue/m13_py/server/parameters.py   # JIHAD_PARAMETERS_FLIGHT_MODE
      - py_glue/m13_py/server/cert_pack.py
      - py_glue/m13_py/server/mcap_archive.py
      - py_glue/m13_py/server/firmware_upload.py
      - py_glue/m13_py/server/foxglove_mdb.py
      - py_glue/m13_py/server/flight_state.py
      - py_glue/m13_py/server/bench/bench_common.py
    forbidden: os.environ.get
    dal: A-B
    justification: |
      Configuration via JIHAD_* env vars is the explicit interface to operator
      knobs that vary per deployment (signing key, mock mode opt-in, sanitizer
      command). Naming convention `JIHAD_*` enforced by gate — any other prefix
      is rejected.
    permanent: true
```

**Anchors**:
- POSIX wrappers: `@/home/yoga/FULL/m13/core_cpp/src/rt/posix_scheduler.cpp:47` (errno include + usage)
- Heap guard pattern: `@/home/yoga/FULL/m13/core_cpp/src/rt/heap_guard.cpp:64-67` (std::abort in strict mode)
- Bridge daemon: `@/home/yoga/FULL/m13/apps/bridge_daemon/main.cpp:129-130` (signal handlers)
- Structured logger replacement: Rule #33 §Pattern Reference

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math,bridge}/` flight_essential + flight_optional (DAL ≥ B)
- `core_cpp/src/rt/` (heap_guard، posix_scheduler — مَع allow-list entries)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/bootloader/`، `embedded/fc_stub/`
- `embedded/linux/` و `embedded/{stm32,rpi,px4}/` HAL factories (مَع allow-list entries لِـ POSIX/Linux ABI)
- `py_glue/m13_py/server/*.py` (DAL A/B endpoints + factories، خاصَّةً `burn.py`، `missions.py`، `audit.py`، `security.py`، `gnc_factories.py`)
- `py_glue/bindings/jihad_py_module.cpp` (pybind C++ side)

لا تَنطَبِق على:
- **`apps/`** (DAL C/D) — CLI tools (`fleet_runner`، `parity_runner`، `bridge_daemon`): `atoi`/`atof` لِـ CLI parsing مَسموح، `exit()` لِـ error path مَسموح، `signal()` لِـ daemon shutdown مَسموح
- **`tools/*.py`** — `print()` مَسموح لِلـ user-facing output
- **`tests/`** — كُلّ الـ scope: debugging output + `random_device` + test fixtures مَسموحَة (Rule #20/#33 يَستَثنيها أَيضاً)
- **Vendor `_deps/`** — nlohmann json، googletest، Eigen، FreeRTOS، pybind11 (خارِج JIHAD code)
- **Generated code** — `*_generated.{py,hpp,ts,cpp}` (codegen template يَتبَع الـ rule في الـ output)
- **`web/src/`** — DAL D، `console.log` في dev mode مَسموح (يُحذَف في production build)

#### Enforcement (مُجَدوَل J-R7.43.1 .. J-R7.43.3)

- **J-R7.43.1** (~2h): `docs/system/STDLIB_ALLOW_LIST.yaml` populated بِالـ founding entries أَعلاه + schema validation script
- **J-R7.43.2** (~3h): `tools/check_forbidden_stdlib.py`:
  1. **C++ scan** — grep `#include\s*[<"](errno|cerrno|setjmp|csetjmp|signal|csignal|locale|clocale|stdio|cstdio|time|ctime)\.h?[>"]` + grep `\b(setjmp|longjmp|signal|raise|atoi|atof|atol|abort|exit|getenv|system|time|gmtime|localtime|mktime|printf|fprintf|sprintf|scanf|errno|offsetof|setlocale)\s*\(` في الـ scope
  2. **Python scan** — AST parse: `print()` calls (Rule #33 cross-reference)، `os.system()` calls، `os.environ.get(name)` حَيث `name` لا يَبدَأ بِـ `JIHAD_`
  3. لِكُلّ hit: تَحَقَّق مِن `STDLIB_ALLOW_LIST.yaml` entry — لَو غَير مَوجود → blocker
  4. Allow-list entries مَع `remove_by_session` المُنتَهيَة → blocker (Rule #11 cross-reference)
- **J-R7.43.3** (~1h): wire الـ gate في `.github/workflows/test.yml` كَ blocking + توثيق في `docs/system/CI_GATES.md`
- **Sweep المُؤَجَّل**: `fprintf(stderr)` × 6 instances في `flight_tasks.cpp` + `freertos_scheduler.cpp` → `structured_logger.error` ضِمن **J-R7.33.4** (Rule #33 enforcement)، لَيس session مُسَتَقِلَّة

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #42 |
|---|---|
| **#13** Fail-Loud | #42 يَسُدّ silent-failure backdoors في الـ stdlib: `atoi("abc") = 0`، `abort()` بِلا audit، `errno` مُخفيّ |
| **#20** Determinism | #42 يُكَمِّل: `time.h` ban (#42) + `chrono::system_clock` ban (#20) = لا wall clock في control flow. `signal.h` ban = لا async control flow |
| **#26** Real-Time Bounded | #42 يَسُدّ مَنفَذ `setjmp/longjmp` (يَكسِر RAII + unbounded stack unwinding) — كانَ غَير مُغَطّى صَريحاً في #26 |
| **#33** Observability | #42 يَحظُر `printf` family + `cout`/`cerr` (الـ stdio C-style)، #33 يَحظُر `print()` Python + يَفرِض structured logger — مَعاً تَسُدّان free-text logging |
| **#21** Portability | #42 يَحظُر `setlocale` (الَّذي يَكسِر portability بَين locales) + `offsetof` (implementation-defined layout) |
| **#28** Type Safety | #42 يَحظُر `atoi`/`atof` (silent narrowing مِن string)، #28 يَحظُر narrowing بَين numeric types — مَعاً يَفرِضان explicit conversion |
| **#7** Mock Debt | #42 يُضيف kind جَديد `forbidden_stdlib_waiver` لِلـ allow-list entries المُؤَقَّتَة (بَدَل `permanent: true`) |

#### F37 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F37 | Forbidden stdlib leak (دالَّة مَكتَبَة قياسيَّة مَحظورَة في JSF-AV §4.5.1 تَتَسَلَّل إلى DAL ≥ B path بِلا allow-list — `atoi("abc")` يَرجِع 0 بِصَمت فَيُعَدّ input صالِح، `abort()` يُنهي البَرنامج بِلا audit، `time(NULL)` في control flow يَكسِر replay determinism، `setjmp/longjmp` يَقفِز فَوق RAII destructors، `signal()` async handler يَكسِر temporal determinism، `printf` يُنتِج free-text لا يَدخُل MCAP، `getenv("DEBUG")` يُغَيِّر سُلوك الكود وقت التَشغيل — كُلّ واحِدَة تَهدِم rule قائِمَة بِالصَمت + لا rule واحِدَة كانَت تَحظُرها بِالاسم) | Rule #42 `tools/check_forbidden_stdlib.py` (C++ AST grep + Python AST parse على scope DAL ≥ B) + `docs/system/STDLIB_ALLOW_LIST.yaml` (justified exceptions مَع DAL + remove_by_session) + `JIHAD_*` env var naming convention + cross-reference Rules #13/#20/#26/#33 (الـ 10 المَحظورات تَخدِم الـ 4 قَواعِد مَعاً) + sweep مُجَدوَل في J-R7.33.4 (الـ 6 fprintf instances) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-42` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
