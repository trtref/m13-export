"""Signal 2 — mock coverage residual."""
from __future__ import annotations
from ..aggregator import RiskSignal


_HARDWARE_REVIEW_LINK = "/stage/hardware/configurator?mode=review"


def assess_mock_coverage(sources: dict[str, str]) -> RiskSignal:
    synthetic = [k for k, v in sources.items() if v == "synthetic"]
    if synthetic:
        return RiskSignal(
            name="mock_coverage_residual",
            severity=50,
            reason=f"synthetic_evidence_{len(synthetic)}",
            detail=(
                f"{len(synthetic)} Stage-6 evidence record(s) carry "
                f"source=synthetic: {', '.join(synthetic[:5])}."
            ),
            link=_HARDWARE_REVIEW_LINK,
        )
    legacy = [k for k, v in sources.items() if v == "legacy_pre_J_HSH"]
    if legacy:
        return RiskSignal(
            name="mock_coverage_residual",
            severity=30,
            reason=f"legacy_evidence_{len(legacy)}",
            detail=(
                f"{len(legacy)} Stage-6 evidence record(s) are legacy "
                "(pre-J-HSH). Capture current hardware evidence before review."
            ),
            link=_HARDWARE_REVIEW_LINK,
        )
    return RiskSignal(
        name="mock_coverage_residual",
        severity=0,
        reason="all_hardware",
        detail="All supplied Stage-6 evidence records are backed by real hardware.",
        link=_HARDWARE_REVIEW_LINK,
    )
