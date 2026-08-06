# Parity & Hot-Path Rules

> المصدر السلطوي لتفاصيل parity والـhot path المنقولة من `AGENTS.md`.
> يُحمّل عند لمس الحسابات العددية أو مسار التنفيذ الدوري.

## 2. Parity & Hot Path Rules

### Parity على 4 مَحاور (R2 rule)

| البيئة | المَكان | Tolerance |
| --- | --- | --- |
| C++ core | `core_cpp/` Linux native | ground truth |
| Python binding | `py_glue/` via pybind11 | ULP ≤ 4 |
| WASM browser | `web/public/wasm/` | ULP ≤ 4 |
| Embedded firmware | STM32H7 / Jetson | ULP ≤ 8 |

**FP Determinism flags** إلزاميّة في كُلّ targets (هذه شَرط #4 مِن **Rule #20 — Determinism Discipline**؛ الـ rule الكامِلَة تَشمَل RNG-by-reference، sim-time-not-wall-clock، caller-owned state، deterministic build — اِنظُر §1):

```
-ffp-contract=off   -fno-fast-math   -fno-associative-math   -frounding-math
```

**مَمنوع** في كُلّ flight target: `-Ofast`، `-ffast-math`، `-funsafe-math-optimizations` — يَكسِرون الـ parity عَبر الـ 4 محاوِر.

> **قَيد شَفّاف (J-AUDIT-GREEN 2026-07-04 · مُحَدَّث J-ATM-UNIFY.6 2026-07-14)**: الـ 4-axis parity الحاليّ يُغَطّي algorithms (EKF/UKF/guidance/control/allocation/aero/atmosphere) + IMU sensor path (SimulatedImu + CalibratedImu → NavigationBackend::set_imu). GPS/baro/mag/pitot/seeker sensors لا تَزال تُقرأ في الـ sim runner مِن `SimSnapshot` مُباشَرَةً — الـ HAL parity لِهذه الحَواس **غَير مُثبَتَة بَعد**. اِنظُر `MOCK_DEBT.yaml::sim-hal-non-imu-sensors-bypass-runner`. **تَحديث J-ATM-UNIFY.6**: بَعد قَلب `fill_air_data_=true`، مَسار الـ **air-data** لِلمُتَحَكِّم (q̄/Mach/h مِن baro+GPS ground-speed × جَدوَل الكَثافَة) صار مُوَحَّداً عَبر chokepoint `derive_scheduler_air_data` الواحِد وَيَقرَأ مِن جَدوَل الفيزياء نَفسه (إغلاق Rule #108)؛ لَكِنّ المَسار ما زالَ **أَعمى عَن الرياح** بِنيوياً (لا pitot — ground-speed × ρ_table) — مُعلَن في `MOCK_DEBT::wind-blind-qbar-no-pitot` + `APPROXIMATION_REGISTRY::no-pitot-ground-speed-qbar`. الـ WASM محور parity يَعتَمِد عَلى `core_cpp/src/wasm/parity_driver.mjs` (checked in، Rule #23) + emsdk-built `build-wasm/jihad_core.wasm`؛ CI runner لا يَبني الـ WASM artefact بَعد — اِنظُر `MOCK_DEBT.yaml::wasm-parity-ci-wiring`.
>

### Track B — Closed-Loop Runner C++ حَصرياً

| Layer | Python مَسموح؟ |
| --- | --- |
| Endpoint dispatch (FastAPI) | ✅ |
| Backend construction (factory، مَرَّة/run) | ✅ |
| Tick loop body (1×/tick × 1000 ticks) | ❌ C++ حَصرياً |
| Snapshot conversion / multi-rate scheduler / sensor fusion callback | ❌ |

---
