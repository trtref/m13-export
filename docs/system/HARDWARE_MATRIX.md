# Hardware Readiness Matrix — Release 3 algorithms

> **Author**: Agent C — `r3-agent-c-docs-ui` branch.
> **Date sealed**: 2026-05-08. **Amended**: 2026-05-10 (Pixhawk 6X adoption — see §0).
> **Application of `.windsurfrules` Rule 2 (Hardware-First)** on the R3
> deliverables. Each algorithm is mapped to the 8-layer stack to surface
> *what is software-complete* vs. *what still requires hardware*.
>
> Pair with `docs/system/COVERAGE_R3.md` (per-session Coverage
> Declaration) and `PENDING_PLAN.md` §2.1 (8-layer reference).
>
> 📌 **Scope note (2026-05-10)**: this matrix is *algorithm-centric* (one
> row per R3 algorithm → hardware readiness). The complementary
> *hardware-centric* view (one row per board / driver / protocol → status)
> is in **`HARDWARE_MASTER_PLAN.md` §5**. Read together for a full picture.

---

## 0. v2 Amendment (2026-05-10) — Pixhawk 6X collapses L4 + L6

`BOARD_DECISION.md` v2 retired the custom-PCB primary path and adopted Pixhawk 6X (FMUv6X). This collapses two layers from ❌ to ✅ for every R3 algorithm:

| Layer | v0 status | v2 status | Reason |
|---|---|---|---|
| **L4 Board definition** | ❌ for all R3 algorithms (waiting on `jihad-fc-v1` PCB fab) | ✅ for all R3 algorithms (Pixhawk 6X is COTS, manifest at `embedded/boards/pixhawk-6x/board.yaml`) | Vendor-engineered PCB, flight-proven on M130 |
| **L6 Manufacturing** | ❌ for all (custom PCB fab + ATP not started) | ✅ for all (Holybro is the vendor; ATP is vendor-side; JIHAD ATP scope shrinks to shields only) | Vendor handles FMU manufacture |
| **L5 Drivers** | ❌ for all (stubs return DEVICE_ABSENT) | 🟡 in progress (vendored fork plan per `PX4_LEVERAGE.md` v2 §2.2) | Sensor drivers ported from PX4 + adapted to JIHAD HAL during R2.3 |

The matrix in §"Matrix" below is **rewritten from scratch under v2** to reflect the collapsed columns. The per-algorithm rows are preserved; only the L4/L5/L6 columns shift.

**Current scope**: Pixhawk 6X adoption did not unlock DAL-A capabilities by
itself. The pyro chain runs over Pixhawk AUX pins to a COTS arm switch and COTS
igniter module. No custom shield PCB is in scope. Independent review remains
required for the pre-launch pyro and release chain.

---

## Legend

| Symbol | Meaning |
|---|---|
| ✅ | Layer covered (production-grade — ready for the layer above) |
| 🟡 | Layer covered (literature / reference, not yet certified) |
| ❌ | Layer not covered |
| 🛑 | Layer blocked on a missing discipline / hardware not built |
| ✱ | "in flight" by another agent — see footnote |

---

## Matrix (R3.6 + R3.7) — v2 (Pixhawk 6X)

| Algorithm | L1 Math | L2 GNC | L3 RT runtime | L4 Board | L5 Driver | L6 Mfg | L7 Cert | L8 Ops |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| Thermal model        | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| Structural model     | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| Seeker model         | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| RCS cold-gas         | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| **Pyro driver** (R3.6.4) | ❌ | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 |
| Liquid engine        | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| Hybrid engine        | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| Multi-stage orch.    | ✅ | ✅ | 🟡 | ✅ | 🟡 | ✅ | ❌ | ❌ |
| Sim main-loop wiring (R3.7.4) | ✅ | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 | 🛑 |

**Reading the matrix**: L4 (Board) and L6 (Manufacturing) are now ✅ for every algorithm whose underlying sensor or actuator exists on Pixhawk 6X. L5 (Driver) is 🟡 (vendored fork plan documented; adaptation work still pending in R2.3). L3 stays 🟡 because WCET measurement on the target still requires the bench. L7 + L8 are unchanged from v0 — they require RSO + cert authority + range, none of which the program has yet.

**Pyro driver row stays 🛑 across the board** because:
1. The DAL-A interlocks (mechanical arm switch, GPIO double-vote, shorting plug) live on the **shield**, not on the FMU.
2. The shield is a separate custom PCB whose schematic + PCB fab + ATP is R2.5 work.
3. An independent EE + safety reviewer (currently TBD per `BOARD_DECISION.md` v2 §5 issue #6) must approve before R2.5 merges.

The Pixhawk 6X adoption *did not* on its own solve the DAL-A pyro gap. It
collapsed L4/L6 for the DAL-B algorithm domain. The pre-launch pyro path uses
the COTS arm switch, COTS igniter module, and Pixhawk AUX pins.

🟡 on L3 means *the C++ class is structured for real-time execution
(no `new`/`malloc` on hot path, bounded loops, FP-deterministic flags
inherited via the `jihad_core` target) but it has **NOT** been measured
on a target board with WCET budget and watchdog wiring.* That promotion
to ✅ is R2.6 territory.

🛑 on the pyro driver row means **every** layer above L1 is blocked,
not just L4. The reason: the algorithm itself cannot be safely written
without the arm-switch contract (L4 + L5 + L8 procedural shorting plug)
because the design depends on which interlocks exist physically (an
"arm-switch" written in software-only is a Rule-2 violation).

🛑 on the sim main-loop wiring row means R3.7.3 (orchestrator class) is
✅ on L1+L2 but the wiring into `Simulator::step` is held for an
independent DAL-A reviewer — see `COVERAGE_R3.md` J-R3.7.4.

---

## What does each layer mean for an R3 algorithm?

(reference: `PENDING_PLAN.md` §2.1)

| Layer | What "covered" means for an R3 algorithm |
|---|---|
| **L1 Math foundations** | The class uses `Eigen` types via `jihad/common/types.hpp`; FP determinism flags inherited from the `jihad_core` target (`-ffp-contract=off`, `-fno-fast-math`, etc.); transcendentals consistent with the C++ ground-truth policy (ULP ≤ 4 across Python parity). |
| **L2 GNC algorithms** | The algorithm class itself is implemented with a unit-test suite (GoogleTest) and a Python parity test (pybind11) and is exposed in `jihad_py.dynamics.*`. |
| **L3 Embedded runtime** | Class compiles under the embedded toolchain target (`embedded/cmake/arm-none-eabi.cmake`), no dynamic allocation in hot path, bounded loops, no recursion. **WCET budget MEASURED on the target** is the bar for ✅. |
| **L4 Board definition** | Pin map / linker script / clock tree exists for at least one target board, board manifest validated by `tools/board_manifest_validator.py`. (`jihad-fc-v1` + `nucleo-h743zi2` are ✅ via R2.1.) |
| **L5 Drivers** | A production-grade driver exists for the sensors / actuators the algorithm depends on (e.g. thermocouple bus for thermal, valve servo for liquid, oxidizer feed for hybrid). NOT mock / stub. R2.5 territory. |
| **L6 Manufacturing** | PCB fabricated, ATP (Acceptance Test Procedure) executed on the unit, traveler database row signed. R2.8 territory. |
| **L7 Certification** | DO-178C software evidence pack + DO-254 hardware evidence pack + MIL-STD-882E hazard log entry. R2.10 territory. |
| **L8 Operations** | RSO trained, NOTAM filed, range coordination signed, insurance policy active. R2.10 territory. |

---

## Roadmap to flight-ready (per algorithm)

### Pyro Driver (R3.6.4) — DAL A — most blocked

```
Required path:
  Phase R2.5  — production driver session (channel arming, continuity
                 check, pulse-width timing).
  Phase R2.8  — manufacturing of arm-switch PCB + pyro relay PCB +
                 shorting-plug fixture; ATP signed off.
  Phase R2.10 — DO-178C DAL-A evidence pack + MIL-STD-882E hazard
                 row + DO-254 hardware DAL-A evidence pack.
  Independent reviewer: required (EE + safety case author, both
                                  outside the GNC team).
  Procedural   : shorting plug installed during all ground ops; arm
                 switch "safed" until T-30 s; range RSO sign-off.
```

### Liquid / Hybrid engines (R3.7.1 + R3.7.2) — DAL B algorithm-only

```
Required path:
  Phase R3.7.4 — Simulator main-loop integration (DAL A, blocked on
                  independent reviewer).
  Phase R3.7.6 — Validation HIL demos (DAL A, blocked on R3.10 HIL
                  bench).
  Phase R2.5  — production driver: throttle valve servo + chamber
                  pressure (Pc) sensor for liquid; oxidizer flow valve
                  + Pc + OF-ratio sensors for hybrid.
  Phase R2.8  — combustion chamber test stand fabrication + static
                  fire test campaign + traveler signed.
  Phase R2.10 — propellant handling permits + range LOX/LH2 / N2O
                  procedures + RSO sign-off.
```

### Thermal / Structural / Seeker / RCS (R3.6.1, .2, .3, .5) — DAL B algorithm-only

```
Required path:
  Phase R3.10 — wind-tunnel TPS validation (thermal),
                 shake-table + bending test (structural),
                 seeker hardware-in-loop bench (seeker),
                 cold-gas thrust-stand calibration (RCS).
  Phase R2.5  — production sensor wiring: thermocouples, strain
                  gauges, pitot probe, 4-axis IR seeker focal plane,
                  cold-gas pressure transducer.
  Phase R2.8  — sensor harness manufacturing + ATP per sensor.
  Phase R2.10 — environmental qualification per MIL-STD-810
                  (vibration, thermal cycling, EMI).
```

### Multi-Stage Orchestrator (R3.7.3) — DAL B algorithm-only

```
Status today: class + tests + parity + binding ✅ on `r3-agent-a-mso`.

Required path:
  Phase R3.7.4 — wire into `Simulator::step` (DAL A, held).
  Phase R2.6  — embed under FreeRTOS or RT_PREEMPT scheduling with
                  WCET budget per stage transition (atomic handoff
                  must complete inside the GNC tick — NO partial-step
                  state allowed).
  Phase R2.10 — separation event traceability — flight log row per
                  ignition + per separation, signed by Ed25519
                  audit-chain key.
```

---

## Bottom-Line Honest Statement

> *"Comprehensive software" ≠ "Comprehensive flight system."*
>
> R3.6 + R3.7 have delivered **algorithm-domain DAL-B coverage** for
> 7 of the 11 R3.6 + R3.7 sessions (5 of 11 are ✅ on L1+L2 with 🟡 on
> L3, plus orchestrator on the same status, plus pyro 🛑, plus
> sim-integration 🛑). Layers L3..L8 are **explicitly out-of-scope**
> for these phases and are gated on the R2 phase chain.
>
> No JIHAD vehicle flies until **all eight layers** are green for at
> least one configuration. R3.6 + R3.7 are a necessary but **not
> sufficient** milestone. The matrix above is the audit trail of why.

---

## Cross-reference

| Topic | Where |
|---|---|
| Per-session Coverage Declaration | `docs/system/COVERAGE_R3.md` |
| 8-layer stack definition | `PENDING_PLAN.md` §2.1 |
| `.windsurfrules` Rule 2 (Hardware-First) | `/home/yoga/FULL/m13/.windsurfrules` |
| Board manifest validator | `tools/board_manifest_validator.py` |
| Closed boards (R2.1) | `docs/system/BOARD_DECISION.md` |
| R3 plan | `PENDING_PLAN.md` §"Phase R3.6", §"Phase R3.7" |
| R2 driver phase | `PENDING_PLAN.md` §R2.5 |
