"""Regression guard for algorithm_registry import stability.

A previous bug imported the C++ extension as:

    from m13_py import jihad_py

When ``jihad_py`` had already been imported at top-level, Python attempted
another extension load path under ``m13_py.jihad_py``. That triggered
pybind duplicate-type registration (e.g. ``DareOptions``) and process-exit
abort (``free(): invalid pointer``).

This test locks the contract:

  * Pre-importing top-level ``jihad_py`` then importing
    ``m13_py.server.algorithm_registry`` must exit cleanly.
  * The module source must keep using ``import jihad_py`` (top-level)
    and must not regress to ``from m13_py import jihad_py``.

@req SR-GNC-007 Backends advertised in the UI must be backed by C++ classes
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET = REPO_ROOT / "py_glue" / "m13_py" / "server" / "algorithm_registry.py"
SERVER_DIR = REPO_ROOT / "py_glue" / "m13_py" / "server"


def _pythonpath() -> str:
    # Need both:
    #   - py_glue          (package root for m13_py)
    #   - py_glue/m13_py   (directory that contains jihad_py.<so>)
    return os.pathsep.join([
        str(REPO_ROOT / "py_glue"),
        str(REPO_ROOT / "py_glue" / "m13_py"),
    ])


def test_import_sequence_does_not_abort() -> None:
    code = (
        "import jihad_py\n"
        "import m13_py.server.algorithm_registry\n"
        "print('ok')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = _pythonpath()
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, (
        "algorithm_registry import sequence crashed; expected clean exit\n"
        f"returncode={res.returncode}\n"
        f"stdout:\n{res.stdout}\n"
        f"stderr:\n{res.stderr}"
    )
    assert "ok" in res.stdout


def test_module_uses_top_level_jihad_import() -> None:
    text = TARGET.read_text()
    assert "import jihad_py" in text


def test_no_from_m13_py_import_jihad_py_in_server() -> None:
    """System-wide guard: server modules must import top-level jihad_py.

    Imports are parsed via AST so that documentation strings or
    comments mentioning the bad pattern do not trigger false positives.
    """
    offenders: list[str] = []
    for path in sorted(SERVER_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "m13_py":
                if any(alias.name == "jihad_py" for alias in node.names):
                    offenders.append(str(path.relative_to(REPO_ROOT)))
                    break
    assert not offenders, (
        "Disallowed import form found (use `import jihad_py` instead): "
        f"{offenders}"
    )


def test_three_import_paths_resolve_to_single_module() -> None:
    """Package-level invariant: ``import jihad_py``,
    ``from m13_py import jihad_py`` and ``import m13_py.jihad_py``
    must all return the *same* module object.

    Otherwise pybind11 would attempt to register the C++ types twice
    (e.g. ``DareOptions``) and abort the interpreter at shutdown
    with ``free(): invalid pointer``.
    """
    code = (
        "import jihad_py as a\n"
        "from m13_py import jihad_py as b\n"
        "import m13_py.jihad_py as c\n"
        "assert a is b is c, (id(a), id(b), id(c))\n"
        "print('ok')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = _pythonpath()
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, (
        "jihad_py loaded twice or process aborted at exit\n"
        f"returncode={res.returncode}\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    )
    assert "ok" in res.stdout
