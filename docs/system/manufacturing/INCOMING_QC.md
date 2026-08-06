# INCOMING_QC — JIHAD batch acceptance procedure

<!-- @req SR-MFG-006 -->

> **Document ID**: `docs/system/manufacturing/INCOMING_QC.md`
> **Version**: 0.1.0 (2026-05-17 — initial)
> **DAL**: C (manufacturing record-keeping)
> **Authoritative SRs**: SR-MFG-001 (traveler) · SR-MFG-002 (BOM 2nd source) · SR-MFG-006 (IPC-A-610 inspection)
> **Tooling**: `py_glue/m13_py/server/manufacturing_traveler.py` · `tools/atp_runner.py`

This document is the single source of truth for **what JIHAD accepts at the dock**. It applies to every shipment that will end up in a flight stack:

| Batch type | What we accept | What we reject at the dock |
|---|---|---|
| Holybro Pixhawk 6X | sealed retail box, intact tamper seals, vendor cert printed inside lid | broken seal, dented case, missing cert, S/N not in vendor manifest |
| Featherweight Pyro Computer | sealed anti-static bag, firmware-version sticker matches BOM lock | seal opened, firmware label missing or mismatched |
| Holybro arm switch (or equivalent) | physical key + retention bracket present, contacts un-oxidised | bent contacts, missing key, paint chipped through bracket |
| JIHAD pyro shield (when shield project re-opens) | conforms to `BOM_jihad-pyro-shield-v1.csv`, JLCPCB QC report attached, IPC-A-610 Class 2 visual pass | any opens/shorts on AOI report, deviation from BOM, missing JLCPCB cert |
| COTS pyro initiators (igniter charges) | range-purchased, sealed manufacturer packaging, expiry date ≥ 6 months out | broken seal, expired stock, mishandled (dropped) |
| Lithium-polymer flight battery | sealed retail, factory-charged voltage in [3.7 V, 3.9 V] per cell, no swelling | swollen cell, sub-3.7 V at receipt, dented case |

> JIHAD **does not** manufacture FMU silicon; we accept Holybro's vendor-side ATP for the Pixhawk 6X itself. JIHAD's QC begins at the dock and continues through integration.

---

## 1 — Receipt logging (every shipment, every part)

For each shipment the receiver logs into the manufacturing traveler database via `POST /api/manufacturing/serialize` (J-R2.8.5/6):

| Field | Type | Example |
|---|---|---|
| `unit_kind` | enum | `pixhawk_6x` · `featherweight_pyro` · `arm_switch` · `jihad_pyro_shield_v1` · `pyro_initiator` · `battery_lipo` |
| `vendor_serial` | str | `HB-PX6X-20260301-04217` |
| `jihad_serial` | str (auto) | `JH-PX-2026-0017` (`JH-<kind2>-<year>-<seq>`) |
| `pcb_revision` | str | `v6X-R4` (Pixhawk) · `pyro-shield-v1` |
| `firmware_lock` | str | `0xa1b2c3d4` (vendor firmware SHA-256 first 8 hex) |
| `batch_qc_passed` | bool | `true` / `false` |
| `batch_qc_notes` | str | free-form (failures, deviations) |
| `received_by` | str | technician id (must match `data/operators/roster.yaml`) |
| `received_at_us` | uint | wall-clock microseconds since epoch |
| `bom_csv_sha256` | str | hash of the BOM CSV in effect at receipt time |

Every row signed into `data/audit/manufacturing_travelers.jsonl` (hash-chained per the audit pattern in `hw_build.py`).

---

## 2 — Visual inspection (IPC-A-610 Class 2)

Per SR-MFG-006. Done on every assembled board (JIHAD pyro shield) AND on the Pixhawk FMU at unboxing. The checklist below is binary pass/fail; ANY fail quarantines the unit per SR-MFG-004.

### 2.1 Pixhawk 6X (unboxing)

- [ ] Outer retail packaging intact, no crush damage
- [ ] Vendor tamper seal unbroken
- [ ] Vendor S/N legible on the case AND in the printed cert insert
- [ ] FMU + IO case both present, no dents
- [ ] All headers populated (no missing pins on AUX / MAIN / TELEM / CAN)
- [ ] No black dust / debris in connectors
- [ ] Case temperature at receipt < 35 °C (rules out hot-from-truck)

### 2.2 Featherweight Pyro Computer

- [ ] ESD bag sealed
- [ ] Firmware-version sticker matches `data/hw_catalog/sensors.yaml :: featherweight/pyro-computer .firmware_lock`
- [ ] Capacitor body no bulging, vent un-tripped
- [ ] All four ARM/FIRE screw terminals tight, threads clean
- [ ] Pin-out matches datasheet rev declared on the BOM lock

### 2.3 JIHAD pyro shield (when shield project re-opens)

- [ ] JLCPCB QC report attached and matches order S/N
- [ ] AOI scan: zero opens, zero shorts (JLC report)
- [ ] All SMD parts present per `BOM_jihad-pyro-shield-v1.csv` (visual or X-ray check on QFN body)
- [ ] All through-hole parts hand-soldered to IPC-A-610 Class 2 (no cold joints, no spikes, no untrimmed leads > 1.5 mm)
- [ ] Solder mask intact around all igniter terminals (no exposed copper near ARM/FIRE lines)
- [ ] Test points TP1..TP12 reachable with a probe (DNP allowed in flight, present in eng builds)
- [ ] Key-switch SW1 mounted, mechanically firm, key present
- [ ] Shorting-plug bypass connector J3 keyed correctly

### 2.4 COTS pyro initiators

- [ ] Manufacturer pack seal unbroken
- [ ] Each initiator's lead twist-locked together (short-circuit protection during transit)
- [ ] Expiry date stamped, ≥ 6 months out from receipt
- [ ] Lot number recorded into traveler

---

## 3 — Electrical incoming-QC (Pixhawk + shield only — initiators stay sealed)

Done on the bench with a multimeter + lab supply, BEFORE integration.

### 3.1 Pixhawk 6X — vendor self-test

1. Apply 5 V regulated supply to the SERVO rail (`SERVO RAIL POWER`) and 5 V to the FMU+IO USB ports.
2. Connect USB-C to a host PC, verify enumeration as a CDC-ACM device.
3. Run QGroundControl `Sensors → Calibration → Self-Test`. Every sensor (IMU primary + redundant pair, baro pair, internal mag, GPS) must return PASS.
4. Confirm Pixhawk firmware version printed by the bootloader matches `data/builds/<latest>/firmware.sha256` for the current build target.
5. Reject if any: sensor self-test fail, firmware mismatch, USB enumeration fails after two USB-cable swaps, or current draw at idle > 280 mA at 5 V.

### 3.2 JIHAD pyro shield — bench bring-up

1. Apply 5 V to the J1 power pin (Pixhawk-side rail), verify shield 3.3 V regulator output = 3.30 V ± 50 mV at TP3.
2. Confirm reset / brown-out chip (U8) holds the supervisor MCUs in reset until 3.3 V is stable.
3. SWD-attach to U1 and U2 in turn, verify Cortex-M0 part-ID matches `STM32F031` and bootloader is present.
4. Insert SW1 to the ARM position, verify both supervisors sample the same logic level (cross-check by reading the shared status register).
5. Apply 12 V regulated supply to J2 channel 1 with a 1 Ω dummy load (no pyro yet!), command FIRE from U1 over the debug port. Verify INA199 reports peak current = 12 A ± 0.5 A.
6. Remove SW1 (DISARM), repeat the FIRE command. Verify Q1 stays off (current < 1 mA on the dummy load).
7. Engage shorting plug J3, repeat the FIRE command. Verify K1 contacts short the igniter legs to ground regardless of Q1 state (must read 0 V across the dummy load).
8. Repeat steps 5–7 for channels 2, 3, 4.

Any single failure quarantines the board.

---

## 4 — Battery & high-current items

| Item | Check at receipt |
|---|---|
| LiPo flight battery | per-cell voltage in [3.7, 3.9] V; no swelling; capacity matches label (one full discharge cycle on the charger to ±5 %) |
| 5 V bus regulator (Holybro PM02D power module) | output = 5.00 V ± 50 mV at 8 A load; no thermal shutdown in 60 s |
| Servo bus capacitor (off-the-shelf 6800 µF 16 V) | ESR ≤ 50 mΩ at 100 kHz; no DC leakage > 1 µA at 12 V |

---

## 5 — Quarantine path (SR-MFG-004)

Any failure on §2 or §3 puts the unit into **quarantine**:

1. The traveler row's `batch_qc_passed` is set to `false` with explicit notes.
2. The unit is physically tagged with a red `QUARANTINE-<jihad_serial>` sticker.
3. The unit is moved to the quarantine bin (separate from flight stock).
4. An RCA (root-cause analysis) entry is opened in `data/audit/manufacturing_travelers.jsonl` with `action=quarantine` and the failure summary.
5. The unit cannot be released to flight stock until a second, independent operator runs the full §2 + §3 procedure again AND a third reviewer signs the release into the audit chain.
6. If the second attempt also fails the unit is **scrapped** — the traveler row's terminal state is `scrapped`, no further amendment allowed (per the immutability rule in SR-MFG-001).

---

## 6 — Tools used

- `POST /api/manufacturing/serialize` — register the unit + receipt row (J-R2.8.5)
- `POST /api/manufacturing/traveler/<jihad_serial>/event` — append every QC event to the traveler chain (J-R2.8.5)
- `python3 tools/atp_runner.py --procedure docs/system/manufacturing/ATP.md --unit <jihad_serial>` — interactive ATP harness (J-R2.8.8); the runner writes the per-step pass/fail back through the traveler API so the audit chain reflects every test
- `web/src/views/manufacturing/TravelerView.vue` — read-only Vue 3 view to inspect any unit's full history (J-R2.8.7)

---

## Change log

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1.0 | 2026-05-17 | J-R2.8.3 | initial doc — Pixhawk + COTS + shield batch acceptance procedure |
