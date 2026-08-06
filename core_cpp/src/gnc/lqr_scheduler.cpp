// SPDX-License-Identifier: Apache-2.0
//
// Implementation of LqrScheduler.  See lqr_scheduler.hpp for the
// contract and the rationale for linear-only interpolation.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to LqrController — ships only on
// missions that pick LQR. Linear interpolation across Mach anchors,
// noexcept after R7.3.3b.
//
// @req SR-CTL-LQR-006, SR-CTL-LQR-007

#include "jihad/gnc/lqr_scheduler.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

void require_finite(Scalar v, const std::string& ctx) {
    if (!std::isfinite(v)) {
        JIHAD_THROW_OR_TRAP(LqrScheduleError("LqrScheduler: " + ctx + " is not finite"));
    }
}

void require_finite_matrix(const Eigen::MatrixXd& M, const std::string& ctx) {
    if (!M.allFinite()) {
        JIHAD_THROW_OR_TRAP(LqrScheduleError("LqrScheduler: " + ctx + " has non-finite entries"));
    }
}

// R7.3.3b — noexcept validation helper shared between the legacy
// throwing constructor (which wraps the failure in an exception
// message) and the noexcept try_from_points factory (which returns
// the LqrError directly).
//
// Returns LqrError::Ok on success. Caller is responsible for
// sorting points_ first; this helper assumes the sort is done so
// the duplicate-Mach check can compare adjacent entries.
LqrError validate_sorted_points(const std::vector<LqrSchedulePoint>& pts) noexcept {
    if (pts.empty()) {
        return LqrError::ScheduleEmpty;
    }
    const auto rows = pts.front().K.rows();
    const auto cols = pts.front().K.cols();
    if (rows == 0 || cols == 0) {
        return LqrError::BadKShape;
    }
    for (std::size_t i = 0; i < pts.size(); ++i) {
        const auto& p = pts[i];
        if (!std::isfinite(p.mach)) {
            return LqrError::NonFiniteAnchor;
        }
        if (p.K.rows() != rows || p.K.cols() != cols) {
            return LqrError::BadKShape;
        }
        if (!p.K.allFinite()) {
            return LqrError::NonFiniteAnchor;
        }
        if (i > 0 && pts[i].mach == pts[i - 1].mach) {
            return LqrError::DuplicateMach;
        }
    }
    return LqrError::Ok;
}

}  // namespace

LqrScheduler::LqrScheduler(std::vector<LqrSchedulePoint> points)
    : points_(std::move(points)) {
    if (points_.empty()) {
        JIHAD_THROW_OR_TRAP(LqrScheduleError(
            "LqrScheduler: schedule must contain at least one anchor point"));
    }

    // Sort by Mach so binary search is meaningful; uniqueness check
    // happens *after* sort so the error message can name both
    // duplicates by their post-sort indices.
    std::sort(points_.begin(), points_.end(),
              [](const LqrSchedulePoint& a, const LqrSchedulePoint& b) {
                  return a.mach < b.mach;
              });

    // Shape check: every K must match the first point's shape.
    const auto rows = points_.front().K.rows();
    const auto cols = points_.front().K.cols();
    if (rows == 0 || cols == 0) {
        JIHAD_THROW_OR_TRAP(LqrScheduleError("LqrScheduler: anchor K is empty"));
    }

    for (size_t i = 0; i < points_.size(); ++i) {
        const auto& p = points_[i];
        std::ostringstream ctx;
        ctx << "points[" << i << "]";
        require_finite(p.mach, ctx.str() + ".mach");
        if (p.K.rows() != rows || p.K.cols() != cols) {
            std::ostringstream oss;
            oss << "LqrScheduler: " << ctx.str() << ".K shape "
                << p.K.rows() << "x" << p.K.cols()
                << " differs from points[0].K (" << rows << "x" << cols << ")";
            JIHAD_THROW_OR_TRAP(LqrScheduleError(oss.str()));
        }
        require_finite_matrix(p.K, ctx.str() + ".K");

        if (i > 0 && points_[i].mach == points_[i - 1].mach) {
            std::ostringstream oss;
            oss << "LqrScheduler: duplicate Mach " << points_[i].mach
                << " between points[" << (i - 1) << "] and points[" << i << "]";
            JIHAD_THROW_OR_TRAP(LqrScheduleError(oss.str()));
        }
    }
}

// ---------------------------------------------------------------------------
// R7.3.3b — try_from_points — noexcept factory.
//
// Sort + validate the points list without throwing. Same checks as
// the legacy constructor, just routed through the LqrError enum
// instead of LqrScheduleError exceptions.
//
// Note: std::sort on a vector<LqrSchedulePoint> can theoretically
// throw if the move constructor of LqrSchedulePoint throws. Eigen's
// MatrixXd move ctor IS noexcept (verified by static_assert), so in
// practice the sort cannot throw — but we wrap it in try/catch to
// honour the noexcept contract under standard-conformance pedants.
// ---------------------------------------------------------------------------
LqrError LqrScheduler::try_from_points(
    std::vector<LqrSchedulePoint> points,
    LqrScheduler* out) noexcept {

    if (out == nullptr) {
        return LqrError::NullOutput;
    }

    // Empty check before sort — sorting an empty list is fine, but
    // the diagnostic should name the actual failure.
    if (points.empty()) {
        return LqrError::ScheduleEmpty;
    }

    // Sort + validate. The sort can't allocate (in-place), and
    // Eigen::MatrixXd::operator= for moves is noexcept, so the sort
    // itself is noexcept under our actual operator profile. R7.3.3c
    // removed the conservative try/catch — the canary's STRICT mode
    // (`-fno-exceptions`) refuses to compile try blocks anyway.
    std::sort(points.begin(), points.end(),
              [](const LqrSchedulePoint& a, const LqrSchedulePoint& b) {
                  return a.mach < b.mach;
              });

    const LqrError validation = validate_sorted_points(points);
    if (validation != LqrError::Ok) {
        return validation;
    }

    out->points_ = std::move(points);
    return LqrError::Ok;
}

LqrScheduler::GainQuery LqrScheduler::query(Scalar m) const {
    GainQuery out;
    require_finite(m, "query mach");

    // Single-point schedule → snap.
    if (points_.size() == 1) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        out.clamped_low = m < points_[0].mach;
        out.clamped_high = m > points_[0].mach;
        out.K = points_[0].K;
        return out;
    }

    // Saturation — refuse to extrapolate per SR-CTL-LQR-007.
    if (m <= points_.front().mach) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        out.clamped_low = (m < points_.front().mach);
        out.K = points_.front().K;
        return out;
    }
    if (m >= points_.back().mach) {
        out.lo_index = static_cast<int>(points_.size()) - 1;
        out.hi_index = out.lo_index;
        out.alpha = 0;
        out.clamped_high = (m > points_.back().mach);
        out.K = points_.back().K;
        return out;
    }

    // Find bracket: largest index with mach <= m.
    auto it = std::upper_bound(
        points_.begin(), points_.end(), m,
        [](Scalar val, const LqrSchedulePoint& p) { return val < p.mach; });
    // it points to first element with mach > m, so lo = it-1.
    const int hi = static_cast<int>(it - points_.begin());
    const int lo = hi - 1;

    const Scalar m_lo = points_[lo].mach;
    const Scalar m_hi = points_[hi].mach;
    Scalar alpha = (m - m_lo) / (m_hi - m_lo);
    if (alpha < 0) alpha = 0;
    if (alpha > 1) alpha = 1;

    out.lo_index = lo;
    out.hi_index = hi;
    out.alpha = alpha;
    out.K = (Scalar{1} - alpha) * points_[lo].K + alpha * points_[hi].K;
    return out;
}

Eigen::MatrixXd LqrScheduler::gain_at_mach(Scalar m) const {
    return query(m).K;
}

}  // namespace jihad::gnc
