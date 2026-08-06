"""J-FAULT.7 (Phase 7, 2026-06-07) — translate operator-authored
communications fault scenarios (Pydantic ``_FaultComms``) into the C++
``m13_py.comms_faults.CommsFaultConfig`` consumed by
``Simulator.set_comms_fault_config``.

Mirror of ``fcs_resolver.build_fcs_fault_config`` (Phase 9 sibling) +
``engine_resolver.build_engine_fault_config`` (Phase 3 sibling).

Five armed injectors today (Phase 7 close):

  * F.1 can_bus_drop      — CAN packet loss for a window on a chosen bus
  * F.2 uart_corruption   — probabilistic UART bit-flip events on a chosen UART
  * F.3 telemetry_loss    — ground-link downlink loss on a chosen channel
  * F.4 gps_spoofing      — GPS position perturbed by an NED-frame offset
  * F.5 gps_jamming       — GPS signal-blocking (binary threshold today)

HONEST SCOPE (Rule #36): the host simulator models OBSERVABLE behaviour
via flags + counters on the CommsFaultManager. Callsite wiring (actual
CAN drop, UART frame mangle, WS suppression, EKF GPS-skip, nav delta
addition) is wider sweep — see MOCK_DEBT::comms-* entries (5 entries).
Until then the injectors are observable via the manager accessors only.

When ``faults`` is ``None`` OR no armed sub-fault is present, the helper
returns ``None`` so the caller can skip the Simulator attach entirely —
keeps the no-fault hot path byte-exact (Rule #20).

Rule compliance
───────────────

* Rule #6  — design_only; resolver bridge mirrors the design_only manager.
* Rule #13 — invalid configs rejected at the Pydantic boundary
  (``_FaultCanBusDrop._values_finite`` + 4 sibling validators).
* Rule #14 — Pydantic field aliases mirror the C++ binding's
  ``CommsFaultConfig`` struct exposed in
  ``py_glue/bindings/jihad_py_module.cpp``.
* Rule #20 — deterministic translation; no RNG. The C++ manager owns
  its own RNG (UART corruption is the only consumer) + reseeds on
  ``reset()`` for MC trial independence.
* Rule #23 — sibling helper of ``fcs_resolver`` + ``engine_resolver``;
  same lazy-import pattern + same translation shape.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultComms


# Operator-facing string → C++ enum value mapping (Rule #56 distinct
# labels). The Pydantic Literal already enforces the allow-list; this
# dict is the bridge to the C++ TelemetryChannel enum the binding
# exposes.
_TELEMETRY_CHANNEL_MAP = {
    "rest": "Rest",
    "ws": "Ws",
    "both": "Both",
}


def build_comms_fault_config(faults: Optional[_FaultComms]):
    """Translate the operator-authored ``_FaultComms`` holder into a C++
    ``CommsFaultConfig``. Returns ``None`` when ``faults`` is ``None`` OR
    no sub-fault is armed — the caller (``app._build_full_simulator_
    from_request``) MUST skip ``Simulator.set_comms_fault_config``
    entirely in that case so the no-fault hot path is byte-exact
    (Rule #20).

    Returns the C++ ``m13_py.comms_faults.CommsFaultConfig`` instance (or
    ``None``). The caller passes it directly to
    ``Simulator.set_comms_fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import — the C++ comms binding is loaded only when the
    # operator opts in. Keeps unit tests that mock the binding loadable
    # without forcing the m13_py.comms_faults submodule import.
    import jihad_py as _jp  # type: ignore[import-not-found]

    _cpp = _jp.comms_faults
    cfg = _cpp.CommsFaultConfig()
    armed = False

    if faults.can_bus_drop is not None:
        f = _cpp.CanBusDropFault()
        v = faults.can_bus_drop
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.bus_id = int(v.bus_id)
        cfg.can_bus_drop = f
        armed = True

    if faults.uart_corruption is not None:
        f = _cpp.UartCorruptionFault()
        v = faults.uart_corruption
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.uart_id = int(v.uart_id)
        f.corruption_prob = float(v.corruption_prob)
        cfg.uart_corruption = f
        armed = True

    if faults.telemetry_loss is not None:
        f = _cpp.TelemetryLossFault()
        v = faults.telemetry_loss
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        # Pydantic Literal already enforces the allow-list; the map is
        # the bridge from snake-case-Python to the C++ enum value
        # (Rule #56 distinct label).
        f.channel = getattr(
            _cpp.TelemetryChannel, _TELEMETRY_CHANNEL_MAP[v.channel]
        )
        cfg.telemetry_loss = f
        armed = True

    if faults.gps_spoofing is not None:
        f = _cpp.GpsSpoofingFault()
        v = faults.gps_spoofing
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.delta_lat_deg = float(v.delta_lat_deg)
        f.delta_lon_deg = float(v.delta_lon_deg)
        f.delta_alt_m = float(v.delta_alt_m)
        cfg.gps_spoofing = f
        armed = True

    if faults.gps_jamming is not None:
        f = _cpp.GpsJammingFault()
        v = faults.gps_jamming
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.jamming_strength = float(v.jamming_strength)
        cfg.gps_jamming = f
        armed = True

    if not armed:
        return None
    return cfg
