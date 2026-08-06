> Rule #33 — Observability & Structured Logging Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #33 — Observability & Structured Logging Discipline

> أُسِّسَت **2026-05-24** بَعد سُؤال المُستَخدِم في session J-R7.33.1. الـ audit كَشَفَ أنّ المَفهوم مَوجود ضِمنياً (`logger = logging.getLogger(__name__)` في ~15 ملَفّ، 91 MCAP regression files في R5.13.12) لَكِنّ **بِلا schema مُوَحَّدَة** + **بِلا CI gate**: `partition_builder.py:394, 418` يَستَخدِم `print()` مُباشَرَةً (drift صَريح)، 0 hits لِـ `TelemetrySchema`/`LogEntry` struct، الـ logs free-text لا تُمكِن analytics آليّ. النَتيجَة: post-flight analysis = grep يَدَوِيّ عَبر 91 ملَفّ.
>
> Rule #13 يَحرُس: **«هَل الفَشَل يَخرُج بِصَوت؟»** (audit + propagate). Rule #20 يَحرُس: **«هَل نَفس inputs تُنتِج نَفس outputs (وَنَفس logs) عَبر runs؟»**. **Rule #33 يَحرُس: «هَل صَوت الفَشَل قابِل لِلتَحليل آلياً؟»** — هَل الـ logs structured (جَدوَل Excel) أَم free-text (مُلاحَظات بِاليَد)؟ هَل الـ post-flight analyst يَستَطيع جَلب «كُلّ rejections حَيث chi2 > 20 في mission 42» في أَمر واحِد، أَم يَحتاج يَومَيْن مِن الـ grep؟

#### القاعِدَة في سَطر واحِد

> **«كُلّ log entry في DAL ≥ B يَكون structured (JSON Lines أَو protobuf)، يَحوي 6 حُقول إلزاميَّة: `timestamp_us` (sim time لَيس wall — Rule #20)، `correlation_id` (mission_id + tick)، `level` (ERROR/WARN/INFO/DEBUG)، `component` (hierarchical: `nav.ekf15`)، `event_type` (enum مُحَدَّد)، `payload` (structured dict، لَيس free-text). `print()`/`std::cout`/`std::cerr` مَمنوع خارِج CLI tools. الـ log volume بِـ budget مَحدود في `LOG_VOLUME_BUDGET.yaml`. wall clock timestamps مَمنوعَة في control flow logs (تَكسِر replay determinism Rule #20).»**

#### الـ 6 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Log call في DAL ≥ B | يَستَخدِم `StructuredLogger` (Python) / `jihad::observability::Logger` (C++)، لا `logging.getLogger().info(f"...")` مُباشَرَةً. كُلّ call يَحوي الـ 6 حُقول الإلزاميَّة (timestamp_us + correlation_id + level + component + event_type + payload) |
| `print()` / `std::cout` / `std::cerr` / `console.log` | **مَمنوع** في كُلّ ما يُعتَبَر flight code: `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,bridge}/` + `embedded/{drivers,runtime,rt}/` + `py_glue/m13_py/server/`. مَسموح فَقَط في `tools/*.py` (CLI interactive) + tests + Vue dev mode (يُحذَف في production build) |
| Timestamps في control flow logs | يَستَخدِم `ctx.sim_time_us` (مُتَزامِن مَع الـ tick clock)، **مَمنوع** `datetime.now()` / `time()` / `chrono::system_clock::now()` لِأنّها تَكسِر replay determinism (Rule #20 شَرط #2). الـ wall clock مَسموح فَقَط في diagnostic logs خارج الـ flight loop (e.g. server startup) |
| `event_type` | يَكون member في `EventType` enum مُحَدَّدَة في `shared/observability/event_taxonomy.py` (+ مُقابِل C++). الـ enum يَنمو عَبر PRs، لا strings ad-hoc. تَوثيق كُلّ event في `docs/system/LOG_EVENT_TAXONOMY.md` (متى يُستَخدَم + الـ payload schema) |
| `payload` | structured dict (Python) / struct (C++)، لَيس string concatenation. كُلّ مِفتاح في الـ payload يَحمِل unit suffix (Rule #25): `{"chi2": ..., "threshold_3sigma": ..., "altitude_m": ..., "velocity_m_s": ...}`. **مَمنوع** `f"chi2={chi2} threshold={t}"` |
| Log volume في hot path | لِكُلّ component، budget مَنشور في `docs/system/LOG_VOLUME_BUDGET.yaml` (logs/second per level). الـ tick loop يَستَخدِم sampled logging (`if tick_count % N == 0`) أَو rate-limited logger. CI gate `tools/check_log_volume_budget.py` يَفحَص الـ replay يَنتِج ≤ budget |

#### الـ 6 الحُقول الإلزاميَّة (Schema)

| الحَقل | النَوع | المَعنى | مِثال |
|---|---|---|---|
| `timestamp_us` | `int64` | sim time بِالميكروثانيَة (مِن `ctx.sim_time_us`) | `23394000` (tick 23.394 sec) |
| `correlation_id` | `string` | `<mission_id>_tick_<NNNN>` لِرَبط كُلّ logs لِنَفس الـ run | `"mission_42_tick_1247"` |
| `level` | `enum` | `ERROR` / `WARN` / `INFO` / `DEBUG` | `"WARN"` |
| `component` | `string` | hierarchical dotted name (`<area>.<module>[.<submodule>]`) | `"nav.ekf15"` / `"embedded.drivers.imu.bmi088"` |
| `event_type` | `enum` (`EventType`) | نَوع الحَدَث المُحَدَّد سَلَفاً | `"innovation_rejected"` / `"stage_separation"` / `"sensor_timeout"` |
| `payload` | `dict[str, JSON]` | البَيانات الفِعليَّة، كُلّ مِفتاح بِـ unit suffix (Rule #25) | `{"chi2": 18.5, "threshold_3sigma": 16.27, "sensor_id": "gps_1"}` |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: print() / std::cout في flight code (الـ smoking gun الحاليّ)
# py_glue/m13_py/server/partition_builder.py:394 الحاليّ
print(f"Built partition for {board}")  # ← يَكسِر post-flight analyzability

# ❌ النَمَط 2: free-text message بِلا structure
logger.warning(f"chi2 too high: {chi2}")  # ← لا event_type، لا payload structured
# الـ post-flight analyst لا يَستَطيع: jq 'select(.payload.chi2 > 20)'

# ❌ النَمَط 3: wall clock timestamp في control flow log
logger.error(f"sensor failed at {datetime.now()}")  # ← يَكسِر Rule #20 replay determinism

# ❌ النَمَط 4: log volume غَير مَحدود في tick loop
def tick(ctx):
    logger.debug(f"tick started at {ctx.sim_time_us}")  # ← 1000 logs/sec
    for sensor in sensors:
        logger.debug(f"reading {sensor.id}")  # ← 6000 logs/sec → ملَفّ GB في دَقائِق
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: StructuredLogger بِالـ 6 حُقول الإلزاميَّة
from jihad.observability import StructuredLogger, EventType

logger = StructuredLogger(component="nav.ekf15")

def update_filter(measurement, ctx: RunContext):
    chi2 = compute_chi2(measurement)
    if chi2 > kInnovationChi2Threshold_6dof:  # Rule #25 named constant
        logger.warn(
            event_type=EventType.INNOVATION_REJECTED,
            timestamp_us=ctx.sim_time_us,                    # ← sim clock
            correlation_id=ctx.correlation_id,               # ← mission + tick
            payload={
                "chi2": chi2,
                "threshold_3sigma": kInnovationChi2Threshold_6dof,
                "sensor_id": measurement.sensor_id,
                "innovation_dim": 6,
            },
        )
        return False
    return True

# Output (JSON Lines، 1 سَطر/log):
# {"timestamp_us": 23394000, "correlation_id": "mission_42_tick_1247", "level": "WARN",
#  "component": "nav.ekf15", "event_type": "innovation_rejected",
#  "payload": {"chi2": 18.5, "threshold_3sigma": 16.27, "sensor_id": "gps_1", "innovation_dim": 6}}

# ✅ النَمَط 2: C++ structured logger مُقابِل
#include "jihad/observability/structured_logger.hpp"
namespace obs = jihad::observability;

static obs::Logger kLog{"nav.ekf15"};

bool update_filter(const Measurement& m, const RunContext& ctx) {
    const double chi2 = compute_chi2(m);
    if (chi2 > kInnovationChi2Threshold_6dof) {
        kLog.warn(obs::EventType::InnovationRejected, ctx.sim_time_us, ctx.correlation_id,
                  {{"chi2", chi2}, {"threshold_3sigma", kInnovationChi2Threshold_6dof},
                   {"sensor_id", m.sensor_id}, {"innovation_dim", 6}});
        return false;
    }
    return true;
}

# ✅ النَمَط 3: sampled logging في hot path (احتِرام الـ budget)
def tick(ctx):
    if ctx.tick_count % 100 == 0:  # كُلّ 100 ticks (10 Hz لِـ 1 kHz tick)
        logger.info(
            event_type=EventType.TICK_HEARTBEAT,
            timestamp_us=ctx.sim_time_us,
            correlation_id=ctx.correlation_id,
            payload={"tick": ctx.tick_count, "phase": ctx.flight_phase},
        )

# ✅ النَمَط 4: rate-limited logger لِـ events غَير مَعروفَة التَكرار
@logger.rate_limit(max_per_second=10, key=lambda payload: payload["sensor_id"])
def log_sensor_timeout(ctx, sensor_id):
    logger.warn(
        event_type=EventType.SENSOR_TIMEOUT,
        timestamp_us=ctx.sim_time_us,
        correlation_id=ctx.correlation_id,
        payload={"sensor_id": sensor_id, "timeout_ms": 100},
    )
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `print(f"...")` في `server/` أَو `core_cpp/src/` | `logger.info(event_type=..., payload={...})` | `print()` يُنتِج free-text لا يُمكِن parsing — يَكسِر post-flight analyzability |
| `logger.warning(f"chi2={chi2}")` | `logger.warn(event_type=..., payload={"chi2": chi2})` | f-string = string concatenation = لا يُمكِن `jq 'select(.payload.chi2 > 20)'` |
| `f"...{datetime.now()}..."` في log | `timestamp_us=ctx.sim_time_us` | wall clock يَكسِر Rule #20 (نَفس الـ run يُنتِج logs مُختَلِفَة) |
| `event_type="my_custom_event"` (string ad-hoc) | `event_type=EventType.MY_CUSTOM_EVENT` (enum مُحَدَّد + مُوَثَّق في `LOG_EVENT_TAXONOMY.md`) | strings ad-hoc تَتَكاثَر، لا يُمكِن group analytics |
| `payload={"info": f"chi2={chi2}"}` (nested string) | `payload={"chi2": chi2}` (typed value) | nested string يُلغي الفائِدَة |
| `payload={"mass": 5.2}` بِلا unit | `payload={"mass_kg": 5.2}` | Rule #25 unit suffix يَنطَبِق على payload keys أَيضاً |
| `logger.info(...)` في tick loop بِلا rate limit | sampled (`if tick % 100 == 0`) أَو `@rate_limit(10/s)` | log volume = GB في دَقائِق + يَكسِر Rule #26 (real-time bounded) |
| لا `component=` في الـ logger | `StructuredLogger(component="nav.ekf15")` | بِلا component، الـ analyst لا يَستَطيع filter حَسَب الـ module |
| `correlation_id=None` أَو missing | كُلّ log في mission run يَحمِل نَفس الـ ID | بِلا correlation_id، لا تُمكِن trace logs عَبر components |

#### Pattern Reference (لِلتَقليد)

- **Python logger pattern مَوجود (يُتَوَسَّع)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions.py:41` — `logger = logging.getLogger(__name__)` نَمَط مُسَتَخدَم في 15+ ملَفّ، لَكِنّ بِلا `event_type`/`correlation_id`/structured payload. الـ J-R7.20.2 يَلُفّه بِـ `StructuredLogger` adapter
- **MCAP replay infrastructure (يَتَكامَل مَع)**: `@/home/yoga/FULL/m13/tools/mcap_replay_audit.py` (R5.13.12) — 91 regression files + round-trip SHA-256 audit. الـ structured logs تُكتَب في MCAP channels (`/log/nav`، `/log/gnc`) بَدَل JSON Lines flat
- **Smoking gun reference**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/partition_builder.py:394` — `print(...)` صَريح في DAL B path. يُغلَق في J-R7.20.3 sweep
- **Anti-pattern في hot path**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/presets.py:617` — `logger.warning(f"...")` بِـ f-string بَدَل structured payload. typical example لِـ ما يَجِب refactor

#### Scope

تَنطَبِق على:
- `py_glue/m13_py/server/*.py` (DAL A-D server endpoints + factories + Pydantic schemas)
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `core_cpp/src/bridge/`، `embedded/fc_stub/`
- كُلّ telemetry output: MCAP files (`tools/mcap_*.py`)، WS relay (`core_cpp/src/bridge/ws_relay.cpp`)، flight log writer (`core_cpp/src/io/flight_log_writer.cpp`)

لا تَنطَبِق على:
- **CLI tools** (`tools/*.py` interactive) — `print()` مَسموح لِلـ user-facing output
- **Tests** (`core_cpp/tests/`، `py_glue/tests/`، `web/tests/`) — debugging output مَسموح، لا CI gate
- **Vue UI** (DAL D) — `console.log` مَسموح في dev، يُحذَف تِلقائياً في production build (Vite plugin)
- **Server startup logs** (`app.py:91` initial logger setup) — wall clock مَسموح هُنا (lifecycle، لَيس control flow)
- **Generated code** (`*_generated.{py,hpp}`) — codegen template يَتبَع الـ rule في الـ output

#### Enforcement (مُجَدوَل J-R7.33.1 .. J-R7.33.4 — **4 sessions جَديدَة**)

- **J-R7.33.1** (founding، ~2h): إنشاء Rule #33 في AGENTS.md (هذا الـ session) + entry في `MOCK_DEBT.yaml::observability_debt` يُسَجِّل: (أ) `partition_builder.py` print() drift، (ب) ~15 ملَفّ logger بِلا schema، (ج) عَدَم وجود `StructuredLogger` infrastructure
- **J-R7.33.2** (infrastructure، ~6h): إنشاء `shared/observability/`:
  - `log_schema.py` — Pydantic `LogEntry` model بِالـ 6 حُقول + `EventType` enum
  - `log_schema.hpp` — C++ struct مُقابِل + `static_assert(sizeof + alignof)` (Rule #21 wire format)
  - `structured_logger.py` — Python wrapper يَلُفّ `logging.Logger`، يُضيف الـ 6 حُقول
  - `structured_logger.hpp` — C++ logger مُماثِل (yields MCAP entry أَو JSON Lines)
  - `docs/system/LOG_EVENT_TAXONOMY.md` — جَدوَل كُلّ `EventType` (initial: 20-30 events حَسَب الـ existing logging audit)
  - `docs/system/LOG_VOLUME_BUDGET.yaml` — budget per component (logs/second per level)
- **J-R7.33.3** (migration sweep، ~8h): تَحويل الـ ~15 ملَفّ موجود مِن `logger.warning(f"...")` إلى `logger.warn(event_type=..., payload={...})`. + إصلاح `partition_builder.py:394, 418` (replace `print()` → `logger.info()`). + إضافَة `correlation_id` propagation عَبر `ctx: RunContext` في كُلّ tick loop entry points
- **J-R7.33.4** (CI gates، ~5h):
  - `tools/check_no_print_in_flight.py` — grep `print\(`/`console\.log\(`/`std::cout`/`std::cerr` في الـ scope، يَفشَل لَو وُجِدَ خارِج CLI tools
  - `tools/check_structured_logging.py` — AST parse Python + clang AST لِـ C++، يَفحَص كُلّ `logger.{info,warn,error}` call يَحمِل `event_type=` kwarg structured (لَيس string)
  - `tools/check_log_schema.py` — يَقرَأ MCAP file نَموذَجيّ + يَفحَص كُلّ entry تَحوي الـ 6 حُقول، يَكشِف wall clock timestamps (`datetime.now()` patterns)
  - `tools/check_log_volume_budget.py` — يُشَغِّل replay على fixture mission + يَحسُب logs/second per component، يَفشَل لَو > budget في `LOG_VOLUME_BUDGET.yaml`

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #33 |
|---|---|---|
| **#13** Fail-loud | exception → audit + propagate | #13 يَحرُس «هَل الفَشَل يَخرُج؟»، #33 يَحرُس «هَل الصَوت قابِل لِلتَحليل آلياً؟» — كُلّ `audit_log()` يَستَخدِم `StructuredLogger` |
| **#20** Determinism | نَفس inputs → نَفس outputs bit-identical | #20 يَتَطَلَّب logs deterministic — sim time timestamps، لا wall clock — #33 يَفرِض هذا في الـ schema |
| **#25** Self-documenting | unit suffix على كُلّ scalar | payload keys تَتبَع نَفس الـ rule (`mass_kg` لا `mass`) |
| **#26** Real-time bounded | لا alloc/blocking في tick | log volume budget يَمنَع log calls تُسَبِّب allocation/I/O blocking |
| **#21** Portability | wire format `static_assert(sizeof+alignof+endianness)` | `log_schema.hpp` يَتبَع نَفس الـ pattern لِلـ MCAP entries |
| **#11** Session closure | PENDING_PLAN parity | closure note يَستَخدِم `LOG_EVENT_TAXONOMY.md` لِتَوثيق الـ events الجَديدَة |

الـ 6 مَعاً = «الفَشَل يَخرُج (#13) + الـ output deterministic (#20) + الـ schema portable (#21) + الـ unit واضِح (#25) + لا blocking في tick (#26) + الـ analytics آليّ (#33)».

#### F27 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F27 | Hidden observability gap (الـ logs الحاليَّة free-text عَبر `logger.warning(f"...")` + `print()` drift في `partition_builder.py:394, 418` + 0 schema مُوَحَّدَة + 0 `EventType` enum + 0 `correlation_id` propagation + wall clock timestamps في control flow + 91 MCAP regression files بِلا structured payload — النَتيجَة: post-flight analysis بَعد flight فَشَل = grep يَدَوِيّ عَبر 91 ملَفّ، يَستَغرِق يَومَيْن بَدَل 3 دَقائِق، الـ root cause تَضيع في الـ noise، الـ patterns الـ statistical (مَثَلاً «chi2 يَتَزايَد تَدريجياً مُنذ tick 1000») لا تُكتَشَف لِأنّ الـ data غَير قابِلَة لِلـ aggregation، الـ Rule #20 replay determinism يُكسَر صامِتاً عِندَ wall clock timestamps، الـ certification (DO-178C §11.13 software life cycle data) يَتَطَلَّب structured logs لِلـ post-flight evidence) | Rule #33 `shared/observability/{log_schema.py,structured_logger.py,log_schema.hpp,structured_logger.hpp}` infrastructure + `EventType` enum مُحَدَّدَة في `docs/system/LOG_EVENT_TAXONOMY.md` + `docs/system/LOG_VOLUME_BUDGET.yaml` budget per component + `tools/check_no_print_in_flight.py` (يَرفُض `print()`/`std::cout` في scope) + `tools/check_structured_logging.py` (AST parse — يَفرِض `event_type=` kwarg structured) + `tools/check_log_schema.py` (يَفحَص MCAP entries لَها الـ 6 حُقول + لا wall clock) + `tools/check_log_volume_budget.py` (replay يَنتِج ≤ budget) + `MOCK_DEBT.yaml::observability_debt` (kind جَديد لِلـ legacy: `partition_builder-print-drift`، `logger-free-text-15-files`، `wall-clock-in-control-flow-debt`، `mcap-unstructured-91-files`) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-33` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
