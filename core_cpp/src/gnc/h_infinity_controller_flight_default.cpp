/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
//
// h_infinity_controller_flight_default.cpp — GENERATED, do not hand-edit.
//
// Baked output of HInfControllerParams::make_lqg_default(0.01, 100.0) for the
// canonical 6-state unit-inertia attitude+rate plant. This lets the flight
// binary construct the H∞ controller WITHOUT the design_only DARE / LQG-LTR
// solver (Rule #6 "gains pre-computed", Rule #8 no on-board synthesis).
//
// The constants are bit-for-bit identical to the sim's runtime
// make_lqg_default(0.01, 100.0) (Rule #20/#101); test_hinf_flight_default_parity.py
// enforces it.
//
// REGENERATE: PYTHONPATH=py_glue python3 tools/gen_hinf_flight_default.py
#include "jihad/gnc/h_infinity_controller_params.hpp"

namespace jihad::gnc {
namespace {

// Row-major (C order). A_K/B_K are 6×6, C_K/D_K are 3×6.
constexpr double kA_K[36] = {
    0.72976424803611684, 0, 0, 0.0068444651235842644, 0, 0,
    0, 0.72976424803611684, 0, 0, 0.0068444651235842644, 0,
    0, 0, 0.72976424803611684, 0, 0, 0.0068444651235842644,
    -0.046914181131884357, 0, 0, 0.59873760403616738, 0, 0,
    0, -0.046914181131884357, 0, 0, 0.59873760403616738, 0,
    0, 0, -0.046914181131884357, 0, 0, 0.59873760403616738
};
constexpr double kB_K[36] = {
    0.27023575196388316, 0, 0, 0.0031555348764157358, 0, 0,
    0, 0.27023575196388316, 0, 0, 0.0031555348764157358, 0,
    0, 0, 0.27023575196388316, 0, 0, 0.0031555348764157358,
    0.0031555348764157358, 0, 0, 0.35823437058971175, 0, 0,
    0, 0.0031555348764157358, 0, 0, 0.35823437058971175, 0,
    0, 0, 0.0031555348764157358, 0, 0, 0.35823437058971175
};
constexpr double kC_K[18] = {
    -4.3758646255468623, -0, -0, -4.3028025374120817, -0, -0,
    -0, -4.3758646255468623, -0, -0, -4.3028025374120817, -0,
    -0, -0, -4.3758646255468623, -0, -0, -4.3028025374120817
};
constexpr double kD_K[18] = {
    0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0
};
constexpr double kMomentMax[3] = {0.5, 5, 5};

}  // namespace

HInfControllerParams HInfControllerParams::make_flight_default() noexcept {
    HInfControllerParams p;
    p.A_K.resize(6, 6);
    p.B_K.resize(6, 6);
    p.C_K.resize(3, 6);
    p.D_K.resize(3, 6);
    for (int r = 0; r < 6; ++r) {
        for (int c = 0; c < 6; ++c) {
            p.A_K(r, c) = kA_K[r * 6 + c];
            p.B_K(r, c) = kB_K[r * 6 + c];
        }
    }
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 6; ++c) {
            p.C_K(r, c) = kC_K[r * 6 + c];
            p.D_K(r, c) = kD_K[r * 6 + c];
        }
    }
    p.moment_max = Vector3(kMomentMax[0], kMomentMax[1], kMomentMax[2]);
    return p;
}

}  // namespace jihad::gnc
