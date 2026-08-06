"""J-FAULT.9 (Phase 9, 2026-06-07) — translate operator-authored FCS
fault scenarios (Pydantic ``_FaultFcs``) into the C++ ``m13_py.
fcs_faults.FcsFaultConfig`` consumed by ``Simulator.set_fcs_fault_config``.

Mirror of ``engine_resolver.build_engine_fault_config`` (Phase 3 sibling).

Four armed injectors today (Phase 9 close):

  * H.1 watchdog_timeout — forced FCS reset + recovery window
    (Simulator zeros autopilot output for `recovery_delay_s`).
  * H.2 math_nan — NaN poisoning of one SimSnapshot field
    (operator picks: position / velocity / attitude / angularRate).
  * H.3 stack_overflow — RTOS task kill + multi-tick freeze of the
    affected subsystem (operator picks: navigation / guidance /
    control / allocator + recovery_ticks).
  * H.4 wcet_violation — dt stretch for `affected_ticks` ticks
    (stretch vs skip mode).

Memory ECC error is intentionally absent — that fault was REMOVED
permanently per operator decision 2026-06-19 (the host simulator's
flat-memory model cannot meaningfully simulate hardware STM32H7
bit-flips); it is no longer a planned fault.

When ``faults`` is ``None`` OR no armed sub-fault is present, the helper
returns ``None`` so the caller can skip the Simulator attach entirely —
keeps the no-fault hot path byte-exact (Rule #20).

Rule compliance
───────────────

* Rule #6  — the C++ ``FcsFaultManager`` + ``IFcsFaultInjector``
  subclasses are design_only; the resolver bridge belongs in
  design_only Python (this module).
* Rule #13 — invalid configs are rejected at the Pydantic boundary
  (``_FaultWatchdogTimeout._values_finite`` + ``_FaultMathNan._t_start
  _finite`` + ``_FaultStackOverflow._t_start_finite`` +
  ``_FaultWcetViolation._values_finite``). This resolver trusts the
  validated input + defensively forwards the POD.
* Rule #14 — the Pydantic ``_FaultFcs`` fields map 1:1 to the C++
  ``FcsFaultConfig`` struct exposed by the binding (see
  ``py_glue/bindings/jihad_py_module.cpp`` ``FcsFaultConfig`` +
  ``WatchdogTimeoutFault`` + ``MathNanFault`` + ``StackOverflowFault``
  + ``WcetViolationFault`` + 3 enum mirrors).
* Rule #20 — no RNG; deterministic translation. The Simulator-side
  per-tick dispatch is also deterministic given the same operator
  config.
* Rule #23 — sibling helper of ``engine_resolver.build_engine_fault_
  config`` + ``actuator_resolver.build_actuator_fault_config``; same
  lazy-import pattern + same translation shape.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultFcs


# Operator-facing string → C++ enum value mapping (Rule #56 distinct
# labels). The Pydantic Literal already enforces the allow-list; this
# dict is the bridge to the C++ enum the binding exposes.
_NAN_TARGET_MAP = {
    "position": "Position",
    "velocity": "Velocity",
    "attitude": "Attitude",
    "angularRate": "AngularRate",
}
_STACK_TARGET_MAP = {
    "navigation": "Navigation",
    "guidance": "Guidance",
    "control": "Control",
    "allocator": "Allocator",
}
_WCET_MODE_MAP = {
    "stretch": "Stretch",
    "skip": "Skip",
}


def build_fcs_fault_config(faults: Optional[_FaultFcs]):
    """Translate the operator-authored ``_FaultFcs`` holder into a C++
    ``FcsFaultConfig``. Returns ``None`` when ``faults`` is ``None`` OR
    no sub-fault is armed — the caller (``app._build_full_simulator_
    from_request``) MUST skip ``Simulator.set_fcs_fault_config``
    entirely in that case so the no-fault hot path is byte-exact
    (Rule #20).

    Returns the C++ ``m13_py.fcs_faults.FcsFaultConfig`` instance (or
    ``None``). The caller passes it directly to ``Simulator.set_fcs_
    fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import — the C++ FCS binding is loaded only when the
    # operator opts in. Keeps unit tests that mock the binding loadable
    # without forcing the m13_py.fcs_faults submodule import.
    import jihad_py as _jp  # type: ignore[import-not-found]

    _cppfcs = _jp.fcs_faults
    cfg = _cppfcs.FcsFaultConfig()
    armed = False

    if faults.watchdog_timeout is not None:
        wd = _cppfcs.WatchdogTimeoutFault()
        w = faults.watchdog_timeout
        wd.t_start_s = float(w.t_start_s)
        wd.recovery_delay_s = float(w.recovery_delay_s)
        cfg.watchdog_timeout = wd
        armed = True

    if faults.math_nan is not None:
        nan = _cppfcs.MathNanFault()
        n = faults.math_nan
        nan.t_start_s = float(n.t_start_s)
        # Pydantic Literal already enforces the allow-list; the map is
        # the bridge from snake-case-Python to the C++ enum value
        # (Rule #56 distinct label).
        nan.target = getattr(
            _cppfcs.NanTarget, _NAN_TARGET_MAP[n.target]
        )
        cfg.math_nan = nan
        armed = True

    if faults.stack_overflow is not None:
        st = _cppfcs.StackOverflowFault()
        s = faults.stack_overflow
        st.t_start_s = float(s.t_start_s)
        st.target = getattr(
            _cppfcs.StackOverflowTarget, _STACK_TARGET_MAP[s.target]
        )
        st.recovery_ticks = int(s.recovery_ticks)
        cfg.stack_overflow = st
        armed = True

    if faults.wcet_violation is not None:
        wv = _cppfcs.WcetViolationFault()
        w = faults.wcet_violation
        wv.t_start_s = float(w.t_start_s)
        wv.delay_factor = float(w.delay_factor)
        wv.affected_ticks = int(w.affected_ticks)
        wv.mode = getattr(_cppfcs.WcetMode, _WCET_MODE_MAP[w.mode])
        cfg.wcet_violation = wv
        armed = True

    if not armed:
        return None
    return cfg
