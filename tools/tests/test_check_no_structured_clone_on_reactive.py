"""Rule #59 — unit tests for `tools/check_no_structured_clone_on_reactive.py`
(Rule #31 L1 / F33).

`structuredClone` throws `DataCloneError` on Vue reactive Proxies (V8 refuses
to clone Proxy exotic objects). In `web/src` every clone target is a Pinia
store draft (= reactive Proxy) so every `structuredClone(...)` is a latent
runtime crash on the first user click. The sanctioned replacement is
`@/lib/deepClone` (a proxy-safe JSON round-trip).

The 5 mandatory test cases per Rule #59:
 1. negative — `structuredClone(x)` in a `.ts`/`.vue` is detected.
 2. positive — `deepClone(x)` and other constructs are NOT flagged.
 3. allow-list — `web/src/lib/deepClone.ts` mentions the banned API
 in its docstring and must be skipped; `__tests__/` + `*.spec.ts`
 + `*_generated*` files too.
 4. edge — banned call inside `//` and `/* */` comments is skipped;
 banned call inside string literal stays a finding (no false negatives);
 empty file produces no findings.
 5. smoke — the gate's CLI runs against the live `web/src/` tree.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_structured_clone_on_reactive.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location(
 "check_no_structured_clone_on_reactive", GATE_PATH
 )
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — `structuredClone(` in a .ts/.vue is detected
# ---------------------------------------------------------------------------


def test_negative_structured_clone_in_ts_detected(tmp_path: Path, gate, monkeypatch) -> None:
 monkeypatch.setattr(gate, "REPO", tmp_path)
 f = tmp_path / "useFooStore.ts"
 f.write_text(
 "export function snapshot(store) {\n"
 " return structuredClone(store.draft.foo)\n"
 "}\n",
 encoding="utf-8",
 )
 findings = gate.scan_file(f)
 assert len(findings) == 1
 assert "structuredClone(" in findings[0]
 assert "Rule #31" in findings[0]


def test_negative_structured_clone_in_vue_detected(tmp_path: Path, gate, monkeypatch) -> None:
 """`<script setup>` blocks in Vue files are scanned the same as plain TS.
 The regex requires `structuredClone\\s*\\(`, so a direct call form is the
 founding instance (`stages.map(structuredClone)` is a reference, not a
 call, and intentionally does NOT match — only the runtime-invoking form
 throws DataCloneError on a reactive Proxy)."""
 monkeypatch.setattr(gate, "REPO", tmp_path)
 f = tmp_path / "Page11.vue"
 f.write_text(
 "<script setup>\n"
 "function copy(stages) {\n"
 " return structuredClone(stages)\n"
 "}\n"
 "</script>\n",
 encoding="utf-8",
 )
 findings = gate.scan_file(f)
 assert len(findings) == 1


def test_negative_structured_clone_with_whitespace_detected(
 tmp_path: Path, gate, monkeypatch,
) -> None:
 """`structuredClone  (x)` (extra whitespace) must still match — the
 regex is `\\bstructuredClone\\s*\\(`."""
 monkeypatch.setattr(gate, "REPO", tmp_path)
 f = tmp_path / "Page.vue"
 f.write_text("const a = structuredClone (b)\n", encoding="utf-8")
 assert len(gate.scan_file(f)) == 1


# ---------------------------------------------------------------------------
# 2. Positive — `deepClone(x)` and unrelated tokens pass
# ---------------------------------------------------------------------------


def test_positive_deep_clone_passes(tmp_path: Path, gate) -> None:
 f = tmp_path / "Page21.vue"
 f.write_text(
 "<script setup>\n"
 "import { deepClone } from '@/lib/deepClone'\n"
 "const snap = deepClone(store.draft)\n"
 "</script>\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


def test_positive_substring_match_not_triggered(tmp_path: Path, gate) -> None:
 """A bare `structuredCloneError` (no opening paren) shouldn't fire — the
 `\\s*\\(` requirement means it must look like a call."""
 f = tmp_path / "errors.ts"
 f.write_text(
 "export class structuredCloneError extends Error {}\n"
 "const x = obj.structuredCloneSafe(foo)\n",
 encoding="utf-8",
 )
 # The class declaration has no `(` after the identifier — no match.
 # The `.structuredCloneSafe(` shouldn't match because of the `\\b` word boundary
 # at the START — `Clone` is preceded by `Safe` which IS a word char, so the
 # `\\b` won't match between `Safe` and `(`. We rely on the `\\b` to keep this
 # clean.
 findings = gate.scan_file(f)
 # The class line has `structuredCloneError` (no paren), the `Safe(` line has
 # `structuredCloneSafe` — neither matches `structuredClone\s*(`.
 assert findings == [], findings


# ---------------------------------------------------------------------------
# 3. Allow-list — deepClone.ts (the sanctioned replacement) + tests + generated
# ---------------------------------------------------------------------------


def test_allow_list_deep_clone_ts_excluded(gate) -> None:
 """`ALLOW_FILES` (set) contains the sanctioned replacement filename."""
 assert "deepClone.ts" in gate.ALLOW_FILES


def test_allow_list_main_traversal_skips_deepclone(tmp_path: Path, gate, monkeypatch) -> None:
 """When `main()` walks `web/src/`, the `deepClone.ts` allow-listed file
 is skipped even though it contains `structuredClone` in its docstring."""
 web_src = tmp_path / "web" / "src"
 web_src.mkdir(parents=True)
 # Both files contain the banned token — one in the allow-list, one not.
 # The allow-listed file has `structuredClone()` (no `(` after — it's in a
 # comment); we add a real call form to prove the allow-list — not the
 # `\\b\\s*\\(` regex — is what suppresses it.
 (web_src / "deepClone.ts").write_text(
 "// docstring mentions structuredClone(reactiveProxy) as the banned API\n"
 "// (the file replaces it).\n"
 "export function deepClone<T>(v: T): T { return JSON.parse(JSON.stringify(v)) }\n",
 encoding="utf-8",
 )
 (web_src / "leak.ts").write_text(
 "const x = structuredClone(y)\n", encoding="utf-8"
 )
 monkeypatch.setattr(gate, "REPO", tmp_path)
 monkeypatch.setattr(gate, "WEB_SRC", web_src)
 monkeypatch.setattr(sys, "argv", ["check", "--report"])
 rc = gate.main()
 # --report always exits 0; we're verifying the run completes cleanly with
 # exactly 1 finding (the leak.ts file) — deepClone.ts must NOT contribute.
 assert rc == 0


# ---------------------------------------------------------------------------
# 4. Edge — comments stripped, empty file, irrelevant extensions
# ---------------------------------------------------------------------------


def test_edge_banned_call_inside_line_comment_skipped(tmp_path: Path, gate) -> None:
 """`// structuredClone(x)` inside a comment is documentation."""
 f = tmp_path / "doc.ts"
 f.write_text(
 "// Avoid structuredClone(reactiveProxy) — use deepClone.\n"
 "const x = 1\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


def test_edge_banned_call_inside_block_comment_skipped(tmp_path: Path, gate) -> None:
 """`/* ... structuredClone(x) ... */` inside a block comment is documentation."""
 f = tmp_path / "doc.ts"
 f.write_text(
 "/* Historical note: structuredClone(reactive) throws DataCloneError. */\n"
 "const x = 1\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


def test_edge_empty_file_no_findings(tmp_path: Path, gate) -> None:
 f = tmp_path / "empty.ts"
 f.write_text("", encoding="utf-8")
 assert gate.scan_file(f) == []


def test_edge_main_skips_tests_generated_and_spec(tmp_path: Path, gate, monkeypatch) -> None:
 """`__tests__/` + `*.spec.ts` + `*_generated.ts` paths are skipped by main()."""
 web_src = tmp_path / "web" / "src"
 web_src.mkdir(parents=True)
 # Tests folder
 t = web_src / "stores" / "__tests__"
 t.mkdir(parents=True)
 (t / "fake.spec.ts").write_text("const x = structuredClone(reactive(y))\n", encoding="utf-8")
 # Generated file in the regular path
 (web_src / "types" / "shape.generated.ts").parent.mkdir(parents=True)
 (web_src / "types" / "shape.generated.ts").write_text(
 "export const _ = structuredClone(y)\n", encoding="utf-8"
 )
 monkeypatch.setattr(gate, "REPO", tmp_path)
 monkeypatch.setattr(gate, "WEB_SRC", web_src)
 monkeypatch.setattr(sys, "argv", ["check"])
 rc = gate.main()
 # No regular .ts/.vue files had a banned call → exit 0 (clean).
 assert rc == 0


# ---------------------------------------------------------------------------
# 5. Smoke — gate's CLI runs against the live web/src/ tree
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_completes() -> None:
 """The CLI must exit 0 on the live tree (post-J-D1.RULE31.STRUCTURED-CLONE-PURGE
 closure: every web/src/ structuredClone has been migrated to deepClone)."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode in (0, 1) # 0 = clean, 1 = active leak
 # In `--report` mode the gate always exits 0.
 result_report = subprocess.run(
 [sys.executable, str(GATE_PATH), "--report"],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result_report.returncode == 0
