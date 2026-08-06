# JIHAD — Time-Delay / Latency Compensation Master Plan

> **Status**: v1.0 — created **2026-06-04** بَعد فَحص المُستَخدِم لِفِئَة الـ Time Delay / Latency Compensation الَّتي أَعطَت `grep` صِفر نَتائِج (لا `smith.predictor` وَلا `pade.approximation` وَلا `delay.compensation` في الـ codebase).
>
> **Founding context**: الـ acceptance metric #6 (`command_to_motion_lag_ms` — Rule #17) يَقيس التَأخير، لَكِنّه لا يُعَوِّضه. الـ `timestamp_us` مَوجود على الـ HAL samples (`SimulatedImu::out.timestamp_us`) لَكِنّه لا يَعبُر إلى الـ EKF أَو الـ controller. الـ Bridge Daemon يُمسِك latency histogram (`kLatencyHistogramBuckets`) لَكِنّه لِلـ WebSocket relay، لا لِلـ flight control loop. مُعامِلات التَحَكُّم في كُلّ الـ 10 controllers الحاليَّة (PID, three-loop, LQR, H∞, INDI, SMC, LMPC, NMPC, Adaptive-L1, PID-Cascade) مُضبوطَة كَأنّ التَأخير = 0. الواقِع: 11-60 ميلي ثانيَة في الـ flight loop.
>
> **Owner**: هذا المَلَفّ يُكَمِّل (لا يُلغي) `FAULT_INJECTION_MASTER_PLAN.md` — الـ fault injection يَختَبِر discrete events، الـ delay compensation يُعالِج continuous timing reality. كُلّ مَرحَلَة تُسَجَّل في `PENDING_PLAN.md` كَ row مُسَتَقِلَّة (Rule #11).
>
> **Related master plans**:
> - `EMBEDDED_RUNTIME_PLAN.md` — RT scheduler + watchdog + WCET (يُوَفِّر قِياس الـ tick budget)
> - `FAULT_INJECTION_MASTER_PLAN.md` — fault injection (delay يَدخُل كَ "FCS lag" في فِئَة H)
> - `HARDWARE_MASTER_PLAN.md` — bench measurement لِلـ end-to-end latency على الـ HIL
> - `R9_SMART_GNC_AUTODESIGNER_PLAN.md` — auto-design لِلـ delay-aware controllers
>
> **Pattern References (المَوجودَة الَّتي يَستَنسِخها كُلّ subagent)**:
> - **HAL timestamp** (مَوجود، يَحتاج propagation): `core_cpp/src/sim/sensor_models/simulated_imu.cpp:77` (`out.timestamp_us = sim_time_us_`)
> - **Latency histogram** (نَموذَج لِلتَتَبُّع): `core_cpp/src/bridge/bridge_daemon.cpp:162-340` (power-of-2 buckets)
> - **Acceptance metric existing** (يَحتاج توسيع): `core_cpp/include/jihad/design/acceptance_metrics.hpp:84` (`command_to_motion_lag_ms`)
> - **Actuator first-order delay** (مَوجود، نَموذَج لِلـ wrapping): `core_cpp/src/dynamics/actuator.cpp::ActuatorModel(tau_servo)`
> - **Per-controller registry**: `docs/system/MDB.yaml::algorithms.<id>::kind: control` (Rule #46 supports_scheduling pattern — سَيُضاف `supports_delay_compensation`)

---

## 0. Change Log

| Date | Version | Author | Summary |
|---|---|---|---|
| 2026-06-04 | **v1.0** | JIHAD/Cascade | **Founding document.** Created في الـ response المُباشِر لِسُؤال المُستَخدِم: «اكتب خطة كاملة لاضافة هذا في النظام بشكل كامل». الخطة تُغطّي 6 طَبَقات (foundation infrastructure + sensor timestamp propagation + Smith Predictor + Padé approximation + per-controller integration × 10 + acceptance metric extension + simulation hooks + wizard UI + embedded integration + Rule #75 founding + cross-cutting tests). الإجمالي: **~340 engineer-hours عَبر ~38 sessions** في 11 phase. كُلّ session ≤ 8 ساعات، 9 essential tests إلزاميَّة (Rule #29)، closure note يَتبَع template الـ FOUNDING sessions (J-R7.RULE66 ~ J-R7.RULE74). |

---

## 1. الإطار العامّ — لِماذا هذه الخطة؟

### 1.1 المُشكِلَة الفِعليَّة في JIHAD اليَوم

كُلّ كَمّيَّة فيزيائيَّة في الـ flight loop تَأخُذ وَقتاً مِن لَحظَة وُقوع الحَدَث إلى لَحظَة الاستِجابَة:

| المَرحَلَة | التَأخير النَموذَجي | المَوضِع في JIHAD |
|---|---|---|
| قِراءَة الحَسّاس (sensor read) | 50 μs – 5 ms | `embedded/drivers/imu/bmi088/...` |
| فَلتَرَة الإشارَة + ADC | 100 μs | `core_cpp/src/sim/sensor_models/imu_model.cpp` |
| حِساب الأَمر (controller compute) | 1 – 5 ms | `core_cpp/src/gnc/{pid,three_loop,lqr,...}.cpp` |
| إِرسال الأَمر (CAN/SPI write) | 50 μs | `core_cpp/src/bridge/bridge_daemon.cpp` |
| استِجابَة المُحَرِّك ميكانيكياً | 10 – 50 ms | `core_cpp/src/dynamics/actuator.cpp::tau_servo` |
| **المَجموع الكُلّيّ** | **11 – 60 ms** | لا أَحَد يَقيسه end-to-end |

عِندَ control rate = 50 Hz (period = 20 ms) + delay = 30 ms = **phase margin loss ≈ 108°** على frequency حَيث 30 ms = full period (33 Hz).

### 1.2 لِماذا 0 hits في الـ grep يَعني فِئَة كامِلَة مَفقودَة (Rule #58)

الـ system فيه 74 rule، لَكِنّ الـ rule-system audit في 2026-06-04 (Rule #58) كَشَفَ أنّ كُلّ rule حالياً تَحرُس **خُطوَة مُفرَدَة**:

- Rule #12 (Adversarial): NaN/zero/Inf input — لا تُعالِج delay
- Rule #17 (Acceptance Metrics): تَقيس `command_to_motion_lag_ms` — لا تُعَوِّضه
- Rule #20 (Determinism): نَفس inputs → نَفس outputs — لا تَفحَص هَل الـ inputs مَأخوذَة في الوَقت الصَحيح
- Rule #26 (Real-Time Bounded): tick بِـ WCET مَحدود — لا تَفحَص هَل الـ controller يَعرِف الـ WCET
- Rule #46 (Scheduled Gains): gain table عَبر Mach/altitude — لا تَأخُذ delay كَ scheduling axis

الفِئَة المَفقودَة (تُؤَسِّس Rule #75): **«التَأخير الزَمَنيّ كَ first-class citizen في تَصميم نِظام التَحَكُّم»**.

### 1.3 المَخاطِر الفِعليَّة (لِماذا لا يَكفي تَجاهُلها)

| السيناريو | النَتيجَة بِدون compensation |
|---|---|
| صاروخ مُستَقِرّ بَطيء (sounding rocket، α < 10°، Mach < 2) | الـ phase margin loss مُحتَمَل، الـ rocket يَطير لَكِنّ مَع تَذَبذُب |
| صاروخ اعتِراض رَشيق (intercept، agile maneuvering) | الـ phase margin يَنفَد، instability في maneuvering flight |
| صاروخ مُستَنَد على هَدَف مُتَحَرِّك (PN guidance، closing rate 800 m/s) | الـ position estimate قَديم بِـ 30 ms = 24 m خَطَأ في الـ closing geometry → الـ صاروخ يَنحَرِف نَحو موقِع لَم يَعُد فيه الـ هَدَف |
| صاروخ في turbulence قَويَّة (gust > 5 m/s) | الـ control loop يَنفُذ corrections قَديمَة 30 ms = الـ gust قَد انتَهَى، الـ correction تَصبَح disturbance جَديدَة |

### 1.4 السُؤال الحاسِم (Rule #15 root-cause discipline)

> «لَو شَخص يَدفَع طِفلاً على أُرجوحَة وَهو يَدفَع بِناءً على ما يَراه قَبل 30 ms، هَل سَتَستَقِرّ الأُرجوحَة على ارتِفاع مُعَيَّن؟ → **لا، سَتَتَأَرجَح بِشَكل عَنيف**. الـ system control loop يَعمَل بِالضَبط بِنَفس الـ pattern.»

---

## 2. التَصنيف الكامِل (Compensation Taxonomy)

### 2.1 الأَنواع الـ 3 لِلتَأخير

| النَوع | المَفهوم | كَيف نُعالِجه |
|---|---|---|
| **Transport delay** (تَأخير نَقل) | بَيانات تَنتَقِل عَبر bus (SPI/I2C/CAN) | timestamp propagation + Smith Predictor |
| **Processing delay** (تَأخير مُعالَجَة) | الـ controller يَستَغرِق time لِيَحسُب | WCET measurement + delay-aware tuning |
| **Mechanical delay** (تَأخير ميكانيكيّ) | الـ actuator يَأخُذ time لِيَتَحَرَّك | first-order model (مَوجود) + Padé approximation في الـ design |

### 2.2 الـ 4-quadrant matrix — أَين الـ delay و أَين الـ compensation

| | **Simulation Layer** | **Real Flight Layer** |
|---|---|---|
| **Measurement** (هَل نَقيس الـ delay؟) | 🟡 partial — `timestamp_us` على الـ HAL samples لَكِنّ لا يُستَهلَك | 🟡 partial — Bridge Daemon histogram لِلـ relay، لا لِلـ control |
| **Compensation** (هَل نُعَوِّضه؟) | ❌ صِفر — لا Smith Predictor، لا Padé approximation | ❌ صِفر — controllers مُضبوطَة كَأنّ delay = 0 |

الـ 4 quadrants كُلُّها تَحتاج عَمَل. الـ plan يُغَطّيها كُلّها.

### 2.3 الـ Compensation Methods — الـ 4 خَيارات

| # | الطَريقَة | مَتى تُستَخدَم | المُؤَسِّس + المرجع |
|---|---|---|---|
| 1 | **Smith Predictor** | الـ delay مَعروف + ثابِت (مَثَلاً 25 ms للـ servo) | Smith، O. J. M. (1957). «Closer Control of Loops with Dead Time», Chemical Engineering Progress |
| 2 | **Padé Approximation** | الـ delay صَغير + يَدخُل في design (مَثَلاً LQR plant linearization) | Padé، H. E. (1892). «Sur la représentation approchée d'une fonction par des fractions rationnelles» |
| 3 | **Delay-margin-aware tuning** | الـ design phase: اِختَر gains تَحفَظ phase margin ≥ 30° حَتّى مَع delay | Åström & Hägglund (2006). «Advanced PID Control», ISA |
| 4 | **Sensor timestamp + state extrapolation** | الـ measurement قَديم + المَعروف زَمَنه → اِحسُب الـ state الفِعليّ الآن | Stevens, Lewis, Johnson (2015). «Aircraft Control and Simulation», 3rd ed., §10.4 |

كُلّ الـ 4 يَجِب أن تَكون مُتاحَة في JIHAD لِأنّها تُغَطّي حالات مُختَلِفَة.

---

## 3. التَصميم المِعماريّ (Architecture)

### 3.1 الـ Layer Stack (مَن يَفعَل ماذا)

```
┌─────────────────────────────────────────────────────────────┐
│ Layer 5: UI / Wizard (Stage 3.4 Control + Stage 4.5 Verify) │
│ - Compensation method selector (Smith/Padé/none) │
│ - Latency budget display + delay_margin_ms badge │
└────────────────────────────┬────────────────────────────────┘
 │ Pydantic (Rule #14 schema parity)
┌────────────────────────────▼────────────────────────────────┐
│ Layer 4: Endpoint / Resolver (py_glue/m13_py/server/) │
│ - LatencyBudget Pydantic model │
│ - DelayCompensationConfig per-controller │
└────────────────────────────┬────────────────────────────────┘
 │ pybind11 (Rule #14 cross-language)
┌────────────────────────────▼────────────────────────────────┐
│ Layer 3: C++ Controllers (core_cpp/src/gnc/) │
│ - Each controller wraps a IDelayCompensator (Rule #23) │
│ - Smith Predictor + Padé approximation libraries │
└────────────────────────────┬────────────────────────────────┘
 │ Bridge / RT scheduler (Rule #26 WCET-bounded)
┌────────────────────────────▼────────────────────────────────┐
│ Layer 2: Bridge / RT Scheduler (core_cpp/src/bridge/) │
│ - Timestamp propagation (HAL → controller) │
│ - Per-tick latency measurement │
└────────────────────────────┬────────────────────────────────┘
 │ HAL (Rule #8 target profile)
┌────────────────────────────▼────────────────────────────────┐
│ Layer 1: Drivers + Sensor Models (embedded/drivers/ + │
│ core_cpp/src/sim/sensor_models/) │
│ - Each sample carries (timestamp_us, hw_delay_us) │
│ - SimulatedImu / SimulatedGps / ... already emit timestamp │
└─────────────────────────────────────────────────────────────┘
```

كُلّ layer لَه session مُستَقِلَّة في الـ plan.

### 3.2 الـ Naming Convention (Rule #35 — domain-named identifiers)

| المُعَرِّف | المَكان | لا يُسَمّى |
|---|---|---|
| `IDelayCompensator` | `core_cpp/include/jihad/gnc/delay_compensator.hpp` | ❌ `ISmithCompensator` (الـ smith citation في الـ comment فَقَط) |
| `predictive_state_correction` | namespace function | ❌ `smith_predictor_step` |
| `rational_delay_approximant` | `core_cpp/include/jihad/math/delay_approximant.hpp` | ❌ `pade_approximation` |
| `LATENCY_BUDGET.yaml` | `docs/system/` | ✅ مَفهوم (الـ Bode budget) |
| `DelayMarginGate` | `tools/check_delay_margin.py` | ✅ مَفهوم |

الـ references في الـ comments: «// Reference: Smith 1957 + Åström-Hägglund 2006».

### 3.3 الـ Folder Layout الجَديد

```
core_cpp/
├── include/jihad/
│   ├── gnc/
│   │   ├── delay_compensator.hpp                # IDelayCompensator interface
│   │   └── compensators/
│   │       ├── predictive_state_compensator.hpp # Smith Predictor (concept name)
│   │       ├── state_extrapolator.hpp           # sensor timestamp → extrapolate
│   │       └── pass_through_compensator.hpp    # NoOp (default)
│   └── math/
│       └── delay_approximant.hpp                # Padé approximation (rational fractions)
├── src/
│   ├── gnc/
│   │   ├── compensators/
│   │   │   ├── predictive_state_compensator.cpp
│   │   │   ├── state_extrapolator.cpp
│   │   │   └── pass_through_compensator.cpp
│   │   └── latency_budget.cpp                   # ingest LATENCY_BUDGET.yaml into runtime
│   ├── math/
│   │   └── delay_approximant.cpp
│   └── design/
│       └── delay_margin_analyzer.cpp            # offline: compute delay_margin_ms

py_glue/
├── m13_py/server/
│   ├── _latency_budget.py                       # Pydantic LatencyBudget model
│   ├── delay_resolver.py                        # Pydantic → C++ wire (Rule #46 pattern)
│   └── schemas.py                               # extend GncConfig with DelayCompensationConfig

web/
├── src/
│   ├── components/wizard/
│   │   └── DelayCompensationPanel.vue           # Stage 3.4 selector + budget
│   └── views/stage4/
│       └── Page45Review.vue                     # extend with delay_margin_ms badge

docs/
└── system/
    ├── LATENCY_BUDGET.yaml                      # per-controller, per-board budgets
    └── DELAY_COMPENSATION_REGISTRY.yaml         # which controller uses which method

tools/
├── check_latency_budget.py                      # CI: every controller has a budget
├── check_delay_margin.py                        # CI: delay_margin_ms ≥ 6 dB (acceptance #9)
├── check_smith_predictor_parity.py              # CI: C++ ↔ Python ↔ WASM identical
└── compute_loop_latency.py                      # offline: measure end-to-end loop latency
```

---

## 4. الـ Phases (المَراحِل) — نَظرَة شامِلَة

| Phase | الهَدَف | عَدَد Sessions | الإجمالي بِالساعات | Blocks |
|---|---|---|---|---|
| **A** | Foundation — `LATENCY_BUDGET.yaml` + measurement infrastructure | 3 | 18 | لا |
| **B** | Sensor timestamp propagation (HAL → controller) | 4 | 22 | A.1 |
| **C** | Smith Predictor C++ library + tests | 3 | 24 | A.1، B.1 |
| **D** | Padé Approximation library + design-side use | 2 | 14 | A.1 |
| **E** | Per-controller integration (10 controllers × ≈ 3-5h) | 10 | 38 | C.3، D.2 |
| **F** | Acceptance metric extension (`delay_margin_ms` = 9th metric) | 2 | 12 | E.* |
| **G** | Simulation delay injection + adversarial tests | 3 | 20 | B.4، C.3 |
| **H** | Wizard UI (Stage 3.4 selector + Stage 4.5 badge) | 3 | 18 | F.2 |
| **I** | Embedded integration (Bridge + RT scheduler) | 3 | 24 | C.3 |
| **J** | Rule #75 founding + DEPRECATIONS + MOCK_DEBT closure | 2 | 8 | كُلّ ما سَبَق |
| **K** | Cross-cutting CI gates + final sweep | 3 | 16 | كُلّ ما سَبَق |
| **الإجمالي** | — | **38** | **≈ 340h** | — |

الـ phases A، B، C، D **مُتَوازيَة** (لا dependencies بَينَها). الـ phase E يَنتَظِر C + D. الـ F، G، H، I تُتَوازي بَعد E. الـ J + K تَختِم.

---

## 5. Phase A — Foundation (Latency Budget Infrastructure)

### 5.1 Session A.1 — `LATENCY_BUDGET.yaml` registry founding

**Goal**: إنشاء الـ canonical registry الَّذي يُسَجِّل ميزانيَّة التَأخير لِكُلّ pair `(board, controller)`.

**Files to create**:

- `docs/system/LATENCY_BUDGET.yaml` (new registry بِـ `schema_version: 1`)
- `tools/check_latency_budget.py` (CI gate)
- `tools/tests/test_check_latency_budget.py` (Rule #59 — ≥ 5 unit tests)

**Schema لِلـ `LATENCY_BUDGET.yaml`** (founding):

```yaml
schema_version: 1
taxonomy:
  source:
    - measured           # actual HIL bench measurement
    - estimated          # vendor datasheet + back-of-envelope
    - default            # SCD assumption (fallback)
  unit: us               # microseconds throughout (Rule #25 unit suffix)

# Per-(board, sensor) sensor read latency
sensor_latencies:
  - board: pixhawk-6x
    sensor: imu_primary
    chip: bmi088
    read_us: 250        # 2 SPI transactions @ 4 MHz
    source: measured
    measured_in_session: J-R7.LATENCY.A.3
    rationale: |
      BMI088 datasheet specifies 200 us minimum. PIxhawk 6X bench
      measurement on STM32H7 @ 480 MHz: median 245 us, p99 280 us.

  - board: pixhawk-6x
    sensor: gps_primary
    chip: ubx_zed_f9p
    read_us: 5000       # 5 ms UBX message arrival + parse
    source: measured
    rationale: |
      ZED-F9P emits NAV-PVT @ 10 Hz, message size ≈ 100 bytes @
      460800 baud = 2.2 ms wire + parse overhead.

# Per-(board, controller) processing latency
controller_latencies:
  - board: pixhawk-6x
    controller: three_loop
    wcet_us: 1500       # measured WCET via tools/wcet_monitor (Rule #26)
    source: measured
    measured_in_session: J-R7.LATENCY.A.3

  - board: pixhawk-6x
    controller: lqr
    wcet_us: 2200
    source: measured

# Per-(board, actuator) command-to-motion latency
actuator_latencies:
  - board: pixhawk-6x
    actuator: hs422_servo
    transport_us: 100   # CAN/PWM write time
    mechanical_ms: 25   # first-order tau_servo
    source: estimated
    rationale: HS-422 datasheet 0.16 s/60° → tau ≈ 25 ms.

# Aggregated end-to-end loop latency per controller
loop_budgets:
  - board: pixhawk-6x
    controller: three_loop
    sensor_to_actuator_us: 28850  # sum of sensor_read + WCET + transport + mechanical/2
    delay_margin_ms_minimum: 15   # the controller must tolerate ≥ 15 ms extra delay
    source: derived
    composition:
      sensor_read_us: 250         # IMU
      controller_wcet_us: 1500    # three_loop
      actuator_transport_us: 100  # PWM
      actuator_mechanical_us: 27000 # tau_servo
```

**Pattern reference** يُتبَع: نَفس shape كَ `PHYSICAL_ENVELOPE.yaml` (Rule #32) + `KPI_FORMULA_REGISTRY.yaml` (Rule #54) — header مَع `taxonomy:` block (Rule #62) + canonical enum لِكُلّ categorical field.

**CI gate** `tools/check_latency_budget.py`:

1. Schema validation (every field يَحمِل `source` + `rationale`)
2. لِكُلّ board في `embedded/boards/*/board.yaml`، لِكُلّ controller في `MDB.yaml::kind=control`، يَجِب وجود entry في `controller_latencies` أَو entry في `MOCK_DEBT::latency_budget_pending` مَع `remove_by_session`
3. `loop_budgets[].sensor_to_actuator_us` يُطابِق الـ sum (Rule #20 deterministic computation)

**Tests** (Rule #59 — ≥ 5 unit tests):
1. Schema-complete entry passes
2. Missing `source` field → blocker
3. `read_us` < 0 → blocker
4. Sum mismatch في `loop_budgets` → blocker
5. Missing controller (Pixhawk has 10 controllers في MDB، 9 لَها budget، 1 مَفقود) → blocker
6. Allow-list via `MOCK_DEBT::latency_budget_pending`
7. Live-repo smoke

**MOCK_DEBT entry**: `latency-budget-baseline-incomplete` (kind: `latency_budget_pending`، lists الـ controllers بِدون measured budget yet).

**Closure note** (Rule #11): «LATENCY_BUDGET.yaml founded (3 boards × 10 controllers = 30 entries، 6 measured + 24 estimated)، gate live، Rule #14 schema parity ✅، 7 unit tests pass، 1 MOCK_DEBT entry tracks 24 estimated budgets pending HIL measurement (J-R7.LATENCY.K.3)».

**Effort**: 5h

---

### 5.2 Session A.2 — `tools/compute_loop_latency.py` (offline measurement utility)

**Goal**: utility command-line يُحَلِّل MCAP log أَو static analysis لِيَحسُب الـ end-to-end loop latency.

**Files**:
- `tools/compute_loop_latency.py` (new)
- `tools/tests/test_compute_loop_latency.py` (≥ 5 tests)

**Usage**:
```bash
# From MCAP recording
python3 tools/compute_loop_latency.py --mcap mcap/regression/golden_three_loop.mcap

# Output:
#   Board: pixhawk-6x | Controller: three_loop
#   Loop period:       20.000 ms
#   Sensor read:        0.245 ms (p50) / 0.280 ms (p99)
#   Controller compute: 1.532 ms (p50) / 2.105 ms (p99)
#   Actuator transport: 0.098 ms (p50) / 0.115 ms (p99)
#   ----
#   Total:              1.875 ms (p50) / 2.500 ms (p99)
#   Actuator mech tau:  25.000 ms (model)
#   Effective delay:    27.500 ms (p99 + mech)

# From static analysis (no MCAP needed)
python3 tools/compute_loop_latency.py --board pixhawk-6x --controller lqr --static
```

**Tests** (Rule #59):
1. Read MCAP with synthetic timestamps → correct latency
2. Static mode → reads LATENCY_BUDGET.yaml
3. Missing MCAP file → blocker
4. Conflicting board/controller → blocker
5. Live-repo smoke

**Effort**: 6h

---

### 5.3 Session A.3 — HIL bench measurement of 6 priority controllers

**Goal**: قِياس الـ WCET الفِعليّ على الـ HIL bench لِـ 6 controllers (three_loop, LQR, H∞, INDI, SMC, PID-Cascade) على pixhawk-6x.

**Files**:
- `core_cpp/tests/wcet_*.cpp` (يَستَخدِم `core_cpp/include/jihad/embedded/runtime/wcet_monitor.hpp`)
- Updates إلى `LATENCY_BUDGET.yaml` (6 measured entries)

**Dependencies**: HIL bench available (Rule #4 layer 5 Manufacturing). لَو غَير مَتاح → session تُؤَجَّل لِـ J-R7.LATENCY.K.3 + entry في `MOCK_DEBT::latency_budget_pending`.

**Tests**: الـ measurements تَدخُل YAML + CI gate يَتأَكَّد مِنها

**Effort**: 7h (مِنها 4h bench setup + 3h measurement + analysis)

---

## 6. Phase B — Sensor Timestamp Propagation

### 6.1 Session B.1 — `SensorTimestamp` type + HAL extension

**Goal**: تَوسيع الـ HAL sample types لِيَحمِل `timestamp_us` و `hw_delay_us` صَريحاً.

**Files**:
- `core_cpp/include/jihad/hal/i_imu.hpp` — extend `ImuSample` بِـ `hw_delay_us: uint32_t` (الـ delay داخِل الـ chip نَفسه، مَن datasheet)
- `core_cpp/include/jihad/hal/i_gps.hpp`، `i_baro.hpp`، `i_mag.hpp`، `i_pitot.hpp` — نَفس الشَيء
- Migration: كُلّ implementation (Sim* + driver*) تُحَدَّث

**Backward compat**: `hw_delay_us = 0` default — pre-existing tests تَبقى bit-exact.

**Tests** (essential 9):
1. Adversarial: `timestamp_us = UINT64_MAX` (wrap)
2. Baseline: نَفس IMU read على نَفس RNG seed → نَفس output (Rule #20)
3. 4-axis parity: C++ / Py / WASM / firmware يُعطون نَفس الـ timestamp
4. Wire schema: TS `ImuSample` interface ↔ Pydantic `ImuSample` ↔ C++ struct
5. Acceptance: لا تَغَيُّر في الـ 8 metrics الحاليَّة
6. Fault injection: `hw_delay_us` = 999999 → الـ controller يَرفُض الـ sample (Rule #13)
7. Mission journey: Stage 0 → firmware byte بِلا تَغَيُّر سُلوكيّ
8. Physics compatibility: لا change
9. Reproducibility: SHA-256 round-trip

**Effort**: 5h

---

### 6.2 Session B.2 — `EkfPropagator` timestamp ingestion

**Goal**: الـ EKF يُكَوِّن `predict()` بِناءً على الـ delta بَين `timestamp_us` السابِق وَ الـ حاليّ، لا على `dt` ثابِت.

**Files**:
- `core_cpp/src/nav/ekf15.cpp::update_imu(const ImuSample& s)` — يَستَخدِم `s.timestamp_us` لِحِساب `dt = (s.timestamp_us - last_imu_timestamp_us_) * 1e-6`
- `core_cpp/src/nav/ekf22.cpp`، `ukf15.cpp`، `ckf15.cpp` — نَفس الشَيء

**Edge cases**:
- First sample (no `last_imu_timestamp_us_`): use `nominal_rate_hz` (Rule #20 deterministic fallback)
- `dt > kMaxDt` (e.g. 100 ms — sample drop): reject sample + log (Rule #13)
- `dt < 0` (clock rollback): reject + log

**Tests**: 9 essentials + per-EKF adversarial fixtures

**Effort**: 6h

---

### 6.3 Session B.3 — `StateExtrapolator` (sensor-to-now correction)

**Goal**: مُكَوِّن يَأخُذ `(state_at_t_capture, t_capture, t_now)` وَ يُرجِع `state_at_t_now` عَبر forward Euler.

**Files**:
- `core_cpp/include/jihad/gnc/compensators/state_extrapolator.hpp` (new)
- `core_cpp/src/gnc/compensators/state_extrapolator.cpp` (new)
- Tests + integration في `ClosedLoopRunner::tick`

**Algorithm** (simple، Rule #25 self-documenting):

```cpp
// Reference: Stevens, Lewis, Johnson, "Aircraft Control and Simulation"
// (3rd ed., §10.4). Forward Euler extrapolation of measurement-time state
// to current-tick time. The body kinematics propagation:
//   x(t_now) = x(t_capture) + v(t_capture) * (t_now - t_capture)
NavState extrapolate(const NavState& measured,
                     uint64_t t_capture_us,
                     uint64_t t_now_us) noexcept {
  const Scalar dt_s = static_cast<Scalar>(t_now_us - t_capture_us) * 1e-6;
  JIHAD_ASSERT(dt_s >= 0.0 && dt_s <= kMaxExtrapolationDt_s);  // Rule #32
  NavState now = measured;
  now.position_m += measured.velocity_m_s * dt_s;
  now.velocity_m_s += measured.accel_m_s2 * dt_s;
  // Attitude integration via quaternion (jihad/math/quaternion.hpp helper)
  now.attitude_q = jihad::math::integrate_quat(
      measured.attitude_q, measured.omega_rad_s, dt_s);
  return now;
}
```

**Tests**: 9 essentials + extrapolation accuracy test (انْحِراف < 1% لِـ dt ≤ 30 ms على non-maneuvering vehicle)

**Effort**: 5h

---

### 6.4 Session B.4 — Integration into `ClosedLoopRunner::tick`

**Goal**: الـ tick يَأخُذ `t_now` صَريحاً، يُمَرِّر الـ sample timestamp إلى الـ EKF + الـ extrapolator.

**Files**:
- `core_cpp/src/sim/closed_loop_runner.cpp::tick` — refactor
- `core_cpp/tests/test_closed_loop_runner.cpp` — extend (لا regression)

**Tests**: regression suite (957+ tests) لازِم يَبقى أَخضَر (Rule #20).

**Effort**: 6h

---

## 7. Phase C — Smith Predictor C++ Library

### 7.1 Session C.1 — `IDelayCompensator` interface + `PassThroughCompensator`

**Goal**: الـ abstract interface الَّتي يَرِثها كُلّ compensator، + الـ NoOp default.

**Files**:
- `core_cpp/include/jihad/gnc/delay_compensator.hpp`
- `core_cpp/src/gnc/compensators/pass_through_compensator.cpp`
- `core_cpp/tests/interfaces/test_delay_compensator_contract.cpp` (Rule #30 TYPED_TEST_SUITE founding)

**Interface**:

```cpp
namespace jihad::gnc {

class IDelayCompensator {
 public:
  virtual ~IDelayCompensator() = default;

  // The compensator receives the latest measurement + its timestamp,
  // and returns a corrected state estimate at the current tick time.
  // Returns std::nullopt if the compensator is unable to compensate
  // (e.g. delay exceeds maximum supported) — caller falls back to raw.
  virtual std::optional<NavState> compensate(
      const NavState& measured_state,
      uint64_t measurement_timestamp_us,
      uint64_t current_tick_us) noexcept = 0;

  // Reset the internal state (for new run / fault recovery).
  virtual void reset() noexcept = 0;

  // Diagnostic: what delay does this compensator believe it is correcting?
  [[nodiscard]] virtual Scalar nominal_delay_s() const noexcept = 0;

  // Self-identification for logging (Rule #33 observability).
  [[nodiscard]] virtual const char* kind() const noexcept = 0;
};

}  // namespace jihad::gnc
```

**Contract tests** (Rule #30):
- Output finite عِندَ valid input
- `reset()` يُعيد الـ state إلى deterministic baseline
- Adversarial: NaN input → returns nullopt (لا crash)
- Determinism: نَفس input → نَفس output bit-identical

**Effort**: 6h

---

### 7.2 Session C.2 — `PredictiveStateCompensator` (Smith Predictor)

**Goal**: implementation لِـ Smith Predictor الكلاسيكيّ.

**Files**:
- `core_cpp/include/jihad/gnc/compensators/predictive_state_compensator.hpp`
- `core_cpp/src/gnc/compensators/predictive_state_compensator.cpp`
- `core_cpp/tests/test_predictive_state_compensator.cpp`

**Algorithm** (Smith 1957):

```cpp
// Reference: Smith, O. J. M. (1957). "Closer Control of Loops with Dead
// Time." Chemical Engineering Progress, 53(5), 217-219. The compensator
// uses an internal model of the plant + the known delay to predict the
// state at t_now from the measurement at t_capture.
//
// Pattern (Rule #25 named intermediate variables):
//   1. Plant model: dx/dt = A·x + B·u   (linearized via Padé approximant)
//   2. Predict: x_predicted = x_measured + integral of (A·x + B·u) over delay
//   3. Use x_predicted as the controller's input (not x_measured)

namespace jihad::gnc::compensators {

class PredictiveStateCompensator final : public IDelayCompensator {
 public:
  PredictiveStateCompensator(
      Scalar nominal_delay_s,
      const PlantModel& plant,                  // A, B matrices
      Scalar max_extrapolation_factor = 2.0);   // reject if dt > 2× nominal

  std::optional<NavState> compensate(
      const NavState& measured_state,
      uint64_t measurement_timestamp_us,
      uint64_t current_tick_us) noexcept override;

  void reset() noexcept override;
  [[nodiscard]] Scalar nominal_delay_s() const noexcept override;
  [[nodiscard]] const char* kind() const noexcept override { return "predictive_state"; }

 private:
  Scalar nominal_delay_s_;
  PlantModel plant_;
  Scalar max_extrapolation_factor_;
  // Ring buffer of past control commands (for Smith Predictor's u(t-tau) term)
  std::array<ControlCmd, kCommandHistoryDepth> u_history_;
  std::array<uint64_t,  kCommandHistoryDepth> u_history_t_;
  size_t u_history_index_ = 0;
};

}
```

**Adversarial tests** (Rule #12):
- `measurement_timestamp_us > current_tick_us` (future-dated) → returns nullopt
- `dt > max_extrapolation_factor × nominal_delay_s` → returns nullopt
- Plant matrix singular → returns nullopt + log
- Command history empty → returns measured (no prediction possible)

**Baseline anchor** (Rule #19):
- Citation: Smith 1957 Fig. 3 step response لِـ first-order plant + 5s delay
- CSV: `core_cpp/tests/baselines/predictive_state_compensator/smith_1957_first_order_5s_delay.csv`
- Tolerance: ±10% (الـ paper لا يَنشُر الـ exact gains، نَستَخدِم industry typical)

**Effort**: 9h (algorithm + tests + baseline + Rule #30 derived class registration)

---

### 7.3 Session C.3 — Smith Predictor → integration in `ClosedLoopRunner`

**Goal**: الـ `tick` يَستَخدِم الـ compensator حَسَب الـ controller config.

**Files**:
- `core_cpp/src/sim/closed_loop_runner.cpp::tick` — يَأخُذ `IDelayCompensator&` parameter
- `core_cpp/src/sim/closed_loop_runner.cpp` constructor — يَستَلِم الـ compensator مِن الـ factory (pre-allocated، Rule #26 no heap)

**Default**: `PassThroughCompensator` (لا تَغَيُّر سُلوكيّ — Rule #20 bit-exact backward compat)

**Tests**: 957+ regression tests لازِم يَبقَوا أَخضَر مَع الـ default compensator.

**Effort**: 9h (refactor + regression + Rule #30 contract suite extension لِكُلّ controller)

---

## 8. Phase D — Padé Approximation Library

### 8.1 Session D.1 — `rational_delay_approximant` (Padé) library

**Goal**: function pure تَحسُب الـ Padé approximant لِـ `e^(-s*tau)` بِـ order قابِل لِلتَكوين.

**Files**:
- `core_cpp/include/jihad/math/delay_approximant.hpp`
- `core_cpp/src/math/delay_approximant.cpp`
- `core_cpp/tests/test_delay_approximant.cpp`

**API**:

```cpp
namespace jihad::math {

// Returns the Padé approximation of e^(-s*tau) of given order as a
// rational transfer function (numerator, denominator polynomials).
//
// Reference: Padé, H. E. (1892). "Sur la représentation approchée d'une
// fonction par des fractions rationnelles." Annales scientifiques de
// l'École Normale Supérieure, Vol. 9, supp. 3, 1-93.
//
// Order [1, 5] supported (higher orders numerically unstable on float).
//
// Example: pade(tau=0.030, order=2) returns:
//   numerator = [1, -30,    600]
//   denominator = [1, +30,    600]
struct DelayApproximant {
  std::vector<Scalar> numerator;    // ascending power of s
  std::vector<Scalar> denominator;
  Scalar tau_s;
  int order;
};

[[nodiscard]] DelayApproximant rational_delay_approximant(
    Scalar tau_s,
    int order) noexcept(false);  // throws std::invalid_argument on bad input

}
```

**Tests**:
- Order 1 case: matches `e^(-s*tau) ≈ (1 - s*tau/2) / (1 + s*tau/2)` analytically
- Order 2, 3, 4, 5: matches published Padé table (Higham 2008, "Functions of Matrices")
- Adversarial: `tau < 0` → throws
- Adversarial: `order < 1 || order > 5` → throws
- Adversarial: `tau` NaN/Inf → throws

**Effort**: 7h

---

### 8.2 Session D.2 — Integration في design tools (LQR + H∞)

**Goal**: عِندَ بِناء الـ LQR / H∞ plant model، إضافَة الـ Padé approximant كَ additional state.

**Files**:
- `tools/build_lqr_gains.py` — يَأخُذ `--delay-ms` flag، يُضيف الـ Padé states إلى الـ A، B matrices قَبل DARE
- `tools/build_hinf_gains.py` — نَفس
- `tools/tests/test_build_lqr_with_delay.py`

**Algorithm** (للـ LQR):

```python
# Augment plant: x_augmented = [x_original, padé_states]
# A_aug = [[A_orig, B_orig·padé_C], [0, padé_A]]
# B_aug = [[0], [padé_B]]
# Solve DARE on augmented system → K_aug = [K_orig | K_pade]
```

**Tests**: parity مَع manual Smith Predictor result (الـ Padé + LQR ≈ Smith على linear plant)

**Effort**: 7h

---

## 9. Phase E — Per-Controller Integration

كُلّ session هُنا تُغَلِّف controller واحِد بِـ `IDelayCompensator` + تُسَجِّله في `DELAY_COMPENSATION_REGISTRY.yaml`.

### 9.1 الـ Session Template (يُتبَع لِكُلّ controller)

**Files per controller**:
- `core_cpp/include/jihad/gnc/<controller>.hpp` — extend constructor بِـ `IDelayCompensator&` (default = `PassThroughCompensator`)
- `core_cpp/src/gnc/<controller>.cpp` — wire الـ compensator في `compute()`
- `core_cpp/tests/test_<controller>_with_delay.cpp` — adversarial + baseline + parity tests
- `docs/system/MDB.yaml::algorithms.<id>` — add `supports_delay_compensation: {true | declared_but_passthrough | false}` (mirror Rule #46 pattern)
- `docs/system/DELAY_COMPENSATION_REGISTRY.yaml` — entry لِلـ controller

**Tests (essential 9)**:
1. Adversarial: NaN delay → falls back to PassThrough + log
2. Baseline: مَع PassThrough = bit-exact مَع pre-fix (Rule #20)
3. 4-axis parity
4. Wire schema
5. Acceptance: delay_margin_ms ≥ 15 ms (Rule #17 extension)
6. Fault injection: corrupt timestamp → reject
7. Mission journey
8. Physics compatibility
9. Reproducibility

**Closure note**: «E.<N>: <controller> integrated مع IDelayCompensator، PassThrough default keeps bit-exact، Smith Predictor opt-in via DELAY_COMPENSATION_REGISTRY، N+M tests pass، MDB.yaml supports_delay_compensation=<value>، Rule #46 cross-reference».

### 9.2 الـ Controllers Schedule

| # | Controller | Effort | supports_delay_compensation | Notes |
|---|---|---|---|---|
| E.1 | PID | 3h | `true` | الأَبسَط — pattern reference لِلباقي |
| E.2 | Three-loop autopilot | 4h | `true` | Jackson baseline regression حَرِجَة (Rule #19) |
| E.3 | LQR | 4h | `true` | Padé augmentation في الـ design tool (D.2) |
| E.4 | H∞ | 5h | `true` | الـ Riccati يُحَلّ مَع الـ Padé states |
| E.5 | INDI | 4h | `declared_but_passthrough` | الـ INDI inherently delay-aware (uses sensed angular accel) — wire-through follow-up |
| E.6 | SMC | 3h | `true` | Smith Predictor straightforward |
| E.7 | LinearMPC | 5h | `true` | الـ MPC horizon يُمَدَّد لِيَشمَل الـ delay |
| E.8 | NonlinearMPC | 4h | `false` | الـ NMPC يَحُلّ trajectory كامِلَة — لا يُمكِن wrapping |
| E.9 | Adaptive-L1 | 3h | `declared_but_passthrough` | الـ L1 reference model يَأخُذ الـ delay implicitly |
| E.10 | PID-Cascade | 3h | `true` | inherit مِن PID pattern |

**Total**: 38h

---

## 10. Phase F — Acceptance Metric Extension (Rule #17 amendment)

### 10.1 Session F.1 — Add `delay_margin_ms` كَ 9th metric

**Goal**: تَوسيع `AcceptanceReport` Pydantic + `AcceptanceMetrics` C++ struct لِيَحوي `delay_margin_ms` (الـ amount of extra delay الَّذي يَتَحَمَّله النِظام قَبل instability).

**Files**:
- `py_glue/m13_py/server/acceptance.py::AcceptanceReport` — add field
- `core_cpp/include/jihad/design/acceptance_metrics.hpp::AcceptanceMetrics` — add field
- `core_cpp/src/design/delay_margin_analyzer.cpp` (new) — يَحسُب الـ delay margin مِن الـ Bode plot
- `AGENTS.md::Rule #17` — amendment: 8 → 9 canonical metrics
- `docs/system/KPI_FORMULA_REGISTRY.yaml` — add `delay_margin_ms` formula + citation

**Algorithm** (Bode):

```
delay_margin_s = phase_margin_rad / gain_crossover_frequency_rad_s
delay_margin_ms = delay_margin_s × 1000
```

Citation: Franklin, Powell, Emami-Naeini, "Feedback Control of Dynamic Systems", 8th ed., §6.7.

**Threshold** (Rule #17 amendment): `delay_margin_ms ≥ measured loop_budget × 1.5` (safety factor 1.5×)

**Tests**: 9 essentials + Stevens published delay margin table (Stevens, Lewis, Johnson §10.5 fig 10.18)

**Effort**: 6h

---

### 10.2 Session F.2 — Verify endpoint + UI badge

**Goal**: الـ `/api/verify` يُرجِع `delay_margin_ms`، Page 4.5 يَعرِضه كَ badge.

**Files**:
- `py_glue/m13_py/server/verify.py` — extend
- `web/src/views/stage4/Page45Review.vue` — add badge (mirror الـ gain_margin badge pattern)
- `web/src/components/AcceptanceBadge.vue` — accept `metric=delay_margin_ms`
- `web/src/views/stage4/__tests__/Page45Review.spec.ts` — mount test

**Tests**: 9 essentials + Rule #36 output provenance (الـ badge يَأتي مِن backend، لَيس fabricated)

**Effort**: 6h

---

## 11. Phase G — Simulation Delay Injection

### 11.1 Session G.1 — `BusDelayModel` (transport delay simulation)

**Goal**: نَموذَج يَضيف delay قابِل لِلتَكوين على الـ samples قَبل وُصولها لِلـ EKF.

**Files**:
- `core_cpp/include/jihad/sim/sensor_models/bus_delay_model.hpp` (new)
- `core_cpp/src/sim/sensor_models/bus_delay_model.cpp`
- Pydantic `_BusDelayInjection` (mirror `SensorFaultInjection` pattern — fault injection plan)

**Algorithm**: Ring buffer مَع configurable delay (similar to Rule #26 SPSC ring).

**Tests**: 9 essentials

**Effort**: 6h

---

### 11.2 Session G.2 — Adversarial delay injection test suite

**Goal**: لِكُلّ controller، اختبار «inject 30 ms delay during run، verify the controller stays stable».

**Files**:
- `core_cpp/tests/adversarial/test_delay_injection_three_loop.cpp`
- `core_cpp/tests/adversarial/test_delay_injection_lqr.cpp`
- ... × 10 controllers

**Pattern** (Rule #12):

```cpp
TEST(DelayInjectionAdversarial, ThreeLoopSurvives30msDelay) {
  auto compensator = std::make_unique<PredictiveStateCompensator>(
      0.030 /* nominal_delay_s */, plant_model);
  auto controller = ThreeLoopAutopilot::Make(default_config);

  BusDelayModel delay_injector(0.030);  // 30 ms transport delay
  ClosedLoopRunner runner(simulator, controller, *compensator, delay_injector);

  auto result = runner.run(10.0 /* sim_duration_s */);

  EXPECT_TRUE(result.stable);  // No instability
  EXPECT_LT(result.peak_amplitude, kStabilityThreshold);
}
```

**Effort**: 8h (× 10 controllers fans out)

---

### 11.3 Session G.3 — Monte Carlo delay dispersion (joins Phase 15 of fault injection plan)

**Goal**: dispersion category «delay variation ±20%» يُضاف إلى `DISPERSION_REGISTRY.yaml`.

**Files**:
- `docs/system/DISPERSION_REGISTRY.yaml` — add `delay_dispersion`
- `core_cpp/src/sim/dispersions/delay_dispersion.cpp`
- `py_glue/m13_py/server/_dispersions/delay.py`

**Tests**: integration مع MC framework (Phase 15 من fault injection plan).

**Effort**: 6h

---

## 12. Phase H — Wizard UI

### 12.1 Session H.1 — Stage 3.4 `<DelayCompensationPanel>`

**Goal**: الـ operator يَرى الـ latency budget لِلـ board المُختار + يَختار الـ compensation method.

**Files**:
- `web/src/components/wizard/DelayCompensationPanel.vue` (new)
- `web/src/types/gnc.ts::DelayCompensationConfig` interface (Rule #14 mirror Pydantic)
- `web/src/stores/useGncStore.ts::delayCompensation` ref
- `web/src/api/gnc.ts::fetchLatencyBudget(boardId, controllerId)` — Rule #49 (caller mounted في Page34Control)
- Mount tests (Rule #31 Layer 1 + Rule #57 mount-test)

**UI sketch**:

```vue
<DelayCompensationPanel>
  <h4>Latency budget — Pixhawk 6X + Three-loop</h4>
  <table>
    <tr><td>Sensor read (IMU)</td><td>0.250 ms</td></tr>
    <tr><td>Controller compute</td><td>1.500 ms</td></tr>
    <tr><td>Actuator transport</td><td>0.100 ms</td></tr>
    <tr><td>Mechanical (tau_servo)</td><td>25.000 ms</td></tr>
    <tr><th>Total loop delay</th><th>26.850 ms</th></tr>
  </table>

  <RadioGroup v-model="method">
    <option value="passthrough">None (delay = 0, pre-2026-06-04 behavior)</option>
    <option value="state_extrapolation">State extrapolation (cheap, ≤ 10 ms delay)</option>
    <option value="smith_predictor">Smith Predictor (full compensation)</option>
    <option value="pade_design">Padé-augmented design (LQR/H∞ only)</option>
  </RadioGroup>

  <p v-if="method === 'passthrough'" class="warning">
    ⚠️ Pre-fix behavior. Acceptance delay_margin_ms will be {{ delay_margin }} ms — below recommended 1.5× total loop delay.
  </p>
</DelayCompensationPanel>
```

**Tests**: 18 mount tests (similar to Page12Frame)

**Effort**: 7h

---

### 12.2 Session H.2 — Stage 4.5 Verify badge + estimate label (Rule #34)

**Goal**: الـ Verify page يَعرِض `delay_margin_ms` بادج مَع الـ traffic light.

**Files**:
- `web/src/views/stage4/Page45Review.vue` — extend (mirror gain_margin pattern)
- Test mount (Rule #57)

**Effort**: 4h

---

### 12.3 Session H.3 — Run-result identity binding للـ delay config (Rule #73 extension)

**Goal**: الـ `RunRequest.delay_compensation_config_version` لِيُربَط الـ run بِالـ delay config المُستَخدَم.

**Files**:
- `py_glue/m13_py/server/schemas.py::RunRequest` — extend (Rule #73)
- `web/src/api/sim.ts` — forward

**Effort**: 7h

---

## 13. Phase I — Embedded / Bridge Integration

### 13.1 Session I.1 — Bridge Daemon timestamp propagation

**Goal**: الـ Bridge Daemon يَنقُل الـ sensor timestamp إلى الـ controller، لَيس فَقَط الـ relay timestamp.

**Files**:
- `core_cpp/src/bridge/bridge_daemon.cpp` — extend الـ message format بِـ `sensor_timestamp_us` field
- `embedded/protocols/bridge_v1.hpp` — schema bump (v1 → v2)
- Migration tool: `tools/migrate_bridge_v1_to_v2.py` (Rule #24 — schema versioning)

**Tests**: 9 essentials + parity test (الـ controller يَستَلِم نَفس الـ timestamp الَّذي الـ sensor أَنتَجَه)

**Effort**: 8h

---

### 13.2 Session I.2 — RT scheduler WCET enforcement + delay logging

**Goal**: الـ scheduler يَقيس الـ actual WCET كُلّ tick + يَكتُب delay log entry (Rule #33).

**Files**:
- `embedded/runtime/wcet_monitor.cpp` — extend (الـ infra مَوجود)
- `core_cpp/src/rt/rt_watchdog.cpp` — log violation عِندَ WCET > budget × 2

**Effort**: 8h

---

### 13.3 Session I.3 — HIL bench end-to-end latency measurement

**Goal**: على الـ HIL bench (Pixhawk-6X + simulated airframe)، قِياس فِعليّ لِلـ loop latency.

**Files**:
- `embedded/tests/hil/test_loop_latency_pixhawk6x.cpp` (new)
- Update `LATENCY_BUDGET.yaml` بِالـ measured numbers

**Effort**: 8h

---

## 14. Phase J — Rule #75 Founding + Documentation

### 14.1 Session J.1 — Rule #75 «Delay-Aware Control Design Discipline» founding

**Goal**: تَأسيس Rule #75 في `AGENTS.md`، يَفرِض كُلّ controller DAL ≥ B يَكون delay-aware.

**Files**:
- `AGENTS.md` — add Rule #75 body (full template كَ Rule #66-#74)
- Add F75 fault class
- Add السُؤال 67 في الـ checklist
- Add «overlay» في الـ السُؤال الحاسِم
- Update fault counter (74 → 75)
- Add cross-reference table

**Rule #75 statement** (preview):

> **«كُلّ controller DAL ≥ B في `core_cpp/src/gnc/` يَجِب أن يَكون delay-aware: (1) يَقبَل `IDelayCompensator&` في الـ constructor، (2) يَستَهلِك الـ `timestamp_us` من الـ sensor sample (لَيس wall clock)، (3) يُسَجَّل في `MDB.yaml::supports_delay_compensation: {true | declared_but_passthrough | false}` + matching MOCK_DEBT entry لِلـ `declared_but_passthrough`، (4) يَجتاز delay-injection adversarial test (Rule #12 extension) — أيّ controller بِدون = blocker. الـ acceptance metric #9 `delay_margin_ms` ≥ 1.5× total loop delay (Rule #17 amendment).»**

**Effort**: 5h

---

### 14.2 Session J.2 — Documentation sweep

**Goal**: تَحديث `MOCK_DEBT.yaml` + `DEPRECATIONS.yaml` + `BASELINE_REGISTRY.yaml` + `APPROXIMATION_REGISTRY.yaml`.

**Files**:
- `MOCK_DEBT.yaml` — close `latency-budget-baseline-incomplete` entries (بَعد K.3)
- `DEPRECATIONS.yaml` — deprecate الـ pre-Rule-#75 controller constructors (مَع `remove_by_session: J-R8.x`)
- `BASELINE_REGISTRY.yaml` — register Smith 1957 + Stevens §10 baselines
- `APPROXIMATION_REGISTRY.yaml` — register Padé approximation contract

**Effort**: 3h

---

## 15. Phase K — Cross-Cutting CI Gates + Final Sweep

### 15.1 Session K.1 — `check_delay_compensation.py` CI gate

**Goal**: gate يَفرِض كُلّ controller DAL ≥ B لَه `supports_delay_compensation` + matching IDelayCompensator constructor.

**Files**:
- `tools/check_delay_compensation.py`
- `tools/tests/test_check_delay_compensation.py` (Rule #59 ≥ 5 tests)
- Wire في `.github/workflows/test.yml` (advisory أَوَّلاً، blocking بَعد wire-throughs)

**Effort**: 5h

---

### 15.2 Session K.2 — `check_smith_predictor_parity.py` CI gate

**Goal**: gate يَفحَص الـ Smith Predictor يُعطي نَفس النَتيجَة عَبر C++ / Python / WASM / firmware (R2 4-axis).

**Files**:
- `tools/check_smith_predictor_parity.py`
- Test fixture: single Smith Predictor run، 4 implementations

**Effort**: 6h

---

### 15.3 Session K.3 — HIL bench measurements update (closes MOCK_DEBT)

**Goal**: قِياس الـ 24 estimated budgets الباقيَة على الـ HIL bench، إغلاق MOCK_DEBT entry.

**Effort**: 5h

---

## 16. الـ Cross-Cutting CI Gates (Summary)

| Gate | الـ session الَّتي تُنشِئه | Wired blocking |
|---|---|---|
| `check_latency_budget.py` | A.1 | بَعد K.3 (الـ 24 estimated entries closed) |
| `check_delay_compensation.py` | K.1 | بَعد E.10 (كُلّ الـ 10 controllers wired) |
| `check_smith_predictor_parity.py` | K.2 | بَعد C.3 |
| `check_delay_margin.py` | F.1 | بَعد F.2 |

---

## 17. الـ Rules المَحفوظَة (Rule Compliance Audit)

| Rule | كَيف تَتَكامَل الـ خطة |
|---|---|
| **#1** Backend-First | كُلّ UI control في H.1/H.2/H.3 لَه matching backend endpoint قَبله |
| **#10** Consumer Reach | `LATENCY_BUDGET.yaml` consumer = `delay_resolver.py` + `latency_budget.cpp` |
| **#11** Session Closure | كُلّ session تُحَدِّث `PENDING_PLAN.md` |
| **#12** Adversarial | كُلّ controller + compensator لَه `test_<name>_adversarial.cpp` |
| **#13** Fail-Loud | الـ compensator يَرفُض NaN delay بِـ log + return nullopt، لا silent default |
| **#14** Schema Parity | كُلّ TS `DelayCompensationConfig` ↔ Pydantic ↔ C++ struct mirror |
| **#15** Root-Cause | الـ خطة تُعالِج الـ root cause (delay مَفهوم مَفقود) لا الـ symptom (instability في specific controller) |
| **#16** Runtime Reach | كُلّ UI option في H.1 لَها runtime consumer مُؤَكَّد بِـ grep |
| **#17** Acceptance | 8 → 9 metrics extension (F.1) |
| **#19** Industry Baseline | Smith 1957 + Stevens §10 baselines (C.2 + F.1) |
| **#20** Determinism | Default = PassThrough = bit-exact backward compat |
| **#23** Reusability | `IDelayCompensator` shared interface، PassThrough + Predictive + Extrapolator يَرِثونه |
| **#24** Extensibility | `compensators/` plugin folder + registry entry — adding new compensator = new file + 1 YAML entry |
| **#25** Self-Documenting | كُلّ scalar يَحمِل unit suffix (`_us`، `_ms`، `_s`، `_rad_s`) |
| **#26** Real-Time Bounded | كُلّ compensator يَستَخدِم static-allocated ring buffer (لا heap في hot path) |
| **#27** Defensive Branching | `switch (method)` في الـ factory يَحوي `default: JIHAD_ASSERT(false)` |
| **#28** Type Safety | `static_cast<Scalar>(...)` صَريح لِكُلّ timestamp arithmetic |
| **#29** Test Priority | كُلّ session تَجتاز الـ 9 essentials + الـ profile=quick |
| **#30** Interface Contract | `IDelayCompensator` لَه TYPED_TEST_SUITE في `core_cpp/tests/interfaces/` |
| **#32** Physical Envelope | `delay_us` bounds: 0 ≤ delay ≤ 200_000 (200 ms hard ceiling) في `PHYSICAL_ENVELOPE.yaml` |
| **#33** Observability | كُلّ rejection يَخرُج كَ structured log: `event_type: DELAY_COMPENSATION_REJECTED` |
| **#34** Approximation Fidelity | Padé approximant مُسَجَّل في `APPROXIMATION_REGISTRY.yaml` مَع `truth_source: exact e^(-s*tau)` + parity test |
| **#35** Domain-Named Identifiers | `PredictiveStateCompensator` (concept) لا `SmithCompensator` (citation in comment فَقَط) |
| **#36** Output Provenance | الـ `delay_margin_ms` badge يَأتي من `response.acceptance_report.delay_margin_ms` |
| **#37** Input-Derived Physics | الـ delay مُشتَقّ مِن board + sensor + controller، لا hardcoded literal |
| **#42** Forbidden Stdlib | لا `setjmp/longjmp` لِلـ delay handling (يَكسِر RAII) |
| **#46** Scheduled Gains | الـ compensator design يَتبَع نَفس pattern (`supports_delay_compensation`) |
| **#47** UI Exposure | كُلّ Pydantic field في `DelayCompensationConfig` يَحمِل `audience: operator` |
| **#49** UI Surface Reach | كُلّ `fetchLatencyBudget` exported function لَه Vue caller |
| **#58** Rule-System Self-Audit | Rule #75 founded عَبر هذه الخطة |
| **#59** Test-the-Tester | كُلّ CI gate جَديد لَه `tools/tests/test_check_*.py` بِـ ≥ 5 tests |
| **#62** Registry Taxonomy | `LATENCY_BUDGET.yaml` + `DELAY_COMPENSATION_REGISTRY.yaml` لَهُما `taxonomy:` block |
| **#66** Durable Evidence | الـ measured latencies تُحفَظ في YAML (durable)، لَيس in-memory |
| **#73** Run-Result Identity | الـ run snapshot يَحوي `delay_compensation_config_version` |
| **#74** Cross-Field Invariant | `loop_budget.sensor_to_actuator_us` يَجِب أن يَكون مَجموع الـ components (cross-field check) |

---

## 18. Risk Register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Bit-exact regression لِأَيّ مِن الـ 957 tests الحاليَّة | Medium | Critical | Default = PassThrough، الـ test suite يَبقى أَخضَر في كُلّ session |
| HIL bench غَير مَتاح لِـ K.3 | High | Medium | الـ measured budgets يُؤَجَّلون لِـ J-R7.LATENCY.K.3 + MOCK_DEBT entry يَتَتَبَّع |
| الـ Padé approximant عَدَدياً غَير مُستَقِرّ على الـ ARM float | Medium | High | Order limit ≤ 5 + `static_assert` على الـ coefficients + adversarial test مَع small `tau` (< 1 ms) + large `tau` (> 100 ms) |
| Smith Predictor يَكسِب stability لِلـ stable plants لَكِنّ يَفقُد robustness لِلـ uncertainty plants | Medium | Medium | الـ comp parameter `max_extrapolation_factor` يَحُدّ الـ extrapolation + الـ acceptance metric `delay_margin_ms` يَفحَص robustness |
| الـ embedded WCET measurement يَفشَل لِسَبَب hardware (rare interrupt) | Low | High | Padding factor 1.5× في `delay_margin_ms_minimum` threshold |
| Subagent يَفهَم الـ plan خَطَأً + يَكتُب `SmithCompensator` بَدَل `PredictiveStateCompensator` | Medium | Low | الـ prompt يَفرِض الـ pattern reference: «Read AGENTS.md Rule #35 + قِسم 3.2 في DELAY_COMPENSATION_MASTER_PLAN.md قَبل الـ بِدء» |

---

## 19. Success Criteria

الـ plan يُعتَبَر مُكتَمِلاً عِندَما:

1. ✅ كُلّ الـ 10 controllers DAL ≥ B تَحوي `IDelayCompensator&` في الـ constructor
2. ✅ كُلّ المَعارِك في `MDB.yaml::supports_delay_compensation` مُحَدَّدَة (`true`/`declared_but_passthrough`/`false`)
3. ✅ `delay_margin_ms` يَدخُل الـ acceptance report كَ 9th canonical metric
4. ✅ `delay_margin_ms ≥ 1.5 × loop_budget` لِكُلّ controller على الـ default board
5. ✅ Rule #75 founded في `AGENTS.md` + F75 fault class + Question #67
6. ✅ الـ 5 CI gates الجَديدَة blocking (لا advisory)
7. ✅ 38 sessions مُغلَقَة في `PENDING_PLAN.md`
8. ✅ Default = PassThrough → 957+ regression tests pass bit-exact (Rule #20)
9. ✅ Wizard Stage 3.4 يَعرِض الـ panel + Stage 4.5 يَعرِض الـ badge
10. ✅ HIL bench measurements في `LATENCY_BUDGET.yaml` لِـ ≥ 3 boards
11. ✅ MOCK_DEBT::latency-budget-baseline-incomplete مُغلَق
12. ✅ الـ converse-cascade مُكتَمِل: Rule #17 (measurement) ↔ Rule #75 (compensation)

---

## 20. Subagent Prompt Template (لإطلاق الـ sessions)

```
Read in order قَبل البَدء:
  1. AGENTS.md §1 Rules #11 + #12 + #17 + #20 + #23 + #26 + #29 + #30 + #46
  2. AGENTS.md Rule #75 (لَو مَوجود — بَعد J.1)
  3. DELAY_COMPENSATION_MASTER_PLAN.md §<phase>.<session>
  4. الـ Pattern References المُحَدَّدَة في الـ session

Task: <copy session description from plan>

Deliverables:
  - Code files (as listed)
  - Tests (essential 9 + adversarial + baseline anchor)
  - LATENCY_BUDGET.yaml / DELAY_COMPENSATION_REGISTRY.yaml updates (if applicable)
  - MOCK_DEBT entry (if any debt deferred)
  - PENDING_PLAN.md row (Rule #11)

Closure note format:
  «Session <id>: <one-line summary>. <N> tests pass (essential 9 + <K> adversarial).
   Rule #20 bit-exact backward compat maintained (default = PassThrough).
   Rule #75 cross-reference: <how this session contributes>.
   MOCK_DEBT: <new entries OR closed entries>.»

Forbidden patterns:
  - SmithCompensator naming (Rule #35) → PredictiveStateCompensator
  - Hardcoded delay literal (Rule #37) → from LATENCY_BUDGET.yaml
  - silent fallback (Rule #13) → log + return nullopt
  - heap alloc in hot path (Rule #26) → pre-allocated ring buffer
```

---

## 21. Dependency Graph (Visual)

```
A.1 LATENCY_BUDGET.yaml ─┬─→ A.2 compute_loop_latency.py ─→ A.3 HIL measurement
                         │
                         ├─→ B.1 HAL timestamp ─→ B.2 EKF ingest ─→ B.3 Extrapolator ─→ B.4 Runner
                         │
                         ├─→ C.1 IDelayCompensator ─→ C.2 Smith Predictor ─→ C.3 Runner integ
                         │                                                    │
                         └─→ D.1 Padé library ─→ D.2 LQR/H∞ design ──────────┤
                                                                              │
                                                                              ▼
                                                                E.1..E.10 Per-controller integ
                                                                              │
                                              ┌───────────────────────────────┤
                                              ▼                               ▼
                                  F.1 9th acceptance metric         G.2 Adversarial tests
                                              │                               │
                                              ▼                               │
                                  F.2 Verify endpoint + UI                    │
                                              │                               │
                                              ▼                               │
                                  H.1 Stage 3.4 panel ←──────────────────────┘
                                              │
                                              ▼
                                  H.2 Stage 4.5 badge
                                              │
                                              ▼
                                  H.3 Run-result identity
                                              │
                                              ▼
                          I.1 Bridge + I.2 RT scheduler + I.3 HIL e2e
                                              │
                                              ▼
                          J.1 Rule #75 founding + J.2 Documentation
                                              │
                                              ▼
                          K.1 + K.2 + K.3 CI gates blocking + final sweep
                                              │
                                              ▼
                                        ✅ DONE
```

---

## 22. Timeline Estimate (4 different scenarios)

| Scenario | Engineer-hours / week | Total weeks | Calendar |
|---|---|---|---|
| Solo developer، 20h/w | 20 | 17 weeks | ≈ 4 months |
| Solo developer، 40h/w | 40 | 9 weeks | ≈ 2 months |
| 2 developers parallel، 20h/w each | 40 | 9 weeks | ≈ 2 months |
| 3 developers parallel، 40h/w each | 120 | 3 weeks | ≈ 3 weeks |

**Recommendation**: ابدأ Phase A + B + C parallel (3 developers لِكُلّ phase = 1 developer لِـ ~50h عَبر 3 weeks)، ثُمّ phase E مع 3 developers parallel على 10 controllers (≈ 10 days)، ثُمّ F + G + H + I parallel.

---

## 23. الخُلاصَة في 5 نِقاط

1. **الـ time delay مَوجود دائماً** (11-60 ms في loop نَموذَجيّ) لَكِنّ JIHAD اليَوم لا يُعَوِّضه — `grep` يُعطي 0 hits لِـ `smith.predictor`/`pade.approximation`/`delay.compensation`
2. **الـ plan يُغَطّي الـ 4 quadrants** كامِلَة (simulation × real flight × measurement × compensation) عَبر 38 sessions / 340 hours / 11 phases
3. **الـ default = PassThrough** يَحفَظ الـ 957+ regression tests bit-exact (Rule #20) — لا breaking changes
4. **Rule #75 (Delay-Aware Control Design Discipline)** تُؤَسَّس في J.1 + F75 fault class + acceptance metric #9 `delay_margin_ms`
5. **الـ Pattern Reference**: نَفس shape كَ Rule #46 (Scheduled Gains) + Rule #66 (Durable Evidence) + Rule #74 (Cross-Field Invariant) — كُلّ session تَتبَع template J-R7.RULE-N

---

## 24. ما الَّذي **لا** تَفعَله هذه الخطة

لِتَجَنُّب scope creep، الـ plan **لا** يَشمَل:

- ❌ Active disturbance rejection control (ADRC) — مَوضوع مُسَتَقِلّ، يَأتي في Phase L (مُؤَجَّل)
- ❌ Networked control systems (الـ delay عَبر network مَع packet loss) — مَوضوع R8 (multi-vehicle)
- ❌ Sliding-mode control بِـ delay (SMCD) — variant مُتَقَدِّم، يَأتي في J-R8.x
- ❌ Distributed parameter systems (delay مُوَزَّع عَبر الـ structure) — مَوضوع flexible body في FAULT_INJECTION_MASTER_PLAN Phase E
- ❌ Time-varying delay (delay يَتَغَيَّر مَع الـ flight phase) — يُعالَج كَ Phase L follow-up

---

> **End of plan** — هذا المَلَفّ يَحتاج مُراجَعَة + موافَقَة المُستَخدِم قَبل البَدء في Phase A.1. كُلّ تَعديل يُسَجَّل في الـ Change Log (§0) مَع version bump.
