/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// sd_dre.cpp — State-Dependent DARE kernel translation unit.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): the SD-DARE kernel ships only on missions that
// select the SDRE autopilot (`sdre`) AND run the online-solve path
// (`SdreControllerParams::online_solve = true` — `linux`/`accelerated`
// profiles per Rule #8; the `mcu` tabulated path never links a Riccati
// solver, it reads a pre-computed gain table). The recursion is a
// fixed-size mirror of `dare_kernel.cpp::try_solve_dare` (Rule #23).
//
// The kernel itself is a header-visible function template
// (`jihad/math/sd_dre.hpp`) so callers can specialise it for any (N, M).
// This TU exists to (1) satisfy the Rule #6 CATEGORY-tagged source-set
// classification for the flight library, and (2) emit the concrete
// `<6, 3>` specialisation (the SDRE attitude/rate regulator: 6 states
// [δθ; ω], 3 moment inputs) as a single compiled symbol so downstream
// TUs do not each re-instantiate it.
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-004

#include "jihad/math/sd_dre.hpp"

namespace jihad::math {

// Explicit instantiation of the SDRE attitude/rate regulator dimensions.
// N = 6 (state = [δθ_x, δθ_y, δθ_z, p, q, r]), M = 3 (u = [M_x, M_y, M_z]).
template DareStatus sd_dre_solve<6, 3>(
    const Eigen::Matrix<Scalar, 6, 6>&, const Eigen::Matrix<Scalar, 6, 3>&,
    const Eigen::Matrix<Scalar, 6, 6>&, const Eigen::Matrix<Scalar, 3, 3>&,
    const Eigen::Matrix<Scalar, 6, 6>&, const DareOptions&,
    SdDreSolution<6, 3>*) noexcept;

template DareStatus kleinman_refine<6, 3>(
    const Eigen::Matrix<Scalar, 6, 6>&, const Eigen::Matrix<Scalar, 6, 3>&,
    const Eigen::Matrix<Scalar, 6, 6>&, const Eigen::Matrix<Scalar, 3, 3>&,
    const Eigen::Matrix<Scalar, 6, 6>&, int, Scalar, Scalar,
    SdDreSolution<6, 3>*) noexcept;

}  // namespace jihad::math
