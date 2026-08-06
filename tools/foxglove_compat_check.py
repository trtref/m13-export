#!/usr/bin/env python3
"""J-R5.13.14 — CLI wrapper for the Foxglove Studio compatibility validator.

This is a thin entry point that re-exports
``py_glue/m13_py/server/foxglove_compat.py`` so the validator can be
invoked as a standalone script without setting ``PYTHONPATH``::

    python3 tools/foxglove_compat_check.py \\
        --archive-dir tmp/mcap_archives

It produces the same output and exit codes as
``python3 -m m13_py.server.foxglove_compat``.

@req SR-MCAP-FOX-001
"""
from __future__ import annotations

import sys
from pathlib import Path

# Make ``m13_py`` importable when running from a fresh checkout.
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "py_glue"))

from m13_py.server.foxglove_compat import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
