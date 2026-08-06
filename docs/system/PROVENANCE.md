# JIHAD — PX4 Provenance Ledger

> **Purpose**: Tracks every JIHAD source artefact that was authored using
> a PX4 file as a **silicon datasheet** (read-only reference) or
> **vendored fork base** (verbatim copy + adaptation).
>
> **Authority**: This file is required by `docs/system/PX4_LEVERAGE.md`
> v2 §6 (decision gate per asset). Every commit that introduces or
> modifies a PX4-derived JIHAD artefact MUST add a row here.
>
> **License posture**: PX4 is BSD-3-Clause. Layer 2.1 (hardware
> reference) does NOT carry the BSD-3 header into JIHAD because no
> source code is copied. Layer 2.2 (vendored fork) DOES preserve the
> BSD-3 header alongside the JIHAD copyright + DAL banner.
>
> 📌 **Cross-reference**: this ledger is the *per-driver tactical record*
> (every vendoring event → row). The strategic *driver inventory* (which
> drivers JIHAD plans to vendor across all 9 domains — IMU، GPS، baro،
> mag، power، actuator، pyro، watchdog) is in
> **`HARDWARE_MASTER_PLAN.md` §5.2**.
>
> **Updated**: 2026-05-10 (R2.2 board files for Pixhawk 6X).

---

## 1. Layer Definitions

Per `PX4_LEVERAGE.md` v2:

| Layer | What is taken | License obligation |
|---|---|---|
| **2.1 Hardware reference** | Pin numbers, memory addresses, clock dividers, peripheral configs — read as silicon datasheet | None (facts about silicon, not code) |
| **2.2 Vendored fork** | Driver source files copied verbatim, then adapted | BSD-3 header preserved + JIHAD copyright + DAL banner |
| **2.3 Tooling** | px_uploader.py, Flight Review forks (run-time only) | BSD-3 in fork repos |

**Forbidden categories** (must NOT appear here):
- DAL-A code paths (pyro and arming) — JIHAD clean-room only
- `uORB`, `NuttX`, `MAVLink`, `commander`, `navigator`
- Any module under `src/modules/<algorithm>/` (those are JIHAD's domain)

---

## 2. PX4 Upstream Pin

| Field | Value |
|---|---|
| Repository | github.com/PX4/PX4-Autopilot |
| Local path | `/home/yoga/PX4-Autopilot/` |
| Pin (current) | working tree as of 2026-05-10 (next entry must record the actual SHA via `git rev-parse HEAD` in that tree before the merge) |
| License | BSD-3-Clause |
| Pin policy | Per-asset SHA recorded in the rows below; `main` branch is forbidden |

---

## 3. Layer 2.1 — Hardware Reference Donation (read-only)

The JIHAD output is hand-authored. The PX4 file was consulted for facts
about the silicon (pin numbers, memory addresses, clock dividers).

| Date | JIHAD artefact | PX4 reference (file) | Information consulted | DAL | Reviewer |
|---|---|---|---|---|---|
| 2026-05-10 | `embedded/boards/pixhawk-6x/board.yaml` (clock_tree section) | `boards/px4/fmu-v6x/nuttx-config/include/board.h` (`STM32_PLLCFG_PLL1{M,N,P,Q,R}`) | PLL1 dividers (M=1, N=60, P=2, Q=4, R=8) | B | self-review pending HW-L |
| 2026-05-10 | `embedded/boards/pixhawk-6x/pin_map.hpp` | `boards/px4/fmu-v6x/src/board_config.h` + `src/spi.cpp` (V6X_0 rev) | LED pins (PE3/4/5), SPI bus CS/DRDY assignments, power-rail GPIOs, PX4IO USART6 | B | self-review pending HW-L |
| 2026-05-10 | `embedded/boards/pixhawk-6x/linker.ld` | `boards/px4/fmu-v6x/nuttx-config/scripts/script.ld` | FLASH origin (0x08020000), AXI_SRAM, DTCM, BKPRAM addresses + lengths | B | self-review pending HW-L |
| 2026-05-10 | `embedded/boards/pixhawk-6x/clock_init.cpp` (header comments) | `boards/px4/fmu-v6x/nuttx-config/include/board.h` (PLL section) | Same PLL math as board.yaml — annotated for runtime calc | B | self-review pending HW-L |
| 2026-05-10 | `embedded/boards/pixhawk-6x/startup.S` | `boards/px4/fmu-v6x/nuttx-config/scripts/script.ld` (`.text` layout, `_bootdelay_signature` placement) | Section ordering, vector table at start of `.text`, 32-byte alignment per STM32H7 flash write granularity | B | self-review pending HW-L |

| 2026-05-11 | `embedded/platform/stm32/iwdg.{hpp,cpp}` | `src/drivers/drv_watchdog.h` + `platforms/nuttx/src/px4/stm/stm32f7/watchdog/iwdg.c` + `platforms/nuttx/NuttX/nuttx/arch/arm/src/stm32h7/{stm32_iwdg.c,hardware/stm32_wdg.h}` | IWDG_KR key values (0x5555 unlock, 0xAAAA refresh, 0xCCCC start), RM0433 §44.4 register offsets (KR/PR/RLR/SR), 7-step prescaler enum, 12-bit RLR max, 32 kHz nominal LSI. **Algorithm** (ceil-div + smallest-prescaler-first) is JIHAD-authored. **Public surface** mirrors `drv_watchdog.h` (init / pet / init_ex) but is C++17 with injectable RegWriter so host GTest verifies the LOGIC without real MMIO. **17/17 GTests PASS** on host. | A | TBD (pending DAL-A reviewer staffing) |
| 2026-05-11 | `embedded/platform/stm32/mpu.{hpp,cpp}` | `platforms/nuttx/NuttX/nuttx/arch/arm/src/armv7-m/{mpu.h,arm_mpu.c}` | ARMv7-M MPU register addresses (TYPE=0xE000ED90, CTRL=0xE000ED94, RNR=0xE000ED98, RBAR=0xE000ED9C, RASR=0xE000EDA0), RBAR/RASR bit-field layouts (region/valid/addr_mask + enable/size/SRD/AP/XN/TEX/B/C/S), `mpu_log2regionceil` algorithm. **Implementation** hand-authored Apache-2.0 with 4-region standard layout helper (`make_default_layout`) + RBAR↔RASR encode/decode round-trip (no NuttX source copied; pattern only). **15/15 GTests PASS** on host. | A | TBD |
| 2026-05-11 | `embedded/platform/stm32/fault_dump.{hpp,cpp}` | `platforms/nuttx/NuttX/nuttx/arch/arm/src/armv7-m/{arm_hardfault.c,nvic.h}` + `src/lib/systemlib/hardfault_log.h` + `src/systemcmds/hardfault_log/hardfault_log.c` (checklist only) | Cortex-M fault-status register addresses (HFSR=0xE000ED2C, CFSR=0xE000ED28, MMFAR=0xE000ED34, BFAR=0xE000ED38), HFSR.FORCED/DEBUGEVT escalation hierarchy, CFSR sub-field decomposition (MMFSR/BFSR/UFSR), Cortex-M auto-stacked frame shape (R0/R1/R2/R3/R12/LR/PC/xPSR). **`fault_regs_s` / `info_s` shape** from `hardfault_log.h` informed JIHAD's `CrashDump` (slimmer 88-byte single-record fixed layout rather than PX4's 4-kB multi-file BBSRAM). CRC-32/ISO-HDLC follows the same portable byte-wise discipline used by the retained wire codecs. **17/17 GTests PASS** on host. | A | TBD |
| 2026-05-12 | `embedded/platform/stm32/fdcan_logic.{hpp,cpp}` | `platforms/nuttx/NuttX/nuttx/arch/arm/src/stm32h7/hardware/stm32_fdcan.h` + `arch/arm/src/stm32h7/stm32_fdcan_sock.c` | RM0433 §56.4 register offsets (DBTP=0x000C, CCCR=0x0018, NBTP=0x001C, GFC=0x0080, SIDFC=0x0084, RXF0C=0x00A0, TXBC=0x00C0, ...), NBTP bit-field layout (TSEG2 [6:0], NTSEG1 [15:8], NBRP [24:16], NSJW [31:25] — all `actual−1`), Standard-ID filter element word S0_x (SFID2 [10:0], SFID1 [26:16], SFEC [29:27], SFT [31:30]), TX/RX header word T0/T1 + R0/R1 layouts (XTD/RTR/ESI/DLC/BRS/FDF positions), Message RAM total budget (10 kiB shared between FDCAN1+FDCAN2). **The bit-timing math** is from the public CAN-in-Automation reference (Koppe 2003, "Automatic Baudrate Detection in CANopen Networks") — PX4's `fdcan_bittiming()` itself ports that paper. JIHAD's `compute_bit_timing()` is JIHAD-authored: ceiling-div round-nearest with explicit 87.5 % sample-point target + dynamic granularity scaling. The MMIO driver class is **not** in this commit; LOGIC layer only. **45/45 GTests PASS** on host (4 production board × 4 bitrate combos + edge cases + filter/header round-trips). | B | TBD |
| 2026-05-16 | `core_cpp/include/jihad/bridge/watchdog.hpp` + `core_cpp/src/bridge/watchdog.cpp` (J-R4.8.3) | `src/lib/mixer_module/mixer_module.cpp` lines 491-506 (read-only pattern reference; `mixer_module/` is in §6 forbidden categories — **no code copied**) | Conceptual: PX4 mixer's 3-tier output override policy (armed → outputs ; lockdown → disarmed_value ; termination → failsafe_value). JIHAD adopts a 2-tier variant (Forward / Override) appropriate for a sim-to-actuator bridge: command-link timeout → neutral-hold. Implementation is hand-authored: state machine `Fresh ↔ Tripped` driven by `(fresh_command_arrived, now_us) → Action`, lazy-init on first observe (`last_command_us = 0` sentinel), rising-edge trip counter, configurable per-channel `neutral_fin_rad[4]` (mirrors PX4's per-channel `_disarmed_value[i]` concept). No PX4 source files were read with intent to copy bytes; the `limitAndUpdateOutputs` snippet was inspected to validate that the "overwrite outputs in case of lockdown with disarmed values" pattern is the standard idiom. **15/15 GTests PASS** on host (`test_watchdog.cpp` — state machine + determinism + recovery edge cases). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/runtime/flight_systems_init.{hpp,cpp}` + `embedded/runtime/tests/test_flight_systems_init.cpp` (J-R2.6.5/6/7 boot-path integration) | `src/modules/commander/PreflightCheck/PreflightCheck.cpp` + `src/modules/commander/HealthAndArmingChecks/Common.{hpp,cpp}` (phase-ordered fail-fast arming gate) + `src/modules/dataman/dataman.{h,cpp}` (typed-item persistent store with alternating buffer pairs) — read-only pattern references; **no code copied** | Conceptual: PX4's phase-ordered arming gate (sensors → mag → gyro → accel → baro → GPS → battery → RC, with fail-fast on the first red light and a single `health_component_t` bitfield carrying the aggregate). JIHAD adopts the SAME pattern at a coarser granularity already exposed by `BitRunner` (Sensors → Actuators → Clock → Heap, SR-RT-BIT-001). The new `flight_systems_init()` orchestrator (~140 LOC) is hand-authored: it composes the previously-orphan `bit.cpp` + `mission_loader.cpp` primitives into a single board-side gate; defines `SystemsBootStatus` enum (OK / BitFailed / BitNullProvider / MissionLoadFailed / InvalidArguments) carrying first-failure reason in a fixed 128-byte ASCII buffer; enforces the safety invariant that a failed BIT short-circuits BEFORE any filesystem I/O (per SR-BOOT-E2E-001). The mission-storage half draws on PX4 `dataman`'s typed-slot key→size mapping only conceptually — JIHAD's `Mission` struct is plain text via `mission_loader.cpp` (parse + validate atomic, SR-RT-MISSION-001), already simpler than PX4's binary slot store and adequate for tactical-rocket waypoint counts (≤ Mission::kMaxWaypoints). No PX4 source files were read with intent to copy bytes; PreflightCheck.cpp was inspected only to confirm the phase-ordering idiom + the structure of `failure_reason` aggregation. **13/13 GTests PASS** on host (`test_flight_systems_init.cpp` — null-input fast path, BIT-only, mission-only, BIT failure short-circuits, IoError, OutOfRange validation, BIT timeout, defensive null-output, re-entrant reset, target round-trip, sensor-name-in-reason). **Full ctest sweep: 90/90 PASS** on `embedded/build-host/` after this session (was 89/89; +1 = this test). | B | TBD (pending DAL-B reviewer staffing) |

**Status**: 11 layer-2.1 entries (5 + 3 Sprint B + 1 R4.7.1 + 1
R4.8.3 watchdog + 1 R2.6.5/6/7 boot-path). No source code was copied for the JIHAD-authored
items; only facts about the silicon or generic engineering patterns
(which the silicon / discipline itself defines, not PX4).

### mPilot GOZ donor adaptation — DroneCAN GPS2 (2026-07-28)

| JIHAD artefact | Donor evidence | Information/adaptation | DAL | Review |
|---|---|---|---|---|
| `embedded/drivers/gps/dronecan/*`, `embedded/boards/mpilot-h753/{peripheral_bringup,sensor_buses_init,stm32_sensor_bus_factory}.cpp` | `goz/‏‏GNC_STM - نسخة/firmware/hal/{drv_uavcan,drv_dronecan_gps}.{c,h}`; `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/{HW_LIVE_STATUS.md,CUBE_PINOUT_RC06.md,GPS_DRONECAN_PROTOCOL_REF ONLY.md}` | Retained measured contract: FDCAN1 PD0/PD1 AF9, HSE 16 MHz, classic CAN 1 Mbit/s, Fix2 DTID 1063, source node 125, data-type signature `0xCA41E7000F37435F`, measured signature seed `0xC798`, ~9 Hz, and donor GPS2 isolation from navigation. JIHAD re-authored the implementation behind `ICanBus`/`IGPS`, added CRC enforcement, fixed-size four-node contexts, 128-byte overflow rejection, 32-frame read bound, 200 ms transfer timeout, 500 ms freshness gate, portable `memcpy`, physical range checks, BSP tuple validation and Stage-6 disclosure. No donor physical result is promoted to m13 HIL; GPS2 remains diagnostic/hot-standby only. | B | independent DAL-B review pending |

### mPilot GOZ donor adaptation — UART5 NavData160 GPS1 (2026-07-28)

| JIHAD artefact | Donor evidence | Information/adaptation | DAL | Review |
|---|---|---|---|---|
| `embedded/drivers/gps/navdata160/*`, `embedded/boards/mpilot-h753/{peripheral_bringup,sensor_buses_init,stm32_sensor_bus_factory}.cpp` | `goz/‏‏GNC_STM - نسخة/firmware/hal/drv_gps.cpp`; `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/{CUBE_PINOUT_RC06.md,mPilot_BOARD.md,HW_LIVE_STATUS.md}` | Retained contract: UART5 PD2/PC12 AF8, 115200 8-N-1, sync `0x81 0x7E`, 160-byte little-endian NavData, low-byte-first CRC-16/CCITT-XMODEM over the payload, combined GPS/GLONASS used-satellite masks, and raw DOP scale 0.05. JIHAD re-authors the decoder behind `ISerial`/`IGPS`: explicit endian reads instead of packed-struct memcpy, bounded draining, persistent partial-frame state, physical range checks, ECEF→NED velocity conversion, monotonic receipt timestamps, RCC/GPIO readback, BSP tuple validation, and HardwareCatalogV2 reach. GOZ calls the receiver u-blox but its observed wire frame is not UBX NAV-PVT, so JIHAD records the exact receiver identity as unresolved rather than substituting the existing UBX driver. Software wiring raises exact BSP coverage to 13/22; antenna/RF/fix and recovery HIL remain open. | B | independent DAL-B review pending |

### mPilot RC06 PX4IO/P9 PWM handoff (2026-08-02)

| JIHAD artefact | Donor / protocol evidence | Information/adaptation | DAL | Review |
|---|---|---|---|---|
| `embedded/boards/mpilot-h753/{px4io_pwm_out,peripheral_bringup,sensor_buses_init,stm32_sensor_bus_factory}.{hpp,cpp}` | `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/{CUBE_PINOUT_RC06.md,mPilot_BOARD.md,HW_LIVE_STATUS.md}` plus PX4-Autopilot `src/modules/px4iofirmware/protocol.h` | Retained RC06 physical chain: FMU USART6 PC6/PC7 AF7 at 1.5 Mbit/s to the populated STM32F103, whose IO_CH1..6 nets reach P9. JIHAD re-authors a bounded `ISerial`/`IPwmOut` IOPacket-v5 client: protocol/capacity verification, PX4 CRC-8 polynomial `0x07`, three-attempt retry bound, neutral direct/disarmed/failsafe programming, PWM400 rate, 800–2200 µs clamp, and preservation of the coprocessor hardware safety switch. The backend rejects DShot because the evidenced P9/F103 path establishes classical PWM only. No PX4 scheduling, uORB, mixer, DMA, or source implementation was copied. Host tests and ARM linkage do not promote the path to m13 HIL. | B | independent DAL-B review and target bench pending |

---

## 4. Layer 2.2 — Vendored Fork + Adaptation (verbatim copy + modify)

| Date | JIHAD artefact | PX4 source (verbatim from) | PX4 SHA | Adaptation steps | DAL | Independent reviewer |
|---|---|---|---|---|---|---|
| 2026-05-10 | `embedded/drivers/imu/icm42688p/registers.hpp` | `src/drivers/imu/invensense/icm42688p/InvenSense_ICM42688P_registers.hpp` | (pin pending — local working tree as of 2026-05-10) | Verbatim copy (only adaptation banner + JIHAD copyright added; technical content unchanged) | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-10 | `embedded/drivers/imu/icm42688p/icm42688p_driver.{hpp,cpp}` | `src/drivers/imu/invensense/icm42688p/{ICM42688P.hpp, ICM42688P.cpp}` (referenced; rewritten in JIHAD style — see "Adaptation steps" column) | (same) | (1) Drop `device::SPI` + `I2CSPIDriver<>` base classes → use composition with `i_spi` HAL. (2) Replace `uORB::PublicationMulti<sensor_accel,sensor_gyro>` → emit `ImuSample` via IIMU::read(). (3) Replace `matrix::Vector3f` → `std::array<double,3>` (ImuSample wire) — Eigen at downstream EKF15 boundary only. (4) Drop `ScheduledWorkItem` + state machine — caller drives read cadence (R2.6 scheduler). (5) Drop FIFO+DRDY path → register-polling (simpler; FIFO upgrade is R2.3.1-ext follow-up). (6) Replace `Param<>` lookups → hard-coded ranges (R3.15.7-ext will introduce MDB-driven config). (7) Drop `perf_counter_t` → POD `Icm42688pCounters` struct. (8) Drop `module.cpp` orchestration — algorithm registry handles lifecycle. (9) Use Reset/Configure register sequences identical to PX4 silicon-mandated bring-up (datasheet DS-000347 §6.4). | B | TBD |
| 2026-05-17 | `embedded/drivers/imu/icm45686/{registers.hpp, icm45686_driver.{hpp,cpp}}` | `src/drivers/imu/invensense/icm45686/{InvenSense_ICM45686_registers.hpp, ICM45686.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) Drop `device::SPI` + `I2CSPIDriver<>` base classes → composition with `i_spi` HAL (shared with R2.3.1 ICM-42688-P). (2) Replace `uORB::PublicationMulti<sensor_accel,sensor_gyro>` → `ImuSample` via IIMU::read(). (3) Collapse 5-state async machine (RESET → WAIT_FOR_RESET → CONFIGURE → FIFO_RESET → FIFO_READ via `ScheduleDelayed`/`ScheduleOnInterval`) → synchronous `init()` that walks bring-up in one call (~135 ms incl. POR + 30 ms power-up + configure). `read()` is non-blocking per-sample. (4) Replace `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`. (5) Drop `perf_counter_t` → POD `Icm45686Counters`. (6) **Architectural divergence from PX4**: PX4's vendored driver uses the **FIFO path exclusively** (FIFO_CONFIG0..4 cookbook, 20-bit packed data, timestamp insertion, 8 KB FIFO, ScheduleOnInterval(1250 µs)). JIHAD R2.3.2 uses **direct register polling** of the 14-byte data window at addresses 0x00..0x0D (datasheet DS-000577 §9.1), matching the R2.3.1 architectural choice. The bring-up + configure registers (PWR_MGMT0, GYRO_CONFIG0, ACCEL_CONFIG0, REG_MISC2) are preserved verbatim against PX4. FIFO upgrade is a R2.3.2-ext follow-up once J-R2.6 RT scheduler decides DRDY wiring. (7) **Preserve verbatim** the silicon-specific bring-up details: WHOAMI = 0xE9 (not 0x47 like ICM-42688P); SOFT_RST lives in REG_MISC2 (0x7F) bit 1 (not DEVICE_CONFIG bit 0); reset complete = (WHOAMI matches) AND (REG_MISC2.SOFT_RST clears); wake = PWR_MGMT0 with both `GYRO_MODE_LOW_NOISE` + `ACCEL_MODE_LOW_NOISE`; full-scale defaults = ±32 g + ±4000 dps (wider than ICM-42688P's ±16 g + ±2000 dps). (8) Add JIHAD-specific `DataRegister` enum (datasheet-documented but not in PX4's vendored header) for the direct-data register-polling path. (9) Bound PX4's infinite-spin POR poll at the `Icm45686Config::init_budget_ms` (default 500 ms; 100 ms slice for reset wait). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/imu/bmi088/{registers.hpp, bmi088_driver.{hpp,cpp}}` | `src/drivers/imu/bosch/bmi088/{Bosch_BMI088_Accelerometer_Registers.hpp, Bosch_BMI088_Gyroscope_Registers.hpp, BMI088_Accelerometer.{hpp,cpp}, BMI088_Gyroscope.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) **Dual-chip topology preserved**: BMI088 is two physically separate dies (accelerometer + gyroscope) inside one package, each with its own CS line and disjoint register space. PX4 ships **two driver classes** that share a base; JIHAD merges them into one `Bmi088Driver` that owns **two `ISpi` instances** (`accel_spi` + `gyro_spi`). (2) Drop `device::SPI` base + `I2CSPIDriver<>` + `ScheduledWorkItem` → composition with two `ISpi` HAL instances; synchronous `init()` walks accel-side bring-up then gyro-side bring-up in sequence. (3) Replace `PX4Accelerometer::update()` + `PX4Gyroscope::update()` → one combined `ImuSample` from `IIMU::read()` (accel + gyro + temp). (4) Drop FIFO + DRDY interrupt path → direct-register polling (matches R2.3.1 + R2.3.2 architectural choice; FIFO is R2.3.3-ext). (5) `Param<>` → JIHAD MDB lookups; R2.3.3 hard-codes PX4 defaults (acc_range_24g + acc_odr_1600, gyro_range_2000_dps + gyro_bw_2000_532_Hz). (6) `perf_counter_t` → POD `Bmi088Counters` with per-chip sub-fields so the caller can isolate which die degraded. (7) **Accelerometer SPI dummy-byte quirk preserved verbatim** (datasheet §6.1.2): every accel read returns 1 dummy byte after the address echo, so the read path uses `tx[2+N]`/`rx[2+N]` and skips `rx[1]`. Gyro chip has no quirk. (8) **Per-chip soft-reset preserved**: ACC_SOFTRESET ← 0xB6 (with 50 ms wait + post-reset dummy SPI read to re-arm SPI mode), GYRO_SOFTRESET ← 0xB6 (with 30 ms wait). (9) **Accelerometer wake sequence preserved**: ACC_PWR_CONF ← 0x00 (active) → ACC_PWR_CTRL ← 0x04 (enabled), each followed by 50 ms settle. Gyro powers up active by default. (10) **Probe accepts BMI090L variant (0x1A) by default**, configurable via `Bmi088Config::accept_bmi090l`. (11) Datasheet conversions preserved verbatim: accel scale = G × 24 / 32768 m/s² per LSB (for ±24 g); gyro scale = 2000/32768 dps per LSB; 11-bit signed temperature = `(TEMP_MSB << 3) \| (TEMP_LSB >> 5)` with sign-extension, then `raw/64 + 23` °C. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/gps/ubx/{ubx_messages.hpp, ubx_parser.{hpp,cpp}, ubx_driver.{hpp,cpp}}` | `src/drivers/gps/devices/src/{ubx.h, ubx.cpp, crc.cpp}` (2780+1191 LOC upstream) | (pin pending — local working tree as of 2026-05-17) | (1) **Scope reduction by design**: PX4 ships a 2780-line UBX driver covering 20+ message types (NAV-PVT, NAV-POSLLH, NAV-VELNED, NAV-DOP, NAV-SOL, NAV-RELPOSNED, NAV-SAT, NAV-SVIN, NAV-HPPOSLLH, MON-*, RXM-*, INF-*, ACK, TIM-TM2) plus legacy CFG-MSG / CFG-PRT / CFG-RATE / CFG-NAV5 / CFG-VALSET configuration paths. JIHAD R2.3.4 lands the **minimum viable** stack: UBX parser, Fletcher-16 checksum, NAV-PVT consumption, ACK-ACK gating, UBX-CFG-VALSET (F9 series only). RTK / HPPOSLLH / multi-GNSS / MON / survey-in deferred to R2.3.4-ext. Net: ~700 LOC implementation vs 2780 upstream (74% reduction). (2) Drop `device::Serial` base → composition with `hal::ISerial`. (3) **Stateless parser separated from driver**: `UbxParser` is a pure-feed state machine — caller pumps bytes one at a time and reacts to `FeedResult{Continuing, FrameReady, ChecksumFail, FrameTooLarge, SyncSearch}`. PX4 mixes message dispatch into the parser; JIHAD keeps the parser knowledge-free of message semantics. (4) Replace `uORB::PublicationMulti<sensor_gps_s>` → `GpsFix` via `IGPS::read()`. (5) Drop `ScheduledWorkItem` + RX/TX state machines → synchronous `init()` (open + configure + ACK-wait) + non-blocking `read()` that drains the serial buffer on each call. (6) Replace `Param<>` lookups (GPS_BAUD, GPS_UBX_DYNMODEL, etc.) → hard-coded `UbxGpsConfig` cookbook. (7) Drop `perf_counter_t` → POD `UbxDriverCounters` + `ParserCounters`. (8) **Verbatim from PX4**: UBX frame envelope (`kSync1=0xB5`, `kSync2=0x62`), Fletcher-16 polynomial (ck_a += b; ck_b += ck_a), NAV-PVT 92-byte packed struct layout (every field name + type preserved), ACK-ACK / ACK-NAK semantics. (9) **Configuration via UBX-CFG-VALSET only** (F9 series key-value protocol, key 0x30210001 = CFG-RATE-MEAS, layers=RAM=1). Driver tolerates ACK timeout during init() — receiver may be pre-configured externally. (10) NAV-PVT → GpsFix conversion preserves PX4 fix-type mapping including RTK fixed (carrSoln=2) and RTK float (carrSoln=1) flag interpretation. (11) UTC reconstruction via Howard Hinnant's `days_from_civil` formula (allocation-free, no `<ctime>` dependency) gated on PVT validity flags. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/baro/bmp388/{registers.hpp, bmp388_bus.hpp, bmp388_buses.cpp, bmp388_driver.{hpp,cpp}}` | `src/drivers/barometer/bmp388/{bmp388.{h,cpp}, bmp388_i2c.cpp, bmp388_spi.cpp}` | (pin pending — local working tree as of 2026-05-17) | (1) **Dual-bus topology preserved**: BMP388 supports both I²C (Pixhawk 6X default routing) and SPI. PX4 ships `IBMP388` + `BMP388_I2C` + `BMP388_SPI`; JIHAD ports the split to `IBmp388Bus` + `Bmp388I2cBus` + `Bmp388SpiBus` composing with `hal::II2c` / `hal::ISpi` instead of `device::I2C` / `device::SPI` bases. (2) Drop `ScheduledWorkItem` 2-state async (measure → collect) → synchronous `init()` (soft-reset → wait POR → probe → load calibration → CRC verify → configure cookbook). (3) Replace `uORB::PublicationMulti<sensor_baro_s>` → `BaroSample` via IBaro::read(). (4) Replace `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`. (5) Drop `perf_counter_t` → POD `Bmp388Counters`. (6) **Bosch BMP3 SensorAPI compensation polynomials preserved verbatim**: `compensate_temperature` + `compensate_pressure` use int64-math exactly as the Bosch reference (every coefficient, every shift, every divisor). Output units: 1/100 °C + 1/100 Pa, divided by 100 at the IBaro::read boundary. (7) **Calibration CRC check preserved**: 21-byte CALIB_DATA block at 0x31 + 1-byte CRC at 0x30, Bosch self-test polynomial (poly 0x1D, init 0xFF, output XOR-inverted). Driver rejects init with CRC_ERROR if mismatch (configurable via `Bmp388Config::require_calib_crc`). (8) **Default cookbook = PX4's**: temperature OSR 2×, pressure OSR 16×, IIR disabled, normal mode. (9) **SPI dummy-byte quirk fixed**: PX4's `bmp388_spi.cpp` is documented as "NOTE: untested!" and does NOT skip the 1-byte dummy after a read command (datasheet §5.4.1). JIHAD's `Bmp388SpiBus` handles the dummy correctly. (10) **BMP390 variant accepted by default** (CHIP_ID = 0x60), configurable via `Bmp388Config::accept_bmp390`. (11) ISA altitude derived from compensated pressure (same convention as ICP-201xx). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/power/bq40z80/{registers.hpp, bq40z80_driver.{hpp,cpp}}` + `embedded/hal/i_battery.hpp` | **(no PX4 reference — JIHAD-authored)** | n/a | (1) **First JIHAD-authored silicon driver** — no PX4 source exists for the BQ40Z80. Header authored against SBS rev 1.1 spec + TI BQ40Z80 TRM SLUUC65. (2) Adds new HAL surface `i_battery.hpp` (IBattery + BatterySample) shared with future smart-battery parts. (3) **SBS little-endian wire format** honoured via inline `le16_to_host()` + `host_to_le16()` helpers. (4) Probe via `ManufacturerAccess(DeviceType)` round-trip — write subcommand to MAC, read back response, expect 0x4800 for BQ40Z80. Optional `skip_device_type_check` accepts compatible TI parts (BQ40Z50 = 0x4050, BQ40Z60 = 0x4060) by falling back to a VOLTAGE liveness check. (5) Each `read()` issues a multi-command SBS sequence: VOLTAGE → CURRENT → TEMPERATURE → SOC → SOH → REMAINING_CAPACITY → FULL_CHARGE_CAPACITY → CYCLE_COUNT → 4× CELL_VOLTAGE → BATTERY_STATUS. (6) **Sign convention locked**: SBS Current() returns positive on discharge, negative on charge — `BatterySample::current_a` preserves that. (7) Best-effort partial reads: a failed sub-command gets the cached value from the last good sample, but `worst_status` is propagated to `BatterySample.status`. (8) Cells clamped 1..4 in `Bq40z80Config`; values beyond `cells` zeroed in `cell_voltage_v[]`. (9) **Scope reduction**: read-only path (no Data Flash writes / chemistry config / SHA-1 auth / SafetyAlert inspection). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/power/ina226/{registers.hpp, ina226_driver.{hpp,cpp}}` + `embedded/hal/i_power.hpp` | `src/drivers/power_monitor/ina226/{ina226.{h,cpp,_main.cpp}}` | M130 PX4 fork working tree as of 2026-05-17 | (1) **First driver in R2.4 phase**. Adds new HAL surface `i_power.hpp` (IPower + PowerSample) shared with future BMS/PMIC drivers. (2) Drop `device::I2C` + `I2CSPIDriver<INA226>` template → composition with `hal::II2c` (one driver instance per rail; Pixhawk 6X has two INA226s on POWER1/POWER2). (3) Drop PX4 `Battery` helper class → emit raw `PowerSample` (V/A/W + shunt-V); SOC/SOH belongs to higher-level orchestrator (R2.4.4 BMS). (4) Drop `ScheduledWorkItem` async measure→collect → synchronous `init()` (probe → soft-reset → configure → write CAL) plus non-blocking `read()`. (5) Drop `ModuleParams` + `parameter_update_sub` → POD `Ina226Config`. (6) Drop `perf_counter_t` → POD `Ina226Counters`. (7) Drop `force_init` retry loop → caller decides on `DEVICE_ABSENT`. (8) Drop `print_status()` shell command → tests inspect counters POD. (9) **Verbatim preserved**: manufacturer/die-ID probe (0x5449 TI / 0x2260 INA226), calibration formula `trunc(0.00512 / (current_lsb × R_shunt))`, default cookbook (continuous shunt+bus, 588µs / 588µs / 64 averages → 0x06DF), bus-V LSB 1.25 mV, shunt-V LSB 2.5 µV, max-current 164 A → current LSB ≈ 5 mA/bit, 16-bit big-endian wire format via `__builtin_bswap16` (JIHAD uses inline byte-swap helpers in `ina226_driver.cpp::be16_to_host` + `host_to_be16`). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/baro/icp201xx/{registers.hpp, icp201xx_driver.{hpp,cpp}}` | `src/drivers/barometer/invensense/icp201xx/{Inven_Sense_ICP201XX_registers.hpp, ICP201XX.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) Drop `device::I2C` + `I2CSPIDriver<>` base classes → composition with new `i_i2c` HAL (added in R2.3.6 as prerequisite). (2) Replace `uORB::PublicationMulti<sensor_baro>` → `BaroSample` via IBaro::read(). (3) Collapse 5-state async machine (SOFT_RESET→OTP_BOOTUP_CFG→CONFIG→WAIT_READ→READ) → synchronous `init()` with bounded waits (~150 ms wall clock incl. FIR settling). (4) Replace `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback` (no-op for tests, DWT/RTOS for flight). (5) Drop `perf_counter_t` → POD `Icp201xxCounters`. (6) Preserve OTP boot-up cookbook (offset/gain/Hfosc trims via OTP_MTP_OTP_ADDR/CMD/RD_DATA) **verbatim** for A1 silicon; skipped on B2 per datasheet. (7) Preserve datasheet conversions verbatim: P_kPa = (POUT/2^17)\*40 + 70 → ×1000 → Pa; T_C = (TOUT/2^18)\*65 + 25. (8) Preserve `dummy_reg()` (1-byte read of Register::EMPTY after every transaction) — datasheet quirk. (9) Bound DEVICE_STATUS mode-sync poll + OTP_STATUS poll (PX4 spins forever; JIHAD times out at 50 ms / 1 ms respectively to keep boot bounded). | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/mag/bmm150/{registers.hpp, bmm150_driver.{hpp,cpp}}` | `src/drivers/magnetometer/bosch/bmm150/{Bosch_BMM150_registers.hpp, BMM150.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) Drop `device::I2C` + `I2CSPIDriver<>` base classes → composition with `i_i2c` HAL (register-style branch, same as ICP-201xx + IST8310). (2) Replace `PX4Magnetometer::update(x_µT, y_µT, z_µT)` + `set_scale(0.01f)` (µT → Gauss) → `MagSample::field_mgauss` directly via `µT × 10 = mGauss` (1 µT = 10 mGauss). (3) Collapse 6-state async machine (RESET → WAIT_FOR_RESET → SELF_TEST_CHECK → READ_TRIM → CONFIGURE → READ via `ScheduleDelayed`/`ScheduleOnInterval`) → synchronous `init()` that walks bring-up in one call (~85 ms incl. POR + self-test + trim + cookbook). `read()` is non-blocking and uses one 9-byte burst from DATAX_LSB. (4) Replace `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`. (5) Drop `perf_counter_t` → POD `Bmm150Counters`. (6) **Preserve verbatim** the PX4 4-entry register cookbook (POWER_CONTROL set PWR_CTRL + clear SOFT_RESET; OP_MODE set ODR_20HZ + clear sleep + clear self-test; REPXY high-accuracy preset; REPZ high-accuracy preset). (7) **Preserve verbatim** the PX4 self-test step: set OP_MODE.Self_Test, wait conversion, check Self_Test cleared + DATAX_LSB.Bit0 + DATAY_LSB.Bit0 + DATAZ_LSB.Bit0 set; PX4 retries 5× then "reluctantly proceeds"; JIHAD makes that policy explicit via `Bmm150Config::require_self_test_pass`. (8) **Preserve verbatim** the trim-block read (3 separate bursts: DIG_X1+2B, DIG_Z4_LSB+4B, DIG_Z2_LSB+10B) and the parsing into `Bmm150TrimData` (matches PX4 `_trim_data` layout exactly). (9) **Preserve verbatim** the three Bosch compensation polynomials (`compensate_x`, `compensate_y`, `compensate_z`) — every constant from the Bosch BMM150 SensorAPI (bmm150.c §1624-1633 / §1696-1703) with the overflow guards (`OVERFLOW_XYAXES = -4096`, `OVERFLOW_ZAXIS = -16384`) and the zero-trim short-circuits. (10) **Preserve verbatim** the bit-packing helpers: `combine_xy_int13` (msb<<5 | (lsb & 0xF8)>>3), `combine_z_int15` (msb<<7 | (lsb & 0xFE)>>1), `combine_rhall_uint14` (msb<<6 | (lsb & 0xFC)>>2). (11) Bound PX4's infinite-spin POR/self-test/trim polls (1 s for POR, 3 s for self-test). (12) Distinguish status bits via dedicated `HalStatus` mappings: `BUS_ERROR` for I/O failure, `CRC_ERROR` for trim/cookbook/self-test logical failure, `DEVICE_ABSENT` for chip-not-present + data-not-ready, `TIMEOUT` for POR overrun. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/mag/ist8310/{registers.hpp, ist8310_driver.{hpp,cpp}}` | `src/drivers/magnetometer/isentek/ist8310/{iSentek_IST8310_registers.hpp, IST8310.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) Drop `device::I2C` + `I2CSPIDriver<>` base classes → composition with `i_i2c` HAL (register-style branch, same as ICP-201xx). (2) Replace `PX4Magnetometer::update()` → `MagSample` via IMag::read(). (3) Collapse 5-state async machine (RESET → WAIT_FOR_RESET → CONFIGURE → MEASURE → READ via `ScheduleDelayed`) → synchronous `init()` that walks bring-up in one call (~70 ms incl. POR + cookbook + first trigger), with `read()` non-blocking per-sample. (4) Replace `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`. (5) Drop `perf_counter_t` → POD `Ist8310Counters`. (6) **Preserve verbatim** the PX4 4-entry register cookbook (CNTL2 clear SRST; CNTL3 set Z/Y/X 16-bit; AVGCNTL set Y_16TIMES + XZ_16TIMES with explicit clear mask; PDCNTL set PULSE_NORMAL). (7) **Preserve verbatim** the PX4 multi-address probe sweep (0x0C..0x0F) with SRST broadcast — the IST8310 quirk where the chip occasionally boots on a non-default I²C address. (8) **Preserve verbatim** the PX4 sensor-frame → body-frame fix-up: `z_body = -z_raw` with `INT16_MIN → INT16_MAX` overflow guard (saves the EKF-parity test in R2.3.11 from having to re-derive the frame convention). (9) **Preserve verbatim** the datasheet 1320 LSB/Gauss sensitivity → JIHAD reports `field_mgauss` directly via `raw_to_mgauss(raw) = raw * (1000/1320)`. (10) Bound PX4's infinite-spin POR wait at 1 s and the probe sweep at 50 ms so a dead chip cannot deadlock the boot path. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-17 | `embedded/drivers/pitot/ms4525do/{ms4525do_driver.{hpp,cpp}}` | `src/drivers/differential_pressure/ms4525do/{MS4525DO.{hpp,cpp}}` | (pin pending — local working tree as of 2026-05-17) | (1) Drop `device::I2C` + `I2CSPIDriver<>` base classes → composition with `i_i2c` HAL (now uses the **new raw-I²C** primitives `write_raw`/`read_raw` added in R2.3.8 — MS4525DO has no register interface). (2) Replace `uORB::PublicationMulti<differential_pressure>` → `PitotSample` via IPitot::read(). (3) Collapse 2-state async machine (MEASURE → READ with `ScheduleDelayed(2_ms)`) → synchronous `read()` with caller-supplied `DelayUsCallback`. (4) Drop `perf_counter_t` → POD `Ms4525doCounters`. (5) **Preserve verbatim** the PX4 probe pattern (10-attempt 2× DF3 read with `Normal_Operation → Stale_Data` status transition + data match). (6) **Preserve verbatim** the PX4 accept rule on each sample (status1=Normal, status2=Stale, MSB match, temp match) — staleness check is the integrity guarantee since the sensor has no CRC. (7) **Preserve verbatim** the datasheet conversions (ΔP_PSI = −((bridge − 0.1·FS)·(Pmax−Pmin)/(0.8·FS) + Pmin); ΔP_Pa = ΔP_PSI × 6894.757; T_C = (200·T/2047) − 50). (8) Replace `Param<SENS_DPRES_REV>` polarity lookup → boolean `Ms4525doConfig::reverse_pressure`. (9) Promote PX4's hard-coded ±1 PSI variant to an `enum class FullScalePsi` so a ±5 PSI module can use the same driver. | C | TBD (DAL-C: pitot is an external module, not on the FC — degrades to airspeed=0 if dead) |
| 2026-05-10 | `embedded/drivers/actuator/xqpower_can/{xqpower_can_driver.hpp, xqpower_can_driver.cpp}` | `<px4-vendor>/PX4-Autopilot/src/drivers/xqpower_can/{XqpowerCan.hpp, XqpowerCan.cpp}` (NOT in upstream PX4 — local PX4 fork) | M130 PX4 fork working tree as of 2026-05-10 | JIHAD-style rewrite (composition pattern) preserving the on-the-wire protocol bytes and the 4-step init sequence verbatim. Adaptations: (1) drop ModuleBase/ModuleParams/ScheduledWorkItem → composition with i_can_bus + i_servo (caller drives cadence). (2) drop uORB::Subscription<actuator_servos>+<actuator_outputs>+<actuator_armed> → IServo::write() per call. (3) drop legacy SLCAN/USB-Serial code path (libusb + ioctl) — JIHAD runs direct FDCAN1 (Pixhawk 6X) or SocketCAN. (4) drop atomic override mechanism (_override_active) — JIHAD authority chain handles arming. (5) preserve `_servo_init_sequence()` exactly (5-frame warmup + per-NodeID NMT + 0x2200 PDO interval + ±1°/0° dead-zone exit). (6) preserve `servo_set_position()` ×18 raw-units-per-degree conversion. (7) preserve all CAN frame bytes per can-sd-v022 spec. (8) replace `Param<XQCAN_*>` lookups → ctor `XqpowerCanConfig`. (9) replace `perf_counter_t` → POD `XqpowerCanCounters`. Specification: PROTOCOLS.md §1. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-10 | `embedded/drivers/power/l431_pui/{l431_pui_driver.hpp, l431_pui_driver.cpp}` | `/home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/l431_pui_host.cpp` (M130 legacy host working tree; protocol bytes are board-independent — same on PC/104, STM32, Pixhawk) | M130 oc_p working tree as of 2026-05-10 | JIHAD-style rewrite preserving protocol bytes verbatim. Adaptations: (1) drop `OC_LOGI/OC_LOGE` legacy host logging glue → optional `jihad::log` callbacks. (2) drop `extern "C" can_send_frame()` legacy host stub → `ICanBus::send_frame`. (3) drop static module-level state → instance fields. (4) drop `l431_pui_init/power_on/power_off/update/get_power_state` C-shim entry points → JIHAD class methods. (5) **add watchdog re-emit** (R2.4.8 enhancement, NOT in M130 source) — re-sends last command after `watchdog_period_ms` (default 5 s) to recover from L431 power glitches. (6) preserve CAN ID `0x010` + 1-byte payload (`0x01=ON`, `0x03=OFF`) verbatim per PROTOCOLS.md §2. | B | TBD (pending DAL-B reviewer staffing) |
| 2026-05-10 | `embedded/drivers/power/stm32_gpio_group/{stm32_gpio_group_driver.hpp, stm32_gpio_group_driver.cpp}` | `/home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/stm32_gpio_host.cpp` (M130 legacy host working tree; protocol board-independent) | M130 oc_p working tree as of 2026-05-10 | JIHAD-style rewrite preserving protocol bytes verbatim. Adaptations: (1) drop `OC_LOG/snprintf` hex-trace debug glue → optional `jihad::log`. (2) drop `static` module-level state → instance fields (per-driver state). (3) drop `STM32ResponseCallback` C-style typedef → caller pumps via `process_rx_frame()`. (4) replace `can_set_frame_received_callback` host-side RX path → caller drives `process_rx_frame()` whenever the bus surfaces a frame (decouples from any specific dispatch model). (5) preserve TX `0x405` / RX `0x100` IDs, all 6 commands (0x01..0x06) and 8 responses (0x11..0x16, 0xFF, 0xE0, 0xE2), `0xFF` startup banner gating, and `RESPONSE_TIMEOUT_MS = 10000` verbatim per PROTOCOLS.md §3. (6) implement explicit state machine: BOOTING_WAIT_BANNER → READY → COMMAND_PENDING → READY (or → DISCONNECTED on 10 s timeout). | B | TBD (pending DAL-B reviewer staffing) |

**R2.3.1 closure (2026-05-10)**: First vendored-fork driver landed.
14/14 GTests PASS on host (FakeIcm42688pBus simulating the chip's
register file).  Cross-compiles cleanly to ARM Cortex-M7
(libjihad_drv_icm42688p.a = 1114 bytes text on -O2/-Os).  HIL
parity test (ULP ≤ 8 vs PX4 native sample) deferred to R2.3.11
once Pixhawk 6X bench is available.

**R2.4.1 closure (2026-05-10 evening)**: First CAN-bus actuator
driver landed — XQPOWER CANopen (4× tactical fin servos). 30/30
GTests PASS on host (FakeCanBus mocking 4 nodes responding to
NMT + SDO + PDO traffic). Cross-compiles cleanly to ARM Cortex-M7
(libjihad_drv_xqpower_can.a = 2064 bytes text + 44 bytes data).
The protocol bytes (CAN IDs 0x600+/0x580+/0x180+, SDO indices
0x6003/0x6002/0x2200/0x3009/0x1010, ×18 raw-units-per-degree
encoding) are preserved verbatim per can-sd-v022 spec; the 4-step
init sequence (5-frame warmup + NMT Start + PDO interval + ±1°/0°
dead-zone exit) is M130-fleet-validated and preserved exactly.
HIL parity test (ULP ≤ 8 against M130 deployed driver) deferred
until Pixhawk 6X + XQPOWER bench is procured.

**R2.3.1-fix (2026-05-10 night)**: Silent ODR config bug. Original
R2.3.1 declared `Icm42688pConfig.sample_rate_hz` but never wrote it to
the chip — `configure()` always programmed GYRO_CONFIG0/ACCEL_CONFIG0
with the hard-coded `0x06` (1 kHz) bits, while `nominal_rate_hz()`
returned whatever value the caller had set in config. Caller could
ask for 100 Hz and get 1000 Hz at runtime with no error. Fixed by
introducing a typed `Odr` enum (RATE_32KHz..RATE_12_5HZ from
DS-000347 Table 12) + `odr_to_bits()` / `odr_to_hz()` pure helpers,
binding `cfg.odr` through `configure()` to the actual register
writes, and wiring `nominal_rate_hz()` to read from the active enum.
17/17 GTests PASS (added 4 new tests: `DefaultConfigYields1kHz`,
`ConfigureWritesConfiguredOdrIntoBothRegisters` (regression),
`OdrEnumToHzMatchesDatasheet`, `OdrEnumToBitsMatchesDatasheet`).
ARM size: 1246 B text (was 1114 B; +132 B for the 12-entry switch).

**R2.4.8 + R2.4.9 closure (2026-05-10 night)**: Power Trio complete.
L431 PUI driver (CAN ID `0x010` 1-byte fire-and-forget + watchdog
re-emit enhancement) landed with **13/13 GTests PASS**, 300 bytes
text on Cortex-M7. STM32 GPIO Group driver (TX `0x405` / RX `0x100`,
6 commands + 8 responses + `0xFF` banner gate + 10 s timeout state
machine) landed with **17/17 GTests PASS**, 624 bytes text on
Cortex-M7. The Power Trio (XQPOWER + L431 + STM32 GPIO) now occupies
the same shared CAN bus and each driver correctly ignores frames
that don't belong to it (verified by tests). The user confirmed
the protocol bytes are board-independent ("لا يهم نوع البردة هذا
البروتوكول عمل معي على عدة برد") — they originated on a legacy
PC/104 OC engine, were ported to STM32F405 + host, and the same
bytes will work on Pixhawk 6X. HIL parity tests deferred until a
real fleet bench is available.

**R2.3.6 closure (2026-05-17)**: First I²C-side vendored driver landed —
ICP-201xx (ICP-20100) capacitive baro. Forced creation of the new
`embedded/hal/i_i2c.hpp` HAL surface (no PX4 lineage; JIHAD-authored
abstract interface modelled on `i_spi.hpp`) as a prerequisite — this
interface is now the shared I²C entry-point for the remaining Sprint-1
sensors (MS4525DO pitot, IST8310 mag, BMM150 mag) and will replace the
free-standing `LinuxI2c` helper for sensor-side drivers. 16/16 GTests
PASS on host (`MockI2c` fake bus drives the chip's full register file
through SOFT_RESET → OTP boot-up (A1 + B2 branches) → CONFIG → FIR
settling → FIFO parse). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_icp201xx.a` builds via `cmake --build build-arm`).
Datasheet conversions verified end-to-end: pressure raw 98304 →
100 kPa, two-packet average → 1 atm (101.325 kPa) within ±100 Pa
quantization. PX4's infinite-spin mode-sync and OTP-status polls are
bounded to 50 ms / 1 ms so a dead chip cannot deadlock the boot path —
the only intentional divergence from upstream. HIL parity (ULP ≤ 16
against PX4 native sample on a Pixhawk 6X bench) deferred to J-R2.3.11.

**R2.3.8 closure (2026-05-17)**: First raw-I²C vendored driver landed —
MS4525DO ±1 PSI differential-pressure (pitot). Forced extension of
`i_i2c.hpp` with `write_raw(tx,len)` + `read_raw(rx,len)` (replacing
the earlier `transfer()` stub) — MS4525DO has no register interface,
just a 1-byte `Read_MR` command followed by a 4-byte data fetch with
no addressing. **MockI2c** in the test file is now the reference
implementation pattern for both register-style and raw-style I²C
sensors (ICP-201xx and MS4525DO share the same fake bus shape).
16/16 GTests PASS on host (mock scripts the entire probe + sample
protocol). Cross-compiles cleanly to ARM Cortex-M7 (`libjihad_drv_ms4525do.a`
builds via `cmake --build build-arm`). Datasheet conversions verified
end-to-end: bridge_raw=0.5·FS → 0 Pa (mid-scale), bridge_raw=0.9·FS →
−6894.757 Pa = −1 PSI, T_raw=1024 → 50.049 °C. The PX4 staleness
check (Normal→Stale + matching MSB + matching temperature) is the
**only** integrity guarantee the sensor offers (no CRC); JIHAD
preserves the rule verbatim and surfaces a failure as `CRC_ERROR`.
DAL-C classification stands: pitot is an external module on the
fuselage, not the FC; airdata gracefully degrades to `airspeed = 0`
when this driver returns NOT_INITIALIZED.

**R2.3.7b closure (2026-05-17)**: First magnetometer vendored driver
landed — IST8310 (external Pixhawk 6X mag, sits on the I²C bus that
feeds the FMU from the PMD-bus power module). Re-uses the
`embedded/hal/i_i2c.hpp` register-style branch (no new HAL surface
needed; same shape as ICP-201xx). **20/20 GTests PASS** on host
(`MockI2c` drives: WAI happy path, full multi-address sweep + SRST
broadcast recovery, register cookbook verbatim against PX4, wedged-
bus configure verify failure, INT16_MIN Z-flip overflow guard, DRDY-
clear no-data path, bus-error propagation, slave-address discipline,
POR-stuck timeout). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_ist8310.a` builds via `cmake --build build-arm`).
Datasheet sensitivity verified end-to-end: raw=1320 → exactly 1 Gauss
(1000 mG); raw=-1320 → -1000 mG; raw=0 → 0 mG. The PX4 sensor-frame
→ body-frame fix-up (negate Z with INT16_MIN→INT16_MAX guard) is
preserved exactly so the future EKF-parity test (R2.3.11) doesn't
have to re-derive the frame convention. The 1320 LSB/Gauss constant
lives in `registers.hpp` as `kLsbPerGauss` so the eventual triple-
mag voter (R2.3.9) can compare IST8310/BMM150 readings in a shared
unit. HIL parity (ULP ≤ 16 against PX4 native sample on a Pixhawk 6X
bench with the IST8310 module connected) deferred to J-R2.3.11.

**R2.4.6 closure (2026-05-17) — Power-budget verification harness (JIHAD-authored)**:
Second JIHAD-authored deliverable in R2.4 (after BQ40Z80). PX4 has
live battery monitoring (`Battery`, `battery_status.cpp`,
`commander/HealthAndArmingChecks/{powerCheck,batteryCheck}.cpp`)
but no mission-budget verification — that's a design / post-flight
analysis tool, not operational firmware. The harness lives in
`embedded/runtime/power_budget_verifier.{hpp,cpp}` (~340 LOC
implementation + ~180 LOC header) and is **caller-driven** in the
same pattern as `CalibrationOrchestrator`: no threads, no
scheduler ownership, embedding application calls `update(now_s)`
at whatever cadence the operator chose. Inputs are wired via
dependency injection: up to `kMaxRails=4` `hal::IPower` instances
(servo rail + main bus + auxiliary rails) plus an optional
`hal::IBattery` for SOC-drop tracking and time-to-empty
estimation. Mission profile is a bounded POD — `kMaxPhases=16`,
each phase carries a name + nominal duration + max-energy-Wh
budget + max-power-W budget. Auto-advance by elapsed time is the
default; the caller can also force a transition with
`transition_to_phase(idx)` (e.g. flight code emits "burn complete"
earlier than scheduled). **Trapezoidal energy integration**
follows the standard pattern (5 LOC re-derived from first
principles — PX4's `Battery::sumDischarged()` does the same, not
vendored): `slot.energy_wh += 0.5 × (P_prev + P_now) × dt_h`.
**Multi-rail summation**: each `update()` polls every wired rail
once, sums voltage × current to a single rail-aggregated power,
and skips rails whose latest read is non-OK so partial telemetry
doesn't kill the whole sample. **Sign convention preserved**:
SBS Current() positive on discharge; the verifier uses signed
power but reports `peak_power_w` and `peak_current_a` in their
absolute-value sense so a regenerative spike still shows up as a
peak event. **Output**: `PowerBudgetReport` POD with per-phase
actuals (energy_wh, peak_w, peak_a, mean_w, duration), per-phase
verdicts (energy_pass / peak_pass), total energy vs total budget,
SOC drop vs max-drop budget, time-to-empty estimate, and an
overall PASS/FAIL flag. **24/24 GTests PASS** across one fixture
covering: 5 construction + start-guard tests (rail cap, null
rejection, empty-mission rejection), 4 single-rail single-phase
happy paths (constant-power integration accuracy, energy-over-
budget fail, peak-power-over-budget fail, no-budget=no-check),
3 multi-rail tests (sum across rails, skip bad rails, all-bad
increments skip counter), 4 multi-phase tests (auto time-driven
advance, manual transition, out-of-range rejection, energy
accumulated per-phase), 4 battery-integration tests (SOC drop
tracked, SOC over-drop fails, time-to-empty computed, charging
sentinel = -1, no-battery soft fallback), 3 finalize-state tests
(idempotent finalize, update no-op after finalize, manual
transition rejected when not RUNNING). The verifier `.cpp`
cross-compiles cleanly to ARM Cortex-M7 (verified standalone
with `arm-none-eabi-g++` since the wider `jihad_embedded_runtime`
ARM build is still gated on the pre-existing `jihad_core`
exceptions/threading issue).

**R2.4.4 closure (2026-05-17) — BQ40Z80 SBS battery management (JIHAD-authored)**:
First **JIHAD-authored silicon driver** in the embedded tree —
no PX4 fork exists for this part. The driver targets Texas
Instruments BQ40Z80, a 1S–4S Li-ion / LiFePO4 BMS with built-in
Impedance Track fuel gauge, internal protector, AFE, and
SBS-compliant host interface. Adds new HAL surface
`embedded/hal/i_battery.hpp` (`IBattery` + `BatterySample` POD)
that future smart-battery silicon (TI BQ40Z50/60, Maxim
MAX17320, etc.) will share. The header was authored against the
**Smart Battery System Data Specification rev 1.1** (1998) and
the TI BQ40Z80 Technical Reference Manual SLUUC65 (2023).
**Scope reduction by design**: read-only path (no Data Flash
writes / chemistry config / SHA-1 authentication / SafetyAlert
inspection). Each `read()` issues a multi-command SBS sequence
covering pack-level vitals (Voltage / Current / Temperature),
state of charge + health (RelativeStateOfCharge / StateOfHealth /
RemainingCapacity / FullChargeCapacity / CycleCount), per-cell
voltages (4 entries via SBS commands 0x3C-0x3F), and the 16-bit
BatteryStatus flags. **SBS little-endian wire format** is
honoured throughout (`le16_to_host()` + `host_to_le16()` inline
helpers). **ManufacturerAccess() round-trip** (write subcommand
to MAC register, read back response) handles the BQ40Z80
identity probe with `DeviceType = 0x4800`. **Sign convention
locked**: SBS Current() returns positive on discharge, negative
on charge — the HAL preserves that convention and downstream
EKF flips if needed. Every sub-read is best-effort: a single
failed command gets cached from the last good sample with
`worst_status` propagated to `BatterySample.status`.
**23/23 GTests PASS** across 7 fixtures: 2 pure-helpers (K↔°C
conversion, le16 round-trip), 2 word-I/O (little-endian assemble
+ bus-error counter), 2 mfg-access (DeviceType round-trip + bus
error on subcmd write), 5 init (happy + DeviceType mismatch +
skip-check accepts foreign chip + null bus + unopened bus),
6 read (healthy pack snapshot + signed current charging + before-
init guard + slave-set-failure path + partial-failure status
propagation + 2-cell config zeroes unused slots + fault flags),
4 identity (name + nominal rate + per-pack name override + cells
clamped 1..4), 1 bus-discipline (slave re-asserted on every read
to avoid cross-talk with secondary BMS). Cross-compiles cleanly
to ARM Cortex-M7 (`libjihad_drv_bq40z80.a`).

**R2.4.3 closure (2026-05-17) — INA226 power-monitor (R2.4 phase opens)**:
First driver in the R2.4 (Actuators + Power) phase. Vendored from
PX4 `src/drivers/power_monitor/ina226/` (698 LOC across `.h`,
`.cpp`, `_main.cpp`) and folded to ~600 LOC of JIHAD scope
following the same pattern as R2.3 silicon drivers. Adds a
brand-new HAL surface — `embedded/hal/i_power.hpp` exporting
`IPower` + `PowerSample` (V/A/W + shunt-V) — that future power
drivers (BMS, PMIC, etc.) will share. Adaptations: drop
`device::I2C` + `I2CSPIDriver<>` template → composition with
`hal::II2c` (one driver instance per rail; Pixhawk 6X mounts two
INA226s on POWER1/POWER2 with distinct I²C addresses); drop
PX4's `Battery` helper → emit raw `PowerSample` and let a higher-
level orchestrator (R2.4.4 BMS) compute SOC/SOH; collapse the
PX4 async measure→collect state machine to synchronous `init()`
(probe MFG_ID/DIE_ID → soft-reset → configure cookbook → write
calibration register) plus non-blocking `read()`. **Verbatim
preserved**: the manufacturer-ID + die-ID probe sequence
(0x5449 / 0x2260), the calibration formula `cal = 0.00512 /
(current_lsb × R_shunt)`, the 1.25 mV bus-voltage LSB and 2.5 µV
shunt-voltage LSB, the default cookbook (continuous shunt+bus
mode, 588 µs conversion times, 64 averages → ~13 Hz effective
sample rate, PX4 picks 10 Hz nominally), and the 16-bit big-
endian wire format with `__builtin_bswap16`. **23/23 GTests
PASS** on host across 6 fixtures: 5 pure-helpers tests (current
LSB scaling, calibration formula, defensive zero/negative
rejection, config bit-packing, default cookbook value 0x06DF),
4 register-I/O tests (big-endian assemble/disassemble + bus-
error counters), 6 init tests (happy path + null bus + MFG
mismatch + DIE mismatch + write error + invalid shunt), 5 read
tests (physical units + sign-extended negative current + cached
fallback on bus error + before-init guard + overflow flag
counter), 2 identity tests (name + nominal rate + per-instance
rail name override), 1 bus-discipline test (slave address
re-asserted on every read so the two INA226s sharing a bus
don't cross-talk). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_ina226.a`).

**R2.3.10 closure (2026-05-17) — On-board calibration FSM live (R2.3 = 11/12)**:
The last codeable R2.3 session lands the embedded glue between
the live HAL drivers (voted IMU + magnetometer) and the
`core_cpp::calibration::*` math that landed in R1. Three new
runtime components live in `embedded/runtime/`: `StillDetector`
(EMA accel-norm motion gate, ~120 LOC, adapted verbatim from
PX4 `commander/calibration_routines.cpp::detect_orientation()`),
`OrientationDetector` (stateless 6-pose classifier mapping ±g
on each body axis to the canonical Tait-Bryan tumble cube,
~150 LOC, also adapted from the same PX4 routine), and
`CalibrationOrchestrator` (~400 LOC FSM with phases IDLE →
GYRO → ACCEL → MAG → DONE / FAILED, bounded buffers
`kMaxGyro=4096`, `kMaxAccelPerPose=512`, `kMaxMag=1024`,
`kMaxPoses=6`). The orchestrator is **caller-driven** — no
threads, no scheduler ownership: the embedding application
invokes `update(now_s)` on a CLI/RTOS cadence and queries
`phase()` / `next_pose_needed()` / `phase_progress()` to drive
the operator UI. Sample collection feeds existing R1 math
verbatim: `fit_static_bias()` for gyro, `fit_six_position()`
for accel (with the documented sign convention `M = -I` for an
ideal sensor — this session added the unit test that locks
the convention down), and `fit_ellipsoid()` for mag with
automatic fall-through to `fit_sphere()` when the tumble was
too narrow for a well-conditioned 9-D solve. **34/34 GTests
PASS** across 3 fixtures: 10 still-detector tests
(quiescent / motion / hysteresis / threshold tightening / dt
clamp), 8 orientation-detector tests (all 6 canonical poses
classified, oblique rejection, accept-threshold scaling, all 6
rotation matrices verified to be orthonormal right-handed and
to round-trip through the classifier), 16 orchestrator tests
(start-guards, gyro accumulation + bias resolve, accel 6-pose
walk + apply round-trip, oblique rejection, mag tumble with
synthetic hard-iron offset recovery, mag invalid-reading skip,
all three timeout paths, phase labels). 73/73 host ctest with
no regressions. ARM cross-compile clean on `still_detector.cpp`
+ `orientation_detector.cpp` directly via `arm-none-eabi-g++
-mcpu=cortex-m7`; `calibration_orchestrator.cpp` ARM build
gated on the pre-existing `core_cpp/src/math/dare.cpp:96`
"control reaches end of non-void" issue (separate session).
**R2.3 phase counter advances to 11/12 — last remaining is
R2.3.11 EKF parity which needs SITL bench + Pixhawk 6X.**

**R2.3.4 closure (2026-05-17) — Nav stack opens, UBX GPS parser live**:
The heaviest single driver in R2.3 (PX4 upstream = 3971 LOC across
`ubx.{h,cpp}`) lands at ~700 LOC JIHAD scope by **explicit scope
reduction** — UBX parser + Fletcher-16 + NAV-PVT consumption + UBX-
CFG-VALSET key-value configuration only. RTK (NAV-RELPOSNED + RTCM),
high-precision positioning (NAV-HPPOSLLH), survey-in / base-station
modes, MON-* hardware telemetry, INF-* logging, and multi-GNSS
tuning are deferred to R2.3.4-ext. The stateless `UbxParser` is
separated from the driver — PX4 mixes message dispatch into the
parser; JIHAD's parser knows nothing about what NAV-PVT is and just
emits `FrameReady` events with class/ID/payload pointers. The
driver layer dispatches on class+ID. **28/28 GTests PASS** on host
across 5 fixtures: `UbxParserPure` (3 Fletcher-16 vectors:
empty/single-byte/additive), `UbxParser` (5 state-machine paths:
ignore non-sync / full-frame happy / corrupted-checksum / overlong-
length / sync-resync / back-to-back), `UbxFrameCodec` (3
encode/decode round-trip cases including capacity overflow),
`NavPvtConversion` (6 conversion cases: 3D / RTK-fix / RTK-float /
no-fix / UTC valid / UTC invalid), `UbxGpsDriver` (10 driver-level
cases including init w/ + w/o configure, ACK-timeout soft-failure,
NAV-PVT → GpsFix end-to-end, back-to-back frame parsing, unknown
message counting, checksum-failure counting, garbage-between-frames
resilience). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_ubx_gps.a` builds via `cmake --build build-arm`).
**R2.3 phase counter advances to 10/12 sessions closed** —
the **nav stack now has position + velocity** for the first time.
Remaining: calibration (R2.3.10), EKF parity (R2.3.11). Once those
two land the entire R2.3 phase closes. HIL parity deferred to
J-R2.3.11 (live ZED-F9P on Pixhawk 6X bench → SITL ULP compare).

**R2.3.5 closure (2026-05-17) — Sprint 2 closes 3/3 + dual-bus pattern**:
BMP388 dual-bus barometer landed — Bosch's flagship pressure sensor
that supports **both I²C and SPI** through one common register map.
With this driver Sprint 2 closes 3/3 (after ICM-45686 R2.3.2 and
BMI088 R2.3.3) and the **baro pair (ICP-201xx + BMP388) is complete**
— the baro voter has a real pair to choose between, mirroring the
existing IMU triplet (R2.3.1+R2.3.2+R2.3.3) and the mag pair
(R2.3.7a+R2.3.7b). The dual-bus architecture is JIHAD's first
silicon driver where the BSP picks the transport per board — the
abstract `IBmp388Bus` interface keeps the compensation +
bring-up logic bus-agnostic while `Bmp388I2cBus` and `Bmp388SpiBus`
own the per-transport quirks (slave-address handling for I²C, 1-byte
dummy skip on SPI reads per datasheet §5.4.1). **25/25 GTests PASS**
on host across 4 test fixtures (`Bmp388Pure` = 3 pure helpers,
`Bmp388I2cBus` = 2 I²C bus tests, `Bmp388SpiBus` = 2 SPI bus tests,
`Bmp388Driver` = 18 end-to-end). Test highlights: (a) Bosch
calibration-CRC over a known trim vector + driver rejection of bad
CRC; (b) integer-math compensation polynomial determinism (the
function is verbatim from Bosch BMP3 SensorAPI — testing against
synthetic calibration verifies stability, not absolute correctness
since that needs real NVM); (c) dual-bus parity — same inputs over
I²C and SPI buses produce identical compensated pressure +
temperature outputs within 1e-6 (the bus quirk is invisible to the
compensation pipeline); (d) status-gated sample path (DRDY bits
both 5 + 6 must be set before a sample is parsed); (e) end-to-end
sample_count + counter consistency across `sample_once()` and
`read()`. Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_bmp388.a` builds via `cmake --build build-arm`). The
PX4 SPI driver was upstream-marked "NOTE: untested!" and missing the
silicon dummy-byte handling — JIHAD's SPI bus implements the
documented dummy skip and host tests exercise the quirk via a
dedicated `MockSpi` that returns a sentinel dummy. SPI HIL
validation on a Pixhawk 6X bench deferred to J-R2.3.11. **Sprint 2
closes 3/3** and **R2.3 phase counter advances to 9/12 sessions
closed**. Remaining: UBX GPS (R2.3.4), calibration (R2.3.10), EKF
parity (R2.3.11).

**R2.3.9 closure (2026-05-17) — IMU voter wired to vendored drivers**:
The triple-IMU voter (`jihad::gnc::TripleImuVoter`) algorithm itself
was already landed in Sprint C; what was missing for the R2.3.9
acceptance gate was the wiring from the actual driver layer
(`hal::IIMU`) to the runtime layer (`runtime::IImuSource`) the voter
consumes. This session landed the missing piece: a `HalImuSource`
adapter that wraps any driver implementing the `hal::IIMU` interface
(ICM-42688P + ICM-45686 + BMI088 — every IMU driver landed in R2.3
satisfies this contract by construction) and exposes a
`runtime::IImuSource` to the nav task. Conversion handles: status
mapping (HalStatus::OK → `valid = true`, anything else → `valid =
false` so the voter excludes the channel via the existing
`OneStale` / `TwoFaulted` paths), timestamp propagation (driver
hardware timestamp when populated, falls back to a caller-supplied
clock callback otherwise), and gyro/accel `std::array<double,3>` →
Eigen `StoredVec3`. **13/13 GTests PASS** on host (8 adapter unit
tests + 5 integration tests with 3 `MockHalImu` + 3 `HalImuSource` +
the real `TripleImuVoter`). Integration scenarios verified: (a) 3
healthy IMUs → voter returns coordinate-wise median per axis; (b)
one outlier → median rejects without any voter logic change; (c) one
driver returns `BUS_ERROR` → adapter sets `valid=false`, voter
degrades to 2-of-3 mean; (d) all three return `DEVICE_ABSENT` →
voter emits `FaultCode::AllFaulted` with `num_valid=0`; (e) per-
adapter counters (`reads_ok` / `reads_failed`) track the voter's
exclusion decisions correctly across multiple cycles. Full host
ctest = **69/69 PASS** (no regressions to the 27 BMI088 tests, 21
ICM-45686 tests, 16 ICP-201xx tests, 20 IST8310 tests, 27 BMM150
tests, 16 MS4525DO tests, or the 14 ICM-42688P tests). The R2.3
phase counter advances to **8/12 sessions closed**. R2.3.9 is
explicitly NOT marked DAL-A ready — that requires the HIL parity
test (R2.3.11) and the live Pixhawk 6X bench validation.

**R2.3.3 closure (2026-05-17) — IMU triplet complete, R2.3.9 voter 3/3 actionable**:
BMI088 dual-chip IMU landed — Bosch's flagship 6-axis sensor with
**physically separate accelerometer + gyroscope dies** in one package
(different CS lines, different register spaces, different WHOAMI
values, different soft-reset opcodes). JIHAD merges them under one
`Bmi088Driver` that owns **two `ISpi` instances**, one per chip. With
this driver the IMU triplet closes: **InvenSense ICM-42688P + InvenSense
ICM-45686 + Bosch BMI088** — three chips from two vendors, exactly the
independence-of-failure-modes coverage DO-178C DAL-B asks for.
**27/27 GTests PASS** on host (`AccelMock` + `GyroMock` drive: probe
acceptance for both chips, BMI090L variant gating, wrong-chip-id
rejection, soft-reset magic-byte writes per chip, accel wake sequence
verification, range + ODR + bandwidth cookbook, init happy + dual
failure paths, engineering-unit conversion within ±1 LSB quantisation,
sample_count monotonic across dual reads, bus-error propagation per
chip, **SPI dummy-byte quirk** validated against AccelMock's quirk-
honouring protocol vs GyroMock's standard protocol, pure helpers
combine_le + accel_raw_to_ms2 + gyro_raw_to_rad_s, CS-assertion
discipline on both buses). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_bmi088.a` builds via `cmake --build build-arm`). The
accelerometer SPI dummy-byte quirk (datasheet §6.1.2) is the most
subtle silicon quirk landed in JIHAD so far — every accel read
transaction issues 2 extra clock bytes before the actual data. The
test suite verifies this by giving AccelMock a 1-byte dummy in its
read protocol and checking that register values round-trip correctly
through the driver. **Sprint 2 progress: 2/3** — ICM-45686 + BMI088
done; BMP388 (R2.3.5) remains. **R2.3.9 IMU voter is now 3/3
actionable** with full majority voting. HIL parity deferred to
J-R2.3.11.

**R2.3.2 closure (2026-05-17) — Sprint 2 opens**: Pixhawk 6X **primary
IMU** landed — InvenSense ICM-45686 (6-axis, ±32 g + ±4000 dps, 24 MHz
SPI). First Sprint-2 driver after the Sprint-1 I²C foundation. Uses
the shared `i_spi.hpp` HAL (no extension needed; same shape as R2.3.1
ICM-42688P). **21/21 GTests PASS** on host (`FakeIcm45686Bus` drives:
probe acceptance + WHOAMI rejection + zero-WHOAMI rejection; soft-reset
write to REG_MISC2 bit 1; reset wait happy + stuck-SRST timeout; wake
PWR_MGMT0 verification; configure ODR write + wedged-bus verify failure;
init happy + bad-WHOAMI + reset-stuck timeout; engineering-unit
conversion (1 g → 9.80665 m/s² within ±2 LSB quantisation, 100 dps →
1.745 rad/s, 35 °C round-trip); sample_count monotonic; bus-error
propagation; read-before-init guard; pure big-endian helper +
CS-assertion discipline). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_icm45686.a` builds via `cmake --build build-arm`).
**Architectural divergence from PX4** logged in PROVENANCE.md §4 row:
register polling (the R2.3.1 choice) instead of FIFO path — same
trade-off as ICM-42688P, FIFO upgrade is R2.3.2-ext when R2.6 lands
the DRDY wiring. The bring-up cookbook (REG_MISC2 SOFT_RST, PWR_MGMT0
wake, GYRO/ACCEL_CONFIG0 with ODR + range) is preserved verbatim.
**Sprint 2 progress: 1/3** — ICM-45686 done; BMI088 (R2.3.3) +
BMP388 (R2.3.5) remain. With ICM-42688P + ICM-45686 both live, the
**IMU voter (R2.3.9) is now 2/3 actionable**; BMI088 completes the
triplet. HIL parity deferred to J-R2.3.11.

**R2.3.7a closure (2026-05-17) — Sprint 1 4/4**: Internal-mag pair
landed — BMM150 (Bosch 3-axis low-power geomagnetic sensor, mounted
on the Pixhawk 6X FMU I²C bus, address 0x10). With this driver the
FMU now has **two independent magnetometer signal paths** (BMM150
internal + IST8310 external) that the triple-mag voter (R2.3.9) can
cross-check; without both, voting was reduced to "trust the only
sample we got". **27/27 GTests PASS** on host (`MockI2c` drives: 3
probe paths — happy + suspend-mode + bogus-chip-id; full register
cookbook verbatim against PX4 `_register_cfg[]`; configure
apply-and-verify; self-test 5×-retry policy; trim-block read with
zero-xyz1 rejection; init happy path + trim-failure rejection; sample
parse + compensation; data-ready-clear path; STATUS.Overflow
rejection; INT16-overflow sentinel; bus-error propagation; pure-
helper round-trips for combine_xy_int13 / combine_z_int15 /
combine_rhall_uint14; 3 compensation polynomials with overflow +
zero-rhall + zero-trim short-circuits; require_self_test_pass=true
init blocking). Cross-compiles cleanly to ARM Cortex-M7
(`libjihad_drv_bmm150.a` builds via `cmake --build build-arm`).
Bosch SensorAPI compensation polynomials (the BMM150's defining
feature — temperature-dependent Hall-resistance correction) are
preserved verbatim with all constants and edge-case guards. PX4's
"reluctantly proceed after 5 self-test failures" policy is exposed
as a `Bmm150Config::require_self_test_pass` flag so DAL-A use cases
can flip it on; default matches PX4 behaviour. **Sprint 1 closes
4/4** — the 4 simple I²C-side sensors (ICP-201xx baro, MS4525DO
pitot, IST8310 mag-ext, BMM150 mag-int) all have production drivers
backed by the shared `i_i2c.hpp` HAL surface. Sprint 2 (heavier
SPI-side and dual-bus drivers) opens with ICM-45686 / BMI088 /
BMP388. HIL parity for all four Sprint-1 drivers consolidated into
J-R2.3.11 (closed-loop EKF15 trajectory parity vs PX4 SITL).

**Activation rule**: each row above flips from "(pending)" to a real
date + reviewer name in the commit that lands the driver port.

---

## 5. Layer 2.3 — Tooling Fork (runtime-only, not in flight binary)

| Date | JIHAD artefact | PX4 tool | Mode | Notes |
|---|---|---|---|---|

---

## 6. Forbidden Categories (audit ledger)

The following PX4 paths are explicitly **out of scope**. Any future
attempt to import code from these areas must be rejected at PR review:

| Forbidden category | PX4 path | Reason |
|---|---|---|
| RTOS | `platforms/nuttx/`, `Nuttx/` | JIHAD chooses bare-metal or RT-PREEMPT (R2.6 decision) |
| Pub/sub bus | `src/lib/uORB/`, `msg/` | JIHAD pipeline is direct calls + algorithm registry |
| Comms protocol | `src/modules/mavlink/`, `mavlink/` | JIHAD uses FastAPI + Foxglove; tactical link is bespoke |
| Estimators | `src/modules/ekf2/`, `src/modules/local_position_estimator/` | JIHAD owns EKF15/EKF22 (943 GTests) |
| Controllers | `src/modules/mc_*`, `src/modules/fw_*`, `src/modules/vtol_*` | JIHAD owns autopilot stack (R3.3 LQR/MPC/INDI/Three-Loop) |
| Mixer | `src/lib/mixer_module/` | JIHAD has FinAllocator/TVCAllocator architecture |
| Mission/commander | `src/modules/commander/`, `src/modules/navigator/` | JIHAD audit chain + flight-authority + run-loop are bespoke |
| DAL-A code | (any) | DO-178C taint — DAL-A is JIHAD clean-room only (pyro and arming) |

A CI grep gate (planned for R2.3 opening) will fail any commit that
introduces a path matching `embedded/.*` and an `#include` from one of
the forbidden categories above.

---

## 7. Review & Audit Process

Before any commit lands a PX4-derived artefact:

1. The author opens this file and adds a row to the relevant section
   (2.1, 2.2, or 2.3).
2. The commit message includes `PX4-REF: <relative-path-to-PX4-file> @<SHA>` for every layer-2.1 reference.
3. For layer 2.2 (vendored fork), the BSD-3 header MUST be preserved in
   the JIHAD file alongside a JIHAD copyright + DAL banner.
4. If DAL ≥ B, an independent reviewer (not the author) signs the
   adaptation commit.
5. CI verifies (planned R2.3 opening): `embedded/drivers/**/*` files all
   carry both BSD-3 + JIHAD headers; pure JIHAD authorship under
   `embedded/boards/<id>/*` (board layer = layer 2.1) does NOT carry the
   BSD-3 header.

---

## 8. Glossary

- **Silicon datasheet equivalent**: a fact about the chip (pin number,
  register address) that JIHAD would have to discover from STMicro's
  RM0433 by hand if the PX4 file did not exist. PX4 distilled the
  search; the underlying fact belongs to STMicro's silicon, not PX4's
  code.
- **Vendored fork**: a copy of a PX4 file with BSD-3 header preserved.
  JIHAD modifies it but does not re-derive the register sequence.
- **Adaptation commit**: the commit that turns the verbatim PX4 file
  into a JIHAD-style file (HAL types, Eigen, RT scheduler).
- **Clean room**: implementation written without reading any reference;
  required for DAL-A artefacts (pyro and signed bootloader overlay).

---

## 9. References

- `docs/system/PX4_LEVERAGE.md` v2 — leverage policy and per-asset
  decision gate.
- `docs/system/BOARD_DECISION.md` v2 — Pixhawk 6X adoption rationale.
- `PENDING_PLAN.md` §9A — historical PX4 reference policy (v0).
- `.windsurfrules` Rule 2 — Hardware-First for flight code.

---
