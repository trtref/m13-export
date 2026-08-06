// SPDX-License-Identifier: Apache-2.0
// jihad/wasm/wasm_sim_bindings.cpp — Embind exports for the runtime Simulator
// (Phase R4.1).
//
// CATEGORY: design_only
//
// Surfaces the same C++ ``jihad::sim::Simulator`` that backs the FastAPI
// ``/api/runs`` and ``/ws/telemetry`` endpoints, so the Vue UI can drive a
// browser-side simulation with bit-exact parity to the native build. Critically
// it exposes the **R4.0 operator-in-the-loop command channel**
// (``set_fin_command`` / ``clear_fin_command`` / ``set_control_mode``) so
// future ``Page44Cinema`` "Live mode" can latch operator overrides without a
// network round-trip.
//
// Exported surface (post-R4.1):
//
//   Enums:
//     ControlMode { Auto, Manual, Hybrid }
//
//   Value objects (passed as plain JS objects):
//     SimConfig          — dt, duration, history_min_dt, stop_on_ground_impact,
//                          ground_altitude_m, log_history
//     SnapshotJs         — POD projection of SimSnapshot with vectors
//                          flattened to [x,y,z]/[w,x,y,z] arrays
//
//   Class:
//     Simulator
//       .initialize(pos[3], vel[3], quat[4], omega[3], mass=-1)
//       .step(finCmd[4]) -> bool
//       .snapshot()      -> SnapshotJs
//       .time()          -> double
//       .flightPhase()   -> int
//       .setFinCommand(finCmd[4])
//       .clearFinCommand()
//       .hasFinOverride()
//       .lastFinOverride() -> [f0, f1, f2, f3]
//       .setControlMode(mode)
//       .controlMode()   -> ControlMode
//
//   Free function:
//     createDefaultSimulator(SimConfig) -> Simulator
//        Internally builds the Qabthah1-equivalent rocket (single-stage tactical
//        preset) so the JS caller never has to wire up six model objects. The
//        factory mirrors ``py_glue/m13_py/server/presets.py::build_simulator``
//        — same model constants, same default actuator + flight-phase config.
//
// JS-side shape (after `import jihadCore from './jihad_core.js'`):
//
//     const core = await jihadCore();
//     const cfg = { dt: 0.01, duration: 5.0, historyMinDt: 0.05,
//                   stopOnGroundImpact: false, groundAltitudeM: 0.0,
//                   logHistory: false };
//     const sim = core.createDefaultSimulator(cfg);
//     sim.initialize([0, 0, 0], [0, 0, -50],
//                    [Math.cos(Math.PI/4), 0, Math.sin(Math.PI/4), 0],
//                    [0, 0, 0], -1);
//     while (sim.step([0, 0, 0, 0])) {
//         const snap = sim.snapshot();
//         // snap.t, snap.posNed, snap.velNed, snap.quat, ...
//     }
//
// @req SR-UX-060 live commands accepted on the WASM Simulator
// @req SR-UX-061 control mode switch accepted on the WASM Simulator
// @req SR-PER-WASM-001 native ↔ WASM parity (bit-exact for ULP ≤ 4 over 1000 steps)

#include <emscripten/bind.h>

#include <array>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "jihad/design/design_spec.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/simulator.hpp"
#include "wasm_source_fingerprint.hpp"

using namespace emscripten;

namespace {

// ---------------------------------------------------------------------------
// SnapshotJs — flat-vector projection of SimSnapshot for JS consumption.
// Eigen vectors are flattened so the binding does not need any custom Eigen
// marshalling on the JS side.
// ---------------------------------------------------------------------------
struct SnapshotJs {
    double t = 0.0;
    std::vector<double> posNed{0.0, 0.0, 0.0};
    std::vector<double> velNed{0.0, 0.0, 0.0};
    std::vector<double> quat{1.0, 0.0, 0.0, 0.0};
    std::vector<double> omegaBody{0.0, 0.0, 0.0};
    double mass = 0.0;
    double thrust = 0.0;
    double altitude = 0.0;
    // J-CINEMA.2.1 — body-frame specific force (a_inertial − g_inertial, i.e.
    // the sum of all non-gravitational forces ÷ mass). This is what an
    // accelerometer reads; |.|/g0 is the true g-load. Mirrors the simulator's
    // own peak_g_load computation (forces_body/mass — Rule #23). Excludes
    // gravity (added separately in equations_of_motion.cpp).
    std::vector<double> specificForceBodyMS2{0.0, 0.0, 0.0};
    // J-CINEMA.2.3 — airspeed-based dynamic pressure (Pa) computed by the C++
    // aero model (0.5·ρ·|V_air|²). Exposed so the HUD reads the physics truth
    // instead of recomputing from groundspeed.
    double dynamicPressurePa = 0.0;
    // J-R7.35.7 — free-stream Mach number computed by the C++ simulator
    // (|V_air| / a(altitude) with the full ISA model + per-vehicle aero).
    // Exposed so the HUD / sonic-cone read the physics truth instead of
    // recomputing from groundspeed + a 7-point ISA table client-side.
    double machNumber = 0.0;
    int flightPhase = 0;
    std::vector<double> finDeflections{0.0, 0.0, 0.0, 0.0};
    bool anySaturated = false;
    bool motorAnomaly = false;
    // J-MOC Phase 2 — aero diagnostics for the operator HUD (AoA + drag tiles).
    // `alpha` is the angle of attack in RAD (the HUD converts to deg, matching
    // the codebase convention of exposing physics truth + transforming in the
    // view layer). `dragForceN` is the wind-axis drag force in N, forwarded
    // verbatim from the C++ aero model (Rule #36 — genuine, not a client
    // recompute). Both default 0 so a stale module degrades gracefully.
    double alpha = 0.0;
    double dragForceN = 0.0;
};

SnapshotJs project(const jihad::sim::SimSnapshot& s) {
    SnapshotJs out;
    out.t          = s.t;
    out.posNed     = {s.pos_ned(0), s.pos_ned(1), s.pos_ned(2)};
    out.velNed     = {s.vel_ned(0), s.vel_ned(1), s.vel_ned(2)};
    out.quat       = {s.quat(0), s.quat(1), s.quat(2), s.quat(3)};
    out.omegaBody  = {s.omega_body(0), s.omega_body(1), s.omega_body(2)};
    out.mass       = s.mass;
    out.thrust     = s.thrust;
    out.altitude   = s.altitude;
    // J-CINEMA.2.1 — specific force = forces_body / mass (forces_body is aero +
    // thrust + RCS + magnus per simulator.cpp; gravity is NOT included).
    const double m_eff = s.mass > 1e-9 ? s.mass : 1e-9;
    out.specificForceBodyMS2 = {
        s.forces_body(0) / m_eff,
        s.forces_body(1) / m_eff,
        s.forces_body(2) / m_eff,
    };
    // J-CINEMA.2.3 — airspeed-based dynamic pressure straight from the aero model.
    out.dynamicPressurePa = s.dynamic_pressure;
    // J-R7.35.7 — Mach number straight from the simulator (set at simulator.cpp
    // out_snap->mach). No client-side recompute drift.
    out.machNumber = s.mach;
    out.flightPhase = s.flight_phase;
    out.finDeflections = {
        s.fin_deflections(0), s.fin_deflections(1),
        s.fin_deflections(2), s.fin_deflections(3),
    };
    out.anySaturated = s.any_saturated;
    out.motorAnomaly = s.motor_anomaly;
    // J-MOC Phase 2 — aero diagnostics straight from the simulator snapshot.
    out.alpha = s.alpha;
    out.dragForceN = s.drag_force_n;
    return out;
}

// ---------------------------------------------------------------------------
// Simulator wrapper — owns the 6 physics models so JS callers only see one
// object. Equivalent to what ``presets.build_simulator`` does in Python.
// ---------------------------------------------------------------------------
class SimulatorJs {
   public:
    SimulatorJs(std::shared_ptr<jihad::sim::Simulator> sim,
                // Keep references so the shared_ptrs the simulator captured
                // outlive any JS-side mishandling.
                std::shared_ptr<jihad::dynamics::AtmosphereModel> atm,
                std::shared_ptr<jihad::dynamics::PropulsionModel> prop,
                std::shared_ptr<jihad::dynamics::AerodynamicsModel> aero,
                std::shared_ptr<jihad::dynamics::ActuatorModel> act,
                std::shared_ptr<jihad::dynamics::FlightPhaseManager> phase,
                std::shared_ptr<jihad::dynamics::MassPropertiesModel> mass,
                std::shared_ptr<jihad::dynamics::RocketDynamics> dyn)
        : sim_(std::move(sim)),
          atm_(std::move(atm)),
          prop_(std::move(prop)),
          aero_(std::move(aero)),
          act_(std::move(act)),
          phase_(std::move(phase)),
          mass_(std::move(mass)),
          dyn_(std::move(dyn)) {}

    // Accept inputs as JS arrays (passed via emscripten::val) — much cheaper
    // for the caller than constructing a VectorDouble per call. We convert
    // once internally; ownership stays on the JS side.
    void initialize(emscripten::val pos, emscripten::val vel,
                    emscripten::val quat, emscripten::val omega,
                    double mass = -1.0) {
        const auto p = emscripten::convertJSArrayToNumberVector<double>(pos);
        const auto v = emscripten::convertJSArrayToNumberVector<double>(vel);
        const auto q = emscripten::convertJSArrayToNumberVector<double>(quat);
        const auto w = emscripten::convertJSArrayToNumberVector<double>(omega);
        if (p.size() != 3 || v.size() != 3 || w.size() != 3) {
            throw std::invalid_argument("pos/vel/omega must have 3 components");
        }
        if (q.size() != 4) {
            throw std::invalid_argument("quat must have 4 components (w,x,y,z)");
        }
        sim_->initialize(jihad::Vector3(p[0], p[1], p[2]),
                         jihad::Vector3(v[0], v[1], v[2]),
                         jihad::Vector4(q[0], q[1], q[2], q[3]),
                         jihad::Vector3(w[0], w[1], w[2]),
                         mass);
    }

    bool step(emscripten::val fin_cmd) {
        const auto c = emscripten::convertJSArrayToNumberVector<double>(fin_cmd);
        if (c.size() != 4) {
            throw std::invalid_argument("fin_cmd must have 4 components");
        }
        std::array<jihad::Scalar, 4> cmd{c[0], c[1], c[2], c[3]};
        return sim_->step(cmd);
    }

    SnapshotJs snapshot() const { return project(sim_->snapshot()); }
    double time() const noexcept { return sim_->time(); }
    int flightPhase() const noexcept { return sim_->flight_phase(); }

    // R4.0 — operator-in-the-loop command channel.
    void setFinCommand(emscripten::val fin_cmd) {
        const auto c = emscripten::convertJSArrayToNumberVector<double>(fin_cmd);
        if (c.size() != 4) {
            throw std::invalid_argument("fin_cmd must have 4 components");
        }
        std::array<jihad::Scalar, 4> cmd{c[0], c[1], c[2], c[3]};
        sim_->set_fin_command(cmd);
    }

    void clearFinCommand() noexcept { sim_->clear_fin_command(); }
    bool hasFinOverride() const noexcept { return sim_->has_fin_override(); }

    std::vector<double> lastFinOverride() const {
        const auto a = sim_->last_fin_override();
        return {a[0], a[1], a[2], a[3]};
    }

    void setControlMode(jihad::sim::ControlMode mode) noexcept {
        sim_->set_control_mode(mode);
    }
    jihad::sim::ControlMode controlMode() const noexcept {
        return sim_->control_mode();
    }

    // ---- J-WEP Phase 2 — Launch-platform constraint (parity with pybind) -
    // Mirrors `Simulator::attach_launcher` from
    // `py_glue/bindings/jihad_py_module.cpp:8820` so the browser-side
    // preview has the same physical knowledge as the server-side run.
    //
    // Config is passed as a JSON STRING (the caller does
    // `JSON.stringify(cfg)`); we parse via nlohmann::json on the C++ side.
    // This intentionally bypasses the `emscripten::val` → JSON conversion
    // path (the only pitfall the J-WEP plan flags) — JS already has a
    // canonical, lossless JSON serializer and the registry factory takes
    // `nlohmann::json` directly. Must be called BEFORE `initialize()`.
    // `free_body` is treated as no-launcher (Rule #20 bit-exact legacy).
    //
    // @req SR-LAUNCH-IFACE-001 SR-LAUNCH-METRICS-001 — pattern P7 close
    void attachLauncher(const std::string& launcher_id,
                        const std::string& cfg_json) {
        nlohmann::json cfg;
        if (cfg_json.empty()) {
            cfg = nlohmann::json::object();
        } else {
            try {
                cfg = nlohmann::json::parse(cfg_json);
            } catch (const nlohmann::json::parse_error& e) {
                throw std::invalid_argument(
                    std::string("attachLauncher: invalid cfg JSON: ") + e.what());
            }
        }
        sim_->attach_launcher_model(
            jihad::sim::launchers::launcher_registry().create(launcher_id, cfg));
    }

    bool hasLauncher() const noexcept { return sim_->has_launcher(); }
    bool launcherReleased() const noexcept { return sim_->launcher_released(); }

    // The 4 Rule #17 launcher metrics captured at release (all-zero before
    // release / no-launcher path). Mirror of pybind's dict return — here we
    // surface a flat value_object so JS callers see {exitVelocityMps, …}
    // directly. Idempotent: subsequent calls return the same captured values.
    jihad::sim::launchers::LauncherReleaseMetrics launcherReleaseMetrics() const {
        return sim_->launcher_release_metrics();
    }

    // ---- J-WEP Phase 3 — Thrust-vector misalignment (parity with pybind) -
    // Mirrors `Simulator::set_thrust_misalignment` (simulator.hpp:848).
    // Two-scalar surface — trivial mirror; live-tuning preview may set this
    // to inject the operator-chosen misalignment between steps.
    void setThrustMisalignment(double pitch_rad, double yaw_rad) noexcept {
        sim_->set_thrust_misalignment(pitch_rad, yaw_rad);
    }

   private:
    std::shared_ptr<jihad::sim::Simulator> sim_;
    std::shared_ptr<jihad::dynamics::AtmosphereModel> atm_;
    std::shared_ptr<jihad::dynamics::PropulsionModel> prop_;
    std::shared_ptr<jihad::dynamics::AerodynamicsModel> aero_;
    std::shared_ptr<jihad::dynamics::ActuatorModel> act_;
    std::shared_ptr<jihad::dynamics::FlightPhaseManager> phase_;
    std::shared_ptr<jihad::dynamics::MassPropertiesModel> mass_;
    std::shared_ptr<jihad::dynamics::RocketDynamics> dyn_;
};

// ---------------------------------------------------------------------------
// Default-rocket factory — thin Embind wrapper around the shared
// `jihad::sim::build_default_simulator` helper. The factory builds a
// Qabthah1-equivalent rocket with the same constants as the host-side
// parity runner so native ↔ WASM parity is bit-exact by construction.
// ---------------------------------------------------------------------------
SimulatorJs createDefaultSimulator(jihad::sim::SimConfig cfg) {
    auto bundle = jihad::sim::build_default_simulator(cfg);
    return SimulatorJs(
        bundle.simulator,    bundle.atmosphere,    bundle.propulsion,
        bundle.aerodynamics, bundle.actuator,      bundle.flight_phase,
        bundle.mass_properties, bundle.dynamics);
}

std::string physicsBuildFingerprint() {
    return JIHAD_WASM_SOURCE_FINGERPRINT;
}

// ---------------------------------------------------------------------------
// J-CINEMA.1.1 — spec-driven factory (option (د) pragmatic-swap). Builds the
// SAME Qabthah1 synthetic baseline as createDefaultSimulator, then swaps the
// four DesignSpec scalars (mass_dry, propellant, peak thrust, burn
// time) via the shared `design_spec_to_overrides` helper (Rule #23). The aero
// grid + inertia tensor stay synthetic (MOCK_DEBT::cinema-live-aero-from-
// default-factory-synthetic). When the spec carries the factory defaults the
// output is bit-exact with createDefaultSimulator (Rule #20).
// ---------------------------------------------------------------------------
SimulatorJs createSimulatorFromSpec(jihad::design::DesignSpec spec,
                                    jihad::sim::SimConfig cfg) {
    auto bundle = jihad::sim::build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        jihad::sim::design_spec_to_overrides(spec));
    return SimulatorJs(
        bundle.simulator,    bundle.atmosphere,    bundle.propulsion,
        bundle.aerodynamics, bundle.actuator,      bundle.flight_phase,
        bundle.mass_properties, bundle.dynamics);
}

// ---------------------------------------------------------------------------
// J-CINEMA.1.1-AERO-C — catalog-aero-aware factory (Option C closure).
//
// Builds the in-browser Simulator from BOTH the user's DesignSpec scalars
// (mass / propellant / thrust / burn — option د carries) AND the catalog
// truth aero grid + reference areas + inertia tensor (option ج carries).
// The Cinema fetches the aero side via
// `GET /api/rockets/{rocket_id}/wasm-aero-config` and passes the resulting
// `WasmAeroOverrides` here so the in-browser physics matches the REST
// `/api/runs` path byte-for-byte (Rule #51 cross-source KPI parity +
// Rule #85 visual-physics coupling: spec_in_constructor MECHANISM, plus
// aero_in_constructor for the SAVED-vehicle path).
//
// Unsaved drafts (no `serverId` on `useVehicleStore`) skip the fetch and
// fall back to `createSimulatorFromSpec` (option د scalars-only). The
// banner (Rule #85 advisory) disambiguates which path is live for the
// operator.
// ---------------------------------------------------------------------------
SimulatorJs createSimulatorFromSpecAndAero(
        jihad::design::DesignSpec spec,
        jihad::sim::DefaultSimAeroOverrides aero_ov,
        jihad::sim::SimConfig cfg) {
    auto bundle = jihad::sim::build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        jihad::sim::design_spec_to_overrides(spec),
        std::move(aero_ov));
    return SimulatorJs(
        bundle.simulator,    bundle.atmosphere,    bundle.propulsion,
        bundle.aerodynamics, bundle.actuator,      bundle.flight_phase,
        bundle.mass_properties, bundle.dynamics);
}

}  // namespace

EMSCRIPTEN_BINDINGS(jihad_sim) {
    // J-WASM-FRESHNESS — the loader rejects any artifact whose embedded
    // physics-source identity differs from the generated frontend contract.
    function("physicsBuildFingerprint", &physicsBuildFingerprint);

    // Default ctor SimConfig + flat field set.
    value_object<jihad::sim::SimConfig>("SimConfig")
        .field("dt",                  &jihad::sim::SimConfig::dt)
        .field("duration",            &jihad::sim::SimConfig::duration)
        .field("historyMinDt",        &jihad::sim::SimConfig::history_min_dt)
        .field("logHistory",          &jihad::sim::SimConfig::log_history)
        .field("stopOnGroundImpact",  &jihad::sim::SimConfig::stop_on_ground_impact)
        .field("groundAltitudeM",     &jihad::sim::SimConfig::ground_altitude_m);

    // R4.0 — control mode enum exposed under the same name JS callers see
    // in pybind (Auto / Manual / Hybrid).
    enum_<jihad::sim::ControlMode>("ControlMode")
        .value("Auto",   jihad::sim::ControlMode::Auto)
        .value("Manual", jihad::sim::ControlMode::Manual)
        .value("Hybrid", jihad::sim::ControlMode::Hybrid);

    // SimSnapshot projection — flat std::vector fields marshalled as JS
    // arrays via register_vector below.
    register_vector<double>("VectorDouble");

    value_object<SnapshotJs>("SnapshotJs")
        .field("t",              &SnapshotJs::t)
        .field("posNed",         &SnapshotJs::posNed)
        .field("velNed",         &SnapshotJs::velNed)
        .field("quat",           &SnapshotJs::quat)
        .field("omegaBody",      &SnapshotJs::omegaBody)
        .field("mass",           &SnapshotJs::mass)
        .field("thrust",         &SnapshotJs::thrust)
        .field("altitude",       &SnapshotJs::altitude)
        .field("specificForceBodyMS2", &SnapshotJs::specificForceBodyMS2)
        .field("dynamicPressurePa",    &SnapshotJs::dynamicPressurePa)
        .field("machNumber",     &SnapshotJs::machNumber)
        .field("flightPhase",    &SnapshotJs::flightPhase)
        .field("finDeflections", &SnapshotJs::finDeflections)
        .field("anySaturated",   &SnapshotJs::anySaturated)
        .field("motorAnomaly",   &SnapshotJs::motorAnomaly)
        // J-MOC Phase 2 — AoA (rad) + wind-axis drag (N) for the HUD tiles.
        .field("alpha",          &SnapshotJs::alpha)
        .field("dragForceN",     &SnapshotJs::dragForceN);

    // J-WEP Phase 2 — Launcher release metrics, flat for JS consumption.
    // Field names mirror the pybind dict keys (jihad_py_module.cpp:8849-8853)
    // converted to camelCase per the embind convention used everywhere else
    // in this file (machNumber, dynamicPressurePa, etc.).
    value_object<jihad::sim::launchers::LauncherReleaseMetrics>(
        "LauncherReleaseMetrics")
        .field("exitVelocityMps",
               &jihad::sim::launchers::LauncherReleaseMetrics::exit_velocity_mps)
        .field("tipOffOmegaRadS",
               &jihad::sim::launchers::LauncherReleaseMetrics::tip_off_omega_rad_s)
        .field(
            "initialDispersionCepM",
            &jihad::sim::launchers::LauncherReleaseMetrics::initial_dispersion_cep_m)
        .field("releaseTimeS",
               &jihad::sim::launchers::LauncherReleaseMetrics::release_time_s);

    class_<SimulatorJs>("Simulator")
        .function("initialize",       &SimulatorJs::initialize)
        .function("step",             &SimulatorJs::step)
        .function("snapshot",         &SimulatorJs::snapshot)
        .function("time",             &SimulatorJs::time)
        .function("flightPhase",      &SimulatorJs::flightPhase)
        // R4.0 surface.
        .function("setFinCommand",    &SimulatorJs::setFinCommand)
        .function("clearFinCommand",  &SimulatorJs::clearFinCommand)
        .function("hasFinOverride",   &SimulatorJs::hasFinOverride)
        .function("lastFinOverride",  &SimulatorJs::lastFinOverride)
        .function("setControlMode",   &SimulatorJs::setControlMode)
        .function("controlMode",      &SimulatorJs::controlMode)
        // J-WEP Phase 2 — Launch-platform parity (pattern P7 close).
        // @req SR-LAUNCH-IFACE-001 SR-LAUNCH-METRICS-001
        .function("attachLauncher",         &SimulatorJs::attachLauncher)
        .function("hasLauncher",            &SimulatorJs::hasLauncher)
        .function("launcherReleased",       &SimulatorJs::launcherReleased)
        .function("launcherReleaseMetrics", &SimulatorJs::launcherReleaseMetrics)
        // J-WEP Phase 3 — thrust-vector misalignment (live-tuning surface).
        .function("setThrustMisalignment",  &SimulatorJs::setThrustMisalignment);

    function("createDefaultSimulator", &createDefaultSimulator);
    // J-CINEMA.1.1 — option (د) pragmatic-swap: build the Simulator from the
    // user's DesignSpec (mass/thrust/burn scalars) so Cinema Live physics
    // tracks the authored vehicle (Rule #85 spec_in_constructor coupling).
    // The DesignSpec value_object is registered in wasm_bindings.cpp; Embind
    // resolves it across TUs within the same module.
    function("createSimulatorFromSpec", &createSimulatorFromSpec);

    // J-CINEMA.1.1-AERO-C — Option C: catalog-truth aero + inertia + ref
    // areas bundle from `GET /api/rockets/{id}/wasm-aero-config`. Field
    // names use camelCase to match the TS DTO emitted by the Cinema's
    // sim-api `fetchWasmAeroConfig` wrapper (which snake_case-to-camelCase
    // converts the server's snake_case JSON before passing to WASM).
    //
    // The std::vector<double> fields below (machAxis, alphaAxisDeg,
    // ca/cn/cmGrid) reuse the `register_vector<double>("VectorDouble")`
    // registration above. Embind keys vector registrations by the C++
    // ELEMENT TYPE (std::vector<double>), NOT the JS label — registering
    // std::vector<double> a second time under any name throws
    // "Cannot register type 'X' twice" during initRuntime() and aborts the
    // ENTIRE module load, leaving every design-feedback badge blank
    // (static margin / T/W / range / max-g). Do NOT add another
    // register_vector<double> here. (J-DESIGN-FEEDBACK-WASM-FIX)
    value_object<jihad::sim::DefaultSimAeroOverrides>("WasmAeroOverrides")
        .field("machAxis",       &jihad::sim::DefaultSimAeroOverrides::mach_axis)
        .field("alphaAxisDeg",   &jihad::sim::DefaultSimAeroOverrides::alpha_axis_deg)
        .field("caGrid",         &jihad::sim::DefaultSimAeroOverrides::ca_grid)
        .field("cnGrid",         &jihad::sim::DefaultSimAeroOverrides::cn_grid)
        .field("cmGrid",         &jihad::sim::DefaultSimAeroOverrides::cm_grid)
        .field("sRefM2",         &jihad::sim::DefaultSimAeroOverrides::s_ref_m2)
        .field("lRefM",          &jihad::sim::DefaultSimAeroOverrides::l_ref_m)
        .field("dBodyM",         &jihad::sim::DefaultSimAeroOverrides::d_body_m)
        .field("ixxFullKgM2",    &jihad::sim::DefaultSimAeroOverrides::ixx_full_kg_m2)
        .field("iyyFullKgM2",    &jihad::sim::DefaultSimAeroOverrides::iyy_full_kg_m2)
        .field("izzFullKgM2",    &jihad::sim::DefaultSimAeroOverrides::izz_full_kg_m2)
        .field("ixxEmptyKgM2",   &jihad::sim::DefaultSimAeroOverrides::ixx_empty_kg_m2)
        .field("iyyEmptyKgM2",   &jihad::sim::DefaultSimAeroOverrides::iyy_empty_kg_m2)
        .field("izzEmptyKgM2",   &jihad::sim::DefaultSimAeroOverrides::izz_empty_kg_m2)
        .field("xcgFullM",       &jihad::sim::DefaultSimAeroOverrides::xcg_full_m)
        .field("xcgEmptyM",      &jihad::sim::DefaultSimAeroOverrides::xcg_empty_m);

    function("createSimulatorFromSpecAndAero", &createSimulatorFromSpecAndAero);
}
