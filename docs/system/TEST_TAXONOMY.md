# JIHAD — Test Taxonomy & Decomposition Arithmetic

> **Authority**: canonical reference for the 11 isolation tests that
> gate every flight. Per `.windsurfrules` Rule #2 (Hardware-First) and
> the R5 Decomposition Charter, no flight may launch without 10 PASS
> verdicts in this taxonomy.
>
> **Status**: v1 (2026-05-08) — opened under J-R5.0.1.
> **Owners**: Quality Lead (verification), HW Lead (instrumentation),
> GNC Lead (algorithms under test).
>
> **Companion documents**:
> - `docs/system/DECOMPOSITION_ARITHMETIC.md` — subtraction formulas
> - `docs/system/PREFLIGHT_GATE_CRITERIA.md` — per-stage thresholds
> - `PENDING_PLAN.md` — phase implementation plan
>
> **Sign-off** (J-R5.0.1 acceptance):
> - [ ] Quality Lead — verification methodology accepted
> - [ ] HW Lead — instrumentation BOM accepted
> - [ ] GNC Lead — DAL classification accepted

---

## 0. The One Idea

> **No flight without decomposed verification.**
> Every layer is measured in isolation, every pair-difference reveals
> exactly one layer's contribution, and the final 10-gate signature
> chain is the audit-grade record that the rocket is ready.

The arithmetic:

```
delay(layer N+1) − delay(layer N) = overhead introduced by layer N+1
```

If a single end-to-end test fails, you do not know which of 5 layers
broke it. With layered tests, the difference between consecutive tests
names the responsible layer in seconds — not in days of forensic log
archaeology.

The 8 layers (per `.windsurfrules` Rule #4):

```
8. Operations         (RSO, NOTAM, range, insurance)
7. Certification      (DO-178C, MIL-STD-882E, SAE ARP4754A)
6. Manufacturing      (PCB, ATP, QC, traveler database)
5. Drivers            (production-grade, DAL-aware, 2nd-source)
4. Board Definition   (pin map, linker, clock, bootloader)
3. Embedded Runtime   (RTOS, scheduler, watchdog)
2. GNC Algorithms     (control, guidance, nav)
1. Math Foundations   (Eigen, quaternions, solvers)
```

---

## 1. The 11 Test Categories

Tests with fewer layers come first; their results subtract from later
tests to localise contributions.

| # | Test | Layers | DAL | Phase | Hardware needed |
|---|---|---|---|---|---|
| 1 | `/property` | 1 | B | R5.10 | none (pure software) |
| 2 | `/direct` | 5 (servo) | B | R5.1 | servo bench, CAN-USB |
| 3 | `/sensor` | 5 (sensors) | B | R5.2 | sensor breakouts, shaker |
| 4 | `/pil` | 1-4 | B | R5.3 | FC + USB-CDC |
| 5 | `/lab` | 1-2, 5 | B | R5.4 | servo bench + SITL host |
| 6 | `/ground` | 1-6 | B (A gate) | R5.5 | full FC + sensors + servos |
| 7 | `/e2e_latency` | 3-5 | B | R5.6 | solenoid tap + logic analyzer |
| 8 | `/scheduler_jitter` | 3 | B | R5.8 | FC + DWT counter |
| 9 | `/thermal_stress` | 3-5 | B (A gate) | R5.7 | thermal chamber |
| 10 | `/watchdog` | 3-5 | A | R5.9 | FC + signed fault injector |
| 11 | `/preflight_gate` | 7-8 | A | R5.11 | aggregator + Flight Authority |

---

## 2. Per-Test Specification

Each entry below is the canonical contract — inputs, outputs, isolation
property, and the differences it enables. Implementation lives in
`embedded/bench/<name>/`. Detailed runbooks in `docs/system/benches/`.

### 2.1 `/property` — Mathematical Laws

| Field | Value |
|---|---|
| Layers | 1 (math foundations) |
| Excludes | 2-8 (no algorithm, no embedded, no hardware) |
| DAL | B |
| Hardware | None — pure software |
| Inputs | Hypothesis-generated quaternions, vectors, matrices |
| Outputs | PASS/FAIL per law, counter-example seed if FAIL |
| Throughput | quick=100, ci=1000, thorough=10000 examples |
| Wall time | ≤ 10 min for ci profile |
| Cadence | every PR (quick), nightly (thorough) |
| Isolation | A failure here means the math itself is broken — not the algorithm using it. Catches NaN, Inf, subnormal, sign-flip, overflow defects. |
| Subtraction role | Baseline for layer 1. If `/pil` fails but `/property` passes, layer 1 is exonerated. |

### 2.2 `/direct` — Servo Baseline (PC → CAN → servo)

| Field | Value |
|---|---|
| Layers | 5 (servo driver only) |
| Excludes | 1-4 (no math, no algorithm, no FC) |
| DAL | B |
| Hardware | PEAK PCAN-USB + servo bench (HS-422 or EPOS4) |
| Inputs | 11 patterns: step, freq_sweep, ramp, backlash, linearity, hold_drift, end_stop, dead_band, stiction, staircase, mech_limits |
| Outputs | step τ, slew rate, bandwidth, hysteresis area, transport delay |
| Wall time | ≤ 15 min full pattern set per servo |
| Cadence | per-unit at ATP, before every static fire |
| Isolation | Excludes the FC entirely. If `/lab` − `/direct` blows up, MPC is to blame, not the servo. |
| Subtraction role | `delay(/direct)` is the floor for every higher-layer servo path. |

### 2.3 `/sensor` — Sensor Characterization

| Field | Value |
|---|---|
| Layers | 5 (sensor drivers + the IC itself) |
| Excludes | 1-4, 6-8 (no GNC path) |
| DAL | B (frame_check is safety-critical) |
| Hardware | Sensor breakouts on quiet bench, shaker, tilt plate |
| Inputs | static (5 min), Allan tau-grid, 6-position frame, vibration sweep, dynamic-range step |
| Outputs | noise floor, ARW, bias instability, sample rate, frame correctness, FFT |
| Wall time | quick=30 min, allan_long=2 hr |
| Cadence | per-unit at ATP, after any sensor swap |
| Isolation | Excludes the EKF. Allan and noise floor measure the sensor IC alone. |
| Subtraction role | Allan results auto-feed `gnc_config.estimation.sensors.*_noise_std`. |

### 2.4 `/pil` — Processor-In-Loop

| Field | Value |
|---|---|
| Layers | 1-4 (math, GNC, runtime, board) |
| Excludes | 5 (real sensors replaced by USB-CDC fakes) |
| DAL | B |
| Hardware | FC + USB-CDC link to host |
| Inputs | Deterministic 1 kHz IMU stream from a mission file |
| Outputs | MPC solve p50/p95/p99, MHE solve time, EKF convergence, full trajectory |
| Wall time | ≤ 20 min per scenario |
| Cadence | every firmware bump, after any GNC change |
| Isolation | Excludes sensor noise. If `/ground` − `/pil` blows up, sensor pipeline is to blame. |
| Subtraction role | Measures pure CPU + algorithm cost. |

### 2.5 `/lab` — SITL + Real Servos (no FC)

| Field | Value |
|---|---|
| Layers | 1-2, 5 (math, GNC, real servo path) |
| Excludes | 3-4 (no FC runtime, no board) |
| DAL | B |
| Hardware | Servo bench + SITL host running MPC |
| Inputs | Mission file, 60-min soak |
| Outputs | Per-frame MPC time on host, servo cmd ↔ feedback delta, jitter |
| Wall time | 60 min soak |
| Cadence | before every tethered |
| Isolation | Real servos in loop, FC overhead removed. |
| Subtraction role | `delay(/lab) − delay(/direct) ≈ MPC overhead on host`. |

### 2.6 `/ground` — Full Static Vehicle (no flight)

| Field | Value |
|---|---|
| Layers | 1-6 |
| Excludes | 7-8 (no flight, no operations) |
| DAL | B (extended preset is an A gate for static fire) |
| Hardware | Full vehicle on stand, motor inert |
| Inputs | preflight (1 min), quick (2 min), standard (5 min), extended (15 min) |
| Outputs | EKF innovation ratios, attitude drift, MPC p99 under load, CPU%, internal temp |
| Wall time | ≤ 15 min for extended |
| Cadence | before every static fire (extended), tethered (standard) |
| Isolation | Static, but everything else flight-grade. Catches integration bugs that PIL + Lab cannot. |
| Subtraction role | `delay(/ground) − delay(/pil) ≈ sensor pipeline cost`. |

### 2.7 `/e2e_latency` — End-to-End Transport Delay

| Field | Value |
|---|---|
| Layers | 3-5 (full chain) |
| Excludes | 1-2 (math + algorithm not under test, only their latency) |
| DAL | B |
| Hardware | Solenoid tap injector + Saleae Logic 8 |
| Inputs | 50+ tap events, swept across phases |
| Outputs | L_sensor, L_mpc, L_actuator, L_total p50/p95/p99 |
| Wall time | ≤ 10 min per session |
| Cadence | before every tethered |
| Isolation | Wire-clock latency with sub-µs precision (DWT + external probe). |
| Subtraction role | `L_sensor + L_mpc + L_actuator = L_total ± 5 ms` — sanity check. |

### 2.8 `/scheduler_jitter` — RTOS Determinism

| Field | Value |
|---|---|
| Layers | 3 (RTOS scheduler only) |
| Excludes | 1-2, 4-8 |
| DAL | B |
| Hardware | FC + DWT-cycle timestamp capture |
| Inputs | baseline (idle), light_load (50% CPU), heavy_load (100% + ISR storm) |
| Outputs | Per-stream stddev, p99, dropped-cycle count |
| Wall time | ≤ 10 min per scenario |
| Cadence | after every RTOS config change |
| Isolation | Pure scheduler proof; no GNC under test. |
| Subtraction role | Confirms FC has real-time headroom; later tests' jitter is not the scheduler's fault. |

### 2.9 `/thermal_stress` — Thermal Deadline Miss

| Field | Value |
|---|---|
| Layers | 3-5 under heat |
| Excludes | flight ops, cert |
| DAL | B (desert preset is an A gate for tethered) |
| Hardware | Thermal chamber + NTC probes |
| Inputs | quick (5 min), standard (30 min), desert (30 min + 65°C preheat + load), extreme (60 min + 72°C) |
| Outputs | Pre/post-throttle MPC p99, deadline miss rate, internal temp vs probe |
| Wall time | up to 60 min |
| Cadence | before every desert flight |
| Isolation | Same FC, same algorithms — only thermal environment changes. |
| Subtraction role | `p99(post) − p99(pre) = thermal penalty in ms`. |

### 2.10 `/watchdog` — Crash Injection Matrix

| Field | Value |
|---|---|
| Layers | 3-5 (runtime, drivers, recovery paths) |
| Excludes | 1-2 (math + algorithm correctness) |
| DAL | A |
| Hardware | FC + signed fault injector (debug build only) |
| Inputs | 8 modules × 4 fault modes (hang, crash, deadlock, starvation) × 4 scenarios (solo, repeated, manual, cascading) |
| Outputs | Detection ms, restart ms, recovery ms, cascading bystander uptime |
| Wall time | ≤ 20 min for full matrix |
| Cadence | before every flight |
| Isolation | Faults are injected, not natural. Watchdog must catch each within budget. |
| Subtraction role | n/a — correctness test, not a delay test. |

### 2.11 `/preflight_gate` — Aggregator + Flight Authority

| Field | Value |
|---|---|
| Layers | 7-8 (operations + cert audit) |
| Excludes | none — consumes all 10 prior |
| DAL | A |
| Hardware | None directly — consumes the 10 signed bundles |
| Inputs | 10 signed bench artifacts + Flight Authority signatures |
| Outputs | Aggregated GO/NO-GO + signed PDF flight-readiness report |
| Wall time | ≤ 5 min for aggregation |
| Cadence | before every flight |
| Isolation | Trust anchor. Flight Authority signs only after seeing 10 PASS hashes. |
| Subtraction role | n/a — terminal node. |

---

## 3. Decomposition Arithmetic — Key Subtraction Formulas

The full table lives in `docs/system/DECOMPOSITION_ARITHMETIC.md`. The
ones that matter most for diagnosis:

| Pair | Formula | What it isolates |
|---|---|---|
| `/lab − /direct` | `≈ MPC overhead on host` | The algorithm cost without the FC |
| `/ground − /pil` | `≈ sensor pipeline cost` | Driver + filtering overhead |
| `/ground − /lab` | `≈ FC overhead vs host` | Cortex-M7 vs x86-64 cost |
| `/e2e_latency − Σ(L_sensor, L_mpc, L_actuator)` | `≤ 5 ms` | Per-layer measurement sanity |
| `/thermal_stress (post − pre) p99` | `≤ 2× p99` | Thermal throttling cost |
| `/scheduler_jitter (heavy − baseline) p99` | `≤ 50% degradation` | Scheduler headroom |

If any formula violates its expected band, **stop and find the layer**.
Do not aggregate further; do not sign the gate.

---

## 4. Pre-Flight Gate Sequence

Per stage, the bench tests required before sign-off:

| Flight stage | Required gates | Max age |
|---|---|---|
| **R2.9.1 static fire** | property, direct, sensor, lab, ground (extended) | 72 h |
| **R2.9.5 tethered** | + pil, scheduler_jitter, watchdog | 24 h |
| **R2.10.3 free flight (low)** | + e2e_latency, thermal_stress | 8 h |
| **R2.10.5 free flight (mid)** | all 10 | 8 h |
| **R2.10.6 free flight (full)** | all 10 + Flight Authority signature | 4 h |

If any required gate is older than max age, it must be re-run. The
aggregator (`preflight_gate.py`) refuses to sign `flight_cert` when:

- any required gate has `verdict == NO-GO`,
- any required gate has `age > max_age`,
- any signature in the chain fails verification,
- the unit serial in the bench bundle does not match the unit on the pad.

---

## 5. Bench Artifact Format

Every bench produces a deterministic bundle:

```
<run_id>/
├── metadata.json        # unit_serial, firmware_hash, toolchain_version, timestamp_utc
├── data.csv             # raw measurements (deterministic precision, sorted headers)
├── metrics.json         # computed percentiles, verdict, threshold table
├── verdict              # single token: PASS | FAIL | ABORT
└── signature.ed25519    # detached signature over data.csv + metrics.json
```

**Determinism requirement**: same bench + same hardware + same firmware
+ same input → bit-identical `data.csv`. CI verifies via repro test.

---

## 6. Glossary

- **Layer**: one of the 8 architectural levels in the rocket stack
  (math → ops). Defined in `.windsurfrules` Rule #4.
- **Isolation**: a test exercises layer N without exercising layer N+k
  for any k > 0 (or any unrelated layer).
- **Subtraction**: `delay(test_at_layer_N+1) − delay(test_at_layer_N)`
  yields the overhead introduced by layer N+1 alone.
- **DAL**: Design Assurance Level (A=catastrophic, B=hazardous, C=major,
  D=minor) per DO-178C. Determines coverage requirements and reviewer
  independence.
- **Verdict**: PASS (within all thresholds), FAIL (any threshold
  violated), ABORT (test could not run; e.g., bench equipment offline).
- **Bench artifact**: signed, deterministic, versioned bundle produced
  by every bench run. Lives in audit chain.
- **Pre-flight gate**: aggregator that refuses to sign `flight_cert`
  unless all required bench artifacts are PASS and recent enough.

---

## 7. Open Items

- [ ] J-R5.0.1 sign-off (this document)
- [ ] J-R5.0.2 → J-R5.0.11 implementation (R5.0 phase)
- [ ] R5.10 property tests first (standalone — software only, fast cycle)
- [ ] R5.1-R5.9 bench tests (gated on R5.0 + per-test BOM)
- [ ] R5.11 aggregator + Flight Authority integration

---

@req SR-BEN-001, SR-BEN-002, SR-BEN-003, SR-BEN-004, SR-BEN-005
