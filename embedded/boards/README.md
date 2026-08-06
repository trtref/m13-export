# JIHAD — Board Definition Tree

> **Status**: v0 scaffold (2026-05-08) — opened under J-R2.1.1.
> **Purpose**: Every physical flight computer is described here, **not** via `PlatformId` enums, **not** via hardcoded pin maps in driver source files.
> **Rule (per `.windsurfrules` القاعدة الثانية)**: Any `-DJIHAD_BOARD=<id>` passed to the cross-compile toolchain must point to a directory under this tree. Anything else is a build error.

---

## 1. Why `boards/` exists

Before R2, JIHAD had `PlatformId::STM32_H7` / `PlatformId::LINUX` / etc. as the sole granularity of "what is this binary running on". That was sufficient while every stub returned `DEVICE_ABSENT`, but it cannot support:

- **Two different COTS boards** sharing the same MCU family (e.g. Pixhawk 6X vs MicoAir H743).
- **A COTS board** (Pixhawk 6X) with a different pinout from another, **on the same MCU class**.
- **DAL-A traceability**: MCDC coverage for the pyro state machine must be measured on the board that will fly, not on "any H7".

This tree solves that by making **every flight binary a function of the board manifest**, not of MCU enum values.

---

## 2. Directory contract

Each board directory under `embedded/boards/<board-id>/` **must** contain:

```
<board-id>/
├── board.yaml          # manifest: MCU, clock, sensors, pyro channels, power, pin map
├── pin_map.hpp         # auto-generated from board.yaml (do not hand-edit)
├── linker.ld           # board-specific memory map (FLASH, RAM, DTCM, AXI)
├── startup.S           # board-specific vector table + Reset_Handler
├── clock_init.cpp      # HSE/HSI → PLL → SYSCLK configuration
├── board_init.cpp      # board-specific peripheral bring-up (after clock)
├── default.bsp         # which driver impl to wire to which HAL interface
├── CMakeLists.txt      # adds these files to the board target
└── docs/
    ├── BOARD_SPEC.md       # public-facing board description
    ├── PIN_REASONING.md    # why this pin was chosen (rationale, alt options)
    └── PCB_REV.md          # if custom: PCB revision history
```

**Required**: every file above. A board without `board.yaml` is not a board — it is a mistake.

---

## 3. `board.yaml` schema (v1; schema ID v1.1.0)

Every board manifest is validated against the JSON Schema in `embedded/boards/_schema/board_v1.yaml`. Additions to the schema require a schema-version bump and a migration note for existing boards.

Schema ID v1.1.0 adds optional `power.monitors[].shunt_ohms` and
`power.monitors[].measurement_full_scale_a` fields. Existing v1 manifests need
no migration; the full-scale field is an ADC conversion setting and must not be
used as a continuous-current limit for a rail, connector, shunt, or switch. It
also admits explicit onboard Ethernet PHY/RMII facts and external serial-port
routing/ownership facts under `communications`; these fields are optional.

### 3.1 Top-level structure

```yaml
schema_version: 1
board_id: pixhawk-6x               # matches directory name
display_name: "Holybro Pixhawk 6X (FMUv6X)"
dal_target: B                       # highest DAL for which this board is certifiable
status: draft                       # draft | prototyped | validated | flight-certified | retired

# ─────────────────────────────────────────────────────────────────────
mcu:
  family: stm32h7
  part_number: STM32H743VIT6
  core: cortex-m7
  fpu: single-precision             # "none" | "single-precision" | "double-precision"
  flash_kb: 2048
  sram_kb: 1024
  dtcm_kb: 128
  itcm_kb: 64
  axi_ram_kb: 512
  sysclk_hz: 480000000

# ─────────────────────────────────────────────────────────────────────
clock_tree:
  source: HSE                       # "HSE" | "HSI" | "CSI"
  source_hz: 25000000               # crystal frequency for HSE
  pll:
    m: 5
    n: 192
    p: 2
    q: 4
    r: 2
  peripheral_dividers:
    ahb: 2
    apb1: 2
    apb2: 2
    apb3: 2
    apb4: 2

# ─────────────────────────────────────────────────────────────────────
memory_map:
  flash:
    origin: 0x08000000
    length_kb: 2048
  ram:
    origin: 0x24000000
    length_kb: 512
  dtcm:
    origin: 0x20000000
    length_kb: 128

# ─────────────────────────────────────────────────────────────────────
bootloader:
  kind: dfu-usb                     # dfu-usb | dfu-uart | jtag-only

# ─────────────────────────────────────────────────────────────────────
watchdogs:
  iwdg_timeout_ms: 200
  wwdg_window_ms: 50

# ─────────────────────────────────────────────────────────────────────
sensors:
  imu_primary:
    part: ICM-42688-P
    bus: spi
    cs_pin: PB12
    drdy_pin: PE4
    sample_rate_hz: 1000
  imu_redundant:
    - part: ICM-42688-P
      bus: spi
      cs_pin: PB13
      drdy_pin: PE5
    - part: BMI088
      bus: spi
      cs_pin: PB14
      drdy_pin: PE6
  gps:
    part: ZED-F9P
    bus: uart7
    update_rate_hz: 10
  baro:
    part: BMP390
    bus: i2c4
    addr: 0x76
    rate_hz: 50
  mag:
    part: RM3100
    bus: spi
    cs_pin: PA15
    rate_hz: 100
  pitot:
    part: MS4525DO
    bus: i2c4
    addr: 0x28

# ─────────────────────────────────────────────────────────────────────
actuators:
  servos:
    bus: fdcan1
    bitrate_bps: 1000000
    channels: 4
    max_deflection_deg: 15
    max_rate_dps: 200
  pyro:                             # DAL A — validated by SR-DRV-007
    channels: 4
    driver: irf7416-mosfet
    continuity_sense: ina226
    arm_switch_pin: PD10            # physical arm switch
    double_vote_pin: PD11           # GPIO double-vote with arm switch

# ─────────────────────────────────────────────────────────────────────
power:
  voltage_nominal_v: 16.8           # 4S Li-ion
  voltage_min_v: 13.2
  voltage_max_v: 17.4
  brownout_threshold_v: 12.0
  monitors:                         # INA226 × 4 per BOM
    - rail: 3v3
      ina226_addr: 0x40
      shunt_ohms: 0.002
      measurement_full_scale_a: 30.0
    - rail: 5v
      ina226_addr: 0x41
    - rail: servo
      ina226_addr: 0x44
    - rail: pyro
      ina226_addr: 0x45
  bms:
    part: BQ40Z80

# ─────────────────────────────────────────────────────────────────────
storage:
  config_fram:
    part: MB85RC256V
    bus: spi
    cs_pin: PA4
    size_kb: 32
  flight_log_sd:
    bus: sdmmc1
    min_speed_mb_s: 10

# ─────────────────────────────────────────────────────────────────────
capabilities:                       # consumed by AlgorithmRegistry (R3.2)
  - fins
  - triple_imu
  - pyro
  - canopen_servos
  - fdcan
  - gps_rtk

# ─────────────────────────────────────────────────────────────────────
supply_chain_ref: docs/system/SUPPLY_CHAIN.md
```

### 3.2 Required vs optional top-level keys

| Key | Required? | Rationale |
|---|---|---|
| `schema_version`, `board_id`, `mcu`, `clock_tree`, `memory_map` | **Yes** | Build cannot proceed without them. |
| `bootloader`, `watchdogs` | **Yes** for any flight-capable board | DAL requirements. |
| `sensors`, `actuators`, `power`, `storage` | **Yes** for flight boards | Mission capability definition. |
| `sensors` | **No** for bring-up boards (NUCLEO dev) | NUCLEO has no sensors on-board; external breakouts are configured at runtime. |
| `capabilities` | **Yes** | R3.2 Algorithm Registry filters UI options by board capabilities. |

### 3.3 Who writes / who maintains

| File | Author | Reviewer | DAL |
|---|---|---|---|
| `board.yaml` | HW-L | Q-L | B |
| `pin_map.hpp` | auto-generated | — | B (inherits) |
| `linker.ld` | HW-L + GNC-L | Q-L | B |
| `startup.S` | HW-L + GNC-L | Q-L | A (on flight boards) |
| `clock_init.cpp` | HW-L | Q-L | B |
| `board_init.cpp` | GNC-L | HW-L | B |
| `default.bsp` | GNC-L | HW-L | B |

Manual hand-edits to `pin_map.hpp` are **blocked** by CI (it regenerates from `board.yaml` and fails if they differ).

---

## 4. Known boards

| Board ID | Purpose | Status (board.yaml) | First session |
|---|---|---|---|
| **`pixhawk-6x`** | Primary flight board (Holybro Pixhawk 6X FMUv6X) | 🟡 prototyped | J-R2.7.1 |
| **`micoair-h743`** | Secondary flight board (MicoAir H743) | 🟡 prototyped | J-R2.7.1 |
| **`badr3-h753`** | Custom in-house board (OC753RS-Badr3All; H753 @ 400 MHz, FM25V05 FRAM, LAN8742) | 🟡 draft | J-R2.1-BADR3 |

<!-- J-FIX-AUDIT-2026-06-29 (Rule #38): Status column now mirrors board.yaml
     verbatim. pixhawk-6x + micoair-h743 are `prototyped` (COTS hardware, but
     JIHAD BSP is not production until driver coverage >=80% + HIL) — NOT
     `production`. jetson-orin is a PLANNED linux-class board (AGENTS.md §6.1
     layout) with no embedded/boards/jetson-orin/ on disk yet, so it is NOT
     listed here. 3 boards on disk. -->


---

## 5. Build selection

```bash
# Pixhawk 6X flight target
cmake -S embedded -B embedded/build-pixhawk \
      -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake \
      -DJIHAD_BOARD=pixhawk-6x

# MicoAir H743 flight target
cmake -S embedded -B embedded/build-micoair \
      -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake \
      -DJIHAD_BOARD=micoair-h743

# Badr3 H753 flight target (custom, draft)
cmake -S embedded -B embedded/build-badr3 \
      -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake \
      -DJIHAD_BOARD=badr3-h753

# Host tests (no board, mocks only)
cmake -S embedded -B embedded/build-host
```

Passing no `JIHAD_BOARD` **is** a supported configuration for host tests, which run against `mock/` HAL and never produce a flight binary.

---

## 6. What this tree replaces

Before R2.1:

- `embedded/stm32/stm32_hal_factory.cpp` was the sole dispatcher for any STM32 target.
- `embedded/firmware/{linker.ld, startup.S}` was generic H7.
- Pin assignments lived as hardcoded constants inside driver source.

After R2.1:

- `embedded/stm32/stm32_hal_factory.cpp` becomes a **thin shim** that reads the board manifest and delegates to `boards/<id>/board_init.cpp`.
- The generic `linker.ld` / `startup.S` are deprecated; each board owns its own.
- Pin assignments live in `board.yaml` and are consumed via the auto-generated `pin_map.hpp`.

Migration tooling is in `tools/board_migrate.py` (J-R2.1.5) which processes legacy code into the new tree.

---

## 7. Open work

- [ ] J-R2.1.3: `embedded/CMakeLists.txt` branches on `JIHAD_BOARD`.
- [ ] J-R2.1.4: `embedded/cmake/arm-none-eabi.cmake` reads board manifest.
- [ ] J-R2.1.5: `tools/board_migrate.py` legacy-to-board migration.
- [ ] J-R2.1.6: Unit tests for the `board.yaml` schema validator.
