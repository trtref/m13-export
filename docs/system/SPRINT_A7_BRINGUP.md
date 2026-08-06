# Sprint A.7 — Pixhawk 6X / MicoAir H743 Bring-up Checklist

> **Status**: archived/superseded — drafted 2026-05-21 and retained only as historical bench evidence. **Do not execute this flashing checklist against the current Phase-0B image.** The former boot orchestrator and scheduler chain were removed; current flight boot recognizes contained JEXE v2 only to halt fail-closed and cannot begin flight execution until the replacement event authority is implemented.
> **Authority**: AGENTS.md §1 Rules #2 (hardware-first), #4 (full-stack), #11 (doc-as-code), #15 (root-cause), #16 (runtime reach).
> **Scope**: this document records **what is software-ready today** and the **exact hardware steps** to convert the existing `.elf` artefacts into measured silicon results. It does NOT claim HIL completion until a co-signed log lives at `docs/system/wcet_baselines/pixhawk_6x_passthrough_1ms.json`.
>
> **What this document is**: a single piece of paper an operator can take to the bench. No mock, no hand-wave.
> **What this document is NOT**: a Rule #2 violation. We do **not** declare flight-ready before the bench.

---

## 0. Pre-flight (software-only — already complete)

The session that wrote this file confirmed:

| Artefact | Location | Status |
|---|---|---|
| Pixhawk 6X firmware | `build/firmware/pixhawk-6x/jihad_firmware.elf` (~278 KB total, 207 KB FLASH) | ✅ links, boot symbols verified |
| MicoAir H743 firmware | `build/firmware/micoair-h743/jihad_firmware.elf` (~269 KB total, 200 KB FLASH) | ✅ links, boot symbols verified |
| Host WCET baseline | `docs/system/wcet_baselines/host_x86_64_passthrough_1ms.json` | ✅ mean 3.2 µs, p99 4.6 µs, 0 misses |
| GNC closed-loop fix | `core_cpp/include/jihad/sim/closed_loop_runner.hpp` + `core_cpp/src/gnc/navigation.cpp` (J-R7.6.6) | ✅ 20/20 tests, three-loop autopilot inner loop closed |
| Host integration tests (MicoAir BSP) | `embedded/build-micoair-host/boards/micoair-h743/tests/test_micoair_boot_integration` | ✅ 9/9 |
| Host integration tests (Pixhawk BSP) | as before | ✅ |

At the date of this historical checklist, the former `Reset_Handler → main → enable_fpu → board_init → flight_systems_init → make_freertos_scheduler → register_flight_tasks → start` chain was assembled. That statement is not current architecture: `flight_systems_init` and the old activation chain are gone, and Phase 0B intentionally halts before scheduler startup.

---

## 1. Bench inventory (Rule #2 — no flight without real drivers)

The hardware required is already procured (per `PENDING_PLAN.md §0` and `HARDWARE_MASTER_PLAN.md v1.14 §3`):

| Item | Count | Cost (sunk) | Used by |
|---|---|---|---|
| Holybro Pixhawk 6X | 2 | $1,200 | primary target |
| MicoAir H743 | 1 | $200 | secondary target |
| STLINK-V3MINI (SWD + VCP) | 1 | $40 | flashing + SWO trace |
| Saleae Logic Pro 8 | 1 | (≈ $800) | logic analyzer for J-R2.6.2 jitter |
| USB-C / micro-USB cables | 4 | — | host ↔ probe + host ↔ board |
| PSU (bench, 5–12 V) | 1 | — | board power |
| GND continuity probe | 1 | — | cabling sanity |

**No procurement required for first cold-boot.** The minimum bring-up needs only the Pixhawk 6X, an STLINK-V3MINI, a USB cable, and an oscilloscope (any 4-channel ≥ 100 MHz) to confirm the LED toggles. Logic analyzer comes later, in J-R2.6.2.

---

## 2. Step-by-step procedure

### Phase 2.1 — Bench wiring (≈ 30 min)

1. **Power off everything.**
2. Connect STLINK-V3MINI:
   - SWCLK → Pixhawk 6X DEBUG_PIN[2]
   - SWDIO → Pixhawk 6X DEBUG_PIN[3]
   - GND  → Pixhawk 6X DEBUG_PIN[1]
   - VTREF → Pixhawk 6X DEBUG_PIN[5] (3.3 V — DO NOT FEED 5 V)
3. Connect Pixhawk 6X USB-C to host (the on-board CDC port — separate from the probe; used for VCP later).
4. Connect bench PSU to Pixhawk POWER1 (do NOT power up yet — verify polarity first).
5. Continuity check: GND on probe ↔ GND on PSU. Resistance ≤ 1 Ω.

> **Stop condition**: any continuity reading > 1 Ω or any visible damage → halt, write incident note, do not power up. Treat as Rule #13 fail-loud.

### Phase 2.2 — First cold-boot scope trace (≈ 15 min)

The Pixhawk 6X ships with the **vendor PX4 bootloader** at `0x08000000`. We do NOT erase it. Our firmware loads into the application region at `0x08020000` (the 128 KB bootloader region is `PX4_BOOTLDR` per `embedded/boards/pixhawk-6x/linker.ld`).

1. Power on the PSU.
2. Scope channel 1 on `+3V3` rail (POWER pin reference). Trigger on rising edge.
3. Scope channel 2 on `BOOT0` pin. Verify it stays low (so the boot ROM jumps to PX4 bootloader, NOT system DFU).
4. Capture single-shot, ≥ 100 ms timebase.
5. Confirm `+3V3` reaches > 3.2 V within 50 ms of `VBUS` rising. If not → power-budget bug, halt.

**Pass criterion**: clean cold-boot trace, no oscillation, no brown-out. Save the CSV / image as `docs/system/wcet_baselines/pixhawk_6x_coldboot.csv` (or `.png`).

### Phase 2.3 — Flash the firmware (≈ 10 min)

The PX4 bootloader speaks the `px_uploader.py` protocol over USB-CDC. The tree includes the same uploader that PX4 ships:

```bash
# From repo root:
python3 <px4-vendor>/PX4-Autopilot/Tools/px_uploader.py \
        --port /dev/ttyACM0 \
        build/firmware/pixhawk-6x/jihad_firmware.bin
```

**Or** via STLINK directly (faster for development; bypasses bootloader CRC check):

```bash
sudo apt install stlink-tools     # one-time
st-flash --reset write build/firmware/pixhawk-6x/jihad_firmware.bin 0x08020000
```

**Pass criterion**: upload completes without CRC error. The board re-boots automatically.

### Phase 2.4 — LED at 1 Hz via DWT counter (the J-R2.2.6 acceptance)

This acceptance step described the retired boot chain and is **not currently runnable**. The Phase-0B image must halt at the contained-schema boundary; an LED/task-scheduler acceptance is valid only after the replacement event authority and boot activation path are reviewed and restored under a new checklist.

The health task at 10 Hz drives the user LED (per `embedded/runtime/flight_tasks.cpp` — confirm before connecting scope which GPIO it toggles for the active board; this is per-board policy declared in `board_init.cpp`).

1. Scope a channel on the user LED (Pixhawk 6X: STATUS LED, route per `embedded/boards/pixhawk-6x/pin_map.hpp`).
2. Time the period.

**Pass criterion (Sprint A.7 J-R2.2.6)**:
- LED toggles with **period = 1.0 s ± 1 ms** measured over ≥ 30 cycles.
- The `1 ms ± 1 µs` claim is for the EKF tick, not the LED — that comes in J-R2.6.2.

If LED stays on / off / random:
- For historical binaries only, the old diagnosis broke at `flight_systems_init`. Current binaries must be diagnosed at the package containment status/breakpoint named by `embedded/firmware/main.cpp`; do not infer flight readiness from the old `BootStatus`.
- Most common cause (per host integration tests): brown-out detected by `Stm32H7FaultDumpDriver`. Read the BBSRAM crash dump address listed in `boards/pixhawk-6x/docs/PIN_REASONING.md`.

### Phase 2.5 — VCP heartbeat read-back (≈ 10 min)

The firmware emits a heartbeat over USART2 (default per `flight_tasks.cpp::TelemetryTask`). On host:

```bash
sudo apt install picocom
picocom -b 921600 /dev/ttyUSB0
```

**Pass criterion**: ASCII heartbeat lines arrive at 50 Hz, monotonically increasing tick counter. Each line should declare `JIHAD-FW-J15.4` (matches `kFirmwareBuildTag` in `embedded/firmware/main.cpp:39`).

---

## 3. WCET measurement (J-R2.6.2 — after J-R2.2.6 passes)

The on-target counterpart of `test_closed_loop_wcet_baseline` lives in the FreeRTOS `traceTASK_SWITCHED_IN/OUT` hooks wired in `embedded/rt/freertos/wcet_trace.cpp` (Sprint A.4, ✅ closed on host). On silicon, the DWT cycle counter (`embedded/platform/stm32/dwt.cpp`) provides per-task µs resolution.

### Phase 3.1 — Procedure

1. Confirm Phase 2 (LED at 1 Hz) passes — otherwise WCET numbers are meaningless.
2. Connect Saleae Logic Pro 8 to:
   - Channel 0: TIM-output pin used by `nav` task entry (defined in `flight_tasks.cpp` — emits a GPIO pulse on entry/exit for trace).
   - Channel 1: same for `control`.
   - Channel 2: same for `telemetry`.
   - Channel 3: same for `health`.
3. Capture ≥ 60 seconds at 1 MS/s.
4. Run `tools/wcet_extract_from_saleae.py` (writeup pending) to convert the .sal file into the same JSON schema as the host baseline.
5. Save as `docs/system/wcet_baselines/pixhawk_6x_passthrough_1ms.json`.

### Phase 3.2 — Pass criteria (per SR-TIM-002)

| Field | Threshold | Source |
|---|---|---|
| `mean_us` (control task @ 250 Hz) | ≤ 100 µs | SR-TIM-002 |
| `p99_us` (control task) | ≤ 100 µs | SR-TIM-002 |
| `deadline_misses` over 60 s | 0 | SR-TIM-002 |
| Host baseline subtraction | `silicon_overhead = pixhawk_p99 - host_p99` | this doc |

If `pixhawk_p99 > 100 µs`:
- DO NOT fly. Open `J-R2.6.1-followup` with the offending histogram.
- The fallback per `EMBEDDED_RUNTIME_PLAN.md §6.1` is bare-metal scheduler (option D, ~80–150 h). Document the spike's root cause first (Rule #15) — likely candidates: malloc on hot path (HeapGuard should have caught), interrupt storm, DMA contention.

---

## 4. What this checklist does NOT do

Per Rule #2 and Rule #15:

- ❌ **Does NOT** declare the firmware "flight ready". Flight authority requires DAL-A reviewer sign-off + 3 progressive flights + cert package (R2.10).
- ❌ **Does NOT** measure flight environment effects (vibration, EMI, thermal). Those are R5 bench campaigns.
- ❌ **Does NOT** validate the sensor stack — driver HIL is R2.4-Backends (P3.2 in PENDING_PLAN).
- ❌ **Does NOT** substitute for the logic-analyzer external timing capture (J-R2.6.2 / A.8 — separate session, separate artefact).
- ❌ **Does NOT** validate MicoAir on hardware — that is a follow-up session reusing this same procedure with `-DJIHAD_BOARD=micoair-h743`. The MicoAir `.elf` is build-verified but never flashed in this session.

---

## 5. Companion session traceability

| Software item closed this companion session | Reference |
|---|---|
| `to_gnc_snapshot()` body-frame accel surface | `core_cpp/include/jihad/sim/closed_loop_runner.hpp` |
| TruthNavigation propagates `accel_body` | `core_cpp/src/gnc/navigation.cpp` |
| 20/20 GTest on `ClosedLoopRunner` | `core_cpp/tests/test_closed_loop_runner.cpp` |
| Host WCET baseline (5000 ticks, 1 ms dt) | `core_cpp/tests/test_closed_loop_wcet_baseline.cpp` + `docs/system/wcet_baselines/host_x86_64_passthrough_1ms.json` |
| MicoAir `.elf` build | `build/firmware/micoair-h743/jihad_firmware.elf` |
| MicoAir host integration | `embedded/build-micoair-host/.../test_micoair_boot_integration` (9/9) |
| SRs added | `SR-CTL-TB-008` + `SR-RT-WCET-BASELINE-001` |

---

## 6. Sign-off

When all phases pass:

- [ ] Author: ___________________ (initial each phase row)
- [ ] Witness: __________________ (must be present for Phase 2.2 power-up)
- [ ] DAL-B reviewer (for cert traceability): ___________________
- [ ] Date / time / location: ___________________
- [ ] Bench log written to `docs/system/bench_logs/<date>_pixhawk_6x_bringup.md`
- [ ] `PROGRESS.md` updated per Rule #11
- [ ] `PENDING_PLAN.md` row `J-R2.2.6` flipped to ✅
