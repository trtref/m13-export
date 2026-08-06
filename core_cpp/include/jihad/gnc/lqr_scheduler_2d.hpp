/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/lqr_scheduler_2d.hpp — Mach × Altitude scheduled gain
// selector for the LQR autopilot (2-D extension of lqr_scheduler.hpp).
//
//
// LqrScheduler2D answers a single question: given (Mach, altitude_m),
// which (m × n) LQR feedback gain matrix should the autopilot use
// right now? The grid is a regular Mach × altitude product:
//
//     anchors[i_mach * altitude_count + i_alt]   // row-major
//
// — the SAME row-major layout the on-disk binary `gain_table.hpp`
// (R7.3.2) uses, so the J-GS.1.5 batch-design tool produces a single
// packed artifact that satisfies BOTH the runtime scheduler AND the
// embedded loader without conversion (Rule #23 — one layout, two
// consumers; no silent layout drift can creep in).
//
// At runtime the scheduler picks the bracketing 4-cell and bilinearly
// interpolates K per matrix entry:
//
//     K(M, h) = (1−αm)(1−αh)·K[m_lo, h_lo] + αm(1−αh)·K[m_hi, h_lo]
//             + (1−αm)αh ·K[m_lo, h_hi] + αm·αh   ·K[m_hi, h_hi]
//
// with αm = (M − M_lo) / (M_hi − M_lo) ∈ [0, 1] and αh defined
// likewise. The interp is O(log N_mach + log N_alt) — one binary
// search per axis — and allocates a single (m × n) Eigen matrix for
// the output (no per-call heap churn in the steady-state hot path
// once the Eigen storage is reused; the J-GS.1.6 controller
// integration pins a member-owned buffer per Rule #26).
//
// **Saturation outside the grid** (mirrors the 1-D scheduler exactly):
// queries below `mach_min` snap to the corresponding edge column,
// above `mach_max` snap to the top edge column — same for altitude.
// We refuse to extrapolate; extrapolated LQR gains have been a
// recurring cause of flight failures (cf. NASA TM-104780, 1995, §4.3).
// The `GainQuery2D` struct exposes `clamped_*` flags so the run-loop
// can log envelope excursions for post-flight analysis (Rule #33).
//
// **Why bilinear, not bicubic?** Each K_{i,j} comes from solving the
// Riccati equation at design (Mach_i, alt_j); the *map* (M, h) → K
// is smooth but not guaranteed to be C². Bilinear interpolation
// always lies inside the convex hull of the 4 corner gains — a
// critical safety property when the designer has bounded each
// anchor's stability margins offline (J-GS.6.1 adversarial fixture).
// A spline can overshoot.
//
// **Axis ordering** (Rule #20 — determinism): both `mach_axis` and
// `altitude_axis` are required strictly-ascending. Unsorted or
// duplicated inputs are REJECTED rather than normalised, because
// permuting the anchors to match a sorted axis would also have to
// permute every per-anchor metadata field — silently fixing the
// caller's bug is worse than failing loud (Rule #13). Caller-side
// sorting is one `std::sort` away.
//
// **NaN vs Inf** in `query()` / `gain_at()` (intentionally diverges
// from the 1-D scheduler):
//   * NaN inputs THROW LqrScheduleError on the host (or trap on
//     -fno-exceptions targets via JIHAD_THROW_OR_TRAP) — a NaN Mach
//     or altitude in a flight-time gain query is a programming error
//     that must halt and trigger the watchdog (Rule #13 fail-loud).
//   * ±Inf inputs CLAMP to the corresponding edge. `+Inf > mach_max`
//     evaluates to `true`, so the saturation branch fires naturally;
//     this gives the caller a usable graceful-degradation path when
//     an air-data Mach computation diverges (Rule #15 — fail
//     reproducibly, never silently).
//
// **What this class does NOT do** (preserved from the 1-D contract):
//   * Compute Mach / altitude from NavState — that lives in the run
//     loop, which owns the atmosphere model. The scheduler takes
//     (Mach, altitude) as arguments so the caller can choose any
//     proxy (truth, air-data, table lookup, …).
//   * Schedule along dynamic pressure (Q) as a separate axis — Q is
//     a function of (Mach, altitude) under a standard atmosphere,
//     so the 2-D grid covers it implicitly. The optional
//     `dynamic_pressure_pa` per-anchor metadata is preserved for
//     diagnostic rendering only.
//
// @req SR-CTL-LQR-SCHED2D-001 — bilinear (Mach × altitude) gain
//   interpolation contract with edge clamping (no extrapolation).
// @req SR-CTL-LQR-SCHED2D-002 — noexcept factory + grid validation
//   (sorted ascending axes, finite anchors, row-major self-
//   consistency, K shape uniformity) suitable for the mcu profile.
//
// TODO(GAIN_SCHEDULING_PLAN.md / J-GS Phase 1 owner): both SRs are
//   placeholders pending registration in docs/system/SRS.yaml +
//   docs/system/SR_TRACEABILITY.yaml. Tracked under MOCK_DEBT
//   `gain-scheduler-2d-sr-registration-pending` (to be opened by the
//   J-GS Phase 1 closure session per Rule #19).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <Eigen/Dense>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Errors raised by the 2-D scheduler (throwing constructor path only;
// the noexcept factory uses `LqrError` from lqr_error.hpp).
//
// Defined as a sibling of (rather than alias for) the 1-D
// `LqrScheduleError` so consumers of this header do not have to pull
// in the entire 1-D scheduler translation unit — the two schedulers
// can ship independently per Rule #6 source-set classification.
// ---------------------------------------------------------------------------
class LqrSchedule2DError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// One anchor point in the 2-D Mach × altitude schedule.
//
// `mach` and `altitude_m` MUST match the corresponding axis entries
// (mach_axis[i_mach] and altitude_axis[i_alt]) so the row-major
// layout is self-consistent — the validator rejects any anchor whose
// (mach, altitude_m) disagrees with its row-major index (Rule #14 +
// Rule #36 — silent layout drift here would feed the wrong K to the
// controller at runtime without surfacing anywhere in the audit log).
//
// `K` is the (m × n) design feedback gain (typically 3 × 6 for the
// existing LQR attitude regulator). `P` is the optional Riccati
// cost-to-go (n × n) — design-time diagnostic context only; the
// runtime hot path consumes K. `P.size() == 0` is treated as
// "not provided" and skipped during validation.
//
// `dynamic_pressure_pa` + `label` are diagnostic metadata preserved
// across the grid so the post-flight tooling can render which design
// point produced each anchor. The runtime ignores them.
// ---------------------------------------------------------------------------
struct LqrSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    Eigen::MatrixXd K;                                          // m × n
    Eigen::MatrixXd P;                                          // n × n (optional, may be empty)
    Vector3 moment_max{0.5, 5.0, 5.0};                          // N·m, scheduled with K
    Scalar dynamic_pressure_pa = 0;                             // optional context
    std::string label;                                          // human-readable design label
};

// ---------------------------------------------------------------------------
// LqrScheduler2D — owns a sorted (Mach × altitude) grid + serves
// K(mach, altitude_m) queries with bilinear interpolation.
//
// Same construction pattern as the 1-D `LqrScheduler`: the legacy
// throwing constructor delegates validation to the same noexcept
// helper used by `try_from_points`, so STRICT (-fno-exceptions)
// callers can use the factory directly while host tests keep their
// throw-on-bad-input ergonomics.
//
// Storage is row-major (mach outer, altitude inner) to match the
// on-disk `GainTableHeader` format byte-for-byte.
// ---------------------------------------------------------------------------
class LqrScheduler2D {
   public:
    // Build a scheduler from caller-owned axes + anchors. The
    // arguments are taken by value because the constructor moves
    // them into member storage; passing temporaries (e.g. from
    // `tools/build_gain_schedule.py` via pybind) costs nothing extra.
    //
    // Throws LqrScheduleError on any rejection mode:
    //   * either axis is empty;
    //   * any axis entry, anchor `mach`, anchor `altitude_m`, or K
    //     matrix entry is non-finite (NaN or Inf);
    //   * either axis is not strictly ascending (catches duplicates
    //     AND wrong-order entries in one check);
    //   * `anchors.size() != mach_axis.size() * altitude_axis.size()`;
    //   * any K matrix has 0 rows / 0 cols, or its shape disagrees
    //     with `anchors[0].K`;
    //   * any anchor's (mach, altitude_m) disagrees with its row-
    //     major (i_mach, i_alt) position;
    //   * any non-empty P matrix contains non-finite entries.
    explicit LqrScheduler2D(std::vector<Scalar> mach_axis,
                            std::vector<Scalar> altitude_axis,
                            std::vector<LqrSchedule2DPoint> anchors);

    // noexcept default ctor — paired with `try_from_points` so the
    // caller can stack-allocate a target without throwing.
    LqrScheduler2D() noexcept = default;

    // noexcept factory mirroring `LqrScheduler::try_from_points`.
    // Same validation as the throwing constructor, surfaced through
    // `LqrError` instead of exceptions so the mcu profile can use it
    // (Rule #8). On success, `*out` is populated with the validated
    // grid; on failure, `*out` is left untouched (caller cannot
    // consume partial state — Rule #13).
    //
    // Error-code mapping (uses the shared LqrError enum from
    // lqr_error.hpp; renaming would break the cross-component
    // contract, so `DuplicateMach` is reused for both axes — the
    // throwing-path message disambiguates):
    //
    //   * Ok               — success
    //   * NullOutput       — out == nullptr
    //   * ScheduleEmpty    — mach_axis or altitude_axis is empty
    //   * NonFiniteAnchor  — any axis entry, anchor mach/altitude_m,
    //                         or K/P matrix entry is NaN or Inf
    //   * DuplicateMach    — Mach axis OR altitude axis is unsorted
    //                         or has duplicate entries (overloaded
    //                         across both axes — see Rule #18 note
    //                         on the throwing ctor for diagnostic)
    //   * BadKShape        — K is empty / shape mismatch across
    //                         anchors / `anchors.size()` != Nm·Nh /
    //                         anchor (mach, altitude_m) disagrees
    //                         with its row-major index
    static LqrError try_from_points(std::vector<Scalar> mach_axis,
                                    std::vector<Scalar> altitude_axis,
                                    std::vector<LqrSchedule2DPoint> anchors,
                                    LqrScheduler2D* out) noexcept;

    // ----- Queries --------------------------------------------------------

    // Look up the gain at (mach, altitude_m). Returns the
    // bilinearly-interpolated K; outside the grid range the result
    // is clamped to the nearest edge (no extrapolation). Throws
    // LqrScheduleError on NaN input (Inf naturally clamps).
    Eigen::MatrixXd gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same K as `gain_at`, plus the bracket indices,
    // interpolation weights, and edge-clamp flags. The run loop logs
    // these via Rule #33 structured events when the operator wants
    // to see whether the controller is sitting near an envelope edge.
    //
    // Field semantics:
    //   * `K`                  — final m × n bilinear result
    //   * `mach_{lo,hi}_index` — bracket indices (equal when clamped
    //                             or single-point axis)
    //   * `alt_{lo,hi}_index`  — bracket indices on altitude axis
    //   * `alpha_mach`         — α ∈ [0, 1]; 0 ⇒ K_lo column,
    //                             1 ⇒ K_hi column
    //   * `alpha_alt`          — α ∈ [0, 1]; same convention
    //   * `clamped_mach_low`   — query < mach_min
    //   * `clamped_mach_high`  — query > mach_max
    //   * `clamped_alt_low`    — query < altitude_min_m
    //   * `clamped_alt_high`   — query > altitude_max_m
    struct GainQuery2D {
        Eigen::MatrixXd K;
        Vector3 moment_max{0.5, 5.0, 5.0};
        int mach_lo_index = 0;
        int mach_hi_index = 0;
        int alt_lo_index = 0;
        int alt_hi_index = 0;
        Scalar alpha_mach = 0;       // [0, 1]
        Scalar alpha_alt = 0;        // [0, 1]
        bool clamped_mach_low = false;
        bool clamped_mach_high = false;
        bool clamped_alt_low = false;
        bool clamped_alt_high = false;
    };
    GainQuery2D query(Scalar mach, Scalar altitude_m) const;

    // ----- Read-only accessors -------------------------------------------

    const std::vector<Scalar>& mach_axis() const noexcept { return mach_axis_; }
    const std::vector<Scalar>& altitude_axis() const noexcept { return altitude_axis_; }

    // Row-major anchors: anchors()[i_mach * altitude_count() + i_alt].
    const std::vector<LqrSchedule2DPoint>& anchors() const noexcept {
        return anchors_;
    }

    int mach_count() const noexcept {
        return static_cast<int>(mach_axis_.size());
    }
    int altitude_count() const noexcept {
        return static_cast<int>(altitude_axis_.size());
    }

    Scalar mach_min() const noexcept { return mach_axis_.front(); }
    Scalar mach_max() const noexcept { return mach_axis_.back(); }
    Scalar altitude_min_m() const noexcept { return altitude_axis_.front(); }
    Scalar altitude_max_m() const noexcept { return altitude_axis_.back(); }

    // Shape of every K matrix (rows × cols). Useful for tests and
    // for the J-GS.1.6 controller integration (which sizes its
    // working buffer once at construction).
    int gain_rows() const noexcept {
        return static_cast<int>(anchors_.front().K.rows());
    }
    int gain_cols() const noexcept {
        return static_cast<int>(anchors_.front().K.cols());
    }

   private:
    std::vector<Scalar> mach_axis_;
    std::vector<Scalar> altitude_axis_;
    std::vector<LqrSchedule2DPoint> anchors_;
};

}  // namespace jihad::gnc
