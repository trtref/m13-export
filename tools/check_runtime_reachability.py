#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R7.7.5.24 — Rule #16 Runtime Reachability Invariant CI gate.

Reads `docs/system/UI_RUNTIME_REACH.yaml` and verifies for every entry:

  1. The `ui_location` file path exists in the workspace. When authored
     as `file::symbol`, the symbol must also exist in that UI file; this
     prevents a stale line/path from claiming that a control is visible.
  2. The `runtime_consumer` reference (file:symbol) resolves — i.e.
     the named symbol is actually present at that path. This catches
     the F12 class of bug where a registry entry claims a runtime
     consumer exists but the actual code has drifted (refactored,
     renamed, deleted).
  3. The `e2e_test` reference (if not null) resolves — the test file
     exists AND the named symbol (class / function / describe block)
     is present.
  4. `status` is one of {wired, wired_partial, ui_orphan,
     backend_orphan, removed, planned, design_time_only}. A `removed`
     entry documents a field that was amputated (Rule #15 root-cause
     deletion, e.g. vehicle-stage-motor-ref-id J-R7.31.24); its
     `ui_location` is the sentinel `REMOVED` and is intentionally NOT
     resolved to a file. A `design_time_only` entry (Rule #83) is a
     field intentionally NOT routed to a runtime consumer (design
     documentation retained on the signed YAML).
  5. When `status == 'ui_orphan'`, `mock_debt_id` MUST be set and
     point to an entry in `docs/system/MOCK_DEBT.yaml` (cross-doc
     reference integrity).
  6. When `status == 'wired_partial'`, `mock_debt_id` MUST point to
     the entry tracking the missing portion.

Why this gate matters: Rule #16 (Runtime Reachability) was founded
2026-05-21 after four instances of the F12 fault class (UI option ↔
backend silently dropped between layers). The MOCK_DEBT registry +
UI_RUNTIME_REACH registry give the project a hand-curated paper
trail; without an automated check, the registries drift from reality
silently — exactly the failure mode Rule #16 is supposed to prevent.

Usage:
  python3 tools/check_runtime_reachability.py
  python3 tools/check_runtime_reachability.py --json
  python3 tools/check_runtime_reachability.py --strict      # exit 1 on any issue

Output: zero-issue ⇒ exit 0 + "Rule #16 runtime reachability gate ✅".
        any drift  ⇒ exit 1 + per-issue diagnostic.

@req SR-DSN-RULE16-GATE-001 Rule #16 CI gate
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
UI_REACH_YAML = REPO_ROOT / "docs" / "system" / "UI_RUNTIME_REACH.yaml"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

VALID_STATUSES = frozenset({
    "wired",
    "wired_partial",
    "ui_orphan",
    "backend_orphan",
    # An amputated field (Rule #15 root-cause deletion). The UI + wire
    # are gone by design; ui_location/wire_field are the `REMOVED`
    # sentinel and runtime_consumer/e2e_test are null. mock_debt_id
    # still points at the closure entry for the paper trail.
    "removed",
    # An honest pre-implementation registration (Rule #38). The doc
    # author seeds the entry BEFORE the UI / wire / runtime consumer
    # ships so the consumer surface has a machine-readable record from
    # day one. Used by J-GS.2.7 (gain-table-cell-edit) to register the
    # Stage 3.4b heatmap before J-GS.3.4 lands. Requires `closed_in`
    # to be null + `notes` to name the planned closure session(s).
    "planned",
    # A field that is intentionally design-time only (Rule #83 — Semantic
    # Audience Audit). The wizard collects/persists it for design
    # documentation but it deliberately does NOT flow to a runtime
    # consumer (e.g. the 15-element navigation covariance q/r retained on
    # the signed YAML but never routed to the run-wire, and the estimator
    # `chain` composer with no C++ runner). Founded J-D2.RULE83.1
    # (2026-06-05). A `runtime_consumer` field, if present, is NARRATION
    # explaining WHY it is design-only — it is not resolved as a real
    # consumer (the gate only resolves runtime_consumer for wired /
    # wired_partial). `mock_debt_id` is optional: null when the
    # design-only retention is permanent-by-design, or a pending-runner
    # debt id when a future runtime consumer is planned.
    "design_time_only",
})

# Statuses that represent a fully-resolved, honest end-state. Every other
# valid status (wired_partial / ui_orphan / planned / backend_orphan) is an
# INCOMPLETE-REACH state: honest + MOCK_DEBT-tracked, but not yet fully
# wired. `--strict` elevates the incomplete-reach states to failures so the
# gate can be used as an aspirational "everything reaches runtime" ratchet,
# while the default mode only fails on DRIFT (the registry lying about
# reality — broken refs, invalid status, dangling mock_debt cross-refs).
TERMINAL_STATUSES = frozenset({"wired", "removed", "design_time_only"})
INCOMPLETE_REACH_STATUSES = frozenset(
    VALID_STATUSES - TERMINAL_STATUSES
)


@dataclasses.dataclass
class Issue:
    entry_id: str
    kind: str
    detail: str
    # "error" = drift (the registry lies about reality — always gates the
    # build). "warning" = incomplete-reach (honest + MOCK_DEBT-tracked, not
    # yet fully wired — gates the build only under --strict).
    severity: str = "error"


def _strip_line_anchor(ref: str) -> str:
    """Strip `:<line_number>` or `# comment` suffix from a path-like
    reference so we can resolve the file part alone.
    """
    # Drop ` # comment` first (YAML inline-comment leak).
    if "  #" in ref:
        ref = ref.split("  #", 1)[0]
    # Drop `:<digits>` line anchor.
    return re.sub(r":\d+(\-\d+)?$", "", ref).strip()


def _resolve_path(ref: str) -> Path | None:
    """Return the absolute path the reference points at, or None when
    the file doesn't exist. Accepts `file:line` and `file::symbol`
    forms.
    """
    if not ref:
        return None
    # Handle `module:symbol` forms — strip the symbol/line portion.
    cleaned = _strip_line_anchor(ref)
    # `runtime_consumer` can look like "presets.py:_make_aero +
    # _resolve_effective_fin_location + ..." — take the first token.
    cleaned = cleaned.split(" ", 1)[0].split("+", 1)[0].strip()
    # Some entries use `py_glue/m13_py/server/presets.py:...` — the
    # path is the part before the first `:`.
    if ":" in cleaned:
        cleaned = cleaned.split(":", 1)[0]
    p = (REPO_ROOT / cleaned).resolve()
    return p if p.is_file() else None


_NARRATION_PREFIXES = ("→", "➔", "➞", "↳", "(")


def _split_multi_consumers(ref: str) -> list[str]:
    """Split a `runtime_consumer` / `e2e_test` field into single-line
    chunks. Two authoring styles are accepted:

    1. Legacy single-line "a + b + c":
       ``presets.py:foo + vehicle-yaml.ts (signed YAML) + draftToDesignSpec.ts``

    2. Modern YAML literal block (one reference per line, downstream
       arrows narrating the dataflow):

       .. code-block:: yaml

          runtime_consumer: |
            presets.py:build_simulator
              → _go_len = geometry_override.length_m
              → preset.L_ref (replaces catalog)

       Continuation lines that start with ``→``/``➔``/``➞``/``↳`` or
       ``(`` are narration, not paths — the gate skips them so the
       parser never sees a multi-line string as a path component.

    Each chunk is one (path[:symbol]) reference. Parenthetical
    descriptions inside a single chunk are stripped later by
    :func:`_clean_symbol_token`.

    The newline+narration filter is the Rule #15 root-cause closure for
    the J-R7.32.x bug where multi-line ``runtime_consumer`` blocks were
    concatenated and shoved into ``Path.is_file()``, raising
    ``OSError: File name too long``. See
    ``py_glue/tests/test_check_runtime_reachability.py``
    ``test_parser_*`` group for the regression contract.
    """
    if not ref:
        return []
    chunks: list[str] = []
    for line in ref.splitlines():
        stripped_line = line.strip()
        if not stripped_line:
            continue
        # Narration continuation — skip the whole line, including any
        # ``+`` that may appear inside the narrative prose. Splitting
        # first and filtering second would let `"+ S_ref"` past the
        # narration filter as a bare token.
        if stripped_line.startswith(_NARRATION_PREFIXES):
            continue
        # Legacy single-line "a + b + c" form: split on `+` so each
        # joiner becomes its own chunk.
        for chunk in stripped_line.split("+"):
            stripped = chunk.strip()
            if not stripped:
                continue
            if stripped.startswith(_NARRATION_PREFIXES):
                continue
            chunks.append(stripped)
    return chunks


def _clean_symbol_token(token: str) -> str:
    """Normalise a symbol token: strip parenthetical descriptions,
    Unicode arrows, trailing punctuation. Returns empty string when
    the token is just a line number or pure metadata."""
    # Drop parenthetical descriptions: `_make_aero (WASM)` → `_make_aero`.
    no_paren = re.sub(r"\s*\([^)]*\)\s*", "", token)
    # Replace common pipeline separators with spaces.
    no_arrows = re.sub(r"[→➔➞]", " ", no_paren)
    # Strip pytest class separators and dots — split on whitespace and
    # take the first non-empty piece that isn't pure digits.
    pieces = no_arrows.replace("::", " ").split()
    for piece in pieces:
        piece = piece.strip(".(),")
        if not piece:
            continue
        if piece.isdigit():
            # Pure line-number tokens (e.g. ":1085") aren't symbols.
            continue
        return piece
    return ""


def _expand_brace_groups(token: str) -> list[str]:
    """Expand shell-style ``prefix{a,b,c}suffix`` into
    ``[prefixasuffix, prefixbsuffix, prefixcsuffix]``.

    The registry authors multi-symbol consumers compactly — e.g. the six
    terminal-guidance chart renderers on one canvas component are written
    ``GncLiveComparisonPanel.vue::draw{LosRate,TimeToGo,Zem,Closing,
    MinRange,LosRejections}``. Without expansion the whole brace string
    is treated as a single symbol that never appears verbatim in the
    file, so the gate reports a phantom ``*_symbol_missing`` drift even
    though every ``drawLosRate`` / ``drawTimeToGo`` / … function exists.

    A token with no brace group returns ``[token]`` unchanged. Only one
    brace group per token is supported (the registry never nests them).
    """
    match = re.search(r"\{([^{}]*)\}", token)
    if match is None:
        return [token]
    prefix = token[: match.start()]
    suffix = token[match.end():]
    parts = [p.strip() for p in match.group(1).split(",") if p.strip()]
    if not parts:
        return [prefix + suffix]
    return [f"{prefix}{part}{suffix}" for part in parts]


def _resolve_symbol_in_file(ref: str) -> list[tuple[Path, list[str]]]:
    """Resolve a `runtime_consumer` / `e2e_test` reference into a list
    of (file_path, [symbol_tokens]) tuples.

    Returns:
        [] when no chunk resolves to a real file (the caller should
        treat this as a path-missing failure).
        Otherwise one (file_path, symbol_tokens) tuple per chunk.
        Symbol tokens are cleaned (no parens, no line numbers, no
        empty strings). A tuple with an empty symbol list means "file
        existence only" — the chunk had no symbol portion.
    """
    out: list[tuple[Path, list[str]]] = []
    if not ref:
        return out
    previous_path: Path | None = None
    for chunk in _split_multi_consumers(ref):
        cleaned = chunk.split("  #", 1)[0].strip()
        # Split on first `::` (pytest-style) or `:` (Python/Vue style).
        is_symbol_continuation = cleaned.startswith("::")
        if is_symbol_continuation:
            path_part, symbol_part = "", cleaned[2:]
        elif "::" in cleaned:
            path_part, symbol_part = cleaned.split("::", 1)
        elif ":" in cleaned and not re.search(r"^[A-Za-z]:[\\/]", cleaned):
            path_part, symbol_part = cleaned.split(":", 1)
        else:
            path_part, symbol_part = cleaned, ""
        path_part = path_part.strip()
        # Strip a trailing parenthetical annotation: ``test_x.py (13
        # tests)`` → ``test_x.py``. Registry e2e_test / runtime_consumer
        # blocks often annotate a path with a test count on the same line;
        # the count is narration, not part of the path. Mirrors
        # ``_clean_symbol_token`` which already strips parens from the
        # symbol half (Rule #15 — handle the natural authoring style so
        # the annotation never trips ``Path.is_file()``).
        path_part = re.sub(r"\s*\([^)]*\)\s*$", "", path_part).strip()
        # Rule #13 defensive guard (J-R7.32.x): even with the line-level
        # split above, defend against a future authoring style leaking
        # narration into ``path_part``. Two failure modes a permissive
        # ``Path.is_file()`` exposes are:
        #
        #   * embedded newlines (multi-line literal slipped through), and
        #   * pathologically long strings (>1024 chars) that trip
        #     ``OSError: File name too long`` on Linux ext4/btrfs.
        #
        # We bail out cleanly here so the caller's
        # ``runtime_consumer_path_missing`` branch reports the entry
        # rather than the script crashing.
        if "\n" in path_part or len(path_part) > 1024:
            continue
        p = previous_path if is_symbol_continuation else (REPO_ROOT / path_part).resolve()
        if p is None:
            continue
        if not p.is_file():
            # Skip chunks whose file doesn't exist — they're handled
            # by `runtime_consumer_path_missing` at the caller.
            continue
        previous_path = p
        # Sub-symbols may be separated by `→`, `+` (already split
        # above), `::` (pytest-nested), or `.` (method access).
        raw_tokens = re.split(r"[+:]+|→|➔|➞", symbol_part)
        cleaned_tokens = []
        for t in raw_tokens:
            # Expand `draw{A,B,C}` compact multi-symbol notation before
            # cleaning so each `drawA` / `drawB` / `drawC` is verified
            # individually (Rule #15 root-cause for the brace-notation
            # phantom-drift false positives).
            for expanded in _expand_brace_groups(t):
                cleaned_token = _clean_symbol_token(expanded)
                if cleaned_token:
                    cleaned_tokens.append(cleaned_token)
        out.append((p, cleaned_tokens))
    return out


def _file_contains_symbol(path: Path, symbol: str) -> bool:
    """Cheap text scan — does `path` mention `symbol`? Symbol can be
    a function name, class name, describe block, etc. We avoid AST
    parsing because the registry references Python, TypeScript, Vue
    SFC, and YAML — text-grep is the lowest common denominator.

    Dotted notation handling: when the registry says
    `StagePreset.canard_geom` we accept either the full dotted form,
    the class only, or the field only. This matches the operator's
    intuitive reading ("the canard_geom slot on StagePreset") without
    forcing the source to spell out a Python attribute-access
    expression that may not appear verbatim in the dataclass body.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    # Strip line anchors (e.g. `addStage()` → `addStage`).
    plain = symbol.rstrip("()").strip()
    if not plain:
        return True  # no symbol to check — file existence is enough
    if plain in text:
        return True
    # Dotted reference: `Class.field` — accept either Class or field.
    if "." in plain:
        for part in plain.split("."):
            part = part.strip()
            if part and part in text:
                return True
    return False


def _load_mock_debt_ids() -> set[str]:
    if not MOCK_DEBT_YAML.is_file():
        return set()
    try:
        raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    except ValueError as exc:
        # Rule #13 fail-loud: an unparseable MOCK_DEBT.yaml must NOT be
        # silently treated as "zero known debt ids". The silent empty-set
        # fallback masked the real fault (a stray `: ` in a plain
        # multi-line scalar broke the whole file) behind a misleading
        # `mock_debt_id_not_found` on EVERY entry that referenced a real
        # id — 10 phantom drifts for one syntax error. Exit 2 (config
        # error), distinct from drift's exit 1, with the YAML line number.
        print(
            f"ERROR: {MOCK_DEBT_YAML} is not valid YAML — fix the syntax "
            f"error below before the runtime-reachability gate can verify "
            f"mock_debt_id cross-references:\n  {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2)
    except OSError as exc:
        print(f"ERROR: cannot read {MOCK_DEBT_YAML}: {exc}", file=sys.stderr)
        raise SystemExit(2)
    out: set[str] = set()
    if not isinstance(raw, dict):
        return out
    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        return out
    for entry in entries:
        if isinstance(entry, dict) and "id" in entry:
            out.add(str(entry["id"]))
    return out


# ---------------------------------------------------------------------------
# Main audit
# ---------------------------------------------------------------------------
def audit_entries(entries: Iterable[dict]) -> list[Issue]:
    issues: list[Issue] = []
    known_debt_ids = _load_mock_debt_ids()

    for entry in entries:
        if not isinstance(entry, dict):
            issues.append(Issue("(non-dict)", "shape", "entry is not a mapping"))
            continue
        eid = str(entry.get("id") or "(missing-id)")

        # ── status validity ────────────────────────────────────────────
        status = entry.get("status")
        if status not in VALID_STATUSES:
            issues.append(Issue(eid, "status_invalid", (
                f"status={status!r} not in {sorted(VALID_STATUSES)}"
            )))

        # ── ui_location resolves ───────────────────────────────────────
        # A `removed` entry documents an amputated field — its ui_location
        # is the sentinel `REMOVED` (the UI no longer exists), so file
        # resolution is skipped: the field is gone by design (Rule #15
        # deletion), not a drift the gate should flag.
        ui_ref = entry.get("ui_location")
        if ui_ref and status != "removed":
            ui_ref_text = str(ui_ref)
            ui_path = _resolve_path(ui_ref_text)
            if ui_path is None:
                issues.append(Issue(eid, "ui_location_missing", (
                    f"ui_location {ui_ref!r} does not resolve to a file"
                )))
            elif "::" in ui_ref_text:
                # Exact UI proof is opt-in for legacy compatibility. New or
                # corrected wired entries should use ``file::symbol`` rather
                # than a stale line anchor. Every symbol after ``::`` is
                # searched in the rendered source file.
                ui_resolved = _resolve_symbol_in_file(ui_ref_text)
                if not ui_resolved:
                    issues.append(Issue(eid, "ui_location_missing", (
                        f"ui_location file does not exist: {ui_ref_text}"
                    )))
                else:
                    for resolved_path, ui_symbols in ui_resolved:
                        for sym in ui_symbols:
                            if not _file_contains_symbol(resolved_path, sym):
                                issues.append(Issue(
                                    eid, "ui_location_symbol_missing",
                                    f"ui_location {resolved_path.name!r} does "
                                    f"not contain UI symbol {sym!r}",
                                ))

        # ── runtime_consumer resolves (for wired / wired_partial) ──────
        rc_ref = entry.get("runtime_consumer")
        if status in ("wired", "wired_partial"):
            if not rc_ref:
                issues.append(Issue(eid, "runtime_consumer_missing", (
                    f"status={status} requires runtime_consumer"
                )))
            else:
                rc_resolved = _resolve_symbol_in_file(str(rc_ref))
                if not rc_resolved:
                    issues.append(Issue(eid, "runtime_consumer_path_missing", (
                        f"runtime_consumer file(s) do not exist: {rc_ref}"
                    )))
                else:
                    for rc_path, rc_symbols in rc_resolved:
                        for sym in rc_symbols:
                            if not _file_contains_symbol(rc_path, sym):
                                issues.append(Issue(
                                    eid, "runtime_consumer_symbol_missing",
                                    f"runtime_consumer {rc_path.name!r} does "
                                    f"not contain symbol {sym!r}",
                                ))

        # ── e2e_test resolves (when not null) ──────────────────────────
        e2e_ref = entry.get("e2e_test")
        if e2e_ref:
            e2e_resolved = _resolve_symbol_in_file(str(e2e_ref))
            if not e2e_resolved:
                issues.append(Issue(eid, "e2e_test_path_missing", (
                    f"e2e_test file(s) do not exist: {e2e_ref}"
                )))
            else:
                for e2e_path, e2e_symbols in e2e_resolved:
                    for sym in e2e_symbols:
                        if not _file_contains_symbol(e2e_path, sym):
                            issues.append(Issue(
                                eid, "e2e_test_symbol_missing",
                                f"e2e_test {e2e_path.name!r} does not contain "
                                f"symbol {sym!r}",
                            ))

        # ── mock_debt_id cross-doc reference ───────────────────────────
        debt = entry.get("mock_debt_id")
        if status == "ui_orphan" and not debt:
            issues.append(Issue(eid, "mock_debt_id_missing", (
                "status='ui_orphan' requires mock_debt_id pointing to "
                "MOCK_DEBT.yaml"
            )))
        if status == "wired_partial" and not debt:
            issues.append(Issue(eid, "mock_debt_id_missing_partial", (
                "status='wired_partial' requires mock_debt_id pointing to "
                "the MOCK_DEBT entry tracking the missing portion"
            )))
        if debt and debt not in known_debt_ids:
            issues.append(Issue(eid, "mock_debt_id_not_found", (
                f"mock_debt_id={debt!r} does not appear in "
                f"docs/system/MOCK_DEBT.yaml entries"
            )))

    return issues


def untracked_incomplete_reach(
    entries: Iterable[dict], known_debt_ids: set[str]
) -> list[Issue]:
    """Strict-mode warnings (J-CPG Phase 5 "tracked-or-bust", 2026-06-21).

    An incomplete-reach entry (wired_partial / ui_orphan / backend_orphan /
    planned) is an honest, STABLE deferral iff it carries a valid MOCK_DEBT
    tracker (Rule #16 option-c: register + track). Those PASS --strict.

    Only UNTRACKED incomplete-reach is returned here as a severity="warning"
    issue — an entry with no ``mock_debt_id`` (or one that does not resolve in
    MOCK_DEBT.yaml) is an incomplete reach nobody is accountable for closing,
    so --strict fails on it. Note that ``ui_orphan`` / ``wired_partial`` without
    a tracker already fail the DEFAULT gate (``mock_debt_id_missing*``); this
    function additionally catches ``backend_orphan`` / ``planned`` whose tracker
    the default gate does not require.
    """
    out: list[Issue] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("status") not in INCOMPLETE_REACH_STATUSES:
            continue
        debt = entry.get("mock_debt_id")
        if bool(debt) and str(debt) in known_debt_ids:
            continue  # honestly tracked → stable deferral, passes --strict
        out.append(Issue(
            entry_id=str(entry.get("id") or "(missing-id)"),
            kind="untracked_incomplete_reach",
            detail=(
                f"status={entry.get('status')} is incomplete-reach with no "
                f"valid MOCK_DEBT tracker (mock_debt_id={debt!r}) — add a "
                f"MOCK_DEBT entry or reclassify (Rule #16 option-c)"
            ),
            severity="warning",
        ))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true",
        help="emit a JSON drift report",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help=(
            "additionally fail on UNTRACKED incomplete-reach entries — a "
            "wired_partial / ui_orphan / planned / backend_orphan entry with "
            "no valid MOCK_DEBT tracker (Rule #16 option-c: every incomplete "
            "reach must be honestly registered). Tracked incomplete-reach "
            "entries are stable honest deferrals and PASS strict. Default "
            "mode fails only on DRIFT (broken refs / invalid status / "
            "dangling mock_debt)."
        ),
    )
    args = parser.parse_args()

    if not UI_REACH_YAML.is_file():
        print(
            f"ERROR: registry not found at {UI_REACH_YAML}",
            file=sys.stderr,
        )
        return 2
    raw = yaml.safe_load(UI_REACH_YAML.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        print(
            f"ERROR: {UI_REACH_YAML} top-level must be a mapping",
            file=sys.stderr,
        )
        return 2
    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        print(
            f"ERROR: {UI_REACH_YAML} `entries` must be a list",
            file=sys.stderr,
        )
        return 2

    # `audit_entries` returns DRIFT only (severity="error"). Incomplete-reach
    # warnings (severity="warning") gate the build only under --strict.
    errors = audit_entries(entries)
    known_debt_ids = _load_mock_debt_ids()
    warnings = untracked_incomplete_reach(entries, known_debt_ids)

    # The JSON contract is a flat list of Issue dicts (each now carries a
    # `severity`). In --strict mode the warnings are appended so consumers
    # see the full picture; default mode emits drift only.
    emitted = errors + (warnings if args.strict else [])

    if args.json:
        print(json.dumps([dataclasses.asdict(i) for i in emitted], indent=2))
    else:
        if not errors:
            print("Rule #16 runtime reachability gate ✅ — no drift detected.")
            print(f"  entries checked: {len(entries)}")
        else:
            print(f"Rule #16 runtime reachability drift: {len(errors)} issue(s)")
            for i in errors:
                print(f"  - [{i.entry_id}] {i.kind}: {i.detail}")
        if args.strict and warnings:
            print(
                f"\n--strict: {len(warnings)} UNTRACKED incomplete-reach "
                f"entry(ies) (incomplete reach with no MOCK_DEBT tracker — "
                f"add a tracker or reclassify per Rule #16 option-c):"
            )
            for w in warnings:
                print(f"  - [{w.entry_id}] {w.detail}")
        elif args.strict:
            print(
                "\n--strict: ✅ every incomplete-reach entry carries a valid "
                "MOCK_DEBT tracker (Rule #16 option-c honest registration)."
            )

    return 1 if (errors or (args.strict and warnings)) else 0


if __name__ == "__main__":
    sys.exit(main())
