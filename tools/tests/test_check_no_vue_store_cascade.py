"""Rule #59 — unit tests for `tools/check_no_vue_store_cascade.py`
(Rule #24 / J-R7.13.2 sister gate).

The TS-side mirror of `check_no_dispatch_cascade.py`. Scans every
`web/src/stores/*.ts` for `switch (<discriminator>)` whose discriminator
name suggests extensibility-class dispatch (`.tool` / `.kind` / `.backend`
/ `.algorithm` / `.mode` — NOT `.type` which is the universal event-router).

The 5 mandatory test cases per Rule #59:
 1. negative — `switch (req.tool)` with ≥3 cases is a `leak`.
 2. positive — `switch (msg.type)` is `allowed-by-name` (event router);
 `switch (state.status)` is allowed (state machine).
 3. allow-list / waiver — `// allow-cascade: <reason>` is honored;
 a `switch` on a small case-count (< MIN) is `allowed-by-size`.
 4. edge — `switch (...kind)` (no clear discriminator) is conservatively
 accepted; empty file scans without crashing.
 5. smoke — `check_gate()` runs on the live `web/src/stores/` tree.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_vue_store_cascade.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_no_vue_store_cascade", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


_IND = " " * 2 # TypeScript convention


# ---------------------------------------------------------------------------
# 1. Negative — switch on .tool with ≥3 cases is a leak
# ---------------------------------------------------------------------------


def test_negative_switch_on_forbidden_tool_is_leak(tmp_path: Path, gate) -> None:
 """Case labels must END WITH `:` (the gate counter is line-based).
 Real Vue stores follow Prettier which puts the body on a new line."""
 f = tmp_path / "useDesignStore.ts"
 f.write_text(
 f"export function submit(req) {{\n"
 f"{_IND}switch (req.tool) {{\n"
 f"{_IND*2}case 'lqr':\n"
 f"{_IND*3}return runLqr()\n"
 f"{_IND*2}case 'hinf':\n"
 f"{_IND*3}return runHinf()\n"
 f"{_IND*2}case 'nmpc':\n"
 f"{_IND*3}return runNmpc()\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 leaks = [s for s in sites if s.classification == "leak"]
 assert len(leaks) == 1
 assert leaks[0].discriminator == "tool"
 assert leaks[0].case_count == 3


def test_negative_switch_on_backend_with_5_cases_is_leak(tmp_path: Path, gate) -> None:
 f = tmp_path / "useStore.ts"
 f.write_text(
 f"function dispatch(req) {{\n"
 f"{_IND}switch (req.backend) {{\n"
 f"{_IND*2}case 'a':\n"
 f"{_IND*3}return 1\n"
 f"{_IND*2}case 'b':\n"
 f"{_IND*3}return 2\n"
 f"{_IND*2}case 'c':\n"
 f"{_IND*3}return 3\n"
 f"{_IND*2}case 'd':\n"
 f"{_IND*3}return 4\n"
 f"{_IND*2}default:\n"
 f"{_IND*3}return 0\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 leaks = [s for s in sites if s.classification == "leak"]
 assert len(leaks) == 1
 assert leaks[0].discriminator == "backend"


# ---------------------------------------------------------------------------
# 2. Positive — type / status / phase / state are allowed by name
# ---------------------------------------------------------------------------


def test_positive_switch_on_type_is_allowed(tmp_path: Path, gate) -> None:
 """`.type` is the universal event-router discriminator — NOT F20."""
 f = tmp_path / "useWs.ts"
 f.write_text(
 f"function handle(msg) {{\n"
 f"{_IND}switch (msg.type) {{\n"
 f"{_IND*2}case 'open':\n"
 f"{_IND*3}return onOpen()\n"
 f"{_IND*2}case 'message':\n"
 f"{_IND*3}return onMsg()\n"
 f"{_IND*2}case 'close':\n"
 f"{_IND*3}return onClose()\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 assert [s.classification for s in sites] == ["allowed-by-name"]


def test_positive_switch_on_status_is_allowed(tmp_path: Path, gate) -> None:
 """`.status` is a state-machine discriminator — NOT F20."""
 f = tmp_path / "useJob.ts"
 f.write_text(
 f"function update(job) {{\n"
 f"{_IND}switch (job.status) {{\n"
 f"{_IND*2}case 'queued':\n"
 f"{_IND*3}return 1\n"
 f"{_IND*2}case 'running':\n"
 f"{_IND*3}return 2\n"
 f"{_IND*2}case 'done':\n"
 f"{_IND*3}return 3\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 assert all(s.classification != "leak" for s in sites)


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — inline marker + small case count
# ---------------------------------------------------------------------------


def test_waiver_allow_cascade_marker_is_honored(tmp_path: Path, gate) -> None:
 f = tmp_path / "useWaived.ts"
 f.write_text(
 f"function dispatch(req) {{\n"
 f"{_IND}// allow-cascade: state-machine transitions, NOT extensibility (J-R7.x)\n"
 f"{_IND}switch (req.kind) {{\n"
 f"{_IND*2}case 'a':\n"
 f"{_IND*3}return 1\n"
 f"{_IND*2}case 'b':\n"
 f"{_IND*3}return 2\n"
 f"{_IND*2}case 'c':\n"
 f"{_IND*3}return 3\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 assert [s.classification for s in sites] == ["allowed-by-marker"]
 assert "allow-cascade" in sites[0].reason


def test_waiver_small_switch_is_allowed_by_size(tmp_path: Path, gate) -> None:
 """A switch with < CASCADE_MIN_CHAIN_LENGTH (3) cases is allowed even
 on a forbidden discriminator."""
 f = tmp_path / "useSmall.ts"
 f.write_text(
 f"function dispatch(req) {{\n"
 f"{_IND}switch (req.kind) {{\n"
 f"{_IND*2}case 'a':\n"
 f"{_IND*3}return 1\n"
 f"{_IND*2}case 'b':\n"
 f"{_IND*3}return 2\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 assert [s.classification for s in sites] == ["allowed-by-size"]


# ---------------------------------------------------------------------------
# 4. Edge — unknown discriminator, no switches, empty file
# ---------------------------------------------------------------------------


def test_edge_unknown_discriminator_is_conservative_accept(tmp_path: Path, gate) -> None:
 """A discriminator name outside both ALLOWED + FORBIDDEN sets is
 accepted by default (conservative — gate triggers only on the
 canonical extensibility-debt names)."""
 f = tmp_path / "useExotic.ts"
 f.write_text(
 f"function dispatch(req) {{\n"
 f"{_IND}switch (req.weirdName) {{\n"
 f"{_IND*2}case 'a':\n"
 f"{_IND*3}return 1\n"
 f"{_IND*2}case 'b':\n"
 f"{_IND*3}return 2\n"
 f"{_IND*2}case 'c':\n"
 f"{_IND*3}return 3\n"
 f"{_IND}}}\n"
 f"}}\n",
 encoding="utf-8",
 )
 sites = gate.scan_file(f)
 assert [s.classification for s in sites] == ["allowed-by-name"]


def test_edge_file_without_switches_yields_nothing(tmp_path: Path, gate) -> None:
 f = tmp_path / "useNothing.ts"
 f.write_text("export function plain() { return 1 }\n", encoding="utf-8")
 assert gate.scan_file(f) == []


def test_edge_empty_file(tmp_path: Path, gate) -> None:
 f = tmp_path / "empty.ts"
 f.write_text("", encoding="utf-8")
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 5. Smoke — live `web/src/stores/` tree
# ---------------------------------------------------------------------------


def test_smoke_check_gate_runs_against_live_tree(gate) -> None:
 result = gate.check_gate()
 assert isinstance(result, gate.GateResult)
 assert result.files_scanned >= 1


def test_smoke_cli_exits_with_documented_codes() -> None:
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode in (0, 1)
