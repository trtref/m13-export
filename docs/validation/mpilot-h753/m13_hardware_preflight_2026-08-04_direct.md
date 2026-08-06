# mPilot H753 Hardware Preflight — Direct SWD Smoke

Date: 2026-08-04

Board: mPilot H753 / STM32H75x

Transport: ST-LINK/V2 over SWD

Artifact role: `hardware_preflight`

Artifact: `build/firmware/mpilot-h753-preflight-physical-fallback-v2/jihad_firmware.bin`

Artifact SHA-256: `19a2bedc6a8393eabd10fb9130d3fb977f97110fb7a3d1ec87db1ecebdcc07d4`

Flash address: `0x08000000`

Bytes written/read back: `95748`

Read-back SHA-256: `19a2bedc6a8393eabd10fb9130d3fb977f97110fb7a3d1ec87db1ecebdcc07d4`

SWD target identity:
`stm32h75x-dev:0x450-rev:0x2003-cortex-m7:0xc27-uid:360039000751333034383239`

Mailbox report SHA-256:
`717a49e9dc780224eeb7ecc16be59ba5eee42518912f360456c21ec8782ec6f5`

This run used the board-local direct preflight fallback identity
`mpilot-h753-direct-preflight` because the artifact was built from the CLI
without a server-materialized `HardwareConfigurationV2` source file. It proves
board boot, SRAM3 report publication, SWD read-back integrity, and the fixed
onboard mPilot H753 probe set. It is not a mission firmware burn and does not
grant mission burn authority.

## Result

- Overall status: `1`
- Memory self-test: passed
- Peripheral bring-up status: `0`

## Device probes

| Instance | Endpoint | Status | Fault | Samples | Identity |
| --- | --- | --- | --- | ---: | --- |
| onboard-imu-primary | endpoint/mpilot-h753/imu_primary | ready | none | 1 | PROD_ID:driver-verified |
| onboard-imu-redundant-1 | endpoint/mpilot-h753/imu_redundant_1 | ready | none | 1 | WHO_AM_I:driver-verified |
| onboard-imu-redundant-0 | endpoint/mpilot-h753/imu_redundant_0 | ready | none | 1 | WHO_AM_I:driver-verified |
| onboard-mag | endpoint/mpilot-h753/mag | ready | none | 1 | CHIP_ID:driver-verified |
| onboard-baro | endpoint/mpilot-h753/baro | ready | none | 1 | CHIP_ID:driver-verified |
| onboard-power-monitor-pm1 | endpoint/mpilot-h753/power_monitor_pm1 | ready | none | 1 | DEVICE_ID:driver-verified |
| onboard-power-monitor-pm2 | endpoint/mpilot-h753/power_monitor_pm2 | ready | none | 1 | DEVICE_ID:driver-verified |
| onboard-config-fram | endpoint/mpilot-h753/config_fram | ready | none | 1 | FUNCTIONAL_PROBE:driver-verified |

