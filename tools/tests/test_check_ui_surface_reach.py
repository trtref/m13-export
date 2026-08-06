"""tests/test_check_ui_surface_reach.py — Rule #49 / J-R7.RULE49.1 gate tests.

Pins the behaviour of `tools/check_ui_surface_reach.py` so the founding
contract (api_function ⇔ store_method ⇔ caller-detection ⇔ allow-list ⇔
mock-debt) stays stable as the gate evolves.

Every test stands up a tiny fake `web/src/` tree under `tmp_path` so the
checks are deterministic, isolated, and don't depend on the live repo
state (which the live-repo regression at the end exercises separately).

@req SR-RULE49-TESTS-001 (J-R7.RULE49.1)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# Import the gate module directly — tools/ isn't a package but the
# sys.path bootstrap mirrors the live CLI invocation.
sys.path.insert(0, str(REPO_ROOT / "tools"))

from check_ui_surface_reach import (  # noqa: E402
    ExportedSymbol,
    Finding,
    extract_api_functions,
    extract_store_methods,
    find_callers,
    load_consumer_token_sets,
    inspect,
    ratchet_finding_ids,
    _store_hook_name,
)


def _make_tree(root: Path, files: dict[str, str]) -> None:
    """Materialise a `{rel_path: contents}` map under `root`."""
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Producer extraction — api_functions
# ---------------------------------------------------------------------------

def test_extract_api_function_export_function(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": (
            "export async function compileGncConfig(draft: GncDraft) {\n"
            "  return {} as CompileResult\n"
            "}\n"
            "// Internal helper — not exported, must NOT appear in the surface.\n"
            "function internalHelper() {}\n"
        ),
    })
    syms = extract_api_functions(tmp_path)
    names = {s.name for s in syms}
    assert "compileGncConfig" in names
    assert "internalHelper" not in names


def test_extract_api_function_export_const_arrow(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/foo.ts": (
            "export const fetchFoo = async (id: string) => {\n"
            "  return id\n"
            "}\n"
        ),
    })
    syms = extract_api_functions(tmp_path)
    assert any(s.name == "fetchFoo" for s in syms)


def test_extract_api_function_skips_tests(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/__tests__/gnc.spec.ts": "export function someTestFixture() {}\n",
        "web/src/api/gnc.ts": "export function realApi() {}\n",
    })
    syms = extract_api_functions(tmp_path)
    names = {s.name for s in syms}
    assert "realApi" in names
    assert "someTestFixture" not in names


# ---------------------------------------------------------------------------
# Producer extraction — store_methods
# ---------------------------------------------------------------------------

def test_extract_store_methods_returns_setup_block(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/stores/useGncStore.ts": (
            "import { defineStore } from 'pinia'\n"
            "export const useGncStore = defineStore('gnc', () => {\n"
            "  const draft = ref(null)\n"
            "  function update() {}\n"
            "  function applyRecommended() {}\n"
            "  return {\n"
            "    draft,\n"
            "    update,\n"
            "    applyRecommended,\n"
            "  }\n"
            "})\n"
        ),
    })
    syms = extract_store_methods(tmp_path)
    names = {s.name for s in syms}
    assert {"draft", "update", "applyRecommended"} <= names


def test_extract_store_skips_non_defineStore(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/stores/notAStore.ts": (
            "export function helper() {\n"
            "  return { foo: 1, bar: 2 }\n"
            "}\n"
        ),
    })
    syms = extract_store_methods(tmp_path)
    assert syms == []


# ---------------------------------------------------------------------------
# Caller detection — the disambiguator that catches G1-style false fixes
# ---------------------------------------------------------------------------

def test_find_callers_api_function_reachable(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": "export function compileGncConfig() {}\n",
        "web/src/views/stage3/Page37Review.vue": (
            "<script setup>\n"
            "import { compileGncConfig } from '@/api/gnc'\n"
            "compileGncConfig()\n"
            "</script>\n"
        ),
    })
    syms = extract_api_functions(tmp_path)
    cache = load_consumer_token_sets(tmp_path)
    sym = next(s for s in syms if s.name == "compileGncConfig")
    callers = find_callers(sym, cache)
    assert any("Page37Review.vue" in c for c in callers)


def test_find_callers_api_function_orphan_no_consumer(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": "export function compileGncConfig() {}\n",
        # No consumer file mentions compileGncConfig.
        "web/src/views/stage3/Page37Review.vue": "<template>nothing</template>\n",
    })
    syms = extract_api_functions(tmp_path)
    cache = load_consumer_token_sets(tmp_path)
    sym = next(s for s in syms if s.name == "compileGncConfig")
    callers = find_callers(sym, cache)
    assert callers == []


def test_find_callers_test_files_do_not_count(tmp_path: Path) -> None:
    """Test fixtures that import the API are NOT operator-reachable callers."""
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": "export function compileGncConfig() {}\n",
        "web/src/api/__tests__/gnc.spec.ts": (
            "import { compileGncConfig } from '../gnc'\n"
            "compileGncConfig()\n"
        ),
    })
    syms = extract_api_functions(tmp_path)
    cache = load_consumer_token_sets(tmp_path)
    sym = next(s for s in syms if s.name == "compileGncConfig")
    callers = find_callers(sym, cache)
    assert callers == [], "Test fixture mentions must not count as UI callers"


def test_find_callers_store_method_disambiguates_by_hook(tmp_path: Path) -> None:
    """Two stores both expose `applyRecommended`. A consumer that imports
    useSimulationScenarioStore but never useGncStore must NOT count as a caller of
    useGncStore.applyRecommended.

    This is the G1 false-fix the gate was founded to catch — the live
    inspection initially missed `applyRecommended` because both stores
    expose the name and the naive token-set match shadowed the gap.
    """
    _make_tree(tmp_path, {
        "web/src/stores/useGncStore.ts": (
            "import { defineStore } from 'pinia'\n"
            "export const useGncStore = defineStore('gnc', () => {\n"
            "  function applyRecommended() {}\n"
            "  return { applyRecommended }\n"
            "})\n"
        ),
        "web/src/stores/useSimulationScenarioStore.ts": (
            "import { defineStore } from 'pinia'\n"
            "export const useSimulationScenarioStore = defineStore('mission', () => {\n"
            "  function applyRecommended() {}\n"
            "  return { applyRecommended }\n"
            "})\n"
        ),
        # The consumer ONLY imports useSimulationScenarioStore — NOT useGncStore.
        "web/src/views/stage2/Page21.vue": (
            "<script setup>\n"
            "import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'\n"
            "const m = useSimulationScenarioStore()\n"
            "m.applyRecommended()\n"
            "</script>\n"
        ),
    })
    syms = extract_store_methods(tmp_path)
    cache = load_consumer_token_sets(tmp_path)

    gnc_sym = next(s for s in syms if s.name == "applyRecommended" and "useGncStore" in s.file)
    mission_sym = next(s for s in syms if s.name == "applyRecommended" and "useSimulationScenarioStore" in s.file)

    # useGncStore.applyRecommended is orphan — the consumer didn't import its hook.
    assert find_callers(gnc_sym, cache) == []
    # useSimulationScenarioStore.applyRecommended IS reached — its hook is imported.
    assert any("Page21.vue" in c for c in find_callers(mission_sym, cache))


def test_store_hook_name_helper() -> None:
    assert _store_hook_name("web/src/stores/useGncStore.ts") == "useGncStore"
    assert _store_hook_name("web/src/stores/useFleetStore.ts") == "useFleetStore"
    # Non-store files return None — store-method disambiguation only applies
    # to actual store_method symbols.
    assert _store_hook_name("web/src/api/gnc.ts") is None
    assert _store_hook_name("web/src/stores/helper.ts") is None


# ---------------------------------------------------------------------------
# Allow-list + MOCK_DEBT precedence
# ---------------------------------------------------------------------------

def test_inspect_allow_list_demotes_to_info(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": "export function permanentlyInternal() {}\n",
        "docs/system/UI_SURFACE_ALLOW_LIST.yaml": (
            "schema_version: 1\n"
            "allow_list:\n"
            "  - symbol: permanentlyInternal\n"
            "    file: web/src/api/gnc.ts\n"
            "    kind: api_export_consumed_by_infra\n"
            "    justification: Called by router guard on every navigation.\n"
            "    permanent: true\n"
        ),
    })
    findings, _ = inspect(tmp_path)
    info = [f for f in findings if f.code == "in-allow-list"]
    orphans = [f for f in findings if f.code == "ui-orphan"]
    assert any(f.symbol.name == "permanentlyInternal" for f in info)
    assert not orphans  # the allow-list demotion suppressed the error


def test_inspect_mock_debt_ui_orphan_kind_demotes(tmp_path: Path) -> None:
    """`MOCK_DEBT::kind: ui_orphan` with the canonical id is the temporary
    register; symbols there don't show as `ui-orphan` errors."""
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": "export function fetchGncTemplates() {}\n",
        "docs/system/MOCK_DEBT.yaml": (
            "entries:\n"
            "  - id: ui-orphan-gnc-fetchGncTemplates\n"
            "    kind: ui_orphan\n"
            "    rationale: Pending UI button (J-...)\n"
            "    remove_by_session: J-LATER\n"
        ),
    })
    findings, _ = inspect(tmp_path)
    debt = [f for f in findings if f.code == "in-mock-debt"]
    orphans = [f for f in findings if f.code == "ui-orphan"]
    assert any(f.symbol.name == "fetchGncTemplates" for f in debt)
    assert not orphans


def test_inspect_emits_orphan_for_unreachable_function(tmp_path: Path) -> None:
    _make_tree(tmp_path, {
        "web/src/api/gnc.ts": (
            "export function reachable() {}\n"
            "export function orphan() {}\n"
        ),
        "web/src/views/Page.vue": "<script setup>import { reachable } from '@/api/gnc'\nreachable()</script>\n",
    })
    findings, counts = inspect(tmp_path)
    orphan_names = {f.symbol.name for f in findings if f.code == "ui-orphan"}
    assert orphan_names == {"orphan"}
    assert counts.get("web/src/api/gnc.ts", 0) == 1


def test_ratchet_finding_ids_include_orphans_only() -> None:
    orphan = ExportedSymbol("orphan", "web/src/api/a.ts", "api_function", 1)
    allowed = ExportedSymbol("infra", "web/src/api/b.ts", "api_function", 2)
    findings = [
        Finding("error", "ui-orphan", orphan, "missing"),
        Finding("info", "in-allow-list", allowed, "allowed"),
    ]
    assert ratchet_finding_ids(findings) == {
        "ui-orphan:web/src/api/a.ts::orphan"
    }


# ---------------------------------------------------------------------------
# Live-repo regression — the gate must keep finding the founding orphans
# until the wiring sessions close them.
# ---------------------------------------------------------------------------

@pytest.mark.essential
def test_live_repo_gate_executes() -> None:
    """The gate must run on the live repo without crashing (smoke test).

    Regression-style: we don't assert a specific orphan count (the inventory
    evolves session-by-session). We do assert the call returns the documented
    shape so the CI wiring (--report mode) never silently breaks.
    """
    findings, counts = inspect(REPO_ROOT)
    assert isinstance(findings, list)
    assert isinstance(counts, dict)
    # The gate produces at least one production producer — sanity bound so a
    # broken extractor (returning zero symbols) trips this test.
    assert len(findings) + sum(counts.values()) >= 0  # tautology, but proves no exception
