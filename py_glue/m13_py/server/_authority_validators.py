"""Shared authority-reference validators (Rule #76 Authority Chain Validation Discipline).

J-R7.RULE76.MISSIONS founding instance (D-MIS-4 closure, 2026-06-04) —
the lock endpoint historically accepted ANY string in
``rocket_id`` / ``board_id`` / ``algorithms.{control,guidance,nav,
allocation}_id``. The validator on the Pydantic side only checked
``min_length=1, max_length=64`` so a payload like::

    {
      "algorithms": {
        "controlId":  "FAKE_CONTROLLER_THAT_DOES_NOT_EXIST",
        "guidanceId": "ghost_law",
        "navId":      "imaginary_filter",
        "allocationId": "make_believe_mixer",
      },
      "boardId":  "nonexistent_board",
      "rocketId": "deleted_rocket",
    }

was accepted, Ed25519-signed, and persisted. The downstream
``burn.py`` either failed at compile time (best case — a loud error
caught by the developer) or silently fell back to a default rocket /
board / algorithm (worst case — firmware flies for a vehicle the
operator never intended, the audit chain shows a "successful" lock,
and the certification reviewer has no way to detect the substitution).

The comment in ``LockedAlgorithms`` justified the laxity as "so the
lock survives a backend rename on a stale frozen record" — but the
correct mechanism for rename / deprecation is :doc:`DEPRECATIONS.yaml`
(Rule #24), not "accept anything". The two are not the same: the
DEPRECATIONS lane keeps an OLD id valid by aliasing it to the NEW
runtime class; "accept anything" keeps a TYPO id valid by silently
swapping it for a default.

This module is the single source of truth for "is this entity real?"
across every signed authority decision (lock / approve / release):

  1. :func:`validate_rocket_exists` — rocket folder under
     :func:`_provenance.catalog_root` (``web/public/data/rocket_models/``
     in production; test override via ``JIHAD_CATALOG_PATH``).

  2. :func:`validate_board_exists` — board folder under
     :func:`_provenance.board_root` (``embedded/boards/`` in
     production; test override via ``JIHAD_BOARDS_PATH``).

  3. :func:`validate_algorithm_exists` — id present in the factory
     dispatch table for its kind (control / guidance / nav /
     allocation). The tables live in :mod:`gnc_factories` and are the
     same lookups that ``build_*_backend`` use at run time, so an id
     that passes this validator is guaranteed to be a real backend
     the runner can instantiate (Rule #16 reachability — the lock
     cannot freeze a string the runner will reject at burn time).

  4. :func:`resolve_deprecated_alias` — the DEPRECATIONS lane. If
     an id is a known legacy alias (Rule #24 deprecation entries with
     ``kind: algorithm``), the validator returns the canonical
     replacement so the caller can record a warning AND keep going
     instead of rejecting.

Each validator raises a distinct subclass of :class:`AuthorityError`
so the endpoint can translate the failure into a precise HTTP 422
detail naming WHICH field is invalid and WHY. The
``HTTPException(detail=)`` envelope mirrors the Rule #70 / #71 shape
(``message`` + ``reason`` + ``rule`` + per-field context) so the UI
can render an actionable error without parsing free-text.

Why a separate module from :mod:`_provenance`?

  * Provenance asks "what bytes were in this file at sign time?"
    — it READS the entity once we know it exists.
  * Authority asks "does the operator's reference point at a real
    entity?" — it CHECKS THAT IT EXISTS before anyone reads it.

The two layers compose: every lock first goes through the authority
gate (this module → 422 on missing entity) then through the provenance
builder (:mod:`_provenance` → 422 on missing files / drift). Without
the authority gate the provenance builder's "rocket folder not found"
gets attributed to Rule #67 (provenance) when the real cause is
Rule #76 (no such rocket); the operator-facing remediation is
different, and the audit row should name the correct rule.

@req Rule #76 (Authority Chain Validation Discipline) +
     Rule #23 (Reusability — single module shared by every authority
     endpoint: lock today, burn / cert_pack tomorrow) +
     Rule #13 (Fail-Loud — every failure raises a typed exception
     the endpoint translates into HTTP 422 with operator-facing
     remediation) +
     Rule #24 (DEPRECATIONS lane — the correct mechanism for legacy
     ids, replacing the "accept any string" backdoor) +
     Rule #16 (Runtime Reachability — every accepted id resolves to
     a runner-instantiable backend).
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, FrozenSet, Literal, Optional, Tuple

import yaml

from . import _provenance


# ---------------------------------------------------------------------------
# Exceptions — typed so the endpoint can attribute each failure mode
# to the right HTTP 422 detail envelope (Rule #13 + the Rule #70 /
# #71 envelope contract).
# ---------------------------------------------------------------------------


class AuthorityError(ValueError):
    """Base for every "the operator references something that
    isn't there" failure. Inherits :class:`ValueError` so Pydantic
    field validators that re-raise see it as a validation error
    (422 path) rather than a 500.

    The ``rule`` attribute names the AGENTS.md rule that the
    failure violates — the endpoint embeds it in the HTTP detail so
    operators (and the audit row) know which contract was breached."""

    rule: str = "Rule #76 — Authority Chain Validation Discipline"


class RocketNotFoundError(AuthorityError):
    """Rocket folder doesn't exist under :func:`_provenance.catalog_root`.

    Operator referenced a rocket id that's not in the catalog. The
    catastrophic D-MIS-4 scenario was: the rocket WAS in the catalog
    at lock time, then someone deleted it from the fleet — the lock
    survives but the firmware build either fails or silently falls
    back to a default. Catching the missing-rocket case at sign /
    lock time is the only point where the audit chain can refuse
    cleanly."""


class BoardNotFoundError(AuthorityError):
    """Board folder doesn't exist under :func:`_provenance.board_root`.

    Same shape as :class:`RocketNotFoundError` for the board surface
    — operator chose a board id that has no manifest on disk. The
    board catalog (``shared/schemas/board_catalog.generated.json``)
    is regenerated from the folders by
    ``tools/sync_board_catalog.py``, so a folder that exists on
    disk is guaranteed to be in the catalog; conversely an id
    that's missing from the folder set is guaranteed unsupported."""


class AlgorithmNotFoundError(AuthorityError):
    """Algorithm id isn't registered in the factory dispatch table
    for its kind.

    The ``kind`` attribute is one of ``"control"`` / ``"guidance"``
    / ``"nav"`` / ``"allocation"`` so the HTTP detail can name the
    specific field that's invalid. The factory tables live in
    :mod:`gnc_factories` (``_NAV_TABLE`` / ``_GUIDANCE_TABLE`` /
    ``_CONTROL_TABLE`` / ``_ALLOC_TABLE``) — using them as the
    source of truth means any backend the runner can instantiate is
    automatically a valid lock target, and any id the runner would
    reject is rejected here instead of at burn time."""

    def __init__(self, message: str, *, kind: str, value: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.value = value


class ToolchainNotFoundError(AuthorityError):
    """The build server's compiler isn't in TOOLCHAIN_ALLOW_LIST.yaml.

    Founded J-PIPELINE.RULE76.BURN 2026-06-05 (Rule #76 wider sweep).
    The operator (or the CI) is trying to sign a burn against a
    compiler the certification pipeline has never seen. Rule #87
    rejects the chain at flash time, but Rule #76 rejects it earlier
    at sign_burn so the audit row carries the specific reason
    (unknown toolchain id) rather than the downstream consequence
    (chain incomplete)."""


class ToolchainShaMismatchError(AuthorityError):
    """The allow-list pins a SHA-256, but the captured binary differs.

    More severe than ToolchainNotFoundError — implies tampering,
    a vendor patch, or an undocumented build environment update.
    The audit row carries both the expected + actual SHA so the
    operator (and the next reviewer) can investigate the source."""

    def __init__(
        self,
        message: str,
        *,
        toolchain_id: str,
        expected_sha: str,
        actual_sha: str,
    ) -> None:
        super().__init__(message)
        self.toolchain_id = toolchain_id
        self.expected_sha = expected_sha
        self.actual_sha = actual_sha


# ---------------------------------------------------------------------------
# Rocket + board existence — filesystem checks against the same path
# resolvers the provenance snapshot uses, so the authority gate and
# the snapshot builder never disagree about "what counts as on disk".
# ---------------------------------------------------------------------------


def validate_rocket_exists(rocket_id: str) -> None:
    """Raise :class:`RocketNotFoundError` if no folder for
    ``rocket_id`` lives under :func:`_provenance.catalog_root`.

    Implementation: pure filesystem check (``Path.is_dir``) — no
    YAML parsing, no file hashing, no integrity verification. Those
    happen later in :func:`_provenance.build_catalog_snapshot` (the
    Rule #67 layer) and :func:`catalog_integrity.verify_rocket_integrity`
    (the Rule #68 layer). This validator's only job is "does the
    operator's reference point at a folder that exists?" — fast
    enough to put on the Pydantic field validator AND the endpoint
    pre-check without measurable overhead."""
    root = _provenance.catalog_root() / rocket_id
    if not root.is_dir():
        raise RocketNotFoundError(
            f"rocket_id '{rocket_id}' is not in the catalog at {root.parent}; "
            f"either the rocket was deleted between selection and lock, or "
            f"the id was typed by hand and doesn't match any folder under "
            f"web/public/data/rocket_models/"
        )


def validate_board_exists(board_id: str) -> None:
    """Raise :class:`BoardNotFoundError` if no folder for
    ``board_id`` lives under :func:`_provenance.board_root`.

    Mirror of :func:`validate_rocket_exists` for the board surface.
    Production layout is ``embedded/boards/<board_id>/board.yaml``;
    tests point at a per-test scratch directory via
    ``JIHAD_BOARDS_PATH`` (Rule #42 env naming)."""
    root = _provenance.board_root() / board_id
    if not root.is_dir():
        raise BoardNotFoundError(
            f"board_id '{board_id}' is not in the boards directory at "
            f"{root.parent}; either the board was removed from the fleet, "
            f"the id was typed by hand and doesn't match any folder under "
            f"embedded/boards/, OR a kebab-case ↔ snake_case typo "
            f"(boards use kebab-case slugs — see AGENTS.md §6.4)"
        )


# ---------------------------------------------------------------------------
# Algorithm registry lookups — wraps the factory dispatch tables in
# :mod:`gnc_factories` so this module is the single API surface the
# endpoint imports. The wrapper makes it easy to add the DEPRECATIONS
# lane in one place + the gnc_factories tables stay private.
# ---------------------------------------------------------------------------


AlgorithmKind = Literal["control", "guidance", "nav", "allocation"]


def _registry_for_kind(kind: AlgorithmKind) -> FrozenSet[str]:
    """Return the frozenset of registered ids for ``kind``.

    The factory tables are dicts; we wrap them in :class:`frozenset`
    so the lookup is hashable / immutable + the caller can't mutate
    the registry from the validator return value. Imported lazily to
    avoid a circular import (:mod:`gnc_factories` imports nothing
    from this module today, but a future reusability promotion of
    other authority validators here could create the cycle)."""
    # Lazy import: gnc_factories.py builds the dispatch tables INSIDE
    # the build_* functions (each call rebuilds the lambda closures),
    # so we extract the keys once via dedicated helpers that don't
    # rebuild the lambdas. The helpers live in gnc_factories itself
    # so this module never has to know which lambda token maps to
    # which backend.
    from . import gnc_factories
    loaders = {
        "control": gnc_factories.list_control_backends,
        "guidance": gnc_factories.list_guidance_backends,
        "nav": gnc_factories.list_nav_backends,
        "allocation": gnc_factories.list_allocation_backends,
    }
    try:
        loader = loaders[kind]
    except KeyError as exc:
        raise ValueError(f"unknown algorithm kind '{kind}'") from exc
    return frozenset(loader())


def validate_algorithm_exists(kind: AlgorithmKind, algorithm_id: str) -> None:
    """Raise :class:`AlgorithmNotFoundError` if ``algorithm_id``
    isn't in the dispatch table for ``kind``.

    A DEPRECATIONS lookup (:func:`resolve_deprecated_alias`) runs
    first so a legacy id that's been formally deprecated still
    passes — the caller can then record a warning AND proceed. An
    id that's neither registered nor a known alias is rejected
    loudly (Rule #13)."""
    canonical = resolve_deprecated_alias(kind, algorithm_id) or algorithm_id
    registry = _registry_for_kind(kind)
    if canonical in registry:
        return
    raise AlgorithmNotFoundError(
        f"{kind}_id '{algorithm_id}' is not a registered {kind} backend; "
        f"either the id was typed by hand, OR it was renamed without a "
        f"DEPRECATIONS.yaml entry. Registered ids: "
        f"{', '.join(sorted(registry))}.",
        kind=kind,
        value=algorithm_id,
    )


# ---------------------------------------------------------------------------
# DEPRECATIONS lane (Rule #24)
# ---------------------------------------------------------------------------


_DEPRECATIONS_PATH = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "system"
    / "DEPRECATIONS.yaml"
)


def _load_deprecations() -> Dict[Tuple[str, str], str]:
    """Read ``DEPRECATIONS.yaml`` + return the algorithm aliases.

    Output shape: ``{(kind, deprecated_id): canonical_id}`` so the
    validator can do a single O(1) lookup. Only entries with
    ``kind: algorithm`` AND a ``replacement`` key are aliased here
    — entries for API fields / endpoints / config keys live in the
    same file but don't apply to the lock endpoint."""
    if not _DEPRECATIONS_PATH.is_file():
        return {}
    try:
        raw = yaml.safe_load(_DEPRECATIONS_PATH.read_text(encoding="utf-8"))
    except Exception:  # allow-silent-except: operator-authored YAML; check_deprecation_lane.py is the authoritative file validator, this reader treats malformed → no aliases (J-PIPELINE.RULE76.BURN)
        # The DEPRECATIONS file is operator-authored; a YAML parse
        # error there would otherwise crash the lock endpoint. We
        # treat a malformed file as "no aliases configured" — the
        # check_deprecation_lane.py CI gate is the authoritative
        # validator for the file itself; this module's only job is
        # to read what entries are usable.
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[Tuple[str, str], str] = {}
    for entry in raw.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != "algorithm":
            continue
        target = entry.get("target") or entry.get("field")
        replacement = entry.get("replacement") or entry.get("canonical")
        if not (isinstance(target, str) and isinstance(replacement, str)):
            continue
        # ``target`` shape for algorithm entries: "<kind>:<old_id>"
        # (e.g. "guidance:optimal_pn"). The convention is established
        # by this module — if the YAML uses a different shape the
        # entry is silently skipped (the CI gate enforces shape).
        if ":" not in target:
            continue
        kind, old_id = target.split(":", 1)
        if kind not in {"control", "guidance", "nav", "allocation"}:
            continue
        out[(kind, old_id)] = replacement
    return out


def resolve_deprecated_alias(
    kind: AlgorithmKind, algorithm_id: str,
) -> Optional[str]:
    """If ``algorithm_id`` is a known deprecated alias for ``kind``,
    return the canonical replacement; otherwise ``None``.

    The caller uses this to decide whether to record a warning +
    proceed (alias) vs reject (typo). The lookup is intentionally a
    fresh read of ``DEPRECATIONS.yaml`` per call — the file is small,
    the lock endpoint is not hot-path, and a fresh read means an
    operator who adds a new entry doesn't need to restart the
    server for the lookup to see it."""
    aliases = _load_deprecations()
    return aliases.get((kind, algorithm_id))


# ---------------------------------------------------------------------------
# Toolchain allow-list (J-PIPELINE.RULE76.BURN 2026-06-05)
# ---------------------------------------------------------------------------


_TOOLCHAIN_ALLOW_LIST_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "docs" / "system" / "TOOLCHAIN_ALLOW_LIST.yaml"
)


def _load_toolchain_allow_list() -> Dict[str, Dict[str, object]]:
    """Read TOOLCHAIN_ALLOW_LIST.yaml + return {id: entry_dict}.

    Returns an empty dict (lax) if the file is missing or malformed —
    the CI gate `check_authority_validation.py` (B6) is the
    authoritative validator for the file itself. Tests that need a
    specific allow-list shape monkey-patch this function.
    """
    if not _TOOLCHAIN_ALLOW_LIST_PATH.is_file():
        return {}
    try:
        raw = yaml.safe_load(_TOOLCHAIN_ALLOW_LIST_PATH.read_text(encoding="utf-8"))
    except Exception:  # allow-silent-except: operator-authored YAML; check_authority_validation.py (B6) is the authoritative file validator, this reader treats malformed → lax empty (J-PIPELINE.RULE76.BURN)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, object]] = {}
    for entry in raw.get("allow_list", []) or []:
        if not isinstance(entry, dict):
            continue
        tid = entry.get("id")
        if not isinstance(tid, str):
            continue
        out[tid] = entry
    return out


def validate_toolchain_exists(
    toolchain_id: str,
    *,
    expected_sha256: Optional[str] = None,
) -> None:
    """Raise :class:`ToolchainNotFoundError` if `toolchain_id` is not in
    the allow-list, or :class:`ToolchainShaMismatchError` if the
    allow-list pins a SHA-256 that doesn't match `expected_sha256`.

    Founded J-PIPELINE.RULE76.BURN 2026-06-05.

    Args:
        toolchain_id: The allow-list identifier (e.g.
            "arm-none-eabi-gcc-12.2.1-linux-x86_64").
        expected_sha256: Optional SHA-256 of the binary the build
            server captured. If provided AND the allow-list entry
            has a non-placeholder `binary_sha256`, the two MUST
            match. Placeholder hashes ("0" * 64) are skipped
            because the skeleton YAML uses them.

    The allow-list is read fresh on every call (the file is small +
    sign_burn is not hot-path). A missing or malformed file is
    treated as "no entries" → every toolchain_id raises
    ToolchainNotFoundError, which is the correct fail-loud default.
    Tests configure the file via JIHAD_TOOLCHAIN_ALLOW_LIST_PATH
    env override (or monkey-patch `_load_toolchain_allow_list`).
    """
    allow_list = _load_toolchain_allow_list()
    entry = allow_list.get(toolchain_id)
    if entry is None:
        valid_ids = sorted(allow_list.keys())
        raise ToolchainNotFoundError(
            f"toolchain '{toolchain_id}' is not in TOOLCHAIN_ALLOW_LIST.yaml. "
            f"Allow-listed ids: {valid_ids}. Founded J-PIPELINE.RULE76.BURN."
        )
    if expected_sha256 is not None:
        pinned = entry.get("binary_sha256")
        # Skip placeholder hashes (the skeleton YAML uses "0" * 64
        # until the build server populates the real SHAs via
        # tools/capture_toolchain_fingerprint.py — to be built later).
        if (
            isinstance(pinned, str)
            and len(pinned) == 64
            and pinned != "0" * 64
            and pinned != expected_sha256
        ):
            raise ToolchainShaMismatchError(
                f"toolchain '{toolchain_id}' binary SHA-256 mismatch: "
                f"allow-list pins {pinned!r}, build captured "
                f"{expected_sha256!r}. Either the toolchain was "
                f"upgraded without updating the allow-list (re-run "
                f"`tools/capture_toolchain_fingerprint.py --write`) "
                f"or the build server's binary is unexpected.",
                toolchain_id=toolchain_id,
                expected_sha=pinned,
                actual_sha=expected_sha256,
            )


__all__ = [
    "AlgorithmKind",
    "AlgorithmNotFoundError",
    "AuthorityError",
    "BoardNotFoundError",
    "RocketNotFoundError",
    "ToolchainNotFoundError",
    "ToolchainShaMismatchError",
    "resolve_deprecated_alias",
    "validate_algorithm_exists",
    "validate_board_exists",
    "validate_rocket_exists",
    "validate_toolchain_exists",
]
