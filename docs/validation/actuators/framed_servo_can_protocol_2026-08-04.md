# Framed servo Classic-CAN protocol evidence — 2026-08-04

## Source

- Operator-supplied file: `/home/yoga/FULL/RAJ.txt`
- Captured size: 1155 bytes
- SHA-256: `976f8c171fd035a96cb9be3dce2d6d8a5768d7094d8435480c630b76580e66d4`
- Evidence type: software protocol source, not physical/HIL evidence

The source identifies no actuator manufacturer or part number. The JIHAD
driver is therefore named for the wire contract and remains configurable and
board-neutral; this record must not be used to infer a physical actuator
identity or flight-validation level.

## Transcribed command contract

For each commanded channel, the source emits one Classic CAN 2.0A data frame:

- standard 11-bit identifier: default sequence `0x101 + channel_index`;
- DLC: 5;
- bit-rate switching: disabled;
- transmit-event recording: disabled;
- payload: `[sync_id, id_low7, position_high7, position_low7, checksum7]`;
- `sync_id = 0x80 | 0x08 | ((servo_id >> 7) & 0x03)`;
- `checksum7 = XOR(payload[0..3]) & 0x7f`.

The supplied function consumes already-quantized `Pos[]` values and does not
define a CAN feedback frame. The generic `IServo` adapter defaults its optional
engineering conversion to center 8191, 40 counts/degree and ±25 degrees based
on the matching retained 7-bit actuator protocol, while exposing all of those
values as constructor configuration. `read_feedback()` consequently reports
`NOT_SUPPORTED`; commanded positions are never presented as measurements.

## Validation boundary

Wire packing, domain rejection, four-channel ordering, non-finite input
rejection and transmit-error propagation are host-tested. No loopback capture,
actuator response, electrical-layer check or HIL motion test is present, so the
physical validation level remains `catalog_only`.
