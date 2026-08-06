"""Catalog integrity verification (Rule #68 — Source-of-Truth Integrity).

This is the single source of truth for catalog content hashing — used by:

  * ``tools/build_catalog_manifest.py``  to (re)generate
    ``web/public/data/rocket_models/catalog_manifest.json``
  * ``tools/check_catalog_integrity.py`` as the CI gate
  * ``py_glue/m13_py/server/vehicles.py::_build_catalog_snapshot()`` as
    the runtime verification step at sign time + on every operator
    catalog read

The contract: every regular file under
``web/public/data/rocket_models/<id>/`` (recursively, dotfiles skipped)
is hashed with streaming SHA-256. The per-rocket ``root_sha256`` is
SHA-256 over the canonical-JSON of the sorted ``{path: sha256}`` map.
The global ``catalog_root_sha256`` is SHA-256 over the canonical-JSON
of the sorted ``{rocket_id: root_sha256}`` map.

Why a separate module from ``vehicles.py``: the manifest builder + CI
gate run in pre-deploy contexts that MUST NOT import the FastAPI app.
Pulling the hashing primitive out keeps Rule #67 vehicle-side sign
manifests + Rule #68 catalog manifests using the same byte-for-byte
algorithm (Rule #23 Reusability) without circular imports.

J-R7.RULE68.1 — founding instance.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple


__all__ = [
    "CatalogIntegrityError",
    "CatalogManifestMissingError",
    "CatalogTamperedError",
    "RocketIntegrity",
    "CatalogManifest",
    "catalog_root",
    "catalog_manifest_path",
    "hash_file",
    "compute_rocket_integrity",
    "compute_catalog_manifest",
    "load_manifest",
    "verify_catalog_against_manifest",
    "verify_rocket_integrity",
    # J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 Runtime Catalog
    # Integrity. mtime-cached verify that runs on every `POST /api/runs`
    # entry through `presets.build_simulator*` so a tampered catalog
    # can NEVER feed a sandbox iteration phase silently.
    "ensure_verified_for_run",
    "reset_runtime_verifier_for_tests",
]


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class CatalogIntegrityError(RuntimeError):
    """Base for every catalog-integrity failure (Rule #68)."""


class CatalogManifestMissingError(CatalogIntegrityError):
    """No manifest on disk (typically: fresh checkout, first deploy).

    Distinct from tampering so callers can decide whether to fail open
    (dev shells without `JIHAD_CATALOG_STRICT=1`) or fail closed
    (production with the env set). NEVER silently treated as "everything
    is fine" — Rule #13.
    """


class CatalogTamperedError(CatalogIntegrityError):
    """One or more catalog files changed after the manifest was sealed.

    Always loud — this is the exact scenario Rule #68 was founded to
    catch (attacker / mis-edit modifies an aero CSV between CI and
    runtime, the verify-provenance endpoint of Rule #67 would otherwise
    return ``ok=true`` because it compares the tampered file against a
    snapshot it just took of the same tampered file).
    """


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RocketIntegrity:
    """SHA-256 fingerprint of one rocket folder.

    ``files`` is sorted by path so the dump is deterministic.
    ``root_sha256`` summarises the whole map in one value — drift in
    any file moves it.
    """

    rocket_id: str
    files: Dict[str, str]  # POSIX path → hex SHA-256
    root_sha256: str
    file_count: int
    total_bytes: int


@dataclass(frozen=True)
class CatalogManifest:
    """Top-level manifest covering every rocket folder in the catalog.

    Persisted on disk as canonical-JSON (sort_keys=True + indent=2 for
    git diff readability). The global ``catalog_root_sha256`` is the
    fastest possible drift check — one hex string equality + the gate
    knows whether to walk per-rocket detail.
    """

    schema_version: int
    rockets: Dict[str, RocketIntegrity]  # rocket_id → integrity
    catalog_root_sha256: str
    generated_at: Optional[str] = None  # ISO-8601, populated by tool
    generated_from_git_sha: Optional[str] = None  # JIHAD_GIT_SHA env, optional


# ---------------------------------------------------------------------------
# Path resolution (Rule #42 env naming)
# ---------------------------------------------------------------------------
def catalog_root() -> Path:
    """Resolve the catalog directory.

    Production default: ``web/public/data/rocket_models/`` relative to
    the repository root (3 levels up from this module). Tests override
    via ``JIHAD_CATALOG_PATH`` (Rule #42). Identical resolution to
    ``vehicles.py::_catalog_root()`` — DELIBERATE: the two layers MUST
    see the same files."""
    override = os.environ.get("JIHAD_CATALOG_PATH")
    if override:
        return Path(override)
    # this module: py_glue/m13_py/server/catalog_integrity.py
    # → repo root is 3 parents up (server/ → m13_py/ → py_glue/ → repo)
    return (
        Path(__file__).resolve().parents[3]
        / "web"
        / "public"
        / "data"
        / "rocket_models"
    )


def catalog_manifest_path() -> Path:
    """Resolve the manifest file location.

    Default: ``catalog_manifest.json`` next to the rocket folders.
    Tests override via ``JIHAD_CATALOG_MANIFEST_PATH``."""
    override = os.environ.get("JIHAD_CATALOG_MANIFEST_PATH")
    if override:
        return Path(override)
    return catalog_root() / "catalog_manifest.json"


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------
def hash_file(path: Path) -> tuple[str, int]:
    """Streaming SHA-256 + size in bytes.

    64 KB blocks. Matches ``vehicles.py::_hash_file`` byte-for-byte so
    the manifest the CI builds is byte-identical to the runtime
    snapshot — the whole point of pulling this into a shared module."""
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


# Derived per-rocket caches that are NOT part of the integrity seal. Each is
# regenerated from a SEALED source (so the seal already pins the inputs) and
# carries its own derive-cache-verify gate, so sealing the cache too would
# (a) make the manifest drift on every legitimate re-derivation and (b) let an
# operator "author" into a locked catalog folder and trip a false tamper alarm.
#   * ``rocket_properties.json`` — regenerated from the YAML source of truth
#     (``tools/regenerate_rocket_json.py``); the YAML IS hashed.
#   * ``gain_table.json`` / ``gain_table.bin`` — the Mach×altitude gain
#     schedule, ``derived: true`` from the sealed aero CSVs + design knobs
#     (``tools/build_gain_schedule.py`` / the regenerate endpoint). Independently
#     verified by ``tools/check_gain_table_parity.py`` (J-GS.2.4 derive-cache-
#     verify). Excluding it lets a forked/sandbox model regenerate its schedule
#     without tampering the locked source catalog (J-R-CTRL-1-WIRE-pid-cascade
#     fork-decouple) — the schedule is a CACHE, not a source of truth.
_DERIVED_CACHE_BASENAMES: tuple[str, ...] = (
    "rocket_properties.json",
    "gain_table.json",
    "gain_table.bin",
)


def _iter_rocket_files(rocket_dir: Path) -> Iterator[Path]:
    """Walk a rocket folder recursively, skipping dotfiles + derived caches.

    Derived caches (``_DERIVED_CACHE_BASENAMES``) are regenerated from a
    SEALED source on every catalog edit, so hashing them would make the
    manifest drift even when the source they derive from is unchanged. We hash
    the SOURCE (aero CSVs, properties YAML) — the source of truth — and let the
    caches follow, each guarded by its own derive-cache-verify gate.

    Dotfiles (``.DS_Store``, ``.git/`` artefacts) are OS/VCS noise that
    changes per machine; including them would make local dev diverge from CI
    for cosmetic reasons. The skip mirrors
    ``vehicles.py::_build_catalog_snapshot`` for the same reasons."""
    for path in sorted(rocket_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(rocket_dir)
        if any(part.startswith(".") for part in rel.parts):
            continue
        # Auto-generated / derived caches — see _DERIVED_CACHE_BASENAMES above.
        if rel.name in _DERIVED_CACHE_BASENAMES:
            continue
        yield path


def compute_rocket_integrity(rocket_id: str, root: Optional[Path] = None) -> RocketIntegrity:
    """Hash every regular file in one rocket folder + summarise.

    Raises ``FileNotFoundError`` for an unknown rocket — callers (CI
    gate, runtime verify) decide whether to treat that as drift
    (manifest expects a rocket that no longer exists) or as a fresh
    add (CI run before manifest regeneration)."""
    if root is None:
        root = catalog_root()
    rocket_dir = root / rocket_id
    if not rocket_dir.is_dir():
        raise FileNotFoundError(f"rocket '{rocket_id}' not found at {rocket_dir}")
    files: Dict[str, str] = {}
    total_bytes = 0
    for path in _iter_rocket_files(rocket_dir):
        sha, size = hash_file(path)
        rel = path.relative_to(rocket_dir).as_posix()
        files[rel] = sha
        total_bytes += size
    sorted_files = dict(sorted(files.items()))
    canonical = json.dumps(sorted_files, sort_keys=True, separators=(",", ":")).encode()
    root_sha = hashlib.sha256(canonical).hexdigest()
    return RocketIntegrity(
        rocket_id=rocket_id,
        files=sorted_files,
        root_sha256=root_sha,
        file_count=len(sorted_files),
        total_bytes=total_bytes,
    )


def _iter_rocket_ids(root: Path) -> Iterator[str]:
    """List every subdirectory in the catalog root that looks like a
    rocket folder. Skips dot-prefixed and underscore-prefixed entries
    (`_schema/` carries the JSON Schema, not a rocket)."""
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        yield entry.name


def compute_catalog_manifest(root: Optional[Path] = None) -> CatalogManifest:
    """Walk the entire catalog + hash every rocket folder.

    Pure — no I/O beyond reading the catalog. The manifest is the
    same regardless of whether it's built in CI, in the runtime
    verify step, or in the dev-time builder tool. Determinism is the
    contract Rule #68 leans on."""
    if root is None:
        root = catalog_root()
    if not root.is_dir():
        raise FileNotFoundError(f"catalog root not found at {root}")
    rockets: Dict[str, RocketIntegrity] = {}
    for rid in _iter_rocket_ids(root):
        rockets[rid] = compute_rocket_integrity(rid, root)
    # Global root: SHA-256 over the canonical-JSON of {rocket_id: root_sha256}.
    # One hex string equality short-circuits the whole "is the catalog
    # intact?" question — the gate only walks per-rocket detail on miss.
    global_map = {rid: r.root_sha256 for rid, r in sorted(rockets.items())}
    global_canonical = json.dumps(
        global_map, sort_keys=True, separators=(",", ":")
    ).encode()
    catalog_root_sha = hashlib.sha256(global_canonical).hexdigest()
    return CatalogManifest(
        schema_version=1,
        rockets=rockets,
        catalog_root_sha256=catalog_root_sha,
        generated_at=None,
        generated_from_git_sha=None,
    )


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def _manifest_to_json(m: CatalogManifest) -> str:
    """Canonical JSON dump for the on-disk manifest.

    indent=2 + sort_keys=True keeps the file diffable in git WHILE
    deterministic — a re-build on the same catalog gives a
    byte-identical file (the CI gate's whole story)."""
    payload = {
        "_comment": (
            "AUTO-GENERATED by tools/build_catalog_manifest.py. "
            "DO NOT EDIT BY HAND — regenerate with "
            "`python3 tools/build_catalog_manifest.py --write` after any "
            "catalog content change. CI gate "
            "`tools/check_catalog_integrity.py` blocks any PR that doesn't "
            "regenerate. Rule #68 (Source-of-Truth Integrity)."
        ),
        "schema_version": m.schema_version,
        "generated_at": m.generated_at,
        "generated_from_git_sha": m.generated_from_git_sha,
        "catalog_root_sha256": m.catalog_root_sha256,
        "rockets": {
            rid: {
                "root_sha256": r.root_sha256,
                "file_count": r.file_count,
                "total_bytes": r.total_bytes,
                "files": r.files,
            }
            for rid, r in sorted(m.rockets.items())
        },
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _manifest_from_json(blob: str) -> CatalogManifest:
    """Parse a manifest from disk back into the dataclass.

    Tolerant of missing optional fields (``generated_at``,
    ``generated_from_git_sha``) but strict on the required ones —
    a malformed manifest is loud (Rule #13). Both JSON parse errors
    AND missing-required-field errors are wrapped in
    ``CatalogIntegrityError`` so callers have one exception class
    to handle.
    """
    try:
        payload = json.loads(blob)
    except json.JSONDecodeError as exc:
        raise CatalogIntegrityError(
            f"malformed catalog manifest (JSON parse): "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    try:
        rockets = {
            rid: RocketIntegrity(
                rocket_id=rid,
                files=dict(sorted(entry["files"].items())),
                root_sha256=entry["root_sha256"],
                file_count=entry["file_count"],
                total_bytes=entry["total_bytes"],
            )
            for rid, entry in payload["rockets"].items()
        }
        return CatalogManifest(
            schema_version=payload["schema_version"],
            rockets=rockets,
            catalog_root_sha256=payload["catalog_root_sha256"],
            generated_at=payload.get("generated_at"),
            generated_from_git_sha=payload.get("generated_from_git_sha"),
        )
    except (KeyError, TypeError) as exc:
        raise CatalogIntegrityError(
            f"malformed catalog manifest: {type(exc).__name__}: {exc}"
        ) from exc


def write_manifest(m: CatalogManifest, path: Optional[Path] = None) -> Path:
    """Serialise + write the manifest. Returns the destination path."""
    target = path or catalog_manifest_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_manifest_to_json(m), encoding="utf-8")
    return target


def load_manifest(path: Optional[Path] = None) -> CatalogManifest:
    """Load + parse the manifest. Raises ``CatalogManifestMissingError``
    when the file doesn't exist — separately from ``CatalogIntegrityError``
    so callers can decide their failure mode."""
    target = path or catalog_manifest_path()
    if not target.is_file():
        raise CatalogManifestMissingError(
            f"catalog manifest not found at {target} "
            "(run `python3 tools/build_catalog_manifest.py --write` to seed)"
        )
    return _manifest_from_json(target.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Verification (the meat of Rule #68)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DriftEntry:
    """One drift entry. ``change_kind`` is ``added`` / ``removed`` /
    ``modified``. The two SHA fields let the operator see WHICH bytes
    moved without re-reading the manifest."""

    rocket_id: str
    path: str  # POSIX, relative to the rocket folder
    change_kind: str  # "added" | "removed" | "modified"
    expected_sha256: Optional[str]
    actual_sha256: Optional[str]


def _diff_rockets(expected: RocketIntegrity, actual: RocketIntegrity) -> List[DriftEntry]:
    """Per-file diff between two RocketIntegrity snapshots."""
    out: List[DriftEntry] = []
    all_paths = sorted(set(expected.files) | set(actual.files))
    for p in all_paths:
        e = expected.files.get(p)
        a = actual.files.get(p)
        if e is None:
            out.append(DriftEntry(expected.rocket_id, p, "added", None, a))
        elif a is None:
            out.append(DriftEntry(expected.rocket_id, p, "removed", e, None))
        elif e != a:
            out.append(DriftEntry(expected.rocket_id, p, "modified", e, a))
    return out


def verify_catalog_against_manifest(
    manifest: CatalogManifest, root: Optional[Path] = None
) -> List[DriftEntry]:
    """Re-hash the catalog on disk + diff against the manifest.

    Returns an empty list iff every byte matches. Used by the CI gate
    (which exits non-zero on any drift) and the runtime verify hook
    (which raises ``CatalogTamperedError`` on any drift)."""
    if root is None:
        root = catalog_root()
    actual = compute_catalog_manifest(root)
    # Fast path: global root match ⇒ no drift, done.
    if actual.catalog_root_sha256 == manifest.catalog_root_sha256:
        return []
    drift: List[DriftEntry] = []
    expected_ids = set(manifest.rockets)
    actual_ids = set(actual.rockets)
    for rid in sorted(expected_ids - actual_ids):
        # Whole rocket folder vanished.
        for path, sha in manifest.rockets[rid].files.items():
            drift.append(DriftEntry(rid, path, "removed", sha, None))
    for rid in sorted(actual_ids - expected_ids):
        # Whole new rocket folder appeared.
        for path, sha in actual.rockets[rid].files.items():
            drift.append(DriftEntry(rid, path, "added", None, sha))
    for rid in sorted(expected_ids & actual_ids):
        if manifest.rockets[rid].root_sha256 == actual.rockets[rid].root_sha256:
            continue
        drift.extend(_diff_rockets(manifest.rockets[rid], actual.rockets[rid]))
    return drift


def verify_rocket_integrity(
    rocket_id: str,
    *,
    manifest: Optional[CatalogManifest] = None,
    root: Optional[Path] = None,
    strict: Optional[bool] = None,
) -> None:
    """Runtime hook called from `vehicles.py::_build_catalog_snapshot`.

    Behaviour matrix (the explicit fail-modes are Rule #13 — every
    branch is loud or explicitly silent with a documented reason):

    ====================================  ===================================
    manifest state                        action
    ====================================  ===================================
    file missing + strict=False           silent (fresh dev shell)
    file missing + strict=True            raise CatalogManifestMissingError
    file present + no drift               silent (the happy path)
    file present + drift on `rocket_id`   raise CatalogTamperedError
    file present + rocket not in manifest raise CatalogTamperedError ("added"
                                          drift is just as dangerous as a
                                          modification — the rocket bypassed
                                          the CI manifest regeneration)
    ====================================  ===================================

    ``strict`` defaults to the truthiness of ``JIHAD_CATALOG_STRICT``
    (Rule #42 naming) — production deploys set this; dev shells leave
    it unset so a missing manifest doesn't gate `sign`.
    """
    if strict is None:
        strict = bool(os.environ.get("JIHAD_CATALOG_STRICT"))
    if manifest is None:
        try:
            manifest = load_manifest()
        except CatalogManifestMissingError:
            if strict:
                raise
            return
    actual = compute_rocket_integrity(rocket_id, root)
    expected = manifest.rockets.get(rocket_id)
    if expected is None:
        raise CatalogTamperedError(
            f"rocket '{rocket_id}' is on disk but missing from the catalog "
            f"manifest at {catalog_manifest_path()}. Regenerate the manifest "
            f"in CI or remove the unauthorised rocket folder."
        )
    if expected.root_sha256 == actual.root_sha256:
        return  # happy path
    drift = _diff_rockets(expected, actual)
    summary = ", ".join(
        f"{d.change_kind}:{d.path}" for d in drift[:5]
    )
    more = f" (+{len(drift) - 5} more)" if len(drift) > 5 else ""
    raise CatalogTamperedError(
        f"catalog rocket '{rocket_id}' drifted from manifest "
        f"({len(drift)} file(s) changed): {summary}{more}"
    )


# ---------------------------------------------------------------------------
# Rule #92 — Runtime Catalog Integrity Discipline (J-EXPERT-D10.RULE92,
# 2026-06-05). The thin mtime-cached wrapper that runs on every preset
# read in the run path (`presets.build_simulator` +
# `presets.build_simulator_with_aero_report`).
#
# F-EXPERT-D10 founding scenario:
#   * Attacker / mis-edit changes one line in
#     `web/public/data/rocket_models/qabthah1/aero_coeffs.csv` AFTER
#     the last CI run (CI's `check_catalog_integrity.py` won't fire
#     again until the next PR).
#   * Operator opens the wizard, sandbox-runs Qabthah1 dozens of
#     times — every run reads the tampered CSV via `presets.py`.
#   * Rule #68 only fires at sign/lock time (`vehicles.py::sign`,
#     `missions.py::lock`, `_provenance.build_catalog_snapshot`).
#     Hours / days of sandbox iteration consume tampered physics.
#     Engineering decisions are pinned to wrong numbers.
#   * Eventually the operator presses Sign → Rule #68 fires — but
#     the wasted iteration is already in their mental model.
#
# The fix is structural: every preset read in the run path verifies
# the manifest at the rocket-folder boundary. The check is FAST (mtime
# cache: O(1) on the hot path; only re-hashes when the folder's mtime
# moved). The first call after a fresh checkout pays the
# verify_rocket_integrity cost (~5-15 ms per rocket); subsequent calls
# are dict lookups.
# ---------------------------------------------------------------------------


def _max_mtime(root: Path) -> float:
    """Return the maximum mtime under `root` (recursive, skipping
    dotfiles). Used as the cache key for the runtime verifier — any
    edit ANYWHERE under the rocket folder bumps the mtime so the next
    `ensure_verified_for_run` call re-runs the SHA-256 sweep.

    Returns 0.0 if the folder doesn't exist (the caller's responsibility
    to handle — the runtime verifier raises CatalogTamperedError on
    missing folder via the underlying `verify_rocket_integrity`).
    """
    if not root.is_dir():
        return 0.0
    best = root.stat().st_mtime
    for child in root.rglob("*"):
        # Skip dotfiles for the same reason the manifest walker does
        # (Rule #68): OS noise (`.DS_Store`, `.git/`) would otherwise
        # bump the mtime + force a re-hash every time the OS touched
        # an editor-swap file.
        rel = child.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        try:
            mt = child.stat().st_mtime
        except OSError:
            continue
        if mt > best:
            best = mt
    return best


# Cache shape: rocket_id → (last_verified_mtime, manifest_root_sha256).
# The mtime is the source of cache invalidation; the manifest hash is
# kept for diagnostic logging (so a future structured log can record
# WHICH manifest version the verify succeeded against — Rule #33).
class _RuntimeVerifyCache:
    """Rule #45 class-wrapped mutable store for runtime verify cache."""
    __slots__ = ("data", "lock")

    def __init__(self) -> None:
        self.data: Dict[str, Tuple[float, str]] = {}
        self.lock = threading.Lock()


_runtime_verify = _RuntimeVerifyCache()


def reset_runtime_verifier_for_tests() -> None:
    """Drop the runtime verifier's cache. Used by the test suite so
    each test starts from a clean slate (otherwise a tampered-then-
    untampered sequence would silently pass because the first call
    cached the success).
    """
    with _runtime_verify.lock:
        _runtime_verify.data.clear()


def ensure_verified_for_run(
    rocket_id: str,
    *,
    root: Optional[Path] = None,
    strict: Optional[bool] = None,
) -> None:
    """Rule #92 runtime hook — call BEFORE any read from
    ``catalog_root() / rocket_id / *`` on a run-path code site.

    Behaviour:
      * fast path (cache hit): folder mtime unchanged from last
        successful verify → O(1) return. The hot tick loop pays
        nothing once the first run for a given rocket completed.
      * slow path (cache miss / mtime moved / first call after a
        process restart): re-hashes the rocket folder via
        `compute_rocket_integrity` + compares against the manifest.
        Raises `CatalogTamperedError` on drift (the F-EXPERT-D10
        scenario) or `CatalogManifestMissingError` in strict mode.
      * fresh dev shell (no manifest, `strict=False`): silent — the
        same behaviour `verify_rocket_integrity` documents (this
        wrapper deliberately does NOT add extra paranoia in dev mode;
        production deploys MUST set `JIHAD_CATALOG_STRICT=1` or
        `JIHAD_CATALOG_RUNTIME_STRICT=1` — see below).

    Environment flags (Rule #42 JIHAD_* naming):
      * ``JIHAD_CATALOG_RUNTIME_STRICT``: Rule #92-specific strict
        mode. When set, missing manifest at runtime raises
        ``CatalogManifestMissingError`` (the run path REFUSES to
        build a simulator without a sealed manifest). Defaults to
        the value of ``JIHAD_CATALOG_STRICT`` (Rule #68's existing
        env) so a single env knob covers both layers in production.
      * ``JIHAD_CATALOG_RUNTIME_BYPASS=1``: emergency bypass —
        skip the runtime check entirely. Rule #13: this is logged
        loud (stderr WARN) every time it fires, and Rule #92 gate
        scans the codebase for ``RUNTIME_BYPASS`` references to
        make sure they all live in dev/CI scripts, not flight code.
    """
    if strict is None:
        strict = bool(
            os.environ.get("JIHAD_CATALOG_RUNTIME_STRICT")
            or os.environ.get("JIHAD_CATALOG_STRICT")
        )

    if not strict and os.environ.get("JIHAD_CATALOG_RUNTIME_BYPASS"):
        # Rule #13 fail-loud: even the bypass is shouted so the
        # production runbook can grep for it. NOT a silent skip.
        sys.stderr.write(
            f"[Rule #92] WARN: JIHAD_CATALOG_RUNTIME_BYPASS active — "
            f"skipping runtime catalog integrity check for "
            f"rocket '{rocket_id}'.\n",
        )
        return

    rocket_root = (root or catalog_root()) / rocket_id

    # Fast path: mtime hasn't moved → trust the cache.
    cur_mtime = _max_mtime(rocket_root)
    with _runtime_verify.lock:
        cached = _runtime_verify.data.get(rocket_id)
    if cached is not None and cached[0] == cur_mtime and cur_mtime > 0.0:
        return

    # Slow path: delegate to the canonical Rule #68 verifier so the
    # behaviour matrix (missing manifest / drift / unauthorised rocket)
    # is a single source of truth (Rule #23).
    verify_rocket_integrity(rocket_id, root=root, strict=strict)

    # Cache the success. We re-read the mtime AFTER the verify so a
    # filesystem write that lands DURING the verify still invalidates
    # the cache on the next call (defensive — the verifier is read-
    # only but a concurrent CI regenerate could touch files).
    new_mtime = _max_mtime(rocket_root)
    try:
        manifest = load_manifest()
        manifest_sha = manifest.rockets[rocket_id].root_sha256
    except (CatalogManifestMissingError, KeyError):
        manifest_sha = ""  # dev shell — caller already decided to allow
    with _runtime_verify.lock:
        _runtime_verify.data[rocket_id] = (new_mtime, manifest_sha)
