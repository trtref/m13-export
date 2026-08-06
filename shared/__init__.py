"""JIHAD shared cross-language packages.

This directory hosts contracts that must be visible to both Python
(``py_glue/m13_py``) and C++ (``core_cpp/``) sides — wire protocols
(``shared/protocol/``), JSON Schemas (``shared/schemas/``), and the
structured-logging schema (``shared/observability/``, Rule #33).

Callers that need ``shared.X.Y`` style imports add the repo root to
``sys.path`` first (see ``py_glue/tests/test_bridge_v1_parity.py`` for
the canonical pattern).  Created in J-R7.33.2 (2026-06-29) to formalise
``shared/observability/`` as a regular Python package.
"""
