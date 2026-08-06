# JIHAD — Decomposition Arithmetic (R5 Layer-Isolation Methodology)

> **Authority**: This file is the canonical specification of the
> *Subtraction Arithmetic* invariant referenced by `PENDING_PLAN.md`
> §P5 (line 445) and the **Decomposition-First (R5)** golden rule
> (`AGENTS.md` §1 Rule #2 — verification methodology).
>
> **Purpose**: A `delay(lab) − delay(direct) = MPC overhead` style
> equation only carries weight if every term, every bench, and every
> tolerance is named *before* the first bench is run. This document
> names them.
>
> **Scope**: 9 R5 bench campaigns (R5.1..R5.9) + R5.11 aggregator.
> Out of scope: R5.10 property tests (independent invariants, not
> stack-position subtraction).
>
> **Signed by**: DAL-A reviewer + Flight Authority Board — see
> §11 signature block.
>
> **Updated**: 2026-05-18 (P0.4 initial extraction).

---

## 1. Core Principle — *layer isolation by subtraction*

The flight stack is a stack: each layer (servo, sensor, scheduler,
EKF, MPC, bridge) adds **latency**, **jitter**, **CPU**, and a
**failure surface**. We cannot measure any one layer's overhead by
poking the flight binary — the layers are interleaved. So we run
**N benches** that each *exclude* one or more layers, and we recover
each layer's overhead by **arithmetic on bench metrics**:

```
metric(bench_A) − metric(bench_B) = overhead of layers in A but not in B
```

This works because each bench is **artifact-signed** (Ed25519 over
`SHA-256(data.csv + metrics.json + verdict)` per `bench_common.py`)
so re-running a bench produces a **bit-identical** artifact, and
subtraction across artifacts is **reproducible**.

The whole methodology fails the moment any bench result is *interpolated*
or *extrapolated*. Every subtraction below is a direct comparison of
two signed bundles — never a model.

---

## 2. Layer Inventory (the stack we are subtracting through)

The **canonical 8-layer stack** is set by `AGENTS.md` Rule #4 and is
the same taxonomy used by `Coverage Declaration` in every release
plan. The R5 bench registry (`router.py::_REGISTRY[*].layers`) maps
each bench to a subset of these layers using their integer index.

| # | Layer | Includes | Where it lives |
|---|---|---|---|
| **1** | Math Foundations | Eigen, quaternions, DARE, solvers | `core_cpp/src/math/` |
| **2** | GNC Algorithms | LQR, three-loop, SMC, H∞, MPC, EKF15/22, UKF15, PN, ZEM | `core_cpp/src/{gnc,nav}/` |
| **3** | Embedded Runtime | FreeRTOS, 1 kHz scheduler, watchdog, SPSC ring | `embedded/runtime/` + `embedded/rt/freertos/` |
| **4** | Board Definition | pin map, linker, clock tree, bootloader CRC | `embedded/boards/<board>/` |
| **5** | Drivers | IMU, baro, GPS, mag, INA226, BQ40Z80, CAN servo, pyro | `embedded/hal/*` + `core_cpp/src/drivers/` |
| **6** | Manufacturing | PCB shield, ATP, traveler database, JLCPCB QC | `docs/system/manufacturing/` |
| **7** | Certification | DO-178C objectives, MIL-STD-882E, ARP4754A | `docs/system/cert/` |
| **8** | Operations | RSO, NOTAM, range, insurance, 5-of-5 launch authority | `docs/system/SAFETY_CASE.md` §10 |

**Convention**: a bench that *contains* layer ℓₖ writes `ℓₖ ∈ B`. A
subtraction is meaningful **only** when the two benches differ in a
single contiguous range of layers — otherwise the difference is a
sum of unrelated overheads.

---

## 3. Bench → Layer Coverage Matrix

This matrix mirrors `_REGISTRY` in
`py_glue/m13_py/server/bench/router.py`. The matrix is the
**specification** the dispatcher implements; today only `noop` is
`status="available"` — the other rows are `status="planned"` and the
acceptance gates below become live as each bench lands (per
PENDING_PLAN.md §P5, ~73 sessions pending).

| Bench (router id) | Phase | DAL | ℓ1 Math | ℓ2 GNC | ℓ3 RT | ℓ4 Board | ℓ5 Driver | ℓ6 Mfg | ℓ7 Cert | ℓ8 Ops | Status |
|---|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|---|
| `noop` | R5.0 | B | ✓ | · | · | · | · | · | · | · | **available** |
| `property` | R5.10 | B | ✓ | · | · | · | · | · | · | · | planned |
| `direct` | R5.1 | B | · | · | · | · | ✓ | · | · | · | planned |
| `sensor` | R5.2 | B | · | · | · | · | ✓ | · | · | · | planned |
| `pil` | R5.3 | B | ✓ | ✓ | ✓ | ✓ | · | · | · | · | planned |
| `lab` | R5.4 | B | ✓ | ✓ | · | · | ✓ | · | · | · | planned |
| `ground` | R5.5 | B | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · | · | planned |
| `e2e_latency` | R5.6 | B | · | · | ✓ | ✓ | ✓ | · | · | · | planned |
| `scheduler_jitter` | R5.8 | B | · | · | ✓ | · | · | · | · | · | planned |
| `thermal_stress` | R5.7 | B | · | · | ✓ | ✓ | ✓ | · | · | · | planned |
| `watchdog` | R5.9 | **A** | · | · | ✓ | ✓ | ✓ | · | · | · | planned |
| `preflight_gate` | R5.11 | **A** | · | · | · | · | · | · | ✓ | ✓ | planned |

> **Drift guard**: when this matrix and `router.py::_REGISTRY` disagree,
> `router.py` wins. The auto-generated `PREFLIGHT_GATE_CRITERIA.md`
> (P0.4 step 3) uses the same drift check — that tool is the
> long-term protection against this matrix going stale.

**Reading rule**: `lab` (= ℓ1+ℓ2+ℓ5) differs from `direct` (= ℓ5)
by exactly `{ℓ1, ℓ2}` — i.e. the **math + GNC stack on top of the
driver layer**. Hence:

```
delay(lab) − delay(direct) = GNC + math overhead end-to-end
```

`ground` differs from `lab` by adding `{ℓ3, ℓ4, ℓ6}` — RT scheduler,
board init, and the physical airframe (manufacturing). That
subtraction recovers **scheduler + boot + airframe overhead** on the
wire, which is *not* a pure CPU number — we use it for *interface
contract validation*, not for the latency arithmetic in §4.

---

## 4. Canonical Subtractions (the equations we will verify)

Every equation here is a **gate** in `R5 Acceptance gate aggregate`
(PENDING_PLAN.md lines 466–472). All tolerances are **two-sided**
unless stated. Units: latency in milliseconds, jitter in p99 ms.

### 4.1 — End-to-end GNC overhead (math + GNC layers)

```
delay_p99(lab) − delay_p99(direct) = overhead(ℓ1 math + ℓ2 GNC)
```

| Quantity | Value | Source |
|---|---|---|
| Expected magnitude | ≈ 5–20 ms (controller-dependent) | architecture estimate |
| Reproducibility window | **± 5 ms** | PENDING_PLAN.md line 468 |
| Required passes | 3 consecutive identical runs per unit | R5.11 |
| Reviewer DAL | B | bench signing DAL = B |

### 4.2 — MPC overhead in isolation

When the operator runs `/lab` with controller = `mpc_nominal` vs
controller = `pid_baseline` (same rocket, same scenario, same servos):

```
delay_p99(/lab, mpc) − delay_p99(/lab, pid) = MPC_isolated_overhead
```

| Quantity | Value | Source |
|---|---|---|
| Expected magnitude | 8–15 ms typical, ≤ 20 ms desert preset | `THERMAL_STRESS` doc |
| Tolerance | ± 5 ms | propagated from §4.1 |
| Watchdog deadline | 100 ms (R4.8.3 sets neutral) | `bridge_watchdog.cpp` |

### 4.3 — End-to-end latency budget

```
L_total = L_sensor_in + L_bridge_in + L_GNC + L_bridge_out + L_servo_act
```

Measured *directly* by `e2e_latency` (tap-to-actuator with
solenoid-tap reference). Verified by **two** subtractions:

```
L_total(e2e_latency) ≈ L_driver(direct) + L_sensor(sensor) + L_GNC(lab − direct)
       ± 5 ms                                                    (*)
```

If (*) fails, **one** of the benches is wrong — the equation is the
self-consistency check.

| Quantity | Value | Source |
|---|---|---|
| Budget cap | **p99 ≤ 100 ms over 200 tap events** | PENDING_PLAN.md line 469 |
| Sample size | ≥ 200 tap events per run | R5.6 acceptance |
| Reviewer DAL | B | end-to-end timing |

### 4.4 — Thermal degradation

```
delay_p99(thermal_stress, desert) − delay_p99(lab, baseline) = thermal_degradation
```

| Quantity | Value | Source |
|---|---|---|
| Desert preset cap | **p99 MPC ≤ 20 ms, deadline-miss < 5 %** | PENDING_PLAN.md line 470 |
| Reviewer DAL | B | thermal_stress |

### 4.5 — Scheduler jitter under load

```
jitter_p99(scheduler_jitter, heavy_load) − jitter_p99(scheduler_jitter, idle) = load_induced_jitter
```

| Quantity | Value | Source |
|---|---|---|
| Degradation cap | **p99 degrade ≤ 50 % vs baseline** | PENDING_PLAN.md line 471 |
| Reviewer DAL | B | RTOS jitter |

### 4.6 — Watchdog detection latency

`watchdog` directly measures detection latency per injected fault
mode (no subtraction — independent quantity).

| Quantity | Value | Source |
|---|---|---|
| Detection cap | **≤ 200 ms per fault mode** | PENDING_PLAN.md line 472 + SR-DRV-015 |
| Reviewer DAL | **A** | watchdog DAL-A reviewer signed v16 |

---

## 5. Three-unit gate (R5.5 + R5.11)

The aggregate R5 acceptance from PENDING_PLAN.md line 467:

```
3 units × preflight preset × 3 runs = 9 consecutive GO
```

Decomposition:

- **3 units** — proves the chain is not unit-specific (catches one-off
  fabrication errors). Tied to R2.8 Wave A manufacturing (3 successive
  integrated units passing ATP, PENDING_PLAN.md §P8).
- **preflight preset** — the bench profile defined by
  `_REQUIRED[FlightStage.STATIC_FIRE]` (see
  `PREFLIGHT_GATE_CRITERIA.md`).
- **3 runs each** — proves session-to-session reproducibility (catches
  thermal drift, RTOS warm-up artefacts).
- **9 consecutive GO** — no `STALE`, no `FAIL`, no `ABORT`, no
  `MISSING` across the 27 (= 3 × 3 × 3) gate columns.

Failure of any single run **resets the streak** to zero. This is the
single most expensive gate in R5; it is also the only one a Flight
Authority Board can sign without independent re-verification.

---

## 6. What this methodology does NOT prove

The subtraction arithmetic is **necessary but not sufficient**:

1. It does not prove the *correctness* of any layer — only the
   **overhead** that layer contributes. Correctness comes from
   R5.10 property tests + GoogleTest unit suite (`core_cpp/tests/`).
2. It does not prove **safety** of a fault interaction — only that
   the layer-isolated overhead matches the integrated overhead under
   nominal conditions. Fault interactions are covered by R5.9
   `/watchdog` + FMEA in `SAFETY_CASE.md`.
3. It does not prove **flight readiness** — that is the aggregate
   GO from `R5.11 evaluate_gates()`, per `PREFLIGHT_GATE_CRITERIA.md`.

The Flight Authority Board must read this document **with**
`PREFLIGHT_GATE_CRITERIA.md` + `SAFETY_CASE.md` to render a signed
launch decision.

---

## 7. Anti-patterns we are explicitly rejecting

These were considered and rejected during R5 design:

| Anti-pattern | Why rejected |
|---|---|
| "Run the integrated bench and read each layer's CPU%" | OS-level CPU% is shared between layers — cannot separate EKF from MPC when both run in the same task. |
| "Use a profiler instead of subtraction" | Profilers perturb timing (`-pg` adds ≈ 8 % latency on STM32H7), breaking flight-grade timing measurements. |
| "Subtract simulation timings instead of bench timings" | Simulation latency is dominated by the host scheduler, not the FC scheduler — the subtraction does not transfer. |
| "Single-run subtraction" | Single runs cannot prove reproducibility — 3-run rule (§5) is mandatory. |

---

## 8. Cross-references

- **Bench infrastructure** — `py_glue/m13_py/server/bench/bench_common.py`
  (`BenchBundle`, signing, on-disk layout).
- **Aggregator** — `py_glue/m13_py/server/bench/preflight_gate.py`
  (`evaluate_gates`, `issue_flight_cert`).
- **Per-stage required-set** — `PREFLIGHT_GATE_CRITERIA.md` §3 (auto-generated mirror).
- **Hardware on-hand** — `HARDWARE_MASTER_PLAN.md` (procurement v17).
- **Safety case** — `docs/system/SAFETY_CASE.md` v2.
- **Failure matrix** — `docs/system/FAILURE_MATRIX.yaml`.
- **Plan rows** — `PENDING_PLAN.md` lines 20, 442–474, 2132.

---

## 9. SR coverage

| SR | DAL | Phase | Anchor in this doc |
|---|---|---|---|
| SR-BEN-001..005 | B | R5.0 | §1 (signing root) |
| SR-BEN-060 | B | R5.10 | §6.1 (correctness floor) |
| SR-BEN-070 | B | R5.11 | §5 (aggregator) |
| SR-BEN-071 | A | R5.11 | §6 (signing protocol) |
| SR-OPS-001..006 | A | R2.10 | §5 (Flight Authority) |
| SR-DRV-015 | A | R2.4 | §4.6 (watchdog) |

---

## 10. Change log

| Date | Author | Change |
|---|---|---|
| 2026-05-18 | P0.4 initial | Extracted from `PENDING_PLAN.md` §P5, `PENDING_PLAN.md` §R5.11 (deprecated, content folded into PENDING_PLAN), `preflight_gate.py` docstrings, and `AGENTS.md` Rule #2 invariant. |

---

## 11. Signature block

This document becomes authoritative only when **all three** signatures
below are present. Signatures are recorded in the audit chain
(`data/audit/preflight_methodology.jsonl`) using the same Ed25519
trust root as `bench_common.py`.

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **DAL-A reviewer** | _pending_ | _pending_ | — | — |
| **Flight Authority Board chair** | _pending_ | _pending_ | — | — |
| **GNC technical lead** | _pending_ | _pending_ | — | — |

Until all three rows are filled, the methodology is **draft** and the
R5.11 aggregator **must** return `overall = NO-GO` regardless of the
per-bench results (enforced by `preflight_gate.py::issue_flight_cert`
once the signing wire-up of P0.4 step 3 lands).
