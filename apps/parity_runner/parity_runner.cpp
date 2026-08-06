// SPDX-License-Identifier: Apache-2.0
// apps/parity_runner/parity_runner.cpp — Native ↔ WASM parity ground truth.
//
// CATEGORY: design_only
// (host parity ground-truth tool — never linked into the flight binary)
//
// Runs the same default rocket through `jihad::sim::Simulator` on the host
// build (linked against the full `jihad_core` static library) and emits
// snapshots as JSON Lines. The companion `core_cpp/src/wasm/parity_runner.mjs`
// emits the same shape from the Embind build; the Python parity test diffs
// the two streams field by field.
//
// Usage:  parity_runner [--steps=N] [--dt=0.01] [--cmd=f0,f1,f2,f3]
//
// @req SR-PER-WASM-001 native ↔ WASM parity (ULP ≤ 4 over 1000 steps)

#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>

#include "../common/cli_parse.hpp"
#include "jihad/sim/default_sim_factory.hpp"

namespace {

struct Args {
    int steps = 200;
    double dt = 0.01;
    std::array<double, 4> cmd{0.0, 0.0, 0.0, 0.0};
};

void print_usage(FILE* stream) {
    std::fprintf(
        stream,
        "usage: parity_runner [--steps=N] [--dt=SECONDS] "
        "[--cmd=f0,f1,f2,f3]\n");
}

Args parse(int argc, char** argv) {
    Args a;
    for (int i = 1; i < argc; ++i) {
        const std::string_view tok(argv[i]);
        if (tok.rfind("--steps=", 0) == 0) {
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
        } else if (tok == "--help" || tok == "-h") {
            print_usage(stdout);
            std::exit(0);
        } else {
            throw std::invalid_argument(
                "unknown argument '" + std::string(tok) + "'");
        }
    }
    return a;
}

void emit(const jihad::sim::SimSnapshot& s) {
    // Use %.17g so every double round-trips exactly through JSON parsing
    // (matches what JSON.stringify produces in V8 by default).
    std::printf(
        "{\"t\":%.17g,"
        "\"posNed\":[%.17g,%.17g,%.17g],"
        "\"velNed\":[%.17g,%.17g,%.17g],"
        "\"quat\":[%.17g,%.17g,%.17g,%.17g],"
        "\"omegaBody\":[%.17g,%.17g,%.17g],"
        "\"finDeflections\":[%.17g,%.17g,%.17g,%.17g],"
        "\"altitude\":%.17g,"
        "\"mass\":%.17g,"
        "\"machNumber\":%.17g,"
        "\"dynamicPressurePa\":%.17g,"
        "\"thrust\":%.17g,"
        "\"anySaturated\":%s,"
        "\"flightPhase\":%d}\n",
        s.t,
        s.pos_ned(0), s.pos_ned(1), s.pos_ned(2),
        s.vel_ned(0), s.vel_ned(1), s.vel_ned(2),
        s.quat(0), s.quat(1), s.quat(2), s.quat(3),
        s.omega_body(0), s.omega_body(1), s.omega_body(2),
        s.fin_deflections(0), s.fin_deflections(1),
        s.fin_deflections(2), s.fin_deflections(3),
        s.altitude, s.mass, s.mach, s.dynamic_pressure, s.thrust,
        s.any_saturated ? "true" : "false", s.flight_phase);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const auto args = parse(argc, argv);

        jihad::sim::SimConfig cfg;
        cfg.dt = args.dt;
        cfg.duration = 9999.0;
        cfg.history_min_dt = args.dt;
        cfg.log_history = false;
        cfg.stop_on_ground_impact = false;
        cfg.ground_altitude_m = 0.0;

        auto bundle = jihad::sim::build_default_simulator(cfg);

        constexpr double kPi = 3.141592653589793238462643383279502884;
        constexpr double kHalfPiOver2 = kPi / 4.0;
        bundle.simulator->initialize(
            jihad::Vector3::Zero(),
            jihad::Vector3(0.0, 0.0, -50.0),
            jihad::Vector4(std::cos(kHalfPiOver2), 0.0,
                           std::sin(kHalfPiOver2), 0.0),
            jihad::Vector3::Zero());

        const std::array<jihad::Scalar, 4> cmd{
            args.cmd[0], args.cmd[1], args.cmd[2], args.cmd[3]};

        for (int i = 0; i < args.steps; ++i) {
            bundle.simulator->step(cmd);
            emit(bundle.simulator->snapshot());
        }
        std::fflush(stdout);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "parity_runner: %s\n", e.what());
        print_usage(stderr);
        return 2;
    } catch (...) {
        std::fprintf(stderr, "parity_runner: unknown fatal error\n");
        return 2;
    }
}
