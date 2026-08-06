# mPilot H753 — m13 hardware-preflight evidence

## Scope and verdict

- Board: `board/mpilot-h753`, STM32H753IIK6, RC06 carrier.
- Physical unit UID: `360039000751333034383239`.
- Probe: ST-LINK/V2, serial `3E003200172D363637365744`, direct SWD.
- Result: **PASS** for the board-only `hardware_preflight` image.
- Measurement time: `2026-08-04T03:51:28.109107Z`.
- Durable evidence ID: `adddccec-2ec6-4274-b608-f9b83440e2c3`.

This run proves that the identified physical MCU booted the m13 preflight
image, completed its memory and peripheral initialization checks, and
communicated with all eight fixed onboard devices through the board's real
sensor buses. It does not claim closed-loop HIL, external-device validation,
or flight-firmware readiness.

## Artifact and readback binding

- Configuration: `e542b033-fd1f-420e-ada7-12af23a4ac13`, version `2`.
- Build audit: `audit-000526`.
- Artifact role: `hardware_preflight`.
- Compiler: `arm-none-eabi-gcc 10.3.1` for `stm32h7`.
- Firmware bytes written: `104052`.
- Built artifact SHA-256:
  `de5b236bc542d49ba156e43c434a165c8b1218c29050177bccf7aca3565882d3`.
- Physical flash readback SHA-256:
  `de5b236bc542d49ba156e43c434a165c8b1218c29050177bccf7aca3565882d3`.
- ELF SHA-256:
  `7c771c1c9fcaab4f6e0fbbc51636c8a2f710747d215639d1de05b14f59553191`.
- Signed build manifest:
  `data/builds/audit-000526/firmware.bin.sig`.

The exact artifact/readback match prevents a different image from being
credited with this physical result. The server persisted the signed evidence
in `py_glue/m13_py/server/hardware_configurations.db` with payload SHA-256
`4291cd424c717730274bea2aa8673ea117f76c46ee054a97837de9f93a4d959b`.

## Target result

- Processor identity:
  `stm32h75x-dev:0x450-rev:0x2003-cortex-m7:0xc27-uid:360039000751333034383239`.
- Target overall status: `PASS` (`1`).
- Memory self-test: `PASS`.
- Peripheral bring-up status: `OK` (`0`).
- Measurement source: `physical_sensor_bus`.

| Fixed device | Driver-verified identity | Result |
| --- | --- | --- |
| BMP388 barometer | `CHIP_ID` | ready, one sample |
| FM25V05 configuration FRAM | `FUNCTIONAL_PROBE` | ready, one sample |
| LINS688BF primary IMU | `PROD_ID` | ready, one sample |
| ICM45686 redundant IMU 0 | `WHO_AM_I` | ready, one sample |
| IIM42652 redundant IMU 1 | `WHO_AM_I` | ready, one sample |
| BMM150 magnetometer | `CHIP_ID` | ready, one sample |
| INA228 power monitor PM1 | `DEVICE_ID` | ready, one sample |
| INA228 power monitor PM2 | `DEVICE_ID` | ready, one sample |

Every row completed in one probe attempt with `fault_code: none`.

## Root cause closed by this run

The final failing device was the SPI3 LINS688BF. SWD register inspection
showed that the STM32H7 SPI peripheral retained `CTSIZE=1` and never produced
`RXP` because m13 enabled `SPE` before programming `CR2.TSIZE`. The STM32H7
vendor HAL programs `TSIZE` while `SPE` is disabled, then enables `SPE`, then
starts the transfer. Applying that exact ordering returned the real LINS688BF
product ID on the physical board; the same sequence is now enforced by the
driver contract tests.

The earlier startup defect was also closed: D2 SRAM clocks are enabled before
the C runtime uses the preflight mailbox, so the report survives for SWD
collection.

## Verification boundary

Targeted host tests passed `84/84`: STM32 SPI driver `30/30`, BMP388 `26/26`,
mPilot hardware preflight `7/7`, and mPilot sensor-bus wiring `21/21`.

This evidence keeps the board at Rule #95 level `pcb_fabricated`. Promotion to
`hil_bench_tested` still requires the m13 flight binary, external devices,
closed sensor-to-GNC-to-actuator operation, injected watchdog/failsafe faults,
and measured WCET/stack/resource evidence. Ethernet and a bootloader were not
required for this direct-SWD board preflight.
