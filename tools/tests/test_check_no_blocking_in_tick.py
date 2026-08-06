#!/usr/bin/env python3
"""Rule #59 contract tests for tools/check_no_blocking_in_tick.py (Rule #26)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_no_blocking_in_tick.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_no_blocking_in_tick", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_no_blocking_in_tick"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load()


def _scan(body_src: str):
    """Exercise the banned-pattern set + waiver over synthetic tick lines."""
    hits = []
    for line in body_src.splitlines():
        if M.WAIVER_RE.search(line):
            continue
        for pat in M.BANNED_PATTERNS:
            if pat.regex.search(line):
                hits.append(pat.name)
    return hits


# 1 — negative: lock_guard flagged
def test_lock_guard_flagged():
    assert "mutex-guard" in _scan("  std::lock_guard<std::mutex> lk(m_);")


# 2 — negative: condition_variable wait flagged
def test_condition_variable_flagged():
    assert "condition-variable" in _scan("  cv_.wait(lk);")


# 3 — negative: sleep flagged
def test_sleep_flagged():
    assert "thread-sleep" in _scan(
        "  std::this_thread::sleep_for(std::chrono::ms(1));"
    )


# 4 — negative: bare mutex .lock() flagged
def test_bare_lock_flagged():
    assert "bare-mutex-lock" in _scan("  mutex_.lock();")


# 5 — positive: lock-free primitives NOT flagged
def test_lock_free_not_flagged():
    assert _scan("  if (ring_.try_pop(s)) { update_(s); }") == []
    assert _scan("  flag_.compare_exchange_strong(a, b);") == []


# 6 — waiver suppresses
def test_waiver_suppresses():
    assert _scan("  m_.lock();  // allow-blocking: boot-only, never per tick") == []


# 7 — live gate runs clean (the real tick is lock-free by design)
def test_live_gate_runs_clean():
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no violations" in r.stdout
