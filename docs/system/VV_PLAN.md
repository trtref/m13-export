# JIHAD — Verification & Validation Plan

> **Document ID**: JIHAD-VV-001
> **Version**: 1.1
> **Date**: 2026-07-31
> **References**: SRS.md, SAFETY_CASE.md, FAILURE_MATRIX.yaml

---

## 1. Test Pyramid

```
Level 7 ─── Free-flight test ──────────────── (real launch)
Level 6 ─── Captive-carry / Tower test ─────── (everything except flight)
Level 5 ─── HIL (Hardware-in-the-Loop) ──────── (real sensors + actuators + MCU)
Level 4 ─── PIL (Processor-in-the-Loop) ────── (flight code on MCU, sim on PC)
Level 3 ─── SIL (Software-in-the-Loop) ────── (6-DOF + GNC + FDIR on PC)
Level 2 ─── Integration (parity) ───────────── (Python ↔ C++ module boundaries)
Level 1 ─── Unit ────────────────────────────── (per-function GoogleTest / pytest)
```

### Level 1 — Unit Tests

| Scope | Framework | Current count | Target |
|---|---|---|---|
| C++ core (`core_cpp/`) | GoogleTest | generated below | 100% line, 90% branch |
| Python bindings (`py_glue/tests/`) | pytest | generated below | 100% line |
| Web UI (`web/src/`) | Vitest | generated below | 80% line |

**Tooling**: `gcovr` (C++), `pytest-cov` (Python), `vitest --coverage` (Web).

The inventory below is generated from live source by
`tools/build_vv_evidence.py`; `--check` rejects drift in both this plan and
the AIAA G-077 evidence catalog.

<!-- BEGIN AUTO-GENERATED TEST INVENTORY -->
| Harness | Files | Statically discovered test cases |
|---|---:|---:|
| C++ GoogleTest | 291 | 4691 |
| Python pytest | 740 | 9739 |
| Web Vitest | 658 | 7467 |
| Playwright E2E | 40 | collected at runtime |

Source: `tools/build_vv_evidence.py`; freshness is blocking in CI.
<!-- END AUTO-GENERATED TEST INVENTORY -->

### Level 2 — Integration / Parity Tests

| Scope | Method | Count |
|---|---|---|
| Quaternion ops | ULP ≤ 4 across Python ↔ C++ | 24 |
| Geodesy + Gravity | ULP ≤ 128 or abs 1e-9 | 39 |
| Dynamics (aero/mass/prop/EOM) | Parity pytest vs C++ | ~100 |
| GNC backends | Parity | ~60 |
| Simulator trajectory | RMS ≤ 1e-6 m over 30 s | 9 |
| WASM (browser) ↔ C++ | ULP ≤ 4 | 11 |

### Level 3 — SIL (Software-in-the-Loop)

Full 6-DOF simulation on PC with GNC + health diagnostics + telemetry pipeline.

- **Nominal**: 10+ preset trajectories run clean without technical failure.
- **Dispersed**: Monte Carlo campaign (see §2).
- **Fault/diagnostic injection**: Every entry in `FAILURE_MATRIX.yaml` executed in SIL.
- **Regression**: Any code merge must pass Level 1 + Level 2 + Level 3 nominal.

### Level 4 — PIL (Processor-in-the-Loop)

Flight software cross-compiled to STM32H7/Jetson, communicating with PC-hosted
6-DOF via UART bridge. Validates timing + memory on real hardware.

- **Acceptance**: jitter < 100 µs (SR-TIM-002), RAM ≤ 384 kB (SR-RES-001).
- **Phase**: 7+.

### Level 5 — HIL (Hardware-in-the-Loop)

Real sensors (IMU, GPS, baro, mag) + real actuators (servos) connected to the
flight computer. Simulated environment injected via sensor stimulators.

- **7 suites** (mapped to Stage 7 Validate wizard):
  1. Direct servo test
  2. Ground loop test
  3. Lab integration
  4. End-to-end latency
  5. Scheduler jitter
  6. Thermal stress
  7. Watchdog recovery
- **Acceptance**: all FAILURE_MATRIX entries that map to HIL.
- **Phase**: 8+.

### Level 6 — Captive / Tower Test

Physical rocket on a test stand or captive carry platform. All systems active
except propulsion (or short-duration static fire).

- **Validates**: sensor calibration, EMI, vibration, comm link at distance.
- **Phase**: post-13.

### Level 7 — Free Flight

Actual launch. Data recorded by black-box logger, downlinked via telemetry.

- **Post-flight**: KML track, black-box CSV, MC comparison vs actual.
- **Phase**: post-13 (Phase B1 — Flight Test & Qualification Loop).

---

## 2. Monte Carlo Dispersion Campaigns

### 2.1 Configuration

| Parameter | Distribution | Range |
|---|---|---|
| Wind (3-axis) | Gaussian | ± 3σ from atmospheric model |
| IMU bias drift | Random walk | ± spec sheet 1σ |
| Aero coefficients (Cd, CL, Cm) | Uniform | ± 15% |
| Mass (dry + propellant) | Gaussian | ± 5% |
| GPS dropout duration | Uniform | 0–10 s |
| Motor thrust | Gaussian | ± 8% |
| CG offset | Uniform | ± 2 cm (3-axis) |
| Launch pitch/azimuth | Gaussian | ± 0.5° |

### 2.2 Campaign Requirements

| When | Min runs | SR checked |
|---|---|---|
| Per release | 10,000 | SR-PER-001 (CEP), SR-PER-002 (alt), envelope-violation statistics |
| Pre-flight | 1,000 | Quick confidence check with actual weather |
| Qualification | 100,000 | Full statistical confidence for Pc |

### 2.3 Outputs

- CEP (50th/90th/99th percentile)
- Mission success rate
- Envelope-violation rate (by cause)
- 99th-percentile max altitude, max-Q, max-g
- Dispersion ellipse (3σ) overlay on map
- Impact footprint vs geofence

### 2.4 Tooling

`py_glue/m13_py/mc_runner.py` — seed-controlled, multiprocessing, JSON + CSV
output, integrates with `POST /api/mc/run` endpoint.

---

## 3. Coverage Targets

| Module | Line | Branch | MC/DC | Tool |
|---|---|---|---|---|
| FDIR (voting, fault_tree) | 100% | 100% | **100%** | gcovr + llvm-cov |
| Arming sequence | 100% | 100% | **100%** | gcovr |
| Guidance | 100% | 95% | — | gcovr |
| Control / Allocation | 100% | 95% | — | gcovr |
| Navigation (EKF) | 100% | 90% | — | gcovr |
| Telemetry parser | 100% | 90% | — | gcovr |
| Dynamics | 100% | 90% | — | gcovr |
| Python orchestration | 90% | — | — | pytest-cov |
| Web UI | 80% | — | — | vitest --coverage |

---

## 4. Failure-Mode Test Matrix

See `FAILURE_MATRIX.yaml` for the complete list (≥ 40 entries).

Each entry maps:
```
fault → injection method → detection target → recovery target → test ID → SR IDs
```

Categories:
- **Sensor faults**: stuck, NaN, CRC error, bias jump, dropout
- **Actuator faults**: servo jam, lag, reversed polarity
- **Power faults**: brownout, battery low, regulator failure
- **Communication faults**: link loss, GPS spoof, telemetry corruption
- **Software faults**: task overrun, memory corruption, stack overflow
- **Timing faults**: clock drift, deadline miss, priority inversion

---

## 5. Acceptance Gates

Each phase has a quantitative gate defined in `SRS.yaml` under `phase_N`.
A phase cannot be closed until:

1. All SRs tagged to that phase PASS (code exists + test exists + test passes).
2. Coverage targets met for modules touched.
3. No open P1/P2 bugs in the phase's scope.
4. Traceability report (`tools/gen_traceability.py`) shows 0 orphan SRs.

---

## 6. Regression Policy

- **Pre-merge**: Level 1 + Level 2 (< 5 min).
- **Nightly**: Level 1 + Level 2 + Level 3 nominal (< 30 min).
- **Weekly**: Level 3 full MC (1,000 runs) + coverage report.
- **Pre-release**: Level 3 full MC (10,000 runs) + Level 4 PIL + Level 5 HIL.
