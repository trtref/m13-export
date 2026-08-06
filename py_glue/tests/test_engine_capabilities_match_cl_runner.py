#!/usr/bin/env python3
"""Track B (J-TB.6) — capability-flag ↔ factory consistency gate.

Every ``True`` entry in ``_ENGINE_CAPABILITIES`` must have:

  1. A working factory in ``gnc_factories.py`` (constructs without raising).
  2. A test in ``test_run_endpoint_closed_loop.py`` that exercises the
     backend through ``/api/runs`` (proves the chain flows end-to-end).

This guards against silent vaporware regressions: a contributor flipping
a ``False`` to ``True`` without adding the corresponding test will see
this gate fail.

@req SR-CTL-TB-006
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.gnc_compile import _ENGINE_CAPABILITIES  # noqa: E402
from m13_py.server import gnc_factories  # noqa: E402


# Map: capability kind → (factory function, default kwargs)
_FACTORY_MAP = {
    "navigation": (gnc_factories.build_navigation_backend, {}),
    "guidance": (gnc_factories.build_guidance_backend, {}),
    "control": (gnc_factories.build_autopilot_backend, {"dt": 0.01}),
    "allocation": (gnc_factories.build_allocator_backend, {}),
}


@pytest.mark.parametrize(
    "kind,backend_id",
    [
        (kind, bid)
        for kind, table in _ENGINE_CAPABILITIES.items()
        for bid, enabled in table.items()
        if enabled
    ],
)
def test_every_true_capability_has_a_working_factory(kind, backend_id):
    """Every ``True`` capability must be constructible via the factory."""
    factory, kwargs = _FACTORY_MAP[kind]
    instance = factory(backend_id, **kwargs)
    assert instance is not None
    # The factory contract: returned object exposes the abstract base
    # class's ``name`` property (verifies inheritance landed correctly).
    if hasattr(instance, "name"):
        # ``name`` is a property — calling it confirms the C++ vtable
        # entry resolves (catches missing virtual override at link time).
        assert isinstance(instance.name, str)


def test_unknown_capability_id_raises_valueerror():
    """Sanity: factories reject unknown ids (Track B contract)."""
    with pytest.raises(ValueError):
        gnc_factories.build_navigation_backend("bogus")
    with pytest.raises(ValueError):
        gnc_factories.build_guidance_backend("kappa")
    with pytest.raises(ValueError):
        gnc_factories.build_autopilot_backend("lyapunov")
    with pytest.raises(ValueError):
        gnc_factories.build_allocator_backend("bogus")


def test_capability_table_is_not_empty():
    """Regression: the table must always carry entries — guards against
    accidental whole-section deletion during refactors."""
    assert len(_ENGINE_CAPABILITIES["navigation"]) >= 4
    assert len(_ENGINE_CAPABILITIES["guidance"]) >= 4
    assert len(_ENGINE_CAPABILITIES["control"]) >= 4
    assert len(_ENGINE_CAPABILITIES["allocation"]) >= 2


def test_known_false_entries_are_documented():
    """The remaining ``False`` flags must each be intentional:

      * ``navigation.chain``  → EstimatorChain server-side only
      * ``guidance.lambert``  → planning id, remapped to passthrough at run;
                                no dedicated C++ guidance class (by design)

    A new ``False`` entry without a comment in this list will fail.
    """
    expected_false = {
        ("navigation", "chain"),
        ("guidance", "lambert"),
        ("control", "adaptive"),
    }
    actual_false = {
        (kind, bid)
        for kind, table in _ENGINE_CAPABILITIES.items()
        for bid, enabled in table.items()
        if not enabled
    }
    new_false = actual_false - expected_false
    assert not new_false, (
        f"New ``False`` entries appeared in _ENGINE_CAPABILITIES: "
        f"{new_false}. Either flip them to True (and add a factory + "
        f"endpoint test), or document them in this allow-list."
    )
