"""J-R7.RULE14.MIX — Vehicle PATCH mixed snake/camel-shape drift closure.

Rule #14 (Cross-Language Schema Parity) F10 founding-instance closure
(2026-06-04, the same kind of fault that founded Rule #14 itself,
surfaced by the deep-merge upgrade landed in J-R7.RULE71.1).

Background
----------
The TypeScript ``VehicleDraft`` interfaces (e.g. ``FrameSpec``,
``_MassAnchor``) mix snake_case and camelCase keys:

  interface FrameSpec {
      length_m: number          // ← snake (matches Python field name)
      diameter_m: number        // ← snake
      finenessRatio: number     // ← camel (matches Python alias)
      wallThicknessMm: number   // ← camel
  }

Both shapes are individually accepted by Pydantic because
``CamelAliasModel`` sets ``populate_by_name=True`` — the field name and
the alias are both valid inputs. What Pydantic does NOT accept is BOTH
names for the same field in the same input dict — that trips
``extra_forbidden``.

The collision is created downstream by ``_merge_patch``:
  1. ``base = rec.draft.model_dump(by_alias=True, ...)`` emits the full
     draft in camelCase aliases (``frame.lengthM`` etc.).
  2. ``_deep_merge(base, patch)`` walks the patch verbatim — adding
     ``frame.length_m`` (snake from the TS) alongside the existing
     ``frame.lengthM`` (camel from the base).
  3. ``VehicleDraft.model_validate(merged)`` chokes on the duplicate.

Before J-R7.RULE71.1's deep merge, ``_merge_patch`` was a SHALLOW
``base[k] = v`` that REPLACED ``base.frame`` entirely — Pydantic only
ever saw the patch shape, so the mixed naming was masked.

Fix
---
``_normalize_patch_keys()`` walks the patch recursively and rewrites
any snake_case key to its camelCase alias (via the same ``to_camel``
rule the ``CamelAliasModel`` alias generator uses). Applied BEFORE the
``_deep_merge``, this canonicalises the patch shape so the merged dict
holds exactly one entry per field — the value-from-patch overwrites
the value-from-base cleanly.

These tests verify the fix end-to-end through the FastAPI TestClient
(wire-level, per Rule #14: "no mocked schema parity"). They cover:

* The founding mixed-shape scenario (``length_m`` + ``wallThicknessMm``
  in the same patch object).
* Pure snake_case-only patches (the contract Pydantic always supported
  via ``populate_by_name=True``).
* Pure camelCase-only patches (the alias-driven path).
* Sibling-key preservation (Rule #71 deep-merge contract stays intact
  through the normalisation step).
* String VALUES with underscores survive verbatim — only KEYS are
  canonicalised (catalog ids like ``aim9_lite`` keep their underscore).
* Lists of nested dicts (``stages[*].mass_properties``) get canonicalised
  at every depth.
* Typo keys with underscores fail loud with ``extra_forbidden`` on the
  CANONICALISED key (e.g. ``lenght_m`` → ``lenghtM`` → 422), keeping
  Pydantic's existing error-reporting useful.

@req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #14 + Rule #15
"""
from __future__ import annotations

import os

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.vehicles import (  # noqa: E402
    VehicleDraft,
    _normalize_patch_keys,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _client() -> TestClient:
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post(
        "/api/auth/login",
        json={"username": "operator", "password": "operator"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_with_complete_frame(client: TestClient, token: str) -> str:
    """Create a vehicle with a populated nested ``frame`` so partial
    PATCHes can target a single child without re-stating the siblings.
    The initial draft uses pure camelCase aliases (the canonical wire
    shape the server emits); the mixed-shape patterns surface later in
    the PATCH stage.
    """
    body = {
        "name": "MixTest",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.0,
            "diameterM": 0.13,
            "finenessRatio": 7.69,
            "wallThicknessMm": 2.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Boost",
                "finConfig": "X",
                "finCount": 4,
            }
        ],
        "massProperties": {
            "wet": {
                "massKg": 12.5,
                "cgXM": 0.5,
                "inertiaKgm2": [0.5, 0.5, 0.05],
            },
            "dry": {
                "massKg": 8.0,
                "cgXM": 0.45,
                "inertiaKgm2": [0.4, 0.4, 0.04],
            },
        },
    }
    r = client.post("/api/vehicles", json=body, headers=_bearer(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# 1) The founding mixed-shape PATCH (the exact bug the screenshot showed)
# ---------------------------------------------------------------------------


def test_patch_with_mixed_snake_and_camel_keys_succeeds():
    """The TS ``FrameSpec`` mixes ``length_m`` (snake) +
    ``wallThicknessMm`` (camel). Before the fix this returned 422 with
    ``frame.length_m: Extra inputs are not permitted`` because the deep
    merge produced ``{lengthM: 1.0, length_m: 1.5}`` simultaneously.
    The fix normalises ``length_m → lengthM`` before the merge, so the
    PATCH lands cleanly.
    """
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    patch = {
        "frame": {
            "length_m": 1.5,         # snake (Python field name)
            "diameter_m": 0.14,      # snake
            "finenessRatio": 10.71,  # camel (Python alias)
            "wallThicknessMm": 2.5,  # camel
        },
        "massProperties": {
            "wet": {
                "mass_kg": 15.0,     # snake
                "cg_x_m": 0.55,      # snake
                "inertia_kgm2": [0.6, 0.6, 0.06],
            },
            "dry": {
                "mass_kg": 9.0,
                "cg_x_m": 0.50,
                "inertia_kgm2": [0.5, 0.5, 0.05],
            },
        },
    }
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text

    body = r.json()
    # Every value from the patch must have landed — the merge must NOT
    # have kept the base value because of a key-name collision.
    assert body["draft"]["frame"]["lengthM"] == 1.5
    assert body["draft"]["frame"]["diameterM"] == 0.14
    assert body["draft"]["frame"]["finenessRatio"] == 10.71
    assert body["draft"]["frame"]["wallThicknessMm"] == 2.5
    assert body["draft"]["massProperties"]["wet"]["massKg"] == 15.0
    assert body["draft"]["massProperties"]["wet"]["cgXM"] == 0.55
    assert body["draft"]["massProperties"]["dry"]["massKg"] == 9.0


# ---------------------------------------------------------------------------
# 2) Pure snake_case-only PATCH (the contract Pydantic always supported)
# ---------------------------------------------------------------------------


def test_patch_with_pure_snake_case_keys_succeeds():
    """``populate_by_name=True`` lets callers use Python field names
    verbatim. The fix must not break this — the normalisation is a
    no-op when every key is already snake_case (apart from the
    canonicalisation to camelCase, which lines up with the base shape
    instead of colliding with it)."""
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    patch = {
        "frame": {
            "length_m": 2.0,
            "diameter_m": 0.15,
            "fineness_ratio": 13.33,
            "wall_thickness_mm": 3.0,
        },
    }
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["frame"]["lengthM"] == 2.0
    assert body["draft"]["frame"]["diameterM"] == 0.15
    assert body["draft"]["frame"]["finenessRatio"] == 13.33
    assert body["draft"]["frame"]["wallThicknessMm"] == 3.0


# ---------------------------------------------------------------------------
# 3) Pure camelCase-only PATCH (the alias-driven path)
# ---------------------------------------------------------------------------


def test_patch_with_pure_camel_case_keys_succeeds():
    """The canonical wire shape — the path the JIHAD frontend SHOULD
    converge on once Rule #14 is enforced TS-side too. The fix's
    normaliser passes camelCase keys through unchanged (no underscore,
    no rewrite)."""
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    patch = {
        "frame": {
            "lengthM": 3.0,
            "diameterM": 0.16,
            "finenessRatio": 18.75,
            "wallThicknessMm": 3.5,
        },
    }
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"]["frame"]["lengthM"] == 3.0
    assert body["draft"]["frame"]["diameterM"] == 0.16


# ---------------------------------------------------------------------------
# 4) Sibling-key preservation through normalisation (Rule #71 contract)
# ---------------------------------------------------------------------------


def test_partial_patch_preserves_sibling_keys_via_deep_merge():
    """Rule #71's deep merge must keep working through the normalisation
    layer — a patch that touches only ``frame.length_m`` must NOT drop
    ``frame.diameter_m`` or ``frame.wall_thickness_mm`` (this was
    exactly the SG-7 lost-update scenario Rule #71 closed)."""
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    patch = {"frame": {"length_m": 4.0}}  # ONLY length, in snake_case
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # The patched value lands…
    assert body["draft"]["frame"]["lengthM"] == 4.0
    # …and the untouched siblings are preserved.
    assert body["draft"]["frame"]["diameterM"] == 0.13
    assert body["draft"]["frame"]["wallThicknessMm"] == 2.0
    assert body["draft"]["frame"]["finenessRatio"] == 7.69


# ---------------------------------------------------------------------------
# 5) String values with underscores survive verbatim (only keys mutate)
# ---------------------------------------------------------------------------


def test_string_values_with_underscores_pass_through_untouched():
    """The normaliser walks KEYS, not VALUES — catalog ids like
    ``aim9_lite`` must keep their underscore through the round-trip
    (otherwise every clone would 404 the wrong catalog after PATCH).
    """
    c = _client()
    tok = _login(c)

    # Create a clone-source draft so we can PATCH name (a string value).
    body = {
        "name": "ClonedRocket",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": "aim9_lite",
        "missionClass": "single-stage",
    }
    r = c.post("/api/vehicles", json=body, headers=_bearer(tok))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]

    # PATCH ``name`` to a string that itself contains an underscore.
    patch = {"name": "renamed_with_underscore"}
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # The string value is preserved byte-for-byte.
    assert body["draft"]["name"] == "renamed_with_underscore"
    # And the catalog id stayed correct (camelCase alias in the
    # response, value unchanged from the create call).
    assert body["draft"]["cloneSource"] == "aim9_lite"


# ---------------------------------------------------------------------------
# 6) Typo keys with underscores fail loud (no silent acceptance)
# ---------------------------------------------------------------------------


def test_typo_snake_key_fails_loud_with_extra_forbidden():
    """The normalisation must NOT swallow typos — a key like
    ``lenght_m`` (operator typo) gets canonicalised to ``lenghtM`` and
    Pydantic rejects it cleanly with ``extra_forbidden``. The operator
    sees the canonicalised form in the error so they can spot the typo
    (the camelCase form is the canonical wire shape they should fix).
    """
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    patch = {"frame": {"lenght_m": 5.0}}  # ← typo
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    # The error references the canonicalised key (``lenghtM``) — that's
    # what Pydantic actually rejected, and it matches the canonical
    # wire convention the operator should adopt.
    assert any(
        "lenghtM" in str(err.get("loc", ""))
        or "lenghtM" in str(err.get("msg", ""))
        or "lenghtM" in str(err)
        for err in detail
    ), detail


# ---------------------------------------------------------------------------
# 7) Lists of nested dicts get canonicalised at every depth
# ---------------------------------------------------------------------------


def test_list_of_nested_dicts_recurses_correctly():
    """``stages[*].mass_properties.wet.mass_kg`` exercises the recursion
    through a list of objects. Each list element is a dict; each dict's
    keys must be normalised independently."""
    c = _client()
    tok = _login(c)
    vid = _create_with_complete_frame(c, tok)

    # PATCH a per-stage mass_properties block with mixed keys.
    patch = {
        "stages": [
            {
                "index": 1,
                "name": "Boost",
                "finConfig": "X",
                "finCount": 4,
                "mass_properties": {            # snake parent
                    "wet": {
                        "mass_kg": 11.0,        # snake nested
                        "cgXM": 0.52,           # camel nested (mixed)
                        "inertia_kgm2": [0.55, 0.55, 0.055],
                    },
                    "dry": {
                        "massKg": 7.5,          # camel
                        "cg_x_m": 0.47,         # snake (mixed)
                        "inertia_kgm2": [0.45, 0.45, 0.045],
                    },
                },
            }
        ],
    }
    r = c.patch(
        f"/api/vehicles/{vid}/draft",
        json=patch,
        headers=_bearer(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    stage = body["draft"]["stages"][0]
    assert stage["massProperties"]["wet"]["massKg"] == 11.0
    assert stage["massProperties"]["wet"]["cgXM"] == 0.52
    assert stage["massProperties"]["dry"]["massKg"] == 7.5
    assert stage["massProperties"]["dry"]["cgXM"] == 0.47


# ---------------------------------------------------------------------------
# 8) Unit test of the helper itself (no FastAPI round-trip)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "input_patch,expected_output",
    [
        # Pure snake → all canonicalised.
        (
            {"frame": {"length_m": 1.0, "wall_thickness_mm": 2.0}},
            {"frame": {"lengthM": 1.0, "wallThicknessMm": 2.0}},
        ),
        # Pure camel → unchanged.
        (
            {"frame": {"lengthM": 1.0, "wallThicknessMm": 2.0}},
            {"frame": {"lengthM": 1.0, "wallThicknessMm": 2.0}},
        ),
        # Mixed → both end up camel.
        (
            {"frame": {"length_m": 1.0, "wallThicknessMm": 2.0}},
            {"frame": {"lengthM": 1.0, "wallThicknessMm": 2.0}},
        ),
        # Snake collision with camel — camel wins (dict overwrite order).
        # ``length_m`` (1.0) is rewritten to ``lengthM`` and the existing
        # ``lengthM`` (2.0) overwrites it second. Documents the "last
        # key wins" behaviour for the rare two-form patch.
        (
            {"frame": {"length_m": 1.0, "lengthM": 2.0}},
            {"frame": {"lengthM": 2.0}},
        ),
        # String VALUES with underscores stay verbatim.
        (
            {"cloneSource": "aim9_lite", "name": "renamed_value"},
            {"cloneSource": "aim9_lite", "name": "renamed_value"},
        ),
        # List of dicts — each element walked independently.
        (
            {"stages": [{"mass_properties": {"wet": {"mass_kg": 5.0}}}]},
            {"stages": [{"massProperties": {"wet": {"massKg": 5.0}}}]},
        ),
        # None values are scalars — pass through.
        (
            {"frame": {"length_m": None}},
            {"frame": {"lengthM": None}},
        ),
    ],
)
def test_normalize_patch_keys_table_driven(input_patch, expected_output):
    """Direct table-driven test of the normalisation helper. Exhaustively
    documents the canonicalisation contract so any future regression
    fails this test FIRST (before the integration tests above).

    All cases here root from ``VehicleDraft`` (a ``CamelAliasModel`` —
    rewrite enabled). The opposite case (``BaseModel`` root, rewrite
    disabled) is covered by
    ``test_basemodel_subtree_keys_pass_through_verbatim`` below.
    """
    assert _normalize_patch_keys(input_patch, VehicleDraft) == expected_output


def test_basemodel_subtree_keys_pass_through_verbatim():
    """Schema-aware contract: when the recursion enters a sub-tree
    rooted in a plain ``BaseModel`` (no alias generator) — e.g.
    ``StagePreviewInput`` under ``StageSpec.propulsion`` — the snake
    keys MUST stay snake. Rewriting them would force Pydantic to choose
    between ``Field required`` (for the original ``dry_mass_kg``) and
    ``extra_forbidden`` (for the rewritten ``dryMassKg``) — which is
    exactly the regression the first iteration of the fix introduced.
    """
    patch = {
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                # ``StageSpec`` (CamelAliasModel) — `propulsion` is the
                # field name; the value descends into StagePreviewInput
                # (plain BaseModel).
                "propulsion": {
                    "name": "M1",
                    "kind": "solid",
                    # These keys MUST stay snake — StagePreviewInput
                    # declares them as ``dry_mass_kg`` / etc. with no
                    # alias to rewrite to.
                    "dry_mass_kg": 4.0,
                    "propellant_mass_kg": 6.0,
                    "solid": {
                        "nominal_thrust_N": 800.0,
                        "isp_s": 230.0,
                        "burn_time_s": 1.5,
                    },
                },
            }
        ]
    }
    normalised = _normalize_patch_keys(patch, VehicleDraft)
    propulsion = normalised["stages"][0]["propulsion"]
    # StagePreviewInput keys are preserved verbatim — no rewrite.
    assert propulsion["dry_mass_kg"] == 4.0
    assert propulsion["propellant_mass_kg"] == 6.0
    assert propulsion["solid"]["nominal_thrust_N"] == 800.0
    assert propulsion["solid"]["isp_s"] == 230.0
    assert propulsion["solid"]["burn_time_s"] == 1.5
    # The parent (StageSpec) keys WERE camel already — also preserved.
    assert normalised["stages"][0]["finConfig"] == "X"
    assert normalised["stages"][0]["finCount"] == 4
