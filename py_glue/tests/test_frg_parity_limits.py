"""J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — frozen parity-limits authority.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §4.3 / §5 Phase 3 item #6.
Proves the runtime comparator consumes docs/system/FRG_PARITY_LIMITS.yaml as the
single source and fails closed (Rule #13/#67) on missing file / drift /
non-numeric / non-not_qualified state.
"""
import pytest

from m13_py.server import reference_trajectory as rt
from m13_py.server.frg_parity_limits import (
    FrozenParityLimitsError,
    load_frozen_diagnostic_limits,
    resolve_diagnostic_limits,
)


def test_frozen_file_exists_and_loads():
    limits = load_frozen_diagnostic_limits()
    assert set(limits) == {
        "time_max_abs_s",
        "tetac_rmse_deg",
        "psic_rmse_deg",
        "zm_position_rmse_m",
        "zm_velocity_rmse_m_s",
    }
    assert limits["tetac_rmse_deg"] == 0.25
    assert limits["zm_position_rmse_m"] == 100.0


def test_runtime_declaration_matches_frozen_file():
    """The in-code comparator limits are value-identical to the sealed file."""
    resolved = resolve_diagnostic_limits(rt._INDEPENDENT_REFERENCE_LIMITS)
    assert resolved == {
        key: float(value)
        for key, value in rt._INDEPENDENT_REFERENCE_LIMITS.items()
    }


def test_missing_file_fails_closed(tmp_path):
    with pytest.raises(FrozenParityLimitsError, match="missing"):
        load_frozen_diagnostic_limits(tmp_path / "nope.yaml")


def test_drift_from_declaration_fails_closed():
    drifted = dict(rt._INDEPENDENT_REFERENCE_LIMITS)
    drifted["tetac_rmse_deg"] = 0.99  # loosen the sealed limit in code only
    with pytest.raises(FrozenParityLimitsError, match="drifted"):
        resolve_diagnostic_limits(drifted)


def _write_yaml(tmp_path, body: str):
    path = tmp_path / "limits.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_non_numeric_limit_fails_closed(tmp_path):
    path = _write_yaml(
        tmp_path,
        "qualification:\n"
        "  status: not_qualified\n"
        "diagnostic_limits:\n"
        "  tetac_rmse_deg:\n"
        "    value: not-a-number\n",
    )
    with pytest.raises(FrozenParityLimitsError, match="numeric"):
        load_frozen_diagnostic_limits(path)


def test_qualified_status_fails_closed(tmp_path):
    path = _write_yaml(
        tmp_path,
        "qualification:\n"
        "  status: qualified\n"
        "diagnostic_limits:\n"
        "  tetac_rmse_deg:\n"
        "    value: 0.25\n",
    )
    with pytest.raises(FrozenParityLimitsError, match="not_qualified"):
        load_frozen_diagnostic_limits(path)


def test_missing_blocks_fail_closed(tmp_path):
    path = _write_yaml(tmp_path, "just: a-scalar-mapping\n")
    with pytest.raises(FrozenParityLimitsError):
        load_frozen_diagnostic_limits(path)
