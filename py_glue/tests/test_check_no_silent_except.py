"""Unit tests for ``tools/check_no_silent_except.py`` — the Rule #13 CI gate.

The CI gate's contract is what we lock here:

  * Bare ``except Exception: pass`` is **definite** (CI fails).
  * Body classified as ``probable`` requires ``--strict`` to fail CI.
  * Specific exceptions (``except ImportError: pass``) are NOT flagged.
  * Inline waiver comment (``# allow-silent-except: <reason>``) suppresses.
  * Bypass functions (``__init__``, ``__post_init__``, ``__del__``,
    ``__exit__``) are exempt because raising in them is worse than
    silencing.
  * Typed error returns (``return ProbeReport(status=ERROR, ...)``) are
    fail-loud — the failure is encoded in the typed return value.
  * Test directories / ``conftest.py`` / ``*_runner.py`` design-only
    helpers are excluded from the scope.

These tests use AST parsing on synthetic source strings, no binding
build required. They sit alongside ``test_burn.py`` so the same
pytest run covers both the live fix (J-R7.7.1) and the gate that
prevents regression (J-R7.7.2).

@req SR-RULE13-FAILLOUD-001
"""
from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Load the tool module without depending on the rest of the project.
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_no_silent_except.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "_check_no_silent_except", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_no_silent_except", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _scan_source(tmp_path: Path, src: str, name: str = "fixture.py"):
    """Write *src* to a temp file and run the scanner. Returns the list
    of Hit objects."""
    p = tmp_path / name
    p.write_text(textwrap.dedent(src), encoding="utf-8")
    return _tool._scan_module(p)


def _hit_severities(hits) -> list[str]:
    return [h.severity for h in hits]


def _hit_summaries(hits) -> list[str]:
    return [h.body_summary for h in hits]


# ---------------------------------------------------------------------------
# 1. Definite F9 patterns — must always be flagged
# ---------------------------------------------------------------------------
class TestDefiniteF9Patterns:
    def test_except_exception_pass_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                do_thing()
            except Exception:
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"
        assert "single `pass`" in hits[0].body_summary

    def test_bare_except_pass_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                do_thing()
            except:
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"

    def test_except_exception_continue_is_definite(self, tmp_path):
        src = """
        def foo():
            for x in items:
                try:
                    do(x)
                except Exception:
                    continue
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"
        assert "continue" in hits[0].body_summary

    def test_except_exception_ellipsis_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                do_thing()
            except Exception:
                ...
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"
        assert "..." in hits[0].body_summary

    def test_lying_default_return_none_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                return compute()
            except Exception:
                return None
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"
        assert "lying default" in hits[0].body_summary

    def test_lying_default_assign_none_is_definite(self, tmp_path):
        """The actual burn.py:675-676 shape — assign None and continue."""
        src = """
        def foo():
            sources = compute_sources()
            try:
                sources = compute_sources()
            except Exception:
                sources = None
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"
        assert "lying default" in hits[0].body_summary

    def test_lying_default_empty_list_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                items = fetch()
            except Exception:
                items = []
        """
        hits = _scan_source(tmp_path, src)
        assert hits[0].severity == "definite"

    def test_bare_return_is_definite(self, tmp_path):
        src = """
        def foo():
            try:
                do_thing()
            except Exception:
                return
        """
        hits = _scan_source(tmp_path, src)
        assert hits[0].severity == "definite"


# ---------------------------------------------------------------------------
# 2. Fail-loud handlers — must NOT be flagged
# ---------------------------------------------------------------------------
class TestFailLoudHandlers:
    def test_raise_is_fail_loud(self, tmp_path):
        src = """
        def foo():
            try:
                do_thing()
            except Exception as e:
                raise RuntimeError(f"failed: {e}") from e
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_raise_httpexception_is_fail_loud(self, tmp_path):
        src = """
        def endpoint():
            try:
                resolve()
            except Exception as e:
                raise HTTPException(422, str(e))
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_audit_log_call_is_fail_loud(self, tmp_path):
        src = """
        def worker():
            try:
                do_thing()
            except Exception as e:
                audit_log(passed=False, summary=str(e))
                job.status = FAILED
                return
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_status_assigned_failed_is_fail_loud(self, tmp_path):
        src = """
        def worker():
            try:
                do_thing()
            except Exception:
                job.record.status = BuildStatus.FAILED
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_logger_exception_call_is_fail_loud(self, tmp_path):
        src = """
        def worker():
            try:
                do_thing()
            except Exception:
                logger.exception("Critical path failed")
                raise
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_typed_error_return_is_fail_loud(self, tmp_path):
        """The verify.py / validate.py pattern: encode failure in the
        typed return value (status=ERROR + code='...')."""
        src = """
        def run_suite():
            try:
                return real_run()
            except Exception as e:
                return SuiteReport(
                    suite=SuiteId.PROPERTY,
                    status=SuiteStatus.ERROR,
                    issues=[SuiteIssue(severity='error',
                                        code='SIM_INIT_FAILED',
                                        message=str(e))],
                )
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []


# ---------------------------------------------------------------------------
# 3. Specific exception classes — never flagged
# ---------------------------------------------------------------------------
class TestSpecificExceptions:
    def test_except_importerror_pass_is_not_flagged(self, tmp_path):
        """Optional native imports use this pattern legitimately."""
        src = """
        try:
            import jihad_py
        except ImportError:
            pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_except_keyerror_pass_is_not_flagged(self, tmp_path):
        src = """
        def foo():
            try:
                v = d[k]
            except KeyError:
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_except_oserror_pass_is_not_flagged(self, tmp_path):
        src = """
        def safe_close():
            try:
                f.close()
            except OSError:
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_except_tuple_with_exception_is_flagged(self, tmp_path):
        """Tuple containing Exception is broad."""
        src = """
        def foo():
            try:
                do()
            except (ValueError, Exception):
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"

    def test_except_tuple_of_specifics_is_not_flagged(self, tmp_path):
        src = """
        def foo():
            try:
                do()
            except (ValueError, KeyError, OSError):
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []


# ---------------------------------------------------------------------------
# 4. Bypass — magic methods exempt
# ---------------------------------------------------------------------------
class TestBypassFunctions:
    def test_post_init_bypass(self, tmp_path):
        src = """
        class Foo:
            def __post_init__(self):
                try:
                    validate()
                except Exception:
                    pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_init_bypass(self, tmp_path):
        src = """
        class Foo:
            def __init__(self):
                try:
                    self.x = compute()
                except Exception:
                    pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_del_bypass(self, tmp_path):
        """``__del__`` is GC-time; raising is worse than silencing."""
        src = """
        class Foo:
            def __del__(self):
                try:
                    self.cleanup()
                except Exception:
                    pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_exit_bypass(self, tmp_path):
        """``__exit__`` may need to suppress to honor context-manager
        contract."""
        src = """
        class Resource:
            def __exit__(self, *args):
                try:
                    self.close()
                except Exception:
                    pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_normal_method_not_bypassed(self, tmp_path):
        """Sanity: only the magic methods bypass — regular methods are
        still subject to the gate."""
        src = """
        class Foo:
            def cleanup(self):
                try:
                    do()
                except Exception:
                    pass
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1


# ---------------------------------------------------------------------------
# 5. Waiver comments
# ---------------------------------------------------------------------------
class TestWaiverComment:
    def test_inline_waiver_suppresses_definite(self, tmp_path):
        src = """
        def foo():
            try:
                do()
            except Exception:  # allow-silent-except: legacy behaviour (J-R5.0)
                pass
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_waiver_on_wrong_line_does_not_suppress(self, tmp_path):
        """The waiver MUST be on the ``except`` line, not the body.
        This prevents accidental silencing via misplaced comments."""
        src = """
        def foo():
            try:
                do()
            except Exception:
                pass  # allow-silent-except: misplaced — should not work
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1


# ---------------------------------------------------------------------------
# 6. Probable severity — body does something but no fail-loud signal
# ---------------------------------------------------------------------------
class TestProbableSeverity:
    def test_log_only_is_probable(self, tmp_path):
        """Log-without-raise is a Rule #13 violation but harder to
        classify mechanically (logger names vary). We mark it
        ``probable`` so ``--strict`` catches it; default mode lets the
        team triage manually first."""
        src = """
        def foo():
            try:
                do()
            except Exception as e:
                # Note: no `logger.error` / `logger.exception` literal
                # so our heuristic doesn't recognise this as fail-loud.
                some_arbitrary_function(e)
                results.append(e)
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "probable"

    def test_non_lying_assign_is_probable(self, tmp_path):
        src = """
        def foo():
            try:
                K = compute_gain()
            except Exception:
                K = np.zeros((3, 6))
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "probable"


# ---------------------------------------------------------------------------
# 7. Real-world regression — the burn.py:675-676 shape
# ---------------------------------------------------------------------------
class TestBurnPyRegression:
    """The exact shape of the F9 pattern that prompted Rule #13. If
    anyone reverts the J-R7.7.1 fix, this test fires immediately."""

    def test_pre_j_r7_7_1_pattern_is_definite(self, tmp_path):
        src = """
        async def _run_build(job):
            try:
                resolved = []
                sources = None
                if job.mission_id:
                    try:
                        sources, resolved = _resolve(job.mission_id)
                    except Exception:
                        pass  # ← the 14 characters
                run_build(job.target, sources)
            except Exception as exc:
                job.status = FAILED
                job.error = f"{type(exc).__name__}: {exc}"
        """
        hits = _scan_source(tmp_path, src)
        # The OUTER except IS fail-loud (status=FAILED + lying-default
        # error f-string mentions "FAILED" via ``job.status = FAILED``).
        # The INNER except IS the F9 pattern.
        definite = [h for h in hits if h.severity == "definite"]
        assert len(definite) == 1
        assert "single `pass`" in definite[0].body_summary

    def test_post_j_r7_7_1_fix_produces_no_hits(self, tmp_path):
        """The actual J-R7.7.1 fix: re-raise with domain context."""
        src = """
        async def _run_build(job):
            try:
                if job.mission_id:
                    try:
                        sources = _resolve(job.mission_id)
                    except Exception as exc:
                        raise MissionSourceResolutionError(
                            f"failed: {type(exc).__name__}"
                        ) from exc
            except Exception as exc:
                job.status = FAILED
                _audit_burn(passed=False, notes=str(exc))
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []


# ---------------------------------------------------------------------------
# 7. J-R7.SIGNING-KEY-FAILLOUD coverage-gap closure
# ---------------------------------------------------------------------------
#
# The hw_build.py:130 founding instance:
#   try:
#       ...load signing key...
#   except Exception:
#       logger.exception("signing key load failed")
#       return None
#
# Pre-fix the gate treated `logger.exception(...)` as a fail-loud
# signal → handler allowed → the F9-revival pattern slipped through.
# The new `_is_log_only_with_lying_default` detection flags this:
# log calls + lying-default termination still leaves the caller
# unable to distinguish failure from a legitimate-empty success.
class TestLogOnlyLyingDefaultRevival:
    """Lock the J-R7.SIGNING-KEY-FAILLOUD coverage-gap closure: the
    `[logger.exception(...), return None]` shape is now flagged as
    definite (F9 revival), NOT silenced by the log signal."""

    def test_log_plus_return_none_is_flagged_definite(self, tmp_path):
        src = """
        def load_key():
            try:
                return real_load()
            except Exception:
                logger.exception("key load failed")
                return None
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1, [h.body_summary for h in hits]
        assert hits[0].severity == "definite"
        assert "log-only + lying-default" in hits[0].body_summary

    def test_log_plus_bare_return_is_flagged_definite(self, tmp_path):
        src = """
        def seed_defaults():
            try:
                load_yaml()
            except Exception:
                logger.exception("seed failed")
                return
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"

    def test_log_plus_return_false_is_flagged_definite(self, tmp_path):
        src = """
        def try_verify():
            try:
                do_verify()
                return True
            except Exception:
                logger.warning("verify failed")
                return False
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"

    def test_log_plus_return_empty_list_is_flagged_definite(self, tmp_path):
        src = """
        def list_items():
            try:
                return real_list()
            except Exception:
                logger.exception("list failed")
                return []
        """
        hits = _scan_source(tmp_path, src)
        assert len(hits) == 1
        assert hits[0].severity == "definite"

    def test_log_plus_raise_is_still_fail_loud(self, tmp_path):
        """The `raise` is the canonical Rule #13 propagation — even
        with a preceding log call, this MUST stay allowed (it is
        actually the recommended pattern for log + propagate)."""
        src = """
        def load_key():
            try:
                return real_load()
            except Exception:
                logger.exception("key load failed")
                raise
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_log_plus_typed_error_return_is_still_fail_loud(self, tmp_path):
        """The verify.py pattern (`return Foo(status=ERROR, ...)`) is
        fail-loud — the caller sees the error in the typed shape.
        The new detection MUST NOT flag this."""
        src = """
        def run_suite():
            try:
                return real_run()
            except Exception as e:
                logger.exception("suite crashed")
                return SuiteReport(status=SuiteStatus.ERROR, message=str(e))
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_log_plus_return_value_not_lying_is_not_flagged(self, tmp_path):
        """A typed object return (e.g. `return self._cached_empty`) is
        intentionally NOT in `_LYING_DEFAULT_VALUES` — only the four
        canonical falsy literals are. Don't false-positive on legitimate
        cached-empty patterns."""
        src = """
        def load_records():
            try:
                return real_load()
            except Exception:
                logger.exception("load failed")
                return self._empty_records  # an explicit sentinel object
        """
        hits = _scan_source(tmp_path, src)
        # The new detection should NOT fire (the return is not a
        # lying-default literal). `_has_fail_loud_signal` does pick
        # up `logger.exception` so this would be allowed overall.
        assert hits == []

    def test_log_only_waivable_with_inline_token(self, tmp_path):
        """Legitimate cases (startup-time best-effort, registry
        absence per Rule #38) can be silenced with the
        ``allow-silent-except`` waiver token — same as every other
        broad-except hit."""
        src = """
        def load_optional_defaults():
            try:
                return parse_yaml()
            except Exception:  # allow-silent-except: optional startup defaults
                logger.exception("defaults seed failed")
                return None
        """
        hits = _scan_source(tmp_path, src)
        assert hits == []

    def test_log_call_in_nested_function_not_confused(self, tmp_path):
        """The detection walks the handler body via `ast.walk`, which
        recurses into nested function defs. We must not falsely treat
        a nested function's log call as the outer handler's body.
        This test exists to lock the boundary."""
        src = """
        def outer():
            try:
                do_thing()
            except Exception:
                def helper():
                    logger.exception("inner")
                helper()
                return None
        """
        hits = _scan_source(tmp_path, src)
        # The current detection IS conservative + walks recursively,
        # so this also flags. That's the safe behaviour: a nested
        # log + outer return None is still log-only-from-the-caller's
        # perspective. Lock the behaviour so we know if it changes.
        assert len(hits) == 1
        assert hits[0].severity == "definite"
