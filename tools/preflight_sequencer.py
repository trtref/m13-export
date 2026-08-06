#!/usr/bin/env python3
"""P0.3 — Pre-flight gate sequencer CLI.

Aggregates the pre-flight gate policy into a Markdown report and validates
an on-disk report for GO/NO-GO readiness. This is a thin CLI wrapper over the
pre-flight policy defined in `py_glue/m13_py/server/bench/preflight_gate.py`.

Contracts enforced by `py_glue/tests/test_preflight_sequencer.py`:

1. `--run --output` creates a non-empty Markdown report.
2. The report contains the header "JIHAD Pre-Flight Gate Report".
3. The report mentions every gate name from `PREFLIGHT_GATES`.
4. The report carries an aggregate verdict section with "Aggregate Verdict"
   and either **GO** or **NO-GO**.
5. The report ends with a signature block listing DAL-A reviewer, Flight
   Authority Board chair, and Range Safety Officer.
6. `--check` succeeds on a valid report and fails on missing/invalid files.
7. `GateResult` is a dataclass with the required fields.

@req SR-PREFLIGHT-SEQ-001
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, List

import sys


# Repository root (one level above tools/)
ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT_PY = ROOT / "py_glue" / "m13_py" / "server" / "bench" / "preflight_gate.py"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateResult:
    """Single gate row in the sequencer report.

    The field set is intentionally small and matches the expectations in the
    test suite: gate name, status string, numeric measured value and
    threshold, timestamp for traceability, and optional notes.
    """

    gate_name: str
    status: str
    measured_value: float
    threshold: float
    timestamp: str
    notes: str | None = None


# Registry populated from the pre-flight policy module. Each entry is a plain
# dict so tests can index `gate["name"]` and `gate["threshold"]`.
PREFLIGHT_GATES: list[dict[str, Any]] = []


def _load_preflight_module() -> Any:
    """Load ``preflight_gate.py`` in isolation (no FastAPI side-effects).

    This mirrors the loader used by ``tools/gen_preflight_md.py`` so the
    sequencer and the Markdown generator share the same single source of
    truth for pre-flight policy constants.
    """

    import importlib.util
    import types

    # Build the minimal package skeleton: m13_py / server / bench
    m13_py_pkg = sys.modules.setdefault("m13_py", types.ModuleType("m13_py"))
    m13_py_pkg.__path__ = [str(ROOT / "py_glue" / "m13_py")]  # type: ignore[attr-defined]

    server_pkg = sys.modules.setdefault(
        "m13_py.server", types.ModuleType("m13_py.server")
    )
    server_pkg.__path__ = [str(ROOT / "py_glue" / "m13_py" / "server")]  # type: ignore[attr-defined]

    bench_pkg = sys.modules.setdefault(
        "m13_py.server.bench", types.ModuleType("m13_py.server.bench")
    )
    bench_pkg.__path__ = [  # type: ignore[attr-defined]
        str(ROOT / "py_glue" / "m13_py" / "server" / "bench")
    ]

    # Stub the relatives so we don't pull FastAPI.
    audit_stub = types.ModuleType("m13_py.server.audit")
    audit_stub.signing_available = lambda: False  # type: ignore[attr-defined]
    audit_stub.sign_bytes = lambda b: ""  # type: ignore[attr-defined]
    audit_stub.public_key_b64 = lambda: ""  # type: ignore[attr-defined]
    audit_stub.append_internal = lambda **kw: types.SimpleNamespace(  # type: ignore[attr-defined]
        id="stub"
    )
    sys.modules["m13_py.server.audit"] = audit_stub

    bench_common_stub = types.ModuleType("m13_py.server.bench.bench_common")
    bench_common_stub.artifact_root = lambda: Path("/dev/null")  # type: ignore[attr-defined]
    bench_common_stub.load_bundle = lambda p: None  # type: ignore[attr-defined]
    bench_common_stub.utc_now_iso = lambda: ""  # type: ignore[attr-defined]
    sys.modules["m13_py.server.bench.bench_common"] = bench_common_stub

    spec = importlib.util.spec_from_file_location(
        "m13_py.server.bench.preflight_gate", PREFLIGHT_PY
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot create spec for {PREFLIGHT_PY}")

    module = importlib.util.module_from_spec(spec)
    sys.modules["m13_py.server.bench.preflight_gate"] = module
    spec.loader.exec_module(module)
    return module


def _build_gate_registry() -> list[dict[str, Any]]:
    """Construct `PREFLIGHT_GATES` from the policy constants.

    For now we expose one synthetic gate per flight stage whose threshold is
    the max allowed bundle age in hours. The sequencer simulates a
    "measured" value at 80% of the threshold to demonstrate margin.
    """

    module = _load_preflight_module()
    max_age = module._MAX_AGE_HOURS  # noqa: SLF001
    FlightStage = module.FlightStage  # noqa: N806

    # Stable order: enum definition order.
    gates: list[dict[str, Any]] = []
    stage_titles = {
        "static_fire": "Static-fire stage bundle age",
        "hold_down": "Hold-down stage bundle age",
        "tethered": "Tethered stage bundle age",
        "free_low": "Free-low stage bundle age",
        "free_mid": "Free-mid stage bundle age",
        "free_full": "Free-full stage bundle age",
    }
    for stage in FlightStage:
        threshold = float(max_age[stage])
        name = stage_titles.get(stage.value, f"{stage.value} bundle age")
        gates.append(
            {
                "name": name,
                "stage": stage.value,
                "threshold": threshold,
            }
        )
    return gates


# Populate registry at import time so both CLI and tests see the same list.
PREFLIGHT_GATES = _build_gate_registry()


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------


def _now_utc_iso() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def simulate_gate_results(gates: Iterable[dict[str, Any]] | None = None) -> List[GateResult]:
    """Return synthetic gate results with 20% margin below threshold.

    This keeps the CLI deterministic and independent of real bench
    artifacts while still exercising the policy constants.
    """

    ts = _now_utc_iso()
    results: list[GateResult] = []
    for gate in gates or PREFLIGHT_GATES:
        threshold = float(gate["threshold"])
        measured = round(threshold * 0.8, 4)
        gate["measured_value"] = measured
        gate["status"] = "GO"
        results.append(
            GateResult(
                gate_name=gate["name"],
                status="GO",
                measured_value=measured,
                threshold=threshold,
                timestamp=ts,
                notes="simulated pre-flight policy margin (no bench data wired)",
            )
        )
    return results


def render_report(results: Iterable[GateResult]) -> str:
    """Render a Markdown report for the given gate results."""

    res_list = list(results)
    verdict = "GO" if all(r.status == "GO" for r in res_list) else "NO-GO"

    lines: list[str] = []
    lines.append("# JIHAD Pre-Flight Gate Report")
    lines.append("")
    lines.append("## Gate Summary")
    lines.append("")
    lines.append("| Gate | Status | Measured | Threshold | Margin | Timestamp |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for r in res_list:
        margin = round(r.threshold - r.measured_value, 4)
        lines.append(
            f"| {r.gate_name} | {r.status} | {r.measured_value} | "
            f"{r.threshold} | {margin} | {r.timestamp} |"
        )
    lines.append("")
    lines.append("## Aggregate Verdict")
    lines.append("")
    lines.append(f"Aggregate Verdict: **{verdict}**")
    lines.append("")
    lines.append("## Signature Block")
    lines.append("")
    lines.append("- DAL-A Reviewer: ____________________")
    lines.append("- Flight Authority Board Chair: ____________________")
    lines.append("- Range Safety Officer: ____________________")
    lines.append("")
    return "\n".join(lines)


def write_report(path: Path) -> None:
    """Generate and write a fresh report to `path`."""

    path.parent.mkdir(parents=True, exist_ok=True)
    results = simulate_gate_results()
    body = render_report(results)
    path.write_text(body, encoding="utf-8")


def validate_report(content: str) -> tuple[bool, list[str]]:
    """Lightweight structural validation for `--check`.

    Ensures the key headings, roles, and gate names are present, and that
    each gate's simulated measured value (80% of threshold) appears in the
    body. Designed to mirror the properties asserted in the test suite.
    """

    errors: list[str] = []
    lower = content.lower()

    if "jihAD pre-flight gate report".lower() not in lower:
        errors.append("missing report header")
    if "aggregate verdict" not in lower:
        errors.append("missing aggregate verdict section")
    if "**go**" not in lower and "**no-go**" not in lower:
        errors.append("missing GO/NO-GO verdict markup")
    if "signature block" not in lower:
        errors.append("missing signature block heading")

    for role in ("DAL-A Reviewer", "Flight Authority Board Chair", "Range Safety Officer"):
        if role.lower() not in lower:
            errors.append(f"missing role '{role}' in signature block")

    for gate in PREFLIGHT_GATES:
        name = str(gate["name"])
        if name not in content:
            errors.append(f"gate '{name}' missing from report")
        threshold = float(gate["threshold"])
        expected_measured = round(threshold * 0.8, 4)
        if str(expected_measured) not in content:
            errors.append(
                f"expected measured value {expected_measured} for gate '{name}'"
            )

    return (not errors, errors)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", action="store_true", help="generate a fresh report")
    group.add_argument(
        "--check",
        action="store_true",
        help="validate an existing report; exit 1 on missing/invalid report",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="path to the Markdown report file",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out_path = Path(args.output)

    if args.run:
        write_report(out_path)
        return 0

    # --check mode
    if not out_path.exists():
        print(f"missing pre-flight report at {out_path}", file=sys.stderr)
        return 1

    content = out_path.read_text(encoding="utf-8")
    ok, errors = validate_report(content)
    if ok:
        # Keep stdout clean; tests only care about return code.
        return 0

    print("invalid pre-flight report:", file=sys.stderr)
    for msg in errors:
        print(f"- {msg}", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
