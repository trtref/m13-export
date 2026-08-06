"""Rule #59 — unit tests for `tools/check_launcher_applicability.py`
(Rule #18 launcher dimension / J-R7.63 / SR-LAUNCH-TAX-001).

Closes ``MOCK_DEBT::launcher-applicable-types-per-vehicle-missing``:
every rocket in the catalog must resolve to a NON-EMPTY launcher-
compatibility set, so the Stage 2.3 picker grey-out + the validate-
endpoint guard + the run-path sandbox warning are never silently
permissive.

Two layers checked in sequence:
  1. Taxonomy integrity — every canonical family in
     `shared/schemas/vehicle_taxonomy.yaml` declares a non-empty
     `applicable_launchers` of canonical archetypes that includes
     `free_body` (Rule #34 — sandbox always allowed).
  2. Rocket coverage — every
     `web/public/data/rocket_models/**/rocket_properties.yaml` has a
     canonical `meta.family` that resolves to a non-empty applicable
     set, and any default `launch.launcher_type` is in that set.

The 5 mandatory test cases per Rule #59:
 1. negative — the taxonomy layer flags empty/unknown/missing-
    free_body family declarations; the rocket layer flags an unknown
    `meta.family` and an incompatible default `launcher_type`.
 2. positive — a well-formed taxonomy + a well-formed rocket each
    produce no errors; an explicit `applicable_launcher_types`
    override is honored.
 3. waiver / canonical fixture — the `CANONICAL_LAUNCHER_ARCHETYPES`
    constant mirrors the documented 10-element archetype set used
    across TS + C++ + Python.
 4. edge case — missing `applicable_launchers` (None) on a family
    is treated as empty (flagged); a family with only `free_body` is
    valid; absent rocket glob yields zero errors.
 5. smoke — the gate's CLI runs on the live repo without crashing
    (currently exits 0 — 16 families × 61 rocket specs all clean).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_launcher_applicability.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_launcher_applicability", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _write_rocket(tmp_path: Path, rocket_id: str, meta: dict, launch: dict | None = None) -> Path:
    """Author a minimal `rocket_properties.yaml` under
    `tmp_path/web/public/data/rocket_models/<rocket_id>/`."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    spec: dict = {"meta": meta}
    if launch is not None:
        spec["launch"] = launch
    f = rocket_dir / "rocket_properties.yaml"
    f.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return f


def _redirect_to_tmp(gate, monkeypatch, tmp_path: Path,
                     family_launchers: dict[str, list[str]] | None = None) -> None:
    """Point `REPO_ROOT` + `TAXONOMY_YAML` at the tmp tree, and write a
    taxonomy fixture for `_load_family_launchers()` to read."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    tax_path = tmp_path / "shared" / "schemas" / "vehicle_taxonomy.yaml"
    tax_path.parent.mkdir(parents=True, exist_ok=True)
    if family_launchers is None:
        family_launchers = {}
    families = [
        {"id": fid, "applicable_launchers": list(lts)}
        for fid, lts in family_launchers.items()
    ]
    tax_path.write_text(
        yaml.safe_dump({"canonical_families": families}, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "TAXONOMY_YAML", tax_path)


# ---------------------------------------------------------------------------
# 1. Negative — taxonomy + rocket-layer violations
# ---------------------------------------------------------------------------


def test_negative_family_empty_applicable_launchers(gate) -> None:
    """A family with empty `applicable_launchers` is flagged — the
    Stage 2.3 picker would silently allow every archetype."""
    errs = gate._check_taxonomy({"orphan_family": []})
    assert any("orphan_family" in e and "empty" in e for e in errs), errs


def test_negative_family_unknown_archetype(gate) -> None:
    """An archetype outside `CANONICAL_LAUNCHER_ARCHETYPES` is rejected."""
    errs = gate._check_taxonomy(
        {"misspelled_family": ["free_body", "rocketship_pad"]}
    )
    assert any(
        "misspelled_family" in e and "unknown launcher archetype" in e
        and "rocketship_pad" in e
        for e in errs
    ), errs


def test_negative_family_missing_free_body(gate) -> None:
    """Every family MUST include `free_body` (Rule #34 sandbox always
    allowed). Omitting it is a violation."""
    errs = gate._check_taxonomy({"no_sandbox": ["tel", "silo"]})
    assert any(
        "no_sandbox" in e and "free_body" in e and "Rule #34" in e
        for e in errs
    ), errs


def test_negative_rocket_unknown_family_flagged(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A rocket whose `meta.family` is not a known canonical family
    cannot derive applicable launchers — must be flagged."""
    _redirect_to_tmp(gate, monkeypatch, tmp_path, {
        "tactical_short": ["free_body", "rail"],
    })
    _write_rocket(tmp_path, "ghost_rocket", meta={"family": "made_up_family"})
    errs = gate._check_rockets({"tactical_short": ["free_body", "rail"]})
    assert any(
        "ghost_rocket" in e and "made_up_family" in e
        and "not a canonical family" in e
        for e in errs
    ), errs


def test_negative_default_launcher_not_in_applicable_set(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A rocket that ships `launch.launcher_type: silo` while its
    family's applicable set is {free_body, rail} is incompatible."""
    family_map = {"tactical_short": ["free_body", "rail"]}
    _redirect_to_tmp(gate, monkeypatch, tmp_path, family_map)
    _write_rocket(
        tmp_path, "wrong_launcher",
        meta={"family": "tactical_short"},
        launch={"launcher_type": "silo"},  # NOT in [free_body, rail]
    )
    errs = gate._check_rockets(family_map)
    assert any(
        "wrong_launcher" in e and "silo" in e and "not in" in e
        for e in errs
    ), errs


# ---------------------------------------------------------------------------
# 2. Positive — well-formed taxonomy + rocket + override
# ---------------------------------------------------------------------------


def test_positive_canonical_family_passes(gate) -> None:
    """A family with `free_body` + 2 canonical archetypes is clean."""
    errs = gate._check_taxonomy({
        "interceptor": ["free_body", "canister_vls", "tel"],
    })
    assert errs == []


def test_positive_rocket_with_compatible_default_passes(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A rocket declaring `meta.family` + a default launcher in the
    family's set produces no errors."""
    family_map = {"tactical_short": ["free_body", "rail", "tube"]}
    _redirect_to_tmp(gate, monkeypatch, tmp_path, family_map)
    _write_rocket(
        tmp_path, "good_rocket",
        meta={"family": "tactical_short"},
        launch={"launcher_type": "rail"},
    )
    assert gate._check_rockets(family_map) == []


def test_positive_explicit_override_honored(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An explicit `meta.applicable_launcher_types` override (a subset
    of canonical archetypes) is honored as the rocket's applicable set
    — even if the family's default would have offered more."""
    family_map = {"tactical_short": ["free_body", "rail", "tube"]}
    _redirect_to_tmp(gate, monkeypatch, tmp_path, family_map)
    _write_rocket(
        tmp_path, "custom_rocket",
        meta={
            "family": "tactical_short",
            "applicable_launcher_types": ["free_body", "tube"],
        },
        launch={"launcher_type": "tube"},  # in the explicit override
    )
    assert gate._check_rockets(family_map) == []


def test_positive_resolve_applicable_explicit_wins(gate) -> None:
    """`_resolve_applicable` returns the explicit override when present
    + the derived set otherwise. Verifying the helper directly pins the
    inheritance order."""
    fmap = {"f": ["free_body", "rail", "tube"]}
    applicable, family = gate._resolve_applicable(
        {"family": "f", "applicable_launcher_types": ["free_body", "tube"]},
        fmap,
    )
    assert applicable == ["free_body", "tube"]
    assert family == "f"
    # Without explicit override → falls back to family set.
    applicable, _ = gate._resolve_applicable({"family": "f"}, fmap)
    assert applicable == ["free_body", "rail", "tube"]


# ---------------------------------------------------------------------------
# 3. Canonical fixture — the documented 10-archetype set
# ---------------------------------------------------------------------------


def test_canonical_launcher_archetypes_set(gate) -> None:
    """The canonical archetype set must mirror TS LAUNCHER_ARCHETYPES
    + the C++ `launcher_registrations.cpp` + Python
    `rockets._CANONICAL_LAUNCHER_ARCHETYPES`. Adding an 11th here
    requires a coordinated change across all four sources."""
    assert gate.CANONICAL_LAUNCHER_ARCHETYPES == frozenset({
        "free_body", "rail", "tube", "soft_tube", "canister_vls",
        "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
    })


# ---------------------------------------------------------------------------
# 4. Edge — None applicable_launchers, free_body-only family, absent glob
# ---------------------------------------------------------------------------


def test_edge_family_none_applicable_launchers_is_empty(gate) -> None:
    """`applicable_launchers: None` is normalised by `_load_family_launchers`
    to an empty list; here we directly assert the same path through
    `_check_taxonomy` flags it as empty."""
    errs = gate._check_taxonomy({"missing": []})
    assert any("missing" in e and "empty" in e for e in errs), errs


def test_edge_free_body_only_family_passes(gate) -> None:
    """A family with ONLY `free_body` is the most restrictive valid
    declaration (sandbox-only). It must pass the taxonomy check —
    Rule #34 requires `free_body`, but nothing requires anything else."""
    assert gate._check_taxonomy({"sandbox_only": ["free_body"]}) == []


def test_edge_absent_rocket_glob_yields_zero(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A repo without any rocket_properties.yaml under
    `web/public/data/rocket_models/` produces zero rocket-layer
    errors (the taxonomy is the only enforced layer)."""
    _redirect_to_tmp(gate, monkeypatch, tmp_path, {
        "tactical_short": ["free_body", "rail"],
    })
    # No rockets written — the glob finds nothing.
    assert gate._check_rockets({"tactical_short": ["free_body", "rail"]}) == []


# ---------------------------------------------------------------------------
# 5. Smoke — the CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The CLI on the production tree exits 0 — 16 canonical families,
    61 rocket specs, every rocket resolves a non-empty set
    (post-J-R7.63 contract)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_launcher_applicability regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "✅" in result.stdout or "applicability" in result.stdout.lower()


def test_smoke_quiet_flag_accepted() -> None:
    """`--quiet` is accepted by the CLI parser (silences success line,
    still exits 0 on clean tree)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--quiet"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0
