# ATP — Acceptance Test Procedure (JIHAD integrated flight unit)

> **Document ID**: `docs/system/manufacturing/ATP.md`
> **Version**: 0.1.0 (2026-05-17 — initial)
> **DAL**: B (pyro test points), C (everything else)
> **Authoritative SRs**: SR-MFG-003 (≥ 60 automated check points), SR-MFG-004 (failure quarantines unit), SR-MFG-005 (calibration data persisted)
> **Tooling**: `tools/atp_runner.py` parses this file and persists results into the traveler database via `POST /api/manufacturing/traveler/<jihad_serial>/event`.

This document is the deterministic, machine-parsable Acceptance Test Procedure for **one integrated JIHAD flight unit**. Each step is a numbered `### ATP-NNN — <title>` block whose body declares:

- `kind`: `automatic` (runner executes), `bench` (runner prompts, operator confirms), or `visual` (operator inspects)
- `severity`: `critical` (failure quarantines), `major` (failure quarantines unless waived by reviewer), `minor` (failure recorded but unit can ship)
- `requires`: shells, instruments, or files the step needs
- `pass_if`: the canonical pass criterion in human prose
- a body with operator instructions

The runner parses each `### ATP-NNN — ...` header (NNN is zero-padded 3 digits) and the YAML front-matter inside the immediately-following code fence. The 60+ steps below are the source of truth.

---

## ATP-001 — Open traveler

```atp
kind: automatic
severity: critical
requires: [traveler_api]
pass_if: "POST /api/manufacturing/traveler/<jihad_serial>/event with action=atp_start returns 200"
```

Runner opens the unit's traveler chain by appending an `atp_start` event with the running `bom_csv_sha256`, the ATP file SHA-256, and the operator id.

## ATP-002 — Confirm BOM hash lock

```atp
kind: automatic
severity: critical
requires: [bom_csv]
pass_if: "SHA-256 of docs/system/manufacturing/BOM_jihad-pyro-shield-v1.csv matches the hash recorded at receipt"
```

If the BOM changed between receipt and ATP, the run aborts: the unit must be re-received against the new BOM.

## ATP-003 — Confirm Pixhawk firmware hash lock

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "Pixhawk reported firmware SHA-256 first-8-hex matches the firmware_lock recorded at receipt"
```

## ATP-004 — Confirm Featherweight Pyro firmware hash lock

```atp
kind: bench
severity: critical
requires: [usb_featherweight]
pass_if: "operator confirms vendor-printed firmware-version sticker matches the lock recorded at receipt"
```

## ATP-005 — Visual: Pixhawk case integrity

```atp
kind: visual
severity: major
requires: []
pass_if: "no dents, no cracks, no signs of opening"
```

## ATP-006 — Visual: shield IPC-A-610 Class 2

```atp
kind: visual
severity: critical
requires: []
pass_if: "operator certifies the shield passes the IPC-A-610 Class 2 checklist in INCOMING_QC §2.3"
```

## ATP-007 — Visual: shorting plug J3 connector seating

```atp
kind: visual
severity: critical
requires: []
pass_if: "shorting plug seats fully and locks; no daylight visible between plug and PCB"
```

## ATP-008 — Visual: key-switch SW1 motion

```atp
kind: visual
severity: major
requires: []
pass_if: "key inserts smoothly, both DISARMED and ARMED positions feel detented, key cannot be removed in ARMED position"
```

## ATP-009 — Bench: shield 3.3 V rail

```atp
kind: bench
severity: critical
requires: [multimeter, bench_psu]
pass_if: "TP3 reads 3.30 V ± 50 mV at the Pixhawk-side 5 V rail = 5.00 V ± 100 mV"
```

## ATP-010 — Bench: shield 5 V boost rail (continuity bias)

```atp
kind: bench
severity: major
requires: [multimeter, bench_psu]
pass_if: "TP5 reads 5.00 V ± 100 mV at no-load"
```

## ATP-011 — Bench: brown-out chip holds reset

```atp
kind: bench
severity: major
requires: [oscilloscope, bench_psu]
pass_if: "supervisor MCU resets cleanly when the 3.3 V rail crosses 2.93 V on a 100 ms ramp"
```

## ATP-012 — Bench: U1 SWD enumerate

```atp
kind: automatic
severity: critical
requires: [swd_probe]
pass_if: "ST-Link reports STM32F031 with the JIHAD supervisor firmware SHA-256 first-8-hex matching the BSP lock"
```

## ATP-013 — Bench: U2 SWD enumerate

```atp
kind: automatic
severity: critical
requires: [swd_probe]
pass_if: "ST-Link reports STM32F031 with the JIHAD supervisor firmware SHA-256 first-8-hex matching the BSP lock"
```

## ATP-014 — Bench: U1 + U2 cross-vote read agreement

```atp
kind: bench
severity: critical
requires: [swd_probe]
pass_if: "operator triggers arm switch, both supervisors report ARMED simultaneously within 5 ms of each other"
```

## ATP-015 — Bench: arm-switch debouncer hold time

```atp
kind: bench
severity: major
requires: [function_generator, oscilloscope]
pass_if: "5 ms bounce burst on the SW1 input does not propagate to the GPIO sample (U3 Schmitt holds the signal stable)"
```

## ATP-016 — Bench: shorting-plug master inhibit (with plug seated)

```atp
kind: bench
severity: critical
requires: [bench_psu, multimeter, dummy_load_1ohm]
pass_if: "with J3 shorting plug seated, commanding FIRE results in < 1 mA flowing through the dummy load on channel 1"
```

## ATP-017 — Bench: channel-1 FIRE current sense

```atp
kind: bench
severity: critical
requires: [bench_psu, dummy_load_1ohm, current_clamp]
pass_if: "FIRE channel 1 (J3 removed) drives 12 V at 12 A ± 0.5 A peak into a 1 Ω dummy load for ≥ 50 ms"
```

## ATP-018 — Bench: channel-2 FIRE current sense

```atp
kind: bench
severity: critical
requires: [bench_psu, dummy_load_1ohm, current_clamp]
pass_if: "FIRE channel 2 drives 12 V at 12 A ± 0.5 A peak for ≥ 50 ms"
```

## ATP-019 — Bench: channel-3 FIRE current sense

```atp
kind: bench
severity: critical
requires: [bench_psu, dummy_load_1ohm, current_clamp]
pass_if: "FIRE channel 3 drives 12 V at 12 A ± 0.5 A peak for ≥ 50 ms"
```

## ATP-020 — Bench: channel-4 FIRE current sense

```atp
kind: bench
severity: critical
requires: [bench_psu, dummy_load_1ohm, current_clamp]
pass_if: "FIRE channel 4 drives 12 V at 12 A ± 0.5 A peak for ≥ 50 ms"
```

## ATP-021 — Bench: continuity bias on dead channel

```atp
kind: bench
severity: critical
requires: [multimeter]
pass_if: "with no initiator wired to channel 1, continuity sense reports `open`"
```

## ATP-022 — Bench: continuity bias on shorted channel

```atp
kind: bench
severity: critical
requires: [bench_psu]
pass_if: "with a 1 Ω resistor on channel 1, continuity sense reports `ok` and reads within ±10 % of expected 1.0 Ω"
```

## ATP-023 — Bench: arm-without-continuity refused

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "with no initiator and no dummy load, `PyroController::check_continuity` returns false and the state machine refuses fire"
```

## ATP-024 — Bench: arm-without-launch-authority refused

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "with no `mark_launch_authority` token, `PyroController::fire` returns LaunchAuthorityMissing"
```

## ATP-025 — Bench: arm-without-arm-switch refused

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "with key in DISARMED, `PyroArmingController::try_authorize` returns KeyNotInserted"
```

## ATP-026 — Bench: countdown abort-at-any-time

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "operator-issued abort at T-5s makes try_authorize return CountdownAborted; sticky after reset() until a new cycle"
```

## ATP-027 — Bench: two-person rule — same operator id refused

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "two signatures from the same operator_id return OperatorsNotDistinct"
```

## ATP-028 — Bench: two-person rule — stale signature refused

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "signature older than `signature_max_age_us` returns SignatureStaleA / SignatureStaleB"
```

## ATP-029 — Bench: fire-pulse clamp

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk, oscilloscope]
pass_if: "request 5 ms pulse, observe ≥ 50 ms (config min); request 2 s pulse, observe ≤ 250 ms (config max)"
```

## ATP-030 — Bench: sticky-fired guard

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "second fire() after a successful one returns AlreadyFired; only reset() clears"
```

## ATP-031 — Bench: Pixhawk + shield USB enumeration together

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk, usb_shield_debug]
pass_if: "shield in J1 socket, Pixhawk on USB-C, both ports enumerate cleanly and the shield's GPIO appears in `gpioinfo` output"
```

## ATP-032 — Bench: IMU sensor self-test

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "primary + 2 redundant IMUs all return PASS in QGroundControl Sensors panel"
```

## ATP-033 — Bench: barometer self-test

```atp
kind: automatic
severity: major
requires: [usb_pixhawk]
pass_if: "dual baros return PASS; their reported pressure agrees within 50 Pa"
```

## ATP-034 — Bench: magnetometer self-test

```atp
kind: automatic
severity: minor
requires: [usb_pixhawk]
pass_if: "internal mag returns PASS in QGC"
```

## ATP-035 — Bench: GPS module fix acquisition

```atp
kind: bench
severity: minor
requires: [usb_pixhawk, gps_antenna]
pass_if: "GPS reports 3D fix with ≥ 8 satellites and HDOP < 2 within 90 s of cold boot"
```

## ATP-036 — Bench: power-monitor reading

```atp
kind: automatic
severity: major
requires: [usb_pixhawk]
pass_if: "INA226 reports voltage within 50 mV of bench multimeter reading at three current draws (idle, 1 A, 3 A)"
```

## ATP-037 — Bench: servo PWM output 1 (channel 1)

```atp
kind: bench
severity: major
requires: [oscilloscope]
pass_if: "main output 1 commanded to 1500 µs reads 1500 ± 5 µs at 50 Hz"
```

## ATP-038 — Bench: servo PWM output 2

```atp
kind: bench
severity: major
requires: [oscilloscope]
pass_if: "main output 2 at 1500 µs reads 1500 ± 5 µs"
```

## ATP-039 — Bench: servo PWM output 3

```atp
kind: bench
severity: major
requires: [oscilloscope]
pass_if: "main output 3 at 1500 µs reads 1500 ± 5 µs"
```

## ATP-040 — Bench: servo PWM output 4

```atp
kind: bench
severity: major
requires: [oscilloscope]
pass_if: "main output 4 at 1500 µs reads 1500 ± 5 µs"
```

## ATP-041 — Bench: AUX output 5 (pyro arm gpio)

```atp
kind: bench
severity: critical
requires: [multimeter]
pass_if: "AUX 5 toggles 0 V ↔ 3.3 V on shell command; line is HIGH only when both supervisors agree"
```

## ATP-042 — Bench: AUX output 6 (pyro fire gpio)

```atp
kind: bench
severity: critical
requires: [multimeter]
pass_if: "AUX 6 toggles 0 V ↔ 3.3 V on shell command; line is HIGH only when both supervisors AND the launch-authority token agree"
```

## ATP-043 — Bench: SD card mount + write

```atp
kind: automatic
severity: major
requires: [usb_pixhawk, sd_card]
pass_if: "Pixhawk creates /APM/LOGS, writes a 1 MiB test pattern, reads back bit-identical"
```

## ATP-044 — Bench: telemetry UART loopback

```atp
kind: bench
severity: major
requires: [usb_pixhawk, telemetry_radio]
pass_if: "Pixhawk → ground radio link reports RSSI > -90 dBm at 1 m bench distance"
```

## ATP-045 — Bench: CAN bus enumeration

```atp
kind: bench
severity: minor
requires: [usb_pixhawk, can_terminator]
pass_if: "with 120 Ω terminator on FDCAN1, `dronecan-gui-tool` enumerates the FMU's UAVCAN node id"
```

## ATP-046 — Calibration: gyro bias

```atp
kind: automatic
severity: major
requires: [usb_pixhawk, level_table]
pass_if: "10-second stationary capture returns bias < 0.05 °/s per axis"
```

## ATP-047 — Calibration: accel six-position

```atp
kind: bench
severity: major
requires: [usb_pixhawk, fixture_six_pos]
pass_if: "QGC six-position calibration completes with offsets < 0.1 g per axis and scale within 1 ± 0.02 per axis"
```

## ATP-048 — Calibration: magnetometer ellipsoid

```atp
kind: bench
severity: minor
requires: [usb_pixhawk]
pass_if: "QGC ellipsoid fit residual < 5 % of full-scale"
```

## ATP-049 — Calibration: store to traveler

```atp
kind: automatic
severity: critical
requires: [traveler_api]
pass_if: "ATP-046, -047, -048 results land in the traveler row's `calibration` blob; flash-time loader can read them back"
```

## ATP-050 — Software: BIT (built-in test) PASS

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "`BitRunner` reports all-pass on the full sensor + actuator + clock + heap chain"
```

## ATP-051 — Software: heap-guard tripwire

```atp
kind: automatic
severity: major
requires: [usb_pixhawk]
pass_if: "Debug build with JIHAD_HEAP_CHECK_STRICT=1 boots and aborts on intentional bad alloc within `NoAllocScope`"
```

## ATP-052 — Software: watchdog liveness

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "stop the GNC thread, IWDG triggers a reset within 1.5 × the watchdog window; reset reason on reboot reads `iwdg`"
```

## ATP-053 — Software: parameter store integrity

```atp
kind: automatic
severity: major
requires: [usb_pixhawk]
pass_if: "100 round-trip writes to a non-DAL-A parameter all sign correctly and survive power-cycle"
```

## ATP-054 — Software: live param two-person rule (flight mode)

```atp
kind: automatic
severity: critical
requires: [usb_pixhawk]
pass_if: "with JIHAD_PARAMETERS_FLIGHT_MODE=1, PUT to a DAL-A param without X-Approver-Signature returns HTTP 403 + audit reject row"
```

## ATP-055 — Software: pyro MCDC coverage gate (host)

```atp
kind: automatic
severity: major
requires: [host_dev_box]
pass_if: "`cmake --build core_cpp/build-cov --target coverage_pyro_mcdc` exits 0 (100 % line + 100 % branch on pyro_controller + pyro_arming)"
```

## ATP-056 — Software: GNC tick deadline (1 kHz)

```atp
kind: automatic
severity: major
requires: [usb_pixhawk]
pass_if: "wcet_monitor reports no deadline miss in a 60-second 1 kHz closed-loop tick"
```

## ATP-057 — Mechanical: airframe mount torque

```atp
kind: bench
severity: major
requires: [torque_driver]
pass_if: "each of the four M3 standoffs torqued to 0.5 N·m ± 0.05 N·m; no thread strip"
```

## ATP-058 — Mechanical: cable strain relief

```atp
kind: visual
severity: major
requires: []
pass_if: "every cable bundle has ≥ 5 mm slack at every connector; no fibre stress on solder joints"
```

## ATP-059 — Mechanical: pyro initiator wiring (DRY RUN — no live initiator)

```atp
kind: visual
severity: critical
requires: []
pass_if: "with the shorting plug seated, an operator-followed dry-run wiring of dummy initiators leaves no exposed metal and routes the leads away from RF antennas by ≥ 50 mm"
```

## ATP-060 — Environmental: temperature soak (optional, Tier-2)

```atp
kind: bench
severity: minor
requires: [thermal_chamber]
pass_if: "60-min soak at +50 °C and -10 °C; sensor noise stays within ±2× typical, no boot failures on power-cycle at temperature"
```

## ATP-061 — Environmental: vibration table (optional, Tier-2)

```atp
kind: bench
severity: minor
requires: [vibration_table]
pass_if: "30-min sweep 5..2000 Hz at 5 g RMS; no fastener loss, no electrical anomalies, no boot failures"
```

## ATP-062 — Close: traveler ship-or-quarantine

```atp
kind: automatic
severity: critical
requires: [traveler_api]
pass_if: "if every critical step passed → POST event action=atp_ship; otherwise action=quarantine with RCA notes"
```

---

## Severity policy (SR-MFG-004)

| Severity | Failure ⇒ |
|---|---|
| `critical` | unit immediately to **quarantine**, RCA required, two-operator + reviewer release |
| `major` | unit to **quarantine**, single-reviewer release if the failure can be re-run and passes |
| `minor` | failure logged, unit may ship; minor-failure counter on the unit must be ≤ 3 |

---

## How the runner consumes this document

`tools/atp_runner.py` parses every `### ATP-NNN — <title>` header followed by an `atp` fenced code block. The YAML block declares `kind`, `severity`, `requires`, and `pass_if`. The runner:

1. Walks steps in numeric order
2. For `kind: automatic` — runs a hard-coded handler keyed by ATP id (or a generic "ask traveler API to confirm")
3. For `kind: bench` / `kind: visual` — prompts the operator on the console
4. After each step, appends an `atp_step` event into the traveler chain with the result
5. On any `critical` failure or > 3 `minor` failures, finalises the traveler with `action=quarantine`; otherwise `action=atp_ship`

The CI mode (`--mode ci`) auto-pass-stubs every `bench` / `visual` step; CI verifies only the document is parseable and the runner's exit code matches the synthetic results.

---

## Change log

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1.0 | 2026-05-17 | J-R2.8.4 | initial — 62 ATP steps covering pyro shield + Pixhawk + GNC + calibration + mechanical |
