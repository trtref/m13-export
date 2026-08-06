"""Unit tests for ``tools/check_estimate_labeling.py`` — Rule #34 UI gate.

Contract:
  * The live registry passes (every advisory_only UI estimate is labelled).
  * An `advisory_only` entry whose web/src consumer lacks any estimate marker
    is flagged.
  * A consumer carrying a marker (e.g. EstimateBadge / "design-time") passes.
  * `estimate_label_waiver` suppresses.
  * A `decision_ok_after_parity` entry is NOT subject to this gate.

@req SR-RULE34-GATE-002
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_estimate_labeling.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_estlabel", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_estlabel", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


def _scan(tmp_path: Path, entry: str, vue_body: str = "<template></template>"):
    d = tmp_path / "docs" / "system"
    d.mkdir(parents=True, exist_ok=True)
    (d / "APPROXIMATION_REGISTRY.yaml").write_text(
        "approximations:\n" + entry, encoding="utf-8")
    vue = tmp_path / "web" / "src" / "X.vue"
    vue.parent.mkdir(parents=True, exist_ok=True)
    vue.write_text(vue_body, encoding="utf-8")
    return _tool.scan(tmp_path)


_ADVISORY = """\
  - id: e1
    decision_class: advisory_only
    consumers: [web/src/X.vue]
"""


def test_live_registry_labelled():
    assert _tool.scan(_REPO_ROOT) == []


def test_unlabelled_advisory_flagged(tmp_path):
    errs = _scan(tmp_path, _ADVISORY, vue_body="<template><div>9.8</div></template>")
    assert any("NO consumer carries an estimate label" in e for e in errs)


def test_labelled_advisory_passes(tmp_path):
    errs = _scan(tmp_path, _ADVISORY,
                 vue_body="<template><EstimateBadge :budget-pct=\"5\" /></template>")
    assert errs == []


def test_design_time_text_marker_passes(tmp_path):
    errs = _scan(tmp_path, _ADVISORY,
                 vue_body="<template><span>design-time estimate</span></template>")
    assert errs == []


def test_waiver_suppresses(tmp_path):
    entry = _ADVISORY + "    estimate_label_waiver: not a number, a status badge\n"
    errs = _scan(tmp_path, entry, vue_body="<template><div/></template>")
    assert errs == []


def test_decision_ok_not_subject(tmp_path):
    entry = _ADVISORY.replace("advisory_only", "decision_ok_after_parity")
    errs = _scan(tmp_path, entry, vue_body="<template><div>9.8</div></template>")
    assert errs == []


def test_no_web_consumer_skipped(tmp_path):
    entry = _ADVISORY.replace("[web/src/X.vue]", "[py_glue/m13_py/server/x.py]")
    errs = _scan(tmp_path, entry)
    assert errs == []
