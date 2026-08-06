"""Signal 6 — launcher reach status."""
from __future__ import annotations
from ..aggregator import RiskSignal


def assess_launcher_reach(status: str = "wired") -> RiskSignal:
    if status == "unwired":
        return RiskSignal(
            name="launcher_reach_status",
            severity=40,
            reason="launcher_unwired",
            detail="Launcher reach signal is unwired — operator cannot verify launcher range.",
            link="/stage/mission/launch-setup",
        )
    if status == "wired_partial":
        return RiskSignal(
            name="launcher_reach_status",
            severity=25,
            reason="launcher_wired_partial",
            detail="Launcher reach partially wired — some range/compatibility checks missing.",
            link="/stage/mission/launch-setup",
        )
    return RiskSignal(
        name="launcher_reach_status",
        severity=0,
        reason="launcher_wired",
        detail="Launcher reach fully wired.",
        link="/stage/mission/launch-setup",
    )
