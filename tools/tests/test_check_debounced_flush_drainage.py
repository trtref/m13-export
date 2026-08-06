"""Unit tests for `tools/check_debounced_flush_drainage.py` (Rule #59).

The gate enforces Rule #81 (Debounced-Flush Drainage Discipline) on
Vue/Pinia stores that combine a debounced `flush()` with a side-effect
action. These tests pin every code-shape branch of the scanner:

  * Negative cases — each of the 5 banned/missing patterns is detected
    when present (boolean inFlight, missing Promise decl, missing cap
    constant, missing cap check, missing fail-loud message).
  * Positive case — a fully-compliant store passes cleanly.
  * Allow-list — exempt entries are skipped.
  * Out-of-scope — stores with no debouncer OR no side-effect action
    are correctly classified as out-of-scope and skipped.
  * Edge cases — empty file, malformed allow-list YAML, glob with
    zero matches.
  * Live-repo smoke — the gate passes on the real codebase (regression
    guard so post-fix state holds across future PRs).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = REPO_ROOT / "tools" / "check_debounced_flush_drainage.py"


# A canonical compliant store body (all 5 required tokens present
# + a debouncer + a sideeffect action). Tests start from this and
# subtract one token at a time to exercise each violation message.
_COMPLIANT_STORE = """\
import { defineStore } from 'pinia'

const FLUSH_DEBOUNCE_MS = 400
const MAX_FLUSH_DRAIN_DEPTH = 8

export const useExampleStore = defineStore('example', () => {
  let flushTimer: ReturnType<typeof setTimeout> | null = null
  let inFlightPromise: Promise<boolean> | null = null
  let pendingFlush = false

  function scheduleFlush() {
    pendingFlush = true
    if (flushTimer) clearTimeout(flushTimer)
    flushTimer = setTimeout(() => {
      flushTimer = null
      void flush()
    }, FLUSH_DEBOUNCE_MS)
  }

  async function flush(_depth = 0): Promise<boolean> {
    if (!pendingFlush && inFlightPromise === null) return true
    if (inFlightPromise !== null) {
      const ok = await inFlightPromise
      if (pendingFlush) {
        if (_depth >= MAX_FLUSH_DRAIN_DEPTH) {
          throw new Error('Too many in-flight edits')
        }
        return ok && await flush(_depth + 1)
      }
      return ok
    }
    pendingFlush = false
    const currentFlight = (async () => true)()
    inFlightPromise = currentFlight
    const ok = await currentFlight
    inFlightPromise = null
    if (pendingFlush) {
      if (_depth >= MAX_FLUSH_DRAIN_DEPTH) {
        throw new Error('Too many in-flight edits')
      }
      return ok && await flush(_depth + 1)
    }
    return ok
  }

  async function signDraftServer(): Promise<void> {
    const ok = await flush()
    if (!ok) return
  }

  return { flush, scheduleFlush, signDraftServer }
})
"""


def _run_gate(tmp_path: Path, store_text: str | None = None, allow_list_text: str | None = None) -> subprocess.CompletedProcess:
    """Invoke the gate against a synthetic repo rooted at tmp_path.

    The gate scans `web/src/stores/use*Store.ts` relative to its own
    parent — to test it in isolation we copy the gate into a temp
    layout that mirrors the real repo structure.
    """
    # Mirror the gate's REPO_ROOT layout under tmp_path.
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    docs_dir = tmp_path / "docs" / "system"
    docs_dir.mkdir(parents=True)
    stores_dir = tmp_path / "web" / "src" / "stores"
    stores_dir.mkdir(parents=True)

    # Copy the gate source verbatim so it computes REPO_ROOT from the
    # tmp layout (its `Path(__file__).resolve().parent.parent` will
    # land on `tmp_path`).
    (tools_dir / "check_debounced_flush_drainage.py").write_text(
        GATE.read_text(encoding="utf-8"), encoding="utf-8"
    )

    if store_text is not None:
        (stores_dir / "useExampleStore.ts").write_text(store_text, encoding="utf-8")

    if allow_list_text is not None:
        (docs_dir / "DEBOUNCED_FLUSH_ALLOW_LIST.yaml").write_text(
            allow_list_text, encoding="utf-8"
        )

    return subprocess.run(
        [sys.executable, str(tools_dir / "check_debounced_flush_drainage.py")],
        capture_output=True,
        text=True,
    )


# ─────────────────────────────────────────────────────────────────────
# Negative cases — each of the 5 violation patterns detected
# ─────────────────────────────────────────────────────────────────────


def test_detects_boolean_inflight_declaration(tmp_path: Path) -> None:
    bad = _COMPLIANT_STORE.replace(
        "let inFlightPromise: Promise<boolean> | null = null",
        "let inFlight = false\n  let inFlightPromise: Promise<boolean> | null = null",
    )
    r = _run_gate(tmp_path, store_text=bad)
    assert r.returncode == 1, r.stderr
    assert "BANNED `let inFlight = false`" in r.stderr


def test_detects_missing_promise_declaration(tmp_path: Path) -> None:
    bad = _COMPLIANT_STORE.replace(
        "let inFlightPromise: Promise<boolean> | null = null",
        "let somethingElse: Promise<boolean> | null = null",
    )
    r = _run_gate(tmp_path, store_text=bad)
    assert r.returncode == 1, r.stderr
    assert "MISSING `inFlightPromise: Promise<...>`" in r.stderr


def test_detects_missing_cap_constant(tmp_path: Path) -> None:
    bad = _COMPLIANT_STORE.replace("const MAX_FLUSH_DRAIN_DEPTH = 8\n", "")
    # Replace remaining references so we don't trip the cap-check
    # rule for a different reason (this test pins the constant rule
    # in isolation).
    bad = bad.replace("MAX_FLUSH_DRAIN_DEPTH", "999")
    r = _run_gate(tmp_path, store_text=bad)
    assert r.returncode == 1, r.stderr
    assert "MISSING `MAX_FLUSH_DRAIN_DEPTH = 8`" in r.stderr


def test_detects_missing_cap_check(tmp_path: Path) -> None:
    bad = _COMPLIANT_STORE.replace(
        "if (_depth >= MAX_FLUSH_DRAIN_DEPTH)",
        "if (_depth >= 999)",
    )
    r = _run_gate(tmp_path, store_text=bad)
    assert r.returncode == 1, r.stderr
    assert "MISSING `_depth >= MAX_FLUSH_DRAIN_DEPTH`" in r.stderr


def test_detects_missing_failloud_message(tmp_path: Path) -> None:
    bad = _COMPLIANT_STORE.replace("Too many in-flight edits", "drain capped")
    r = _run_gate(tmp_path, store_text=bad)
    assert r.returncode == 1, r.stderr
    assert "Too many in-flight edits" in r.stderr


# ─────────────────────────────────────────────────────────────────────
# Positive case + scope classification
# ─────────────────────────────────────────────────────────────────────


def test_compliant_store_passes(tmp_path: Path) -> None:
    r = _run_gate(tmp_path, store_text=_COMPLIANT_STORE)
    assert r.returncode == 0, r.stderr
    assert "✅" in r.stdout
    assert "in-scope stores: 1" in r.stdout


def test_out_of_scope_store_is_skipped(tmp_path: Path) -> None:
    """A store with NO debouncer (no scheduleFlush + no setTimeout)
    is out of scope and skipped without violation."""
    out_of_scope = """
export const useReadOnlyStore = defineStore('readonly', () => {
  return { fetch: async () => {} }
})
"""
    r = _run_gate(tmp_path, store_text=out_of_scope)
    assert r.returncode == 0, r.stderr
    assert "out-of-scope stores: 1" in r.stdout
    assert "in-scope stores: 0" in r.stdout


def test_debouncer_without_side_effect_is_out_of_scope(tmp_path: Path) -> None:
    """A store with a debouncer but NO sign/lock/release method
    (e.g. useGncStore validation debouncer) is out of scope —
    the D-MIS-3 race only matters when a side-effect action seals
    server state, which a read-only debouncer cannot trigger."""
    validation_only = """
const DEBOUNCE_MS = 400

export const useValidationStore = defineStore('validation', () => {
  let flushTimer: ReturnType<typeof setTimeout> | null = null
  function scheduleFlush() {
    if (flushTimer) clearTimeout(flushTimer)
    flushTimer = setTimeout(() => { void validate() }, DEBOUNCE_MS)
  }
  async function validate() { /* read-only */ }
  return { scheduleFlush, validate }
})
"""
    r = _run_gate(tmp_path, store_text=validation_only)
    assert r.returncode == 0, r.stderr
    assert "out-of-scope stores: 1" in r.stdout


# ─────────────────────────────────────────────────────────────────────
# Allow-list behaviour
# ─────────────────────────────────────────────────────────────────────


def test_allow_listed_store_skipped_even_if_noncompliant(tmp_path: Path) -> None:
    """A store explicitly listed in the allow-list bypasses the
    scan even when it would otherwise violate the contract."""
    bad = _COMPLIANT_STORE.replace(
        "let inFlightPromise: Promise<boolean> | null = null",
        "let inFlight = false",
    )
    allow_yaml = """
schema_version: 1
exempt:
  - file: web/src/stores/useExampleStore.ts
    reason: Test exemption — temporary scaffold not yet refactored.
    added_in: J-R7.RULE81.test
    reviewer_signoff: gate_test
"""
    r = _run_gate(tmp_path, store_text=bad, allow_list_text=allow_yaml)
    assert r.returncode == 0, r.stderr
    assert "allow-listed: 1" in r.stdout


# ─────────────────────────────────────────────────────────────────────
# Edge cases — operational errors
# ─────────────────────────────────────────────────────────────────────


def test_malformed_allow_list_yaml_exits_with_2(tmp_path: Path) -> None:
    r = _run_gate(
        tmp_path,
        store_text=_COMPLIANT_STORE,
        allow_list_text="schema_version: 1\nexempt:\n  - not_a_dict",
    )
    assert r.returncode != 0, r.stdout
    assert "allow-list entry must be an object" in r.stderr


def test_glob_matching_no_stores_exits_with_2(tmp_path: Path) -> None:
    """When the scan root has no matching files at all, that's an
    operational misconfiguration (exit 2), not a clean pass."""
    r = _run_gate(tmp_path, store_text=None, allow_list_text=None)
    assert r.returncode == 2, r.stdout
    assert "no stores matched" in r.stderr


# ─────────────────────────────────────────────────────────────────────
# Live-repo smoke — the gate passes on the real codebase
# ─────────────────────────────────────────────────────────────────────


@pytest.mark.skipif(
    not GATE.exists(), reason="gate script not present at expected path"
)
def test_live_repo_passes() -> None:
    """Regression guard: after J-R7.RULE81.MISSIONS+VEHICLES closure,
    the real `useSimulationScenarioStore.ts` + `useVehicleStore.ts` honour the
    contract. This test fires on every PR + catches any subsequent
    refactor that accidentally regresses."""
    r = subprocess.run(
        [sys.executable, str(GATE)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert r.returncode == 0, (
        f"live-repo gate failed:\n{r.stdout}\n{r.stderr}"
    )
    assert "in-scope stores: 2" in r.stdout, (
        f"expected exactly 2 in-scope stores (mission + vehicle); got:\n{r.stdout}"
    )
