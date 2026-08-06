"""Marker file — makes ``migrations/`` a Python package so
``audit.py`` can ``from .migrations.audit_columns_phase5 import ...``.

Without this, Python won't treat the directory as an importable
submodule and the migration call would fail at audit import time.
"""
