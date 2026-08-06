# JIHAD — Board Decision (v3 — amended 2026-05-17)

> **Status**: v3 (2026-05-17). Supersedes v2 (2026-05-10) and v0 (2026-05-08).
> **DAL**: B (binds the flight path; reversible only through board-change request per `FLIGHT_AUTHORITY.md` §3).
> **Inputs**: v2 inputs unchanged, PLUS the empirical observation that the **MicoAir H743** board is *also* in active use alongside Pixhawk 6X on the bench fleet, with its own STM32H743VIT6 + BMI270 IMU + DPS310 baro hardware stack.
> **Closes (v3 delta)**: dual-board policy — admits MicoAir H743 as a *co-equal* DAL-B secondary flight target without altering the Pixhawk 6X primary decision.

> 📌 **v3 delta summary** (full rationale in §1a + §3.5 below):
> - **Primary unchanged**: Pixhawk 6X stays the primary flight target.
> - **Secondary added**: MicoAir H743 is a sanctioned secondary target, NOT a downgrade, NOT a fallback — it is a parallel build with its own sensor mix.
> - **DAL parity**: both boards carry DAL-B classification, must pass `tools/board_manifest_validator.py`, and must compile under `-DJIHAD_BOARD=<id>` (see SR-BRD-015 + SR-BRD-016).
> - **GNC layer untouched**: zero changes to `core_cpp/` algorithms — abstraction is at the HAL boundary.
>
> 📌 **Multi-board roadmap**: this document records *the single binding
> decision* (Pixhawk 6X primary، jihad-fc-v1 deferred). The wider question
> *"which other boards will JIHAD eventually support?"* lives in
> **`HARDWARE_MASTER_PLAN.md` §5.1** (M130 fleet، Pixhawk family، Holybro،
> CUAV، ARK، SITL — 15 boards across 6 vendors).

---

## 0. Why this amendment exists (audit trail)

v0 (2026-05-08) selected `jihad-fc-v1` (custom PCB) as the v1 flight target and rejected Candidate B (Pixhawk 6X) on Sovereignty-Charter principle #7 ("Sovereign IP & Tooling").

v0 was authored without reviewing the **deployed M130 rocket** which already flies the M130 GNC stack on a Pixhawk 6X board with PX4 stock firmware. That fact makes the v0 trade-study premise factually incorrect:
- The Sovereignty-Charter principle is preserved at the **firmware** layer (JIHAD owns the algorithms, mission file, audit chain), not the **silicon** layer (vendor-shipped MCU+sensor+PCB).
- A custom PCB introduces 8–12 weeks of fabrication lead time and DAL-C manufacturing certification work that the program cannot fund or staff today (see `FLIGHT_AUTHORITY.md` §9 — 4 of 5 authority roles still TBD, no EE consultant contracted).
- The deployed M130 has flight-proven the Pixhawk 6X for this airframe class. Re-validating the same MCU on a custom PCB doubles the work for zero functional gain.

v2 corrects the record: the primary flight target is the same board the rocket already uses.

---

## 1. Decision (v2)

> **JIHAD adopts Pixhawk 6X (FMUv6X) as the primary flight target.**

| Tier | Board | Role | Status |
|---|---|---|---|
| **Primary** | Holybro Pixhawk 6X (FMUv6X) | All flight sessions (R2.3 drivers → R2.10 free flight). Vendor-manufactured, flight-proven on M130. | ✅ active |
| **Deferred** | `jihad-fc-v1` (custom PCB) | Sovereignty-tier alternative if/when an EE consultant + PCB-fab budget materialise. **Not in critical path**. | ⏸ deferred (manifest retained at `embedded/boards/jihad-fc-v1/` for archival) |
| **Removed** | NUCLEO-H743ZI2 (dev board) | Was v0 bring-up bridge to a custom PCB. Pixhawk 6X *is* the production board, so a separate dev bring-up board adds no value. | ❌ removed |

The active board manifest is `embedded/boards/pixhawk-6x/board.yaml`, transcribed from PX4 `boards/px4/fmu-v6x/` (vendored under M130).

---

## 1a. Dual-board addition (v3, 2026-05-17)

> **Adds**: MicoAir H743 as SECONDARY flight target, co-equal under DAL B.

| Tier | Board | Role | Status |
|---|---|---|---|
| **Primary** | Holybro Pixhawk 6X (FMUv6X) | Reference flight target. Authoritative for the M130 airframe and all DAL-A pyro chain wiring (`HARDWARE_MASTER_PLAN.md` §3). | ✅ active |
| **Secondary** | **MicoAir H743** | Parallel flight target on the bench fleet. STM32H743VIT6, BMI270 + BMI088 IMU, DPS310 baro, IST8310 mag. No PX4IO coprocessor — software watchdog replaces the IO failsafe path. | ✅ active (v3) |
| **Deferred** | `jihad-fc-v1` (custom PCB) | Unchanged from v2. | ⏸ deferred |
| **Removed** | NUCLEO-H743ZI2 (dev board) | Unchanged from v2. | ❌ removed |

### Why MicoAir H743 is in v3 (not v2)

v2 was authored when only Pixhawk 6X was on the bench. The MicoAir H743 board has since been adopted in parallel by the integration team — it is *not* a fallback for Pixhawk 6X (the two are co-equal), it is a second build branch with a different sensor mix that we want to validate in parallel so that:

1. **Sensor-mix coverage**: the BMI270 + DPS310 pair exercises codepaths that the Pixhawk 6X mix (ICM-45686 / ICM-42688P + BMP388 / ICP-201xx) never touches. This widens the DAL-B "independence of failure modes" evidence — failure of one chip family (Bosch IMU, Infineon baro) no longer takes both boards down.
2. **Single-MCU stress test**: MicoAir H743 has no PX4IO coprocessor (Pixhawk 6X does). The flight stack must therefore survive on a single MCU with a software watchdog, which is exactly the configuration any future M-class airframe with reduced SWaP will fly on. Validating it now exposes hidden coupling between the GNC pipeline and the IO failsafe before that coupling becomes a flight-day surprise.
3. **Vendor diversity** = supply-chain resilience: a second board source breaks the single-vendor (Holybro) dependency that v2 implicitly accepted. v2's §3.3 budget table assumed "vendor-engineered" Pixhawk 6X — v3 preserves that for the primary tier and adds a second vendor channel for the secondary tier without changing the primary budget line.

### What this changes / does NOT change

| Area | v2 (Pixhawk-only) | v3 (dual-board) | Delta |
|---|---|---|---|
| Primary flight target | Pixhawk 6X | Pixhawk 6X | unchanged |
| Secondary flight target | — | MicoAir H743 | **new** |
| DAL classification | B (both boards) | B (both boards) | unchanged |
| GNC algorithms | shared, board-agnostic | shared, board-agnostic | **unchanged — abstraction at HAL boundary** |
| `core_cpp/` files modified | — | — | **0** (zero — the abstraction works) |
| `embedded/hal/` interfaces | IIMU, IBaro, ISpi, II2c, … | same | unchanged |
| `embedded/drivers/` count | 3 IMU + 2 baro + 2 mag + … | 4 IMU + 3 baro + 2 mag + … | **+BMI270 +DPS310** |
| `embedded/boards/` count | 1 active (pixhawk-6x) | 2 active (+micoair-h743) | **+micoair-h743** |
| `tools/board_manifest_validator.py` enum | `dual_imu` absent | `dual_imu` admitted | **+dual_imu capability** |
| Bootloader policy | PX4 bootloader, signed, app at 0x08020000 | identical (same 128 KB bootloader region) | unchanged |
| Pyro chain | Pixhawk AUX + COTS arm switch + COTS igniter | same on Pixhawk 6X; deferred design decision for MicoAir H743 (likely shared shield via UAVCAN) | **partial — see §3.5 commitment 7** |

### What the dual-board policy is NOT

- **Not a load balancer**: the two boards do not vote at runtime. Each flight uses *one* board, chosen at build time via `-DJIHAD_BOARD=<id>`. The benefit is verification breadth (the same GNC binary must boot, init, and pass FDIR on both boards), not in-flight redundancy.
- **Not a downgrade path**: MicoAir H743 is not a "cheaper Pixhawk". It is a sanctioned co-equal target with its own DAL-B sign-off (SR-BRD-015).
- **Not a license to fragment drivers**: every driver that has historical Pixhawk-only callers (e.g. `bmi088_driver.cpp`) MUST continue to work unmodified on the Pixhawk 6X build. New drivers (BMI270, DPS310) MUST work on both boards if their bus class is supported.

---

## 2. Reasoning (v2)

1. **Empirical priority**: the deployed M130 rocket flies on Pixhawk 6X today. Any plan that ignores this is design-by-document, not design-by-evidence.
2. **PX4 leverage = vendored fork + adaptation** (per `PX4_LEVERAGE.md` v2). JIHAD reads `boards/px4/fmu-v6x/` as a silicon datasheet for board structure (pin map, linker, clock tree, vector table — re-encoded into JIHAD format), and **vendors `src/drivers/<sensor>/` source files into `embedded/drivers/`** as a starting point, then modifies each file to integrate with JIHAD HAL, types, RT scheduler, and DAL-B test harness. This is the same legal pattern Auterion uses for its DO-178C DAL-C derivative work on PX4. Total leverage: ~22–25 weeks saving on the R2 hardware path. Sovereignty story: every byte under `embedded/drivers/` is JIHAD-modified from a BSD-3 base, with adaptation commits signed and traceable to upstream PX4 SHAs.
3. **Sovereignty boundary**: JIHAD owns — the algorithm catalog (R3, 1162 GTests), the audit chain (Ed25519, append-only), the mission file format, the GNC pipeline, the EKF15/EKF22 navigators, and the *adapted* driver layer (PX4 origin documented per file). Out-of-scope vendoring: `uORB`, `NuttX`, `MAVLink`, `commander`, `navigator`, and PX4's controllers/estimators (those are JIHAD's domain).
4. **Candidate C remains ruled out legally** — ArduPilot's GPLv3 license contaminates any closed-source DAL cert path. (Unchanged from v0.)
5. **Custom PCB is a future option, not a critical-path dependency**. The `jihad-fc-v1` manifest is kept at `embedded/boards/jihad-fc-v1/board.yaml` so a future revision can re-open the discussion without re-deriving the schematic. R2.5 is pyro-only via Pixhawk AUX pin, a COTS arm switch, and a COTS igniter module.

Full v2 scoring rationale lives in `BOARD_TRADE_STUDY.md` v2 (to be updated in a follow-on session — see §5 Open Issues).

---

## 3. Commitments (v2)

### 3.1 For Pixhawk 6X (Primary)

| Commitment | Owner | Target session |
|---|---|---|
| Procure 2× Holybro Pixhawk 6X boards (one for bench, one spare) | HW-L | Before J-R2.3.1 |
| Procure external GPS module (Holybro M9N or M10) compatible with Pixhawk 6X UART | HW-L | Before J-R2.3.3 |
| Procure compatible USB-C / SWD debug probe (e.g., STLINK-V3) for direct STM32H753 access | HW-L | Before J-R2.3.1 |
| Author `embedded/boards/pixhawk-6x/board.yaml` transcribed from PX4 `boards/px4/fmu-v6x/` | GNC-L | ✅ closed 2026-05-10 |
| Configure `JIHAD_BOARD=pixhawk-6x` as a legal build target in `embedded/CMakeLists.txt` | GNC-L | J-R2.1.3 (re-run) |
| First boot on Pixhawk 6X with stock PX4 bootloader + JIHAD `Reset_Handler` overlay | HW-L + GNC-L | J-R2.2.x |
| All pyro work targets Pixhawk AUX pin + COTS arm switch + COTS igniter module (DAL-A inherited from vendor cert). | HW-L | R2.5 |

### 3.2 For `jihad-fc-v1` (Deferred)

The custom PCB plan is **paused, not cancelled**. Re-opening requires:

| Trigger | Required artefact |
|---|---|
| EE consultant contracted | Updated `BOARD_DECISION.md` v3 + signed Trade Study addendum |
| PCB-fab budget allocated (~$12–17K) | Flight Authority Board majority sign-off |
| Pixhawk 6X primary path *unable* to satisfy a DAL-A requirement that a sovereign PCB would | Documented gap analysis in `HARDWARE_MATRIX.md` |

Until those triggers fire, `jihad-fc-v1` files (`embedded/boards/jihad-fc-v1/board.yaml`, `pin_map.hpp`, `linker.ld`, `startup.S`, `clock_init.cpp`, `board_init.cpp`) remain in the tree as **archival reference only** and are not built by `JIHAD_BOARD=pixhawk-6x`.

### 3.3 Budget commitment (v2 — substantially reduced)

| Item | v0 (custom PCB) | v2 (Pixhawk 6X) | Delta |
|---|---|---|---|
| Flight computer (per unit) | $5,000 (Tier-1 fleet, 5 units) | ~$600 retail × 2 = $1,200 | **−$3,800** |
| External EE consultant | $5,000–10,000 | $0 (vendor-engineered) | **−$5,000–10,000** |
| Dev bench | $1,700 (NUCLEO + breakouts) | ~$400 (STLINK + USB-C cabling) | **−$1,300** |
| PCB fabrication / assembly | $0 (vendor) | $0 (vendor) | $0 |
| **Total for board path** | **~$12,000–17,000** | **~$1,600** | **−$10,400 to −$15,400** |
| Pyro shield (R2.5, future) | included above | ~$2,000 (small custom PCB) | new line |
| **v2 grand total (incl. shields)** | — | **~$5,600** | still −$6,400 to −$11,400 vs v0 |

### 3.4 Schedule commitment (v2)

- **Day 0 (2026-05-10)**: Pixhawk 6X manifest transcribed, BOARD_DECISION v2 signed. ✅
- **Week 1–2**: Procurement (2 boards + STLINK + GPS module) + first JIHAD `Reset_Handler` boots on stock bootloader.
- **Week 3–8**: R2.3 sensor drivers ported from PX4 `src/drivers/imu/`, `barometer/`, `gps/`, `magnetometer/`. ICM-42688P + ICM-45686 + BMI088 triple under JIHAD DAL-B classification.
- **Week 9–12**: R2.4 actuators (PWM/DShot via FMU outputs, optional CANopen via FDCAN1).
- **Week 13–20**: R2.5 pre-launch pyro-chain integration (Pixhawk AUX + COTS arm switch + COTS igniter module).
- **Week 21–28**: R2.6 closed-loop GNC on Pixhawk 6X (replacing PX4 control modules per `M130_MIGRATION_PLAN_NO_PX4.md` plan).
- **Week 29–36**: R2.9 ground test campaign.
- **Week 37–44**: R2.10 free flight + DO-178C DAL-B audit package.

This timeline is **~16 weeks shorter** than v0 because PCB fab + manufacturing-QC phases (R2.8) collapse to vendor responsibility.

### 3.5 For MicoAir H743 (Secondary — added v3, 2026-05-17)

| # | Commitment | Owner | Status / target session |
|---|---|---|---|
| 1 | Author `embedded/boards/micoair-h743/board.yaml` mirroring `pixhawk-6x/board.yaml` structure (MCU, clock tree, memory map, sensors, actuators, power, storage, capabilities, supply chain). | GNC-L | ✅ closed 2026-05-17 |
| 2 | Add `dual_imu` to the capabilities enum in `embedded/boards/_schema/board_v1.yaml` and admit it in `tools/board_manifest_validator.py`. | GNC-L | ✅ closed 2026-05-17 |
| 3 | Provide `clock_init.cpp` for HSE 8 MHz → SYSCLK 480 MHz (PLL M=1 N=120 P=2 Q=4 R=8). | GNC-L | ✅ closed 2026-05-17 |
| 4 | Provide `linker.ld` with 2 MB FLASH / 288 KB AXI SRAM (vs. 512 KB on Pixhawk 6X) and PX4-bootloader-compatible app origin at 0x08020000. | GNC-L | ✅ closed 2026-05-17 |
| 5 | Provide `startup.S` for Cortex-M7F reset path with the same `.data`/`.bss`/`__libc_init_array`/`board_init`/`main` sequence as Pixhawk 6X (SR-BRD-007). | GNC-L | ✅ closed 2026-05-17 |
| 6 | Provide `board_init.cpp` for peripheral bring-up without PX4IO coprocessor — software watchdog substitutes for the IO failsafe path. | GNC-L | ✅ closed 2026-05-17 |
| 7 | Vendor BMI270 IMU driver from PX4 fork (`embedded/drivers/imu/bmi270/`) adapted to JIHAD HAL with 32-case host gtest fixture. | GNC-L | ✅ closed 2026-05-17 |
| 8 | Vendor DPS310 baro driver from PX4 fork (`embedded/drivers/baro/dps310/`) adapted to JIHAD HAL with 29-case host gtest fixture. | GNC-L | ✅ closed 2026-05-17 |
| 9 | Verify `cmake -DJIHAD_BOARD=micoair-h743 -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake` produces a clean ARM build of `jihad_board_micoair_h743 + jihad_drv_bmi270 + jihad_drv_dps310` and that `startup.S + linker.ld` link a minimal ELF. | GNC-L | ✅ closed 2026-05-17 |
| 10 | Pyro chain design decision for MicoAir H743 (shared shield via UAVCAN vs. dedicated AUX wiring). | HW-L | open — target J-R2.5.x |
| 11 | First firmware boot on physical MicoAir H743 hardware with the PX4 bootloader. | HW-L + GNC-L | open — target J-R2.2.x (after Pixhawk 6X bring-up) |
| 12 | Software watchdog (no IO coprocessor) — verify recovery within SR-DRV-015 budget (200 ms) on MicoAir H743 hardware. | GNC-L | open — target J-R2.2.x |
| 13 | Parity test: same GNC binary, same mission file, two boards — verify telemetry parity to within ULP budget across one 30 s burn. | GNC-L + Q-L | open — target J-R2.6.x |

### 3.6 Budget delta (v3 — adds secondary board, primary line unchanged)

| Item | v2 (Pixhawk only) | v3 delta | Total |
|---|---|---|---|
| Primary board (Pixhawk 6X × 2) | $1,200 | $0 | $1,200 |
| Secondary board (MicoAir H743 × 2) | — | $400 retail × 2 = $800 | $800 |
| STLINK / debug probe | $400 (already counted) | $0 (reused) | $400 |
| External GPS module | already counted under v2 | $0 (UART-compatible with both boards) | unchanged |
| **v3 grand total for both-board path** | $1,600 (v2 baseline) | **+$800** | **~$2,400** |

Still well below the v0 custom-PCB grand total of $12,000–$17,000.

---

## 4. Amendments & Change Control

Per `FLIGHT_AUTHORITY.md` §3, changing the board (MCU, major pinout, power tree) requires:

1. HW-L + Q-L joint signature.
2. New revision of `BOARD_DECISION.md` (this file, `v1`, `v2`, …).
3. A documented migration plan for all in-flight DAL-A evidence.
4. Re-validation of `SUPPLY_CHAIN.md` 2nd-source claims for the new parts.

Cosmetic changes (e.g. LED position) are not a board change and do not trigger this process.

---

## 5. Open Issues (v2 — reduced from 8 to 5)

The board-decision change retires 3 v0 issues outright and rescopes the rest.

| # | Issue | Owner | Blocker for | Δ vs v0 |
|---|---|---|---|---|
| 1 | ~~External EE consultant not contracted~~ | — | ~~`jihad-fc-v1` fab~~ | **closed** — Pixhawk 6X is vendor-engineered |
| 2 | ~~`SUPPLY_CHAIN.md` v0 — 2nd-source verification pending for custom BOM~~ | — | ~~`jihad-fc-v1` BOM freeze~~ | **closed** — supply chain = Holybro + 2nd-source distributors |
| 3 | Backup RSO not contracted | TD | R2.9.5 tethered | unchanged |
| 4 | Primary + secondary flight range not identified | TD | R2.9.5 tethered, R2.10 free flight | unchanged |
| 5 | HSM key custody procedure (YubiHSM 2 or equivalent) | Q-L | R2.10 flight cert | unchanged |
| 6 | Independent reviewer pool for DAL-A code is empty | Q-L | R2.5 pre-launch pyro merge | COTS-mediated pyro still requires independent review |
| 7 | Pyro licensing + explosives handling (local jurisdiction) | HW-L | R2.5 static fire | unchanged |
| 8 | Insurance / liability carrier identified | TD | R2.9.1 static fire | unchanged |

The 3 retired issues represent ~$10K–15K of contracted work avoided and ~16 weeks of schedule reclaimed.

---

## 6. Signatures (v2)

> v2 is drafted by the GNC-L (author of this file) on 2026-05-10. Signatures remain **pending** because the Authority Board (`FLIGHT_AUTHORITY.md` §2) is not yet staffed beyond GNC-L. v2 is **informational** until at least HW-L + Q-L sign on. R2.3 (driver port from PX4) may open on the basis of v2 because it is DAL B and the GNC-L is competent for that classification.

| Role | Name | Key fingerprint | UTC | Ed25519 signature |
|---|---|---|---|---|
| GNC-L | *TBD — this file's author* | — | 2026-05-10 | — (informational) |
| HW-L | *TBD* | — | — | — |
| Q-L | *TBD* | — | — | — |

**Activation rule**: R2.5 pre-launch pyro work and beyond cannot open until all three signatures are real and until first JIHAD firmware boot on Pixhawk 6X is verified (`HARDWARE_MATRIX.md` row "Pixhawk 6X bring-up" must move from ❌ to ✅).

---

## 7. References

- `BOARD_TRADE_STUDY.md` — scoring and rationale.
- `FLIGHT_AUTHORITY.md` — decision authority rules.
- `PENDING_PLAN.md` §7 — `jihad-fc-v1` BOM.
- `PROGRESS.md` §R3 / §R4 — Tier-1 / Tier-2 BOMs.
- `SUPPLY_CHAIN.md` (J-R2.0.6) — 2nd-source documentation.
- `.windsurfrules` (updated J-R2.0.4) — Hardware-First rule that this decision activates.
