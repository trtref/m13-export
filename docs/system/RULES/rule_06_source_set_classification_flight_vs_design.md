> Rule #6 — Source-Set Classification (flight vs design)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #6 — Source-Set Classification (flight vs design)

كُلّ `.cpp` **و كُلّ `.hpp`** في DAL ≥ B يُصَنَّف صَراحَةً:

| الفِئَة | المَعنى | أَمثِلَة |
|---|---|---|
| `flight_essential` | يَطير دائماً | `ekf15.cpp`، `quaternion.cpp`، `atmosphere.cpp` |
| `flight_optional` | يَطير حَسَب الـ controller | `lqr_controller.cpp`، `optimal_pn_guidance.cpp` |
| `design_only` | لا يَطير أَبَداً | `stability_analyzer.cpp`، `covariance_homing.cpp`، `eigenstructure_assignment.cpp` |

- Header comment `// CATEGORY: <...>` + `<algo>.deps.yaml` لِكُلّ algorithm
- CI gate: `arm-none-eabi-nm jihad_core_flight.a | grep design_only_symbol` = empty
- DARE في constructor = backdoor → استَخدِم `gain_table.bin` + offline runner
- **scope (J-INSP-FIX-2026-06-06)**: الـ gate `tools/source_category_check.py` يَفحَص الآن **مَجلَدَيْن** افتِراضياً: `core_cpp/src/` (`.cpp`) + `core_cpp/include/jihad/` (`.hpp` / `.h`). الـ founding scope كانَ `.cpp` فَقَط (R7.3.4.X) — تَوسُّع الـ scope إلى headers يُكَمِّل Rule #22 file-header completeness + يُغلِق فَجوَة Rule #61 (universal scope) الَّتي اكتُشِفَت في deep-inspection 2026-06-06 (170/257 header كانوا بِلا CATEGORY tag رَغم أنّ Rule #22 يَنُصّ عَلَيها صَراحَةً). الـ canonical insertion position: `SPDX → @req SR- → // CATEGORY: → docstring/pragma once` (مَوضوع في `core_cpp/include/jihad/common/assert.hpp` كَ Pattern Reference). الـ `MAX_HEADER_LINES` صَعد مِن 30 إلى 60 لِيَستَوعِب الـ rich design rationale blocks في الـ flight headers (mhe.hpp وَ ckf15.hpp وَ closed_loop_runner.hpp).

### تعديل سلطوي 2026-08-04 — تصنيف artifact

VehicleDesignDraft وSimulationScenarioDraft وGncDesignDraft خاماً هي
`design_only` ولو عاش schema في server مشترك. compiler أرضي يجوز أن يقرأ
GNC والأدلة لكنه يخرج فقط fields allow-listed داخل FlightGncPackage النشطة؛
لا passthrough. FlightExecution v2 محتواة ولا تُعد source-set طيرانياً
مقبولاً. FlightEventPlan وربطها العتادي اللاحق عقدان pending لا يجوز
افتراض وجود رموزهما أو payloadهما قبل التنفيذ والتأهيل. OperationalMission
نوع operations مستقل بلا import/converter من Stage 2. flight archive
والـboard لا يقبلان raw vehicle/catalog أو JMSN/JCAT.
الإنفاذ: `source_category_check.py` للرموز و
`check_design_artifact_board_leak.py` لحدود artifact/API/upload/boot.
