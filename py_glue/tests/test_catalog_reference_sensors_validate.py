"""Cross-catalog gate: every rocket's projected reference-sensor suite MUST be
a valid run-time ``SensorsConfig``.

Root-cause prevention (Rule #15) for the GNC Live-Lab 422 cascade
(J-GNC-SENSOR-DENSIFY / J-GNC-SENSOR-CHIPREF, 2026-07-01). Qabthah1's
``reference_scenario.sensors`` block authored an aiding mask that activates
``baro`` + ``mag`` in the coast phase, but only named chips for ``imu`` + ``gps``.
The production projection (``catalog_scenarios._project_sensors``) faithfully
carried that partial suite into the RunRequest, so every compare / run 422'd on
the ``SensorsConfig`` coherence validator:

  * ``noise_multipliers must list every sensor`` (field validator), and once
    that was densified, the next layer surfaced —
  * ``mode='library' active sensor 'baro' requires chip_ref`` (model validator).

The Qabthah1 data was fixed (all four chips named), but a Qabthah1-only test
would NOT catch the SAME class of bug in a NEW rocket added tomorrow. This gate
is deliberately data-driven: it discovers EVERY catalog rocket that authors a
``reference_scenario.sensors`` block and validates its production-projected
suite through the exact ``SensorsConfig`` the ``/api/gnc/compare`` and
``/api/runs`` endpoints run — no hand-built payloads, no mocks (Rule #59). A
future rocket whose authored aiding mask activates a sensor without a chip_ref
(library/custom mode) fails HERE, at catalog-authoring time, instead of as a
red banner in the operator's GNC Live Lab.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server import catalog_scenarios, rockets
from m13_py.server.gnc_config import SensorsConfig


def _project_reference_sensors(rocket_id: str):
    """Project a rocket's ``reference_scenario.sensors`` exactly as the
    production catalog → scenario builder does. ``None`` ⇒ the rocket authors
    no sensor suite (nothing for this gate to validate)."""
    _entry, raw = catalog_scenarios._catalog_raw_or_404(rocket_id)
    ref = catalog_scenarios._reference_scenario(raw)
    return catalog_scenarios._project_sensors(ref)


_ALL_ROCKET_IDS = sorted(rockets._catalog().keys())

# Data-driven parametrization: only rockets that actually author a sensor suite
# are worth validating. Computed at collection time, so a NEW rocket that adds a
# ``reference_scenario.sensors`` block auto-enters this gate with zero edits.
_ROCKETS_WITH_SENSOR_SUITE = [
    rocket_id
    for rocket_id in _ALL_ROCKET_IDS
    if _project_reference_sensors(rocket_id) is not None
]


def test_sensor_suite_discovery_is_not_empty() -> None:
    """Test-the-tester (Rule #59): the discovery above must find at least the
    Qabthah1 library suite. An empty set would make the gate below a silent
    no-op (e.g. if the projection helper name drifts)."""
    assert "Qabthah1" in _ROCKETS_WITH_SENSOR_SUITE, (
        "expected Qabthah1's library sensor suite to be discovered; "
        f"found {_ROCKETS_WITH_SENSOR_SUITE!r}"
    )


@pytest.mark.parametrize("rocket_id", _ROCKETS_WITH_SENSOR_SUITE)
def test_projected_reference_sensors_validate(rocket_id: str) -> None:
    """The production-projected sensor suite validates as a ``SensorsConfig``
    without a 422 — the exact validation ``/api/gnc/compare`` + ``/api/runs``
    run. Any authored aiding mask that activates a sensor whose chip (library /
    custom mode) or noise map is missing raises ``ValidationError`` HERE."""
    projected = _project_reference_sensors(rocket_id)
    assert projected is not None  # guarded by the parametrize filter
    try:
        SensorsConfig.model_validate(projected)
    except ValidationError as exc:  # pragma: no cover - failure path is the point
        pytest.fail(
            f"catalog rocket {rocket_id!r} projects an INVALID sensor suite that "
            f"would 422 every GNC Live-Lab compare / run:\n{exc}\n"
            f"projected suite: {projected!r}"
        )
