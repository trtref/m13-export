"""J-ENV-MSIS Phase 5G — atmosphere index tool contract (Rule #59 test-the-tester).

``tools/regenerate_atmosphere_index.py`` is the CI gate guarding the frozen
atmosphere-profile SSOT (manifest freshness + per-profile SHA-256 seal). A CI
gate without its own tests is an unverified verifier (Rule #59), so this suite
pins the gate's contract against a disposable copy of the committed library:

  * the committed library itself passes ``--check`` (green baseline);
  * ``--write`` is deterministic — two consecutive runs are byte-identical
    (Rule #20);
  * a stale / missing ``index.json`` trips ``--check`` (exit 1);
  * a tampered CSV byte trips the seal check (exit 1, Rule #67/#68);
  * a provenance file missing a required key trips the schema check (exit 1).

@req SR-ENV-ATM-MSIS-002
"""
from __future__ import annotations

import importlib.util as _ilu
import shutil
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _ROOT / "tools" / "regenerate_atmosphere_index.py"
_PROFILES_DIR = _ROOT / "web" / "public" / "data" / "atmosphere_profiles"


def _load_tool():
    spec = _ilu.spec_from_file_location("_atm_index_tool", _TOOL_PATH)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TOOL = _load_tool()


@pytest.fixture()
def lib_copy(tmp_path: Path) -> Path:
    """A disposable byte-for-byte copy of the committed profile library."""
    dest = tmp_path / "atmosphere_profiles"
    shutil.copytree(_PROFILES_DIR, dest)
    return dest


def test_committed_library_passes_check() -> None:
    """The committed SSOT itself must be green (fresh manifest + intact seals)."""
    assert TOOL.main(["--check"]) == 0


def test_write_is_deterministic(lib_copy: Path) -> None:
    """Two consecutive --write runs over the same bytes are byte-identical (Rule #20)."""
    index = lib_copy / "index.json"
    assert TOOL.main(["--write", "--base", str(lib_copy)]) == 0
    first = index.read_bytes()
    assert TOOL.main(["--write", "--base", str(lib_copy)]) == 0
    assert index.read_bytes() == first


def test_missing_index_trips_check(lib_copy: Path) -> None:
    (lib_copy / "index.json").unlink()
    assert TOOL.main(["--check", "--base", str(lib_copy)]) == 1


def test_stale_index_trips_check(lib_copy: Path) -> None:
    index = lib_copy / "index.json"
    index.write_text(index.read_text(encoding="utf-8").replace('"version": 2', '"version": 0'),
                     encoding="utf-8")
    assert TOOL.main(["--check", "--base", str(lib_copy)]) == 1


def test_tampered_csv_trips_seal(lib_copy: Path, capsys: pytest.CaptureFixture) -> None:
    """One edited byte in a sealed CSV must fail loud (Rule #67/#68 + #13)."""
    csv = lib_copy / "midlat_avg_solaravg" / "atmosphere_table.csv"
    lines = csv.read_text(encoding="utf-8").splitlines()
    cells = lines[1].split(",")
    cells[3] = str(float(cells[3]) * 1.001)  # nudge density — silent-looking edit
    lines[1] = ",".join(cells)
    csv.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert TOOL.main(["--check", "--base", str(lib_copy)]) == 1
    out = capsys.readouterr().out
    assert "SEAL" in out or "sha256" in out


def test_missing_provenance_key_trips_schema(lib_copy: Path) -> None:
    prov_path = lib_copy / "isa_standard" / "provenance.yaml"
    prov = yaml.safe_load(prov_path.read_text(encoding="utf-8"))
    prov.pop("sha256")
    prov_path.write_text(yaml.safe_dump(prov), encoding="utf-8")
    assert TOOL.main(["--check", "--base", str(lib_copy)]) == 1
