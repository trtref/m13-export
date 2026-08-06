#!/usr/bin/env python3
"""check_no_silent_except.py — Rule #13 / J-R7.7.2 CI gate.

Bans silent exception swallowing on DAL >= B paths in the JIHAD server
and toolchain code. Companion of ``tools/check_no_inverse_in_nav.py``
(J-R7.6.1) — same exit-code contract, same waiver pattern.

Pattern banned (the F9 fault class):

    try:
        do_critical_thing()
    except Exception:
        pass                       # ← silent swallow

The 2026-05-19 silent firmware-build hazard in ``burn.py:675-676`` was
exactly this shape: ``_resolve_mission_sources`` could raise any of
``ImportError`` / ``YAMLError`` / ``KeyError`` and the build would
*silently* fall back to the full-library path, leaking ``design_only``
TUs into the firmware while marking ``status=SUCCESS, mock=False``.

Detection (AST-based, not regex — far fewer false positives):

The tool walks every ``try`` statement in scope. For each ``except``
handler that catches **broad** exceptions (bare ``except:`` OR
``except Exception:`` and friends) **without** specifying a narrow
class, the handler body is classified:

    fail_loud   — body contains at least one of:
                    * ``raise`` (any form)
                    * Call to a function/attribute whose name matches
                      a fail-loud signal (``*audit*``, ``log.error``,
                      ``log.exception``, ``HTTPException``, …)
                    * Assignment to ``*.status`` whose value mentions
                      a FAILED-ish constant
                  → ALLOWED.
    silent      — body is one of:
                    * just ``pass`` / ``...`` / ``continue``
                    * just a ``return`` (with or without value)
                    * just an ``Assign`` whose RHS is a literal None /
                      False / empty container (a "lying default")
                    * any sequence ending without a fail-loud signal
                  → REJECTED.

Allowed escape hatches:

    1. Catch a specific exception class (anything other than the four
       broad markers below).  The tool never flags those — the author
       made a deliberate decision about *which* failure mode to handle.
    2. Inline waiver comment on the ``except`` line:
           except Exception:  # allow-silent-except: <reason> (J-X.Y.Z)
    3. The enclosing function name is ``__init__`` / ``__post_init__``
       / ``__del__`` (Pydantic / dataclass / GC paths where raising is
       worse than silencing).
    4. Module path matches one of the design-only / test exclusions
       (``tests/``, ``conftest.py``, ``tools/<analysis>_runner.py``).

Exit codes:

    0   no offending sites found.
    1   one or more silent ``except`` handlers discovered.
    2   usage error (bad CLI / missing directory).

Usage:

    python3 tools/check_no_silent_except.py             # check default scope
    python3 tools/check_no_silent_except.py --report    # list all hits without failing
    python3 tools/check_no_silent_except.py --scope server   # only py_glue/m13_py/server
    python3 tools/check_no_silent_except.py --scope tools    # only tools/
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Names that mean "catch everything". A handler that lists ANY of these
# without also listing a specific subclass is "broad" and subject to
# the silence test.
_BROAD_EXCEPTION_NAMES = frozenset({
    "Exception",
    "BaseException",
    # bare except: (no class at all) is also broad — handled separately.
})

# Function names whose body bypasses the check entirely. Raising in
# these contexts is worse than silencing (e.g. dataclass post-init
# would propagate to any caller constructing the dataclass — pyramid
# of failure).
_BYPASS_FUNCTION_NAMES = frozenset({
    "__init__",
    "__post_init__",
    "__del__",
    "__exit__",
})

# Substring matches in Call/Attribute names that count as "fail-loud
# signal". A handler whose body contains at least one of these is
# considered to propagate the failure.
_FAIL_LOUD_NAME_HINTS = (
    "audit",          # _audit_burn, audit_log, audit.append_internal
    "raise",          # explicit re-raise (covered by raise stmt anyway)
    "httpexception",  # raise HTTPException(...)
    "loud",           # any custom *_loud helpers
    "alert",
    "_publish",       # SSE failure publication (burn.py uses this)
    "log.exception",  # logger.exception("...")
    "log.error",
    "logger.exception",
    "logger.error",
    "logger.critical",
    "exception(",     # logger.exception
    "error(",         # logger.error
    "critical(",      # logger.critical
    "fatal(",
)

# RHS constants/values that mark an Assign as a "lying default".
# We keep this list short — only the silent-fallback shapes the F9
# audit actually saw in the wild.
_LYING_DEFAULT_VALUES = frozenset({"None", "False", "[]", "{}", "()"})

# Scopes (relative to repo root). Each entry is a directory whose .py
# files are scanned. Test directories are pruned during walking.
_DEFAULT_SCOPE_SERVER: Sequence[str] = (
    "py_glue/m13_py/server",
)
_DEFAULT_SCOPE_TOOLS: Sequence[str] = (
    "tools",
)

# Directory / file exclusions inside the scopes. Every file whose
# relative path matches one of these substrings is skipped.
_EXCLUDE_PATH_HINTS = (
    "/tests/",
    "/__pycache__/",
    "/test_",                # any test_*.py file inside tools/
    "_runner.py",            # design-only analysis runners (per AGENTS.md)
    "conftest.py",
    "/build/",
    "/_deps/",
    "/.venv/",
)

_WAIVER_TOKEN = "allow-silent-except"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    path: Path
    lineno: int
    col: int
    enclosing: str            # function or class name surrounding the try
    handler_repr: str         # "except Exception" / "except:" + extras
    severity: str             # "definite" (CI fail) | "probable" (--strict only)
    body_summary: str         # short description of the silent body


def _exception_name(node: Optional[ast.expr]) -> Optional[str]:
    """Return the human-readable name of an exception expression, or
    ``None`` if the type is too dynamic to classify (e.g. tuple / call
    / subscript). Bare ``except:`` returns the sentinel ``"<bare>"``.
    """
    if node is None:
        return "<bare>"
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Tuple):
        # except (Exception, RuntimeError): is broad iff every element is broad.
        names = [_exception_name(e) for e in node.elts]
        if any(n in _BROAD_EXCEPTION_NAMES for n in names if n):
            return "Exception"  # treat as broad
        return ",".join(n or "<dyn>" for n in names)
    return None  # too dynamic — be conservative, treat as not-broad


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    name = _exception_name(handler.type)
    return name in _BROAD_EXCEPTION_NAMES or name == "<bare>"


def _mentions_error_status(text: str) -> bool:
    """Return True iff the rendered text contains an error/fail-status
    constant (case-insensitive). Used to recognise return values that
    encode the failure mode (e.g. ``ProbeReport(status=ERROR, ...)`` or
    ``SuiteStatus.FAILED``) so the tool doesn't flag the canonical
    typed-error-return pattern as silent.
    """
    upper = text.upper()
    return any(
        tag in upper
        for tag in ("FAILED", "FAIL", "ERROR", "ABORT", "REJECT", "CRASH",
                    "INVALID", "MISSING", "UNAVAILABLE")
    )


def _has_fail_loud_signal(body: Iterable[ast.stmt]) -> bool:
    """Walk the handler body and return True iff at least one statement
    propagates the failure (raise, audit call, status mutation, or a
    typed error return).
    """
    for stmt in body:
        for node in ast.walk(stmt):
            # 1. explicit re-raise / raise of new exception
            if isinstance(node, ast.Raise):
                return True
            # 2. audit / log / publish / HTTPException calls
            if isinstance(node, ast.Call):
                callee = ast.unparse(node.func).lower()
                if any(hint in callee for hint in _FAIL_LOUD_NAME_HINTS):
                    return True
            # 3. assignment to *.status (e.g. job.record.status = FAILED)
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if (
                        isinstance(tgt, ast.Attribute)
                        and tgt.attr == "status"
                    ):
                        rhs_text = ast.unparse(node.value)
                        if _mentions_error_status(rhs_text):
                            return True
                # 4. typed-error-return preparation: assigning to a name
                #    whose RHS constructs a report/error/result with an
                #    error status field. e.g.:
                #      report = ProbeReport(status=ProbeStatus.ERROR, ...)
                if isinstance(node.value, ast.Call):
                    rhs_text = ast.unparse(node.value)
                    if _mentions_error_status(rhs_text):
                        return True
            # 5. typed-error-return: `return Foo(status=ERROR, ...)` or
            #    `return ProbeReport(... code='PROBE_CRASH' ...)`. The
            #    function signals failure via the returned value's
            #    shape — the caller (typed) cannot mistake it for
            #    success. This is the canonical Rule #13 "audit + FAIL"
            #    pattern when expressed as a return rather than a
            #    side-effect.
            if isinstance(node, ast.Return) and node.value is not None:
                rhs_text = ast.unparse(node.value)
                if _mentions_error_status(rhs_text):
                    return True
    return False


# J-R7.SIGNING-KEY-FAILLOUD (2026-06-03) coverage-gap closure.
#
# The pre-fix gate considered `logger.exception(...)` a sufficient
# fail-loud signal — but the AGENTS Rule #13 spec explicitly bans
# "log-only + continue" patterns:
#
#     try: do_thing()
#     except Exception as e:
#         logger.warning(f"failed: {e}")
#         # الكود يُكمِل ← مَمنوع
#
# The hw_build.py:130 founding instance had EXACTLY this shape:
#
#     except Exception:
#         logger.exception("signing key load failed")
#         return None
#
# `logger.exception(...)` tripped the fail-loud signal → handler
# allowed → the F9-revival pattern slipped through. This helper closes
# the gap: it flags handlers whose body is `[log-loud, ..., lying-
# default-return]` — the log went to a file, but the caller sees the
# same None it would have seen on the legitimate "no key" path.

def _last_stmt(body: Sequence[ast.stmt]) -> Optional[ast.stmt]:
    """Return the last executable statement, ignoring trailing
    docstring-style expressions."""
    for stmt in reversed(body):
        return stmt
    return None


def _is_lying_default_return(stmt: ast.stmt) -> bool:
    """True iff `stmt` is a `return` (no value, or a value that the
    caller cannot distinguish from a legitimate-empty success).
    Mirrors the singletons in `_LYING_DEFAULT_VALUES` plus a bare
    `return`."""
    if not isinstance(stmt, ast.Return):
        return False
    if stmt.value is None:
        return True  # bare `return` — same shape as None
    rhs = ast.unparse(stmt.value)
    return rhs in _LYING_DEFAULT_VALUES


def _is_log_only_with_lying_default(body: Sequence[ast.stmt]) -> bool:
    """The F9-revival pattern: the handler logs the exception but
    terminates with a lying-default return that hides the failure
    from the caller.

    True iff:
      * the body contains at least one `log.*` / `logger.*` call, AND
      * NONE of the statements is a `raise` (an explicit re-raise
        propagates the failure regardless of the trailing return), AND
      * the FINAL executable statement is a lying-default return
        (no value / None / False / empty container).

    A typed-error return (`return Foo(status=FAILED)`) is NOT lying —
    `_mentions_error_status` is the existing canonical detector and
    it's checked by `_has_fail_loud_signal` already, so we deliberately
    don't reproduce that logic here.
    """
    has_log = False
    has_raise = False
    for stmt in body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Raise):
                has_raise = True
            if isinstance(node, ast.Call):
                callee = ast.unparse(node.func).lower()
                # Narrower than the fail-loud hints — only log-family
                # signals count for THIS check (audit calls are
                # state-mutating + acceptable).
                if any(
                    hint in callee
                    for hint in (
                        "log.exception", "log.error", "log.warning",
                        "log.critical", "logger.exception", "logger.error",
                        "logger.warning", "logger.critical",
                    )
                ):
                    has_log = True
    if not has_log or has_raise:
        return False
    last = _last_stmt(body)
    if last is None:
        return False
    return _is_lying_default_return(last)


def _classify_silent_body(body: Sequence[ast.stmt]) -> tuple[str, str]:
    """Return ``(severity, summary)`` for a handler body that already
    failed the fail-loud check.

    Severity tiers:

    ``"definite"`` — the F9 pattern verbatim. CI should fail (strict
    mode flags these by default). Body is exactly one of:
        * ``pass``
        * ``...`` (ellipsis expression)
        * ``continue``
        * ``return`` with no value or with a literal None/False/empty
        * a single Assign whose RHS is a literal None/False/empty
          (the "lying default" shape from the burn.py audit)

    ``"probable"`` — broad-except + no fail-loud signal, but the body
    does *something* (non-trivial assigns / calls / typed returns
    without an error tag). Often legitimate (optional native imports,
    streaming endpoints that intentionally swallow per-message
    failures), but a human must confirm. Surfaced in ``--report`` /
    ``--strict`` modes only.
    """
    # Single-statement F9 patterns.
    if len(body) == 1:
        only = body[0]
        if isinstance(only, ast.Pass):
            return ("definite", "single `pass`")
        if (
            isinstance(only, ast.Expr)
            and isinstance(only.value, ast.Constant)
            and only.value.value is ...
        ):
            return ("definite", "single `...`")
        if isinstance(only, ast.Continue):
            return ("definite", "single `continue`")
        if isinstance(only, ast.Return):
            if only.value is None:
                return ("definite", "bare `return`")
            rhs = ast.unparse(only.value).strip()
            if rhs in _LYING_DEFAULT_VALUES:
                return ("definite", f"lying default return: `return {rhs}`")
            return ("probable", f"return {rhs}")
        if isinstance(only, ast.Assign):
            rhs = ast.unparse(only.value).strip()
            if rhs in _LYING_DEFAULT_VALUES:
                return ("definite", f"lying default: {ast.unparse(only)}")
            return ("probable", f"single assign: {ast.unparse(only)}")
    return (
        "probable",
        "no fail-loud signal in body (no raise / audit / status=FAIL)",
    )


def _waiver_on_line(source_lines: Sequence[str], lineno: int) -> bool:
    """Check whether the waiver token is on the ``except`` line itself."""
    if 1 <= lineno <= len(source_lines):
        return _WAIVER_TOKEN in source_lines[lineno - 1]
    return False


def _enclosing_name(stack: Sequence[ast.AST]) -> str:
    """Walk back through the AST stack to find the closest function /
    class / module name. Returns ``"<module>"`` for top-level code."""
    for frame in reversed(stack):
        if isinstance(frame, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return frame.name
        if isinstance(frame, ast.ClassDef):
            return frame.name
    return "<module>"


def _enclosing_function(stack: Sequence[ast.AST]) -> Optional[str]:
    """Walk back through the AST stack and return the closest function
    name (or ``None`` if outside any function)."""
    for frame in reversed(stack):
        if isinstance(frame, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return frame.name
    return None


def _scan_module(path: Path) -> List[Hit]:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    source_lines = source.splitlines()
    hits: List[Hit] = []

    # Manual walk so we can keep an ancestor stack. ``ast.walk`` flattens
    # the tree, which would lose the enclosing-function context we need
    # for the bypass rule.
    stack: List[ast.AST] = []

    def visit(node: ast.AST) -> None:
        stack.append(node)
        try:
            if isinstance(node, (ast.Try, getattr(ast, "TryStar", ast.Try))):
                for handler in node.handlers:
                    if not _is_broad_handler(handler):
                        continue
                    # J-R7.SIGNING-KEY-FAILLOUD coverage-gap closure:
                    # the F9-revival pattern (`logger.exception(...)` +
                    # `return None`) tripped the fail-loud signal pre-
                    # fix even though the caller couldn't distinguish
                    # the log-only fallback from a legitimate-empty
                    # return. We CHECK this specific anti-pattern
                    # BEFORE the broader fail-loud allowance — the
                    # spec bans "log-only" explicitly (AGENTS Rule #13
                    # "❌ النَمَط 3: log-only (يُكمِل كَأَنّ شَيئاً لَم يَحدُث)").
                    if _is_log_only_with_lying_default(handler.body):
                        if not _waiver_on_line(source_lines, handler.lineno):
                            hits.append(Hit(
                                path=path,
                                lineno=handler.lineno,
                                col=handler.col_offset,
                                enclosing=_enclosing_name(stack),
                                handler_repr=(
                                    f"except {_exception_name(handler.type) or '<bare>'}"
                                ),
                                severity="definite",
                                body_summary=(
                                    "log-only + lying-default return "
                                    "(F9 revival: caller sees `None`/"
                                    "`False`/empty same as the legitimate "
                                    "path; the log entry is invisible to the "
                                    "API caller). Replace with `raise <Typed"
                                    "Error>(...)` so the operator sees the "
                                    "actual diagnostic, not the misleading "
                                    "fall-through message."
                                ),
                            ))
                        continue
                    if _has_fail_loud_signal(handler.body):
                        continue
                    if _waiver_on_line(source_lines, handler.lineno):
                        continue
                    enclosing_fn = _enclosing_function(stack)
                    if enclosing_fn in _BYPASS_FUNCTION_NAMES:
                        continue
                    severity, summary = _classify_silent_body(handler.body)
                    hits.append(Hit(
                        path=path,
                        lineno=handler.lineno,
                        col=handler.col_offset,
                        enclosing=_enclosing_name(stack),
                        handler_repr=(
                            f"except {_exception_name(handler.type) or '<dyn>'}"
                            + (f" as {handler.name}" if handler.name else "")
                            + ":"
                        ),
                        severity=severity,
                        body_summary=summary,
                    ))
            for child in ast.iter_child_nodes(node):
                visit(child)
        finally:
            stack.pop()

    visit(tree)
    return hits


def _is_excluded(path: Path, repo_root: Path) -> bool:
    rel = "/" + str(path.relative_to(repo_root)) + "/"
    return any(hint in rel for hint in _EXCLUDE_PATH_HINTS)


def _iter_scope(repo_root: Path, scope_dirs: Sequence[str]) -> Iterable[Path]:
    for scope in scope_dirs:
        base = repo_root / scope
        if not base.is_dir():
            continue
        for py in sorted(base.rglob("*.py")):
            if _is_excluded(py, repo_root):
                continue
            yield py


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--scope",
        choices=("server", "tools", "all"),
        default="all",
        help="Which directory family to scan (default: all).",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print all hits (definite + probable) and exit 0 (audit mode).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Fail CI on `probable` hits too (broad-except + no fail-loud "
            "signal but body does something non-trivial). Off by default "
            "\u2014 the `definite` F9 patterns alone gate CI."
        ),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (defaults to parent of this script's dir).",
    )
    args = parser.parse_args(argv)

    if args.scope == "server":
        scope_dirs = list(_DEFAULT_SCOPE_SERVER)
    elif args.scope == "tools":
        scope_dirs = list(_DEFAULT_SCOPE_TOOLS)
    else:
        scope_dirs = list(_DEFAULT_SCOPE_SERVER) + list(_DEFAULT_SCOPE_TOOLS)

    # Validate at least one scope dir exists.
    valid = [d for d in scope_dirs if (args.repo_root / d).is_dir()]
    if not valid:
        print(
            f"error: no valid scope directories under {args.repo_root}: "
            f"{scope_dirs}",
            file=sys.stderr,
        )
        return 2

    all_hits: List[Hit] = []
    for path in _iter_scope(args.repo_root, valid):
        all_hits.extend(_scan_module(path))

    # Sort by (severity rank, path, line) so `definite` always lands
    # at the top of the output, regardless of file order.
    _SEV_RANK = {"definite": 0, "probable": 1}
    all_hits.sort(key=lambda h: (
        _SEV_RANK.get(h.severity, 99), str(h.path), h.lineno))

    definite_hits = [h for h in all_hits if h.severity == "definite"]
    probable_hits = [h for h in all_hits if h.severity == "probable"]

    # Decide which subset triggers a non-zero exit.
    if args.report:
        offending: List[Hit] = []   # nothing fails CI in report mode
        shown = all_hits
    elif args.strict:
        offending = list(all_hits)
        shown = all_hits
    else:
        offending = definite_hits
        shown = definite_hits

    if not shown:
        print(
            "OK: no silent broad-except handlers (definite F9 patterns) in "
            + ", ".join(valid)
        )
        if probable_hits and not args.strict:
            print(
                f"      ({len(probable_hits)} `probable` hit(s) hidden "
                "\u2014 run with --strict or --report to see them.)"
            )
        return 0

    if args.report:
        print(
            f"REPORT: {len(definite_hits)} definite + "
            f"{len(probable_hits)} probable broad-except hit(s) "
            f"in {len(valid)} scope dir(s):"
        )
    else:
        print(
            "FAIL: Rule #13 (J-R7.7.2) bans silent broad-except handlers "
            "on DAL \u2265 B paths.",
            file=sys.stderr,
        )
        print(
            "      Replace ``except Exception: pass`` (and friends) with "
            "one of:",
            file=sys.stderr,
        )
        print(
            "        1. ``except SpecificError: raise HTTPException(...)``",
            file=sys.stderr,
        )
        print(
            "        2. ``except Exception as e: audit_log(...); status=FAILED; return``",
            file=sys.stderr,
        )
        print(
            "        3. ``except SpecificError: ... # allow-silent-except: <reason> (J-X.Y.Z)``",
            file=sys.stderr,
        )
        print(
            "      See ``AGENTS.md`` Rule #13 + ``burn.py:727-752`` "
            "for the canonical fix pattern.",
            file=sys.stderr,
        )
        print("", file=sys.stderr)

    out = sys.stdout if args.report else sys.stderr
    for hit in shown:
        rel = hit.path.relative_to(args.repo_root)
        sev_tag = f"[{hit.severity}]".ljust(11)
        print(
            f"  {sev_tag} {rel}:{hit.lineno}:{hit.col}  {hit.handler_repr}"
            f"  in {hit.enclosing}()"
            f"  \u2192 {hit.body_summary}",
            file=out,
        )
    print("", file=out)

    if args.report:
        print(
            f"REPORT: {len(shown)} hit(s) shown \u2014 non-fatal audit mode."
        )
        return 0

    sev_label = "strict (definite + probable)" if args.strict else "definite only"
    print(
        f"      Found {len(offending)} offending handler(s) [{sev_label}].",
        file=sys.stderr,
    )
    if not args.strict and probable_hits:
        print(
            f"      ({len(probable_hits)} additional `probable` hit(s) "
            "available via --strict.)",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
