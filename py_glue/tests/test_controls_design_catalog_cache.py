"""Regression tests for catalog lookup cost in control-design hot paths."""

from __future__ import annotations

from m13_py.server import controls_design
from m13_py.server import rockets


def test_catalog_yaml_lookup_reuses_authoritative_catalog_cache(monkeypatch) -> None:
    """Repeated flight-point linearisation must not rediscover all rockets."""
    rockets._invalidate_cache()
    real_discover = rockets._discover_catalog
    discoveries = 0

    def counted_discover():
        nonlocal discoveries
        discoveries += 1
        return real_discover()

    monkeypatch.setattr(rockets, "_discover_catalog", counted_discover)

    first = controls_design._catalog_yaml_path("Qabthah1")
    second = controls_design._catalog_yaml_path("Qabthah1")

    assert first == second
    assert discoveries == 1
    rockets._invalidate_cache()
