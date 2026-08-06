# JIHAD — PX4 Leverage Plan (v2 — amended 2026-05-10 evening)

> **Status (v2)**: scope = **vendored fork + adaptation**. Activates when R2.3 opens.
> **Scope (v2)**: JIHAD vendors PX4 `src/drivers/` source files into `embedded/drivers/`, **modifies** each file to integrate with JIHAD's HAL (`embedded/hal/i_*.hpp`), Eigen types, RT zone discipline, and DAL-B test harness. Same license obligations as any BSD-3 fork. Same hardware reference scope as v1 retained.
> **Non-goal**: JIHAD does NOT pull PX4's `uORB`, `NuttX`, `MAVLink`, or `commander` modules. The boundary is at the *driver class* (sensor I/O), not the message bus or runtime.
> **Owner**: GNC-L (proposes); FAB (approves DAL ≥ B adoptions).
>
> 📌 **Strategic context**: this document is the *policy gate* (what،
> when، how-to-take from PX4). The *driver inventory + sprint roadmap*
> that consumes this policy is in **`HARDWARE_MASTER_PLAN.md` §2
> (Strategy Pillar P4) + §5.2 + §6**.

---

## 0. Amendment history

### v0 → v1 (2026-05-10 morning)
v0 (2026-05-08) projected ~23 weeks of saving via "code donation". v1 retracted source-code donation entirely on a sovereignty argument.

### v1 → v2 (2026-05-10 evening) — current
The user clarified: PX4 src/drivers/ files **will be vendored into JIHAD as a base**, then modified to align with JIHAD HAL/types/conventions. This is the standard "fork + adapt" pattern (Auterion does the same with PX4 for commercial DAL work; ROS uses it with many upstream Linux drivers).

v2 corrects v1's over-narrow scope. The legitimate sovereignty concern (DAL-B classification, parity tests, JIHAD ownership of the modified code) is satisfied by the **adaptation step** — not by re-deriving every register-write sequence from a datasheet. Re-derivation would discard ~3 years of community-contributed bench testing on each chip.

### What v2 takes from PX4 (revised)
- **Hardware reference** (v1 scope, retained): pin map, linker memory layout, clock tree, bootloader interface, vector-table layout
- **Driver source files** (NEW in v2): full `src/drivers/imu/`, `barometer/`, `gps/`, `magnetometer/`, `differential_pressure/` trees, vendored verbatim with BSD-3 header preserved, then adapted to JIHAD HAL
- **Tooling** (v0 scope, retained): Flight Review, PlotJuggler, px_uploader.py, .clang-tidy reference

### What v2 still does NOT take (unchanged from earlier versions)
- `src/modules/ekf2/` and other algorithm modules (JIHAD owns EKF15/EKF22 with 943 GTests)
- `uORB` pub/sub bus (JIHAD uses direct calls + algorithm registry)
- `NuttX` RTOS (JIHAD chooses its own RTOS or bare-metal in R2.2)
- `MAVLink` (JIHAD uses FastAPI + WebSocket for ground link)
- `commander`, `navigator`, `mc/fw_*_control` modules (JIHAD owns the autopilot stack)

---

## 1. License posture

PX4 is **BSD-3-Clause**. Legally permissive — copyright notice retention is the only obligation.

| Action | Allowed | Note |
|---|---|---|
| Verbatim copy of files | ✅ | Keep header + add JIHAD copyright + DAL banner |
| Modification + relicense to JIHAD-internal | ✅ | Original BSD header remains |
| Static link in flight binary | ✅ | No GPL contamination |
| Submodule / vendored fork | ✅ | Pin to release tag, never `main` |
| Claim "PX4-certified" | ❌ | PX4 is not DAL-certified. JIHAD certifies its own integration |

**Forbidden**: ArduPilot (GPLv3) — never. cFS (Apache) and F´ (Apache) — allowed but lower priority.

---

## 2. What we leverage (v2 — 3 categories)

### 2.1 Hardware-reference donation (read PX4 as silicon datasheet)

JIHAD authors `embedded/boards/pixhawk-6x/board.yaml`, `pin_map.hpp`, `linker.ld`, and `startup.S` from scratch, but uses PX4's `boards/px4/fmu-v6x/` files as the *authoritative spec* for what pins go where, what memory bank lives at which address, and which IRQ vector handles which peripheral. PX4 files are read as datasheet-equivalents; the JIHAD output is hand-authored.

| Asset (read from PX4 as datasheet) | JIHAD output (authored fresh) | Saving |
|---|---|---|
| `boards/px4/fmu-v6x/default.px4board` | `embedded/boards/pixhawk-6x/board.yaml` | 1 week (sensor-presence inventory) |
| `boards/px4/fmu-v6x/src/board_config.h` | `embedded/boards/pixhawk-6x/pin_map.hpp` (JIHAD-authored) | 1 week (pin assignments) |
| `boards/px4/fmu-v6x/nuttx-config/scripts/script.ld` | `embedded/boards/pixhawk-6x/linker.ld` (JIHAD-authored) | 0.5 week (memory map) |
| `platforms/nuttx/src/px4/stm32/stm32_clock_init.c` | `embedded/boards/pixhawk-6x/clock_init.cpp` (JIHAD-authored) | 0.5 week (HSE → PLL math) |
| `platforms/nuttx/src/px4/stm32/stm32_iwdg.c` (clock-tree numbers only) | `embedded/platform/stm32/iwdg.cpp` (JIHAD-authored) | 0.5 week |

**Total 2.1 saving**: ~3–4 weeks.

### 2.2 Vendored fork + adaptation (sensor + actuator drivers)

JIHAD copies PX4 `src/drivers/<sensor>/` trees into `embedded/drivers/<sensor>/` **verbatim** as the starting point, retains BSD-3 headers, adds JIHAD copyright + DAL classification banner, then **modifies** each file to:

1. Replace `uORB::PublicationMulti<...>` calls with JIHAD `i_imu`/`i_baro`/`i_gps`/`i_mag` HAL writes.
2. Replace PX4 `matrix::Vector3f` with JIHAD `Eigen::Vector3d` (or `gnc::StoredVec3` where alignment matters at pybind boundary).
3. Replace `ScheduledWorkItem` with JIHAD's RT scheduler primitive (R2.6 will choose between FreeRTOS and bare-metal).
4. Replace PX4 parameter-system `Param<>` calls with JIHAD MDB lookups.
5. Replace PX4 `PX4_INFO`/`PX4_ERR` with JIHAD log macros.
6. Drop `module.cpp`/`task_main` orchestration boilerplate (JIHAD's algorithm registry handles lifecycle).

| Driver tree (vendored from PX4) | JIHAD target | Adaptation work | Wall-clock saving vs ground-up rewrite |
|---|---|---|---|
| `src/drivers/imu/invensense/icm42688p/` | `embedded/drivers/imu/icm42688p/` | ~3 days HAL adapter | 2.5 weeks net saving |
| `src/drivers/imu/invensense/icm45686/` | `embedded/drivers/imu/icm45686/` | ~3 days HAL adapter | 2.5 weeks net saving |
| `src/drivers/imu/bosch/bmi088/` | `embedded/drivers/imu/bmi088/` | ~3 days HAL adapter | 2.5 weeks net saving |
| `src/drivers/barometer/bmp388/` | `embedded/drivers/baro/bmp388/` | ~2 days | 1.5 weeks net saving |
| `src/drivers/barometer/invensense/icp201xx/` | `embedded/drivers/baro/icp20100/` | ~2 days | 1.5 weeks net saving |
| `src/drivers/magnetometer/bosch/bmm150/` | `embedded/drivers/mag/bmm150/` | ~2 days | 1.5 weeks net saving |
| `src/drivers/magnetometer/isentek/ist8310/` | `embedded/drivers/mag/ist8310/` | ~2 days | 1.5 weeks net saving |
| `src/drivers/gps/devices/src/ubx.cpp` | `embedded/drivers/gps/ubx/` | ~5 days (parser + RTK frames) | 3 weeks net saving |
| `src/drivers/differential_pressure/auav/` | `embedded/drivers/pitot/auav/` | ~2 days | 1.5 weeks net saving |

**Total 2.2 saving**: ~18–20 weeks net (after subtracting adaptation overhead).

**Sovereignty story for 2.2**: every byte in `embedded/drivers/` is JIHAD-modified from a BSD-3 base. JIHAD signs each file's adaptation commit. DAL-B classification is performed by JIHAD on the *adapted* file, with full GTest + pybind11 parity coverage. The adaptation commit lists the originating PX4 SHA + file path so DAL audits can trace upstream lineage. This is the same legal structure Auterion uses for its DO-178C DAL-C work on PX4 derivatives.

### 2.3 Tooling (fork as standalone — retained from v0)

Tooling lives outside the flight binary and outside the data path. It is safe to reuse.

| Tool | Repo | JIHAD use |
|---|---|---|
| Flight Review | github.com/PX4/flight_review | Fork → wire to JIHAD uLog format |
| PlotJuggler PX4 layouts | plotjuggler.io + PX4 layouts | Adopt verbatim |
| uORB graph generator | `Tools/uorb_graph/create.py` | Inspire pipeline DAG visualizer |
| `px_uploader.py` (bootloader DFU upload) | `Tools/px_uploader.py` | Adopt as-is for `JIHAD_BOARD=pixhawk-6x` flashing |
| Static analysis configs (`.clang-tidy`) | `.clang-tidy`, `Tools/astyle/` | Reference for JIHAD's own configs (do NOT copy into repo root) |

### 2.4 Total saving estimate (v2)

| Category | Saving |
|---|---|
| 2.1 Hardware reference | ~3–4 weeks |
| 2.2 Vendored fork + adaptation | ~18–20 weeks |
| 2.3 Tooling | ~1 week (mostly free) |
| **Total** | **~22–25 weeks** (close to v0's original 23-week projection, but with adaptation overhead absorbed) |

---

## 3. What we explicitly do NOT take

| Asset | Why not |
|---|---|
| ECL/EKF2 (full replacement) | JIHAD owns Phase 8 EKF15/EKF22 (943 C++ tests, 1130 Python). Replacement = regression risk |
| MAVLink | Tactical missile ≠ drone. JIHAD uses FastAPI + WebSocket. Adding MAVLink = unjustified complexity |
| QGroundControl | Qt desktop. JIHAD uses Vue 3 web stack. Different paradigm |
| uORB | Pub-sub bus. JIHAD's algorithm registry + direct calls is simpler and sufficient |
| Multirotor / fixed-wing / VTOL controllers | Different physics. Zero applicability |
| Mixer (drone allocation) | JIHAD has FinAllocator/TVCAllocator architecture |
| Mission planner UI patterns | Drone-centric; tactical missile flight is launch-and-forget |

---

## 4. Adoption pipeline (per asset)

Every PX4-derived asset must pass the **9-station pipeline** + extra audit:

```
Standard JIHAD pipeline:
  SR → C++ → unit test → binding → parity → endpoint → API test → UI → E2E

PX4 leverage extra steps:
  S0. Provenance: cite PX4 commit hash + file path in source header
  S1. License compliance: BSD header retained + JIHAD copyright added
  S2. DAL re-classification: PX4 has no DAL → JIHAD classifies fresh
  S3. Reviewer independence (DAL ≥ B): PX4 origin is NOT a substitute for review
  S4. Parity test against bench HW: ULP ≤ 8 on STM32H7 vs Linux native
```

**Rule**: PX4 origin grants zero exemption from JIHAD QA gates.

---

## 5. Phase mapping (when this plan activates)

| JIHAD phase | PX4 leverage active | Acceptance |
|---|---|---|
| R2.0 (board decision) | ❌ inactive | n/a |
| R2.1 (board manifest) | ❌ inactive | n/a |
| R2.2 (RTOS + clock) | 🟡 reference only | Compare NuttX patterns; FreeRTOS/bare-metal still possible |
| R2.3 (sensor drivers) | ✅ **active — primary leverage window** | 6 drivers ported: IMU×2, mag, baro, GPS, pitot |
| R2.4 (board init + IWDG) | ✅ active | H743 board.h + IWDG config |
| R2.5 (bus drivers SPI/I2C) | ✅ active | HAL wrappers |
| R2.6 (FDIR) | 🟡 study patterns | Re-implement under DAL B |
| R2.7 (HIL bench) | 🟡 study patterns | Sim framework architecture |
| R2.10 (safety case) | 🟡 reference Auterion DAL-C work | Templates only |
| R2.14 (live params) | ✅ active | Parameter system structure |
| R3.x (controllers/guidance) | ❌ inactive | JIHAD owns this |
| R3.1.x (EKF refinements) | 🟡 selective | Wind, mag anomaly, GPS-denied |
| R4.x (manufacturing/cert) | 🟡 reference Auterion artifacts | Tool qualification templates |
| R5.x (test infra) | ❌ inactive | JIHAD R5 is bench-architecture original |

---

## 6. Decision gate (per asset, before merge)

Before any PX4-derived code merges to JIHAD `main`:

```
[ ] Provenance recorded: PX4 git SHA + file path + retrieval date
[ ] BSD-3-Clause header preserved + JIHAD copyright added
[ ] DAL classified by JIHAD (not "inherited" from PX4)
[ ] SR added to docs/system/SRS.yaml
[ ] Independent reviewer assigned if DAL ≥ B
[ ] Unit test in JIHAD style (GoogleTest, not PX4's)
[ ] Bench parity test passes (ULP ≤ 8 on target HW)
[ ] No PX4-specific dependencies leak in (uORB, MAVLink, NuttX-only APIs)
```

If any box fails → asset is rejected, not merged with TODO.

---

## 7. Sync strategy

| Cadence | Action |
|---|---|
| Once (foundation) | Clone PX4 to `external/px4/` pinned to v1.15.0 (or latest stable). Never use `main`. Add to `.gitignore` |
| Quarterly | Scan PX4 release notes for fixes affecting **adopted assets**. Open R2.X.Y session per fix |
| Per-session (driver work) | Grep `external/px4/` for the specific sensor/subsystem before writing code |
| Per-fork (Flight Review) | Annual sync from upstream into JIHAD fork |

**Forbidden**: floating dependency on PX4 `main`. Every adoption pins a specific commit SHA.

---

## 8. Long-horizon (post-R4 launch)

After JIHAD flies, PX4 transitions from **donor** to **upstream sentinel**:

| Year | Activity |
|---|---|
| Year 1 post-launch | Fork Flight Review; wire to JIHAD uLog. Import wind estimator + mag anomaly |
| Year 2 | ADS-B if civilian airspace integration. RTK base station for precision targeting |
| Year 3+ | Quarterly issue tracker scan. Selective driver patches. Compliance template updates from Auterion |

---

## 9. Forbidden anti-patterns

| Anti-pattern | Risk | Correction |
|---|---|---|
| "PX4 already tested it" → skip JIHAD QA | Untested integration on JIHAD board | All 9 pipeline stations + extra audit |
| Floating `main` dep | Surprise breakage | Pin SHA |
| Vendoring PX4 wholesale | License/audit nightmare | Cherry-pick only |
| GPL leak (e.g., from ArduPilot) | License contamination | Hard CI ban on ArduPilot derivatives |
| Claim DAL via PX4 inheritance | Cert audit fails | DAL classified fresh per JIHAD's own rationale |

---

## 10. Activation trigger

This plan **does nothing** until R2.3 opens (first sensor driver session). At that point:

1. Foundation: `git clone --depth 1 --branch v1.15.0 https://github.com/PX4/PX4-Autopilot external/px4`
2. First adoption: ICM-42688-P driver port (J-R2.3.1) under DAL B
3. First decision-gate run-through (§6) — sets the precedent for all subsequent ports

Until then this is forward-looking documentation only. No PX4 code enters JIHAD before R2.3.

---

## 11. References

- PX4 source: github.com/PX4/PX4-Autopilot (BSD-3-Clause)
- License: opensource.org/licenses/BSD-3-Clause
- Auterion DAL-C work: auterion.com/safety-and-certification
- JIHAD pipeline: `PENDING_PLAN.md` §2.1 (9 stations)
- DAL classification: `PENDING_PLAN.md` §2.3
- Hardware path: `docs/system/HARDWARE_MATRIX.md`, `docs/system/BOARD_DECISION.md`
