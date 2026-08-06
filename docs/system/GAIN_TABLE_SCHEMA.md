# LQR gain artifact contract (JGTB v2)

> **Status:** authoritative execution format, version 2.0
> **Requirements:** SR-CTL-GAIN-TABLE-001, SR-CTL-GAIN-TABLE-002,
> SR-CTL-LQR-FLIGHT-READY-001
> **C++ authority:** `core_cpp/include/jihad/control/gain_table.hpp`

## 1. Safety purpose

The LQR controller is designed offline. Neither the firmware boot path nor the
control tick solves DARE or manufactures a generic fallback gain. The same
`gain_table.bin` bytes are consumed by:

- the signing margin gate;
- the simulator's scheduled-LQR path; and
- the flight firmware.

JGTB v2 is a sealed execution contract, not merely a list of gains. It carries
the plant and synthesis identity needed to prove which controller was checked:
vehicle id, source digest, sample period, state/input semantics, design choices,
per-anchor discrete `A/B`, `K/P`, and physical moment limits.

Legacy JGTB v1 blobs are rejected. A missing, malformed, wrong-vehicle,
wrong-period, unstable, or incomplete v2 artifact is a configuration failure;
firmware must keep the autopilot null and block arming.

## 2. Binary layout

All integers and IEEE-754 doubles are little-endian. The current loader accepts
exactly major/minor `2.0`, header size 160, and anchor size 904.

```text
GainTableHeader       160 bytes
GainTableAnchor[N]    N × 904 bytes
GainTableFooter         4 bytes (CRC32)
```

The total size is `160 + 904*N + 4`; a 50-anchor table is 45,364 bytes.
Anchors are row-major with Mach outermost and altitude innermost:
`index = i_mach * altitude_count + i_alt`.

### 2.1 Header (160 bytes)

| Offset | Size | Type | Field | Required value/meaning |
|---:|---:|---|---|---|
| 0 | 4 | u32 | `magic` | `0x4254474A` (`JGTB`) |
| 4 | 2 | u16 | `version_major` | `2` |
| 6 | 2 | u16 | `version_minor` | `0` |
| 8 | 2 | u16 | `state_dim` | `6` |
| 10 | 2 | u16 | `input_dim` | `3` |
| 12 | 4 | u32 | `mach_count` | non-zero |
| 16 | 4 | u32 | `altitude_count` | non-zero |
| 20 | 4 | u32 | `anchor_count` | exact product of axis counts |
| 24 | 4 | u32 | `anchor_size_bytes` | `904` exactly |
| 28 | 4 | u32 | `design_flags` | bit 0: include aerodynamic stiffness; all other bits zero |
| 32 | 8 | f64 | `design_dt_s` | finite, `(0, 1]`; must equal execution control period |
| 40 | 32 | bytes | `design_source_sha256` | non-zero digest of canonical vehicle/aero/atmosphere sources |
| 72 | 64 | char | `vehicle_id` | non-empty, NUL-terminated catalog id |
| 136 | 2 | u16 | `attitude_unit` | `1`: rad |
| 138 | 2 | u16 | `rate_unit` | `2`: rad/s |
| 140 | 2 | u16 | `input_unit` | `3`: N·m |
| 142 | 2 | u16 | `state_frame` | `1`: body FRD |
| 144 | 2 | u16 | `input_frame` | `1`: body FRD |
| 146 | 2 | u16 | `discretization` | `1`: forward Euler |
| 148 | 2 | u16 | `state_order` | `1`: attitude error, then body rate |
| 150 | 2 | u16 | `schedule_axes` | `1`: Mach, then altitude metres |
| 152 | 8 | f64 | `design_delta_max_rad` | finite in `(0, π/2]`; deflection used for moment authority |

The design-source digest covers the semantic rocket properties, the actually
consumed aerodynamic CSV inputs byte-for-byte, and the sealed atmosphere
profile. The generated `recommended_gnc.control_gain_table` registration block
is removed before canonicalising the vehicle YAML because it contains the
artifact hash itself; including it would make artifact registration
self-invalidating. Every other vehicle field remains covered. Synthesis choices
are carried explicitly in the other header fields and sealed by the artifact
hash. The signing gate recomputes the source digest and rejects drift.

### 2.2 Anchor (904 bytes)

| Offset | Size | Type | Field |
|---:|---:|---|---|
| 0 | 8 | f64 | `mach` |
| 8 | 8 | f64 | `altitude_m` |
| 16 | 144 | f64[3][6] | feedback `K`, row-major |
| 160 | 288 | f64[6][6] | Riccati solution `P`, row-major |
| 448 | 288 | f64[6][6] | exact discrete plant `A`, row-major |
| 736 | 144 | f64[6][3] | exact discrete plant `B`, row-major |
| 880 | 24 | f64[3] | roll/pitch/yaw `moment_max_nm` |

Every value must be finite and every moment limit must be positive. Higher-level
LQR loading additionally requires `P` symmetric PSD and verifies independently
that every stamped closed loop `A - B*K` is strictly Schur stable.

### 2.3 Footer

The final u32 is IEEE CRC32 (polynomial `0xEDB88320`, initial and final XOR
`0xFFFFFFFF`) over the complete header and anchor region, excluding the footer.
It is bit-identical to `zlib.crc32`.

## 3. Loader and execution contract

`load_gain_table` is `noexcept`, allocation-free, rejects on the first anomaly,
and leaves its output view empty on failure. Its stable outcomes are:

| Result | Rejection |
|---|---|
| `TooSmall` | no complete header/footer |
| `BadMagic` | not JGTB |
| `BadVersion` | not exactly 2.0 |
| `BadDimensions` | not 6-state/3-input |
| `BadAnchorCount` | empty axes, mismatch, or overflow |
| `BadAnchorSize` | record is not exactly 904 bytes |
| `LengthMismatch` | truncated or trailing data |
| `BadCrc` | payload corruption |
| `BadMetadata` | invalid identity/source/dt/units/frames/design metadata |
| `BadAnchor` | non-finite model/gain or non-positive authority |

Acceptance by the binary loader is necessary but not sufficient. The LQR
controller validates `P` and `A-BK`; the 2-D scheduler validates its complete
rectangular grid. Firmware then checks `vehicle_id` against the loaded catalog
and `design_dt_s == 1 / control_rate_hz` within `1e-12`. Any failure destroys
the provisional LQR object and is an arming blocker. Runtime interpolation uses
the same bilinear weights for both `K` and `moment_max_nm`.

## 4. Design and signing

Fleet artifacts are generated from each vehicle's physical model with:

```bash
PYTHONPATH=py_glue python3 tools/build_gain_schedule.py \
  --rocket <catalog_id> --controller lqr \
  --mach-grid <...> --alt-grid <...> --dt <control_period_s>
```

The JSON sidecar is inspection/provenance output; the packed binary is the sole
execution input. `tools/dare_offline_runner.py` and
`tools/pack_gain_table.py` maintain a generic deterministic loader canary under
`data/gain_tables/`; it is not a vehicle-specific flight fallback.

For a scheduled LQR design, signing decodes the exact candidate bytes and:

1. checks vehicle id, source digest, units/frames, discretization, design flags,
   deflection authority, and sample period;
2. re-derives live `A/B` and moment limits at every artifact anchor and compares
   them with the stamped values;
3. evaluates the actual bilinearly scheduled `K` at every knot and all adjacent
   edge/cell midpoints (`(2*M-1) × (2*H-1)` points); and
4. binds the exact artifact SHA-256 and margin evidence into the signed draft
   hash.

A static gain cannot stand in for a scheduled candidate. A waiver cannot bypass
missing vehicle identity, source/model mismatch, or artifact decoding failure.

## 5. DARE validity contract

Offline DARE success requires more than a small equation residual. The kernel
rejects non-finite or non-symmetric inputs, non-PSD `Q`, non-PD or ill-conditioned
`R`, uncontrollable/undetectable unstable modes, symplectic-pencil eigenvalues on
or too near the unit circle, non-PSD `P`, non-finite `K`, excessive normalized
residual, and any non-Schur `A-BK`. The flight source set contains no DARE or
`try_from_params` symbol.

## 6. Compatibility policy

JGTB v2 is deliberately exact:

- unknown minor versions are rejected;
- wider/shorter anchors are rejected;
- any field reorder or semantic change requires a new major version; and
- adding metadata requires a coordinated writer, C++/Python loader, signer,
  simulator, firmware, and test update before the version changes.
