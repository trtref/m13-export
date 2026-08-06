// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/sensor_model_common.hpp — Shared RNG helpers
// for the simulation-only sensor models.
//
// Rationale: inherited from `core_cpp/src/gnc/navigation.cpp` which
// is itself flight_essential and consumes these helpers via
// `NoisyTruthNavigation`. The semantic intent ("simulation-only")
// will be enforced when J-R7.9.6 promotes `NoisyTruthNavigation` +
// `TruthNavigation` to `design_only` (they are not real flight
// backends — real flight uses `ekf15`/`ekf22`/`ukf15`/`ckf15`).
// Tracked in `docs/system/UI_RUNTIME_REACH.yaml::noisy_truth_demotion`.
//
// J-R7.9.5 — Extracted from `NoisyTruthNavigation` so that each
// physical sensor kind (IMU / GPS / Mag / Baro / Pitot) has its own
// model class, mirroring the actuator architecture
// (`core_cpp/src/dynamics/actuator.cpp` :: `SecondOrderActuatorModel`).
//
// Architectural principle (AGENTS.md §6.1):
//   * Simulation-only sensor models live in
//     `core_cpp/src/sim/sensor_models/`. They translate ground-truth
//     state into corrupted samples that match a real chip's
//     datasheet characteristics.
//   * Real hardware drivers live in `embedded/drivers/<type>/<chip>/`.
//     They talk to physical buses (SPI / I2C / UART) and return
//     `ImuSample` / `BaroSample` / etc. structs.
//   * Both categories MAY share a chip catalogue
//     (`shared/sensor_library.yaml`), but they are otherwise
//     independent: a sim model never reads hardware, a driver never
//     fabricates data.

#pragma once

#include "jihad/common/types.hpp"

#include <random>

namespace jihad::sim::sensor_models {

// ---------------------------------------------------------------------------
// gauss / gauss_vec3 — single-sample helpers around a caller-owned RNG.
//
// We deliberately accept the RNG by reference so that the caller
// (`NoisyTruthNavigation`) keeps ownership of the deterministic
// sequence used by every existing seed-dependent regression test.
// Changing the call site to `imu_model.corrupt(rng_)` therefore
// leaves the produced output bit-identical so long as the call
// ORDER inside each model matches the original interleaving.
// ---------------------------------------------------------------------------

/// Returns a scalar Gaussian sample with stdev ``sigma``. ``sigma <= 0``
/// short-circuits to 0.0 and does NOT advance the RNG — matches the
/// guard in the original `NoisyTruthNavigation::gauss`.
inline Scalar gauss(std::mt19937_64& rng, Scalar sigma) {
    if (sigma <= 0.0) return 0.0;
    std::normal_distribution<Scalar> d(0.0, sigma);
    return d(rng);
}

/// Three independent scalar Gaussians packed into a Vector3. The
/// per-axis ordering (x, y, z) MUST match the order used by every
/// caller — this is a parity contract with `NoisyTruthNavigation`.
inline Vector3 gauss_vec3(std::mt19937_64& rng, Scalar sigma) {
    return Vector3(gauss(rng, sigma), gauss(rng, sigma), gauss(rng, sigma));
}

}  // namespace jihad::sim::sensor_models
