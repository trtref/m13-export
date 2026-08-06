"""Bootstrap sys.path so ``import m13_py`` works when pytest is invoked
from the repo root (the canonical CI / contributor workflow).

The pybind module lives at ``py_glue/m13_py/`` next to the bindings
sources. When pytest runs from a sibling test directory (here
``tools/tests/``), the rootdir is the repo root, and ``py_glue/``
is NOT automatically on ``sys.path`` — so any
``pytest.importorskip("m13_py", ...)`` quietly skips the whole file.

This conftest mirrors the bootstrap already in place for the property
suite (``py_glue/tests/property/conftest.py``) so tools tests can
exercise the C++ pybind extension without requiring the contributor
to ``cd py_glue`` first.

@req Rule #11 — session closure parity: the gain-schedule CLI tests
shipped with J-GS.1.5 must run from the same invocation path the
PENDING_PLAN closure note documents (``pytest tools/tests/...``).
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]  # /…/m13
_PY_GLUE_ROOT = _REPO_ROOT / "py_glue"            # /…/m13/py_glue

for _p in (str(_PY_GLUE_ROOT), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
