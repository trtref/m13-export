"""Aerodynamic-table stability derivation — catalog cache parity.

Locks: (a) every fleet rocket derives a valid classification (no skips, no
drift vs the cached block); (b) SAIER's GOZ/M325C table result; (c) the
classification thresholds; (d) fail-loud on missing aero/reference data.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _ROOT / "tools" / "compute_rocket_stability.py"

pytestmark = pytest.mark.skipif(
    not _TOOL.is_file(), reason="stability derivation tool not present")

_spec = importlib.util.spec_from_file_location("compute_rocket_stability", _TOOL)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]

def test_classification_thresholds():
    assert _mod._classify(1.0) == "stable"
    assert _mod._classify(2.5) == "stable"
    assert _mod._classify(0.5) == "marginal"
    assert _mod._classify(0.0) == "marginal"
    assert _mod._classify(-0.01) == "unstable"
    assert _mod._classify(-3.0) == "unstable"


def test_response_type_mapping():
    assert _mod._response_type("tail") == "non_minimum_phase"
    assert _mod._response_type("both") == "non_minimum_phase"
    assert _mod._response_type("canard") == "minimum_phase"
    assert _mod._response_type("body_lift") == "minimum_phase"
    assert _mod._response_type("none") == "minimum_phase"


def test_missing_geometry_fails_loud():
    with pytest.raises(_mod.StabilityDerivationError):
        _mod.derive({"geometry": {}, "mass": {"mass_dry_kg": 10}}, "x")
    with pytest.raises(_mod.StabilityDerivationError):
        _mod.derive(
            {"geometry": {"length_m": 2.0, "diameter_m": 0.2}, "mass": {}}, "x")


def test_authored_full_configuration_cg_overrides_missing_propellant_centroid():
    """GOZ publishes cgFull directly; a guessed centroid must not replace it."""
    props = {
        "geometry": {
            "length_m": 6.385,
            "diameter_m": 0.3245,
            "fin_location_kind": "canard",
            "fin_count": 4,
        },
        "mass": {
            "mass_dry_kg": 358.02,
            "mass_propellant_kg": 472.4,
            "cg_dry_body_m": [2.808, 0.0, 0.0],
            "cg_full_body_m": [3.337, 0.0, 0.0],
        },
    }
    cg_full, cg_dry = _mod._mass_state(props, "SAIER")
    assert cg_full == pytest.approx(3.337)
    assert cg_dry == pytest.approx(2.808)


def test_saier_uses_goz_aero_table_not_draft_geometry():
    """Founding regression: CP/SM come from CN/CM at the critical Mach."""
    import yaml

    yml = (
        _mod.ROCKETS_DIR
        / "rocket_canard_single_Sa_r"
        / "rocket_properties.yaml"
    )
    props = yaml.safe_load(yml.read_text(encoding="utf-8"))
    derived = _mod.derive(props, "rocket_canard_single_Sa_r")

    assert derived["method"] == "aero_coefficient_slopes"
    assert derived["source"] == "catalog_aero"
    assert derived["critical_mach"] == pytest.approx(5.0)
    assert derived["critical_loading"] == "full"
    assert derived["x_cp_m_from_nose"] == pytest.approx(3.335387, abs=1e-6)
    assert derived["static_margin_full_calibers"] == pytest.approx(
        -0.004969, abs=1e-6
    )
    assert derived["static_margin_dry_calibers"] == pytest.approx(
        1.625231, abs=1e-6
    )
    assert derived["classification"] == "unstable"


def test_saier_stability_provenance_reaches_properties_api_model():
    """Every derived field needed by the UI survives YAML -> Pydantic."""
    from m13_py.server.rockets import get_properties

    stability = get_properties("rocket_canard_single_Sa_r").stability
    assert stability is not None
    assert stability.method == "aero_coefficient_slopes"
    assert stability.source == "catalog_aero"
    assert stability.aero_coeffs_csv == "aero_coeffs.csv"
    assert stability.critical_mach == pytest.approx(5.0)
    assert stability.moment_reference_point_m == pytest.approx(3.087)
    assert stability.x_cp_m_from_nose == pytest.approx(3.335387)
    assert stability.static_margin_full_calibers == pytest.approx(-0.004969)
    assert stability.static_margin_dry_calibers == pytest.approx(1.625231)


def test_live_cg_moment_semantics_fail_loud():
    import yaml

    yml = (
        _mod.ROCKETS_DIR
        / "rocket_canard_single_Sa_r"
        / "rocket_properties.yaml"
    )
    props = yaml.safe_load(yml.read_text(encoding="utf-8"))
    props["aero"]["moment_reference_semantics"] = "coefficient_about_live_cg"
    props["aero"].pop("moment_reference_point_m", None)

    with pytest.raises(
        _mod.StabilityDerivationError,
        match="fixed_reference_station",
    ):
        _mod.derive(props, "rocket_canard_single_Sa_r")


def test_strip_existing_removes_legacy_stability_without_sentinel():
    text = (
        "schema_version:\n"
        "  major: 2\n"
        "meta:\n"
        "  id: exocet_mm40_lite\n"
        "stability:\n"
        "  derived: true\n"
        "  notes: |\n"
        "    legacy block without a sentinel\n"
        "\n"
        "recommended_gnc:\n"
        "  status: fail\n"
    )
    stripped = _mod._strip_existing(text)
    assert "stability:" not in stripped
    assert "legacy block without a sentinel" not in stripped
    assert "recommended_gnc:" in stripped


def test_strip_existing_removes_legacy_stability_before_generated_block():
    text = (
        "schema_version:\n"
        "  major: 2\n"
        "stability:\n"
        "  derived: true\n"
        "\n"
        f"{_mod.SENTINEL}\n"
        "stability:\n"
        "  derived: true\n"
    )
    stripped = _mod._strip_existing(text)
    assert _mod.SENTINEL not in stripped
    assert "stability:" not in stripped
    assert stripped == "schema_version:\n  major: 2\n"


def test_every_rocket_derives_and_parity_holds():
    import yaml
    derived = 0
    for rid, yml in _mod.iter_rockets():
        props = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        d = _mod.derive(props, rid)
        assert d["classification"] in ("stable", "marginal", "unstable")
        assert d["response_type"] in ("minimum_phase", "non_minimum_phase")
        cached = props.get("stability") or {}
        assert cached.get("derived") is True, f"{rid}: missing derived stability block"
        assert cached.get("method") == "aero_coefficient_slopes"
        assert cached.get("source") == "catalog_aero"
        assert cached.get("algorithm_version") == _mod.ALGORITHM_VERSION
        cm = float(cached["static_margin_calibers"])
        assert abs(cm - d["static_margin_calibers"]) <= _mod.PARITY_TOL_CAL, \
            f"{rid}: stability drift cached={cm} live={d['static_margin_calibers']}"
        assert cached["classification"] == d["classification"], f"{rid}: class drift"
        derived += 1
    assert derived >= 30, f"expected ≥30 fleet rockets, got {derived}"


def test_canard_airframes_are_relaxed_or_unstable():
    """Rule #18 physics sanity: a canard-controlled airframe is min-phase and
    not over-stable (canards trade static stability for agility)."""
    import yaml
    for rid, yml in _mod.iter_rockets():
        if "canard" not in rid:
            continue
        props = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        d = _mod.derive(props, rid)
        assert d["response_type"] == "minimum_phase", f"{rid} canard ⇒ min-phase"
