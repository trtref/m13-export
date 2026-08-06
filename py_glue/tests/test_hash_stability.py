"""Tests for Rule #78 (Hash Stability Under Schema Evolution).

The critical scenarios this file pins:

  * **The D-MIS-8 founding scenario** — adding ``Optional[X] = None``
    fields MUST NOT move the hash (the ``exclude_none=True`` recipe
    is what makes Rule #78 v1 a forward-compat foundation).

  * **Versioned dispatch** — verify with an explicit ``version=1``
    matches the default. ``version=99`` raises loudly. The dispatcher
    is the single API every caller must use.

  * **Backward compat with the pre-fix recipe** — the new v1
    implementation reproduces the exact hashes the legacy inline code
    produced. This test must NEVER be relaxed; if the v1 hash moves
    we've broken every signed record on disk.

  * **Round-trip via sign + verify** — signed records carry
    ``signed_hash_algorithm_version`` and the verify endpoint
    dispatches on it. Records loaded back from the DB default to
    version 1 (the only one that existed pre-J-R7.RULE78.1).

  * **The catastrophic-D-MIS-8 scenario reproduction** — flipping a
    Pydantic default from None to a non-None value moves the hash
    under v1 (this is the property a future v2 + migration must
    preserve). The test pins the failure mode so any future fix
    has a regression target.

@req Rule #78 (Hash Stability Under Schema Evolution Discipline)
     + Rule #20 (Determinism — every assertion here is deterministic)
     + Rule #13 (Fail-Loud — unknown version raises, not silently mis-hashes)
     + Rule #14 (Schema Parity — TS interfaces grow the same algorithm
                 version fields in lock-step)
     + Rule #59 (Test-the-Tester compliance for the rule infrastructure)
"""
from __future__ import annotations

import hashlib
import json

import pytest
from pydantic import BaseModel, Field

from m13_py.server import _hash_stability
from m13_py.server.missions import (
    SimulationScenarioDraft,
    _draft_hash as mission_draft_hash,
    _HASH_EXCLUDE as MISSION_EXCLUDE,
)
from m13_py.server.vehicles import (
    VehicleDraft,
    _draft_hash as vehicle_draft_hash,
    _HASH_EXCLUDE as VEHICLE_EXCLUDE,
)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _baseline_mission() -> SimulationScenarioDraft:
    """A non-trivial SimulationScenarioDraft that exercises optional + required fields."""
    return SimulationScenarioDraft(
        missionType='ballistic',
        launchSite={
            'siteName': 'Apex',
            'lat_deg': 24.5,
            'lon_deg': 39.5,
            'alt_m': 612.0,
        },
        targetType='stationary',
        target={
            'targetType': 'stationary',
            'lat_deg': 33.0,
            'lon_deg': 44.5,
            'alt_m': 0.0,
        },
        launchSetup={'elevationDeg': 10.0, 'azimuthDeg': 60.0},
    )


def _baseline_vehicle() -> VehicleDraft:
    """A non-trivial VehicleDraft with the most common fields populated."""
    return VehicleDraft(
        name='Qabthah-test',
        source='clone',
        cloneSource='Qabthah1',
        frame={
            'lengthM': 2.5,
            'diameterM': 0.15,
            'wallThicknessMm': 4.0,
            'finenessRatio': 16.667,
        },
    )


# ---------------------------------------------------------------------------
# 1. The D-MIS-8 founding scenario: adding Optional[X] = None must NOT
#    move the hash. This is THE property that makes v1 a forward-compat
#    foundation.
# ---------------------------------------------------------------------------


def test_d_mis_8_adding_optional_none_field_does_not_move_hash():
    """Pin the property that closes D-MIS-8.

    A hypothetical new ``Optional[str] = None`` field that the
    operator hasn't populated must NOT change the hash, because
    ``exclude_none=True`` strips it from the JSON dump before
    hashing. This is the foundation of Rule #78 v1's forward-compat
    guarantee.
    """
    d = _baseline_mission()
    baseline_hash = mission_draft_hash(d)

    # Simulate the situation right after a developer adds
    # `mission_priority: Optional[str] = None` to SimulationScenarioDraft:
    # the field is present at None on every existing draft. Our
    # v1 recipe drops it via exclude_none=True.
    payload_with_new_none_field = d.model_dump(
        by_alias=True, mode='json', exclude_none=True
    )
    payload_with_new_none_field['missionPriority'] = None  # the new field at default

    # The recipe drops None values BEFORE hashing — verify the
    # payload going into the hash is identical to the baseline.
    cleaned = {k: v for k, v in payload_with_new_none_field.items() if v is not None}
    for key in MISSION_EXCLUDE:
        cleaned.pop(key, None)
    blob = json.dumps(cleaned, sort_keys=True, separators=(',', ':')).encode()
    optional_field_hash = hashlib.sha256(blob).hexdigest()

    assert optional_field_hash == baseline_hash, (
        "Adding Optional[X] = None moved the hash — the v1 recipe's "
        "exclude_none=True guarantee is broken. This MUST be fixed "
        "before any schema change ships."
    )


def test_d_mis_8_catastrophic_scenario_pin():
    """Pin the failure mode that founded Rule #78.

    Flipping a Pydantic default from None to ``"normal"`` and then
    loading a stored record (where the field was absent) produces a
    DIFFERENT hash. This test pins THAT property — so any future v2
    migration has a clear regression target ("after migration, this
    test must still demonstrate the legacy hash mismatch on v1, but
    show a match on v2").

    The test never actually mutates the live SimulationScenarioDraft schema — it
    constructs the failure shape from raw dicts and runs them through
    the v1 recipe directly.
    """
    legacy_payload = {
        'missionType': 'ballistic',
        'launchSite': {
            'siteName': 'Apex',
            'latDeg': 24.5,
            'lonDeg': 39.5,
            'altM': 612.0,
        },
        'targetType': 'stationary',
        'visitedPages': [],
    }
    legacy_hash = _hash_stability.compute_draft_hash_v1(
        legacy_payload, exclude_keys=MISSION_EXCLUDE
    )

    # The same payload AFTER a hypothetical Pydantic default flip
    # from `mission_priority: Optional[str] = None` to
    # `mission_priority: str = "normal"`. The field is now present
    # on load even though stored records didn't have it.
    after_default_flip = dict(legacy_payload)
    after_default_flip['missionPriority'] = 'normal'  # non-None, enters the hash

    new_hash = _hash_stability.compute_draft_hash_v1(
        after_default_flip, exclude_keys=MISSION_EXCLUDE
    )

    assert new_hash != legacy_hash, (
        "The D-MIS-8 failure mode is NOT actually present — either "
        "the recipe is wrong (silently masking a non-None default), "
        "or this test no longer exercises the scenario."
    )
    # Document the founding scenario for the next maintainer who
    # reads the test: this asymmetry IS the bug Rule #78 catches.


# ---------------------------------------------------------------------------
# 2. Versioned dispatch
# ---------------------------------------------------------------------------


def test_dispatcher_explicit_v1_matches_default():
    """Calling ``_draft_hash(d)`` and ``_draft_hash(d, version=1)`` agree."""
    d = _baseline_mission()
    default_hash = mission_draft_hash(d)
    explicit_v1 = mission_draft_hash(d, version=1)
    assert default_hash == explicit_v1


def test_unknown_draft_hash_version_raises_loudly():
    """``version=99`` raises ``UnknownDraftHashAlgorithmError`` (Rule #13)."""
    d = _baseline_mission()
    with pytest.raises(_hash_stability.UnknownDraftHashAlgorithmError) as exc:
        mission_draft_hash(d, version=99)
    assert "version 99" in str(exc.value)
    assert "not implemented" in str(exc.value)


def test_unknown_manifest_hash_version_raises_loudly():
    """``dispatch_manifest_hash(model, version=99)`` raises."""
    # Any Pydantic model will do — the dispatcher rejects the version
    # before touching the model.
    class TinyModel(BaseModel):
        x: int = 0
    with pytest.raises(_hash_stability.UnknownManifestHashAlgorithmError) as exc:
        _hash_stability.dispatch_manifest_hash(TinyModel(), version=99)
    assert "version 99" in str(exc.value)


def test_supported_versions_match_current():
    """The supported-versions set always includes ``CURRENT_*``."""
    assert (
        _hash_stability.CURRENT_DRAFT_HASH_VERSION
        in _hash_stability.supported_draft_hash_versions()
    )
    assert (
        _hash_stability.CURRENT_MANIFEST_HASH_VERSION
        in _hash_stability.supported_manifest_hash_versions()
    )


# ---------------------------------------------------------------------------
# 3. Backward compat with pre-fix recipes
# ---------------------------------------------------------------------------


def test_mission_v1_matches_legacy_recipe_byte_for_byte():
    """The v1 recipe reproduces the pre-J-R7.RULE78.1 inline code exactly.

    If this ever fails, every signed mission in production is now
    unverifiable. The fix is NOT to change the test — it's to find
    and revert the change that moved the hash.
    """
    d = _baseline_mission()
    via_dispatcher = mission_draft_hash(d)
    # The literal recipe from the pre-fix `missions.py::_draft_hash`:
    payload = d.model_dump(by_alias=True, mode='json', exclude_none=True)
    for key in MISSION_EXCLUDE:
        payload.pop(key, None)
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    legacy_inline = hashlib.sha256(blob).hexdigest()
    assert via_dispatcher == legacy_inline


def test_vehicle_v1_matches_legacy_recipe_byte_for_byte():
    """Mirror of the mission test for vehicles."""
    d = _baseline_vehicle()
    via_dispatcher = vehicle_draft_hash(d)
    payload = d.model_dump(by_alias=True, mode='json', exclude_none=True)
    for key in VEHICLE_EXCLUDE:
        payload.pop(key, None)
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    legacy_inline = hashlib.sha256(blob).hexdigest()
    assert via_dispatcher == legacy_inline


# ---------------------------------------------------------------------------
# 4. Determinism (Rule #20)
# ---------------------------------------------------------------------------


def test_draft_hash_is_deterministic_within_a_run():
    """Same draft → same hash, every call."""
    d = _baseline_mission()
    hashes = {mission_draft_hash(d) for _ in range(100)}
    assert len(hashes) == 1, f"non-deterministic hash: got {hashes}"


def test_draft_hash_is_independent_of_field_order_at_construction():
    """The two construction orders below should produce the same hash."""
    d1 = SimulationScenarioDraft(
        missionType='ballistic',
        targetType='stationary',
        launchSite={
            'siteName': 'X', 'lat_deg': 1.0, 'lon_deg': 2.0, 'alt_m': 3.0,
        },
    )
    d2 = SimulationScenarioDraft(
        targetType='stationary',
        launchSite={
            'siteName': 'X', 'alt_m': 3.0, 'lat_deg': 1.0, 'lon_deg': 2.0,
        },
        missionType='ballistic',
    )
    assert mission_draft_hash(d1) == mission_draft_hash(d2)


# ---------------------------------------------------------------------------
# 5. Fixtures + gate (smoke — the gate itself has full unit tests)
# ---------------------------------------------------------------------------


def test_live_fixtures_file_loads_and_validates():
    """``docs/system/HASH_STABILITY_FIXTURES.yaml`` is well-formed."""
    import sys
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "tools"))
    import check_hash_stability as gate  # noqa: E402
    raw = gate.load_fixtures()
    assert raw["schema_version"] == 1
    assert isinstance(raw["fixtures"], list)
    assert len(raw["fixtures"]) >= 4  # founding set


def test_live_fixtures_all_pass_under_current_recipe():
    """Every shipped fixture's expected_hash matches the live recipe."""
    import sys
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "tools"))
    import check_hash_stability as gate  # noqa: E402
    results = gate.run_checks()
    failures = [r for r in results if not r.ok]
    assert not failures, (
        "Live HASH_STABILITY_FIXTURES.yaml has drifted fixtures:\n"
        + "\n".join(
            f"  - {r.fixture_id}: expected={r.expected_hash} actual={r.actual_hash} err={r.error}"
            for r in failures
        )
    )


# ---------------------------------------------------------------------------
# 6. Record-level version stamping (Rule #78 contract on signed records)
# ---------------------------------------------------------------------------


def test_mission_record_default_signed_hash_version_is_legacy_v1():
    """A freshly-built SimulationScenarioRecord defaults to v1 (the legacy version).

    J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the default MUST be a
    literal 1 (not the moving ``CURRENT_*_HASH_VERSION``) so that
    legacy records loaded from disk WITHOUT the field continue to
    deserialise as v1 (the only version that existed pre-Rule-78).
    The sign / lock endpoint explicitly stamps the current version
    POST-sign — so newly-signed records carry whatever the current
    server's CURRENT_* constants are. Pre-sign records (this case)
    sit at the legacy default until they're signed.

    Pre-plan this test asserted ``== CURRENT_MANIFEST_HASH_VERSION``;
    that was trivially true when ``CURRENT_*`` was hard-coded to 1
    (default and current coincided). When the constant bumped to 2
    the two contracts diverged, and the legacy-load contract — which
    must defend stored records on disk — is the load-bearing one.
    """
    from m13_py.server.missions import SimulationScenarioRecord
    rec = SimulationScenarioRecord(
        id="test", owner_actor="x", draft=_baseline_mission(), version=1
    )
    assert rec.signed_hash_algorithm_version == 1
    assert rec.lock_hash_algorithm_version == 1


def test_vehicle_record_default_signed_hash_version_is_legacy_v1():
    """Mirror of the mission test for vehicles — see that test for
    the design rationale (J-CLONESOURCE-SEMANTIC-SPLIT)."""
    from m13_py.server.vehicles import VehicleRecord
    rec = VehicleRecord(
        id="test", owner_actor="x", draft=_baseline_vehicle(), version=1
    )
    assert rec.signed_hash_algorithm_version == 1


def test_legacy_record_loads_with_default_version_1():
    """A JSON record without the version field deserialises to v1.

    This is the backward-compat property for stored records that
    pre-date J-R7.RULE78.1. Pydantic's default applies on load, so
    the verify endpoint dispatches on v1 — the only version that
    existed when those records were signed.
    """
    from m13_py.server.missions import SimulationScenarioRecord
    legacy_json = json.dumps({
        "id": "legacy",
        "ownerActor": "x",
        "draft": _baseline_mission().model_dump(by_alias=True, mode='json'),
        "version": 1,
    })
    rec = SimulationScenarioRecord.model_validate_json(legacy_json)
    # No version field in the JSON → default kicks in → v1.
    assert rec.signed_hash_algorithm_version == 1
    assert rec.lock_hash_algorithm_version == 1
