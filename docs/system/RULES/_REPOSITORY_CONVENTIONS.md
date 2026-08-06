# Repository Conventions, Checklists, and Examples

> المصدر السلطوي لاتفاقيات المستودع والـchecklists والأمثلة المنقولة من
> `AGENTS.md`. يُحمّل حسب المسار المتأثر، ولا تُعاد نسخه التفصيلية إلى الفهرس.

## 6. Repo Layout (high-signal entries)

```
core_cpp/             # ground-truth C++ (algorithms، EKF، control، runner)
py_glue/m13_py/       # FastAPI server + pybind11 bindings
web/                  # Vue UI + WASM consumer
embedded/             # ↓ تَفصيل كامِل في §6.1 ↓
apps/                 # CLI tools، mission utilities
tools/                # mcap_replay_audit.py وَأَخَواته
docs/                 # SRs، traceability، compliance
PROGRESS.md           # legacy/status history؛ قد يكون stale
PENDING_PLAN.md       # الحالة النشطة فقط، ≤10 KiB، وسجل إغلاق حالي واحد
docs/system/SESSION_ARCHIVE/INDEX.md # فهرس سجلات الإغلاق التاريخية المبصومة
docs/system/MOCK_DEBT.yaml      # Rule #7 register
docs/system/SOURCE_CATEGORIES.md # Rule #6 classification
docs/system/ALGORITHM_REACH.yaml # Rule #10 register (orphan backends)
tools/check_algorithm_reach.py  # Rule #10 CI gate
HARDWARE_MASTER_PLAN.md
EMBEDDED_RUNTIME_PLAN.md
ROCKET_ENGINEERING_GAPS.md
```

### 6.1 `embedded/` — convention إلزاميَّة (لا يَجوز خَلطها)

> هذه القاعِدَة مَكتوبَة بَعد incident **2026-05-19** حَيث وُضِعَ `rpi_camera_seeker` في `embedded/rpi/` (مَكان HAL factory) بَدَل `embedded/drivers/seeker/rpi_camera_v3/` (مَكان الـ device driver). الـ subagent تَبِعَ الـ plan الَّذي كانَ مَكتوباً بِالـ pattern الخاطِئ، وَلا rule كانَ يَكتَشِف الـ violation. الـ section هُنا تُغلِق الـ gap.
>

```
embedded/
├── drivers/<type>/<chip>/<chip>_driver.{hpp,cpp}   # ⬅ device drivers (نَوع الجِهاز ثُمّ الـ chip)
│   ├── imu/bmi088/bmi088_driver.{hpp,cpp}          # Bosch BMI088 dual-chip IMU
│   ├── imu/icm45686/icm45686_driver.{hpp,cpp}      # InvenSense ICM-45686
│   ├── baro/bmp388/bmp388_driver.{hpp,cpp}         # Bosch BMP388
│   ├── gps/ubx/ubx_gps_driver.{hpp,cpp}            # u-blox UBX protocol
│   ├── mag/, pitot/, power/, actuator/, watchdog/, fault/, seeker/...
│   └── seeker/rpi_camera_v3/rpi_camera_v3_driver.{hpp,cpp}  # Sony IMX708 (RPi Camera v3)
│
├── <platform>/<platform>_*.{hpp,cpp}               # ⬅ HAL factory + stubs لِكُلّ مِنَصَّة (لا drivers هُنا)
│   ├── stm32/stm32_hal_factory.cpp + stm32_hal_stubs.hpp
│   ├── linux/linux_hal_factory.cpp + linux_*.{hpp,cpp}     # i2c, spi, serial, gpio, can, timer, watchdog
│   ├── rpi/                                                # ⚠ مَحجوز لِـ R4.7.3 (Raspberry Pi HAL factory: GPIO PWM via pigpio + I2C IMU). لا تَضَع device drivers هُنا
│   └── px4/                                                # PX4 module pattern reference
│
├── boards/<board>/                                  # ⬅ BSP wiring + board.yaml لِكُلّ target
│   ├── pixhawk_6x/board.yaml + bsp.cpp
│   └── micoair_h743/, jetson_orin/, jihad_micoair_v1/
│
├── hal/                                             # ⬅ pure interfaces (lI* abstract classes)
│   ├── i_imu.hpp, i_baro.hpp, i_mag.hpp, i_gps.hpp, i_pitot.hpp
│   ├── i_seeker.hpp, i_actuator.hpp, i_watchdog.hpp, i_servo.hpp
│   └── hal_types.hpp  # SeekerType, SeekerMode, SeekerFrame, GimbalCommand, ...
│
├── mock/<thing>_mock.hpp                            # ⬅ host-only mocks (mock_seeker.hpp, mock_imu.hpp, ...)
├── fc_stub/, adapter/, bridge daemon/, ws_relay/    # cross-cutting runtime services
├── runtime/, rt/, bootloader/, bus/, protocols/     # RTOS، scheduler، watchdog، bridge، CAN، uORB-lite
├── bench/                                           # tier-1 HIL bench fixtures
└── tests/                                           # cross-folder integration tests
```

**القَواعِد الإلزاميَّة لِكُلّ driver جَديد**:

| القاعِدَة | المُحتَوى | مِثال (BMI088) |
| --- | --- | --- |
| **Path** | `embedded/drivers/<type>/<chip>/<chip>_driver.{hpp,cpp}` | `embedded/drivers/imu/bmi088/bmi088_driver.{hpp,cpp}` |
| **Namespace** | `jihad::drivers::<chip>` | `jihad::drivers::bmi088` |
| **Class** | `<ChipName>Driver` (CamelCase) | `class Bmi088Driver : public jihad::hal::IIMU` |
| **Inherits** | الـ HAL interface المُقابِل (`hal::I<Type>`) | `public jihad::hal::IIMU` |
| **Includes test** | `core_cpp/tests/test_<chip>_driver.cpp` | `test_bmi088_driver.cpp` |
| **CMake** | يُسَجَّل في `embedded/drivers/<type>/<chip>/CMakeLists.txt` (مَحَلِّيّ، لَيس root) | لِلـ build modularity |

**الـ anti-pattern** (لا تَفعَل):

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
| --- | --- | --- |
| `embedded/rpi/rpi_camera_seeker.{hpp,cpp}` | `embedded/drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.{hpp,cpp}` | `embedded/rpi/` لِلـ HAL factory فَقَط |
| `embedded/stm32/stm32_ir_seeker.{hpp,cpp}` | `embedded/drivers/seeker/flir_boson/flir_boson_driver.{hpp,cpp}` | الـ chip name، لَيس الـ platform name |
| `embedded/drivers/bmi088.hpp` (مُسَطَّح) | `embedded/drivers/imu/bmi088/bmi088_driver.hpp` (مُتَدَرِّج) | يَجِب `<type>/<chip>/` |
| `jihad::embedded::rpi::RpiCameraSeeker` | `jihad::drivers::rpi_camera_v3::RpiCameraV3Driver` | namespace يَعكِس الـ path |

**قَبل فَتح PR / إغلاق session بِـ driver جَديد** — checklist (manual حَتّى نَكتُب `tools/check_directory_layout.py`):

1. الـ path يَتبَع `embedded/drivers/<type>/<chip>/<chip>_driver.{hpp,cpp}` ؟
2. الـ namespace = `jihad::drivers::<chip>` ؟
3. الـ class اسمها `<Chip>Driver` ؟
4. تَرِث مِن `jihad::hal::I<Type>` المُناسِب ؟ (أَو مُبَرَّر صَراحَةً لِماذا لا)
5. CMakeLists.txt مُحَلِّيّ يُسَجِّلها (لَيس root فَقَط)؟
6. الـ test file اسمها `test_<chip>_driver.cpp` ؟

**Subagent prompts**: عِندَ إطلاق subagent لِكِتابَة driver جَديد، الـ prompt يَجِب أن يَحوي صَراحَةً:
> «اقرَأ `embedded/drivers/imu/bmi088/bmi088_driver.{hpp,cpp}` كَـ pattern reference قَبل البَدء. الـ path الجَديد يَجِب أن يَتبَع `embedded/drivers/<type>/<chip>/<chip>_driver.{hpp,cpp}` بِغَضّ النَظَر عَن أَيّ path مَكتوب في الـ plan.»

هذا يَمنَع تَكرار incident 2026-05-19.

### 6.1b `core_cpp/src/sim/sensor_models/` — Simulation-only sensor models (مُتَناظِر مَع `core_cpp/src/dynamics/actuator.cpp`)

> هذه القاعِدَة مَكتوبَة بَعد **2026-05-21** session **J-R7.9.5** حَيث المُستَخدِم سَأَل سُؤالاً عَميقاً: «لِماذا الاكشويتر له نموذج اذن؟» و «نموذج الاكشويتر الموجود في حلقة المحاكاة ليس نموذج الدرايفر». الـ session كَشَفَت أنّ نَموذَج الحَسّاس كانَ مُختَلِطاً داخِل `NoisyTruthNavigation` يَفعَل 3 وَظائِف في كلاس واحِد (IMU + GPS + Mag + navigation backend). الـ refactor فَصَل الـ 3 إلى ملَفّات مُسَتَقِلَّة مُتَناظِرَة مَع `SecondOrderActuatorModel`.
>

#### القاعِدَة في سَطر

> **«نَماذِج المُحاكاة لِلحَسّاسات (sensor noise + bandwidth + saturation + latency) تَعيش في `core_cpp/src/sim/sensor_models/<kind>_model.{cpp,hpp}`. الـ drivers الحَقيقيَّة تَعيش في `embedded/drivers/<type>/<chip>/`. لا يَجوز خَلطهما في نَفس الكلاس، وَلا في نَفس الملَفّ.»**
>

#### بِنيَة الـ folder

```
core_cpp/
├── src/sim/sensor_models/        ← مُحاكاة فَقَط (نَموذَج truth corruption)
│   ├── imu_model.cpp             # ضَجيج + bias لِـ IMU
│   ├── gps_model.cpp             # rate-gating + ضَجيج لِـ GPS
│   ├── mag_model.cpp             # quaternion perturbation
│   ├── baro_model.cpp            # (skeleton — J-R7.9.6+)
│   └── pitot_model.cpp           # (skeleton — J-R7.9.6+)
│
└── include/jihad/sim/sensor_models/
    ├── sensor_model_common.hpp   # gauss / gauss_vec3 helpers
    ├── imu_model.hpp             # ImuConfig + ImuModel + ImuSample
    ├── gps_model.hpp             # GpsConfig + GpsModel + GpsSample
    ├── mag_model.hpp
    ├── baro_model.hpp
    └── pitot_model.hpp

embedded/drivers/                  ← هاردوير حَقيقيّ فَقَط (يَكَلَّم SPI/I2C/UART)
├── imu/bmi088/bmi088_driver.cpp  # implements jihad::hal::IIMU
├── imu/icm45686/...
├── baro/bmp388/...
├── mag/bmm150/...
└── gps/ubx/ubx_gps_driver.cpp    # implements jihad::hal::IGPS
```

#### القَواعِد الإلزاميَّة لِكُلّ نَموذَج جَديد

| القاعِدَة | المُحتَوى |
| --- | --- |
| **Path** | `core_cpp/{include/jihad,src}/sim/sensor_models/<kind>_model.{hpp,cpp}` |
| **Namespace** | `jihad::sim::sensor_models` |
| **Class** | `<Kind>Model` (CamelCase، e.g. `ImuModel`، `GpsModel`) |
| **Config struct** | `<Kind>Config` (POD، فَقَط Scalars) |
| **Output struct** | `<Kind>Sample` (POD، نَفس شَكل ما يُنتِجه الـ driver الحَقيقيّ) |
| **RNG** | يُمَرَّر بِالـ reference (`std::mt19937_64&`) — الـ caller يَملِك الـ RNG لِحِفاظ deterministic seed sequence (تَطبيق Rule #20 شَرط #1) |
| **CATEGORY** | `design_only` (مُؤَكَّد J-AUDIT-GREEN 2026-07-04 — كُلّ الـ 7 sensor model TUs تَحمِل `// CATEGORY: design_only`: `imu_model.cpp` / `gps_model.cpp` / `mag_model.cpp` / `baro_model.cpp` / `pitot_model.cpp` / `seeker_los_model.cpp` / `simulated_imu.cpp`). الـ ARM flight archive `jihad_core_flight` لا يَحوي أَيّاً مِنها — الـ nm gate يَفشَل لَو تَسَرَّبَ أَحَدها) |
| **لا dependency على hardware** | الـ نَموذَج يَأخُذ truth state + RNG → يُنتِج Sample. لا SPI، لا I2C، لا interrupts |

#### الـ anti-pattern (لا تَفعَل)

| ❌ خَطَأ | ✅ صَحيح |
| --- | --- |
| `core_cpp/src/gnc/noisy_truth.cpp` يَحوي noise generation داخِل navigation backend | فَصل noise → `sim/sensor_models/imu_model.cpp`، الـ backend يَستَدعي الـ model |
| `embedded/drivers/imu/sim_imu/` (يَخلِط مُحاكاة في مُجَلَّد الـ drivers) | `core_cpp/src/sim/sensor_models/imu_model.cpp` |
| `SensorModel::read()` يَأخُذ SPI handle | `SensorModel::corrupt(truth_state, rng)` يَأخُذ truth |
| نَموذَج يَحفَظ RNG داخِلياً | الـ RNG يُمَرَّر بِالـ reference (caller يَملِكه) — لِلـ deterministic parity (Rule #20) |

#### الـ pattern reference

- IMU: `@/home/yoga/FULL/m13/core_cpp/src/sim/sensor_models/imu_model.cpp`
- GPS (مَع rate-gating): `@/home/yoga/FULL/m13/core_cpp/src/sim/sensor_models/gps_model.cpp`
- Mag (quaternion perturb): `@/home/yoga/FULL/m13/core_cpp/src/sim/sensor_models/mag_model.cpp`

#### الـ Future Direction (J-R7.9.6 + J-R7.9.7 — CLOSED J-AUDIT-GREEN 2026-07-04)

| Session | المُحتَوى | الحالَة |
| --- | --- | --- |
| **J-R7.9.6** | `SimulatedImu : jihad::hal::IIMU` يَلُفّ `ImuModel` — يُوحِّد الواجِهَة بَين sim وَالـ driver الحَقيقيّ. `IdealImu : IIMU` (truth passthrough). الـ EKF تَستَخدِم `IIMU.read()` بَدَل `SimSnapshot` مُباشَرَةً. النَتيجَة: نَفس الـ EKF يَعمَل في الطَيران وَفي المُحاكاة | ✅ CLOSED (IMU-only، اِنظُر MOCK_DEBT::sim-hal-non-imu-sensors-bypass-runner لِلـ GPS/baro/mag/pitot الَّتي لا تَزال تَتَجاوَز الـ HAL في الـ runner) |
| **J-R7.9.7** | نَقل `TruthNavigation` + `NoisyTruthNavigation` إلى ملَفّ `noisy_truth_navigation.cpp` مَع CATEGORY `design_only`. تَرحيل `sensor_models` إلى `design_only` كَذَلِك. الـ `navigation.cpp` يَبقى لِـ EKF15/22 + UKF15 + CKF15 فَقَط (real flight backends) | ✅ CLOSED (كُلّ الـ 7 sensor model TUs + الـ noisy_truth_navigation TU تَحمِل `CATEGORY: design_only`؛ الـ nm gate يَفشَل لَو تَسَرَّبَ أَحَدها إلى `jihad_core_flight`) |

هذه الجَلسات تُغلِق فَجوَة F12 (Runtime Reach gap لِلـ wizard sensor library wiring) بِالكامِل.

#### Clarification — رَبط §6.1b بِـ Rule #6 + Section 6.1 (Audit #07 G1 closure 2026-06-07)

> أُضيفَت بَعد cascade audits (2026-06-07): correction 03:55 (chip/plant) + Audit #07 G1 (sim-side polymorphism) كِلاهُما كانا redundant مَع Rule #6 + Section 6.1. الـ canonical framing التالي يَكفي لِكُلّ السُؤالات الَّتي وَلَّداها.
>

**السُؤال «هَل يَرِث `hal::I<Family>`?»** لَيس dichotomy chip-vs-plant. هو نَتيجَة سُؤالَيْن مُسَتَقِلَّيْن:

1. **هَل يَطير؟** (Rule #6 — `flight_essential` / `flight_optional` / `design_only`)
2. **لَو يَطير، هَل هو chip abstraction أَم algorithm/plant؟** (Section 6.1 — chips تَرِث HAL، algorithms/plants تَستَهلِكها عَبر injected pointers)

**الـ matrix الكامِل**:

| Rule #6 category | Section 6.1 type | المَكان | HAL inheritance |
| --- | --- | --- | --- |
| `flight_essential` / `flight_optional` | chip driver | `embedded/drivers/<type>/<chip>/<chip>_driver.{hpp,cpp}` | ✅ يَرِث `hal::I<Type>` (Section 6.1 enforced) |
| `flight_essential` / `flight_optional` | algorithm / plant مُسَتَخدَم في الـ tick (e.g. EKF، PropulsionModel، LqrController) | `core_cpp/src/{nav,gnc,dynamics}/` + headers في `core_cpp/include/jihad/<domain>/` | ❌ يَستَهلِك HAL عَبر injected pointer (مَثَلاً EKF تَأخُذ `IIMU*`)، لا يَرِث |
| `design_only` | sim noise injector / fault injector / CFD solver / offline tool (e.g. `gps_model.cpp`، `covariance_homing.cpp`، `stability_analyzer.cpp`، `EngineFaultManager`) | `core_cpp/src/{sim,design}/` | ❌ لا حاجَة — لا يَطير |
| `design_only` | chip driver | — | لا instances (chip drivers تَطير دائماً) |

**أَمثِلَة تَشرَح الـ matrix**:

| Entity | Rule #6 | Section 6.1 type | مَكان فِعليّ | HAL يَرِث؟ |
| --- | --- | --- | --- | --- |
| `Bmi088Driver` | `flight_essential` | chip driver | `embedded/drivers/imu/bmi088/` | ✅ يَرِث `hal::IIMU` |
| `Ekf15` | `flight_essential` | algorithm (يَستَهلِك IMU) | `core_cpp/src/nav/` | ❌ يَأخُذ `IIMU*` عَبر `set_imu` |
| `PropulsionModel` | `flight_essential` (يُستَدعى في الـ tick) | plant model | `core_cpp/src/dynamics/` | ❌ يَرِث `IPropulsionSource` (sim-side polymorphism لِـ flight code — لَيس chip abstraction) |
| `LqrController` | `flight_optional` | algorithm | `core_cpp/src/gnc/` | ❌ يَأخُذ `IGainScheduler` عَبر setter |
| `gps_model.cpp` (sim noise injector) | `design_only` | sim plant model | `core_cpp/src/sim/sensor_models/` | ❌ لا حاجَة |
| `covariance_homing.cpp` | `design_only` | offline solver | `core_cpp/src/design/` | ❌ لا حاجَة |
| `EngineFaultManager` + الـ 5 derivatives | `design_only` (faults لا تَطير) | sim disturbance injectors | `core_cpp/src/sim/fault_injection/engine_faults/` | ❌ تَرِث `IEngineFaultInjector` (sim-side polymorphism لِـ design_only sim helpers — لَيس chip abstraction) |
| `RpiCameraV3Driver` (لَو CATEGORY = `design_only`) | `design_only` | CV-based seeker، image stream | `embedded/drivers/seeker/rpi_camera_v3/` | ❌ لا حاجَة |
| `RpiCameraV3Driver` (لَو CATEGORY = `flight_optional`) | `flight_optional` | chip driver لِـ seeker family | نَفس | ✅ يَجِب أن يَرِث `hal::ISeeker` (لَو الـ contract يُغَطّيه — وَإلّا تَأسيس `IImageSeeker` family جَديدَة) |

**القاعِدَة الذَهَبيَّة لِأَيّ subagent**:

> «قَبل سُؤال “هَل يَرِث HAL؟”، اقرَأ الـ `// CATEGORY: ...` header tag (Rule #6 + Rule #22 يَفرِضانها). الإجابَة تَنبُع مِن الـ CATEGORY + Section 6.1 type، لا مِن heuristic مُستَقِلّ. لا تُؤَسِّس “chip vs plant” أَو “sim-side polymorphism” frameworks جَديدَة — Rule #6 يُغَطّي الـ taxonomy كامِلَة.»
>

**Sim-side polymorphic interfaces** (`IPropulsionSource`، `IEngineFaultInjector`، `NavigationBackend`، `GuidanceLaw`، `AutopilotBackend`، `ActuatorAllocator`، `ActuatorModel` family) تَعيش في `core_cpp/include/jihad/<domain>/` لِأنّ:
- الـ implementations مَزيج مِن `flight_essential` (e.g. EKF) + `flight_optional` (e.g. LQR) + `design_only` (e.g. EngineFaultInjector derivatives)
- الـ Simulator + الـ flight binary كِلاهُما يَستَخدِمان polymorphic dispatch
- المَكان في `core_cpp/include/jihad/<domain>/` يَتبَع الـ domain (nav/gnc/dynamics/sim)، لَيس chip-vs-plant taxonomy

الـ HAL location (`embedded/hal/`) مَحفوظَة لِـ chip abstractions فَقَط (Section 6.1). أَيّ subagent يَرى polymorphic interface في `dynamics/` أَو `sim/` أَو `gnc/` يَجِب أن يَعرِف أَنّها **NOT a HAL violation** — هي الـ correct location لِـ algorithm/plant family interfaces.

### 6.2 `web/public/data/rocket_models/` — Rocket Data SSOT (لا يَجوز خَلطها مَع غَيرها)

> هذه القاعِدَة مَكتوبَة بَعد Session 4 مِن الـ Rocket Data SSOT Migration (**2026-05-19**). قَبل ذَلِك، نَفس بَيانات الصَواريخ كانَت مُكَرَّرَة في **4 مَواقِع** (`data/rockets/` + `data/fleet/` + `web/public/data/rocket_models/` + `6DOF_v4_pure/data/rocket_models/`) بِـ **3 schemas مُختَلِفَة**، وَ**6 bugs خَفيَّة** اكتُشِفَت أَثناء الـ audit. الـ section هُنا تُغلِق الازدِواجيَّة نِهائياً. الـ convention مُوَثَّقَة أَدناه. الـ master plan والـ post-mortem أُدمِجا في `PROGRESS.md` (Session 4, 2026-05-19).
>

```
web/public/data/rocket_models/             ← الـ SSOT الوَحيد لِبَيانات الصَواريخ
├── _schema/
│   └── universal_spec_v2.json             # الـ JSON Schema الرَسميَّة (مَنسوخَة مِن shared/schemas/)
├── index.json                             # manifest auto-generated بِـ tools/regenerate_index_json.py
├── <rocket_id>/
│   ├── rocket_properties.yaml             # ⬅ canonical source (UniversalSpec v2 الكامِل)
│   ├── rocket_properties.json             # ⬅ مُوَلَّد بِـ tools/regenerate_rocket_json.py (لِـ C++ فَقَط)
│   ├── hardware.yaml                      # board/sensor wiring
│   ├── aero_coeffs.csv                    # Mach × alpha grid
│   ├── ca_3d_coeffs_motor_{on,off}.csv
│   ├── damping_coeffs.csv
│   ├── fin_deflection_coeffs.csv
│   ├── roll_aero_coeffs.csv
│   ├── thrust_curve.csv
│   └── stages/<stage_id>/                 # لِلـ multi-stage rockets (5 منها حالياً)
│       └── ... (نَفس البِنيَة)
```

**القَواعِد الإلزاميَّة لِكُلّ صاروخ جَديد**:

| القاعِدَة | المُحتَوى | مِثال |
| --- | --- | --- |
| **Path** | `web/public/data/rocket_models/<rocket_id>/rocket_properties.yaml` | `web/public/data/rocket_models/aim9_lite/rocket_properties.yaml` |
| **Schema** | `schema_version: {major: 2, minor: 0}` + UniversalSpec v2 الكامِل | `meta.id` + `meta.display_name` + `meta.family` + `geometry` + `stages[]` |
| **JSON sidecar** | يُوَلَّد تِلقائياً بَعد كُلّ تَعديل YAML — لا يُحَرَّر يَدَوياً | `python3 tools/regenerate_rocket_json.py --write` |
| **CSVs** | في نَفس الـ folder بَجانِب YAML | `aero_coeffs.csv`، `thrust_curve.csv`، `damping_coeffs.csv` … |
| **Hardware** | `hardware.yaml` في نَفس الـ folder (board + sensors wiring) | `embedded/boards/<board>/board.yaml` reference |
| **Multi-stage** | `stages/<stage_id>/rocket_properties.yaml` لِكُلّ stage مُنفَصِل | `stages/booster/` + `stages/warhead/` |
| **Index** | يَدخُل تِلقائياً في `index.json` عَبر `tools/regenerate_index_json.py` | بَدون hand-edit لِلـ manifest |

**الـ anti-pattern** (لا تَفعَل):

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
| --- | --- | --- |
| `data/rockets/<id>/rocket_properties.yaml` | `web/public/data/rocket_models/<id>/rocket_properties.yaml` | `data/rockets/` مَحذوف نِهائياً في Session 4 |
| `data/fleet/<id>_lite.yaml` | `web/public/data/rocket_models/<id>_lite/rocket_properties.yaml` | `data/fleet/` مَحذوف نِهائياً |
| `6DOF_v4_pure/data/rocket_models/<id>/` | `web/public/data/rocket_models/<id>/` | `6DOF_v4_pure/data/rocket_models/` مَحذوف نِهائياً |
| تَعديل `rocket_properties.json` يَدَوياً | تَعديل `rocket_properties.yaml` + الـ JSON يَتَوَلَّد تِلقائياً (اِنظُر §6.2 «Auto-sync» أَدناه) | الـ JSON مُوَلَّد، لا يُحَرَّر يَدَوياً |
| كِتابَة tool يُعَدِّل `rocket_properties.yaml` بِـ `yml.write_text(...)` مُباشَرَةً | استِخدام `from tools._rocket_yaml_sync import write_yaml_and_sync` ثُمّ `write_yaml_and_sync(yml, new_text)` | الـ helper يَفرِض الـ contract «YAML mutator ⇒ JSON sync» machine-checked، يَمنَع تَكرار drift 2026-06-02 (mission_envelope) |
| تَعديل YAML في الـ editor بِدون تَشغيل `tools/watch_rocket_properties.py` في الخَلفيَّة | تَشغيل الـ watcher مَرَّة في tmux/pane: `python3 tools/watch_rocket_properties.py` | الـ watcher يَلتَقِط الـ manual edits (الـ helper لا يَنطَبِق هُناك) |
| v1 flat schema (`mass_dry_kg`، `inertia_dry_kgm2`) | v2 nested schema (`mass.mass_dry_kg`، `mass.inertia_dry.Ixx`) | v1 flat مَحذوف بَعد Schema Promotion (Session 1) |
| Hand-edit `web/public/data/rocket_models/index.json` | `python3 tools/regenerate_index_json.py --write` بَعد إضافَة folder جَديد | الـ manifest مُوَلَّد |

**قَبل فَتح PR / إغلاق session بِـ صاروخ جَديد** — checklist:

1. الـ path يَتبَع `web/public/data/rocket_models/<id>/rocket_properties.yaml` ؟
2. الـ `schema_version.major == 2` ؟
3. الـ `meta.display_name` + `meta.family` + `geometry` + `stages[]` مَوجودَة ؟
4. الـ `rocket_properties.json` مُوَلَّد بِـ `python3 tools/regenerate_rocket_json.py --write` ؟
5. الـ aero CSVs + `thrust_curve.csv` + `hardware.yaml` في الـ folder ؟
6. الـ `_schema/universal_spec_v2.json` validation passes ؟ (pytest `test_web_public_schema.py`)
7. الـ CI gate passes ؟ (`python3 tools/check_rocket_ssot.py --check`)
8. الـ `index.json` مُحَدَّث تِلقائياً ؟ (`python3 tools/regenerate_index_json.py --write`)

**Subagent prompts**: عِندَ إطلاق subagent لِإضافَة صاروخ جَديد، الـ prompt يَجِب أن يَحوي صَراحَةً:
> «اقرَأ `web/public/data/rocket_models/aim9_lite/rocket_properties.yaml` كَ pattern reference قَبل البَدء. الـ path الجَديد يَجِب أن يَتبَع `web/public/data/rocket_models/<id>/rocket_properties.yaml` بِغَضّ النَظَر عَن أَيّ path قَديم (`data/rockets/`، `data/fleet/`، `6DOF_v4_pure/data/rocket_models/`) قَد يَظهَر في docs قَديمَة أَو git history.»

**CI Gates** (تَعمَل عَلى كُلّ PR — مَفصَّلَة في `docs/system/CI_GATES.md` §4.4b):

| Gate | الأَداة | السَبَب |
| --- | --- | --- |
| لا code يَقرَأ مِن legacy paths | `tools/check_rocket_ssot.py --check` | يَمنَع F1 integration drift (Rule #9) |
| JSON sidecars في sync مَع YAML | `tools/regenerate_rocket_json.py --check` | يَمنَع Bug #3 (C++ يَقرَأ بَيانات قَديمَة) |
| v2 schema validation لِكُلّ صاروخ | `py_glue/tests/test_web_public_schema.py` (pytest) | يَمنَع schema drift |
| `index.json` mirror لِفِعليّ الـ folders | `tools/regenerate_index_json.py --check` | يَمنَع manifest staleness |

**Auto-sync — YAML → JSON تِلقائياً** (مُؤَسَّس **2026-06-02** بَعد drift incident):

قَبل 2026-06-02 كانَ الـ contract «الـ JSON sidecar مُوَلَّد مِن الـ YAML» يَعتَمِد على discipline يَدَويَّة (الـ author يَتَذَكَّر `python3 tools/regenerate_rocket_json.py --write`). فَتَسَرَّبَ drift: `tools/compute_rocket_mission_envelope.py` حَدَّث `mission_envelope` في الـ YAML لِـ `javelin_lite`، لَكِنّ الـ JSON sidecar بَقِيَ قَديماً يَوماً كامِلاً. الـ root-cause analysis (Rule #15) كَشَفَ 0 مِن الـ 4 mutators تَستَدعي regenerate كَ post-step.

الحَلّ الجَذريّ (Rule #15 no band-aid + Rule #23 reusability + Rule #13 fail-loud) في 3 طَبَقات defense-in-depth:

| الطَبَقَة | المَكان | الأَداة | متى تَعمَل |
| --- | --- | --- | --- |
| **1. In-process helper** (الـ mutators) | `tools/_rocket_yaml_sync.py::write_yaml_and_sync(path, text)` | استِبدال `yml.write_text(...)` بِـ `write_yaml_and_sync(yml, ...)` في كُلّ tool يُعَدِّل YAML | عِندَ كُلّ `compute_rocket_mission_envelope.py --write`، `compute_rocket_stability.py --write`، `write_recommended_mission.py --write`، `write_recommended_gnc.py --write` |
| **2. Editor watcher** (الـ manual edits) | `tools/watch_rocket_properties.py` (polling، stdlib-only) | تَشغيله في الخَلفيَّة: `python3 tools/watch_rocket_properties.py &` (أَو tmux pane) | عِندَ تَعديل YAML في Cursor/vim/أَيّ editor — الـ watcher يُولِّد JSON خِلال ثانيَة |
| **3. CI gate** (last line of defense) | `tools/regenerate_rocket_json.py --check` | يَعمَل تِلقائياً في `.github/workflows/` | عِندَ كُلّ PR (يَفشَل لَو الطَبَقَتان 1+2 فَشَلَتا) |

**Subagent contract**: عِندَ كِتابَة tool جَديد يُعَدِّل `rocket_properties.yaml`:

```python
# ✗ مَمنوع (يُسَبِّب drift صامِت):
yml.write_text(new_text, encoding="utf-8")

# ✓ مَطلوب (الـ JSON يَتَوَلَّد تِلقائياً + fail-loud لَو فَشِل):
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _rocket_yaml_sync import write_yaml_and_sync
write_yaml_and_sync(yml, new_text)
```

الـ helper يَستَخدِم `tools/regenerate_rocket_json.py` في الـ process نَفسه (لا subprocess) — رَخيص + الـ exceptions تَنتَشِر. لَو الـ regenerate فَشَل → `JsonSidecarSyncError` تُرفَع، الـ caller لا يَقدِر يَتَجاهَلها بِصَمت (Rule #13).

**الـ Pattern References** (اقرَأها قَبل أَيّ تَعديل):

- Single-stage (small): `web/public/data/rocket_models/Qabthah1/rocket_properties.yaml`
- Single-stage (tactical): `web/public/data/rocket_models/aim9_lite/rocket_properties.yaml`
- Multi-stage (booster + warhead): `web/public/data/rocket_models/rocket_canard_warhead_Gehad2/rocket_properties.yaml` + `stages/booster/` + `stages/warhead/`

> **حالة الـ catalog (2026-06-05 — G8 closure)**: 38/38 صاروخ في الـ catalog يَستَخدِمون `propellant: solid` (تَكتيكيّة). **لا exemplar لِـ liquid / hybrid / air-breathing / ramjet / scramjet**. الـ سَطر الـ `Liquid:` السابِق كانَ يُشير إلى `falcon9_s1_lite/` الَّذي لَم يَكُن مَوجوداً في الـ catalog (الـ subagent الَّذي يَتبَع الـ ls على هذا الـ path كانَ يَفشَل في الخُطوَة الأُولى). عِندَ إضافَة أَوَّل صاروخ liquid، أَضِف سَطر Pattern Reference هُنا لِيُشير إلَيه.
>

هذا يَمنَع تَكرار الـ duplication incident الَّذي اكتُشِف 2026-05-19 (4 sources of truth، 3 schemas، 6 bugs خَفيَّة).

### 6.3 Multi-stage Archetype Maturity Matrix (J-R7.11 series)

> هذا الجَدول يَوَثِّق **ماذا يَعمَل في الـ runtime اليَوم** vs **ماذا مَوجود فَقَط في الـ UI / draft / catalog**. يُحَدَّث في نِهايَة كُلّ phase. الـ subagents يَجِب أن تَقرأه قَبل ادّعاء «X archetype مَوجود في JIHAD».
>

| Archetype | UI authoring | Draft persist | Run wire | Runtime physics | Closure session |
| --- | --- | --- | --- | --- | --- |
| **Single-stage rocket** | ✅ Page 1.0-1.9 | ✅ /api/vehicles | ✅ stages_override | ✅ full | Reference (Qabthah1) |
| **2-stage (cold staging, default)** | ✅ Page 1.1 + 1.3 | ✅ | ✅ | ✅ full | J-R7.7.5.22 / J-R7.11.0-2 |
| **3+ stage (cold staging)** | ✅ + Cards | ✅ | ✅ | ✅ full | J-R7.11.0 + J-R7.11.2 |
| **Inline-multi-stage `_lite` (now canonical `stages/`)** | ✅ catalog (Phase G migrated to canonical `stages/<id>/` layout) | ✅ | ✅ | ✅ full + per-stage aero swap | J-R7.11.2 (inline) → **Phase G migrated 2026-05-22** (canonical layout) |
| **Per-stage mass authoring** | ✅ Page 1.6 tabs | ✅ | ✅ | ✅ full (replaces heuristic) | **J-R7.11.4 Phase E** |
| **Per-stage axial length** | ✅ Page 1.2 multi-stage block | ✅ wire (`stages_override[].length_m`) | ✅ Pydantic + `StagePreset.length_m` + length-sum consistency check | ✅ full (cold staging → `remaining_authored_axial_length_m` → `set_reference_length`) | ✅ **J-R7.31.8 closed 2026-05-24 (Layers 1-6)** |
| **Per-stage aero preset and custom decks** | ✅ Page 1.7 tabs | ✅ | ✅ nested stage grid/tables | ✅ C++ Simulator swaps the exact stage-owned AerodynamicsModel on separation | ✅ **J-R7.11.13a + J-VEHICLE-PER-STAGE-AERO-DECK closed 2026-07-31** |
| **Per-stage thermal envelope** | ✅ Page 1.8 tabs | ✅ | ✅ `StageOverrideSpec.thermal` (J-R7.11.13c) | ✅ C++ Simulator swaps active AblationModel on separation event + distinct per-stage `(material, thickness)` tuple now reaches the swap | ✅ **J-R7.11.13c closed 2026-05-25** (Phase F.13b runtime + Phase F.13c wire) |
| **Per-stage aero CSV upload (catalog path)** | n/a (catalog-only) | ✅ | ✅ | ✅ runtime swap (J-R7.11.13a) | ✅ **J-R7.11.13a closed 2026-05-22** |
| **Multi-stage 3D visualisation** | ✅ stacked cylinders + interstage rings + hotspots | ✅ | n/a | n/a | **J-R7.11.3 Phase D** |
| **Cold-stage coast gap (`ignition_delay_s > 0`)** | ✅ Stage 3 GNC Discrete commands | ✅ signed GNC draft | ✅ GNC→stage projection | ✅ event-relative request after separation | **J-GNC-DISCRETE-COMMANDS-V2** |
| **Hot staging (`ignition_delay_s < 0`)** | ✅ Stage 3 GNC Discrete commands | ✅ signed GNC draft | ✅ GNC→stage projection | ✅ overlap offset is explicit GNC authority | **J-GNC-DISCRETE-COMMANDS-V2** |
| **Fairing separation (mass-only event)** | ✅ Page 1.3 Advanced staging dropdown | ✅ | ✅ | ✅ C++ `SeparationMode::Fairing` + mass_dry drop + one-shot guard | ✅ **J-R7.11.8 closed 2026-05-22** |
| **Drop-tank (mass-only event)** | ✅ Page 1.3 Advanced staging dropdown | ✅ | ✅ | ✅ C++ `SeparationMode::DropTank` (shares Fairing branch) | ✅ **J-R7.11.11 closed 2026-05-22** |
| **Multi-pulse SRM (PAC-3 MSE-class)** | ✅ schema v3 idiom (`[pulse, coast, pulse, ...]`) | ✅ | ✅ | ✅ coast stages render zero-thrust window in propulsion timeline | ✅ **J-R7.11.7 closed 2026-05-22** |
| **Dual-thrust SRM (AIM-9/120)** | ✅ wizard toggle + 4 inputs + CSV path | ✅ | ✅ | ✅ impulse-weighted preview | ✅ **J-R7.11.12 closed 2026-05-22** |
| **Strap-on parallel boosters (Atlas-V / Falcon Heavy)** | ✅ Page 1.3 Advanced staging dropdown | ✅ | ✅ | ✅ Python-side sum-of-curves at t=0 (thrust path)؛ mass cursor minor follow-up `strap-on-mass-cursor-followup` | ✅ **J-R7.11.10 closed 2026-05-22** |
| **MIRV / multi-payload bus** | ❌ wizard UI deferred to F.9 Session 3 | ✅ catalog | ✅ wire | 🟡 **partial**: Phase F.9 Session 1 ✅ ships `PayloadTrajectory` + Simulator integration + spawn + ballistic propagation + impact detection. Sessions 2 (telemetry stream) + 3 (wizard UI) deferred | 🟡 **J-R7.11.9-S1 partial closure (1/3) 2026-05-22** |
| **PBV (Post-Boost Vehicle)** | ❌ schema enum only | ✅ catalog | ✅ wire | 🟡 **partial via F.9 S1**: PayloadTrajectory shares infrastructure for PBV deployment، RCS-only physics regime deferred to F.9 Session 3 | 🟡 **J-R7.11.9-S1 partial 2026-05-22** |
| **HGV midcourse coast** | ✅ Stage 3 guidance/command design | ✅ signed GNC draft | ✅ GNC runtime contract | ✅ no Vehicle/catalog coast timer fallback | **J-GNC-DISCRETE-COMMANDS-V2** |
| **Stage topology + command controls** | ✅ Page 1.3 owns physical role/mode only; Stage 3 owns logical trigger/timing/ignition offset | ✅ separate Vehicle/GNC records | ✅ composed only at run boundary | ✅ one logical authority, no retired Vehicle timing path | ✅ **J-GNC-DISCRETE-COMMANDS-V2** |
| **Air-launch IC (drop from carrier)** | ✅ Page 2.2 (8 fields) | ✅ | ✅ `launch_mode=air` → `compute_air_launch_initial_state` | ✅ full (release at altitude + carrier velocity) | Reference (R3.8.4) |
| **Air-launch free-fall before ignition** | ✅ Page 2.2 drop_delay (enabled) | ✅ | ✅ `Simulator::set_drop_delay_s` | ✅ full (motor off for delay, then thrust-curve shifted) | ✅ **J-AIR.4.1 closed 2026-06-01** |
| **Unpowered glide preset (dart/spice)** | n/a (catalog) | ✅ | ✅ `is_unpowered_glide` (derived, Rule #37) | ✅ runnable + glides from release (was preset-rejected) | ✅ **J-AIR.1.1 closed 2026-06-01** |
| **Glide guidance (`glide`) + glide-to-target** | ✅ Stage 3.3 picker + `GuidanceParams.lift_drag_ratio` | ✅ | ✅ registry + factory + default chain + inertia-scaled three-loop (lift-managed only) | ✅ Sänger γ + DIVES on a reachable target (tracks min(LOS,−γ_glide)) + PN terminal handoff → **HIT ≤4m** (dart/spice/lancet/switchblade) | ✅ **J-AIR.2.1 + J-AIR.GNC.REALIZE 2026-06-01** |
| **Cruise guidance (`cruise`)** | ✅ Stage 3.3 picker + `GuidanceParams.{cruise,sea_skim}_altitude_m` + **«Cruise speed-hold (autothrottle)» panel** (toggle + Mach slider + kp/ki, air-breathing-gated) | ✅ | ✅ registry + factory + default chain + horizontal-range dive cone + **target-range-aware terminal handoff** + **speed-hold autothrottle** (`Autothrottle` PI → `ClosedLoopRunner` → `sim.set_throttle`, air-breathing only) — **wire closed end-to-end via wizard** (J-R7.RULE55.1, 2026-06-04 — pre-fix the TS `buildRunRequestPayload` helper silently dropped the `autothrottle` field so the wizard toggle was UI theatre even though the C++ runner + probe path worked; F55 founding instance) | 🟡 altitude-hold n≈1g + dive + range handoff + **autothrottle BUILT + wire CLOSED** (probe: Mach-hold error 29%→16%, throttle modulates, supersonic excursion tamed; wizard wire pinned by `forwards autothrottle when set` + Rule #55 bidirectional `wireKeys` test in `sim.spec.ts` + Rule #55 CI gate); lrasm level-cruise + hit now isolated to **aero-only** (`MOCK_DEBT::cruise-aero-fidelity` — synthetic aero can’t make level-cruise lift → needs CFD/DATCOM) | ✅ law **J-AIR.3.1** + range handoff **J-AIR.GNC.REALIZE.2** + autothrottle **J-ATH 2026-06-02** + wizard wire closure **J-R7.RULE55.1 2026-06-04**; aero follow-up |
| **Air-launch mission envelope (6 weapons)** | ✅ Stage 2.1 filter + Page 2.2 envelope display (reads `mission_envelope` via `/properties`) | ✅ | ✅ `mission_envelope` (status: derived, launch_modes: [“air”]) exposed on `GET /api/rockets/{id}/properties` (`MissionEnvelopeSpec`, Rule #14) | ✅ empirical reach measured via air-launch 6-DOF | ✅ **J-AIR.5.1 + Phase-6 closed 2026-06-01** (6 → 4 pass · 2 partial, 0 blocked) |
| **Air-launch glide/cruise UI readout (Simulate + 3D)** | ✅ Page 4.5 Simulate review glide/cruise metrics + **cruise speed-hold readout** (achieved Mach / hold-error / altitude-drift / thrust-modulation) + Page 4.4 Cinema 3D trail | ✅ telemetry keeps `pos_ned` (north_m/east_m) through `mapRunResponse` | ✅ `computeAirLaunchMetrics` + `computeCruiseHoldMetrics` (pure, unit-tested) — downrange/drop/glide-ratio/peak-g + Mach-hold from the real speed/alt/thrust | ✅ 3D replay draws the real horizontal trajectory + rocket follows from release altitude (was vertical-only) | ✅ **J-AIR.6.3/6.4 closed 2026-06-01** + cruise-hold readout **J-ATH.5.2 2026-06-02** |
| **Ballistic / no-control passive flight (fin-stabilized)** | ✅ Stage 1.0 «Try ballistic baseline» button (J-NCS.B2) + per-phase guidance picker accepts `passthrough` | ✅ template scenario (`Scenario.kind = "template"` + `SimulationScenarioDraft.auto_visited_via = "ballistic-baseline"` — J-NCS.B3 provenance tag) | ✅ wire (J-NCS.A1 — `passthrough` control + `ballistic-passthrough` allocation + MDB.yaml entries + hardcoded sets parity) | ✅ full chain (truth nav + passthrough guidance + passthrough control + ballistic-passthrough allocation → zero fin deflections throughout the run, mass-properties-driven ballistic flight) | ✅ **J-NCS.B4 closed 2026-06-05** + permanent acceptance waiver `MOCK_DEBT::acceptance-waiver-passthrough-no-control` (Rule #17, J-NCS.E1) — gain/phase margin + command-to-motion lag + steady-state error are mathematically undefined for an open-loop controller, the 4 measurable metrics (rise/settle/overshoot/cross-coupling) still publish |

**Maturity legend**:

- ✅ — fully wired end-to-end، runtime physics correct
- 🟡 — partial / captured but not consumed
- ❌ — gap or absent

**Subagent contract**: قَبل ادّعاء «X archetype مَدعوم» في JIHAD، اقرَأ هذا الجَدول. لَو الـ archetype في الـ ❌ column، الـ wizard أَو الـ catalog قَد يَقبَل الـ schema لَكِنّ الـ simulator يَركَبه كَ cold-stage simple — هذا ليس bug، هو شَكل صَريح مَوَثَّق في MOCK_DEBT بِـ remove_session.

**التَحديث**: كُلّ session تُغلِق احداً مِن الـ MOCK_DEBT entries أَعلاه يَجِب أن تُحَدِّث هذا الجَدول مِن ❌ إلى ✅ أَو 🟡 حَسَب الـ scope.

### 6.4 Board Registration Convention (بوردة لا تَكفي مَجلَدها — تُسَجَّل في عِدّة مَلَفّات)

> هذه القاعِدَة مَكتوبَة بَعد session **J-R2.1-BADR3** (2026-05-30) حَيث أُضيفَت بوردة `badr3-h753`. المُستَخدِم لاحَظَ أنّ إنشاء مَجلَد البوردة وَحده لا يَكفي: «عِندَ إضافَة بوردة جَديدَة يَجِب أن تُعرَّف في عِدّة مَلَفّات — اُنظُر إلى البُرَد الباقيَة وَكَيف هِيَ مَوجودَة في مَلَفّات كَثيرَة». الـ subagent الَّذي يُنشِئ `embedded/boards/<id>/board.yaml` فَقَط يَترُك البوردة **غَير مَرئيَّة** لِلـ burn wizard + الـ firmware build + الـ CI gates (نَفس Fissure E).
>

#### القاعِدَة في سَطر واحِد

> **«إضافَة بوردة جَديدَة = (أ) مَجلَد كامِل تَحت `embedded/boards/<id>/`، ثُمّ (ب) regenerate للـsnapshot والتحقق من وصولها إلى firmware build وhardware configurator وREADME. الـ board_id يَجِب أن يَكون kebab-case (شَرطَة لا underscore) وَيُطابِق اسم المَجلَد. مَجلَد بِلا تَسجيل = بوردة شَبَح.»**
>

#### (أ) مَلَفّات داخِل مَجلَد البوردة `embedded/boards/<id>/`

| المَلَفّ | المُحتَوى | إلزاميّ؟ |
| --- | --- | --- |
| `board.yaml` | المانيفست — `schema_version: 1` + `board_id` + `profile` (Rule #8) + `display_name` + `mcu` + `clock_tree` + `memory_map` + `capabilities` + `status` | ✅ (يَفحَصه `board_manifest_validator.py`) |
| `pin_map.hpp` | `namespace jihad::boards::<id_snake>` + `constexpr PinDesc` لِكُلّ CS/DRDY + عناوين I2C | ✅ |
| `clock_init.cpp` | constants + `make_clock_config()` يُعيد استِخدام `jihad::platform::stm32::clock` configurator (Rule #23) + `static_assert` لِلـ operating point | ✅ |
| `linker.ld` | `MEMORY` regions (FLASH + RAM + DTCM + ITCM + AXI + backup) + `SECTIONS` | ✅ |
| `default.bsp` | خريطة driver→HAL مَع `_pending` صادِق لِلـ deferred | ✅ |
| `CMakeLists.txt` | `add_library(jihad_board_<id_snake> OBJECT ...)` — يُكتَشَف تِلقائياً عَبر `-DJIHAD_BOARD=<id>` (لا تَعديل لِـ `embedded/CMakeLists.txt`) | ✅ |
| `tests/` | board-level gtest (clock constants على الأَقَلّ) + `CMakeLists.txt` | ✅ |
| `board_init.cpp` + `startup.S` | peripheral orchestration + vector table — HIL-gated، يُمكِن تَأجيلها مَع `status: draft` | 🟡 (draft يُؤَجِّلها) |

#### (ب) التَسجيل عَبر المَلَفّات (هذا هو الجُزء المَنسيّ)

| المَوضِع | النَوع | الإجراء |
| --- | --- | --- |
| `shared/schemas/board_catalog.generated.json` | **تِلقائيّ** | `python3 tools/sync_board_catalog.py --write` (يَكتَشِف كُلّ `embedded/boards/*/board.yaml`) |
| `tools/firmware_build.py::_TARGETS` | تِلقائيّ | يَقرَأ الـ snapshot عَبر `_load_real_boards_from_snapshot()` — **لا تَعديل** |
| `py_glue/m13_py/server/hardware_configurations.py` + hardware configurator UI | **تِلقائيّ/مولّد** | يستهلكان هوية البوردة من snapshot/manifest؛ لا تُنشأ قائمة Burn موازية |
| `py_glue/tests/test_board_catalog_sync.py` | **تِلقائيّ** | يثبت أن كل manifest يظهر في snapshot و`firmware_build.list_targets()` |
| `embedded/boards/README.md` | **يَدَوِيّ** | صَفّ في «Known boards» + أَمر بناء في «Build selection» |

#### (ج) خانات `default.bsp` الجَديدَة — تَسجيل الـ slot kind (الجُزء المَنسيّ الثاني)

> اكتُشِفَ 2026-05-31 أن بوردة `badr3-h753` (J-R2.1-BADR3) أُضيفَت بِدون تَسجيل خاناتها الجَديدَة (`i2c`، `ethernet`، `seeker`). بوّابة `test_bsp_components_match_mdb.py` هي الفحص المباشر الدائم لِهذا التَطابُق.
>

كُلّ مِفتاح `drivers:` في `default.bsp` يَجِب أن يَكون إمّا (1) **peripheral** مُسَجَّل في `PERIPHERAL_KEYS`، أَو (2) **flight component** لَه entry في `MDB.yaml::components`. خانة لا هذا وَلا ذاك = orphan → `test_bsp_components_match_mdb.py` حَمراء.

| نَوع الخانَة الجَديدَة | المَوضِع | الإجراء |
| --- | --- | --- |
| Peripheral / bus / transport (e.g. `i2c`، `ethernet`، `can_bus`) | `PERIPHERAL_KEYS` في فَحص التَطابُق | `py_glue/tests/test_bsp_components_match_mdb.py` |
| Flight component (sensor/actuator/comms/storage، e.g. `seeker`) | `MDB.yaml::components` + الـ kind في **4 مَواضِع** ثُمّ `mdb_codegen` | `docs/system/MDB.yaml` (entry + قائمة kinds) + `tools/mdb_codegen.py::VALID_COMPONENT_KINDS` + `py_glue/tests/test_mdb_components.py::VALID_KINDS` + `py_glue/m13_py/server/mdb.py::_VALID_COMPONENT_KINDS_PATTERN` (+ اختياريّ `bench/twin.py::ComponentKind`)، ثُمّ `python3 tools/mdb_codegen.py` |

#### الـ anti-patterns

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
| --- | --- | --- |
| إنشاء `board.yaml` فَقَط ثُمّ ادّعاء «البوردة مُضافَة» | تَسجيلها في المَواضِع أَعلاه | البوردة شَبَح — غَير مَرئيَّة لِلـ wizard/build (Fissure E) |
| `board_id: badr3_h753` (underscore) | `board_id: badr3-h753` (شَرطَة) | الـ validator يَرفُض underscore؛ الـ enum value يُطابِق الـ URL routing |
| `board_id` ≠ اسم المَجلَد | يَجِب أن يَتَطابَقا | `validate_path` يَرفُض الاختِلاف |
| إنشاء قائمة board IDs موازية داخل Stage/Burn قديم | استهلك snapshot/manifest في hardware workflow | القائمة الموازية تنجرف وتعيد مساراً متقاعداً |
| `dal_target: A/B` بِدون `actuators.pyro` + `watchdogs` | إِمّا أَكمِل الـ DAL fields، أَو احذِف `dal_target` لِلـ draft | `_validate_dal_a_completeness` يَفرِض pyro + watchdog لِلـ A/B |
| نَسخ كود البوردة المَرجِعيَّة الأَصليَّة حَرفياً | إعادَة ترميز الحَقائِق (pins/clocks) نَظيفَة | Rule #6/#21/#22/#25 (لا ALL-CAPS، `std::int*_t`، headers) |
| اختِلاق أَجزاء حَسّاسات غَير مُؤَكَّدَة | اترُكها غَير مُعلَنَة + علّق السَبَب | Rule #2/#36 (no fabricated parts) |
| إنشاء/تَعديل `default.bsp` بِدون فَحص التَطابُق | شَغِّل `test_bsp_components_match_mdb.py` | قد تَمرّ خانَة غَير مُسَجَّلة إلى تكامل البوردة |
| خانَة `default.bsp` جَديدَة (`seeker`/`i2c`/`ethernet`) بِدون تَسجيلها (peripheral أَو MDB) | راجِع §6.4(ج) | orphan slot → `test_bsp_components_match_mdb.py` حَمراء |

#### الـ checklist (قَبل إغلاق session «بوردة مُضافَة»)

1. مَجلَد `embedded/boards/<id>/` كامِل (الـ 7 مَلَفّات الإلزاميَّة)؟
2. `board_id` kebab-case + يُطابِق اسم المَجلَد؟ `profile` مَوجود؟
3. `python3 tools/board_manifest_validator.py --all` → كُلّ البُرَد PASS؟
4. `python3 tools/sync_board_catalog.py --write` ثُمّ `-check` → up to date؟
5. كُلّ خانَة `default.bsp` جَديدَة مُسَجَّلَة (peripheral في `PERIPHERAL_KEYS`، أَو component في `MDB.yaml` + الـ kind ×4) — §6.4(ج)؟
6. `python3 tools/mdb_codegen.py` (إن أُضيف component/kind) ثُمّ `-check` → up to date؟
7. `firmware_build.list_targets()` يعرض البوردة من الـsnapshot؟
8. hardware configurator يعرض البوردة دون قائمة fallback موازية؟
9. `test_board_catalog_sync.py` + `embedded/boards/README.md` مُحَدَّثان؟
10. `cd py_glue && pytest tests/test_board_catalog_sync.py tests/test_bsp_components_match_mdb.py tests/test_mdb_components.py` + targets-endpoint test PASS؟
11. `cd web && npx vue-tsc --noEmit` → 0 أخطاء؟
12. بُنيَ host test لِلبوردة (`cmake -DJIHAD_BOARD=<id>` + ctest) → PASS؟
13. `PENDING_PLAN.md` مُحَدَّث (Rule #11)؟

#### Subagent prompt (إلزاميّ عِندَ إطلاق subagent لِإضافَة بوردة)

> «اقرَأ `embedded/boards/badr3-h753/` (الـ pattern reference الأَحدَث) + `docs/system/RULES/_REPOSITORY_CONVENTIONS.md §6.4` قَبل البَدء. البوردة لا تَكتَمِل بِمَجلَدها — regenerate الـsnapshot وأثبت وصولها إلى firmware build وhardware configurator وREADME؛ لا تُنشئ قائمة Burn/Stage موازية. أَيّ خانَة `default.bsp` جَديدَة (مِثل `seeker`/`i2c`/`ethernet`) يَجِب تَسجيلها كَ peripheral أَو MDB component — §6.4(ج). شَغِّل الـ 13-step checklist قَبل القَول «done».»
>

#### Pattern References

- **الأَحدَث (custom board، status: draft)**: `embedded/boards/badr3-h753/` — H753 @ 400 MHz، FM25V05 FRAM، LAN8742، بِلا IO coprocessor (J-R2.1-BADR3).
- **COTS (PX4-derived، status: production)**: `embedded/boards/pixhawk-6x/` + `embedded/boards/micoair-h743/`.
- **الـ generator + الـ gate**: `tools/sync_board_catalog.py` + `py_glue/tests/test_board_catalog_sync.py` (يَفرِض أنّ كُلّ `board.yaml` على القُرص لَه snapshot row وfirmware-build target).

#### F-class

لا fault-class جَديد — هذا تَوسيع لِـ **Fissure E** (board على القُرص لَكِن غَير مَرئيّ لِـhardware workflow) الَّذي يَحرُسه `sync_board_catalog.py --check` + `test_board_catalog_sync.py`.

### 6.5 Operator-Facing Reference Frame Conventions

> أُسِّسَت **2026-06-05** بَعد طَلَب صَريح مِن المُستَخدِم: «اريد ذلك في كل مكان اي حتى انظمة التوجيه والتحكم وغيرها تعرف هذا الاعتبار». **حُدِّثَت 2026-06-12** بَعد J-LAUNCH-ELEVATION-UNIFY: الـ wire field نَفسه هُوجِر مِن `attitude_deg` (° from vertical) إلى `elevation_deg` (° from horizontal). لا مَعامِل تَحويل بَعدَ الآن — display و wire يَستَخدِمان نَفس الـ convention passthrough.
>

#### القاعِدَة الجَوهَريَّة

> **«كُلّ angle مَعروض لِلمُشَغِّل في DAL ≥ B يَجِب أن يَستَخدِم الـ convention المُتَّفَق عَلَيها لِنَوعِه — لا اختِراع مَرجِع جَديد لِكُلّ صَفحَة. الـ wire fields يَجِب أن تُطابِق الـ display convention حَيثما أَمكَن (passthrough)؛ وَإِن اختَلَفَت لِأَسباب تاريخيَّة، الـ display layer يُحَوِّل عَبر helper مُشتَرَك واحِد يَعيش في `web/src/lib/` (Rule #23). الـ helper الـ canonical لِكُلّ زَوج (wire ↔︎ display) مُسَجَّل أَدناه.»**
>

#### الـ Operator Display Conventions الـ Canonical

| Quantity | Operator display | Wire field | Conversion helper | Standard |
| --- | --- | --- | --- | --- |
| **Launch elevation** | `elevation_deg` (° from horizontal) | `elevation_deg` (same — passthrough بَعد J-LAUNCH-ELEVATION-UNIFY 2026-06-12) | `@/lib/launchElevation.ts` (identity passthrough + clamp + format) | Artillery quadrant; PX4 Euler pitch (0 = horizontal) |
| **Vehicle pitch (HUD)** | `pitch_deg` (0 = horizontal, +90 = vertical up) | `pitch_deg` (same) | none needed | PX4 / NED Euler convention |
| **Carrier / vessel pitch** | `pitch_deg` (+ve = nose-up) | `carrier_pitch_deg` / `vessel_pitch_deg` (same) | none needed | Standard aviation pitch |
| **Burnout pitch (guidance)** | `pitchProgramBurnoutPitchDeg` (° above horizon) | same | none needed | Gravity-turn convention |
| **Launch pitch σ (Monte Carlo)** | `launchPitchSigmaDeg` (° σ on pitch space) | `launch_pitch_sigma_deg` (same) | none needed | Frame-invariant (magnitude) |
| **Azimuth / heading** | `azimuth_deg` (compass, 0=N CW) | `azimuth_deg` / `launch_heading_deg` (same) | none needed | NED compass standard |
| **Roll** | `roll_deg` (+ve = right wing down) | same | none needed | PX4 / NED Euler |
| **Angle of attack** | `alpha_deg` (body-axis to relative wind) | `alpha_deg` (same) | none needed | Aerospace standard |

#### الـ Founding Outlier وَ الـ Fix (تاريخيّ + المُهاجَرَة النِهائيَّة)

الـ **only** legacy “from vertical” surface كانَت **Stage 2.3 Launch setup**. حَدَثَت المُهاجَرَة عَلى مَرحَلَتَيْن:

**المَرحَلَة 1 — J-MIS-LAUNCH-ELEVATION-UI (2026-06-05)** — الـ display flip فَقَط: الـ wire بَقِيَ `attitude_deg` (° from vertical)، الـ display صار `elevation_deg` (° from horizontal) عَبر helper 4-دَوَال (`attitudeDegToElevation` / `elevationToAttitudeDeg` / `clampElevationDeg` / `formatAttitudeAsElevation`).

**المَرحَلَة 2 — J-LAUNCH-ELEVATION-UNIFY (2026-06-12، الحاليَّة)** — الـ wire migration الكامِلَة: `attitude_deg` انتَقَل إلى `elevation_deg` عَبر الـ 38 catalog YAMLs + Python `LaunchSetupSpec` + `mission_file.LaunchSetup` + `/api/design/lead-angle` + C++ `launch_elevation_deg` struct + `RunRequest.launch_pitch_deg = elevation_deg` (identity passthrough، لَيس `90 −`). الـ helper الآن لا يُحَوِّل — فَقَط يَحرُس الـ envelope + الـ formatter لِلـ badges.

بَعد المَرحَلَة 2، لا `90 −` math في أَيّ مَكان مِن الـ codebase. أَيّ ظُهور لِـ `90 − x` أَو `attitude_deg` كَاسم حَقل جَديد هو regression.

#### قاعِدَة لِلـ Subagents الـ مُسَتَقبَلِيَّة

> **«قَبل إضافَة input/display لِأَيّ angle في DAL ≥ B:**
1. تَحَقَّق مِن الجَدوَل أَعلاه — هَل هُناك canonical convention مَوجود؟
2. لَو نَعَم: استَخدِمه + استَورِد الـ helper المُشار إِلَيه (Rule #23)
3. لَو لا: أَضِف صَفّاً جَديداً لِلجَدوَل + helper جَديد في `@/lib/` + entry في `UI_RUNTIME_REACH.yaml` يَشرَح الـ convention
4. تَجَنَّب تَماماً اختِراع مَرجِع جَديد (مَثَلاً “from south-pole” أَو “from-east-90”) إلّا لِسَبَب فيزيائيّ مَوَثَّق
5. لَو الـ wire field يَستَخدِم convention مُختَلِفَة، الـ helper يَكون الـ boundary layer — لا الـ component»**
>

#### Anti-pattern (الَّذي أَسَّسَ الـ helper، تاريخيّ)

```tsx
// ❌ pre-J-LAUNCH-ELEVATION-UNIFY: inline conversion في كُلّ صَفحَة
const elevationDeg = computed(() => 90 - attitudeDeg.value)  // ← drift hazard
const formatted = `${(90 - v).toFixed(1)}° from horizontal`   // ← duplication

// ✅ post-J-LAUNCH-ELEVATION-UNIFY: wire هو نَفسه display، الـ helper يَحرُس envelope + formatting
import { clampElevationDeg, formatElevationDeg } from '@/lib/launchElevation'
const elevation = clampElevationDeg(rawInput)          // [1, 90]
const formatted = formatElevationDeg(v)                 // "X° from horizontal"
```

#### Pattern Reference (لِلتَقليد)

- **Shared helper**: `@/home/yoga/FULL/m13/web/src/lib/launchElevation.ts` (4 pure functions + extensive docblock تَشرَح الـ both conventions + الـ envelope + الـ rationale لِكُلّ helper)
- **Test suite (Rule #59)**: `@/home/yoga/FULL/m13/web/src/lib/__tests__/launchElevation.spec.ts` — 24 unit tests تَشمَل round-trip identity + clamp envelope + NaN propagation + sentinel values
- **Consumer (Page 2.3)**: `@/home/yoga/FULL/m13/web/src/views/stage2/Page23LaunchSetup.vue` يَستَورِد الـ 4 helpers + يَستَخدِمها في الـ default seed + الـ input handler + الـ formatter + الـ recommendation display
- **Mount tests**: `@/home/yoga/FULL/m13/web/src/views/stage2/__tests__/page23_elevation_ui_convention.spec.ts` — 6 essential tests تَشمَل round-trip + clamp envelope + formatter consistency
- **Anti-pattern reference الحَيّ (pre-fix)**: Stage 2.3 قَبل J-MIS-LAUNCH-ELEVATION-UI كانَ يَعرِض `attitude_deg` raw + label “° from vertical” + كانَت الـ recommendation card تَعرِض الـ rcommended_attitude_deg raw — الـ user الـ founding question في 2026-06-05 (“اريدها ان تحسب من المستوى الافقي”) كَشَفَت أنّ الـ wizard كانَ outlier عَن باقي الـ UI
