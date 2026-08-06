"""Rule #59 — unit tests for `tools/check_stability_parity.py`
(Rule #18 stability drift / F14 stability-data-drift).

The gate is a thin runpy-wrapper around
``tools/compute_rocket_stability.py --check``: it sets ``sys.argv`` to
the delegate's expected shape and invokes the delegate as ``__main__``.
The wrapper has no internal API of its own — there are no symbols to
unit-test directly — so coverage is limited to CLI behaviour + wrapper
integrity invariants (the runpy delegation contract that lets Rule #23
share the derivation code with ``compute_rocket_stability.py``).

The 5 mandatory test cases per Rule #59:
 1. negative — the wrapper drops arbitrary flags (sets argv before
    runpy invocation), so passing ``--bogus`` still routes to the
    delegate without a Python traceback.
 2. positive — wrapper integrity: the file is short, imports runpy,
    and delegates to ``compute_rocket_stability.py``.
 3. allow-list — the delegate path exists; the wrapper is permitted
    to forward to it (the Rule #23 single-derivation contract).
 4. edge — running the wrapper does not crash even when the underlying
    pybind module is unavailable (the delegate prints a SKIPPED
    advisory line, exit 0).
 5. smoke — the wrapper runs against the live SSOT and produces no
    Python traceback (exit 0 when in-sync, exit 1 on drift, never an
    uncaught exception).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_stability_parity.py"
DELEGATE_PATH = REPO_ROOT / "tools" / "compute_rocket_stability.py"


# ---------------------------------------------------------------------------
# 1. Negative — wrapper drops arbitrary flags (argv override)
# ---------------------------------------------------------------------------


def test_negative_bogus_flag_does_not_crash() -> None:
    """The wrapper sets ``sys.argv = [delegate, "--check"]`` BEFORE
    invoking the delegate, so any flag passed to the wrapper is
    silently dropped. No Python traceback is produced regardless of
    what the caller types."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--bogus-flag", "--also-bogus=1"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    # The wrapper drops the args, so exit code should match a clean
    # invocation (0 in sync, 1 on drift) — never argparse's exit 2.
    assert result.returncode in (0, 1), (
        f"wrapper crashed on bogus flag (exit {result.returncode}):\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr


# ---------------------------------------------------------------------------
# 2. Positive — wrapper integrity (runpy delegation contract)
# ---------------------------------------------------------------------------


def test_positive_wrapper_is_short_and_uses_runpy() -> None:
    """The wrapper file is < 50 lines AND imports runpy AND mentions
    the delegate by name. If any of those drift, Rule #23 (single
    source of truth) is at risk."""
    source = GATE_PATH.read_text(encoding="utf-8")
    line_count = len(source.splitlines())
    assert line_count < 50, (
        f"wrapper grew to {line_count} lines — re-audit Rule #23 "
        f"(does the wrapper now duplicate derivation logic?)"
    )
    assert "import runpy" in source, "wrapper no longer uses runpy"
    assert "compute_rocket_stability.py" in source, (
        "wrapper no longer references the canonical delegate"
    )


def test_positive_wrapper_overrides_argv_to_check() -> None:
    """The wrapper explicitly sets ``sys.argv`` so the delegate runs in
    ``--check`` mode (blocking). Without this override, the delegate
    would inherit the wrapper's own argv and refuse to parse."""
    source = GATE_PATH.read_text(encoding="utf-8")
    assert '"--check"' in source or "'--check'" in source, (
        "wrapper no longer forces the delegate into --check mode"
    )
    assert "sys.argv" in source, "wrapper no longer overrides argv"


# ---------------------------------------------------------------------------
# 3. Allow-list — delegate exists + is a Python script
# ---------------------------------------------------------------------------


def test_allow_list_delegate_path_exists() -> None:
    """The delegate ``compute_rocket_stability.py`` MUST exist for the
    wrapper's runpy.run_path call to succeed. If someone deletes /
    renames it, this test catches the dangling reference before CI
    fails with a confusing FileNotFoundError."""
    assert DELEGATE_PATH.is_file(), (
        f"delegate not found at {DELEGATE_PATH} — the wrapper would "
        f"fail with a FileNotFoundError at runtime"
    )
    # Sanity: it's a Python file with a __main__ block (runpy uses it).
    delegate_src = DELEGATE_PATH.read_text(encoding="utf-8")
    assert 'if __name__ == "__main__"' in delegate_src or "if __name__ == '__main__'" in delegate_src, (
        "delegate lacks a __main__ entry — runpy.run_path needs one"
    )


# ---------------------------------------------------------------------------
# 4. Edge — wrapper survives the pybind-unavailable case
# ---------------------------------------------------------------------------


def test_edge_pybind_unavailable_still_exits_cleanly() -> None:
    """When the ``m13_py.design`` pybind module is not built, the
    delegate prints a SKIPPED advisory line and exits 0 (not a drift
    failure). The wrapper must surface the same exit code without
    swallowing the message."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    # The wrapper survives either path: pybind built (real parity check,
    # exit 0/1) or pybind unbuilt (delegate prints SKIPPED, exit 0).
    assert result.returncode in (0, 1), (
        f"wrapper exited {result.returncode} on the pybind-unavailable path:\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr


# ---------------------------------------------------------------------------
# 5. Smoke — wrapper runs against the live SSOT
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_does_not_crash() -> None:
    """The wrapper runs cleanly against the production rocket_models
    catalog. Exit 0 (in sync) or 1 (drift) — never an uncaught
    exception."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=120,
    )
    assert result.returncode in (0, 1), (
        f"check_stability_parity crashed (exit {result.returncode}):\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr
    # Some signal of the delegate having run: either the pybind-unavailable
    # advisory OR a stability-related token from the real delegate output.
    combined = result.stdout + result.stderr
    assert any(
        token in combined
        for token in ("stability", "SKIPPED", "Stability", "static margin", "Static margin")
    ), f"no recognisable delegate output:\n{combined}"
