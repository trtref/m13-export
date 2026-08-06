"""Unit tests for ``tools/check_wire_helper_completeness.py`` (Rule #55 CI gate).

Rule #59 compliance — every CI gate must have its own tests (negative +
positive + allow-list + edge + smoke). This file covers ALL four
helper_kinds:

  - `function` (founding — `buildRunRequestPayload` reference)
  - `inline_iife` (J-R7.RULE55.2 expansion — `const X = (() => {...})()`)
  - `composition` (J-R7.RULE55.6 expansion — `const X = A ?? B ?? C;`)
  - `vue_function` (J-GNC-LIVELAB-WIRE-GUARD expansion — a Vue
    `<script setup>` `function NAME(): T { const req = {...}; req.x = ...;
    return req; }` builder, e.g. `buildCurrentRequest`)

Coverage matrix (15 tests):
  function helper (founding extractor)
    1. positive — every interface field is forwarded → 0 missing
    2. negative — one field dropped → fresh missing reported
    3. allow-list — dropped field declared in missing_fields → 0 fresh
  inline_iife helper (J-R7.RULE55.2 expansion)
    4. positive Pattern A — every key copied via `acc.<key> = src.<x>` → 0 missing
    5. negative Pattern A — one assignment dropped → fresh missing reported
    6. positive Pattern B — keys via `...(cond ? { key: x } : {})` spread → 0 missing
    7. interface_source_file override — extractor reads interface from a sibling file
  composition helper (J-R7.RULE55.6 expansion — XZ-206 closure)
    8. positive — union of 3 sub-builders covers full interface → 0 missing
    9. negative — one sub-builder drops a key the interface declares → fresh missing
   10. allow-list — declared expert field permanently excluded → 0 fresh
   11. sub-builder discovery — `extract_composition_sub_builders` parses identifier chain
   12. nested-paren-in-spread bug fix — `...(Number.isFinite(x.y) ? {...} : {})` works
   13. type-annotation false-positive fix — `const out: ApiX = {};` no longer adds `ApiX` as key
  vue_function helper (J-GNC-LIVELAB-WIRE-GUARD expansion)
   14. positive — initial literal ∪ `req.<key> =` assignments cover interface
   15. negative — a field absent from both + undeclared → fresh missing
   16. allow-list — tracked drop declared in missing_fields → 0 fresh
   17. accumulator scoping — `params.<key> =` on a DIFFERENT object NOT counted
   18. initial-literal harvest — `const req = {...}` keys count with 0 assigns
   19. comment strip — `// req.<key> = ...` commented forward NOT counted
  edge / smoke
   20. unknown helper_kind rejected (validation error)
   21. registry with neither helper_path nor source_interface rejected
   22. live-repo smoke — the real WIRE_HELPER_REGISTRY.yaml passes the gate

@req SR-RULE55-002 Rule #59 — Test-the-Tester Discipline (CI gate has its own tests)
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"

# Bootstrap the gate import.
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_wire_helper_completeness as gate  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — synthesise tiny TS source files + registry entries for isolated
# tests. The extractor is regex-based on string content, so we write real
# .ts files into tmp_path and point the registry at them.
# ---------------------------------------------------------------------------


def _write_function_pair(
    tmp_path: Path,
    *,
    interface_fields: list[str],
    helper_keys: list[str],
) -> Path:
    """Write a single .ts file containing an exported interface + a
    `buildPayload` helper that returns an object literal with the given
    keys. Returns the path to the file (relative to tmp_path).
    """
    src = tmp_path / "src.ts"
    iface_lines = "\n  ".join(f"{f}?: number;" for f in interface_fields)
    helper_lines = ",\n    ".join(f"{k}: 0" for k in helper_keys)
    src.write_text(
        f"""// synthesised by test_check_wire_helper_completeness.py
export interface PayloadShape {{
  {iface_lines}
}}

export function buildPayload(req: PayloadShape): PayloadShape {{
  return {{
    {helper_lines}
  }};
}}
""",
        encoding="utf-8",
    )
    return src


def _write_iife_pair_pattern_a(
    tmp_path: Path,
    *,
    interface_fields: list[str],
    forwarded_keys: list[str],
) -> Path:
    """Write a .ts file with an exported interface + a const-IIFE forwarder
    using Pattern A (`gp.<key> = src.<x>` assignments). Returns the path.
    """
    src = tmp_path / "store.ts"
    iface_lines = "\n  ".join(f"{f}?: number;" for f in interface_fields)
    body_lines = "\n      ".join(
        f"gp.{k} = src.{k};" for k in forwarded_keys
    )
    src.write_text(
        f"""// synthesised — Pattern A inline IIFE
export interface PayloadShape {{
  {iface_lines}
}}

export function runSim(src: PayloadShape) {{
  const payload: PayloadShape | null = (() => {{
    const gp: PayloadShape = {{}};
    {body_lines}
    return Object.keys(gp).length ? gp : null;
  }})();
  return payload;
}}
""",
        encoding="utf-8",
    )
    return src


def _write_iife_pair_pattern_b(
    tmp_path: Path,
    *,
    interface_fields: list[str],
    spread_keys: list[str],
) -> Path:
    """Write a .ts file with an exported interface + a const-IIFE forwarder
    using Pattern B (`...(cond ? { key: val } : {})` spread). Returns the path.
    """
    src = tmp_path / "store.ts"
    iface_lines = "\n  ".join(f"{f}?: number;" for f in interface_fields)
    spread_lines = "\n      ".join(
        f"...(cond ? {{ {k}: 0 }} : {{}})," for k in spread_keys
    )
    src.write_text(
        f"""// synthesised — Pattern B spread-shorthand IIFE
export interface PayloadShape {{
  {iface_lines}
}}

export function runSim(cond: boolean) {{
  const payload: PayloadShape | null = (() => {{
    if (!cond) return null;
    return {{
      {spread_lines}
    }};
  }})();
  return payload;
}}
""",
        encoding="utf-8",
    )
    return src


def _write_composition_fixture(
    tmp_path: Path,
    *,
    interface_fields: list[str],
    sub_builders: dict[str, list[str]],
) -> Path:
    """Write a .ts file containing an interface + N IIFE sub-builders
    + a `??` composition over them.

    Each sub-builder is an inline IIFE (Pattern A style) that forwards
    its allotted subset of interface fields. The composition picks the
    first non-null sub-builder via `??` chaining — same shape as the
    real `controlParams` site in `useSimStore.runSim`.

    Args:
      interface_fields: full set of fields the interface declares
      sub_builders: map of sub-builder-name → list of fields it
                    forwards (the field-set partition; the union
                    across all sub-builders should equal
                    interface_fields if the composition is complete)

    Returns the path to the .ts file.
    """
    src = tmp_path / "compose.ts"
    iface_lines = "\n  ".join(f"{f}?: number;" for f in interface_fields)

    # Build each sub-builder as an IIFE with Pattern A assignments.
    sub_blocks: list[str] = []
    for sub_name, fields in sub_builders.items():
        body_lines = "\n      ".join(
            f"sp.{k} = (src as any).{k};" for k in fields
        )
        sub_blocks.append(
            f"""    const {sub_name}: PayloadShape | null = (() => {{
      const sp: PayloadShape = {{}};
      {body_lines}
      return Object.keys(sp).length ? sp : null;
    }})();"""
        )

    composition_rhs = " ?? ".join(sub_builders.keys())
    src.write_text(
        f"""// synthesised — composition fixture
export interface PayloadShape {{
  {iface_lines}
}}

export function runSim(src: PayloadShape) {{
{chr(10).join(sub_blocks)}
    const composed: PayloadShape | null = {composition_rhs};
    return composed;
}}
""",
        encoding="utf-8",
    )
    return src


def _patch_repo_root(monkeypatch, fake_root: Path):
    """Point the gate at a fake REPO_ROOT for isolated extraction tests."""
    monkeypatch.setattr(gate, "REPO_ROOT", fake_root)


def _patch_registry(monkeypatch, entries: list[dict]):
    """Replace the on-disk registry loader with a fixture loader."""
    monkeypatch.setattr(
        gate,
        "load_registry",
        lambda: {"schema_version": 2, "entries": entries},
    )


# ---------------------------------------------------------------------------
# function helper (founding extractor)
# ---------------------------------------------------------------------------


def test_function_helper_all_fields_forwarded(tmp_path, monkeypatch, capsys):
    """Positive: every interface field copied → 0 missing."""
    _write_function_pair(
        tmp_path, interface_fields=["a", "b", "c"], helper_keys=["a", "b", "c"]
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "src.ts::buildPayload",
                "helper_kind": "function",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    # Force --report so the gate's argparse does not see pytest's argv.
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--report"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out
    assert "Errors:" not in out


def test_function_helper_dropped_field_reported(tmp_path, monkeypatch, capsys):
    """Negative: one field dropped + undeclared → fresh missing reported."""
    _write_function_pair(
        tmp_path,
        interface_fields=["a", "b", "c"],
        helper_keys=["a", "b"],  # `c` silently dropped
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "src.ts::buildPayload",
                "helper_kind": "function",
                "source_interface": "PayloadShape",
                "missing_fields": [],  # ⟵ `c` not declared as intentional drop
            }
        ],
    )
    # Simulate --check so a fresh missing field causes exit 1
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: c" in out
    assert "is not forwarded" in out


def test_function_helper_dropped_field_allow_listed(tmp_path, monkeypatch, capsys):
    """Allow-list: dropped field declared in missing_fields → 0 fresh."""
    _write_function_pair(
        tmp_path,
        interface_fields=["a", "b", "c"],
        helper_keys=["a", "b"],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "src.ts::buildPayload",
                "helper_kind": "function",
                "source_interface": "PayloadShape",
                "missing_fields": [
                    {
                        "field": "c",
                        "rationale": "intentionally deferred to next session",
                        "remove_by_session": "J-TEST.1",
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out


# ---------------------------------------------------------------------------
# inline_iife helper (J-R7.RULE55.2 expansion)
# ---------------------------------------------------------------------------


def test_inline_iife_pattern_a_all_keys_forwarded(tmp_path, monkeypatch, capsys):
    """Positive Pattern A: every `gp.<key> = src.<x>` assignment copied → 0 missing."""
    _write_iife_pair_pattern_a(
        tmp_path,
        interface_fields=["foo", "bar", "baz"],
        forwarded_keys=["foo", "bar", "baz"],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "store.ts::payload",
                "helper_kind": "inline_iife",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "[inline_iife]" in out
    assert "fresh=0" in out


def test_inline_iife_pattern_a_dropped_key_reported(tmp_path, monkeypatch, capsys):
    """Negative Pattern A: one assignment dropped → fresh missing.

    This is the exact F55 sibling defect (D3, J-R7.RULE55.2 founding):
    every interface field except one gets forwarded inside the IIFE; the
    one missing key (`baz`) ⇒ silent wire drop ⇒ fresh missing reported.
    """
    _write_iife_pair_pattern_a(
        tmp_path,
        interface_fields=["foo", "bar", "baz"],
        forwarded_keys=["foo", "bar"],  # `baz` silently dropped
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "store.ts::payload",
                "helper_kind": "inline_iife",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: baz" in out
    assert "(inline_iife)" in out


def test_inline_iife_pattern_b_spread_shorthand(tmp_path, monkeypatch, capsys):
    """Positive Pattern B: keys via `...(cond ? { key: x } : {})` spread → 0 missing."""
    _write_iife_pair_pattern_b(
        tmp_path,
        interface_fields=["alpha", "beta", "gamma"],
        spread_keys=["alpha", "beta", "gamma"],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "store.ts::payload",
                "helper_kind": "inline_iife",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "[inline_iife]" in out
    assert "fresh=0" in out


def test_interface_source_file_override(tmp_path, monkeypatch, capsys):
    """The interface_source_file override points the extractor at a sibling
    file (the real-world shape: an IIFE in useSimStore.ts forwards a wire
    interface declared in api/sim.ts).
    """
    # Interface lives in api.ts; helper IIFE lives in store.ts.
    api = tmp_path / "api.ts"
    api.write_text(
        """export interface PayloadShape {
  foo?: number;
  bar?: number;
}
""",
        encoding="utf-8",
    )
    store = tmp_path / "store.ts"
    store.write_text(
        """import type { PayloadShape } from "./api";
export function runSim() {
  const payload: PayloadShape | null = (() => {
    const gp: PayloadShape = {};
    gp.foo = 1;
    gp.bar = 2;
    return Object.keys(gp).length ? gp : null;
  })();
  return payload;
}
""",
        encoding="utf-8",
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "store.ts::payload",
                "helper_kind": "inline_iife",
                "source_interface": "PayloadShape",
                "interface_source_file": "api.ts",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out


# ---------------------------------------------------------------------------
# composition helper (J-R7.RULE55.6 expansion — XZ-206 closure)
# ---------------------------------------------------------------------------


def test_composition_full_coverage(tmp_path, monkeypatch, capsys):
    """Positive: union of 3 sub-builders covers the full interface → 0 missing.

    Models the canonical real-world case (controlParams) where each
    sub-builder owns a non-overlapping subset of the interface and the
    union equals the full field set.
    """
    _write_composition_fixture(
        tmp_path,
        interface_fields=["alpha", "beta", "gamma", "delta", "epsilon", "zeta"],
        sub_builders={
            "subA": ["alpha", "beta"],
            "subB": ["gamma", "delta"],
            "subC": ["epsilon", "zeta"],
        },
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "compose.ts::composed",
                "helper_kind": "composition",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "[composition]" in out
    assert "fresh=0" in out


def test_composition_dropped_field_reported(tmp_path, monkeypatch, capsys):
    """Negative: one sub-builder drops a field the interface declares + the
    field is not declared in `missing_fields` → fresh missing reported.

    This is the protect-against-future-regression contract: if a
    developer adds a new field to `ControlParamsRequest` and forgets to
    wire it into the matching sub-builder, the union loses coverage
    and the gate fails loud.
    """
    _write_composition_fixture(
        tmp_path,
        interface_fields=["alpha", "beta", "gamma", "missing_one"],
        sub_builders={
            "subA": ["alpha"],
            "subB": ["beta", "gamma"],
            # `missing_one` is in the interface but NO sub-builder forwards it
        },
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "compose.ts::composed",
                "helper_kind": "composition",
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: missing_one" in out
    assert "(composition)" in out


def test_composition_expert_field_allow_listed(tmp_path, monkeypatch, capsys):
    """Allow-list: an interface field intentionally excluded from the
    composition (e.g. Rule #47 `audience: expert` API-only knob) is
    declared in `missing_fields` → 0 fresh.

    This is the production shape for `controlParams`: the 4 LMPC QP
    fields are interface members but PERMANENTLY excluded from the
    composition because they are not operator-tunable.
    """
    _write_composition_fixture(
        tmp_path,
        interface_fields=["foo", "bar", "expert_knob"],
        sub_builders={
            "subA": ["foo"],
            "subB": ["bar"],
            # `expert_knob` deliberately not forwarded by any sub-builder
        },
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "compose.ts::composed",
                "helper_kind": "composition",
                "source_interface": "PayloadShape",
                "missing_fields": [
                    {
                        "field": "expert_knob",
                        "rationale": "Rule #47 audience: expert — API-only, no UI panel",
                        "remove_by_session": "permanent",
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "[composition]" in out
    assert "fresh=0" in out
    assert "declared=1" in out


def test_composition_sub_builder_discovery(tmp_path):
    """Direct test of `extract_composition_sub_builders` — confirms the
    chain parser pulls bare identifiers in declaration order and bails
    on anything more complex (function calls, expressions).
    """
    src = tmp_path / "discover.ts"
    src.write_text(
        """const composed: PayloadShape | null = subA ?? subB ?? subC ?? subD;""",
        encoding="utf-8",
    )
    subs = gate.extract_composition_sub_builders(src, "composed")
    assert subs == ["subA", "subB", "subC", "subD"]

    # Negative: composition with a function call as an operand bails.
    bad = tmp_path / "bad.ts"
    bad.write_text(
        """const composed: PayloadShape | null = subA() ?? subB;""",
        encoding="utf-8",
    )
    bad_subs = gate.extract_composition_sub_builders(bad, "composed")
    assert bad_subs == []

    # Negative: single identifier (no `??`) is not a composition.
    single = tmp_path / "single.ts"
    single.write_text(
        """const composed: PayloadShape | null = subA;""",
        encoding="utf-8",
    )
    single_subs = gate.extract_composition_sub_builders(single, "composed")
    assert single_subs == []


def test_composition_merge_ternary_shape(tmp_path):
    """J-AUDIT-GREEN (2026-07-04) — merge-ternary composition.

    The `controlParams` composition was refactored from a bare
    `A ?? B ?? C` chain to a passthrough merge:

        const controlParams: T | null =
          passthrough || structured
            ? { ...(passthrough ?? {}), ...(structured ?? {}) }
            : null;

    The pre-fix parser bailed on this shape (0 keys read → 80 false
    Rule #55 errors). The merge-ternary parser must return the spread
    operands, and `extract_composition_keys` must recurse into an
    operand that is itself a nested `??` composition.
    """
    src = tmp_path / "merge.ts"
    src.write_text(
        """
export function runSim() {
    const passthrough: T | null =
        cond ? { pt_key: 1 } : null;
    const subA: T | null =
        backend === "a" ? { ...(Number.isFinite(x) ? { a_key: x } : {}) } : null;
    const subB: T | null =
        backend === "b" ? { ...(Number.isFinite(y) ? { b_key: y } : {}) } : null;
    const structured = subA ?? subB;
    const merged: T | null =
        passthrough || structured
            ? {
                ...(passthrough ?? {}),
                ...(structured ?? {}),
              }
            : null;
    return merged;
}
""",
        encoding="utf-8",
    )
    subs = gate.extract_composition_sub_builders(src, "merged")
    assert subs == ["passthrough", "structured"]
    # Nested recursion: `structured` resolves to subA + subB keys;
    # `passthrough` is a conditional builder contributing `pt_key`.
    keys = gate.extract_composition_keys(src, "merged")
    assert {"a_key", "b_key"} <= keys

    # Negative: merge-ternary with a non-identifier condition bails.
    bad = tmp_path / "badmerge.ts"
    bad.write_text(
        """const merged: T | null =
            fn() || other ? { ...(fn() ?? {}), ...(other ?? {}) } : null;""",
        encoding="utf-8",
    )
    assert gate.extract_composition_sub_builders(bad, "merged") == []


def test_composition_handles_nested_parens_in_spread(tmp_path):
    """Direct test of `_extract_spread_keys` — the J-R7.RULE55.6 founding
    bug fix.

    The pre-fix `[^)]*` regex bailed on the first `)` of nested calls
    inside the spread condition (e.g. `Number.isFinite(tl.kA)`), which
    is the canonical shape of every spread inside the 5 ternary-shaped
    `controlParams` sub-builders.
    """
    body = """
        ...(Number.isFinite(tl.kA) ? { three_loop_k_a: tl.kA } : {}),
        ...(Number.isFinite(tl.kQ) ? { three_loop_k_q: tl.kQ } : {}),
        ...(Array.isArray(tl.momentMax) && tl.momentMax.length === 3
            ? { three_loop_moment_max: [...tl.momentMax] }
            : {}),
    """
    keys = gate._extract_spread_keys(body)
    assert keys == {"three_loop_k_a", "three_loop_k_q", "three_loop_moment_max"}


def test_composition_type_annotation_not_extracted_as_key(tmp_path):
    """Direct test of the J-R7.RULE55.6 type-annotation false-positive fix.

    Before the fix, an IIFE sub-builder like `lqrParams` that declared
    `const out: simApi.ControlParamsRequest = {};` would register
    `ControlParamsRequest` as a "forwarded key" because Pattern A's
    regex matched the type annotation as a `target.key = ...`
    assignment. Benign (gate only fails on missing) but spurious.
    """
    src = tmp_path / "lqr.ts"
    src.write_text(
        """
export interface ControlParamsRequest {
  lqr_q_diag?: number[];
  lqr_r_diag?: number[];
}

export function runSim() {
    const lqrLike: ControlParamsRequest | null = (() => {
        const out: ControlParamsRequest = {};
        out.lqr_q_diag = [1, 2, 3];
        out.lqr_r_diag = [4, 5, 6];
        return out;
    })();
    return lqrLike;
}
""",
        encoding="utf-8",
    )
    keys = gate.extract_inline_iife_keys(src, "lqrLike")
    assert keys == {"lqr_q_diag", "lqr_r_diag"}, (
        f"expected only the 2 real assigned keys, got: {sorted(keys)} "
        f"(if 'ControlParamsRequest' appears, the type-annotation guard regressed)"
    )


# ---------------------------------------------------------------------------
# vue_function helper (J-GNC-LIVELAB-WIRE-GUARD expansion — buildCurrentRequest)
# ---------------------------------------------------------------------------


def _write_vue_function_fixture(
    tmp_path: Path,
    *,
    interface_fields: list[str],
    literal_keys: list[str],
    assign_keys: list[str],
    decoy_keys: list[str] | None = None,
    comment_out_keys: list[str] | None = None,
) -> Path:
    """Write a .ts file with an interface + a `vue_function`-shaped builder:
    ``function buildCurrentRequest(): T { const req: T = {literal}; req.x = ...;
    return req; }``.

    - ``literal_keys``     → keys in the initial ``const req = { ... }`` literal.
    - ``assign_keys``      → keys via ``req.<key> = src.<key>`` assignments.
    - ``decoy_keys``       → assignments on a DIFFERENT accumulator
                             (``params.<key> = ...``) — must NOT be counted
                             (proves accumulator scoping).
    - ``comment_out_keys`` → ``// req.<key> = ...`` commented forwards — must
                             NOT be counted (the F55 debug-leftover hazard).
    """
    src = tmp_path / "view.ts"
    iface_lines = "\n  ".join(f"{f}?: number;" for f in interface_fields)
    lit_lines = ",\n    ".join(f"{k}: 0" for k in literal_keys)
    assign_lines = "\n  ".join(f"req.{k} = src.{k};" for k in assign_keys)
    decoy_lines = "\n  ".join(
        f"params.{k} = src.{k};" for k in (decoy_keys or [])
    )
    comment_lines = "\n  ".join(
        f"// req.{k} = src.{k};" for k in (comment_out_keys or [])
    )
    src.write_text(
        f"""// synthesised — vue_function builder
export interface PayloadShape {{
  {iface_lines}
}}

function buildCurrentRequest(src: PayloadShape): PayloadShape {{
  const req: PayloadShape = {{
    {lit_lines}
  }};
  const params: Record<string, number> = {{}};
  {decoy_lines}
  {comment_lines}
  {assign_lines}
  return req;
}}
""",
        encoding="utf-8",
    )
    return src


def _vue_entry(missing_fields: list[dict] | None = None) -> list[dict]:
    return [
        {
            "helper_path": "view.ts::buildCurrentRequest",
            "helper_kind": "vue_function",
            "source_interface": "PayloadShape",
            "missing_fields": missing_fields or [],
        }
    ]


def test_vue_function_all_fields_forwarded(tmp_path, monkeypatch, capsys):
    """Positive: literal + assignment keys together cover the interface → 0 missing."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b", "c"],
        literal_keys=["a"],
        assign_keys=["b", "c"],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(monkeypatch, _vue_entry())
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--report"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out
    assert "Errors:" not in out


def test_vue_function_dropped_field_reported(tmp_path, monkeypatch, capsys):
    """Negative: a field absent from BOTH literal + assignments + undeclared → fresh."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b", "c"],
        literal_keys=["a"],
        assign_keys=["b"],  # `c` dropped
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(monkeypatch, _vue_entry())
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: c" in out
    assert "is not forwarded" in out


def test_vue_function_dropped_field_allow_listed(tmp_path, monkeypatch, capsys):
    """Allow-list: dropped field declared in missing_fields → 0 fresh."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b", "c"],
        literal_keys=["a"],
        assign_keys=["b"],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        _vue_entry(
            [
                {
                    "field": "c",
                    "rationale": "tracked drop, coupled to a broader gap",
                    "remove_by_session": "J-TEST.1",
                }
            ]
        ),
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out


def test_vue_function_scopes_to_returned_accumulator(tmp_path, monkeypatch, capsys):
    """Precision: `params.<key> = ...` on a DIFFERENT accumulator is NOT counted
    as a forwarded `req` key — an interface field only assigned to `params` is
    correctly reported missing (the key advantage over the permissive
    inline_iife Pattern A extractor)."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b", "z"],
        literal_keys=["a"],
        assign_keys=["b"],
        decoy_keys=["z"],  # z assigned to `params`, NOT `req`
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(monkeypatch, _vue_entry())
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: z" in out


def test_vue_function_initial_literal_keys_counted(tmp_path, monkeypatch, capsys):
    """The initial `const req = { ... }` literal keys count even with NO assignments."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b"],
        literal_keys=["a", "b"],
        assign_keys=[],
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(monkeypatch, _vue_entry())
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--report"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "fresh=0" in out


def test_vue_function_ignores_commented_assignment(tmp_path, monkeypatch, capsys):
    """A commented-out forward (`// req.c = ...`) is NOT counted — the F55
    debug-leftover hazard guard (operator comments a forward + forgets it)."""
    _write_vue_function_fixture(
        tmp_path,
        interface_fields=["a", "b", "c"],
        literal_keys=["a"],
        assign_keys=["b"],
        comment_out_keys=["c"],  # `// req.c = src.c;`
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(monkeypatch, _vue_entry())
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "Fresh: c" in out


# ---------------------------------------------------------------------------
# edge / smoke
# ---------------------------------------------------------------------------


def test_unknown_helper_kind_rejected(tmp_path, monkeypatch, capsys):
    """An unknown helper_kind value is a validation error."""
    _write_function_pair(
        tmp_path, interface_fields=["a"], helper_keys=["a"]
    )
    _patch_repo_root(monkeypatch, tmp_path)
    _patch_registry(
        monkeypatch,
        [
            {
                "helper_path": "src.ts::buildPayload",
                "helper_kind": "magic_extractor",  # ⟵ not in {function, inline_iife, composition}
                "source_interface": "PayloadShape",
                "missing_fields": [],
            }
        ],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "unknown helper_kind 'magic_extractor'" in out


def test_empty_helper_path_or_interface_rejected(monkeypatch, capsys):
    """An entry with neither helper_path nor source_interface is rejected."""
    _patch_registry(
        monkeypatch,
        [{"helper_path": "", "source_interface": ""}],
    )
    monkeypatch.setattr(sys, "argv", ["check_wire_helper_completeness.py", "--check"])
    rc = gate.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "empty helper_path or source_interface" in out


# ---------------------------------------------------------------------------
# Live-repo smoke — the real WIRE_HELPER_REGISTRY.yaml passes the gate.
# ---------------------------------------------------------------------------


def test_live_repo_registry_passes_gate():
    """End-to-end: the real on-disk registry + extractor + interface
    pairings produce zero validation errors. Pins the contract for the
    founding 5 helpers (after J-R7.RULE55.6):
      - buildRunRequestPayload (function)
      - guidanceParams (inline_iife)
      - navigationParams (inline_iife)
      - allocationParams (inline_iife)
      - controlParams (composition — XZ-206 closure)
    """
    # Re-import to clear any monkey-patches from earlier tests.
    fresh_gate = importlib.reload(gate)
    registry = fresh_gate.load_registry()
    entries = registry.get("entries") or []
    # The post-J-R7.RULE55.6 registry MUST have ≥ 5 entries.
    assert len(entries) >= 5, (
        f"expected ≥ 5 entries after J-R7.RULE55.6 (XZ-206 closure), got {len(entries)}"
    )
    seen_kinds: set[str] = set()
    for entry in entries:
        helper_path = entry.get("helper_path", "")
        interface_name = entry.get("source_interface", "")
        helper_kind = entry.get("helper_kind", "function")
        interface_source_file = entry.get("interface_source_file", "")
        assert helper_path and interface_name
        assert helper_kind in (
            "function",
            "inline_iife",
            "composition",
            "vue_function",
        ), (
            f"unknown helper_kind '{helper_kind}' — must be "
            f"function/inline_iife/composition/vue_function"
        )
        seen_kinds.add(helper_kind)
        file_path, _, fn_name = helper_path.partition("::")
        source = fresh_gate.REPO_ROOT / file_path
        interface_source = (
            fresh_gate.REPO_ROOT / interface_source_file
            if interface_source_file
            else source
        )
        interface_fields = fresh_gate.extract_ts_interface_fields(
            interface_source, interface_name
        )
        assert interface_fields, (
            f"{helper_path}: interface {interface_name} produced 0 fields "
            f"from {interface_source}"
        )
        if helper_kind == "inline_iife":
            helper_keys = fresh_gate.extract_inline_iife_keys(source, fn_name)
        elif helper_kind == "composition":
            helper_keys = fresh_gate.extract_composition_keys(source, fn_name)
        elif helper_kind == "vue_function":
            helper_keys = fresh_gate.extract_vue_function_keys(source, fn_name)
        else:
            helper_keys = fresh_gate.extract_helper_keys(source, fn_name)
        assert helper_keys, (
            f"{helper_path}: {helper_kind} extractor produced 0 keys"
        )
        missing = interface_fields - helper_keys
        declared = {m.get("field") for m in (entry.get("missing_fields") or [])}
        fresh_missing = missing - declared
        assert not fresh_missing, (
            f"{helper_path}: fresh missing fields {sorted(fresh_missing)}"
        )
    # All 4 helper_kinds must be exercised in the live registry — pins the
    # J-GNC-LIVELAB-WIRE-GUARD founding state (introduced the `vue_function`
    # kind via the buildCurrentRequest entry, on top of the J-R7.RULE55.6
    # `composition` kind from the controlParams entry).
    assert seen_kinds == {
        "function",
        "inline_iife",
        "composition",
        "vue_function",
    }, (
        f"expected live registry to exercise all 4 helper_kinds, "
        f"got {sorted(seen_kinds)}"
    )
