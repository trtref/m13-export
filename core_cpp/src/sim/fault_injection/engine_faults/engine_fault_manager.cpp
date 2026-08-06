// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/engine_fault_manager.cpp
//
// J-FAULT.3.0 (Phase 3 foundation) + J-FAULT.3.1 (C.1 flameout) +
// J-FAULT.3.5 (C.7 combustion_instability) — unified implementation
// that handles BOTH:
//
//   * Pattern A — Direct engine mutation (flameout)
//   * Pattern B — Scalar multiplier accumulator (combustion_instability)
//
// See header for design rationale. Mirrors `actuator_fault_manager.cpp`
// structurally (Rule #23).

#include "jihad/sim/fault_injection/engine_faults/engine_fault_manager.hpp"

#include "jihad/dynamics/propulsion_source.hpp"  // IPropulsionSource — clear_burn_terminator() on reset

#include <cmath>
#include <cstdint>

namespace jihad::sim::fault_injection::engine_faults {

namespace {

// Derive a deterministic 64-bit seed from a configuration. We hash each
// armed injector's `t_start_s` (cast to microseconds) with a per-fault
// salt so two configs that differ only in `t_start_s` produce distinct
// seeds, while two configs with identical `t_start_s` produce identical
// seeds (Rule #20 — reproducibility).
//
// Constant 0x9E3779B97F4A7C15ull is the 64-bit golden-ratio hash constant
// (Knuth, TAOCP §3.5), reused by SplitMix64 + many std hash mixers. The
// resulting seed is mixed once more via SplitMix64 to break linearity
// against close `t_start_s` values.
//
// 64-bit "tagged" fault id constants — the hex spells out the fault
// nickname using A-F + 0-9 so each injector contributes a unique salt
// to the deterministic seed mixer below.
constexpr std::uint64_t kFaultIdFlameout =
    0xF1A3E007ull;  // "F1A3E007" ≈ FLAMEOUT (hex-spelled fault id salt)
constexpr std::uint64_t kFaultIdCombustionInstability =
    0xC0B0571B1Eull;  // "C0B0571B1E" ≈ COMBUSTION INSTAB[ILITY]
constexpr std::uint64_t kFaultIdThrustScale =
    0x7F2055CA1Eull;  // "7F2055CA1E" ≈ ?F THR(U)ST SCALE (J-FAULT.3.2 C.2/C.3)
constexpr std::uint64_t kFaultIdThrustAsymmetry =
    0xA5FFE7BADull;  // "A5FFE7BAD" ≈ ASYMMETRY BAD (J-FAULT.3.2 C.4)
constexpr std::uint64_t kFaultIdNozzleBurnThrough =
    0xB0220ABull;  // "B0220AB" ≈ NOZZLE-BURN (J-FAULT.3.3 C.5)
constexpr std::uint64_t kGoldenRatio = 0x9E3779B97F4A7C15ull;

std::uint64_t splitmix64(std::uint64_t x) noexcept {
    x ^= x >> 30;
    x *= 0xBF58476D1CE4E5B9ull;
    x ^= x >> 27;
    x *= 0x94D049BB133111EBull;
    x ^= x >> 31;
    return x;
}

std::uint64_t seed_from_config(const EngineFaultConfig& cfg) noexcept {
    // Combine each armed injector's deterministic id contribution. For
    // the founding (flameout + combustion_instability) this XOR-folds
    // `t_start_s` (μs) for each armed fault with its id constant. Future
    // C.2/C.3/C.5 contributions simply XOR-fold in additional terms.
    std::uint64_t seed = kGoldenRatio;
    if (cfg.flameout.has_value()) {
        const auto& fl = *cfg.flameout;
        const Scalar t_safe = std::isfinite(fl.t_start_s) ? fl.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdFlameout);
    }
    if (cfg.combustion_instability.has_value()) {
        const auto& ci = *cfg.combustion_instability;
        const Scalar t_safe = std::isfinite(ci.t_start_s) ? ci.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdCombustionInstability);
    }
    if (cfg.thrust_scale.has_value()) {
        const auto& ts = *cfg.thrust_scale;
        const Scalar t_safe = std::isfinite(ts.t_start_s) ? ts.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdThrustScale);
    }
    if (cfg.thrust_asymmetry.has_value()) {
        const auto& ta = *cfg.thrust_asymmetry;
        const Scalar t_safe = std::isfinite(ta.t_start_s) ? ta.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdThrustAsymmetry);
    }
    if (cfg.nozzle_burn_through.has_value()) {
        const auto& nb = *cfg.nozzle_burn_through;
        const Scalar t_safe = std::isfinite(nb.t_start_s) ? nb.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdNozzleBurnThrough);
    }
    // Guarantee a non-zero seed (mt19937_64 accepts 0 but it produces a
    // degenerate first cycle; mix in the golden ratio if the inputs
    // happen to cancel out).
    if (seed == 0) seed = kGoldenRatio;
    return seed;
}

}  // namespace

EngineFaultManager::EngineFaultManager(jihad::dynamics::IPropulsionSource& engine,
                                        const EngineFaultConfig& cfg)
    : engine_(engine),
      original_seed_(seed_from_config(cfg)),
      rng_(original_seed_) {
    if (cfg.flameout.has_value()) {
        flameout_ = std::make_unique<FlameoutFaultInjector>(*cfg.flameout);
    }
    if (cfg.combustion_instability.has_value()) {
        combustion_instability_ =
            std::make_unique<CombustionInstabilityFaultInjector>(
                *cfg.combustion_instability);
    }
    if (cfg.thrust_scale.has_value()) {
        thrust_scale_ =
            std::make_unique<ThrustScaleFaultInjector>(*cfg.thrust_scale);
    }
    if (cfg.thrust_asymmetry.has_value()) {
        thrust_asymmetry_ =
            std::make_unique<ThrustAsymmetryFaultInjector>(*cfg.thrust_asymmetry);
    }
    if (cfg.nozzle_burn_through.has_value()) {
        nozzle_burn_through_ =
            std::make_unique<NozzleBurnThroughFaultInjector>(
                *cfg.nozzle_burn_through);
    }
}

EngineFaultManager::~EngineFaultManager() = default;

void EngineFaultManager::step(double t_now_s) noexcept {
    // Zero the cumulative multiplier + side force each tick so every
    // Pattern B / Pattern C injector starts from a clean accumulator
    // (Rule #30 Liskov — the contract is "additive contribution per
    // tick", not "stateful accumulation across ticks").
    thrust_multiplier_ = 0.0;
    side_force_body_N_.setZero();

    // Pattern A dispatch — direct engine mutation. The default
    // `apply()` on the base interface is a no-op, so Pattern B/C
    // injectors silently skip this branch.
    if (flameout_) {
        flameout_->apply(engine_, t_now_s);
    }
    if (combustion_instability_) {
        // No-op default — left here for symmetry + future-proofing
        // (when a combined injector arrives, both dispatches happen
        // naturally).
        combustion_instability_->apply(engine_, t_now_s);
    }
    if (thrust_scale_) {
        thrust_scale_->apply(engine_, t_now_s);
    }
    if (thrust_asymmetry_) {
        // No-op default — thrust_asymmetry contributes via Pattern C
        // (apply_side_force) only.
        thrust_asymmetry_->apply(engine_, t_now_s);
    }
    if (nozzle_burn_through_) {
        // J-FAULT.3.3 — Pattern A: NozzleBurnThroughFaultInjector
        // installs the time-varying degradation schedule on the
        // engine once (idempotent — armed_ guard prevents
        // re-issuing every tick). PropulsionModel recomputes the
        // cumulative drop from in.t_s on every evaluate() so the
        // schedule only needs to be installed once.
        nozzle_burn_through_->apply(engine_, t_now_s);
    }

    // Pattern B dispatch — scalar multiplier accumulator. The default
    // `apply_modulation()` on the base interface is a no-op, so
    // Pattern A/C injectors silently skip this branch.
    if (flameout_) {
        flameout_->apply_modulation(t_now_s, thrust_multiplier_, rng_);
    }
    if (combustion_instability_) {
        combustion_instability_->apply_modulation(t_now_s, thrust_multiplier_,
                                                   rng_);
    }
    if (thrust_scale_) {
        thrust_scale_->apply_modulation(t_now_s, thrust_multiplier_, rng_);
    }
    if (thrust_asymmetry_) {
        thrust_asymmetry_->apply_modulation(t_now_s, thrust_multiplier_, rng_);
    }
    if (nozzle_burn_through_) {
        // No-op default — Pattern A only, no multiplier contribution
        // (the engine state mutation itself reduces thrust + mass_flow).
        nozzle_burn_through_->apply_modulation(t_now_s, thrust_multiplier_,
                                                rng_);
    }

    // Pattern C dispatch — body-frame side force accumulator. The
    // default `apply_side_force()` on the base interface is a no-op,
    // so Pattern A/B injectors silently skip this branch. Today only
    // C.4 thrust_asymmetry contributes.
    if (flameout_) {
        flameout_->apply_side_force(t_now_s, side_force_body_N_, rng_);
    }
    if (combustion_instability_) {
        combustion_instability_->apply_side_force(t_now_s, side_force_body_N_,
                                                   rng_);
    }
    if (thrust_scale_) {
        thrust_scale_->apply_side_force(t_now_s, side_force_body_N_, rng_);
    }
    if (thrust_asymmetry_) {
        thrust_asymmetry_->apply_side_force(t_now_s, side_force_body_N_, rng_);
    }
    if (nozzle_burn_through_) {
        // No-op default — Pattern A only, no side-force contribution.
        nozzle_burn_through_->apply_side_force(t_now_s, side_force_body_N_,
                                                rng_);
    }
}

void EngineFaultManager::reset() noexcept {
    // Pattern A release — undo any direct engine mutation so the
    // next Monte Carlo trial starts from a clean engine state. For
    // flameout, this means clearing the burn terminator the injector
    // armed via `engine.set_burn_terminator_s(cfg.t_start_s)`.
    // `clear_burn_terminator()` is a no-op on engines that don't
    // override it (default IPropulsionSource implementation).
    if (flameout_) {
        engine_.clear_burn_terminator();
        flameout_->reset();
    }
    // J-FAULT.3.2 — release thrust_scale_override too (Pattern A
    // mirror of flameout's burn_terminator release).
    if (thrust_scale_) {
        engine_.clear_thrust_scale_override();
        thrust_scale_->reset();
    }
    // J-FAULT.3.3 — release isp_degradation too (Pattern A mirror).
    // Critical for Monte Carlo independence: between trials, the
    // next trial's first apply() must see the engine in its
    // pristine state so the injector's idempotence `armed_` guard
    // re-arms the schedule from scratch.
    if (nozzle_burn_through_) {
        engine_.clear_isp_degradation();
        nozzle_burn_through_->reset();
    }

    // Pattern B release — re-seed the RNG to its original
    // deterministic seed so the next Monte Carlo trial replays the
    // SAME noise sequence as the first (Rule #20 — without
    // re-seeding, the trial-N RNG state would depend on how long
    // trial-N-1 ran, leaking history across trials).
    rng_.seed(original_seed_);
    thrust_multiplier_ = 0.0;
    if (combustion_instability_) {
        combustion_instability_->reset();
    }

    // Pattern C release — clear the body-frame side-force
    // accumulator. The C.4 injector itself is stateless so reset()
    // is a no-op there, but the manager's accumulator MUST zero so
    // a downstream Simulator query between reset() and the first
    // step() of the next trial sees the no-fault baseline.
    side_force_body_N_.setZero();
    if (thrust_asymmetry_) {
        thrust_asymmetry_->reset();
    }
}

}  // namespace jihad::sim::fault_injection::engine_faults
