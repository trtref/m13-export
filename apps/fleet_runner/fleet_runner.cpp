// SPDX-License-Identifier: Apache-2.0
// apps/fleet_runner/fleet_runner.cpp — Host-side runner that drives one
// fleet rocket end-to-end via the R3.13 simulator factory.
//
// CATEGORY: design_only
// (host fleet runner — never linked into the flight binary)
//
// Mirrors ``apps/parity_runner/parity_runner.cpp`` field by field —
// emits identical JSON Lines so the same Python parity diff (see
// ``tests/parity/test_native_wasm_parity.py``) can be re-used to gate
// the fleet pipeline.
//
// Differences vs. parity_runner:
//   * ``--rocket=<dir>`` chooses a rocket directory under
//     ``web/public/data/rocket_models/``; ``parity_runner`` uses the
//     hard-coded ``build_default_simulator``.
//   * Default ``--steps`` reduced from 200 to 100 since most fleet
//     rockets burn out within ~6 s × 100 Hz = 600 ticks; callers can
//     still bump it from the command line.
//
// Usage:  fleet_runner --rocket=web/public/data/rocket_models/aim9_lite
//                       [--steps=N] [--dt=0.01] [--cmd=f0,f1,f2,f3]
//
// @req SR-DSN-FLEET-RUN-001
//   Fleet runner output schema MUST be byte-compatible with the
//   parity_runner JSONL format so downstream tooling reads both.
// @req SR-DSN-FLEET-RUN-002
//   Two invocations on the same rocket with the same flags MUST emit
//   byte-identical stdout — determinism gate for ``test_fleet_native_*``.

#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <limits>
#include <string>
#include <string_view>

#include "../common/cli_parse.hpp"
#include "jihad/fleet/rocket_simulator_factory.hpp"

namespace {

struct Args {
    std::filesystem::path rocket_dir;
    int steps = 100;
    double dt = 0.01;
    std::array<double, 4> cmd{0.0, 0.0, 0.0, 0.0};
};

[[noreturn]] void usage_die() {
    std::fprintf(stderr,
        "fleet_runner — JIHAD R3.13 fleet rocket runner.\n\n"
        "Usage:\n"
        "  fleet_runner --rocket=<dir> [--steps=N] [--dt=0.01]\n"
        "               [--cmd=f0,f1,f2,f3]\n\n"
        "Required:\n"
        "  --rocket=<dir>   Path to one rocket directory under\n"
        "                   web/public/data/rocket_models/.\n"
        "                   Must contain rocket_properties.json + thrust_curve.csv\n"
        "                   + aero_coeffs.csv (run\n"
        "                   tools/regenerate_rocket_json.py first).\n\n"
        "Optional:\n"
        "  --steps=N        Number of integration steps (default: 100).\n"
        "  --dt=SECONDS     Integration dt (default: 0.01).\n"
        "  --cmd=f0,f1,f2,f3\n"
        "                   Constant fin commands in rad (default: all zero).\n");
    std::exit(2);
}

Args parse(int argc, char** argv) {
    Args a;
    for (int i = 1; i < argc; ++i) {
        const std::string_view tok(argv[i]);
        if (tok.rfind("--rocket=", 0) == 0) {
            a.rocket_dir = std::string(tok.substr(9));
        } else if (tok.rfind("--steps=", 0) == 0) {
            a.steps = static_cast<int>(
                jihad::apps::cli::parse_unsigned<unsigned int>(
                    tok.substr(8), "--steps", 1u,
                    static_cast<unsigned int>(std::numeric_limits<int>::max())));
        } else if (tok.rfind("--dt=", 0) == 0) {
            a.dt = jihad::apps::cli::parse_finite_double(
                tok.substr(5), "--dt", 0.0);
        } else if (tok.rfind("--cmd=", 0) == 0) {
            a.cmd = jihad::apps::cli::parse_four_csv(
                tok.substr(6), "--cmd");
        } else if (tok == "-h" || tok == "--help") {
            usage_die();
        } else {
            std::fprintf(stderr, "fleet_runner: unknown flag '%s'\n",
                         std::string(tok).c_str());
            usage_die();
        }
    }
    if (a.rocket_dir.empty()) {
        std::fprintf(stderr, "fleet_runner: --rocket=<dir> is required\n");
        usage_die();
    }
    return a;
}

void emit(const jihad::sim::SimSnapshot& s) {
    // %.17g matches parity_runner so the same Python diff harness works.
    std::printf(
        "{\"t\":%.17g,"
        "\"posNed\":[%.17g,%.17g,%.17g],"
        "\"velNed\":[%.17g,%.17g,%.17g],"
        "\"quat\":[%.17g,%.17g,%.17g,%.17g],"
        "\"finDeflections\":[%.17g,%.17g,%.17g,%.17g],"
        "\"altitude\":%.17g,"
        "\"mass\":%.17g,"
        "\"flightPhase\":%d}\n",
        s.t,
        s.pos_ned(0), s.pos_ned(1), s.pos_ned(2),
        s.vel_ned(0), s.vel_ned(1), s.vel_ned(2),
        s.quat(0), s.quat(1), s.quat(2), s.quat(3),
        s.fin_deflections(0), s.fin_deflections(1),
        s.fin_deflections(2), s.fin_deflections(3),
        s.altitude, s.mass, s.flight_phase);
}

}  // namespace

int main(int argc, char** argv) {
    Args args;
    try {
        args = parse(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fleet_runner: %s\n", e.what());
        return 2;
    } catch (...) {
        std::fprintf(stderr, "fleet_runner: unknown argument parsing error\n");
        return 2;
    }

    jihad::sim::SimConfig cfg;
    cfg.dt = args.dt;
    cfg.duration = 9999.0;
    cfg.history_min_dt = args.dt;
    cfg.log_history = false;
    cfg.stop_on_ground_impact = false;
    cfg.ground_altitude_m = 0.0;

    jihad::fleet::RocketSimBundle bundle;
    try {
        bundle = jihad::fleet::build_rocket_simulator(args.rocket_dir, cfg);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fleet_runner: failed to build rocket from '%s': %s\n",
                     args.rocket_dir.c_str(), e.what());
        return 1;
    }

    // Nose-up launch (body +X → NED -Z). Derived from the
    // AerodynamicsModel quaternion-to-rotation matrix formula.
    constexpr double SQRT2_INV = 0.70710678118654752;
    bundle.simulator->initialize(
        jihad::Vector3::Zero(),
        jihad::Vector3::Zero(),
        jihad::Vector4(SQRT2_INV, 0.0, SQRT2_INV, 0.0),
        jihad::Vector3::Zero());

    const std::array<jihad::Scalar, 4> cmd{
        args.cmd[0], args.cmd[1], args.cmd[2], args.cmd[3]};

    for (int i = 0; i < args.steps; ++i) {
        if (!bundle.simulator->step(cmd)) break;
        emit(bundle.simulator->snapshot());
    }
    std::fflush(stdout);
    return 0;
}
