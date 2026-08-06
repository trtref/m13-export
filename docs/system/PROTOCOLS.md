# JIHAD — On-the-Wire Protocols Specification

> **Purpose**: Documents the binary protocols JIHAD's drivers must speak
> on real hardware. Each protocol is independent of the host (Linux,
> Pixhawk, RPi), the transport backend (SocketCAN or direct FDCAN),
> and the language (C++, Java, Python). The on-the-wire bytes
> are silicon-imposed by the device or vendor-imposed by the protocol
> spec; JIHAD must implement them precisely.
>
> 📌 **Strategic context**: this document is the *byte-level wire spec*
> per protocol. The cross-protocol coverage matrix (which drivers
> implement which protocols، which boards expose which buses) lives in
> **`HARDWARE_MASTER_PLAN.md` §5.3**.
>
> **Status**: v1, 2026-05-10. Distilled from:
> - `/home/yoga/FULL/H/Hardware_and_Protocols.html` (M130 OC engine documentation)
> - `/home/yoga/FULL/H/CAN BUS Servo Communication Protocol1.pdf` (XQPOWER vendor spec, can-sd-v022)
> - `/home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/{l431_pui_host,stm32_gpio_host,can_host}.cpp` (deployed legacy host driver source)
> - `/home/yoga/<px4-vendor>/PX4-Autopilot/src/drivers/xqpower_can/XqpowerCan.cpp` (PX4 driver port)
>
> **Authority**: SR-PROT-001..010 (added in this commit).
>
> **Scope**: This document captures the *what*. The *how* (driver code,
> tests, parity) lives in `embedded/drivers/` per `PX4_LEVERAGE.md` v2
> §2.2 vendoring rules.

---

## Table of Contents

1. [XQPOWER CANopen Servos](#1-xqpower-canopen-servos)
2. [AC160 Rotary Actuator RS-232](#1a-ac160-rotary-actuator-rs-232)
3. [Framed Servo over Classic CAN](#1b-framed-servo-over-classic-can)
4. [L431 PUI Power Control](#2-l431-pui-power-control)
5. [STM32 GPIO Group Control](#3-stm32-gpio-group-control)
6. [mPilot STM32H753 SWD Preflight Mailbox](#4-mpilot-stm32h753-swd-preflight-mailbox)
7. [DroneCAN v0 GNSS Fix2](#3a-dronecan-v0-gnss-fix2)
8. [mPilot UART5 NavData160 GPS](#3b-mpilot-uart5-navdata160-gps)
9. [Cross-Reference Table](#5-cross-reference-table)
10. [SR Mapping](#6-sr-mapping)
11. [Maintenance](#7-maintenance)

---

## 1. XQPOWER CANopen Servos

### 1.1 Bus Configuration

| Parameter | Value |
|---|---|
| Bus | CAN 2.0A Standard |
| Baud rate | 500 kbps (default) |
| Frame | Standard 11-bit ID, 8-byte data |
| NodeID range | 1..127 (default 0x25, broadcast 0) |
| Reference | Shenzhen XQPOWER Technology, doc `can-sd-v022` |

### 1.2 CAN ID Map

| ID | Direction | Length | Purpose |
|---|---|---|---|
| `0x000+NodeID` | App → Servo | 2 B | NMT: 0x01 0x00 = Start reporting; 0x02 0x00 = Stop |
| `0x180+NodeID` | Servo → App | 4 B | PDO auto-report (Low High 0x00 0x00 = current position) |
| `0x380+NodeID` | Servo → App | 4 B | Low-voltage alarm (0x0A 0x02 0x00 0x00) |
| `0x580+NodeID` | Servo → App | 8 B | SDO read response (0x4B/0x4F/0x60 = OK indicators) |
| `0x600+NodeID` | App → Servo | 8 B | SDO command (0x22/0x2F = write, 0x40 = read) |

### 1.3 SDO Indices (App → Servo, ID = 0x600+NodeID, 8 bytes)

All SDO commands are 8 bytes: `[CMD] [IDX_LO] [IDX_HI] [SUB] [V0] [V1] [V2] [V3]`.

| Index | Sub | Purpose | Payload |
|---|---|---|---|
| `0x6003` | 0 | **Position write** | `0x22 0x03 0x60 0x00 Low High 0x00 0x00` (Low/High = int16, 18 raw units per degree, ±100°) |
| `0x6002` | 0 | Position read | `0x40 0x02 0x60 0x00 0x00 0x00 0x00 0x00` → reply at 0x580+ID with `0x4B 0x02 0x60 0x00 Low High 0x00 0x00` |
| `0x2200` | 0 | **Report interval** | `0x2F 0x00 0x22 0x00 X 0x00 0x00 0x00` (X = 10..255 ms; 0x0A = 10 ms = 100 Hz) |
| `0x3009` | 0 | Set midpoint (zero calibrate) | `0x22 0x09 0x30 0x00 0x01 0x00 0x00 0x00` (sets current position as ±0) |
| `0x3000` | 0 | Node number write | `0x22 0x00 0x30 0x00 X 0x00 0x00 0x00` (needs Save) |
| `0x3001` | 0 | Baud rate write | `0x22 0x01 0x30 0x00 X 0x00 0x00 0x00` (X: 0=20k 1=50k 2=100k 3=125k 4=250k 5=500k 6=800k 7=1Mbps; needs Save) |
| `0x1010` | 1 | **Save to flash** | `0x22 0x10 0x10 0x01 0x73 0x61 0x76 0x65` (ASCII "save") |
| `0x5600` | — | Current/temperature read | `0x40 0x00 0x56 0x00 ...` (driver-specific extension) |

### 1.4 Position Encoding

```
raw = round(angle_deg × 18.0)
```

The XQPOWER firmware uses 18 raw units per degree (NOT 10, despite the
"0.1°" label in the public spec). Verified by hardware test on M130
fleet. Range: ±100° → ±1800 raw → fits in int16 (−1800..+1800).

Negative values use two's-complement int16: e.g. `−10.9°` → `−196` →
`0xFF5C` → `Low=0x5C High=0xFF`.

### 1.5 Mandatory Init Sequence

The PX4 driver port (`XqpowerCan::_servo_init_sequence`) discovered the
following bring-up sequence empirically. All four steps are required;
skipping any of them causes the first arm command to be silently
dropped or arrive ~200 ms late on a subset of fins.

1. **Controller warm-up** — send 5 dummy frames to ghost node 0x25 with
   200 ms spacing before addressing the servo nodes.
2. **NMT Start Node** — broadcast or per-NodeID `0x01 0x00` on
   `0x000+NodeID`. Puts the servo into Operational state.
3. **PDO interval** — set 10 ms (100 Hz feedback) via `0x2200` SDO.
   Below 10 ms the firmware silently rejects the write.
4. **Position warm-up** — write `+1°` to all 4 servos, wait 200 ms,
   write `+1°` again, wait 200 ms, write `0°`. Exits the post-NMT
   internal calibration dead-zone (verified: node 0x02 specifically
   needed this; without it, the first MPC command arrived ~250 ms
   late on that fin).

### 1.6 Auto-Report Frame (PDO, Servo → App)

When start-reporting NMT has been issued and `0x2200` interval is set:

```
ID:     0x180 + NodeID
DLC:    4
Bytes:  [pos_low] [pos_high] 0x00 0x00
```

`pos = int16_le(low, high) / 18.0` degrees.

### 1.7 Failure Modes

| Symptom | Likely cause | Recovery |
|---|---|---|
| `0x380+NodeID` low-voltage alarm | Vin < 70 % nominal | Disable arm + alert RSO |
| Position error code in 0x580 reply | Out-of-range write | Clamp to ±100° before sending |
| Silent drop of first command after arm | Skipped warm-up sequence | Run `_servo_init_sequence()` again |
| Save not persistent | Forgot 0x1010 sub=1 "save" payload | Always follow config writes with Save |

---

## 1A. AC160 Rotary Actuator RS-232

This contract is distilled from the retained mPilot donor protocol and its
2026-07-19 bench corrections. The frame format is protocol authority; the
rotary scale is specific to the installed AC160 variant. The older
`992..15391`/linear-millimetre range belongs to a different actuator and is
forbidden in this driver.

| Parameter | Contract |
|---|---|
| Transport | RS-232 through the board transceiver, UART 115200 8-N-1 |
| Command/return | UART4, PH13 TX / PH14 RX |
| Additional observed returns | USART3 PD9 and UART7 PF6 |
| Unavailable return | USART2/P17 harness is physically unconnected |
| Servo identifiers | 1, 2, 3, 4 by default; feedback is routed by ID, never by port |
| Position scale | center 8191, 40 count/degree, mechanical command envelope ±25° |
| Recorded count limits | 7192..9192; center/scale produce 7191/9191 mathematically, so the driver bounds the negative result at 7192 and does not invent a new center |

### Request, host to actuator

Exactly five bytes:

```
[header][id_low7][value_high7][value_low7][crc7]
header = opcode | ((id >> 7) & 0x03)
crc7   = XOR(bytes[0..3]) & 0x7f
```

Flight position uses opcode `0x88`. A center request for ID 1 is
`88 01 3f 7f 49`. Values are clamped in engineering units before encoding.

### Response, actuator to host

Exactly seven bytes:

```
[header][id_low7][echo_hi][echo_lo][value_high7][value_low7][crc]
crc = (XOR(bytes[0..5]) & 0x7f) | 0x40
```

Every payload/CRC byte has bit 7 clear and every valid header has bit 7 set.
Therefore a header restarts framing at any byte position. A dropped byte may
invalidate one frame but cannot consume the next valid header. Bytes 2 and 3
are covered by CRC but are not required to be zero: position responses observed
on hardware echo commanded counts there.

Recognized response opcodes are position `0x88`, current `0x8c`, temperature
`0x90`, read-ID `0x84`, set-ID echo `0xa0`, and link status `0xc0`. Only
CRC-valid frames with a configured ID may update a fin. Current and temperature
responses use the retained scales 0.05 A/count and 0.1 °C/count about 8191.
Per-fin reachability expires after 500 ms without a valid measurement frame;
the STM32 DWT monotonic clock supplies this freshness check.

### Authority boundary

The flight driver exposes bounded four-fin position writes and read-only cached
feedback through `IServo`. It does **not** expose raw frames, arbitrary
single-fin motion, set-ID, zero calibration, or cancel-zero to the operator.
Those commands can alter EEPROM/reference state or move a fin outside the
flight authority chain. A command-round failure remains visible and triggers a
best-effort four-fin center round; it is not reported as successful if the
center attempt also cannot reach the bus.

Host tests and ARM compilation establish software wiring only. Motion,
polarity, loaded bandwidth, current, temperature, timeout recovery and physical
centering remain HIL evidence under Rule #95.

---

## 1B. Framed Servo over Classic CAN

This board-neutral transmit contract is transcribed from the operator-supplied
`RAJ.txt`; its durable source digest and validation boundary are recorded in
`docs/validation/actuators/framed_servo_can_protocol_2026-08-04.md`. The source
does not identify a manufacturer or part number.

| Parameter | Default / contract |
|---|---|
| Transport | Classic CAN 2.0A, standard 11-bit data frames |
| Channels | Four by default; one frame per channel per command round |
| CAN identifiers | Configurable; defaults `0x101`, `0x102`, `0x103`, `0x104` |
| Servo identifiers | Configurable 9-bit values; defaults 1, 2, 3, 4 |
| Payload | Exactly five bytes |
| Default angle adapter | center 8191, 40 counts/degree, ±25 degrees |
| Feedback | Not defined by the supplied contract |

### Command payload

```
[header][id_low7][position_high7][position_low7][checksum7]
header    = 0x88 | ((servo_id >> 7) & 0x03)
checksum7 = XOR(bytes[0..3]) & 0x7f
```

`servo_id` must fit in 9 bits, `position` in 14 bits, and the CAN identifier
must fit the standard 11-bit domain. A center request for servo ID 1 on CAN ID
`0x101` is `88 01 3f 7f 49`. Every application round is fully validated and
packed before the first frame is sent, so a non-finite later channel cannot
emit a partial command round. A transport failure is returned unchanged to the
caller; the driver does not silently treat `BUSY` or `BUS_ERROR` as success.

The driver may initialize the injected `ICanBus` at an explicitly configured
bitrate or leave initialization to a board-level shared-CAN owner. Because the
source does not state a bitrate, owned-bus initialization fails configuration
validation when no bitrate is supplied. It is intentionally not
registered into a specific BSP. Since no receive contract was supplied,
`read_feedback()` returns `NOT_SUPPORTED` with all reachability flags false.

---

## 2. L431 PUI Power Control

### 2.1 Bus Configuration

| Parameter | Value |
|---|---|
| Bus | CAN 2.0A Standard (shared with XQPOWER) |
| Baud rate | 500 kbps |
| CAN ID | `0x010` (App → L431 PUI) |
| Length | 1 byte |
| Acknowledgement | Fire-and-forget; **no ACK** |
| Reference | `oc_p/app/src/main/cpp/oc/l431_pui_host.cpp` |

### 2.2 Commands

| Byte 0 | Effect |
|---|---|
| `0x01` | Power ON (system rails enable) |
| `0x03` | Power OFF (system rails disable) |

### 2.3 State Tracking

The L431 does not respond to PUI commands. The host tracks state
locally and re-sends if a watchdog timeout is reached. **Power-on must
be re-issued after every L431 reset** (no persistent state).

### 2.4 Safety Notes

This protocol controls the system 5 V / 12 V power rails — NOT pyrotechnics.
Cycling power off mid-flight is a recoverable failsafe; cycling on
during taxi/setup arms the rest of the avionics chain. JIHAD's flight
authority chain owns the on/off decision.

---

## 3. STM32 GPIO Group Control

### 3.1 Bus Configuration

| Parameter | Value |
|---|---|
| Bus | CAN 2.0A Standard (shared with XQPOWER + L431 PUI) |
| TX ID (App → L431) | `0x405` |
| RX ID (L431 → App) | `0x100` |
| Length | 1 byte command, 1..3 bytes response |
| Reference | `oc_p/app/src/main/cpp/oc/stm32_gpio_host.cpp` |

### 3.2 Commands (TX, ID = 0x405)

| Byte 0 | Meaning |
|---|---|
| `0x01` | Group A ON |
| `0x02` | Group B ON |
| `0x03` | All ON |
| `0x04` | Group A OFF |
| `0x05` | Group B OFF |
| `0x06` | All OFF |

### 3.3 Responses (RX, ID = 0x100)

| Byte 0 | Meaning |
|---|---|
| `0x11` | Group A feedback (peripheral confirmed ON, time_ms in bytes 1..2 LE) |
| `0x12` | Group B feedback |
| `0x13` | All-ON ACK |
| `0x14` | Group A OFF ACK |
| `0x15` | Group B OFF ACK |
| `0x16` | All OFF ACK |
| `0xFF` | Startup banner (L431 booted; ignore commands until this is seen) |
| `0xE0` | Error: invalid command code |
| `0xE2` | Error: timeout (command dropped) |

### 3.4 What the Groups Are For

Group A and Group B are **peripheral power groups**, NOT pyrotechnic
channels. They switch sensors and avionics rails. The deployed M130 OC
engine uses them to gate IMU power-up timing during boot and sensor
isolation during BIT.

> ⚠️ **Pyro is NOT in this protocol.** The M130 OC engine reads
> `dio.read_ignition()` from a legacy DOS-era 8255 PPI port (Intel
> Programmable Peripheral Interface, base address 0x200). The actual
> pyro firing path on the deployed vehicle is implemented in the STM32L431
> firmware itself (not exposed via this CAN protocol) or routed through
> a yet-undocumented hardware interlock. R2.5 (`jihad-pyro-shield-v1`)
> still owns the JIHAD pyro ownership story per `BOARD_DECISION.md` v2.

### 3.5 Operational Sequence

1. After power-on, wait for `0xFF` banner from `0x100` before sending commands.
2. Issue `0x03` (All ON) before BIT.
3. After BIT, drop to `0x01` (Group A ON only) for IMU-only operation.
4. Before disarm, issue `0x06` (All OFF).

`RESPONSE_TIMEOUT_MS = 10_000` (10 s) — a missed response within this
window marks the L431 as disconnected and falls back to mocked state.

---

## 3A. DroneCAN v0 GNSS Fix2

The mPilot diagnostic GPS2 receiver consumes classic CAN 2.0 extended frames
on FDCAN1 at 1 Mbit/s. Its only accepted application message is
`uavcan.equipment.gnss.Fix2` (DTID 1063) from source node 125. The application
driver is `embedded/drivers/gps/dronecan/`; the STM32 MMIO transport remains
the protocol-agnostic `ICanBus` FDCAN driver.

- CAN ID: priority `[28:24]`, DTID `[23:8]`, service bit `[7]`, source node
  `[6:0]`. Service frames and other DTIDs are ignored.
- Tail byte: SOT bit 7, EOT bit 6, toggle bit 5, transfer ID `[4:0]`.
- Multi-frame transfers carry little-endian transfer CRC in the first two data
  bytes. CRC is CRC-16/CCITT with polynomial `0x1021`, initial `0xFFFF`, seeded
  with the little-endian Fix2 signature `0xCA41E7000F37435F`.
- Reassembly is allocation-free: four source contexts, 128-byte maximum
  payload, 200 ms transfer timeout, and at most 32 CAN frames drained per
  `read()`. The STM32 FDCAN1 FIFO0 allocation is 64 classic frames.
- A decoded fix is stale after 500 ms. CRC, toggle, overflow, source-node,
  malformed-payload and stale conditions remain separately countable.

Authority boundary: GPS2 is diagnostic/hot-standby only. `mpilot-h753`
constructs and reports it, but `flight_bindings.cpp::primary_gps()` does not
expose it to navigation. Promotion requires m13 antenna/HIL evidence plus a
signed single-source voter policy; donor bench evidence alone is insufficient.

## 3B. mPilot UART5 NavData160 GPS

The mPilot primary GPS endpoint binds a bounded decoder to UART5: RX PD2 and TX
PC12, alternate function 8, 115200 baud, 8-N-1. The HardwareCatalog tuple is
`driver/drivers_gps_navdata160` → `endpoint/mpilot-h753/gps_primary` with
`protocol/navdata160`.

The frame is fixed-length: sync bytes `0x81 0x7E`, a 160-byte little-endian
NavData payload, then CRC-16/CCITT-XMODEM stored low byte first. CRC covers only
the payload. The decoder reads little-endian integers/floats explicitly,
rejects non-finite or non-physical navigation fields, converts transmitted ECEF
velocity to NED, combines GPS and GLONASS used-satellite masks, scales raw DOP
bytes by 0.05, and stamps each accepted frame with board-monotonic receipt time.
Drain work is bounded per call and partial frames persist across calls.

Authority boundary: the UART/RCC/GPIO/driver path is software-closed, but no
m13 antenna, RF, fix-quality, recovery, or HIL evidence is claimed. GOZ labels
the receiver u-blox, but the observed wire contract is not UBX NAV-PVT; the
exact receiver model remains unresolved. The board therefore remains
`prototyped` at `pcb_fabricated`; this section does not extend the two-IMU SWD
preflight mailbox contract.

## 4. mPilot STM32H753 SWD Preflight Mailbox

This is a target-to-server evidence ABI, not a sensor wire protocol and not a
flight-readiness certificate. The authoritative packed layout is
`embedded/boards/mpilot-h753/hardware_preflight_report.h`.

| Parameter | Contract |
|---|---|
| Target | `board/mpilot-h753`, STM32H753 |
| SRAM address | `0x30040000` (`.mpilot_preflight_report`, SRAM3, `NOLOAD`) |
| Size | exactly 630 bytes |
| Encoding | packed little-endian C ABI; fixed-point physical samples |
| Header | magic `MPFR` (`0x4D504652`), schema `1`, size `630` |
| Commit | CRC-32 over bytes `0..621`, then marker `DONE` (`0x444F4E45`) written last |
| Devices | LINS688BF on SPI3/PI4 and IIM42652 on SPI2/PH5 |
| Consumer | `py_glue/m13_py/server/mpilot_preflight_swd.py` |

The target invalidates the mailbox before clock/peripheral initialization,
validates the exact materialized `hardware_preflight` configuration, enables
RCC and all declared GPIO alternate functions with readback, probes both IMU
identities, captures one finite sample from each available device, closes each
bus, computes CRC, and publishes the completion marker last. A completed
failure is valid evidence but is not a pass.

The server performs two independent SRAM reads around the same capture, reads
the STM32 96-bit UID, and reads the running FLASH prefix. It accepts the
evidence only if both mailbox snapshots match, the CRC/commit are valid, all
configuration/catalog/topology identities match the active record, and the
running FLASH bytes hash to the exact locally built artifact. Missing
ST-Link/tool/board, torn reports, stale identities, or foreign firmware fail
loudly; caller-supplied report files are never a production evidence path.

---

## 5. Cross-Reference Table

| Protocol | Layer | M130 deployed | JIHAD R2 phase | DAL |
|---|---|---|---|---|
| XQPOWER CANopen | actuators | ✅ shipped | R2.4.1 (overhauled — see plan) | B |
| AC160 RS-232 | mPilot fin actuators | donor bench observed; m13 HIL pending | J-GOZ.MPILOT.AC160-FULL-STACK | B |
| Framed servo Classic CAN | generic fin actuators | source contract only; HIL not captured | J-FRAMED-SERVO-CAN-DRIVER | B |
| L431 PUI Power | power orchestration | ✅ shipped | R2.4.x (NEW session) | B |
| STM32 GPIO Group | peripheral switching | ✅ shipped | R2.4.x (NEW session) | B |
| mPilot SWD preflight mailbox | physical sensor evidence | m13 target path; HIL run pending | J-GOZ.MPILOT.LIVE-PREFLIGHT | B |
| NavData160 GPS (mPilot UART5) | sensors (GPS) | mPilot software wire; receiver identity + antenna/HIL pending | J-GOZ.MPILOT.NAVDATA160-GPS1 | B |
| UBX GPS (Pixhawk default) | sensors (GPS) | n/a | R2.3.4 | B |

---

## 6. SR Mapping

| SR | Protocol | DAL |
|---|---|---|
| SR-DRV-016 | XQPOWER CANopen servo driver | B |
| SR-DRV-AC160-001 | AC160 IServo driver and mPilot BSP wire | B |
| SR-PROT-AC160-001 | AC160 framing, CRC, ID routing and rotary scale | B |
| SR-DRV-FRAMED-SERVO-CAN-001 | Board-neutral IServo over injected ICanBus | B |
| SR-PROT-FRAMED-SERVO-001 | Five-byte 7-bit framed Classic-CAN command | B |
| SR-DRV-017 | L431 PUI power controller driver | B |
| SR-DRV-018 | STM32 GPIO group controller driver | B |
| SR-HW-MPILOT-PREFLIGHT-001 | mPilot target probe + SWD evidence chain | B |
| SR-DRV-NAVDATA160-001 | mPilot UART5 NavData160 primary GPS driver and BSP wire | B |

(Added to `docs/system/SRS.yaml` in the same commit that introduces
this document.)

---

## 7. Maintenance

When a protocol changes, this document is updated **before** the driver
code so the on-the-wire spec is the authority. The order of work:

1. Update the applicable protocol section of this file with the new bytes.
2. Update the matching SR in `SRS.yaml` (verification expectation).
3. Update / add a row in `PROVENANCE.md` §4 if the source moves.
4. Update the driver code in `embedded/drivers/` and its GTest.
5. Run `python3 tools/board_manifest_validator.py --all` (no break) +
   `pytest py_glue/tests/test_board_manifests.py` (no break).
