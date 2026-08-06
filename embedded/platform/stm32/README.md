# JIHAD Platform — STM32 Reliability Primitives (Sprint B Foundation)

> **Status**: Sprint B Software Foundation — DAL A — host-tested.
> **Provenance**: Algorithms + register definitions adapted from
> `PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/src/{stm32h7,armv7-m}/`
> + STM32H7 Reference Manual (RM0433). JIHAD-authored implementation,
> Apache-2.0. See `docs/system/PX4_LEVERAGE.md` §2.1 row 5.

## Why this tree exists

Three DAL-A primitives the rest of the flight code presumes to exist:

| Module | Without it | DAL | SR |
|---|---|---|---|
| **IWDG** (Independent Watchdog) | Any hang in flight → loss of vehicle | A | SR-HW-WDG-001 |
| **MPU** (Memory Protection Unit) | Stack overflow → silent corruption → undetected wrong actuator command | A | SR-MPU-001 |
| **Fault Dump** (HardFault/BusFault/UsageFault/MemManage handlers) | Crash without forensics → impossible to debug post-flight | A | SR-FAULT-001 |

Per User Rule #2 (Hardware-First for Flight Code), **none of the 4 already
software-closed drivers (ICM-42688P / XQPOWER / L431 PUI / STM32 GPIO Group)
can be called "flight-ready" until these three primitives close on the
target board**. This tree closes them at the software layer; HIL bring-up
remains as Sprint A.7 / J-R2.7.

## Design contract — host-testable LOGIC, cross-buildable MMIO

Each module ships **two** code paths:

1. **Pure-C++17 LOGIC** — register-value calculation, encoding, validation,
   classification. No MMIO. Compiles + runs on host. Exhaustively
   GTest-covered.

2. **MMIO-bound DRIVER** — wraps the LOGIC in a class that calls the real
   peripheral registers behind `JIHAD_HAL_STM32` + `JIHAD_BOARD` guards.
   On host build, the driver accepts injected `RegWriter` / `RegReader`
   functors so tests can mock the MMIO surface.

This pattern matches the existing ICM-42688P driver design
(`embedded/drivers/imu/icm42688p/`) and keeps the Rule #2 audit clear:
LOGIC has GTest evidence on host; MMIO needs HIL parity.

## Layout

```
embedded/platform/stm32/
├── README.md                            ← this file
├── CMakeLists.txt                       ← jihad_plat_stm32_iwdg / _mpu / _fault static libs
├── include/jihad/platform/stm32/
│   ├── iwdg.hpp                         ← IWDG header — public surface
│   ├── mpu.hpp                          ← MPU header — public surface
│   └── fault_dump.hpp                   ← FaultDump header — public surface
├── iwdg.cpp                             ← IWDG implementation (PR/RLR calc + driver class)
├── mpu.cpp                              ← MPU implementation (RBAR/RASR encoding + driver class)
├── fault_dump.cpp                       ← FaultDump (Cortex-M frame capture + classification)
└── tests/
    ├── CMakeLists.txt
    ├── test_iwdg.cpp                    ← reload calc / refresh / config validation
    ├── test_mpu.cpp                     ← region encoding / alignment / overlap detection
    └── test_fault_dump.cpp              ← capture / classify / CRC / persistence round-trip
```

## STM32H7 IWDG quick reference

* Clock source: **LSI** (Low-Speed Internal RC), nominal **32 kHz**
  (datasheet range 30 – 34 kHz, drift compensated by application).
* Prescaler: `/4`, `/8`, `/16`, `/32`, `/64`, `/128`, `/256`.
* Reload counter: 12-bit (0 – 4095).
* Timeout formula:
  ```
  T = (RLR + 1) × prescaler / f_LSI
  ```
* Range with f_LSI = 32 kHz:
  * minimum (PR=DIV4, RLR=0):    125 µs
  * maximum (PR=DIV256, RLR=4095): 32.768 s
* Key register sequence:
  ```
  IWDG_KR = 0x5555    // unlock PR + RLR for write
  IWDG_PR = prescaler-bits  // 0=DIV4, 1=DIV8, ..., 6=DIV256
  IWDG_RLR = reload   // 0..4095
  IWDG_KR = 0xCCCC    // start (one-way — cannot be disabled)
  IWDG_KR = 0xAAAA    // refresh (call before timeout each cycle)
  ```

Once started, the IWDG cannot be disabled until reset — this is
intentional: the watchdog must survive every software fault.

## STM32 Cortex-M7 MPU quick reference

* 8 configurable regions (M7 supports 16 architecturally; H7 implements
  the 8-region subset).
* Per-region size: power-of-two from 32 B to 4 GB.
* Per-region base: aligned to size (≥ 32 B alignment for the smallest).
* Access permissions (AP field): NoAccess / PrivRW / PrivRWUserRO /
  FullRW / PrivRO / FullRO.
* XN bit: instruction execution disable (data regions get XN=1).
* Subregion disable (SRD): 8-bit bitmask — split a region into 8 equal
  sub-regions and disable any subset.

Standard JIHAD layout (the "default 4-region map"):

| # | Range | Size | Perms | XN | Purpose |
|---|---|---|---|---|---|
| 0 | `0x08000000`+ | flash size | FullRO | 0 (exec) | Flight code (read-only, executable) |
| 1 | `0x24000000`+ | AXI SRAM | FullRW | 1 | Heap + globals |
| 2 | top-of-stack | 256 B | NoAccess | 1 | Stack-overflow guard band |
| 3 | `0x40000000` – `0x5FFFFFFF` | 512 MB | FullRW | 1 | Peripherals |

## Cortex-M Fault Dump quick reference

The Cortex-M auto-stacks **8 words** on any exception entry:
`R0, R1, R2, R3, R12, LR, PC, xPSR` — at MSP (kernel mode) or PSP
(thread mode) per the `EXC_RETURN` value in LR.

JIHAD captures:

* The 8 auto-stacked registers (`FaultStackedFrame`).
* The 4 fault-status registers at `0xE000ED28..0xE000ED38`:
  `CFSR` (which decomposes into `MMFSR`, `BFSR`, `UFSR`),
  `HFSR`, `MMFAR`, `BFAR`.
* `MSP`, `PSP`.
* Wall-clock timestamp + build SHA + a CRC32 over the whole record.

The dump structure is POD, fixed-size, 32-bit aligned, suitable for
direct memcpy into:
* Backup SRAM (BBSRAM, ≤ 4 kB on H7) — survives warm reset.
* External flash sector — survives cold reset (post-recovery analysis).
* A serial line during ground test (formatted by `format_dump()`).

Classification (`classify_fault`) inspects HFSR + CFSR and returns:
* `HardFault` — escalated fault without configurable sub-cause.
* `BusFault` — bus access error (precise / imprecise / vector table /
  unstacking).
* `UsageFault` — instruction error (undefined / invalid state / no
  coprocessor / unaligned / div-by-zero).
* `MemManage` — MPU permission violation or stacking error.

## Verification status

| Module | LOGIC GTest | MMIO HIL | Reviewer | Status |
|---|---|---|---|---|
| IWDG | ✅ Sprint B (host) | ⏳ Sprint A.7 (Pixhawk H753) | ⏳ DAL A reviewer | software-closed |
| MPU | ✅ Sprint B (host) | ⏳ Sprint A.7 | ⏳ DAL A reviewer | software-closed |
| FaultDump | ✅ Sprint B (host) | ⏳ Sprint A.7 + crash-injection | ⏳ DAL A reviewer | software-closed |

> Sprint B closes the **software** verification level. Per User Rule #2,
> these become flight-ready only after HIL bring-up + DAL-A reviewer
> sign-off (A.7 + R3.10.1 reviewer ack).
