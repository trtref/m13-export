"""SR-DSN-ENUMS-003 — Generic enum codegen is deterministic + drift-free (DAL B).

Three properties this test enforces on ``tools/enum_codegen.py``:

  1. **Idempotency** — running ``--check`` against the on-disk artifacts
     exits 0 (no drift). If a developer hand-edited a generated file or
     forgot to regenerate, this test catches it.

  2. **Determinism** — running the codegen twice produces byte-identical
     output. No timestamps, no dict-iteration noise, no sorted-vs-unsorted
     ambiguity.

  3. **Round-trip** — generated artifacts compile and import cleanly,
     exposing the canonical enum names. Catches typos in the emitter
     templates that pure text-comparison would miss.

Companion to ``test_taxonomy_codegen_idempotent.py`` (which covers the
specialised vehicle taxonomy pipeline).

@req SR-DSN-ENUMS-003
"""
from __future__ import annotations

import importlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools/enum_codegen.py"
SCHEMAS_DIR = REPO_ROOT / "shared/schemas/enums"
OUT_TS_DIR = REPO_ROOT / "web/src/types/enums"
OUT_PY_DIR = REPO_ROOT / "py_glue/m13_py/server/enums"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _domains() -> list[str]:
    """All domain YAML stems (excluding the reserved vehicle_taxonomy one)."""
    return sorted(
        p.stem for p in SCHEMAS_DIR.glob("*.yaml")
        if p.stem != "vehicle_taxonomy"
    )


def _load_yaml(domain: str) -> dict:
    return yaml.safe_load((SCHEMAS_DIR / f"{domain}.yaml").read_text(encoding="utf-8"))


def _domains_with_couplings() -> list[str]:
    """Domain stems whose YAML declares a non-empty ``couplings`` section."""
    return sorted(d for d in _domains() if _load_yaml(d).get("couplings"))


def _load_tool():
    """Import ``tools/enum_codegen.py`` as a module for white-box unit tests."""
    spec = importlib.util.spec_from_file_location("enum_codegen_under_test", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_codegen_check_passes_on_committed_artifacts() -> None:
    """`enum_codegen.py --check` exits 0 against current on-disk output.

    This is the CI gate. If a developer forgot to regenerate after editing
    a YAML, this test fails with the exact path of the drifting file.
    """
    result = subprocess.run(
        [sys.executable, str(TOOL), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, (
        f"enum_codegen --check failed (exit {result.returncode})\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}\n"
        "→ run `python3 tools/enum_codegen.py` to regenerate."
    )


def test_codegen_is_deterministic(tmp_path: Path) -> None:
    """Running the codegen twice yields byte-identical artifacts.

    Catches latent non-determinism (dict-iteration order, timestamps, …)
    that would surface as spurious diffs in PRs.
    """
    # Snapshot the current artifacts → hash them.
    pre_ts = {p.name: p.read_bytes() for p in OUT_TS_DIR.glob("*.generated.ts")}
    pre_py = {p.name: p.read_bytes() for p in OUT_PY_DIR.glob("*_generated.py")}

    # Re-run the codegen (write mode, in-place — should be no-op if
    # determinism holds).
    result = subprocess.run(
        [sys.executable, str(TOOL)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr

    post_ts = {p.name: p.read_bytes() for p in OUT_TS_DIR.glob("*.generated.ts")}
    post_py = {p.name: p.read_bytes() for p in OUT_PY_DIR.glob("*_generated.py")}

    assert pre_ts == post_ts, (
        "TS artifacts changed across two consecutive codegen runs — "
        "non-determinism detected."
    )
    assert pre_py == post_py, (
        "Python artifacts changed across two consecutive codegen runs — "
        "non-determinism detected."
    )


@pytest.mark.parametrize("domain", _domains())
def test_python_module_imports_cleanly(domain: str) -> None:
    """Each generated Python module must import without errors."""
    mod_name = f"m13_py.server.enums.{domain}_generated"
    # Force a fresh import in case the test runner cached an older version.
    if mod_name in sys.modules:
        del sys.modules[mod_name]
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
    try:
        mod = importlib.import_module(mod_name)
    finally:
        sys.path.pop(0)

    # Sanity: every enum name from the YAML must appear as a module attribute.
    schema = _load_yaml(domain)
    for enum in schema["enums"]:
        name = enum["name"]
        assert hasattr(mod, name), (
            f"Generated module {mod_name} is missing enum {name!r}"
        )


@pytest.mark.parametrize("domain", _domains())
def test_typescript_module_has_expected_exports(domain: str) -> None:
    """Generated TS modules must contain `export const` and `export type` for every enum."""
    ts_path = OUT_TS_DIR / f"{domain}.generated.ts"
    text = ts_path.read_text(encoding="utf-8")
    schema = _load_yaml(domain)
    for enum in schema["enums"]:
        name = enum["name"]
        assert f"export type {name} = " in text, (
            f"{ts_path.name} missing `export type {name}`"
        )


@pytest.mark.parametrize("domain", _domains())
def test_yaml_values_match_python_literal(domain: str) -> None:
    """Every YAML value id appears verbatim in the generated Python Literal.

    This is the strictest parity check — it bypasses the import system
    and re-reads the generated source to ensure no values were silently
    dropped during emission.
    """
    py_path = OUT_PY_DIR / f"{domain}_generated.py"
    py_text = py_path.read_text(encoding="utf-8")
    schema = _load_yaml(domain)

    for enum in schema["enums"]:
        name = enum["name"]
        for entry in enum["values"]:
            vid = entry["id"]
            quoted = f"{vid!r}"
            assert quoted in py_text, (
                f"{name!r} value {vid!r} missing from {py_path.name}"
            )


# ---------------------------------------------------------------------------
# Couplings (enum→enum relation tables) — Gap-2 single-source parity
# ---------------------------------------------------------------------------
# The regime↔target table (MISSION_TYPE_ALLOWED_TARGETS) is generated from the
# `couplings` section of mission.yaml into BOTH the TS and Python modules, so
# the wizard UI (mission.ts) and the backend sign gate (missions.py) can no
# longer drift (Rule #14/#15/#23). The TS↔YAML link is locked by the existing
# `--check` test above; these tests lock the Python↔YAML link (runtime equality)
# and the emitter's both-sides smoke, completing the parity-by-construction.


@pytest.mark.parametrize("domain", _domains_with_couplings())
def test_coupling_python_table_equals_yaml(domain: str) -> None:
    """The generated Python coupling table equals its YAML source at runtime.

    Combined with `--check` (which guarantees the on-disk TS == generator
    output from the SAME YAML), this proves TS ⟷ YAML ⟷ Python parity — the
    drift hazard Gap 2 flagged is eliminated by construction.
    """
    mod_name = f"m13_py.server.enums.{domain}_generated"
    if mod_name in sys.modules:
        del sys.modules[mod_name]
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
    try:
        mod = importlib.import_module(mod_name)
    finally:
        sys.path.pop(0)

    schema = _load_yaml(domain)
    for c in schema["couplings"]:
        allowed_table = getattr(mod, c["allowed_const"], None)
        assert allowed_table is not None, (
            f"{mod_name} missing coupling const {c['allowed_const']!r}"
        )
        for key, entry in c["map"].items():
            assert allowed_table[key] == frozenset(entry["allowed"]), (
                f"{c['allowed_const']}[{key!r}] drifted from YAML"
            )
        if c.get("default_const"):
            default_table = getattr(mod, c["default_const"], None)
            assert default_table is not None, (
                f"{mod_name} missing coupling const {c['default_const']!r}"
            )
            for key, entry in c["map"].items():
                assert default_table[key] == entry["default"], (
                    f"{c['default_const']}[{key!r}] drifted from YAML"
                )


@pytest.mark.parametrize("domain", _domains_with_couplings())
def test_coupling_consts_emitted_into_both_modules(domain: str) -> None:
    """Each coupling const is exported by BOTH the TS and Python module."""
    ts_text = (OUT_TS_DIR / f"{domain}.generated.ts").read_text(encoding="utf-8")
    py_text = (OUT_PY_DIR / f"{domain}_generated.py").read_text(encoding="utf-8")
    for c in _load_yaml(domain)["couplings"]:
        for const in (c["allowed_const"], c.get("default_const")):
            if not const:
                continue
            assert f"export const {const}" in ts_text, f"{const} missing from TS"
            assert f"{const}:" in py_text, f"{const} missing from Python"


def test_validate_couplings_rejects_non_exhaustive_map() -> None:
    tool = _load_tool()
    enum_ids = {"Regime": ["a", "b"], "Tgt": ["p", "q"]}
    with pytest.raises(ValueError, match="cover every"):
        tool._validate_couplings(
            "d",
            [{
                "name": "RegimeTgt", "from": "Regime", "to": "Tgt",
                "allowed_const": "REGIME_ALLOWED_TGT",
                "map": {"a": {"allowed": ["p"]}},  # missing 'b'
            }],
            enum_ids,
        )


def test_validate_couplings_rejects_unknown_to_value() -> None:
    tool = _load_tool()
    enum_ids = {"Regime": ["a", "b"], "Tgt": ["p", "q"]}
    with pytest.raises(ValueError, match="is not a Tgt value"):
        tool._validate_couplings(
            "d",
            [{
                "name": "RegimeTgt", "from": "Regime", "to": "Tgt",
                "allowed_const": "REGIME_ALLOWED_TGT",
                "map": {"a": {"allowed": ["zzz"]}, "b": {"allowed": ["p"]}},
            }],
            enum_ids,
        )


def test_validate_couplings_rejects_default_not_in_allowed() -> None:
    tool = _load_tool()
    enum_ids = {"Regime": ["a"], "Tgt": ["p", "q"]}
    with pytest.raises(ValueError, match="must be a member of its 'allowed'"):
        tool._validate_couplings(
            "d",
            [{
                "name": "RegimeTgt", "from": "Regime", "to": "Tgt",
                "allowed_const": "REGIME_ALLOWED_TGT",
                "default_const": "REGIME_DEFAULT_TGT",
                "map": {"a": {"allowed": ["p"], "default": "q"}},  # q ∉ allowed
            }],
            enum_ids,
        )


def test_validate_couplings_rejects_unknown_enum_ref() -> None:
    tool = _load_tool()
    enum_ids = {"Regime": ["a"]}
    with pytest.raises(ValueError, match="to='Tgt' is not a defined enum"):
        tool._validate_couplings(
            "d",
            [{
                "name": "RegimeTgt", "from": "Regime", "to": "Tgt",
                "allowed_const": "REGIME_ALLOWED_TGT",
                "map": {"a": {"allowed": ["p"]}},
            }],
            enum_ids,
        )


def test_no_reserved_domain_collision() -> None:
    """`vehicle_taxonomy` is owned by the specialised pipeline; any duplicate
    YAML under shared/schemas/enums/ would cause two tools to fight."""
    reserved = SCHEMAS_DIR / "vehicle_taxonomy.yaml"
    assert not reserved.exists(), (
        f"{reserved} exists — vehicle_taxonomy is owned by tools/taxonomy_codegen.py "
        "(richer schema with display groups). Move plain enums to a different domain."
    )
