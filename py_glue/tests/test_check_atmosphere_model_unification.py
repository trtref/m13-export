"""Rule #59 — test-the-tester for the atmosphere-model unification gate.

The gate ``tools/check_atmosphere_model_unification.py`` is the CI guard that
keeps Rule #108 closed: no flight/design consumer may re-introduce a
controller-local ``exp(−h/8500)`` density fit after J-ATM-UNIFY. A gate with
no test is an unproven claim (Rule #59), so this suite verifies the gate:

  1. passes clean on the real tree (only the 3 declared exceptions);
  2. FAILS when an undeclared scale-height fit is injected into a scoped file;
  3. FAILS when a declared exception loses its token (stale allowlist);
  4. its allowlist entries all still exist and still carry the token.

@req SR-ATM-SSOT-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_PATH = REPO_ROOT / "tools" / "check_atmosphere_model_unification.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_atmosphere_model_unification", _GATE_PATH
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def gate():
    return _load_gate()


def test_gate_passes_clean_on_real_tree(gate):
    """The committed tree carries only the declared exceptions."""
    violations, seen = gate.scan()
    assert violations == [], (
        "unexpected undeclared scale-height fit(s) in the real tree: "
        f"{violations}"
    )
    # Every declared exception must actually be present (no stale allowlist).
    assert seen == set(gate._ALLOWLIST), (
        "declared exception(s) missing from the tree — allowlist is stale: "
        f"{set(gate._ALLOWLIST) - seen}"
    )


def test_allowlist_entries_exist_and_carry_the_token(gate):
    """Each declared exception file exists and still contains ``8500``."""
    for rel in gate._ALLOWLIST:
        p = REPO_ROOT / rel
        assert p.is_file(), f"declared exception missing on disk: {rel}"
        text = p.read_text(encoding="utf-8")
        code_hit = any(
            gate._SCALE_HEIGHT_TOKEN.search(gate._strip_comment(line))
            for line in text.splitlines()
        )
        assert code_hit, (
            f"declared exception {rel} no longer has an active 8500 literal — "
            "the gate allowlist is stale"
        )


def test_gate_detects_injected_undeclared_fit(gate, tmp_path, monkeypatch):
    """Injecting a scale-height fit into a scoped file trips the gate.

    Point the gate at a temp scope containing a NEW .cpp with the token; it
    must surface as a violation (the F108 regression this gate exists for).
    """
    fake_dir = tmp_path / "core_cpp" / "src" / "gnc"
    fake_dir.mkdir(parents=True)
    offender = fake_dir / "rogue_controller.cpp"
    offender.write_text(
        "double rho(double h){ return 1.225 * std::exp(-h / 8500.0); }\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_SCOPED_PATHS", ("core_cpp/src/gnc",))
    monkeypatch.setattr(gate, "_ALLOWLIST", {})

    violations, _ = gate.scan()
    assert any(
        v[0] == "core_cpp/src/gnc/rogue_controller.cpp" for v in violations
    ), f"gate failed to detect injected scale-height fit: {violations}"


def test_gate_ignores_comment_only_mentions(gate, tmp_path, monkeypatch):
    """A comment that merely DESCRIBES the legacy fit is not a violation."""
    fake_dir = tmp_path / "core_cpp" / "src" / "gnc"
    fake_dir.mkdir(parents=True)
    doc = fake_dir / "documented.cpp"
    doc.write_text(
        "// legacy density was rho0 * exp(-h/8500) before unification\n"
        "double f(){ return 1.0; }  // no 8500 here either? actually # 8500\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_SCOPED_PATHS", ("core_cpp/src/gnc",))
    monkeypatch.setattr(gate, "_ALLOWLIST", {})

    violations, _ = gate.scan()
    assert violations == [], (
        f"gate wrongly flagged comment-only 8500 mentions: {violations}"
    )


def test_gate_detects_stale_allowlist_via_main(gate, tmp_path, monkeypatch, capsys):
    """A declared exception that lost its token makes --check exit non-zero."""
    fake_dir = tmp_path / "core_cpp" / "src" / "gnc"
    fake_dir.mkdir(parents=True)
    # File exists but has NO 8500 → the allowlist entry is stale.
    (fake_dir / "moved.cpp").write_text("double f(){return 1.0;}\n", "utf-8")
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_SCOPED_PATHS", ("core_cpp/src/gnc",))
    monkeypatch.setattr(
        gate, "_ALLOWLIST", {"core_cpp/src/gnc/moved.cpp": "declared but moved"}
    )
    monkeypatch.setattr(sys, "argv", ["gate", "--check"])
    rc = gate.main()
    assert rc == 1, "stale allowlist must fail --check"
    err = capsys.readouterr().err
    assert "stale allowlist" in err
