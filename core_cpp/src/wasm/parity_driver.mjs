// SPDX-License-Identifier: Apache-2.0
// parity_driver.mjs — WASM ↔ pybind11 parity driver for the DESIGN layer.
//
// J-AUDIT-GREEN (2026-07-04): the founding audit found this driver absent —
// `py_glue/tests/test_wasm_parity.py` (13 tests) was module-skipping
// EVERYWHERE ("WASM parity driver missing"), so the four-axis parity claim
// (C++ native ↔ pybind ↔ WASM ↔ embedded, AGENTS.md §2) had no WASM leg in
// practice. The driver is now CHECKED IN (Rule #15 root-cause: a generated-
// but-never-generated file can never gate) and the test points at this
// source path; only the WASM artefact itself (core_cpp/build-wasm/, git-
// ignored) still gates the run.
//
// Protocol (matches test_wasm_parity.py::run_wasm):
//   stdin : JSON array of cases  [{id, spec|null, op, args?: [...]}, ...]
//   stdout: JSON array of results [{id, value}, ...]
//
// `value` is a scalar for scalar ops, a plain object for value_object
// results (Embind marshals value_object → POJO), and an array for
// check_couplings.
//
// IMPORTANT (Embind value_object marshalling): JS → WASM conversion reads
// EVERY registered field — a missing field throws. The test's spec JSON
// deliberately omits the post-founding fields (has_wing / wing /
// payload_mass_kg), so `buildSpec` fills the C++ defaults for anything
// absent (bit-exact with the pybind side, Rule #20). Same for GncSummary.
//
// CATEGORY: design_only
// @req SR-UX-040, SR-PER-005

import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
// Driver source lives in core_cpp/src/wasm/; the Emscripten artefact lands
// in core_cpp/build-wasm/. Allow an env override for exotic layouts.
const MODULE_PATH = process.env.JIHAD_WASM_JS ??
    join(HERE, "..", "..", "build-wasm", "jihad_core.js");

const { default: jihadCore } = await import(MODULE_PATH);
const core = await jihadCore();

// C++ default Mach for compute_static_margin (static_margin.hpp:99). Embind
// binds the FULL arity — JS must always pass mach explicitly.
const K_DEFAULT_DESIGN_TIME_MACH = 0.3;

// C++ WingSetGeom defaults (design_spec.hpp:98) — used when the case spec
// omits the wing block entirely.
const DEFAULT_WING = {
    count: 2,
    root_chord_m: 0.40,
    tip_chord_m: 0.20,
    span_m: 1.00,
    sweep_deg: 25.0,
    position_from_nose_m: 2.00,
    incidence_deg: 0.0,
};

const DEFAULT_FIN = {
    count: 0,
    root_chord_m: 0.0,
    tip_chord_m: 0.0,
    semi_span_m: 0.0,
    sweep_length_m: 0.0,
    position_from_nose_m: 0.0,
};

function buildSpec(specJson) {
    const s = specJson ?? {};
    return {
        nose: {
            shape: core.NoseShape[s.nose.shape],
            length_m: s.nose.length_m,
            base_diameter_m: s.nose.base_diameter_m,
        },
        body: { ...s.body },
        fins_tail: { ...DEFAULT_FIN, ...s.fins_tail },
        has_canard: s.has_canard ?? false,
        fins_canard: { ...DEFAULT_FIN, ...(s.fins_canard ?? {}) },
        has_wing: s.has_wing ?? false,
        wing: { ...DEFAULT_WING, ...(s.wing ?? {}) },
        mass_dry_kg: s.mass_dry_kg,
        mass_propellant_kg: s.mass_propellant_kg,
        payload_mass_kg: s.payload_mass_kg ?? 0.0,
        xcg_dry_m: s.xcg_dry_m,
        xcg_full_m: s.xcg_full_m,
        thrust_max_N: s.thrust_max_N,
        burn_time_s: s.burn_time_s,
    };
}

function buildMission(m) {
    return {
        launch_angle_deg: m.launch_angle_deg ?? 90.0,
        has_target: m.has_target ?? false,
        target_moving: m.target_moving ?? false,
        target_range_m: m.target_range_m ?? 0.0,
    };
}

function buildGnc(g) {
    return {
        has_guidance_terminal: g.has_guidance_terminal ?? false,
        uses_canards: g.uses_canards ?? false,
        control_bandwidth_hz: g.control_bandwidth_hz ?? 0.0,
        pn_gain: g.pn_gain ?? 3.0,
        allocation_backend: g.allocation_backend ?? "",
        passive_guidance_backend: g.passive_guidance_backend ?? "",
        n_demanded_g: g.n_demanded_g ?? 0.0,
        n_achievable_g: g.n_achievable_g ?? 0.0,
        hinge_moment_per_fin_Nm: g.hinge_moment_per_fin_Nm ?? 0.0,
        actuator_torque_max_Nm: g.actuator_torque_max_Nm ?? 0.0,
        actuator_rate_max_dps: g.actuator_rate_max_dps ?? 0.0,
        actuator_delta_max_deg: g.actuator_delta_max_deg ?? 0.0,
        actuator_torque_safety_factor: g.actuator_torque_safety_factor ?? 0.0,
    };
}

function buildBallisticOptions(o) {
    return {
        dt_s: o.dt_s,
        max_t_s: o.max_t_s,
        launch_angle_deg: o.launch_angle_deg,
        cd_override: o.cd_override ?? 0.0,
    };
}

function dispatch(c) {
    const args = c.args ?? [];
    switch (c.op) {
        case "compute_static_margin_calibers_full_tank":
            return core.compute_static_margin_calibers_full_tank(buildSpec(c.spec));
        case "compute_static_margin_calibers_dry":
            return core.compute_static_margin_calibers_dry(buildSpec(c.spec));
        case "compute_static_margin": {
            const frac = args[0];
            const mach = args.length > 1 ? args[1] : K_DEFAULT_DESIGN_TIME_MACH;
            return core.compute_static_margin(buildSpec(c.spec), frac, mach);
        }
        case "compute_tw_ratio":
            return core.compute_tw_ratio(buildSpec(c.spec), args[0]);
        case "compute_tw_ratio_liftoff":
            return core.compute_tw_ratio_liftoff(buildSpec(c.spec));
        case "compute_tw_ratio_burnout":
            return core.compute_tw_ratio_burnout(buildSpec(c.spec));
        case "estimate_ballistic_3dof":
            return core.estimate_ballistic_3dof(
                buildSpec(c.spec), buildBallisticOptions(args[0]));
        case "atmo_density":
            return core.atmo_density(args[0]);
        case "speed_of_sound":
            return core.speed_of_sound(args[0]);
        case "valid_range_for_field":
            // NB: WASM wrapper signature is (field, spec) — field FIRST.
            return core.valid_range_for_field(args[0], buildSpec(c.spec));
        case "check_couplings":
            return core.check_couplings(
                buildSpec(c.spec), buildMission(args[0]), buildGnc(args[1]));
        default:
            throw new Error(`parity_driver: unknown op '${c.op}'`);
    }
}

let input = "";
process.stdin.setEncoding("utf-8");
for await (const chunk of process.stdin) input += chunk;

const cases = JSON.parse(input);
const results = cases.map((c) => {
    try {
        return { id: c.id, value: dispatch(c) };
    } catch (e) {
        // Fail loud (Rule #13): surface the failing case id + message.
        throw new Error(`case '${c.id}' (op=${c.op}): ${e?.message ?? e}`);
    }
});
process.stdout.write(JSON.stringify(results));
