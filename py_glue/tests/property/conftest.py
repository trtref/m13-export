"""Hypothesis profile setup for the R5.10 property-test suite.

Three profiles cover the spectrum:
  * `quick`    — 100 examples, fast feedback during development.
  * `ci`       — 1000 examples, the gate every PR has to pass.
  * `thorough` — 10000 examples, run nightly to catch rare drift.

Selection (in order of precedence):
  1. `--hypothesis-profile=<name>` flag on pytest.
  2. `JIHAD_HYPOTHESIS_PROFILE=<name>` environment variable.
  3. Default = `quick`.

Database: counter-examples are pickled under
`.hypothesis/jihad_property_db/`. CI commits this directory so a once-
seen failure stays reproducible across machines.

@req SR-BEN-060, SR-BEN-061
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

# ---------------------------------------------------------------------------
# Import path bootstrap — P0.1 fix (2026-05-18).
#
# The property-test package needs two import roots resolvable:
#   * `m13_py`                        ← `py_glue/m13_py/` (production module)
#   * `py_glue.tests.property.*`      ← repo root         (absolute imports
#                                                          used by 5 of the
#                                                          10 test modules)
#
# pytest's rootdir-based discovery normally adds `py_glue/` to sys.path
# for sibling test files (e.g. `py_glue/tests/test_burn.py`). But once a
# subdirectory contains `__init__.py` (this `property/` package does, on
# purpose, so the absolute imports work), pytest treats files inside
# as members of that package and stops walking parents, which removes
# `py_glue/` from sys.path. Result: `import m13_py` fails for all 10
# property-test modules at collection time.
#
# Fixing it at the conftest layer keeps both import styles working
# without touching the test files or the production module layout.
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[3]   # /…/m13
_PY_GLUE_ROOT = _REPO_ROOT / "py_glue"             # /…/m13/py_glue
for _p in (str(_PY_GLUE_ROOT), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Counter-example seed database lives next to the test files so commits
# can pin failing inputs.
_DB_DIR = Path(__file__).resolve().parent / ".hypothesis_db"
_DB_DIR.mkdir(parents=True, exist_ok=True)

# Common settings shared by every profile.
_COMMON = {
    "deadline": None,                            # property tests can be slow
    "suppress_health_check": [HealthCheck.too_slow],
    "derandomize": False,
    "print_blob": True,                          # paste-able shrinkage
}

settings.register_profile(
    "quick",
    max_examples=100,
    **_COMMON,
)
settings.register_profile(
    "ci",
    max_examples=1000,
    **_COMMON,
)
settings.register_profile(
    "thorough",
    max_examples=10_000,
    **_COMMON,
)

# Pick the profile up-front so the marker imports honour it too.
_DEFAULT = os.environ.get("JIHAD_HYPOTHESIS_PROFILE", "quick")
settings.load_profile(_DEFAULT)


# ---------------------------------------------------------------------------
# pytest collection hook — auto-mark every test in this package as
# `bench_property` so callers can `pytest -m bench_property`.
# ---------------------------------------------------------------------------
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    here = str(Path(__file__).resolve().parent)
    marker = pytest.mark.bench_property
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(marker)
