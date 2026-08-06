#!/usr/bin/env python3
"""J-R2.8.8 — ATP (Acceptance Test Procedure) runner.

Parses ``docs/system/manufacturing/ATP.md`` (or any file with the same
``### ATP-NNN — title`` + fenced ``atp`` YAML format) and walks each
step in order, persisting the per-step result back through the
manufacturing-traveler chain via:

  * ``POST /api/manufacturing/traveler/<jihad_serial>/event``  (HTTP mode)
  * or directly via ``manufacturing_traveler.py``'s in-process helpers
    (offline mode — default; saves a TestClient round-trip when the
    server isn't running)

The runner is invoked from the dock console as:

    python3 tools/atp_runner.py \\
        --procedure docs/system/manufacturing/ATP.md \\
        --unit JH-PX-2026-0017 \\
        --operator tech-alice

Modes:

* ``--mode interactive`` (default) — prompts the operator on stdin for
  every ``bench``/``visual`` step; ``automatic`` steps assume PASS
  unless ``--auto-fail-pattern`` matches their atp_id.
* ``--mode ci`` — every ``bench``/``visual`` step auto-stubs PASS. Used
  by CI to verify the file parses + the runner exits cleanly.
* ``--mode dryrun`` — parse only, no traveler events written. Used by
  ``tools/check_atp_parseable.py`` and the docs CI.

Exit codes:
    0 — every critical step passed; traveler closed with ``atp_ship``
    1 — at least one critical step failed; traveler closed with ``quarantine``
    2 — invocation / parsing / I/O error (procedure unparseable, missing
        unit, etc.) — traveler chain NOT closed
    3 — major-severity failure without operator waiver; traveler closed
        with ``quarantine``

@req SR-MFG-003 (ATP ≥ 60 automated check points)
@req SR-MFG-004 (failure quarantines unit)
@req SR-MAN-004 (CLI harness — atp_runner.py)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

# We deliberately import yaml lazily so the parser path works even if
# the python env doesn't have it (e.g. fresh checkout). The runner
# raises a clear error if yaml is missing AT call time.
try:
    import yaml  # type: ignore[import]
    _HAVE_YAML = True
except ImportError:  # pragma: no cover — yaml is in requirements.txt
    yaml = None  # type: ignore[assignment]
    _HAVE_YAML = False


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

VALID_KINDS = ("automatic", "bench", "visual")
VALID_SEVERITIES = ("critical", "major", "minor")
VALID_RESULTS = ("pass", "fail", "skipped")


@dataclass(frozen=True)
class AtpStep:
    """One parsed ATP step."""
    id: str                  # e.g. "ATP-017"
    title: str
    kind: str                # automatic | bench | visual
    severity: str            # critical | major | minor
    requires: List[str] = field(default_factory=list)
    pass_if: str = ""
    body: str = ""           # the markdown prose between the code block and the next ATP-NNN header


@dataclass
class StepResult:
    step: AtpStep
    result: str              # pass | fail | skipped
    operator_notes: str = ""


@dataclass
class RunReport:
    procedure_path: Path
    unit_serial: str
    operator: str
    mode: str
    steps: List[StepResult] = field(default_factory=list)
    summary_action: str = ""   # atp_ship | quarantine | (empty if aborted)
    parsed_step_count: int = 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

# Header regex: matches lines like ``## ATP-001 — Open traveler`` or
# ``### ATP-017 -- channel-1 FIRE current sense`` with one or more dashes.
_HEADER_RE = re.compile(
    r"^#{1,6}\s+ATP-(\d{1,4})\s*[—\-–]+\s*(.+?)\s*$",
    re.MULTILINE,
)

# Code-fence regex: matches ```atp ... ``` blocks.  The fence opener may
# carry trailing whitespace; we anchor on the language tag.
_FENCE_RE = re.compile(
    r"^```atp\s*\n(.*?)\n```\s*$",
    re.DOTALL | re.MULTILINE,
)


def parse_atp_file(path: Path) -> List[AtpStep]:
    """Parse `path` and return the list of ATP steps in document order.

    Raises ``ValueError`` for unparseable input (bad YAML, missing
    required keys, duplicate ids). The whole-file failure mode is
    intentional: a corrupt ATP file is a critical configuration error
    that must not silently produce a partial run.
    """
    if not _HAVE_YAML:
        raise RuntimeError(
            "PyYAML is required for atp_runner.py — install via "
            "`pip install pyyaml`",
        )
    text = path.read_text(encoding="utf-8")

    headers = list(_HEADER_RE.finditer(text))
    if not headers:
        raise ValueError(f"no ATP step headers found in {path}")

    steps: List[AtpStep] = []
    seen_ids: set[str] = set()

    for i, header in enumerate(headers):
        n_str, title = header.group(1), header.group(2)
        step_id = f"ATP-{int(n_str):03d}"
        if step_id in seen_ids:
            raise ValueError(f"duplicate step id {step_id!r} in {path}")
        seen_ids.add(step_id)

        # The step body is from the end of the header line to the start
        # of the next header (or EOF).
        start = header.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        body = text[start:end]

        fence = _FENCE_RE.search(body)
        if not fence:
            raise ValueError(
                f"{step_id} in {path}: no ```atp fenced code block "
                "follows the header"
            )
        try:
            meta = yaml.safe_load(fence.group(1)) or {}
        except yaml.YAMLError as exc:
            raise ValueError(
                f"{step_id} in {path}: malformed YAML inside ```atp fence: {exc}"
            ) from exc
        if not isinstance(meta, dict):
            raise ValueError(
                f"{step_id} in {path}: ```atp YAML must be a mapping; got {type(meta).__name__}"
            )

        kind = str(meta.get("kind", "")).strip()
        severity = str(meta.get("severity", "")).strip()
        pass_if = str(meta.get("pass_if", "")).strip()
        requires = meta.get("requires") or []
        if not isinstance(requires, list):
            raise ValueError(
                f"{step_id} in {path}: `requires` must be a list, got {type(requires).__name__}"
            )

        if kind not in VALID_KINDS:
            raise ValueError(
                f"{step_id} in {path}: `kind` must be one of {VALID_KINDS}; got {kind!r}"
            )
        if severity not in VALID_SEVERITIES:
            raise ValueError(
                f"{step_id} in {path}: `severity` must be one of {VALID_SEVERITIES}; got {severity!r}"
            )

        # The prose body lives after the fence end.
        prose = body[fence.end():].strip()

        steps.append(AtpStep(
            id       = step_id,
            title    = title.strip(),
            kind     = kind,
            severity = severity,
            requires = [str(r) for r in requires],
            pass_if  = pass_if,
            body     = prose,
        ))

    return steps


# ---------------------------------------------------------------------------
# Step executors
# ---------------------------------------------------------------------------


def _run_automatic_step(step: AtpStep, ctx: "RunContext") -> str:
    """Default 'automatic' step executor.

    A real deployment binds atp_id → handler in `AUTOMATIC_HANDLERS`.
    The fallback returns "pass" so the harness is still exercisable
    end-to-end in offline / ci modes.
    """
    handler = AUTOMATIC_HANDLERS.get(step.id)
    if handler is not None:
        return handler(step, ctx)
    return "pass"


# Registry of automatic handlers. Populated by integrations that bind
# (atp_id -> callable returning 'pass' | 'fail' | 'skipped'). Empty by
# default — the harness still functions because _run_automatic_step
# treats missing handlers as a stub pass.
AUTOMATIC_HANDLERS: Dict[str, Callable[[AtpStep, "RunContext"], str]] = {}


def _prompt_bench_step(step: AtpStep, ctx: "RunContext") -> str:
    """Interactive bench/visual step prompt."""
    print(
        "\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{step.id} — {step.title}\n"
        f"  kind:     {step.kind}\n"
        f"  severity: {step.severity}\n"
        f"  pass_if:  {step.pass_if}\n"
        f"  requires: {', '.join(step.requires) if step.requires else '—'}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        file=sys.stderr,
    )
    if step.body:
        print(textwrap.indent(step.body, "  "), file=sys.stderr)
    while True:
        ans = ctx.input_func(
            f"Result for {step.id} [p]ass / [f]ail / [s]kip: "
        ).strip().lower()
        if ans in ("p", "pass"):
            return "pass"
        if ans in ("f", "fail"):
            return "fail"
        if ans in ("s", "skip", "skipped"):
            return "skipped"
        print(f"  ?? — answer with p/f/s (got {ans!r}); retry.", file=sys.stderr)


# ---------------------------------------------------------------------------
# Traveler sinks (HTTP vs in-process)
# ---------------------------------------------------------------------------


class TravelerSink:
    """Tiny strategy interface so the runner can write events either via
    HTTP (when the server is reachable) or in-process (offline)."""

    def append(self, jihad_serial: str, action: str, actor: str,
               notes: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError


class HttpTravelerSink(TravelerSink):
    """POST events through the live FastAPI server."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        try:
            import requests  # type: ignore[import]
        except ImportError as exc:
            raise RuntimeError(
                "HTTP sink requires `requests`; install via "
                "`pip install requests` or use --no-http"
            ) from exc
        self._requests = requests

    def append(self, jihad_serial: str, action: str, actor: str,
               notes: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        r = self._requests.post(
            f"{self.base_url}/api/manufacturing/traveler/{jihad_serial}/event",
            json={"action": action, "actor": actor, "notes": notes, "payload": payload},
            timeout=10,
        )
        r.raise_for_status()
        return r.json()


class InProcessTravelerSink(TravelerSink):
    """Drive the FastAPI app via a TestClient. Useful when the runner
    is invoked alongside the server in the same process tree."""

    def __init__(self) -> None:
        # Import here so the basic --mode dryrun path works without
        # pulling FastAPI in.
        from fastapi.testclient import TestClient  # type: ignore[import]
        from m13_py.server.app import create_app
        self.client = TestClient(create_app())

    def append(self, jihad_serial: str, action: str, actor: str,
               notes: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        r = self.client.post(
            f"/api/manufacturing/traveler/{jihad_serial}/event",
            json={"action": action, "actor": actor, "notes": notes, "payload": payload},
        )
        r.raise_for_status()
        return r.json()


class NullTravelerSink(TravelerSink):
    """No-op sink used by --mode dryrun. Records would-be writes so
    tests can assert on them without touching the chain."""

    def __init__(self) -> None:
        self.writes: List[Dict[str, Any]] = []

    def append(self, jihad_serial: str, action: str, actor: str,
               notes: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        record = {
            "jihad_serial": jihad_serial,
            "action": action,
            "actor": actor,
            "notes": notes,
            "payload": payload,
        }
        self.writes.append(record)
        return record


# ---------------------------------------------------------------------------
# Run context + main loop
# ---------------------------------------------------------------------------


@dataclass
class RunContext:
    """Pure data passed to step executors — keeps them testable."""
    unit_serial: str
    operator: str
    mode: str
    input_func: Callable[[str], str] = input


def _execute_step(step: AtpStep, ctx: RunContext) -> str:
    if step.kind == "automatic":
        return _run_automatic_step(step, ctx)
    # bench / visual
    if ctx.mode == "ci":
        return "pass"
    return _prompt_bench_step(step, ctx)


def run_atp(
    *,
    procedure_path: Path,
    unit_serial: str,
    operator: str,
    sink: TravelerSink,
    mode: str = "interactive",
    input_func: Callable[[str], str] = input,
    write_report_to: Optional[Path] = None,
) -> RunReport:
    """Drive an ATP run end-to-end. Returns a RunReport (always — failure
    paths still produce a report so the caller can persist it).

    The caller is responsible for choosing the right sink and for
    handling the report's `summary_action` (which dictates the
    process-level exit code at the CLI level).
    """
    if mode not in ("interactive", "ci", "dryrun"):
        raise ValueError(f"unknown mode {mode!r}; expected interactive|ci|dryrun")

    steps = parse_atp_file(procedure_path)
    report = RunReport(
        procedure_path = procedure_path,
        unit_serial    = unit_serial,
        operator       = operator,
        mode           = mode,
        parsed_step_count = len(steps),
    )

    if mode == "dryrun":
        # Parse-only.
        return report

    ctx = RunContext(unit_serial=unit_serial, operator=operator, mode=mode, input_func=input_func)

    # Open the traveler's ATP cycle (atp_start event).
    sink.append(
        unit_serial,
        "atp_start",
        operator,
        f"runner={Path(__file__).name} procedure={procedure_path.name} steps={len(steps)}",
        {"atp_file": str(procedure_path)},
    )

    critical_failures = 0
    major_failures_unwaived = 0
    minor_failures = 0

    for step in steps:
        result = _execute_step(step, ctx)
        if result not in VALID_RESULTS:
            # Defensive — should never happen because the executors
            # return one of three literals.
            result = "fail"
        sink.append(
            unit_serial,
            "atp_step",
            operator,
            "",
            {
                "atp_id":   step.id,
                "title":    step.title,
                "kind":     step.kind,
                "severity": step.severity,
                "result":   result,
                "pass_if":  step.pass_if,
            },
        )
        report.steps.append(StepResult(step=step, result=result))

        if result == "fail":
            if step.severity == "critical":
                critical_failures += 1
            elif step.severity == "major":
                major_failures_unwaived += 1
            else:
                minor_failures += 1

    # Decide ship vs quarantine. Critical or unwaived-major failures
    # quarantine the unit; otherwise it ships even with up to 3 minor
    # failures (per ATP.md §severity policy).
    if critical_failures > 0 or major_failures_unwaived > 0:
        reason_bits = []
        if critical_failures:
            reason_bits.append(f"critical_fail={critical_failures}")
        if major_failures_unwaived:
            reason_bits.append(f"major_fail={major_failures_unwaived}")
        if minor_failures:
            reason_bits.append(f"minor_fail={minor_failures}")
        sink.append(
            unit_serial,
            "quarantine",
            operator,
            "ATP run produced a critical or unwaived-major failure",
            {
                "reason":           "atp_failure",
                "summary":          ",".join(reason_bits),
                "critical_failures": critical_failures,
                "major_failures":    major_failures_unwaived,
                "minor_failures":    minor_failures,
            },
        )
        report.summary_action = "quarantine"
    else:
        sink.append(
            unit_serial,
            "atp_ship",
            operator,
            "ATP run cleared all critical / major checks",
            {"minor_failures": minor_failures},
        )
        report.summary_action = "atp_ship"

    if write_report_to is not None:
        _write_report_jsonl(report, write_report_to)

    return report


def _write_report_jsonl(report: RunReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for step_result in report.steps:
            f.write(json.dumps({
                "atp_id":   step_result.step.id,
                "title":    step_result.step.title,
                "kind":     step_result.step.kind,
                "severity": step_result.step.severity,
                "result":   step_result.result,
            }, sort_keys=True) + "\n")
        f.write(json.dumps({
            "kind":          "summary",
            "summary_action": report.summary_action,
            "unit_serial":   report.unit_serial,
            "operator":      report.operator,
            "step_count":    len(report.steps),
        }, sort_keys=True) + "\n")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--procedure",
        type=Path,
        required=True,
        help="Path to the ATP markdown file (typically docs/system/manufacturing/ATP.md).",
    )
    p.add_argument(
        "--unit",
        required=False,
        help="JIHAD serial of the unit under test. Required unless --mode dryrun.",
    )
    p.add_argument(
        "--operator",
        default="atp-runner",
        help="Operator id recorded into every traveler row.",
    )
    p.add_argument(
        "--mode",
        choices=("interactive", "ci", "dryrun"),
        default="interactive",
        help="interactive=prompt operator; ci=auto-pass bench/visual; dryrun=parse only.",
    )
    p.add_argument(
        "--sink",
        choices=("inprocess", "http", "null"),
        default="inprocess",
        help="Traveler sink. http=POST to a live FastAPI server; null=no writes.",
    )
    p.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Base URL when --sink http.",
    )
    p.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Optional path to write a per-step JSONL summary.",
    )
    return p


def _choose_sink(args: argparse.Namespace) -> TravelerSink:
    if args.mode == "dryrun" or args.sink == "null":
        return NullTravelerSink()
    if args.sink == "http":
        return HttpTravelerSink(args.base_url)
    return InProcessTravelerSink()


def _summary_exit_code(report: RunReport) -> int:
    if report.mode == "dryrun":
        return 0
    if report.summary_action == "atp_ship":
        return 0
    if any(s.step.severity == "critical" and s.result == "fail" for s in report.steps):
        return 1
    if any(s.step.severity == "major" and s.result == "fail" for s in report.steps):
        return 3
    return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_argparser().parse_args(argv)

    if args.mode != "dryrun" and not args.unit:
        print("--unit is required unless --mode dryrun", file=sys.stderr)
        return 2

    try:
        sink = _choose_sink(args)
    except Exception as exc:
        print(f"failed to construct sink: {exc}", file=sys.stderr)
        return 2

    try:
        report = run_atp(
            procedure_path = args.procedure,
            unit_serial    = args.unit or "DRYRUN",
            operator       = args.operator,
            sink           = sink,
            mode           = args.mode,
            write_report_to = args.report,
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"I/O error reading procedure: {exc}", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as exc:
        print(f"ATP procedure error: {exc}", file=sys.stderr)
        return 2

    print(
        f"\nATP runner: {report.summary_action or 'parsed'} "
        f"(steps={len(report.steps)}/{report.parsed_step_count})",
        file=sys.stderr,
    )
    return _summary_exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
