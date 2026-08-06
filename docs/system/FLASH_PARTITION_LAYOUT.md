# Flash Partition Layout — Authority-Separated Packages

> **Current authority**: board linker scripts +
> `py_glue/m13_py/server/firmware_upload.py`.
> **Architecture**: R7-005, Rule #75, Rule #87, Rule #96, Rule #120.

The STM32H7 layouts expose only the regions that exist in the live linker
scripts. Firmware is the normal upload artifact, calibration is independently
writable. The signed GNC region and the BoardEventBinding region are writable
runtime authority payloads in the release uploader. The optional exact-byte
scheduled-gain companion has a real bounded consumer but remains non-writable
until its own transfer/read-back contract is closed. Raw VehicleDesign and
SimulationScenario data never reach the board.

## Production bank-2 layout

| Sector | Address | Linker region | Payload and authority |
|---|---|---|---|
| 0 | `0x08100000` | reserved | no live payload authority; former operational-mission slot removed |
| 1 | `0x08120000` | `FLIGHT_GNC_SEC` | signed `FlightGncPackage` (`JGNC`); release uploader writes and verifies, boot gate validates before any event authority |
| 2 | `0x08140000` | `GAIN_TBL_SEC` | optional JGTB/JTLS/JTLQ companion bytes; format/SHA-256/length/design cadence are sealed by `FlightGncPackage`, and the board parser/selected-controller consumer exist, but production transfer/read-back is still absent |
| 3 | `0x08160000` | `BOARD_EVENT_BINDING_SEC` | signed `BoardEventBindingPackage` (`JBEB`); release uploader writes and verifies, boot gate validates GNC/hardware/firmware pins before board-event coordinator can consume it |
| 4 | `0x08180000` | reserved | no live payload authority |
| 5 | `0x081A0000` | reserved | no live payload authority |
| 6 | `0x081C0000` | reserved | no live payload authority; former operational-mission slot removed |
| 7 | `0x081E0000` | `CAL_SECTION` | independently signed sensor calibration, writable only by calibration authority |

Every region is 128 KiB. Pixhawk 6X and MicoAir reserve bank-1 sector 0 for
the PX4 bootloader and provide 896 KiB application flash. Badr3 and mPilot use
1024 KiB application flash. Bank-2 package addresses are identical.

## Update semantics

- Firmware, `FlightGncPackage`, and `BoardEventBindingPackage` are the live
  release upload artifacts. The uploader writes each section independently and
  records verify-after-write evidence. JEXE v2 is rejected before the first
  write and is not decoded by the boot gate.
- `GAIN_TBL_SEC` is not an independent authority or a fallback parameter
  source. The board reads exactly `byte_length`, recomputes SHA-256, verifies
  format and design cadence against the signed JGNC binding, and mounts the
  schedule only on the compatible selected controller. Missing, extra,
  substituted, or incompatible bytes block arming.
- OperationalMission v1 has no linker region, uploader descriptor, transport,
  prepare/commit path, or board consumer. A future ground-station event/pyro
  contract must obtain new regions and validation as a separate change.
- Calibration uses a separate key and lifecycle. It is not part of
  FlightRelease or OperationalMission authority.
- Reserved sectors must remain absent from upload descriptors until a new
  typed payload category, linker symbol, loader, consumer, and release policy
  are approved together.

## Linker symbols

The board runtime uses linker-exported symbols rather than hard-coded
addresses:

- `_flight_gnc_section_start/end/size`
- `_gain_table_section_start/end/size`
- `_board_event_binding_section_start/end/size`
- `_cal_section_start/end/size`

These sections are `NOLOAD`; executable firmware remains in the application
FLASH region, while package bytes are written and verified independently.

## Required validation

1. `py_glue/tests/test_firmware_upload_board_layout.py` parses the live linker
   regions for every supported board and enforces the exact authority set.
2. Containment tests prove that JEXE v2 cannot reach a write/subprocess and
   that the boot gate contains no retired JEXE activation path.
3. Board semantic-adapter tests validate signed GNC semantics and recognize
   the historical JEXE marker only to return `contained_schema`; no JEXE body
   is decoded or activated.
4. Gain-table loader and FlightBindings tests prove exact length/digest/format/
   cadence checks, compatible controller mounting, and fail-closed behavior
   when any signed evidence or artifact byte differs. Physical ARM/HIL evidence
   remains tracked by `flight-gnc-scheduled-controller-package-hil`.
5. Rule #120 rejects reintroduction of retired operational-mission loaders,
   dual slots, aggregate release paths, or event sequencers.

The canonical live category list is
`docs/system/BOARD_PAYLOAD_INVENTORY.yaml`: firmware,
flight_gnc_package, board_event_binding_package, its
gain_schedule_artifact companion, and calibration_package. Historical
flight_execution_package and operational_mission_package rows are retained as
explicit `n_a` non-goals outside the production allow-list.
