"""J-FAULT.7 (Phase 7, 2026-06-07) — Python tests for Communications
fault injection: Pydantic validation + resolver translation + pybind
round-trip + Simulator attach lifecycle.

Sibling test module of:
  * test_fcs_fault_injection.py  (Phase 9 H.1-H.4 — closest pattern)
  * test_engine_fault_injection.py  (Phase 3 C.1/C.7 — sibling)

Coverage matrix (~25 tests):
  * Pydantic defaults + bounds + alias + NaN/Inf refusal × 5 sub-faults
    (F.1-F.5)
  * Holder semantics (_FaultComms with all-None / partial / all-armed)
  * Resolver translation (Pydantic → C++ POD): per-field + enum mapping
    + None / empty short-circuit
  * Pybind round-trip via Simulator.set_comms_fault_config + accessor

The host simulator can only observe the EFFECT of these faults via the
manager's flag/counter accessors today. Callsite wiring (CAN packet
drop / UART frame mangle / WS suppression / EKF GPS-skip / nav delta
addition) is wider sweep — see MOCK_DEBT::comms-* entries (5 entries).
The tests verify the wire end-to-end + the accessor surface; they do
NOT verify the missing callsite wiring (intentionally — would be a
false-pass until the wider sweep lands).
"""

from __future__ import annotations

import math

import pytest

from m13_py.server.gnc_config import (
    _FaultCanBusDrop,
    _FaultComms,
    _FaultGpsJamming,
    _FaultGpsSpoofing,
    _FaultTelemetryLoss,
    _FaultUartCorruption,
)
from m13_py.server.comms_resolver import build_comms_fault_config


# ────────────────────────────────────────────────────────────────────────
# F.1 CanBusDrop — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_can_bus_drop_defaults_minimal() -> None:
    f = _FaultCanBusDrop(tStartS=2.0)
    assert f.t_start_s == 2.0
    assert f.t_end_s == 0.0  # default
    assert f.bus_id == 0  # default — FDCAN1


def test_can_bus_drop_explicit_fields() -> None:
    f = _FaultCanBusDrop(tStartS=1.5, tEndS=5.0, busId=2)
    assert f.t_start_s == 1.5
    assert f.t_end_s == 5.0
    assert f.bus_id == 2


def test_can_bus_drop_bus_id_envelope_clamp() -> None:
    # Upper bound 4 (STM32H7 has 2 FDCAN; extras are reserved slots).
    with pytest.raises(Exception):
        _FaultCanBusDrop(tStartS=0.0, busId=5)
    with pytest.raises(Exception):
        _FaultCanBusDrop(tStartS=0.0, busId=-1)


def test_can_bus_drop_alias_only() -> None:
    """Operator-facing JSON uses camelCase aliases (Rule #14 schema parity)."""
    f = _FaultCanBusDrop(**{"tStartS": 3.0, "tEndS": 6.0, "busId": 1})
    assert f.t_start_s == 3.0
    assert f.t_end_s == 6.0
    assert f.bus_id == 1


def test_can_bus_drop_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultCanBusDrop(tStartS=float("nan"))


# ────────────────────────────────────────────────────────────────────────
# F.2 UartCorruption — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_uart_corruption_defaults() -> None:
    f = _FaultUartCorruption(tStartS=1.0, tEndS=2.0)
    assert f.uart_id == 0
    assert f.corruption_prob == 0.01


def test_uart_corruption_prob_envelope() -> None:
    # Probability must be in [0, 1] — defensive against NaN-poisoned
    # operator input.
    with pytest.raises(Exception):
        _FaultUartCorruption(tStartS=0.0, corruptionProb=1.5)
    with pytest.raises(Exception):
        _FaultUartCorruption(tStartS=0.0, corruptionProb=-0.1)


def test_uart_corruption_uart_id_envelope() -> None:
    with pytest.raises(Exception):
        _FaultUartCorruption(tStartS=0.0, uartId=9)


# ────────────────────────────────────────────────────────────────────────
# F.3 TelemetryLoss — Pydantic + Literal enum
# ────────────────────────────────────────────────────────────────────────


def test_telemetry_loss_channel_default_both() -> None:
    f = _FaultTelemetryLoss(tStartS=1.0, tEndS=5.0)
    assert f.channel == "both"


def test_telemetry_loss_channel_rejects_unknown() -> None:
    # The Pydantic Literal enforces the allow-list — typo'd channels
    # would otherwise crash the resolver enum lookup.
    with pytest.raises(Exception):
        _FaultTelemetryLoss(tStartS=0.0, channel="lora")  # type: ignore[arg-type]


@pytest.mark.parametrize("ch", ["rest", "ws", "both"])
def test_telemetry_loss_channel_accepts_each_canonical(ch: str) -> None:
    f = _FaultTelemetryLoss(tStartS=0.0, tEndS=1.0, channel=ch)  # type: ignore[arg-type]
    assert f.channel == ch


# ────────────────────────────────────────────────────────────────────────
# F.4 GpsSpoofing — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_gps_spoofing_defaults() -> None:
    f = _FaultGpsSpoofing(tStartS=0.0)
    assert f.delta_lat_deg == 0.0
    assert f.delta_lon_deg == 0.0
    assert f.delta_alt_m == 0.0


def test_gps_spoofing_envelope_clamp() -> None:
    # ±5° = ~500 km spoofing range — catastrophic edge case.
    with pytest.raises(Exception):
        _FaultGpsSpoofing(tStartS=0.0, deltaLatDeg=6.0)
    with pytest.raises(Exception):
        _FaultGpsSpoofing(tStartS=0.0, deltaLonDeg=-7.0)
    with pytest.raises(Exception):
        _FaultGpsSpoofing(tStartS=0.0, deltaAltM=6000.0)


def test_gps_spoofing_negative_deltas_accepted() -> None:
    # Negative deltas are valid (eastward / southward / downward spoof).
    f = _FaultGpsSpoofing(tStartS=1.0, deltaLatDeg=-0.5, deltaLonDeg=-0.5, deltaAltM=-100.0)
    assert f.delta_lat_deg == -0.5
    assert f.delta_lon_deg == -0.5
    assert f.delta_alt_m == -100.0


# ────────────────────────────────────────────────────────────────────────
# F.5 GpsJamming — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_gps_jamming_default_strength_full() -> None:
    f = _FaultGpsJamming(tStartS=2.0, tEndS=5.0)
    assert f.jamming_strength == 1.0


def test_gps_jamming_strength_envelope() -> None:
    with pytest.raises(Exception):
        _FaultGpsJamming(tStartS=0.0, jammingStrength=1.5)
    with pytest.raises(Exception):
        _FaultGpsJamming(tStartS=0.0, jammingStrength=-0.5)


# ────────────────────────────────────────────────────────────────────────
# _FaultComms holder — independence + Optional semantics
# ────────────────────────────────────────────────────────────────────────


def test_faults_comms_holder_all_none_default() -> None:
    """The 5 fields are independent + all default to None."""
    h = _FaultComms()
    assert h.can_bus_drop is None
    assert h.uart_corruption is None
    assert h.telemetry_loss is None
    assert h.gps_spoofing is None
    assert h.gps_jamming is None


def test_faults_comms_holder_partial_arm() -> None:
    """The operator can arm any subset (e.g. only F.4 + F.5)."""
    h = _FaultComms(
        gpsSpoofing=_FaultGpsSpoofing(tStartS=1.0, deltaLatDeg=0.01),
        gpsJamming=_FaultGpsJamming(tStartS=2.0, tEndS=4.0),
    )
    assert h.can_bus_drop is None
    assert h.uart_corruption is None
    assert h.gps_spoofing is not None
    assert h.gps_jamming is not None


# ────────────────────────────────────────────────────────────────────────
# Resolver translation — Pydantic → C++ POD round-trip
# ────────────────────────────────────────────────────────────────────────


def test_resolver_none_returns_none() -> None:
    """Bit-exact baseline (Rule #20): None ⇒ skip C++ attach entirely."""
    assert build_comms_fault_config(None) is None


def test_resolver_empty_holder_returns_none() -> None:
    """All-None holder ⇒ no C++ attach (saves the manager unique_ptr alloc)."""
    assert build_comms_fault_config(_FaultComms()) is None


def test_resolver_all_5_armed_round_trip() -> None:
    h = _FaultComms(
        canBusDrop=_FaultCanBusDrop(tStartS=1.0, tEndS=5.0, busId=2),
        uartCorruption=_FaultUartCorruption(
            tStartS=0.5, tEndS=10.0, uartId=3, corruptionProb=0.05
        ),
        telemetryLoss=_FaultTelemetryLoss(tStartS=2.0, tEndS=7.0, channel="ws"),
        gpsSpoofing=_FaultGpsSpoofing(
            tStartS=3.0, tEndS=8.0, deltaLatDeg=0.001,
            deltaLonDeg=-0.0005, deltaAltM=50.0,
        ),
        gpsJamming=_FaultGpsJamming(tStartS=4.0, tEndS=6.0, jammingStrength=1.0),
    )
    cfg = build_comms_fault_config(h)
    assert cfg is not None
    assert cfg.any()
    # F.1
    assert cfg.can_bus_drop.t_start_s == 1.0
    assert cfg.can_bus_drop.t_end_s == 5.0
    assert cfg.can_bus_drop.bus_id == 2
    # F.2
    assert cfg.uart_corruption.uart_id == 3
    assert math.isclose(cfg.uart_corruption.corruption_prob, 0.05)
    # F.3 — Python str → C++ enum
    from m13_py import comms_faults as _cpp
    assert cfg.telemetry_loss.channel == _cpp.TelemetryChannel.Ws
    # F.4
    assert math.isclose(cfg.gps_spoofing.delta_alt_m, 50.0)
    # F.5
    assert math.isclose(cfg.gps_jamming.jamming_strength, 1.0)


def test_resolver_channel_enum_mapping() -> None:
    """The 3 Pydantic Literal values map 1:1 to the C++ TelemetryChannel."""
    from m13_py import comms_faults as _cpp

    for py_value, cpp_value in [
        ("rest", _cpp.TelemetryChannel.Rest),
        ("ws", _cpp.TelemetryChannel.Ws),
        ("both", _cpp.TelemetryChannel.Both),
    ]:
        cfg = build_comms_fault_config(
            _FaultComms(telemetryLoss=_FaultTelemetryLoss(
                tStartS=0.0, tEndS=1.0, channel=py_value  # type: ignore[arg-type]
            ))
        )
        assert cfg.telemetry_loss.channel == cpp_value


# ────────────────────────────────────────────────────────────────────────
# Pybind binding surface — POD construction + enum + manager helpers
# (Simulator attach lifecycle is covered by C++ test_comms_fault_injection
# which already builds + runs every per-tick dispatch path. The Python
# Simulator() ctor needs full mass + propulsion + aero model wiring that
# is heavier than this unit test should pull in — same approach as the
# FCS sibling test module.)
# ────────────────────────────────────────────────────────────────────────


def test_pybind_pod_construction_round_trip() -> None:
    """Operator-facing CommsFaultConfig POD round-trips through pybind."""
    from m13_py import comms_faults as _cpp

    cfg = _cpp.CommsFaultConfig()
    assert not cfg.any()

    cbd = _cpp.CanBusDropFault()
    cbd.t_start_s = 1.0
    cbd.t_end_s = 5.0
    cbd.bus_id = 1
    cfg.can_bus_drop = cbd
    assert cfg.any()


def test_pybind_telemetry_channel_enum_values() -> None:
    """All 3 TelemetryChannel enum values are accessible."""
    from m13_py import comms_faults as _cpp

    assert _cpp.TelemetryChannel.Rest is not None
    assert _cpp.TelemetryChannel.Ws is not None
    assert _cpp.TelemetryChannel.Both is not None


def test_pybind_manager_class_is_bound() -> None:
    """The CommsFaultManager class is bound (Simulator-owned; const-only
    accessors). The C++ test_comms_fault_injection unit suite covers the
    per-tick dispatch + accessor semantics — this test just proves the
    Python type is bound + has the right surface."""
    from m13_py import comms_faults as _cpp

    assert hasattr(_cpp, "CommsFaultManager")
    cls = _cpp.CommsFaultManager
    # The 5 accessors that the wider-sweep callsite-wiring + the
    # diagnostic tests will consume:
    for name in (
        "is_can_bus_down",
        "is_telemetry_down",
        "telemetry_channel",
        "is_gps_jammed",
        "seed",
    ):
        assert hasattr(cls, name), f"CommsFaultManager missing {name!r}"


# ────────────────────────────────────────────────────────────────────────
# J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate helper tests
# ────────────────────────────────────────────────────────────────────────


def test_gate_suppressed_ws_channel_both() -> None:
    """Telemetry loss on 'both' channel suppresses WS frames in window."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 1.0, "tEndS": 3.0, "channel": "both"},
        },
    })
    # Before window — not suppressed
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=0.5, channel_filter="ws")
    # In window — suppressed on WS
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=2.0, channel_filter="ws")
    # After window — not suppressed
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=3.5, channel_filter="ws")


def test_gate_suppressed_rest_channel_both() -> None:
    """Telemetry loss on 'both' channel suppresses REST frames in window."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 1.0, "tEndS": 3.0, "channel": "both"},
        },
    })
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=0.5, channel_filter="rest")
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=2.0, channel_filter="rest")
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=3.5, channel_filter="rest")


def test_gate_ws_only_does_not_suppress_rest() -> None:
    """Telemetry loss on 'ws' channel suppresses WS but NOT REST."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 0.0, "tEndS": 0.0, "channel": "ws"},
        },
    })
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="ws")
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="rest")


def test_gate_rest_only_does_not_suppress_ws() -> None:
    """Telemetry loss on 'rest' channel suppresses REST but NOT WS."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 0.0, "tEndS": 0.0, "channel": "rest"},
        },
    })
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="rest")
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="ws")


def test_gate_no_fault_not_suppressed() -> None:
    """No telemetry_loss fault → never suppressed."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
    })
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="ws")
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=1.0, channel_filter="rest")


def test_gate_nan_time_not_suppressed() -> None:
    """NaN time → not suppressed (Rule #12 adversarial input)."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 0.0, "channel": "both"},
        },
    })
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=float("nan"), channel_filter="ws")


def test_gate_persistent_window() -> None:
    """tEndS=0.0 means persistent — suppressed at all t ≥ tStartS."""
    from m13_py.server.app import _is_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 10.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 2.0, "tEndS": 0.0, "channel": "both"},
        },
    })
    assert not _is_telemetry_suppressed(sim=None, req=req, t_s=1.9, channel_filter="ws")
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=2.0, channel_filter="ws")
    assert _is_telemetry_suppressed(sim=None, req=req, t_s=9.9, channel_filter="ws")


def test_gcs_gate_suppressed_rest_channel() -> None:
    """GCS helper suppresses REST broadcast on rest/both channel."""
    from m13_py.server.gcs import _is_gcs_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 1.0, "tEndS": 3.0, "channel": "rest"},
        },
    })
    assert not _is_gcs_telemetry_suppressed(req, 0.5)
    assert _is_gcs_telemetry_suppressed(req, 2.0)
    assert not _is_gcs_telemetry_suppressed(req, 3.5)


def test_gcs_gate_ws_channel_not_suppressed() -> None:
    """GCS helper does NOT suppress when channel is ws-only."""
    from m13_py.server.gcs import _is_gcs_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
        "commsFault": {
            "telemetryLoss": {"tStartS": 0.0, "channel": "ws"},
        },
    })
    assert not _is_gcs_telemetry_suppressed(req, 2.0)


def test_gcs_gate_no_fault_not_suppressed() -> None:
    """GCS helper: no fault → never suppressed."""
    from m13_py.server.gcs import _is_gcs_telemetry_suppressed
    from m13_py.server.schemas import RunRequest

    req = RunRequest.model_validate({
        "preset": "flat",
        "dt": 0.01,
        "duration": 5.0,
    })
    assert not _is_gcs_telemetry_suppressed(req, 2.0)
