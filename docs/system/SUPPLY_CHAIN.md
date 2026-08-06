# JIHAD — Supply Chain Matrix (v2 — amended 2026-05-10)

> **Status**: v2 (2026-05-10). Supersedes v0 (2026-05-08).
> **DAL**: C (documents affecting flight BOM; decisions against it elevate to DAL B per `FLIGHT_AUTHORITY.md` §3).
> **Scope**: BOM is anchored on **Pixhawk 6X (Holybro FMUv6X)** as the FMU. The matrix covers Holybro/vendor sourcing plus external GPS, pitot, COTS arm-switch, igniter, pyro-computer, and power modules.
> **Rule**: If a part has only one source, its inclusion must be justified by an explicit entry in §4 with a migration plan.

---

## 0. v2 Amendment (2026-05-10)

v0 (2026-05-08) was authored around the `jihad-fc-v1` custom PCB. Per
`BOARD_DECISION.md` v2, the FMU is now COTS Pixhawk 6X.

**v2 effect on this matrix**:

| Category | v0 ownership | v2 ownership | Status change |
|---|---|---|---|
| MCU + on-FMU sensors (IMUs, baros, mag, FRAM, watchdog) | JIHAD BOM with 2-source rule | **Holybro vendor selects + manages** | Sources retired from JIHAD's matrix; vendor lock applies |
| FDCAN transceiver, INA226 power monitor, µSD | JIHAD BOM | **Holybro vendor on-FMU** | Same as above |
| PCB substrate + assembly | PCBWay/JLCPCB/OSH Park (FMU + shields) | **Holybro for FMU** + JIHAD CM for shields only | Geographic risk shifts to vendor; shields are smaller-scope |
| External GPS module | JIHAD BOM (ZED-F9P) | JIHAD BOM (unchanged — still external; Holybro M9N is candidate alternative) | Unchanged |
| External pitot | JIHAD BOM (MS4525DO) | JIHAD BOM (unchanged — still I2C external) | Unchanged |
| Pyro MOSFET + safety relay + IRF7416 stack | JIHAD BOM (DAL-A) | JIHAD BOM **on `jihad-pyro-shield-v1`** | Unchanged ownership; same 2-source rule |
| BQ40Z80 BMS | JIHAD BOM | JIHAD BOM (separate from FMU; still 2-source rule) | Unchanged |

**Net effect**: most on-FMU entries become **vendor-managed** by Holybro.
JIHAD's direct verification effort focuses on the external COTS modules and the
pre-launch arm-switch/igniter chain.

The v0 matrix in §2 is **preserved verbatim for traceability**. v2 readers should treat the §0 amendment table above as the active source-of-truth, and the §2 matrix as historical record.

---

## 1. Scope and Severity

"Critical" = failure of the part causes mission failure or safety event. Formally:

| Severity | Definition | Redundancy rule |
|---|---|---|
| **S1 — DAL A flight** | Failure = catastrophic (pyro, arming, watchdog, bootloader storage). | ≥ 2 sources **mandatory**; migration plan required if primary EOL'd |
| **S2 — DAL B flight** | Failure = hazardous (IMU, GPS, baro, mag, power monitor, servo) | ≥ 2 sources **mandatory** |
| **S3 — DAL B support** | Enables flight but failure can be worked around (connectors, passives) | ≥ 2 sources preferred |
| **S4 — Tooling / dev** | Not in flight (NUCLEO dev, breakouts, soldering iron) | single-source acceptable with justification |

---

## 2. Critical Parts Matrix (Tier-1 DAL B+)

| Part | Function | Severity | Primary | 2nd Source | 3rd Source | Status | Open Q |
|---|---|---|---|---|---|---|---|
| **STM32H743VIT6** | Main MCU | S2 | STMicro (ST) | GD32H759VIT6 (drop-in after cert) | MCU rev B of `jihad-fc-v1` supports both | ✅ 2 sources | Drop-in certification on GD32 TBD |
| **ICM-42688-P** | IMU (3× redundant) | S2 | TDK | BMI088 (Bosch) | LSM6DSV (STMicro) | ✅ 3 candidate 2nd sources | Driver parity testing per J-R2.3.1 |
| **u-blox ZED-F9P** | GPS (RTK) | S2 | u-blox | Quectel LC29H | Septentrio Mosaic-X5 (premium) | ⚠️ Quectel driver work needed | UBX parser reuse for LC29H |
| **BMP390** | Barometric altimeter | S2 | Bosch | LPS22HB (STMicro) | MS5611 (TE) | ✅ 3 sources | Driver abstraction sufficient |
| **RM3100** | Magnetometer (geomag-grade) | S2 | PNI | LIS3MDL (STMicro, consumer) | HMC5883L (Honeywell, legacy) | ⚠️ Consumer-grade drops accuracy | Acceptable if calibration compensates |
| **MS4525DO** | Pitot differential pressure | S3 | TE | Honeywell HSC Series | Sensirion SDP3x | ✅ 3 sources | — |
| **IRF7416** | Pyro MOSFET | **S1 (DAL A)** | Infineon | Diodes Inc DMG9926 | Vishay SiA411DJ | ✅ 3 sources | Independent HIL test per source (J-R2.5.1) |
| **Safety relay for pyro** | Physical interlock | **S1 (DAL A)** | TE IM-series | Omron G6K | Panasonic TXD | ✅ 3 sources | Shorting-plug interaction tested |
| **TCAN1042** | FDCAN transceiver | S2 | TI | NXP TJA1057 | Infineon TLE9351 | ✅ 3 sources | — |
| **INA226** | Power monitor (4× channels) | S2 | TI | TI INA228 (higher precision upgrade) | Analog Devices LT2945 | ✅ 3 sources | — |
| **BQ40Z80** | Battery BMS | **S1 (DAL A, cell balance + cutoff)** | TI | Renesas RAA489204 | AD BQ40Z80 (license variant) | ⚠️ Renesas driver TBD | DAL-A review per J-R2.4.4 |
| **MB85RC256V** | FRAM (config non-volatile) | S2 | Fujitsu | Cypress FM25V20A (same die family) | ROHM MR44V100 | ✅ 3 sources | — |
| **STM32H7 IWDG** | Hardware watchdog | **S1 (DAL A)** | On-die, part of H743 | WWDG (independent on-die) | External TI TPS3800 | ✅ 3 sources | Dual redundancy inherent |
| **µSD card for flight log** | Trace capture | S3 | SanDisk Industrial | Apacer AP-MSD | Swissbit S-253 | ✅ 3 sources | Industrial-temp rating mandatory |
| **4-layer PCB substrate** | Physical carrier | S2 | PCBWay (China) | JLCPCB (China) | OSH Park (USA) | ⚠️ Geographic concentration | Mitigation: US fallback tested |
| **Assembly house** | Solder paste + reflow | S2 | PCBWay | JLCPCB | Local USA CM (TBD) | ⚠️ Lead time variance | Incoming QC per `manufacturing/INCOMING_QC.md` |

Legend:
- ✅ = ≥ 2 verified qualified sources.
- ⚠️ = risk flag; open question must resolve.
- ❌ = **single-source blocker**; no currently acceptable alternatives (none in v0).

---

## 3. Verification Method per Source

### 3.1 Datasheet equivalence

Primary and 2nd source **must** agree on the following axes. If they disagree, the 2nd source is **conditionally qualified** only.

| Axis | Tolerance |
|---|---|
| Pinout / package | identical or adapter-compatible |
| Electrical spec (voltage range, current, impedance) | within ±10% of primary |
| Temperature range | ≥ -40 °C to +85 °C industrial |
| Communication protocol (SPI/I2C/UART register map) | compatible OR driver shim documented |
| Performance spec (for sensors: noise, drift, bandwidth) | within ±20% of primary |

### 3.2 Driver parity test

Every flight-grade driver (`embedded/drivers/*`) must have a parity test with **each** qualified source:

```
py_glue/tests/test_<driver>_source_parity.py
  - Tests primary source  → parity vs golden
  - Tests 2nd source       → parity vs golden (same tolerance, same scenario)
  - Tests 3rd source (opt) → parity vs golden
```

Per J-R2.3.*, per J-R2.4.*. Acceptance is blocked if any source fails parity.

### 3.3 Incoming QC

Per `manufacturing/INCOMING_QC.md` (written in R2.8), every batch from every source is sampled per ANSI/ASQ Z1.4 single-sampling AQL 1.0 and bench-tested.

---

## 4. Single-Source Exceptions (v0: none)

> v0 state: No single-source exceptions are approved. Every critical part currently has ≥ 2 candidate sources documented above.

If in v1+ a single source must be approved, the entry below captures it:

```
Part: <part number>
Primary: <vendor>
Justification: <why no 2nd source currently>
Risk if primary EOL'd: <impact>
Migration plan: <timeline + candidate replacement path>
Approved by: HW-L + Q-L (Ed25519 signatures)
Review cadence: every 6 months
```

---

## 5. Geographic Risk

| Part category | Primary geography | Risk | Mitigation |
|---|---|---|---|
| MCU (STM32) | Europe (France, Italy) | Export embargo in tight crisis | GD32 (China) 2nd source already qualified in §2 |
| Sensors (TDK, Bosch, TE) | US / Europe / Asia distributed | Normal supply chain | Distributed sources |
| PCB fab + assembly | China (PCBWay, JLCPCB) | Logistics + geopolitical | OSH Park (US) as 3rd source; 8-week domestic lead time acceptable for prototypes |
| Assembly labor (Tier-1 fleet) | China | Cost advantage | Contract a US CM for DAL-A hardware ($30–50/unit premium accepted) |

---

## 6. Export Control & Legal

| Control | Applies to | Action |
|---|---|---|
| **ITAR** (US) | Tactical motor and controlled navigation hardware | Legal review **required before any international collaboration touching these subsystems** |
| **EAR** (US) | STM32H7 MCUs above certain compute thresholds (ECCN 3A991) | Low-risk per v0 scope; monitor if performance claims increase |
| **Local explosives license** | Pyro driver, pyro channels, motor | Per-jurisdiction; R2.8 manufacturing traveler must include handling license reference |
| **Wassenaar Arrangement** | Dual-use GNC software | Unlikely to apply to sub-scale sounding rocket; re-evaluate for full-scale |
| **National dual-use regulations** | Entire program in flight context | Jurisdiction-specific legal counsel required before each flight campaign |

**v0 legal status**: No external collaborations yet. Legal counsel engagement is an open issue in `BOARD_DECISION.md` §5.

---

## 7. Review & Update Cadence

| Trigger | Action |
|---|---|
| New part added to BOM | HW-L + Q-L must update this file **before** merge |
| Primary source EOL announcement | HW-L opens change-request session within 2 weeks |
| 2nd source qualification failure (HIL parity fails) | HW-L + Q-L must either add 3rd source or document single-source exception in §4 |
| Every 6 months (calendar) | HW-L reviews all entries; updates "Status" column; logs review in audit chain |

---

## 8. References

- `BOARD_DECISION.md` — commits to the BOM that this file tracks.
- `PENDING_PLAN.md` §7 — full BOM for `jihad-fc-v1`.
- `PROGRESS.md` §R4 — Tier-2 HIL bench (extends this matrix to HIL-specific parts).
- `manufacturing/INCOMING_QC.md` — incoming QC procedure (written in R2.8).
- `docs/system/SRS.yaml` — `SR-BRD-009` ("board has ≥ 2 supply chain sources").
- FLIGHT_AUTHORITY §3 — procedure for changing the BOM.

---

## 9. Signatures (v0 draft)

| Role | Name | UTC | Ed25519 signature |
|---|---|---|---|
| HW-L | *TBD* | — | — |
| Q-L | *TBD* | — | — |
| GNC-L (concurrence) | *TBD* | — | — |

v0 is non-binding. First binding revision applies when `jihad-fc-v1` BOM is frozen (before PCB fabrication, target end of month 2).
