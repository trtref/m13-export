// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/ablation_model.cpp — implementation.
//
// @req SR-AER-ABL-001..004
//
// CATEGORY: design_only

#include "jihad/dynamics/ablation_model.hpp"

#include "jihad/common/physical_envelope.hpp"

#include <cmath>
#include <string>

namespace jihad::dynamics {

namespace {

inline void check_finite_positive(Scalar v, const char* name) {
    if (!std::isfinite(v) || v <= 0.0) {
        throw AblationError(
            std::string("AblationModel: ") + name +
            " must be finite and positive (got " +
            std::to_string(static_cast<double>(v)) + ")");
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// Static helper — used by the constructor and by parity tests.
// ---------------------------------------------------------------------------
Scalar AblationModel::mass_flux_kg_s_m2(const AblationMaterial& material,
                                          Scalar stagnation_flux_W_m2,
                                          Scalar surface_temperature_K) {
    if (!std::isfinite(stagnation_flux_W_m2)) {
        throw AblationError(
            "AblationModel: stagnation_flux_W_m2 must be finite");
    }
    if (!std::isfinite(surface_temperature_K)) {
        throw AblationError(
            "AblationModel: surface_temperature_K must be finite");
    }
    if (stagnation_flux_W_m2 <= 0.0) {
        return 0.0;  // no flux, no ablation.
    }

    if (material.mode == AblationMode::Charring
        && surface_temperature_K < material.t_pyrolysis_K) {
        return 0.0;  // below pyrolysis threshold.
    }

    return material.efficiency * stagnation_flux_W_m2
           / material.heat_of_ablation_J_kg;
}

// ---------------------------------------------------------------------------
// Construction + validation.
// ---------------------------------------------------------------------------
AblationModel::AblationModel(AblationMaterial material,
                              AblationGeometry geometry)
    : material_(material), geometry_(geometry) {
    validate_material(material_);
    validate_geometry(geometry_);
}

void AblationModel::validate_material(const AblationMaterial& m) {
    check_finite_positive(m.heat_of_ablation_J_kg, "heat_of_ablation_J_kg");
    check_finite_positive(m.density_kg_m3, "density_kg_m3");
    if (!std::isfinite(m.efficiency) || m.efficiency <= 0.0
        || m.efficiency > 1.0) {
        throw AblationError(
            "AblationModel: efficiency must be in (0, 1]");
    }
    if (m.mode == AblationMode::Charring) {
        check_finite_positive(m.t_pyrolysis_K, "t_pyrolysis_K");
    }
}

void AblationModel::validate_geometry(const AblationGeometry& g) {
    if (!std::isfinite(g.x_nose_m)) {
        throw AblationError(
            "AblationModel: x_nose_m must be finite");
    }
    check_finite_positive(g.exposed_area_m2, "exposed_area_m2");
    check_finite_positive(g.total_mass_initial_kg, "total_mass_initial_kg");
}

// ---------------------------------------------------------------------------
// Forward-Euler integration step.
// ---------------------------------------------------------------------------
const AblationState& AblationModel::step(const AblationStepInputs& inputs,
                                          Scalar dt) {
    check_finite_positive(dt, "dt");

    // Per-area mass flux at the wall (kg/(s·m²)).
    const Scalar mdot_per_area = mass_flux_kg_s_m2(
        material_, inputs.stagnation_heat_flux_W_m2,
        inputs.surface_temperature_K);

    // Total mass-loss rate kg/s (multiply by ablating area).
    const Scalar mdot = mdot_per_area * geometry_.exposed_area_m2;
    state_.last_mdot_kg_s = mdot;

    const Scalar dm = mdot * dt;
    state_.mass_loss_kg += dm;

    // Recession: ṡ = ṁ / (ρ · A_exposed)  →  Δs = Δm / (ρ · A)
    const Scalar ds = dm / (material_.density_kg_m3
                             * geometry_.exposed_area_m2);
    state_.recession_m += ds;

    // CG shift: Δx = − Δm · x_nose / m_total_initial
    state_.cg_shift_x_m = -state_.mass_loss_kg * geometry_.x_nose_m
                            / geometry_.total_mass_initial_kg;

    state_.simulation_time_s += dt;
    return state_;
}

// ---------------------------------------------------------------------------
// Reset.
// ---------------------------------------------------------------------------
void AblationModel::reset() {
    state_ = AblationState{};
}

// ---------------------------------------------------------------------------
// Convenience: fraction of the TPS thickness remaining, given a
// caller-supplied recession limit.
// ---------------------------------------------------------------------------
Scalar AblationModel::fraction_remaining(Scalar recession_limit_m) const {
    if (!std::isfinite(recession_limit_m)) {
        throw AblationError(
            "AblationModel: recession_limit_m must be finite");
    }
    // Rule #32 — `recession_limit_m` IS the TPS thickness budget (the server
    // passes `tps_thickness_mm * 1e-3`). The pre-fix guard only rejected
    // `<= 0` — a half-check with no upper bound, so a native / pybind / test
    // caller could pass a 10 km "thickness" and silently get fraction ≈ 1.
    // Re-use the canonical TPS envelope [1, 50] mm (physical_envelope, the
    // SSOT mirrored by the Vue clamp + Pydantic ge=1/le=50). AblationError is
    // thrown (not JIHAD_ASSERT) to keep this method's existing exception
    // contract — see test FractionRemainingRejectsBadLimit.
    const Scalar limit_mm = recession_limit_m * 1.0e3;
    if (limit_mm < physical_envelope::kVehicleThermalTpsThicknessMinMm
        || limit_mm > physical_envelope::kVehicleThermalTpsThicknessMaxMm) {
        throw AblationError(
            "AblationModel: recession_limit_m outside the TPS thickness "
            "envelope [1, 50] mm (got "
            + std::to_string(static_cast<double>(limit_mm)) + " mm)");
    }
    const Scalar f = 1.0 - state_.recession_m / recession_limit_m;
    if (f < 0.0) return 0.0;
    if (f > 1.0) return 1.0;
    return f;
}

}  // namespace jihad::dynamics
