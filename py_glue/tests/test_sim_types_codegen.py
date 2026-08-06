"""J-R4.1.6 — freshness gate for the WASM Simulator TS codegen.

Locks the contract that ``web/src/lib/wasm/sim-types.ts`` is regenerated
on every change to ``core_cpp/src/wasm/wasm_sim_bindings.cpp`` (the
single source of truth for the Embind value_object + enum_ surface).

Three checks:

  1. ``--check`` exits 0 — the committed TS file is in sync with the
     binding cpp.
  2. The expected exports (SimConfig + SnapshotJs interfaces, ControlMode
     enum, default factories) are present in the generated file.
  3. The generated file's banner names the canonical generator script —
     stops a future "I'll just hand-edit it" PR.

@req SR-PER-005
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GENERATOR = REPO_ROOT / "tools/sim_types_codegen.py"
SIM_TYPES_TS = REPO_ROOT / "web/src/lib/wasm/sim-types.ts"
WASM_BINDINGS = REPO_ROOT / "core_cpp/src/wasm/wasm_sim_bindings.cpp"


def test_generator_script_exists() -> None:
    assert GENERATOR.is_file(), f"missing {GENERATOR.relative_to(REPO_ROOT)}"


def test_sim_types_ts_exists() -> None:
    assert SIM_TYPES_TS.is_file(), (
        f"missing {SIM_TYPES_TS.relative_to(REPO_ROOT)} — run "
        f"`python3 tools/sim_types_codegen.py`"
    )


def test_sim_types_ts_carries_generated_banner() -> None:
    src = SIM_TYPES_TS.read_text(encoding="utf-8")
    assert "AUTO-GENERATED FILE" in src
    assert "tools/sim_types_codegen.py" in src
    # Pin the upstream source path so a refactor that moves the cpp will
    # break this test instead of silently invalidating the codegen.
    assert "core_cpp/src/wasm/wasm_sim_bindings.cpp" in src


@pytest.mark.parametrize(
    "needle",
    [
        "export interface SimConfig {",
        "export interface SnapshotJs {",
        "export enum ControlMode {",
        "export function defaultSimConfig()",
        "export function defaultSnapshotJs()",
    ],
)
def test_sim_types_ts_exports_canonical_surface(needle: str) -> None:
    src = SIM_TYPES_TS.read_text(encoding="utf-8")
    assert needle in src, (
        f"sim-types.ts missing canonical export {needle!r} — "
        f"regenerate via `python3 tools/sim_types_codegen.py`"
    )


def test_sim_types_ts_field_count_matches_binding() -> None:
    """The cpp binding declares N .field() calls per value_object; the TS
    interface must surface the same count + names.

    We only check the count here (the order is enforced by the codegen
    itself) plus a spot-check on the boolean-typed fields, which is the
    most common drift class (binding adds a bool member, TS still says
    number → silent runtime mismatch).
    """
    cpp = WASM_BINDINGS.read_text(encoding="utf-8")
    # Every .field("name", ...) in the cpp must be reflected in the TS
    # interfaces. We strip-count rather than parse so the test stays
    # resilient to formatting changes inside the codegen.
    field_calls = cpp.count('.field("')
    src = SIM_TYPES_TS.read_text(encoding="utf-8")
    # Lines inside the SimConfig + SnapshotJs interfaces that look like
    # ``  name: type``.
    interface_lines = [
        line for line in src.splitlines()
        if line.startswith("  ")
        and ":" in line
        and not line.lstrip().startswith("//")
        and not line.lstrip().startswith("*")
    ]
    # The default*() factories also have the same shape, so we expect
    # roughly 2 * field_calls lines. Use ≥ to keep the assertion robust.
    assert len(interface_lines) >= field_calls, (
        f"sim-types.ts has {len(interface_lines)} field-shaped lines but "
        f"the binding declares {field_calls} .field() calls — regenerate."
    )


def test_codegen_check_mode_passes() -> None:
    """Running the generator with ``--check`` must exit 0.

    Exit 1 ⇒ committed file is stale (someone changed the binding cpp
    without re-running the generator). Exit 2 ⇒ misconfiguration.
    """
    result = subprocess.run(
        [sys.executable, str(GENERATOR), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode == 0, (
        f"sim_types_codegen --check failed (exit {result.returncode}).\n"
        f"stdout: {result.stdout}\n"
        f"stderr: {result.stderr}\n"
        f"Run `python3 tools/sim_types_codegen.py` to regenerate."
    )


def test_codegen_emits_boolean_for_bool_members() -> None:
    """Spot-check the bool members that have historically drifted.

    `logHistory` and `stopOnGroundImpact` are declared `bool` on the C++
    side. If the generator's type inference loses that, the wizard's
    SimConfig type becomes structurally wrong even though `--check`
    passes (the cpp+ts both contain `: number`). This test guards
    against that drift class explicitly.
    """
    src = SIM_TYPES_TS.read_text(encoding="utf-8")
    assert "logHistory: boolean" in src
    assert "stopOnGroundImpact: boolean" in src
    # SnapshotJs `anySaturated` + `motorAnomaly` are also booleans.
    assert "anySaturated: boolean" in src
    assert "motorAnomaly: boolean" in src
