# mPilot H753 donor feature disposition

This audit records the useful hardware facts found in the read-only
`goz/‏‏GNC_STM - نسخة` reference. Donor bench observations establish PCB
identity and candidate integration facts only. They do not constitute m13 HIL,
flight-readiness, or permission to enable a safety-critical output.

## Runtime-backed in m13

| Physical domain | RC06 disposition |
| --- | --- |
| LINS688BF SPI3, ICM-45686 SPI1, IIM-42652 SPI2 | Fixed onboard devices; all three exact tuples are required by an authored flight manifest. |
| BMM150 I2C4 `0x10`, BMP388 I2C2 `0x76` | Fixed onboard devices; exact buses, parts, and drivers are immutable. |
| INA228 PM1 I2C1 `0x41`, PM2 I2C2 `0x41` | Two distinct fixed onboard monitor instances using the real INA228 driver. |
| FM25V05 SPI5 | Fixed onboard configuration FRAM. |
| NavData160 or Holybro H-RTK F9P on UART5 | Selectable external primary GPS installation. NavData160 retains the evidenced RX-only donor path; UBX uses the full SW3-routed RX/TX pair and is exclusive with UART5 telemetry. |
| DroneCAN Fix2 node 125 on FDCAN1 | External diagnostic/hot-standby GPS path; not promoted to navigation authority without voter and antenna evidence. |
| Serial IR gimbal on UART8/P6 GPS2, PE0 RX + PE1 TX | Selectable external seeker installation at 115200 8-N-1, 3.3 V TTL. The production BSP opens the UART, instantiates `GimbalIrSerialDriver`, and routes mission IR measurements into the flight bindings. Electrical operation remains HIL-pending. |
| AC160 UART4 + USART3/UART7 returns | External actuator installation. Command and identifier-routed feedback endpoints are one required runtime fabric. |
| PWM400 on P9 IO_CH1..6 through STM32F103/USART6 | External actuator installation. The FMU uses bounded IOPacket v5 transactions at 1.5 Mbit/s, validates the coprocessor protocol/capacity, programs neutral disarmed/failsafe/direct values, and preserves the hardware safety switch. DShot is explicitly rejected on this evidenced classical-PWM path. |
| XQPOWER CANopen on FDCAN1/TJA1051/P14-P16 | External actuator installation at 500 kbit/s. FDCAN1 is a single-owner resource, so an authored configuration cannot combine this fabric with the 1 Mbit/s DroneCAN GPS path. |
| L431 presence monitor on FDCAN2/PB12-PB13 | Selectable external, non-actuating installation at 250 kbit/s. Runtime sends only the bounded presence query, accepts the exact reply latch, and grants no arm or ignition authority. |
| RFD900x on UART5 TX | External telemetry installation; a single UART5 owner exposes RX-only NavData and TX-only radio views at the donor's shared 115200 8-N-1 configuration. It cannot coexist with the bidirectional UBX installation. |
| LAN8742 at MDIO address 0 on fixed RMII pins | Fixed onboard PHY, not an operator-installable radio. The BSP powers PG15, selects RMII, configures the exact AF11 pins (including corrected PG12 TXD1), performs bounded Clause-22 identity/reset/autonegotiation startup, and exposes link/speed/duplex status. |
| STM32 IWDG | Shared silicon watchdog foundation; not an operator-selectable component. |

`hardware_preflight` remains a deliberately partial probe artifact. The fixed
onboard completeness rule applies to flight manifests, not to a bounded
bring-up probe.

## Useful, source-known, but still pending

| Donor feature | Why it is not enabled yet |
| --- | --- |
| 24LC64 EEPROM, I2C3 `0x51` | Needs a production driver, page/write-cycle bounds, power-loss tests, and a configuration-store consumer. |
| SDMMC2 card and IDMA logging | Needs a bounded storage driver, logger ownership, IRQ-priority analysis, and worst-case latency/resource evidence. |
| ADC rail sensing and LTC4417 source selection | Needs calibrated ADC scaling, rail/source semantics, range faults, and cross-checks against both INA228 monitors. |
| Ethernet MAC DMA + IP/network service above LAN8742 | PHY ownership is closed. Packet DMA/cache placement, network policy, memory/CPU budgets, lwIP/service consumers, and target traffic tests remain pending and are not implied by PHY readiness. |
| STM32F103 firmware update/provenance management | Runtime PWM handoff is implemented, but reflashing or accepting a replacement coprocessor image still requires an independently signed image/provenance workflow. The standalone `io_coprocessor` management slot therefore remains pending and grants no runtime update authority. |
| I2C bus recovery ladder | The donor sequence (peripheral reset, bounded GPIO clocks plus STOP, then device re-init) is useful, but must be implemented and timing-tested in the m13 STM32 I2C owner before use. |
| Build identity and boot provenance | Useful for target evidence; must bind the exact m13 artifact/configuration hashes rather than copy donor build claims. |

These remaining devices stay `_pending` in `default.bsp`. Pending means physically
source-known, not absent, and never authorizes a mock or fallback driver.

## Explicitly blocked or constrained

| Donor feature | Blocking boundary |
| --- | --- |
| Secure element ACK on I2C4 `0x48` | Device identity is unresolved (A71CH/SE050) and periodic probing can wedge I2C4. No runtime driver is selected; any future identity probe is boot-only and bounded. |
| L431 ignition actuation on FDCAN2 | The donor command has no acknowledgement or continuity reply, and no independent arm interlock or m13 safety review is evidenced. Runtime actuation remains prohibited; this does not block the read-only presence monitor above. |
| DroneCAN GPS2 as navigation authority | Requires antenna installation evidence, freshness/health policy, and a deterministic voter. It remains diagnostic/hot-standby. |
| AC160 USART2/P17 feedback | The donor harness reports this fourth return physically unconnected; m13 routes only the three evidenced return paths and never invents P17 connectivity. |
| Raspberry Pi Camera Module 3 direct to the STM32 board | CSI-2/libcamera requires a Linux companion computer. It is catalogued as companion-only and cannot become an mPilot installation until a separately implemented and catalogued companion-to-FMU LOS bridge exists. |

## Physical validation boundary

Host tests and ARM cross-builds can prove contracts, linkage, and deterministic
failure behavior. Only m13-owned SWD/bench/HIL evidence on the target PCB can
promote electrical operation. The board therefore remains at
`pcb_fabricated` until that evidence is captured and bound to the exact build.
