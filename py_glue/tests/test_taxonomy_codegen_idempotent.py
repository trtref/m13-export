"""SR-DSN-TAXONOMY-001 — Codegen idempotency / no-drift guard (DAL B).

Asserts that the three generated artifacts under source control are byte-equal
to what ``tools/taxonomy_codegen.py`` would produce *now* against the canonical
``shared/schemas/vehicle_taxonomy.yaml``. If this fails, either:

  * someone hand-edited a generated file (forbidden — see SR-DSN-TAXONOMY-001), or
  * someone edited ``vehicle_taxonomy.yaml`` and forgot to regenerate.

The fix in either case is::

    python3 tools/taxonomy_codegen.py

Re-running this test should then PASS.

@req SR-DSN-TAXONOMY-001
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"


@pytest.fixture(scope="module")
def codegen_module():
    """Import ``tools/taxonomy_codegen.py`` exactly once for the suite."""
    sys.path.insert(0, str(TOOLS_DIR))
    try:
        return importlib.import_module("taxonomy_codegen")
    finally:
        sys.path.remove(str(TOOLS_DIR))


def _read(path: Path) -> str:
    assert path.exists(), f"generated artifact missing on disk: {path}"
    return path.read_text(encoding="utf-8")


def test_typescript_artifact_matches_generator(codegen_module) -> None:
    data = codegen_module.load_taxonomy()
    generated = codegen_module.emit_typescript(data)
    on_disk = _read(codegen_module.OUT_TS)
    assert generated == on_disk, (
        "vehicle_taxonomy.generated.ts is out of sync with vehicle_taxonomy.yaml. "
        "Run: python3 tools/taxonomy_codegen.py"
    )


def test_python_artifact_matches_generator(codegen_module) -> None:
    data = codegen_module.load_taxonomy()
    generated = codegen_module.emit_python(data)
    on_disk = _read(codegen_module.OUT_PY)
    assert generated == on_disk, (
        "vehicle_taxonomy_generated.py is out of sync with vehicle_taxonomy.yaml. "
        "Run: python3 tools/taxonomy_codegen.py"
    )


def test_json_schema_artifact_matches_generator(codegen_module) -> None:
    data = codegen_module.load_taxonomy()
    generated = codegen_module.emit_json_schema(data)
    on_disk = _read(codegen_module.OUT_JSON)
    assert generated == on_disk, (
        "vehicle_family_enum.generated.json is out of sync with vehicle_taxonomy.yaml. "
        "Run: python3 tools/taxonomy_codegen.py"
    )


def test_running_codegen_twice_produces_identical_output(codegen_module) -> None:
    """A two-pass run must produce the same bytes (deterministic output)."""
    data = codegen_module.load_taxonomy()
    pass_one = (
        codegen_module.emit_typescript(data),
        codegen_module.emit_python(data),
        codegen_module.emit_json_schema(data),
    )
    pass_two = (
        codegen_module.emit_typescript(data),
        codegen_module.emit_python(data),
        codegen_module.emit_json_schema(data),
    )
    assert pass_one == pass_two


def test_check_mode_succeeds_when_in_sync(codegen_module) -> None:
    """`--check` must exit 0 when the on-disk artifacts match the source."""
    rc = codegen_module.main(["--check"])
    assert rc == 0
