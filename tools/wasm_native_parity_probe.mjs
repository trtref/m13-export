// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only (host-only test driver)
//
// wasm_native_parity_probe.mjs — J-PHYS.H10 (2026-06-06)
//
// Node.js driver that loads the JIHAD WASM module and emits a JSON
// dump of design-time aero primitives evaluated at a frozen set of
// inputs. The companion pytest (`test_wasm_native_parity_design_primitives.py`)
// spawns this script and compares its output to the same primitives
// evaluated through the Python pybind binding (which wraps the SAME
// native C++ symbols).
//
// What this proves (Rule #20 + R2 4-axis parity narrower scope):
//   * The Emscripten compile of `core_cpp/src/design/static_margin.cpp`
//     and friends produces bit-equivalent (or near-bit) results to the
//     host C++ compile of the same source — across the host and WASM
//     toolchains.
//
// What this does NOT prove (the deferred half of R2 parity):
//   * Full 6-DOF trajectory parity (Simulator + AeroTables + thrust
//     curve) is still tracked under
//     `MOCK_DEBT.yaml::physics-trajectory-4axis-parity-wasm-firmware-deferred`.
//     This probe demonstrates that the WASM-Node.js pipe WORKS and
//     produces deterministic output — building up to the full
//     trajectory parity in J-PHYS.F2.

import jihadCore from '../web/public/wasm/jihad_core.js';

const M = await jihadCore();

// Helper: clone a JS object that contains only numeric / enum fields,
// stripping internal proxy junk so JSON.stringify produces clean output.
function cleanCopy(o) {
  if (o === null || o === undefined) return o;
  if (typeof o === 'number' || typeof o === 'string') return o;
  const out = {};
  for (const k of Object.keys(o)) {
    out[k] = cleanCopy(o[k]);
  }
  return out;
}

const probes = {};

// ---------------------------------------------------------------------------
// Probe 1 — nose_contribution for each NoseShape.
// ---------------------------------------------------------------------------
const noseShapes = ['Conical', 'Ogive', 'Parabolic', 'VonKarman'];
probes.nose = {};
for (const shape of noseShapes) {
  const nose = {
    shape: M.NoseShape[shape],
    length_m: 0.30,
    base_diameter_m: 0.155,
  };
  const result = M.nose_contribution(nose);
  probes.nose[shape] = {
    CN_alpha_per_rad: result.CN_alpha_per_rad,
    x_cp_m_from_nose: result.x_cp_m_from_nose,
  };
}

// ---------------------------------------------------------------------------
// Probe 2 — fins_contribution for a baseline 4-fin set, swept over
// 3 semi-spans (test the aspect-ratio scaling).
// ---------------------------------------------------------------------------
probes.fins = {};
for (const s of [0.06, 0.10, 0.12]) {
  const fins = {
    count: 4,
    root_chord_m: 0.20,
    tip_chord_m: 0.10,
    semi_span_m: s,
    sweep_length_m: 0.05,
    position_from_nose_m: 1.70,
  };
  const result = M.fins_contribution(fins, 0.155, 0.155);
  probes.fins[`semi_span_${s.toFixed(2)}`] = {
    CN_alpha_per_rad: result.CN_alpha_per_rad,
    x_cp_m_from_nose: result.x_cp_m_from_nose,
  };
}

// ---------------------------------------------------------------------------
// Probe 3 — estimate_cd_from_fineness at canonical breakpoints.
// ---------------------------------------------------------------------------
probes.cd_fineness = {};
for (const fr of [3.0, 6.0, 10.0, 14.0, 20.0]) {
  probes.cd_fineness[`fr_${fr.toFixed(1)}`] = M.estimate_cd_from_fineness(fr);
}

// ---------------------------------------------------------------------------
// Probe 4 — atmo_density + speed_of_sound at canonical altitudes.
// (These are the US-1976 lookup wrappers used in the design-time
//  ballistic estimator path.)
// ---------------------------------------------------------------------------
probes.atmosphere = {};
for (const alt of [0.0, 5000.0, 10000.0, 20000.0, 40000.0]) {
  probes.atmosphere[`alt_${alt.toFixed(0)}`] = {
    density: M.atmo_density(alt),
    speed_of_sound: M.speed_of_sound(alt),
  };
}

// ---------------------------------------------------------------------------
// Emit as JSON to stdout. The pytest captures stdout and parses it.
// ---------------------------------------------------------------------------
console.log(JSON.stringify(cleanCopy(probes), null, 2));
