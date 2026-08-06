# mPilot H753 catalog source record — 2026-08-02

This record preserves the source and interpretation boundary for catalog facts
used by the RC06 mPilot H753 BSP. It does not promote donor observations into
m13 HIL evidence.

| Fact | Source | Retained interpretation |
| --- | --- | --- |
| LINS688BF 3.3 V, 0.3 W, 27 x 21 x 10.2 mm, 40 g | `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/LINS/LINS688BF User Manual_EN_Rev.A1(2).docx`, Basic parameters | Typical current is derived as `0.3 W / 3.3 V = 0.090909... A`; it is not presented as a measured maximum. |
| IIM-42652 supply and 6-axis current | TDK DS-000440 IIM-42652 datasheet, DC electrical characteristics | 1.71–3.6 V; 0.95 mA maximum in low-noise 6-axis mode. |
| BMP388 address and load bound | RC06 live status/manifest plus Bosch BST-BMP388-DS001-07 rev 1.7 table 20 | RC06 address is `0x76`; maximum normalized x16/x2 consumption is 33.5 uA/Hz, therefore 1.675 mA at the authored 50 Hz rate. |
| FM25V05 supply, bus and current | Infineon 001-84497 rev H, DC electrical characteristics | 2.0–3.6 V; 3 mA maximum at 40 MHz conservatively bounds the 10 MHz BSP use. |
| RC06 Sensor-1 / Sensor-3 rail allocation | `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/{CUBE_PINOUT_RC06.md,FMUV6X_stm32_pinout RC06.xlsx}`; TI LP5907-Q1 datasheet `https://www.ti.com/lit/ds/symlink/lp5907-q1.pdf` | RC06 assigns the ICM-45686 to the independently enabled `VDD_3V3_SENSORS1` rail and the LINS688BF to `VDD_3V3_SENSORS3`; the reference design names LP5907-Q1 as the preferred regulator and TI rates it for 250 mA output. The retained 0.25 A value is therefore a per-endpoint reference-design allocation, not a measured or manufacturer-maximum current claim for either IMU and not proof of the exact fitted regulator. |
| GPS1 connector power envelope | `goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/mPilot_BOARD.md`, P3/F1; `HW_LIVE_STATUS.md` | P3 is supplied from 5 V through the 1 A F1 polyfuse. This is a connector protection/design bound, not receiver-current measurement. |
| UART5 split | `goz/‏‏GNC_STM - نسخة/DOCS/TOPICS/TELEMETRY.md`, `firmware/hal/{bus_cube.cpp,drv_gps.cpp}` | GPS NavData owns UART5 RX and downlink telemetry owns UART5 TX at 115200. m13 now uses one shared peripheral owner with direction-restricted views and rejects mismatched serial settings. |
| INA228 PM1/PM2 | `HW_LIVE_STATUS.md`, `board_mpilot_h753.h`, RC06 carrier netlist | Both are real INA228 devices at address `0x41`, on I2C1 and I2C2 respectively; the address is a board strap fact and does not replace the INA228 catalog default `0x40`. |

Host tests and ARM builds establish software linkage only. Electrical operation
in m13 remains `pcb_fabricated` until the exact m13 artifact is flashed and its
bench/HIL evidence is captured.
