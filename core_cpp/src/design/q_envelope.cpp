// SPDX-License-Identifier: Apache-2.0
// q_envelope.cpp — GAPS §6.2 max-Q envelope check implementation.
//
// CATEGORY: design_only

#include "jihad/design/q_envelope.hpp"

namespace jihad::design {

double q_threshold_for_class(StructuralClass sclass) {
    switch (sclass) {
        case StructuralClass::Hobby:    return Q_THRESHOLD_HOBBY_PA;
        case StructuralClass::Amateur:  return Q_THRESHOLD_AMATEUR_PA;
        case StructuralClass::Sounding: return Q_THRESHOLD_SOUNDING_PA;
        case StructuralClass::Tactical: return Q_THRESHOLD_TACTICAL_PA;
        case StructuralClass::Exotic:   return Q_THRESHOLD_EXOTIC_PA;
    }
    // Unknown enum value — treat as the conservative Sounding default
    // so the call still produces a sensible verdict.
    return Q_THRESHOLD_SOUNDING_PA;
}

std::string verdict_label(QEnvelopeVerdict v) {
    switch (v) {
        case QEnvelopeVerdict::Safe:         return "safe";
        case QEnvelopeVerdict::Marginal:     return "marginal";
        case QEnvelopeVerdict::Danger:       return "danger";
        case QEnvelopeVerdict::NotEvaluated: return "not_evaluated";
    }
    return "not_evaluated";
}

std::string class_label(StructuralClass c) {
    switch (c) {
        case StructuralClass::Hobby:    return "hobby";
        case StructuralClass::Amateur:  return "amateur";
        case StructuralClass::Sounding: return "sounding";
        case StructuralClass::Tactical: return "tactical";
        case StructuralClass::Exotic:   return "exotic";
    }
    return "sounding";
}

QEnvelopeResult evaluate_q_envelope(
    double max_q_pa,
    StructuralClass sclass) {

    QEnvelopeResult r{};
    r.applied_class    = sclass;
    r.q_threshold_pa   = q_threshold_for_class(sclass);

    // Trajectory not produced yet → NotEvaluated. The UI surface uses
    // this branch to show "Awaiting run results" rather than a misleading
    // 0 Pa verdict.
    if (!(max_q_pa > 0.0)) {
        r.max_q_pa     = 0.0;
        r.margin_ratio = 0.0;
        r.verdict      = QEnvelopeVerdict::NotEvaluated;
        return r;
    }

    r.max_q_pa     = max_q_pa;
    r.margin_ratio = (r.q_threshold_pa - max_q_pa) / r.q_threshold_pa;

    if (r.margin_ratio < 0.0) {
        r.verdict = QEnvelopeVerdict::Danger;
    } else if (r.margin_ratio < Q_MARGIN_WARNING_RATIO) {
        r.verdict = QEnvelopeVerdict::Marginal;
    } else {
        r.verdict = QEnvelopeVerdict::Safe;
    }
    return r;
}

}  // namespace jihad::design
