"""JIHAD Mission-Control server (Phase 4).

FastAPI + WebSocket façade around the C++ Simulator binding.
"""
from .app import app, create_app
from . import bench  # noqa: F401  (R5 bench surface; importing registers tests)

__all__ = ["app", "create_app"]
