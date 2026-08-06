"""Signal 3 — CAL pipeline status (J-CAR)."""
from __future__ import annotations
from typing import Any, Optional
from ..aggregator import RiskSignal


def assess_cal_pipeline(receipt: Optional[dict[str, Any]] = None) -> RiskSignal:
    if receipt is None:
        return RiskSignal(
            name="cal_pipeline_status",
            severity=100,
            reason="no_cal_receipt",
            detail="No CAL receipt from the board. The EKF may be running identity calibration.",
            link="/stage/calibration",
        )
    status = receipt.get("status", "")
    if status != "Ok":
        return RiskSignal(
            name="cal_pipeline_status",
            severity=100,
            reason=f"cal_status_{status}",
            detail=f"CAL load result: {status}. Board is NOT running calibrated EKF.",
            link="/stage/calibration",
        )
    fp = receipt.get("cal_key_fingerprint", "")
    if not fp:
        return RiskSignal(
            name="cal_pipeline_status",
            severity=80,
            reason="fingerprint_missing",
            detail="CAL loaded Ok but fingerprint is empty — provenance unverified.",
            link="/stage/calibration",
        )
    return RiskSignal(
        name="cal_pipeline_status",
        severity=0,
        reason="cal_ok",
        detail=f"CAL applied · fp:{fp} · verifier:{receipt.get('bsp_verifier_name', '—')}.",
        link="/stage/calibration",
    )
