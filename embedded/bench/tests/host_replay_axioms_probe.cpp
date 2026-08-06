// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/tests/host_replay_axioms_probe.cpp
// @req SR-FLIGHT-PACKAGE-002
//
// J-PIPELINE.E2E.AXIOMS-VERIFICATION — small JSON probe used by the
// Python end-to-end test.  It builds the production flight bindings
// (`build_flight_bindings`), injects the host-replay IMU/sink plumbing,
// runs the real `register_flight_tasks` scheduler, and emits the first
// 100 actuator samples plus the four axiom facts the test asserts.

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

#include "host_replay.hpp"

#include "embedded/firmware/flight_bindings.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/runtime/sim_snapshot_source.hpp"

namespace {

using jihad::Scalar;

constexpr Scalar kG = 9.80665;

void copy_id(char* dst, std::size_t cap, const char* src) noexcept {
    if (cap == 0) return;
    std::size_t i = 0;
    for (; i + 1 < cap && src[i] != '\0'; ++i) {
        dst[i] = src[i];
    }
    dst[i] = '\0';
}

double arg_value(int argc, char** argv, const std::string& key, double fallback) {
    const std::string prefix = "--" + key + "=";
    for (int i = 1; i < argc; ++i) {
        const std::string cur(argv[i]);
        if (cur.rfind(prefix, 0) == 0) {
            return std::strtod(cur.c_str() + prefix.size(), nullptr);
        }
    }
    return fallback;
}

std::size_t arg_size(int argc, char** argv, const std::string& key,
                     std::size_t fallback) {
    const double parsed = arg_value(argc, argv, key, static_cast<double>(fallback));
    return parsed > 0.0 ? static_cast<std::size_t>(parsed) : fallback;
}

struct RuntimePackages final {
    jihad::runtime::FlightGncRuntimePackage gnc{};
};

RuntimePackages make_packages(int argc, char** argv) noexcept {
    RuntimePackages packages{};
    copy_id(packages.gnc.navigation_id, sizeof(packages.gnc.navigation_id),
            "ekf15");
    copy_id(packages.gnc.control_id, sizeof(packages.gnc.control_id),
            "pid-cascade");
    copy_id(packages.gnc.allocation_id, sizeof(packages.gnc.allocation_id),
            "fins");
    packages.gnc.guidance_segment_count = 1u;
    auto& segment = packages.gnc.guidance_program[0];
    copy_id(segment.law_id, sizeof(segment.law_id), "pn");
    copy_id(segment.guard_id, sizeof(segment.guard_id), "immediate");
    copy_id(segment.reference_epoch, sizeof(segment.reference_epoch),
            "law_default");
    copy_id(segment.preactivation_policy,
            sizeof(segment.preactivation_policy), "law_default");
    copy_id(segment.reset_policy, sizeof(segment.reset_policy), "law_default");
    packages.gnc.runtime_parameter_count = 3u;
    const char* paths[] = {"guidance.pn_gain", "guidance.accel_cmd_max",
                           "allocation.fin_q_dyn_floor_pa"};
    const char* units[] = {"1", "m/s2", "Pa"};
    const double values[] = {
        arg_value(argc, argv, "pn-gain", 5.0),
        arg_value(argc, argv, "accel-cmd-max", 80.0),
        arg_value(argc, argv, "fin-q-dyn-floor", 75.0),
    };
    for (std::size_t index = 0u; index < 3u; ++index) {
        copy_id(packages.gnc.runtime_parameters[index].path,
                sizeof(packages.gnc.runtime_parameters[index].path), paths[index]);
        copy_id(packages.gnc.runtime_parameters[index].unit,
                sizeof(packages.gnc.runtime_parameters[index].unit), units[index]);
        packages.gnc.runtime_parameters[index].value = values[index];
    }
    packages.gnc.scheduler_rates = {
        arg_value(argc, argv, "nav-rate-hz", 1000.0),
        arg_value(argc, argv, "guidance-rate-hz", 100.0),
        arg_value(argc, argv, "control-rate-hz", 250.0),
        arg_value(argc, argv, "control-rate-hz", 250.0),
        arg_value(argc, argv, "telemetry-rate-hz", 50.0),
        arg_value(argc, argv, "health-rate-hz", 10.0),
    };
    for (std::size_t phase = 0u; phase < 3u; ++phase) {
        for (std::size_t sensor = 0u; sensor < 4u; ++sensor) {
            auto& row = packages.gnc.sensor_acceptance[
                packages.gnc.sensor_acceptance_count++];
            row.phase = static_cast<jihad::runtime::FlightSensorPhase>(phase);
            row.sensor = static_cast<jihad::runtime::FlightSensorKind>(sensor);
            row.accepted = true;
        }
    }
    return packages;
}

std::vector<jihad::bench::CannedImuSample> make_stream(std::size_t n) {
    std::vector<jihad::bench::CannedImuSample> out;
    out.reserve(n);
    for (std::size_t i = 0; i < n; ++i) {
        jihad::bench::CannedImuSample s;
        s.t = static_cast<Scalar>(i) * Scalar{0.001};
        s.accel[2] = -kG;
        s.has_accel = true;
        out.push_back(s);
    }
    return out;
}

class KinematicSnapshotSource final : public jihad::runtime::ISimSnapshotSource {
public:
    jihad::gnc::SimSnapshot latest() noexcept override {
        const std::size_t i = idx_.fetch_add(1, std::memory_order_relaxed);
        const Scalar t = static_cast<Scalar>(i) * Scalar{0.001};
        jihad::gnc::SimSnapshot s;
        s.position = jihad::gnc::StoredVec3(250.0 * t, 0.0, 0.0);
        s.velocity = jihad::gnc::StoredVec3(250.0, 0.0, 0.0);
        s.quaternion = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        s.angular_velocity = jihad::gnc::StoredVec3::Zero();
        s.mass = 85.0;
        s.thrust = 0.0;
        s.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -kG);
        s.has_accel_body = true;
        // FlightTasks takes phase authority from the navigation snapshot.
        // Setting only FlightTaskBindings::flight_phase became stale once the
        // richer sim-source path began propagating the snapshot's phase; the
        // default Pad value gated the intended PN/control exercise to neutral.
        s.flight_phase = 5;
        return s;
    }

private:
    std::atomic<std::size_t> idx_{0};
};

void emit_json_string(const char* value) {
    std::cout << '"';
    for (const char* p = value; *p != '\0'; ++p) {
        if (*p == '"' || *p == '\\') {
            std::cout << '\\';
        }
        std::cout << *p;
    }
    std::cout << '"';
}

void emit_series(const std::vector<double>& values) {
    std::cout << '[';
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << values[i];
    }
    std::cout << ']';
}

}  // namespace

int main(int argc, char** argv) {
    const std::size_t max_samples = arg_size(argc, argv, "samples", 100);
    const std::size_t stream_samples =
        arg_size(argc, argv, "stream-samples", 5000);

    const RuntimePackages packages = make_packages(argc, argv);

    jihad::firmware::FlightBindingsOwnership owned =
        jihad::firmware::build_flight_bindings(packages.gnc);

    jihad::gnc::TargetState target;
    target.pos_ned_launch = jihad::gnc::StoredVec3(800.0, 250.0, -120.0);
    target.has_pos_ned_launch = true;
    target.vel_ned = jihad::gnc::StoredVec3::Zero();
    target.moving = false;
    owned.bindings.target = target;
    KinematicSnapshotSource snapshot_source;
    owned.bindings.sim_source = &snapshot_source;

    jihad::bench::HostReplayConfig cfg;
    cfg.max_control_samples = max_samples;
    cfg.wallclock_budget_ms = 3000;
    cfg.nav_rate_hz = packages.gnc.scheduler_rates.nav_hz;
    cfg.guidance_rate_hz = packages.gnc.scheduler_rates.guidance_hz;
    cfg.control_rate_hz = packages.gnc.scheduler_rates.control_hz;

    const auto replay = jihad::bench::run_host_replay(
        owned.bindings, make_stream(stream_samples), cfg);

    const auto* fins =
        dynamic_cast<const jihad::gnc::FinAllocator*>(owned.allocator.get());

    std::size_t finite_count = 0;
    std::size_t nonzero_count = 0;
    for (const double v : replay.fin_commands) {
        if (std::isfinite(v)) {
            ++finite_count;
        }
        if (std::fabs(v) > 1.0e-12) {
            ++nonzero_count;
        }
    }

    std::cout << std::setprecision(17);
    std::cout << "{";
    std::cout << "\"ok\":" << (replay.ok ? "true" : "false") << ',';
    std::cout << "\"error\":";
    emit_json_string(replay.error.c_str());
    std::cout << ',';
    std::cout << "\"algorithm_ids\":{";
    std::cout << "\"nav\":";
    emit_json_string(owned.dispatch_report.nav_id);
    std::cout << ",\"guidance\":";
    emit_json_string(owned.dispatch_report.guidance_id);
    std::cout << ",\"control\":";
    emit_json_string(owned.dispatch_report.autopilot_id);
    std::cout << ",\"allocator\":";
    emit_json_string(owned.dispatch_report.allocator_id);
    std::cout << "},";
    std::cout << "\"fallback_count\":" << owned.dispatch_report.fallback_count << ',';
    std::cout << "\"scalar_params\":{";
    std::cout << "\"pn_gain\":" << packages.gnc.runtime_parameters[0].value << ',';
    std::cout << "\"accel_cmd_max\":" << packages.gnc.runtime_parameters[1].value << ',';
    std::cout << "\"fin_q_dyn_floor\":"
              << (fins ? fins->params().q_dyn_floor : -1.0) << ',';
    std::cout << "\"fin_delta_scale0\":"
              << (fins ? fins->params().delta_scale(0) : -1.0);
    std::cout << "},";
    std::cout << "\"scheduler_rates\":{";
    std::cout << "\"nav_rate_hz\":" << packages.gnc.scheduler_rates.nav_hz << ',';
    std::cout << "\"guidance_rate_hz\":"
              << packages.gnc.scheduler_rates.guidance_hz << ',';
    std::cout << "\"control_rate_hz\":"
              << packages.gnc.scheduler_rates.control_hz << ',';
    std::cout << "\"telemetry_rate_hz\":"
              << packages.gnc.scheduler_rates.telemetry_hz << ',';
    std::cout << "\"health_rate_hz\":" << packages.gnc.scheduler_rates.health_hz;
    std::cout << "},";
    std::cout << "\"ticks\":{";
    std::cout << "\"nav\":" << replay.nav_ticks << ',';
    std::cout << "\"guidance\":" << replay.guidance_ticks << ',';
    std::cout << "\"control\":" << replay.control_ticks;
    std::cout << "},";
    std::cout << "\"fin_commands\":";
    emit_series(replay.fin_commands);
    std::cout << ',';
    std::cout << "\"finite_fin_count\":" << finite_count << ',';
    std::cout << "\"nonzero_fin_count\":" << nonzero_count;
    std::cout << "}\n";

    return (replay.ok && replay.fin_commands.size() == max_samples) ? 0 : 2;
}
