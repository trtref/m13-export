# mPilot H753 — donor-board bench evidence import

## Scope and verdict

- Artifact: physical mPilot board built around `STM32H753`.
- Evidence owner: the local `goz` project and its recorded bench operator.
- Latest retained hardware observation: 2026-07-23.
- m13 validation level supported by this evidence: `pcb_fabricated`.
- This report does **not** support `hil_bench_tested`.

The cited source records a fabricated board that boots under the donor
firmware and has direct SWD/bench observations for the board peripherals.
It therefore supports the board-level reality claim in Rule #95. No evidence
in this import shows the m13 flight binary executing on that board, a closed
actuator loop driven by m13, or m13 WCET/stack/watchdog measurements.

## Immutable source snapshot

- Donor root (repository-relative): `goz/‏‏GNC_STM - نسخة`
- Donor HEAD: `6d21f006cb285438a1008c45093132bbec831700`

The exact inspected files are bound below because some donor working-tree
documents were modified locally and are not completely represented by HEAD:

| Source | SHA-256 | Role |
| --- | --- | --- |
| `DOCS/HARDWARE/HW_LIVE_STATUS.md` | `9b98b1fdc86299c07153365913423d55bb851faf061d00e19ed7238d7845c27c` | Governing live bench status |
| `DOCS/HARDWARE/CUBE_PINOUT_RC06.md` | `a2a6c30fc551189542ab539d58a0f0c04bd69ba2f0bf3e791756389f8a4769f0` | Pin/peripheral reference |
| `DOCS/HARDWARE/mPilot_BOARD.md` | `a7947b74569ebe89ede131418c0a2964dd9c40964bdcc588aa805ebb4d412086` | Board design reference |
| `firmware/board/board_mpilot_h753.h` | `80a4a232391b6fed30efb846b9f13c977572a5e9327f1e46b3b05e2b99de70d2` | Donor firmware board map |
| `GROUND_TRUTH.md` | `6be6cf0b2a392c07f64e47a1e2ad74b03479ac8b8ea601967ac02a35a49fef6c` | AC160 physical scale and 2026-07-23 loaded-fin capture |
| `FINDINGS.md` | `f4ac715a3c2b8ed8d1b4edb44b3d2d440cfa608abe808b9b6f7b5c351c855cdc` | AC160 test method, limitations, and evidence interpretation |

The last donor commit that touched `HW_LIVE_STATUS.md` was
`703bc06442f66085c960fdc59f8e511310fab322`, authored 2026-07-19.
Where these sources disagree, `HW_LIVE_STATUS.md` governs this import.

## Supported physical observations

The donor bench record reports:

- SWD boot and live firmware operation on STM32H753.
- LINS688BF on SPI3, ICM45686 on SPI1, and IIM42652 on SPI2.
- BMM150 on I2C4 at `0x10` and BMP388 on I2C2 at `0x76`.
- GPS input over UART5 and redundant GPS over FDCAN1.
- Fuze and ignition traffic over FDCAN2.
- FRAM on SPI5, EEPROM on I2C3 at the bench-confirmed address `0x51`,
  and read/write operation on SDMMC2.
- LAN8742 Ethernet operation.
- AC160 command/feedback links on UART4, USART3, and UART7. A fourth
  physical feedback link is recorded as unconnected.
- AC160 rotary scale of 40 counts/degree over ±25 degrees and a loaded-fin
  small-signal second-order fit of `wn=44.7 rad/s`. The large-step capture
  reached the installed command-rate limit at approximately 100 degrees/s.
  The retained 80 N·m torque value is a manufacturer rating and was not
  reproduced by the donor bench or by m13.
- INA228 power-monitor presence and ADC rail observations.

The secure-element-like device on I2C4 is only recorded as an ACK at
`0x48`; periodic probing can lock the bus. It is therefore not promoted
to a supported runtime component by this report.

The retired/unwired safety-switch and `nARMED` assumptions are explicitly
excluded. This report does not create or validate a hardware arming
interlock.

## Promotion boundary

This report promotes only the physical board artifact from
`catalog_only` to `pcb_fabricated`. Promotion to `hil_bench_tested` requires
new m13-owned evidence containing all of the following:

1. The exact m13 firmware image hash and signed configuration identity.
2. Successful flash and boot on the identified mPilot unit.
3. Closed sensor-to-GNC-to-AC160 actuator-loop operation.
4. Deliberate timeout/watchdog/failsafe injection.
5. Measured WCET, stack, flash, and RAM budgets for this target.
6. A durable report bound to the unit serial, probe/tool versions, and raw
   telemetry/log artifacts.
