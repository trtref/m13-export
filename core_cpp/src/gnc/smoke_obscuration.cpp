// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/smoke_obscuration.cpp — Smoke screen obscuration
// primitive implementation (J-R11.5.1-NEW). See the header for the
// derivation, the four-kind taxonomy (CS / WP / HC / DieselFog), and
// the per-kind extinction coefficient sources (Lentz & Hubbard 1985,
// Pfannenstiel 1994, Hagan 2007, FM 3-50 §3).
//
// CATEGORY: flight_optional
//
// Reclassified from design_only to flight_optional in J-R11.5.2-
// INTEGRATION (2026-05-19): the visible-light optical seeker
// pipeline (`seeker_model.cpp`) now consumes this primitive on the
// hot path so deployed CS / WP / HC / DieselFog smoke screens
// actually obscure the seeker LOS in flight.  No design-only
// dependencies were pulled in (only Eigen, <cmath>, <sstream>,
// <stdexcept>) so the move is symbol-clean — see the inline
// `#include`s.  `applicable_profiles` remain `[linux, accelerated]`
// in `smoke_obscuration.deps.yaml`: the mcu/Cortex-M flight binary
// excludes this TU because `throw SmokeObscurationError` cannot
// compile under `-fno-exceptions`, and the ARM canary script
// (`tools/check_arm_canary.sh`) does not list smoke_obscuration
// in its SOURCES set, so canary STRICT mode stays green.
//
// @req SR-DSN-SMOKE-001 SR-DSN-SMOKE-002 SR-DSN-SMOKE-003

#include "jihad/gnc/smoke_obscuration.hpp"
#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Local numerical constants.
//
//   * 1.0e-4  "below detection" τ threshold. Parity with the
//             atmospheric primitive (`atmospheric_transmittance.cpp`)
//             so the seeker SNR pipeline can apply one rule for
//             "channel effectively opaque" regardless of whether the
//             cause is the atmosphere or a smoke screen.
// ---------------------------------------------------------------------------
constexpr Scalar DETECTION_THRESHOLD = 1.0e-4;

// ---------------------------------------------------------------------------
// effective_extinction — resolve the visible-band mass extinction
// coefficient (m² / kg ≡ 1/m per kg/m³) for one `SmokeSpec`.
//
// Returns the caller override when > 0; otherwise the per-kind
// default from `default_visible_extinction`. `validate_smoke_spec`
// guarantees a positive value for `SmokeKind::Custom`, so any caller
// that has passed validation can rely on the returned value being
// strictly positive.
// ---------------------------------------------------------------------------
Scalar effective_extinction(const SmokeSpec& spec) {
    if (spec.visible_extinction_per_density > Scalar(0.0)) {
        return spec.visible_extinction_per_density;
    }
    return default_visible_extinction(spec.kind);
}

}  // namespace

// ---------------------------------------------------------------------------
// default_visible_extinction — per-kind mass extinction coefficients
// in the visible band (m² / kg). Sources cited in the header.
// ---------------------------------------------------------------------------
Scalar default_visible_extinction(SmokeKind kind) {
    switch (kind) {
        case SmokeKind::CS:              return 3.0;  // Lentz & Hubbard 1985
        case SmokeKind::WhitePhosphorus: return 5.0;  // Pfannenstiel 1994
        case SmokeKind::HC:              return 4.0;  // Lentz 1985, FM 3-50 §3
        case SmokeKind::DieselFog:       return 2.5;  // Hagan 2007
        case SmokeKind::Custom:          return 0.0;  // caller-supplied
    }
    return 0.0;
}

// ---------------------------------------------------------------------------
// validate_smoke_spec — range-check every `SmokeSpec` field.
// ---------------------------------------------------------------------------
void validate_smoke_spec(const SmokeSpec& spec) {
    if (!(spec.initial_density_kg_m3 > Scalar(0.0))) {
        std::ostringstream msg;
        msg << "SmokeSpec.initial_density_kg_m3 ("
            << spec.initial_density_kg_m3 << ") must be > 0.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }
    if (spec.expansion_rate_m_s < Scalar(0.0)) {
        std::ostringstream msg;
        msg << "SmokeSpec.expansion_rate_m_s ("
            << spec.expansion_rate_m_s << ") must be >= 0.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }
    if (!(spec.max_radius_m > Scalar(0.0))) {
        std::ostringstream msg;
        msg << "SmokeSpec.max_radius_m ("
            << spec.max_radius_m << ") must be > 0.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }
    if (!(spec.density_decay_tau_s > Scalar(0.0))) {
        std::ostringstream msg;
        msg << "SmokeSpec.density_decay_tau_s ("
            << spec.density_decay_tau_s << ") must be > 0.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }
    if (spec.kind == SmokeKind::Custom &&
        !(spec.visible_extinction_per_density > Scalar(0.0))) {
        std::ostringstream msg;
        msg << "SmokeSpec.visible_extinction_per_density ("
            << spec.visible_extinction_per_density
            << ") must be > 0 for SmokeKind::Custom.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }
}

// ---------------------------------------------------------------------------
// evaluate_cloud_at — time-evolved cloud snapshot.
//
// dt < 0  → cloud not yet released; snap = {deploy_position, 0, 0}.
// dt ≥ 0  → centre drifts linearly, radius grows linearly and
//           clamps at `max_radius_m`, density decays exponentially
//           with `density_decay_tau_s` (FM 3-50 §2 "Smoke
//           Behaviour").
//
// `evaluate_cloud_at` deliberately does NOT call
// `validate_smoke_spec`: callers that obtain a snapshot from raw
// configuration data are expected to validate up front. The
// higher-level entry points (`evaluate_single_instance`,
// `evaluate_multiple_instances`) validate before forwarding here.
// ---------------------------------------------------------------------------
CloudStateAtTime evaluate_cloud_at(const SmokeInstance& instance,
                                   Scalar t_now_s) {
    CloudStateAtTime snap;
    const Scalar dt = t_now_s - instance.deploy_time_s;

    if (dt < Scalar(0.0)) {
        snap.centre_position_m     = instance.deploy_position_m;
        snap.current_radius_m      = Scalar(0.0);
        snap.current_density_kg_m3 = Scalar(0.0);
        return snap;
    }

    const Eigen::Vector3d drift(instance.spec.drift_velocity_x_m_s,
                                instance.spec.drift_velocity_y_m_s,
                                instance.spec.drift_velocity_z_m_s);
    snap.centre_position_m = instance.deploy_position_m + drift * dt;

    snap.current_radius_m = std::min(instance.spec.expansion_rate_m_s * dt,
                                     instance.spec.max_radius_m);

    snap.current_density_kg_m3 =
        instance.spec.initial_density_kg_m3 *
        std::exp(-dt / instance.spec.density_decay_tau_s);

    return snap;
}

// ---------------------------------------------------------------------------
// evaluate_single_instance — Beer–Lambert LOS attenuation through
// one time-evolved smoke cloud.
//
// The LOS is stepped from observer toward target in
// `integration_step_m` increments; each step contributes α · step
// optical depth iff its centre lies inside the cloud sphere. Uniform
// density within the sphere is assumed; a Gaussian radial profile is
// a future refinement (header design notes).
// ---------------------------------------------------------------------------
SmokeObscurationResult evaluate_single_instance(
    const SmokeInstance& instance,
    const SmokeObscurationQuery& query) {
    validate_smoke_spec(instance.spec);

    if (!(query.integration_step_m > Scalar(0.0))) {
        std::ostringstream msg;
        msg << "SmokeObscurationQuery.integration_step_m ("
            << query.integration_step_m << ") must be > 0.";
        JIHAD_THROW_OR_TRAP(SmokeObscurationError(msg.str()));
    }

    SmokeObscurationResult result;

    const CloudStateAtTime snap = evaluate_cloud_at(instance, query.t_now_s);
    if (snap.current_radius_m      == Scalar(0.0) ||
        snap.current_density_kg_m3 == Scalar(0.0)) {
        // Cloud not yet released or fully dispersed — no obscuration
        // along this LOS. Default-constructed `result` already carries
        // transmittance = 1, optical_depth = 0, path = 0, intersected = 0.
        return result;
    }

    const Eigen::Vector3d los_vector =
        query.target_position_m - query.observer_position_m;
    const Scalar range = los_vector.norm();
    if (!(range > Scalar(0.0))) {
        // Degenerate LOS (observer == target) — nothing to integrate.
        return result;
    }
    const Eigen::Vector3d los_unit = los_vector / range;

    const Scalar step       = query.integration_step_m;
    const Scalar ext_per_m  = effective_extinction(instance.spec) *
                              snap.current_density_kg_m3;
    const Scalar radius_sq  = snap.current_radius_m * snap.current_radius_m;

    Scalar accumulated_optical_depth = Scalar(0.0);
    Scalar accumulated_path          = Scalar(0.0);

    // March step-centre by step-centre from observer toward target.
    // Centres sit at s = step/2, 3·step/2, 5·step/2, ... (midpoint
    // rule), giving a sub-cell resolution that does not bias toward
    // either endpoint of the LOS.
    Scalar s = step * Scalar(0.5);
    while (s < range) {
        const Eigen::Vector3d step_centre =
            query.observer_position_m + los_unit * s;
        const Scalar d_sq =
            (step_centre - snap.centre_position_m).squaredNorm();
        if (d_sq < radius_sq) {
            accumulated_optical_depth += ext_per_m * step;
            accumulated_path          += step;
        }
        s += step;
    }

    result.optical_depth = accumulated_optical_depth;
    result.transmittance = std::clamp(
        std::exp(-accumulated_optical_depth), Scalar(0.0), Scalar(1.0));
    result.accumulated_path_through_smoke_m = accumulated_path;
    result.below_detection_threshold =
        result.transmittance < DETECTION_THRESHOLD;
    result.instances_intersected =
        (accumulated_path > Scalar(0.0)) ? 1 : 0;

    return result;
}

// ---------------------------------------------------------------------------
// evaluate_multiple_instances — Beer–Lambert composition across
// independent smoke instances. Parallel slabs of attenuator stack
// multiplicatively in transmittance and additively in optical depth.
// ---------------------------------------------------------------------------
SmokeObscurationResult evaluate_multiple_instances(
    const std::vector<SmokeInstance>& instances,
    const SmokeObscurationQuery& query) {
    SmokeObscurationResult result;

    for (const SmokeInstance& instance : instances) {
        const SmokeObscurationResult single =
            evaluate_single_instance(instance, query);

        result.transmittance                    *= single.transmittance;
        result.optical_depth                    += single.optical_depth;
        result.accumulated_path_through_smoke_m +=
            single.accumulated_path_through_smoke_m;
        if (single.accumulated_path_through_smoke_m > Scalar(0.0)) {
            ++result.instances_intersected;
        }
    }

    // Each `single.transmittance` is already clamped to [0, 1] so the
    // product is too; the clamp here is a defensive net against
    // floating-point underflow producing a value just below 0 or just
    // above 1 due to rounding.
    result.transmittance = std::clamp(
        result.transmittance, Scalar(0.0), Scalar(1.0));
    result.below_detection_threshold =
        result.transmittance < DETECTION_THRESHOLD;

    return result;
}

}  // namespace jihad::gnc
