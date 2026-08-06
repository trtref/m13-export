from __future__ import annotations

from tools import check_linux_rt as gate


def _info(system: str, version: str) -> dict:
    return {
        "system": system,
        "release": "6.1-test",
        "version": version,
        "machine": "x86_64",
        "node": "test",
    }


def test_negative_non_preemptible_linux_kernel_fails() -> None:
    status, message = gate.check_rt(_info("Linux", "generic kernel"))
    assert status == gate.STATUS_FAIL
    assert "non-preemptible" in message


def test_positive_preempt_rt_kernel_passes() -> None:
    status, message = gate.check_rt(_info("Linux", "PREEMPT_RT"))
    assert status == gate.STATUS_PASS
    assert "PREEMPT_RT" in message


def test_edge_non_linux_host_is_skipped() -> None:
    status, message = gate.check_rt(_info("Darwin", "generic"))
    assert status == gate.STATUS_SKIP
    assert "N/A" in message


def test_smoke_live_kernel_probe_returns_stable_shape() -> None:
    info = gate.kernel_info()
    status, message = gate.check_rt(info)
    assert status in {
        gate.STATUS_PASS,
        gate.STATUS_WARN,
        gate.STATUS_FAIL,
        gate.STATUS_SKIP,
    }
    assert isinstance(message, str) and message


def test_positive_preempt_dynamic_is_development_warning() -> None:
    status, message = gate.check_rt(_info("Linux", "PREEMPT_DYNAMIC"))
    assert status == gate.STATUS_WARN
    assert "not PREEMPT_RT" in message
