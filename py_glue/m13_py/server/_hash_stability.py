"""Versioned hashing primitives (Rule #78 — Hash Stability Under Schema Evolution).

J-R7.RULE78.1 founding closure — the contract Rule #78 enforces:

  "Every Pydantic model that carries a `signed_hash` (SimulationScenarioDraft,
   VehicleDraft, and future signed release artifacts) must hash through
   a *versioned* recipe so future schema evolution can add new fields
   without invalidating already-signed records."

The blind spot Rule #78 closes (D-MIS-8):

  * Today  — ``SimulationScenarioDraft`` has 12 fields. Operator signs.
              ``signed_hash`` is computed over a JSON dump with
              ``exclude_none=True``. Stored.
  * Tomorrow — Developer adds ``mission_priority: Optional[str] = None``
              (default None ⇒ excluded ⇒ hash unchanged ✅).
  * Day-after — Developer flips default to ``Field("normal", ...)``
              for UX. Stored records still don't carry the field, but
              Pydantic now fills it with ``"normal"`` on load. The
              hash recomputes to a DIFFERENT value. ``verify-provenance``
              fails silently — the auditor reads "signature mismatch"
              for a record the operator never touched.

The fix is *not* "freeze the algorithm forever" (that prevents
all future improvements). It's "tag each signature with the algorithm
version that produced it, so verification can dispatch on the tag":

  * Signed records carry ``signed_hash_algorithm_version: int`` (default 1).
  * Manifests carry ``draft_hash_algorithm_version: int`` (default 1).
  * v1 is the recipe in use at J-R7.RULE78.1 founding — frozen forever.
  * Future v2 (if needed) lands alongside v1, plus a migration script
    that walks every stored record + recomputes ``signed_hash`` under
    v2 + bumps ``signed_hash_algorithm_version``.

Three layers, smallest to largest:

  1. **Pure functions** — ``compute_draft_hash_v1`` / ``compute_manifest_hash_v1``
     are the canonical implementations. Same recipe the legacy
     ``vehicles._draft_hash`` / ``missions._draft_hash`` /
     ``_provenance.manifest_hash`` used pre-fix, just pulled into one
     place so all three surfaces share it (Rule #23 — Reusability).

  2. **Dispatchers** — ``dispatch_draft_hash(payload, exclude_keys, version)``
     and ``dispatch_manifest_hash(model, version)`` route to the
     versioned implementation. ``UnknownDraftHashAlgorithmError`` /
     ``UnknownManifestHashAlgorithmError`` raise loudly (Rule #13)
     on unknown versions — a corrupt or future-version record
     surfaces immediately instead of silently using the wrong algo.

  3. **Stability fixtures** — ``HASH_STABILITY_FIXTURES.yaml`` (in
     ``docs/system/``) carries frozen exemplar drafts + their expected
     hashes for every (kind, version) pair. ``tools/check_hash_stability.py``
     re-runs the pure functions on the fixtures + asserts byte-identical
     output — any accidental schema change that would break stored
     records is caught at PR time, not in production audit.

@req Rule #78 (Hash Stability Under Schema Evolution Discipline)
     + Rule #23 (Reusability — single recipe, multi-surface)
     + Rule #13 (Fail-Loud — unknown versions raise, not silently mis-hash)
     + Rule #20 (Determinism — bit-identical hashes across runs)
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, Optional, Set, Union

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Current algorithm versions (frozen + tracked here as the single source).
# Bumping either constant requires:
#   1. A new ``compute_{draft,manifest}_hash_vN`` implementation alongside v1.
#   2. New entries in ``docs/system/HASH_STABILITY_FIXTURES.yaml`` for vN.
#   3. A migration script in ``tools/migrate_hash_schema.py`` walking every
#      stored record + recomputing under vN + bumping the per-record version.
#   4. The relevant Pydantic model field defaults bumped to vN AFTER the
#      migration completes so newly-signed records use vN; old records
#      keep their captured version and still verify via the v1 branch.
# ---------------------------------------------------------------------------

CURRENT_DRAFT_HASH_VERSION: int = 1
"""Version stamped into newly-built manifests by ``_build_*_sign_manifest()``."""

CURRENT_MANIFEST_HASH_VERSION: int = 2
"""Version stamped into newly-signed records by ``sign_*`` endpoints.

J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) bumped the manifest hash to
v2 because ``CatalogSnapshot`` grew a new ``lineage_kind`` field that
participates in the canonical JSON. Legacy v1 records continue to
verify via :func:`compute_manifest_hash_v1`, which strips the new
field before hashing so the bytes hash bit-identically to the
pre-plan recipe (Rule #78 — Hash Stability Under Schema Evolution).
New records sign under v2 (:func:`compute_manifest_hash_v2`), which
keeps the field — that label is the §54-class leak fix the plan
ships."""


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class HashStabilityError(RuntimeError):
    """Base for every Rule #78 failure mode.

    Callers may catch this to handle any hash-stability failure
    uniformly (e.g. a verify endpoint that wants to surface either
    "unknown algo" or "version not yet implemented" as a single
    HTTP 422 with rule attribution)."""


class UnknownDraftHashAlgorithmError(HashStabilityError):
    """The requested draft-hash algorithm version is not implemented.

    Raised by :func:`dispatch_draft_hash` when ``version`` is outside
    the set ``{1, ..., CURRENT_DRAFT_HASH_VERSION}``. A record claiming
    a version newer than the server knows about is either corrupt or
    from a future deployment — fail loudly (Rule #13) so it surfaces
    in the audit instead of silently hashing under v1."""


class UnknownManifestHashAlgorithmError(HashStabilityError):
    """The requested manifest-hash algorithm version is not implemented.

    Mirror of :class:`UnknownDraftHashAlgorithmError` for the outer
    layer (the manifest hash, used as the ``signed_hash`` on Records)."""


# ---------------------------------------------------------------------------
# Pure recipes — frozen at J-R7.RULE78.1 founding.
#
# NEVER modify the bodies of these functions. Changes break every
# stored signature. To change behaviour, add ``compute_*_hash_v2``
# alongside, route to it via dispatcher, and ship a migration.
# ---------------------------------------------------------------------------


def compute_draft_hash_v1(
    payload: Union[BaseModel, Dict[str, Any]],
    exclude_keys: Optional[Iterable[str]] = None,
) -> str:
    """Canonical draft-hash recipe v1 — frozen forever.

    Steps (identical to pre-J-R7.RULE78.1 ``vehicles._draft_hash`` /
    ``missions._draft_hash``):

      1. ``payload.model_dump(by_alias=True, mode="json",
                              exclude_none=True)`` — camelCase, JSON
         primitives only, drop any field whose runtime value is
         ``None``. Adding ``Optional[X] = None`` fields later is
         safe BECAUSE of ``exclude_none=True``.
      2. Pop authoring-metadata keys (``createdAt``, ``lastEditedAt``,
         etc. — the caller decides the set via ``exclude_keys``).
      3. ``json.dumps(..., sort_keys=True, separators=(",", ":"))``
         — deterministic key order + minimum-whitespace = bit-identical
         output across Python versions.
      4. SHA-256, hex-encoded.

    ``payload`` may be a Pydantic model OR a pre-dumped ``dict`` (the
    latter lets tests + migration scripts feed in a fixture directly
    without round-tripping through Pydantic, useful when the model
    schema has evolved and the fixture must hash under v1 anyway).
    """
    if isinstance(payload, BaseModel):
        dump = payload.model_dump(by_alias=True, mode="json", exclude_none=True)
    else:
        # Caller already produced the canonical dict.
        dump = dict(payload)
    if exclude_keys:
        for key in exclude_keys:
            dump.pop(key, None)
    blob = json.dumps(dump, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def compute_manifest_hash_v1(model: BaseModel) -> str:
    """Canonical manifest-hash recipe v1 — frozen forever.

    Steps (identical to pre-J-R7.RULE78.1 ``_provenance.manifest_hash``):

      1. ``model.model_dump_json(by_alias=True, exclude_none=False)``
         — camelCase, EVERY field present (including ``None``-valued
         optional fields). The manifest hash binds the FULL shape;
         the *draft* hash inside the manifest is where ``exclude_none``
         lives.
      2. Round-trip through ``json.loads`` + ``json.dumps(sort_keys=True,
         separators=(",", ":"))`` — independent of Pydantic's
         serialisation ordering quirks, so an offline verifier with
         just the manifest JSON + a JSON parser reproduces the hash
         bit-identically.
      3. SHA-256, hex-encoded.

    J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — when the schema later
    grew :class:`CatalogSnapshot.lineage_kind`, the v1 recipe was
    augmented to STRIP that field before hashing (and only that field)
    so legacy v1 records continue to verify bit-identically to the
    pre-plan canonical bytes. The strip is post-serialisation +
    pre-canonicalisation so the recipe stays "frozen" semantically —
    a legacy record's hash is what it would have been pre-plan.

    Used by ``vehicles.sign_vehicle`` and ``missions.{sign_simulation_scenario,
    lock_simulation_scenario_selection}`` to populate ``signed_hash`` / ``lock_hash``.
    """
    raw = model.model_dump_json(by_alias=True, exclude_none=False)
    parsed = json.loads(raw)
    _strip_v2_only_fields(parsed)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _strip_v2_only_fields(parsed: Any) -> None:
    """Drop fields that v1 records never carried, in-place.

    Currently only ``catalogSnapshot.lineageKind``
    (J-CLONESOURCE-SEMANTIC-SPLIT). Adding more here is the explicit
    knob a future maintainer turns when a v3 introduces another
    audit-only field.
    """
    snap = parsed.get("catalogSnapshot") if isinstance(parsed, dict) else None
    if isinstance(snap, dict):
        snap.pop("lineageKind", None)


def compute_manifest_hash_v2(model: BaseModel) -> str:
    """Canonical manifest-hash recipe v2 (J-CLONESOURCE-SEMANTIC-SPLIT).

    Identical to v1 EXCEPT the v2 recipe keeps the new
    ``catalogSnapshot.lineageKind`` field in the canonical JSON. This
    is the recipe the post-plan ``sign_*`` endpoints stamp into every
    new record; legacy records (without ``lineage_kind`` on the wire)
    continue to verify via v1.

    The label is the §54-class leak fix the plan ships — a future
    verifier can answer "did this signature attest to a library clone
    or a family-default representative?" by reading the lineage label
    off the signed envelope.
    """
    raw = model.model_dump_json(by_alias=True, exclude_none=False)
    parsed = json.loads(raw)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


# ---------------------------------------------------------------------------
# Dispatchers — entry points for every caller.
#
# The version parameter defaults to the CURRENT_* constant, so existing
# callsites that don't pass ``version`` get the current algorithm. The
# verify endpoint, by contrast, MUST pass the per-record version it
# loaded from the manifest / record so legacy records hash via the
# legacy algorithm.
# ---------------------------------------------------------------------------


def dispatch_draft_hash(
    payload: Union[BaseModel, Dict[str, Any]],
    *,
    exclude_keys: Optional[Iterable[str]] = None,
    version: int = CURRENT_DRAFT_HASH_VERSION,
) -> str:
    """Route to the requested draft-hash algorithm version.

    Raises :class:`UnknownDraftHashAlgorithmError` if ``version`` is
    outside the supported set. The set is closed: adding a new branch
    here is the explicit knob a future maintainer turns when bumping.
    """
    if version == 1:
        return compute_draft_hash_v1(payload, exclude_keys)
    if version == 2:
        # J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — manifest hash
        # bumped to v2 to include the new lineage_kind field, but the
        # DRAFT hash recipe is unchanged (the lineage_kind lives on the
        # snapshot, not on the draft). Callers that pass `version` from
        # ``rec.signed_hash_algorithm_version`` reach this branch with
        # version=2 post-plan; route to v1 so they reproduce the same
        # draft hash that v1 records produced. The two surfaces share
        # a version field by accident of history — v1 records and v2
        # records both hash the draft identically.
        return compute_draft_hash_v1(payload, exclude_keys)
    raise UnknownDraftHashAlgorithmError(
        f"draft-hash algorithm version {version} is not implemented "
        f"(supported: 1..{CURRENT_DRAFT_HASH_VERSION}). The record "
        f"claiming this version is either corrupt or from a future "
        f"deployment — investigate before re-verifying."
    )


def dispatch_manifest_hash(
    model: BaseModel,
    *,
    version: int = CURRENT_MANIFEST_HASH_VERSION,
) -> str:
    """Route to the requested manifest-hash algorithm version.

    Raises :class:`UnknownManifestHashAlgorithmError` on unknown
    versions — same fail-loud semantics as
    :func:`dispatch_draft_hash`.
    """
    if version == 1:
        return compute_manifest_hash_v1(model)
    if version == 2:
        return compute_manifest_hash_v2(model)
    raise UnknownManifestHashAlgorithmError(
        f"manifest-hash algorithm version {version} is not implemented "
        f"(supported: 1..{CURRENT_MANIFEST_HASH_VERSION}). The record "
        f"claiming this version is either corrupt or from a future "
        f"deployment — investigate before re-verifying."
    )


# ---------------------------------------------------------------------------
# Helpers exposed for tests + migrations
# ---------------------------------------------------------------------------


def supported_draft_hash_versions() -> Set[int]:
    """Return the set of draft-hash versions this server can compute.

    Used by the migration tool to validate that the deployment ships
    BOTH the source + target versions before running, so a half-built
    deployment can't silently leave records hashed under a version it
    can no longer verify."""
    return {1}


def supported_manifest_hash_versions() -> Set[int]:
    """Return the set of manifest-hash versions this server can compute."""
    return {1, 2}


__all__ = [
    # Constants
    "CURRENT_DRAFT_HASH_VERSION",
    "CURRENT_MANIFEST_HASH_VERSION",
    # Exceptions
    "HashStabilityError",
    "UnknownDraftHashAlgorithmError",
    "UnknownManifestHashAlgorithmError",
    # Pure recipes
    "compute_draft_hash_v1",
    "compute_manifest_hash_v1",
    "compute_manifest_hash_v2",
    # Dispatchers
    "dispatch_draft_hash",
    "dispatch_manifest_hash",
    # Helpers
    "supported_draft_hash_versions",
    "supported_manifest_hash_versions",
]
