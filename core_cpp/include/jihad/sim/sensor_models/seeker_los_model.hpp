// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/seeker_los_model.hpp — Simulation-only seeker
// line-of-sight (LOS) angular-rate measurement chain.
//
//
// PURPOSE (Zarchan "Tactical and Strategic Missile Guidance" Ch.7 "Digital
// Fading Memory Noise Filters in the Homing Loop"):
//   The reference homing loop is sensor-chain-centric — a seeker measures the
//   (noisy) line-of-sight ANGLE, a digital fading-memory filter derives the LOS
//   RATE from it, and only THEN does proportional navigation form the command.
//   The closed-loop runner previously fed proportional navigation the IDEAL
//   geometric LOS rate computed straight from truth (R x V_rel / |R|^2), which
//   is noise-free and optimistic. This model is the missing seeker + filter
//   stage:
//
//     true LOS unit  û = R/|R|
//        + per-engagement bias  + per-sample white noise   (the seeker)
//        → two-state fading-memory filter on (û, dû/dt)     (Zarchan Ch.7)
//        → ω_LOS = û_est × û̇_est                            (the LOS rate)
//        → measured LOS rate fed to proportional navigation.
//
//   J-R7.CH7.1 — the LOS-rate estimator is the Chapter-7 TWO-STATE
//   fading-memory filter (FadingMemoryFilter2, Table 7.1: G=1−β², H=(1−β)²),
//   NOT the previous "explicit finite-difference of the noisy unit vector +
//   first-order IIR" pair. The two-state filter carries (û, û̇) and corrects
//   BOTH from the measurement residual, so it NEVER differentiates the noisy
//   measurement: the rate noise is bounded by β alone (route B in
//   fading_memory_filter.hpp), and a constant LOS rate is tracked with zero
//   steady-state lag. The old route (differentiate-then-low-pass) amplified the
//   white noise ∝1/dt² and then fought it back with a separate smoother.
//
//   In the noise-free / zero-bias limit with β=0 (finite-difference corner),
//   û_est × û̇_est equals the analytic R x V_rel / |R|^2 to discretisation
//   order, so a zero-noise model reduces to the ideal geometry — the divergence
//   from the legacy path is exactly the seeker imperfection.
//
// This is NOT a driver. A real flight seeker lives at
// `embedded/drivers/seeker/<chip>/<chip>_driver.cpp` and talks to a bus; the
// sim model only reads ground truth and corrupts it (AGENTS.md §6.1b).
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
// - All divisions check the denominator (range floor + the filter's own dt
//   envelope assert; the filter does not divide on the warm-up / seed path).
// - All sigma inputs floored implicitly by `gauss` (sigma <= 0 ⇒ 0, no draw).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #20 determinism: RNG is caller-owned (passed by reference); the
//   per-engagement bias is sampled once at construction; no wall clock. The
//   filter gains are fixed at construction (β dt-agnostic, exactly as Zarchan).
// Rule #21 portability: Eigen + std::isfinite only; fixed-width via Scalar.
// Rule #25 self-documenting: every field unit-suffixed; named envelope bounds.
// Rule #26 real-time bounded: no heap, no recursion, no exceptions, O(1) state.
//
// NOISE / LAG TRADEOFF — Zarchan Ch.7 (β is the single knob, NOT a cutoff):
//   The white noise below is a PER-SAMPLE angle one-sigma (σ), NOT a continuous
//   spectral density. The two-state filter's memory factor β ∈ [0,1) sets the
//   noise/lag tradeoff (Zarchan Figs 7.2–7.3): higher β ⇒ less rate-noise
//   transmission but more lag (sluggish); lower β ⇒ faster but noisier; β = 0
//   ⇒ the finite-difference corner (maximum noise, no lag). Unlike the previous
//   dt-aware cutoff-Hz IIR, β is dt-agnostic (exactly as Zarchan prints the
//   gains), so at fixed β the transmitted rate-noise scales with the sample
//   rate — the reference keeps Ts fixed. JIHAD keeps Ts fixed too via
//   ``sample_interval_s`` (the seeker's own sample clock, decoupled from the
//   integration step H — see that field + SR-SIM-SEEKER-LOS-004). The server
//   surfaces a non-blocking
//   advisory when angle noise is set with β = 0 (no smoothing)
//   (collect_seeker_los_filter_warnings — Rule #13 + R7.34 sandbox: warn,
//   not block).
//
// @req SR-SIM-SEEKER-LOS-001 seeker LOS model shall inject a per-engagement
//                            bias (sampled once) + per-sample white noise on
//                            the LOS unit vector, then estimate the LOS rate
//                            with the Zarchan Ch.7 two-state fading-memory
//                            filter (no explicit finite difference).
// @req SR-SIM-SEEKER-LOS-002 the measured LOS rate shall reduce to the analytic
//                            geometric rate when noise = bias = 0 and β = 0
//                            (model-vs-geometry consistency).
// @req SR-SIM-SEEKER-LOS-003 same config + same seed shall produce bit-
//                            identical measured LOS-rate sequences (Rule #20).
// @req SR-SIM-SEEKER-LOS-004 the seeker shall sample the LOS at a FIXED interval
//                            Ts decoupled from the integration step H, with the
//                            two-state filter driven by that fixed Ts; when Ts>0
//                            the runner shall enforce Ts/H ∈ ℤ⁺ (Zarchan Ch.7:
//                            "Ts/H must be a large integer") and hold the rate
//                            (ZOH) between samples.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/gnc/fading_memory_filter.hpp"
#include "jihad/gnc/seeker_gimbal.hpp"
#include "jihad/gnc/seeker_spectral.hpp"
#include "jihad/gnc/smoke_obscuration.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

#include <cstdint>
#include <optional>
#include <random>
#include <vector>

namespace jihad::sim::sensor_models {

// Physical envelope (Rule #32). The LOS unit vector is a direction cosine, so
// an additive perturbation is dimensionless (≈ rad in the small-angle limit).
// 100 mrad (~5.7°) is the upper edge before the small-angle interpretation of
// a unit-vector perturbation breaks down; a real seeker sees µrad–mrad noise.
inline constexpr Scalar kSeekerLosAngleSigmaMaxRad = 0.1;  // 100 mrad
// Range floor below which the 1/|R| LOS normaliser is meaningless (contact).
inline constexpr Scalar kSeekerLosRangeFloorM = static_cast<Scalar>(1e-6);
// Sample-interval dt envelope (mirrors the filter + sim dt bound).
inline constexpr Scalar kSeekerLosDtMinS = static_cast<Scalar>(1e-6);
inline constexpr Scalar kSeekerLosDtMaxS = static_cast<Scalar>(0.1);
// Seeker sample-interval Ts envelope (Zarchan Ch.7). Ts is the FIXED rate the
// seeker samples the LOS at — distinct from the integration step H. The upper
// edge is the filter dt bound (0.1 s ⇒ a 10 Hz seeker, Zarchan's nominal); the
// runner additionally enforces Ts ≥ H and Ts/H ∈ ℤ⁺ (it needs H to do so).
inline constexpr Scalar kSeekerLosSampleIntervalMaxS = kSeekerLosDtMaxS;
// J-R7.CH8.1 — seeker field-of-view half-angle envelope (Rule #32). A physical
// seeker cone half-angle is in (0, π/2]; 0 is the "unlimited FOV" off-sentinel.
inline constexpr Scalar kSeekerLosFovHalfAngleMaxRad =
    static_cast<Scalar>(1.5707963267948966);  // π/2
// J-R7.CH8.2 — SNR-detection-gate envelope (Rule #32). Mirrors the SeekerOverride
// wire bounds (schemas.py) so the live gate accepts exactly what the operator can
// author. reference_range_m = 0 is the "no SNR model" off-sentinel.
inline constexpr Scalar kSeekerLosSnrDbMin = static_cast<Scalar>(-30);
inline constexpr Scalar kSeekerLosSnrDbMax = static_cast<Scalar>(80);
// The lock THRESHOLD is bounded tighter than a generic SNR value (the wire
// SeekerOverride.snr_threshold_db is le=60: above 60 dB a "threshold" is no
// longer a detection floor). Kept exactly == the Pydantic bound (Rule #14/#32
// parity); nominal_snr_db keeps the broader [-30, 80] dB range.
inline constexpr Scalar kSeekerLosSnrThresholdMaxDb = static_cast<Scalar>(60);
inline constexpr Scalar kSeekerLosSnrExponentMin = static_cast<Scalar>(1);
inline constexpr Scalar kSeekerLosSnrExponentMax = static_cast<Scalar>(6);
inline constexpr Scalar kSeekerLosReferenceRangeMaxM =
    static_cast<Scalar>(1.0e6);
// J-R7.CH8.4 — gimbal travel-envelope bounds (Rule #32). Azimuth ∈ (0, π],
// elevation ∈ (0, π/2] — the mechanical limits of a tactical seeker gimbal.
inline constexpr Scalar kSeekerLosGimbalAzMaxRad =
    static_cast<Scalar>(3.14159265358979323846);  // π
inline constexpr Scalar kSeekerLosGimbalElMaxRad =
    static_cast<Scalar>(1.5707963267948966);  // π/2
// J-R7.CH8.5 — smoke transmittance threshold envelope (Rule #32). A fraction in
// (0, 1]; below it the LOS is effectively opaque (ObscuredByCountermeasure).
inline constexpr Scalar kSeekerLosTransmittanceMin = static_cast<Scalar>(0.0);
inline constexpr Scalar kSeekerLosTransmittanceMax = static_cast<Scalar>(1.0);

// ---------------------------------------------------------------------------
// SeekerLosConfig — seeker noise + Zarchan Ch.7 fading-memory parameters.
//
// All-zero (the default) means "perfect seeker, β = 0": the two-state filter
// runs at its finite-difference corner on the clean LOS, so it is NOT bit-exact
// to the analytic geometry but is the noise-free reduction. Callers that want
// the legacy bit-exact ideal LOS rate simply do not attach a model at all (the
// runner then leaves `NavState::has_los_rate_meas == false`).
// ---------------------------------------------------------------------------
struct SeekerLosConfig {
    // Per-sample white-noise one-sigma on each LOS-unit component (rad).
    // PER-SAMPLE, not a spectral density (Zarchan keeps Ts fixed): β sets the
    // noise/lag tradeoff, not a 1/√dt rescale — do NOT rescale this by 1/√dt.
    Scalar angle_noise_sigma_rad = 0.0;
    // Per-engagement constant bias one-sigma (rad), sampled once at ctor. A
    // constant bias is a fixed boresight offset; it biases the LOS direction
    // but, being constant, contributes no LOS-rate (the two-state filter's rate
    // channel sees zero residual from a constant offset in steady state).
    Scalar angle_bias_sigma_rad = 0.0;
    // Zarchan Ch.7 two-state fading-memory factor β ∈ [0, 1). The single
    // noise/lag knob (Table 7.1: G = 1−β², H = (1−β)²):
    //   β = 0     ⇒ finite-difference corner (no smoothing, maximum noise).
    //   β ∈ [0.5, 0.9] typical for tactical seekers (Zarchan nominal 0.8).
    //   β → 1     ⇒ frozen / maximal memory (sluggish, smoothest).
    // Validated by FadingMemoryFilter2::from_beta (Rule #32). When white noise
    // is set with β = 0, the server emits a non-blocking advisory (Rule #13).
    Scalar los_rate_filter_beta = 0.0;
    // Zarchan Ch.7 seeker sample interval Ts (s) — the FIXED interval at which
    // the seeker samples the LOS, DECOUPLED from the simulator integration step
    // H (= SimConfig::dt). The two-state filter is driven with this fixed Ts so
    // β's noise/lag tradeoff is dt-INDEPENDENT (β is per-sample, exactly as
    // Zarchan prints the gains). Zarchan Ch.7 §"Listing 7.1": the dynamics
    // integrate every H while the filter difference equations update every Ts,
    // and "the ratio Ts/H must be a large integer so that effects in between
    // sampling instants are treated properly." The runner enforces Ts/H ∈ ℤ⁺
    // (it owns H) and samples the seeker once every Ts (Zero-Order Hold on the
    // measured rate between samples).
    //   0.0 ⇒ sentinel "sample every integration tick" (legacy Ts = H, the
    //         bit-exact pre-J-R7.CH7.4 path; direct C++ callers/tests keep it).
    //   > 0 ⇒ the seeker's hardware sample interval; MUST be an integer multiple
    //         of H and ≤ kSeekerLosSampleIntervalMaxS (validated: ctor here for
    //         the standalone envelope, runner for the Ts/H integer relation).
    // The server run pipeline applies the Zarchan-nominal policy default
    // (Ts = 0.1 s ⇒ 10 Hz) via gnc_factories.resolve_seeker_los_sample_interval_s
    // — mechanism here, policy at the wire boundary (mirrors los_rate_filter_beta).
    Scalar sample_interval_s = 0.0;
    // J-SEEKER-ACTIVATION — seeker uncage policy. The seeker stays CAGED
    // (produces no measurement, even when geometrically acquired) until this
    // guard fires once on the live telemetry; then it latches armed (one-way).
    // `activation_guard` is the ordinal of `gnc::GuidanceGuard` (the SSOT enum,
    // stored as int here to keep this header free of a gnc include — same
    // convention as `seeker_kind` below). 0 = Immediate = armed from launch
    // (LOBL, the default ⇒ today's always-armed behaviour, bit-exact Rule #20).
    // Conditional guards (time/altitude/velocity/burnout/flight_phase/
    // range_to_go_below) give LOAL. The runner evaluates it via the SHARED
    // `gnc::evaluate_guard` with slant range-to-target supplied (so the
    // range_to_go_below guard — uncage at range R — is active for the seeker).
    int activation_guard = 0;  // gnc::GuidanceGuard ordinal (0 = Immediate / LOBL)
    Scalar activation_guard_value = std::numeric_limits<Scalar>::quiet_NaN();
    // J-R7.CH7.5 (Zarchan Ch.7 "Estimating Target Maneuver", Listing 7.4) —
    // opt-in: run the three-state target-maneuver estimator alongside the LOS
    // filter. When true, the runner forms the relative-position pseudo-
    // measurement (range × the seeker's measured LOS unit), feeds it + the known
    // missile acceleration to a TargetManeuverEstimator (reusing this β), and
    // stamps the estimated target acceleration into NavState so Augmented PN /
    // Optimal PN consume the ESTIMATE instead of the truth target accel. Default
    // (false) keeps APN on the truth target accel (deterministic — Rule #20).
    bool estimate_target_maneuver = false;
    // J-R7.CH8.1 — ACQUISITION GATES (FOV + range lock bracket). These make the
    // seeker able to FAIL to see a target (the missing tactical physics: a
    // strap-down seeker only measures the LOS rate while the target is within
    // its field-of-view AND within its detection range). When the target is
    // outside any gate the runner does NOT update the measured LOS — the homing
    // loop loses the new measurement (it coasts on the last good rate, or, if it
    // never acquired, gets no rate at all and flies ballistic → a real miss).
    // All-zero (the default) ⇒ gates DISABLED ⇒ the seeker always measures (the
    // bit-exact pre-J-R7.CH8 path; Rule #20 keeps every baseline deterministic).
    //
    // Seeker field-of-view half-angle (rad): the target must lie within this
    // cone of the seeker boresight (the missile body +x / nose, strap-down) to
    // be tracked. 0 ⇒ unlimited FOV (gate off). (Rule #32 physical envelope: a
    // real tactical seeker is ~1°–60° half-angle; not range-checked here because
    // 0 is the off-sentinel.)
    Scalar fov_half_angle_rad = 0.0;
    // Detection lock bracket (m). The seeker tracks only while
    // min_range_m ≤ |R| ≤ max_range_m. max_range_m is a HARD detection ceiling
    // (a spec / mechanical limit); the SNR gate below is the SOFTER, signal-
    // limited detection range that can lose lock BEFORE max_range. min_range_m
    // is the near blanking / break-lock floor. 0 ⇒ that bound is off.
    Scalar min_range_m = 0.0;
    Scalar max_range_m = 0.0;
    // J-R7.CH8.2 — SNR DETECTION GATE (= the lock gate; lock is SNR-driven, the
    // live analogue of the report's FailReason::SnrTooLow). When
    // reference_range_m > 0 the seeker computes its range-dependent SNR
    //   SNR(R) = nominal_snr_db + 10·n·log10(reference_range_m / R)
    // (Skolnik radar range equation, shared jihad/gnc/seeker_snr.hpp) and only
    // LOCKS while SNR ≥ snr_threshold_db. A low-SNR target (too far for the
    // signal, even if inside max_range / FOV) → no lock → no measured LOS → PN
    // coasts → a real miss; if SNR drops below threshold mid-flight the lock
    // breaks and the ZOH coast on the last good rate lets the terminal miss
    // grow. reference_range_m = 0 ⇒ the SNR gate is OFF (the bit-exact pre-
    // J-R7.CH8.2 path; Rule #20 keeps every baseline deterministic).
    //   nominal_snr_db    = SNR (dB) at reference_range_m (the operating point).
    //   reference_range_m = range at which SNR == nominal_snr_db (0 = gate off).
    //   range_snr_exponent= n in R^-n (4 RF radar, 2 IR/radiometric).
    //   snr_threshold_db  = SNR below which the seeker cannot lock.
    Scalar nominal_snr_db = 0.0;
    Scalar reference_range_m = 0.0;
    Scalar range_snr_exponent = 4.0;
    Scalar snr_threshold_db = 0.0;
    // J-R7.CH8.3 — SPECTRAL / ENVIRONMENT gate (per-engagement constant). The
    // seeker modality + environment decide whether it can detect AT ALL,
    // independent of geometry (the live analogue of the report's
    // IlluminatorOff / Jammed / DaylightFailure — shared
    // jihad/gnc/seeker_spectral.hpp). A spectrally-blind seeker (a SARH without
    // its illuminator, an RF seeker under jamming, an optical seeker at night)
    // NEVER acquires → seeker_gated → coast → miss. seeker_kind < 0
    // (kSeekerKindSpectralGateOff) ⇒ spectral gate OFF (the bit-exact
    // pre-J-R7.CH8.3 path; Rule #20). The conditions are constant across a (short)
    // engagement, so the gate is a per-engagement precheck, not per-tick.
    //   seeker_kind: jihad::gnc::SeekerKind index (0=IR, 1=RFActive,
    //                2=RFSemiActive, 3=Optical, 4=Multispectral). -1 = gate off.
    int seeker_kind = gnc::kSeekerKindSpectralGateOff;
    bool illuminator_on = true;     // RFSemiActive: parent radar painting target
    bool countermeasure = false;    // RF: jammer denying the receiver
    Scalar sun_zenith_rad = 0.0;    // Optical: sun position (rad from zenith)
    Scalar daylight_zenith_max_rad = 0.0;  // Optical: night when sun beyond this
    // J-R7.CH8.4 — GIMBAL stabilisation. When is_gimballed the strap-down FOV
    // cone is REPLACED by the gimbal's mechanical az/el travel envelope (the
    // gimbal points the boresight AT the LOS — shared seeker_gimbal.hpp, the
    // live analogue of the report's gimbal OutOfFov). The gate is consulted via
    // gimbal_acquires(los_body) and acquires() skips the FOV cone when gimballed.
    // Default false ⇒ strap-down FOV (bit-exact pre-J-R7.CH8.4; Rule #20).
    bool is_gimballed = false;
    Scalar gimbal_az_limit_rad = kSeekerLosGimbalAzMaxRad;  // ±180° default travel
    Scalar gimbal_el_limit_rad = kSeekerLosGimbalElMaxRad;  // ±90° default travel
    // J-R7.CH8.5 — SMOKE / countermeasure obscuration. Deployed smoke screens
    // attenuate the LOS (Beer-Lambert, shared jihad/gnc/smoke_obscuration.hpp);
    // when the LOS-integrated transmittance falls below
    // low_transmittance_threshold the seeker loses lock (the live analogue of the
    // report's ObscuredByCountermeasure), consulted via transmits(). Empty
    // smoke_screens ⇒ gate off (bit-exact pre-J-R7.CH8.5; the mcu profile omits
    // smoke — smoke_obscuration is [linux, accelerated], Rule #8).
    std::vector<gnc::SmokeInstance> smoke_screens;
    Scalar low_transmittance_threshold =
        static_cast<Scalar>(0.05);  // ≈ -13 dB visible detection floor
    Scalar smoke_integration_step_m = static_cast<Scalar>(1.0);  // LOS discretisation
    // Optional RNG seed for the noise sequence. The runner owns the engine;
    // this only documents the intended seed for reproducible runs (Rule #20).
    std::optional<std::uint64_t> seed;

    // True when ANY acquisition gate is active (FOV, range bracket, or SNR).
    // When false the seeker is an always-measures noise source (legacy); when
    // true it can lose lock and the runner flags NavState::seeker_gated so
    // guidance coasts on a lost lock instead of falling back to the ideal truth
    // LOS. The SNR gate is active iff a calibration point exists
    // (reference_range_m > 0) — 0 is the off-sentinel (snr_threshold_db itself
    // is a valid dB value across [-30, 80], so it cannot be the sentinel).
    bool gates_active() const noexcept {
        return fov_half_angle_rad > Scalar{0} || min_range_m > Scalar{0} ||
               max_range_m > Scalar{0} || reference_range_m > Scalar{0} ||
               seeker_kind >= 0 || is_gimballed || !smoke_screens.empty();
    }

    // J-R7.CH8.3 — spectral / environment availability (per-engagement
    // constant). True when the seeker can detect given its modality + the
    // environment (illuminator / jammer / daylight); false when spectrally
    // blind. A gate-off kind (< 0) is always available. Shared logic with the
    // post-run report (Rule #23 — jihad/gnc/seeker_spectral.hpp).
    bool spectral_available() const noexcept {
        if (seeker_kind < 0) {
            return true;  // spectral gate off (legacy)
        }
        return gnc::seeker_spectrally_available(seeker_kind, illuminator_on,
                                                countermeasure, sun_zenith_rad,
                                                daylight_zenith_max_rad);
    }
};

// ---------------------------------------------------------------------------
// SeekerLosModel — stateful seeker LOS-rate measurement chain.
//
// Lifecycle:
//   * ctor samples the per-engagement bias from the caller-owned RNG (3 draws,
//     x/y/z) and builds the two-state fading-memory filter from β.
//   * measure() is called once per guidance tick with the truth relative
//     geometry; it advances the RNG by 3 draws (white noise x/y/z) and returns
//     the measured LOS rate in NED (noisy LOS direction → two-state filter →
//     ω = û_est × û̇_est).
//   * reset() restarts the filter (a re-used engagement); the bias is retained
//     (it is a fixed sensor property).
// ---------------------------------------------------------------------------
class SeekerLosModel {
   public:
    SeekerLosModel(SeekerLosConfig cfg, std::mt19937_64& rng);

    // Produce the measured LOS angular-rate vector in NED (rad/s).
    //   R_ned     = target_pos − missile_pos      (truth relative position)
    //   V_rel_ned = target_vel − missile_vel      (truth relative velocity)
    //   dt_s      = elapsed time since the previous measure() (filter step)
    //   rng       = caller-owned engine (Rule #20); advanced by 3 draws.
    Vector3 measure(const Vector3& R_ned, const Vector3& V_rel_ned, Scalar dt_s,
                    std::mt19937_64& rng);

    // J-R7.CH8.1/.2 — ACQUISITION test. True when the target is within the
    // configured field-of-view cone of the boresight AND within the detection
    // range bracket AND (J-R7.CH8.2) its range-dependent SNR meets the lock
    // threshold. When no gate is configured (cfg_.gates_active() == false) this
    // is ALWAYS true (legacy always-measures seeker). The runner calls this each
    // seeker sample with the truth relative position + the missile boresight
    // (body +x in NED); a false result means the seeker cannot see the target so
    // the runner skips the LOS-rate update (no new measurement → the homing loop
    // coasts / never acquires). NaN-safe (Rule #12): a non-finite range, SNR, or
    // boresight rejects (returns false), never spuriously acquires.
    //   R_ned             = target_pos − missile_pos (truth relative position)
    //   boresight_ned_unit = missile body +x axis in NED (unit; nose direction)
    bool acquires(const Vector3& R_ned,
                  const Vector3& boresight_ned_unit) const noexcept;

    // J-R7.CH8.4 — GIMBAL envelope gate. True when the seeker is NOT gimballed
    // (strap-down — the FOV cone in acquires() governs instead), OR the
    // body-frame LOS lies within the gimbal az/el travel envelope. When
    // gimballed this SUPERSEDES the strap-down FOV cone (acquires() skips the
    // FOV check when cfg_.is_gimballed). The runner computes los_body_unit from
    // the missile attitude. NaN-safe (Rule #12): a non-finite LOS rejects.
    //   los_body_unit = the LOS direction in the missile body frame (unit).
    bool gimbal_acquires(const Vector3& los_body_unit) const noexcept;

    // J-R7.CH8.5 — SMOKE transmittance gate. True when no smoke screen is
    // deployed (cfg_.smoke_screens empty), OR the LOS-integrated transmittance
    // through all deployed screens meets cfg_.low_transmittance_threshold
    // (Beer-Lambert, shared jihad/gnc/smoke_obscuration.hpp). An obscured LOS →
    // no lock → coast → miss (the live analogue of the report's
    // ObscuredByCountermeasure). NaN-safe: a non-finite transmittance rejects.
    //   missile_pos_ned / target_pos_ned = absolute NED positions (smoke geom).
    //   t_s = sim time (smoke deploy / decay timing).
    bool transmits(const Vector3& missile_pos_ned, const Vector3& target_pos_ned,
                   Scalar t_s) const noexcept;

    // Restart the two-state filter state (the bias is retained).
    void reset();

    // True once the two-state filter has been seeded (at least one sample).
    bool has_estimate() const noexcept { return filter_.has_state(); }

    // Diagnostic — non-finite measurements rejected by the noise filter.
    std::uint64_t filter_rejected_count() const noexcept {
        return filter_.rejected_count();
    }

    const Vector3& bias() const noexcept { return bias_; }
    const SeekerLosConfig& config() const noexcept { return cfg_; }

    // Raw noisy LOS unit vector from the most recent measure() (true LOS +
    // bias + white noise, renormalised). This is the UNFILTERED measurement —
    // the target-maneuver estimator forms its relative-position pseudo-
    // measurement as range × this unit (Zarchan Ch.7 Listing 7.4). Zero before
    // the first sample. (J-R7.CH7.5.)
    const Vector3& last_los_unit_meas() const noexcept {
        return last_los_unit_meas_;
    }

   private:
    static gnc::FadingMemoryFilter2<Vector3> make_filter_(
        const SeekerLosConfig& cfg);
    // Analytic perpendicular LOS rate R × V_rel / |R|² — the warm-up seed and
    // the degenerate-geometry fallback (matches proportional navigation).
    static Vector3 analytic_los_rate_(const Vector3& R_ned,
                                      const Vector3& V_rel_ned, Scalar range_m);

    SeekerLosConfig cfg_;
    gnc::FadingMemoryFilter2<Vector3> filter_;  // Zarchan Ch.7 two-state (û, û̇)
    Vector3 bias_ = Vector3::Zero();
    Vector3 last_los_unit_meas_ = Vector3::Zero();  // raw noisy LOS unit (J-R7.CH7.5)
};

}  // namespace jihad::sim::sensor_models
