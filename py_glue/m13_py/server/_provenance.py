"""Shared provenance primitives (Rule #67 Artifact Provenance Discipline).

J-R7.RULE67.MISSIONS founding promotion (Rule #23 Reusability) — the
schemas + helpers that capture "what bytes did we sign over" were
originally written for the vehicles surface (J-R7.RULE67.1, 2026-06-04
noon). The missions wider-sweep (this session) needs the same building
blocks on BOTH ``sign_simulation_scenario`` and ``lock_simulation_scenario_selection``, and the
follow-up burn + cert_pack sessions will need them too. Promoting them
here means a single semantic mistake cannot drift between surfaces, and
the future ``check_artifact_provenance.py`` CI gate has one canonical
contract to verify against.

The module exposes three layers, from primitive to compound:

  1. Exceptions — fail-loud failure modes (Rule #13). ``CatalogNotFoundError``
     + ``CatalogEmptyError`` are mapped to HTTP 422 by every caller. The
     ``ProvenanceError`` base lets callers catch any provenance failure
     without enumerating subclasses.

  2. Pydantic schemas — wire-stable manifest building blocks. Each is a
     ``CamelAliasModel`` so it round-trips snake_case Python <-> camelCase
     TypeScript via ``populate_by_name=True``. The :class:`BoardSnapshot`
     is new in this session (lock manifest needs it for the board files
     under ``embedded/boards/<id>/``); the others are verbatim ports from
     :mod:`vehicles`.

  3. Builder helpers — pure functions that take an id and return a
     populated snapshot. They never mutate global state, never touch the
     SQLite store, never log. The "decide HTTP status" step happens in
     the endpoint, not here — this module just builds + raises.

The :class:`SignManifest` (vehicle-specific) and
:class:`missions.SimulationScenarioSignManifest` live in their respective
design-domain modules because they embed domain drafts — only the provenance
primitives are shared here. Flight package manifests use the separate package
signature boundary.

@req Rule #67 (Artifact Provenance Discipline) + Rule #23 (Reusability)
     + Rule #13 (Fail-Loud) + Rule #36 (honest about gaps in the build
     environment) + Rule #42 (``JIHAD_*`` env naming convention)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
from pathlib import Path
from typing import List, Literal, Optional, Tuple

from pydantic import Field

from ._aliasing import CamelAliasModel as _AliasModel
from ._audience import audience
from . import catalog_integrity
from . import _hash_stability


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ProvenanceError(RuntimeError):
    """Base for all snapshot-time failures. Callers may catch this to
    handle any provenance failure uniformly (e.g. cert_pack which
    aggregates multiple per-surface manifests)."""


class CatalogNotFoundError(ProvenanceError):
    """The catalog rocket folder doesn't exist on disk.

    Surfaces as HTTP 422 on sign / lock — operator referenced a rocket
    that's been deleted from the fleet, exactly the failure mode
    Rule #67 was founded to prevent (silent loss of provenance)."""


class CatalogEmptyError(ProvenanceError):
    """The catalog rocket folder exists but contains no regular files
    — an obvious data-shape bug surfaced loudly (Rule #13)."""


class BoardNotFoundError(ProvenanceError):
    """The board folder under ``embedded/boards/<id>/`` doesn't exist.

    Same semantics as :class:`CatalogNotFoundError` for the lock
    manifest: the operator can't lock against a board that isn't on
    disk."""


class BoardEmptyError(ProvenanceError):
    """The board folder exists but is empty. Fail-loud (Rule #13)."""


class ToolchainNotFoundError(ProvenanceError):
    """The build server's compiler binary is not in the allow-list.

    Surfaces as a release-build refusal when the build environment is running
    a toolchain that no `TOOLCHAIN_ALLOW_LIST.yaml` entry pins.
    Founded J-PIPELINE.RULE76.BURN 2026-06-05 as part of Rule #76
    extension (toolchain authority validation). The reason field carries
    the captured toolchain_id so the operator knows whether to add an
    entry or to switch toolchains."""


class ToolchainShaMismatchError(ProvenanceError):
    """The allow-list pins a SHA-256, but the installed binary differs.

    More severe than ToolchainNotFoundError — implies tampering, a
    supply-chain compromise, or an undocumented vendor patch. Surfaces
    as HTTP 409 with the captured + expected SHA-256 so the operator
    can audit which binary actually built the firmware."""


class BuildEnvironmentError(ProvenanceError):
    """Base for failures while resolving sign/lock build identity.

    A caller must never downgrade this family to ``unknown`` / ``None``:
    these values are authority inputs, not optional diagnostics.  Legacy
    manifests may still *deserialize* incomplete values, but they cannot mint
    a new signature or pass a provenance/chain gate.
    """


class BuildArtifactNotFoundError(BuildEnvironmentError):
    """A binary whose bytes must be covered by the manifest is unavailable."""


class BuildArtifactHashMismatchError(BuildEnvironmentError):
    """A deployment SHA pin disagrees with the artifact bytes on disk."""


class InvalidBuildArtifactIdentityError(BuildEnvironmentError):
    """A version/SHA identity is empty, a placeholder, or malformed."""


class BuildEnvironmentIncompleteError(BuildEnvironmentError):
    """A legacy build-environment record lacks authority-bearing fields."""

    def __init__(self, fields: List[str]) -> None:
        self.fields = tuple(fields)
        super().__init__(
            "build environment is incomplete or invalid: "
            + ", ".join(fields)
        )


# ---------------------------------------------------------------------------
# Wire schemas — the manifest building blocks
# ---------------------------------------------------------------------------


class CatalogFileHash(_AliasModel):
    """One file in a catalog (rocket OR board) folder + its SHA-256 at sign time."""

    path: str = Field(
        ...,
        description=(
            "Relative path within the catalog folder, POSIX-separated "
            "(forward slashes). Stable across platforms."
        ),
        **audience("operator"),
    )
    sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description="Hex-encoded SHA-256 of the file's raw bytes.",
        **audience("operator"),
    )
    size_bytes: int = Field(
        ...,
        ge=0,
        description="File size in bytes — secondary integrity signal.",
        **audience("operator"),
    )


class CatalogSnapshot(_AliasModel):
    """Snapshot of every regular file under a catalog rocket folder.

    Captures ``web/public/data/rocket_models/<catalogId>/**/*`` at sign
    / lock time. The ``rootSha256`` is a single value summarising the
    whole snapshot — useful for fast equality checks on the verify
    endpoint.

    J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the snapshot bytes are
    identical between a library-clone and a family-default landing on
    the SAME catalog folder, so the signed hash is bit-exact across
    both arms. The new ``lineage_kind`` field labels *which* arm
    produced the snapshot so a future verifier can answer "did this
    signature attest to a deliberate library clone, or a family-
    default representative inherited via Page 1.0 reset?" — the worst
    case from the audit report (operator unknowingly attesting to
    Qabthah1) is closed.

    Backward compatibility (Rule #20): pre-plan snapshots carry no
    ``lineage_kind`` field; the verifier treats ``None`` as
    ``'library-clone'`` (the pre-plan implicit default). The default
    here is ``'library-clone'`` for exactly that round-trip — a legacy
    snapshot deserialises into the same model with the legacy
    semantics preserved.
    """

    catalog_id: str = Field(
        ...,
        description=(
            "The rocket id (folder name under "
            "web/public/data/rocket_models/) the snapshot was taken from."
        ),
        **audience("operator"),
    )
    files: List[CatalogFileHash] = Field(
        ...,
        description="Sorted by ``path`` for determinism.",
        **audience("operator"),
    )
    root_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 over the canonical-JSON of the sorted files list. "
            "Lets the verify endpoint compare two snapshots in O(1)."
        ),
        **audience("operator"),
    )
    lineage_kind: Literal[
        "library-clone",
        "family-default",
        "execution-fallback",
    ] = Field(
        "library-clone",
        description=(
            "J-CLONESOURCE-SEMANTIC-SPLIT — which lineage arm produced "
            "this snapshot. ``'library-clone'`` = operator opened the "
            "rocket from the library (deliberate clone); "
            "``'family-default'`` = operator pressed 'Reset physics to "
            "family defaults' on Page 1.0 and the family's "
            "representative was used. Bytes are bit-identical when both "
            "arms point at the same catalog folder; the label "
            "preserves operator intent across the audit chain. Default "
            "is ``'library-clone'`` so legacy snapshots (pre-plan, "
            "field absent on the wire) deserialise into the same model "
            "with their original implicit semantics. ``execution-fallback`` "
            "means a scratch draft captured the catalog baseline that the "
            "runtime resolver must consume before applying signed fields."
        ),
        **audience("operator"),
    )


class BoardSnapshot(_AliasModel):
    """Snapshot of every regular file under an ``embedded/boards/<id>/`` folder.

    Mirrors :class:`CatalogSnapshot` but for the board files (``board.yaml``,
    ``pin_map.hpp``, ``default.bsp``, the linker script, etc. — see
    ``AGENTS.md §6.4`` for the board folder convention). Used by the lock
    manifest so a tampered board definition between lock + firmware build
    surfaces as drift on the verify endpoint."""

    board_id: str = Field(
        ...,
        description=(
            "The board id (folder name under ``embedded/boards/``) the "
            "snapshot was taken from."
        ),
        **audience("operator"),
    )
    files: List[CatalogFileHash] = Field(
        ...,
        description="Sorted by ``path`` for determinism.",
        **audience("operator"),
    )
    root_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 over the canonical-JSON of the sorted files list."
        ),
        **audience("operator"),
    )


class BuildEnvironment(_AliasModel):
    """Snapshot of binary versions in scope at sign / lock time.

    New manifests derive the C++ and WASM hashes from the actual artifact
    bytes. ``JIHAD_*_SHA`` values are expected deployment pins and are checked
    against those bytes; they are never copied blindly.  The optional SHA
    annotations remain nullable solely so pre-fix records can be read and
    quarantined without mutating their historical signed bytes.

    ``build_environment()`` always returns a complete instance or raises a
    :class:`BuildEnvironmentError`.  Authority consumers use
    ``require_complete_build_environment()`` when loading a legacy record.
    """

    server_version: str = Field(
        ...,
        description=(
            "Server release identity. Uses ``JIHAD_SERVER_VERSION`` when "
            "the deployment supplies it, otherwise the loaded ``m13_py`` "
            "package/native version, and always appends an import-time "
            "SHA-256 of the Python server source. Never ``unknown`` on a "
            "new manifest."
        ),
        **audience("operator"),
    )
    cpp_binary_sha: Optional[str] = Field(
        None,
        description=(
            "SHA-256 computed from the loaded C++ pybind shared library. "
            "``JIHAD_CPP_BINARY_SHA`` is an expected pin that must match. "
            "``None`` is accepted only while reading legacy manifests."
        ),
        **audience("operator"),
    )
    wasm_blob_sha: Optional[str] = Field(
        None,
        description=(
            "SHA-256 computed from the deployed WASM bundle. "
            "``JIHAD_WASM_BLOB_SHA`` is an expected pin that must match. "
            "Split deployments must mount/provide the real blob through "
            "``JIHAD_WASM_BLOB_PATH``. ``None`` is legacy-read only."
        ),
        **audience("operator"),
    )
    python_version: str = Field(
        ...,
        description="``major.minor.micro`` of the Python runtime that signed.",
        **audience("operator"),
    )


class ToolchainSnapshot(_AliasModel):
    """Toolchain identity for a future signed firmware release (Rules #67/#76).

    Founded J-PIPELINE.RULE67.BURN + J-PIPELINE.RULE76.BURN
    (PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1 §B1 + §B5).

    The five fields answer "what compiler+linker+flags produced this
    firmware binary" and bind the answer into the signed manifest hash.
    A release manifest that carries only a version string has a forgeable
    label that does not pin the actual compiler/linker bytes.

    Rule #67 (Artifact Provenance):
        The signed_hash covers every input that determines the output.
        ``toolchain_version`` (a string) is metadata; this snapshot is
        the actual provenance.

    Rule #76 (Authority Chain Validation):
        ``binary_sha256`` is compared against the pinned hash in
        ``docs/system/TOOLCHAIN_ALLOW_LIST.yaml`` — the release compiler rejects
        the build if the installed compiler is not pinned
        OR its SHA-256 differs from the allow-list entry.

    Rule #20 (Determinism):
        ``flags_canonical_hash`` is SHA-256 of the SORTED + DEDUPED
        canonical compile-flag list. Any undocumented flag drift between
        otherwise-identical builds breaks reproducibility — this hash
        catches it.
    """

    toolchain_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description=(
            "Allow-list identifier (e.g. "
            "``arm-none-eabi-gcc-12.2.1-linux-x86_64``). Must match an "
            "entry in ``docs/system/TOOLCHAIN_ALLOW_LIST.yaml`` "
            "(validated by `_authority_validators.validate_toolchain_exists`)."
        ),
        **audience("expert"),
    )
    version_string: str = Field(
        ...,
        description=(
            "Verbatim output of ``<binary> --version | head -1`` at "
            "sign time. Carried alongside binary_sha256 because the "
            "version string is what tools (linters, build logs, "
            "audit reports) display, while the SHA-256 is the actual "
            "provenance anchor."
        ),
        **audience("operator"),
    )
    binary_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Hex SHA-256 of the compiler binary itself. Rule #76 "
            "compares this against the allow-list pin; mismatch = "
            "HTTP 409 ToolchainShaMismatchError. The version string "
            "alone is forgeable; this hash is the cryptographic anchor."
        ),
        **audience("expert"),
    )
    linker_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Hex SHA-256 of the linker binary (e.g. "
            "``arm-none-eabi-ld``). Paired with ``binary_sha256`` "
            "because the compiler+linker together determine the output."
        ),
        **audience("expert"),
    )
    flags_canonical_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Hex SHA-256 of the SORTED + DEDUPED canonical compile-flag "
            "list (e.g. ``-O2 -ffp-contract=off -fno-fast-math -mcpu="
            "cortex-m7 ...``). Sorting + deduping makes the hash "
            "deterministic regardless of flag order. Rule #20 (Determinism) "
            "requires this for reproducibility audit — an undocumented "
            "flag drift between two otherwise-identical builds would "
            "produce different firmware under the same hash."
        ),
        **audience("expert"),
    )


# ---------------------------------------------------------------------------
# Verification result schemas (shared across surfaces)
# ---------------------------------------------------------------------------


class ProvenanceDrift(_AliasModel):
    """One file that changed between the captured snapshot and live disk."""

    path: str = Field(..., **audience("operator"))
    change_kind: Literal["added", "removed", "modified"] = Field(
        ..., **audience("operator")
    )
    captured_sha256: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description="SHA-256 at sign / lock time. ``None`` for ``added`` files.",
        **audience("operator"),
    )
    current_sha256: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description="SHA-256 right now. ``None`` for ``removed`` files.",
        **audience("operator"),
    )


class ProvenanceVerification(_AliasModel):
    """Result of any ``GET /…/verify-provenance`` endpoint.

    The 6 canonical outcomes the field combinations encode:

      * ``ok=True``                                        — live matches captured
      * ``ok=False, reason="not signed yet"``              — never went through sign
      * ``ok=False, reason="legacy manifest (pre-Rule #67)"`` — pre-fix record
      * ``ok=False, reason="from-scratch ..."``            — no catalog dep
      * ``ok=False, reason="catalog folder no longer exists ..."`` — deleted
      * ``ok=False, reason="catalog '...' drifted: N file(s) changed"`` + ``drift[]``

    Used verbatim by :func:`vehicles.verify_provenance` and the two
    new mission verify endpoints (:func:`missions.verify_sign_provenance`
    + :func:`missions.verify_lock_provenance`)."""

    ok: bool = Field(..., **audience("operator"))
    reason: Optional[str] = Field(None, **audience("operator"))
    catalog_id: Optional[str] = Field(None, **audience("operator"))
    captured_root_sha256: Optional[str] = Field(None, **audience("operator"))
    current_root_sha256: Optional[str] = Field(None, **audience("operator"))
    drift: List[ProvenanceDrift] = Field(default_factory=list, **audience("operator"))
    artifact_id: Optional[str] = Field(
        None,
        description=(
            "Opaque record identity inspected by this response. "
            "Consumer: API clients bind an asynchronous verification result "
            "to the exact workspace record before displaying it."
        ),
        **audience("expert"),
    )
    artifact_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Record revision inspected by this response. Consumer: API "
            "clients reject stale verification results after a revision change."
        ),
        **audience("expert"),
    )
    artifact_hash: Optional[str] = Field(
        None,
        description=(
            "Signed artifact hash inspected by this response. Consumer: API "
            "clients reject results whose hash differs from the active signature."
        ),
        **audience("expert"),
    )


# ---------------------------------------------------------------------------
# Path resolvers — JIHAD_* env overrides per Rule #42
# ---------------------------------------------------------------------------


def catalog_root() -> Path:
    """Resolve the rocket catalog directory.

    Production default: ``web/public/data/rocket_models/`` relative to
    the repository root (4 levels up from this module). Tests override
    via ``JIHAD_CATALOG_PATH`` (Rule #42 naming) so the catalog snapshot
    can point at a per-test scratch directory."""
    override = os.environ.get("JIHAD_CATALOG_PATH")
    if override:
        return Path(override)
    # this module: py_glue/m13_py/server/_provenance.py → repo root is 4 parents up
    return Path(__file__).resolve().parents[3] / "web" / "public" / "data" / "rocket_models"


def board_root() -> Path:
    """Resolve the embedded boards directory.

    Production default: ``embedded/boards/`` relative to the repository
    root. Tests override via ``JIHAD_BOARDS_PATH`` (Rule #42 naming)
    so the board snapshot can point at a per-test scratch directory.
    Mirrors :func:`catalog_root` semantics."""
    override = os.environ.get("JIHAD_BOARDS_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / "embedded" / "boards"


# ---------------------------------------------------------------------------
# Snapshot builders
# ---------------------------------------------------------------------------


def hash_file(path: Path) -> Tuple[str, int]:
    """Streaming SHA-256 + size in bytes.

    Streaming so large CSVs (the aero tables can run to tens of KB)
    don't double in memory. 64 KB blocks are the C-stdlib default."""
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


def _walk_folder_files(root: Path) -> List[CatalogFileHash]:
    """Walk a folder recursively, skip dotfiles, hash every regular file.

    Returns the sorted-by-path list — both :func:`build_catalog_snapshot`
    and :func:`build_board_snapshot` use this so the snapshot's order
    contract is identical across surfaces."""
    files: List[CatalogFileHash] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        # Skip dot-prefixed entries (``.git/``, ``.DS_Store``,
        # ``.editorconfig``) so OS / VCS noise doesn't poison the
        # snapshot. Mirrors the Rule #68 ``catalog_integrity`` walker
        # so the two scans never disagree.
        if any(part.startswith(".") for part in rel.parts):
            continue
        # NB: this Rule #67 provenance walker deliberately does NOT skip the
        # derived caches the Rule #68 ``catalog_integrity`` walker excludes
        # (rocket_properties.json + gain_table.{json,bin}). Existing vehicle
        # records already froze snapshots that INCLUDE those files; excluding
        # them here would make a fresh comparison mismatch the stored snapshot
        # → a false Rule #67 tamper. Decoupling the provenance snapshot from
        # derived caches needs a snapshot-schema version bump + re-capture
        # migration (tracked separately), not a silent walker change. The
        # RUN-path fork-decouple is handled by the Rule #68/#92 manifest check
        # (catalog_integrity), which IS derived-cache-excluded.
        sha, size = hash_file(path)
        files.append(
            CatalogFileHash(
                path=rel.as_posix(),
                sha256=sha,
                size_bytes=size,
            )
        )
    return files


def _root_sha256_from_files(files: List[CatalogFileHash]) -> str:
    """SHA-256 over the canonical-JSON of the sorted files list.

    Stable because the list is already path-sorted + every dict key is
    explicit. Lets ``verify-provenance`` compare two snapshots in O(1)
    before deciding whether to walk the per-file drift."""
    canonical = json.dumps(
        [
            {"path": f.path, "sha256": f.sha256, "size_bytes": f.size_bytes}
            for f in files
        ],
        # The list order is already meaningful (path-sorted); per-element
        # dicts have explicit key order so sort_keys here would be a no-op.
        sort_keys=False,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def build_catalog_snapshot(
    catalog_id: str,
    *,
    lineage_kind: Literal[
        "library-clone",
        "family-default",
        "execution-fallback",
    ] = "library-clone",
) -> CatalogSnapshot:
    """Walk the catalog rocket folder + hash every regular file.

    Raises :class:`CatalogNotFoundError` / :class:`CatalogEmptyError` on
    the two failure modes Rule #13 cares about — silent return of an
    empty snapshot would let a sign / lock succeed against a deleted
    rocket.

    J-R7.RULE68.1 — after the existence check (so the legacy
    ``CatalogNotFoundError`` semantics survive) but BEFORE the per-file
    hashing loop, the live catalog is verified against
    ``catalog_manifest.json`` (Rule #68 — Source-of-Truth Integrity).
    A drift between the live files and the CI-sealed manifest raises
    ``CatalogTamperedError`` (subclass of ``CatalogIntegrityError``)
    which the caller (sign / lock endpoint) translates into HTTP 422
    — without this hook, a post-CI tampering of (say)
    ``aero_coeffs.csv`` would silently be captured into a fresh
    snapshot + serve as the new "truth" for every re-clone, defeating
    Rule #67. Strict mode is opt-in via ``JIHAD_CATALOG_STRICT=1`` —
    dev shells without the manifest don't gate sign; production
    deploys set the env."""
    root = catalog_root() / catalog_id
    if not root.is_dir():
        raise CatalogNotFoundError(
            f"catalog rocket '{catalog_id}' not found at {root}"
        )
    # Rule #68 source-of-truth check (runs AFTER the folder exists so
    # the legacy "not found" path is unchanged).
    catalog_integrity.verify_rocket_integrity(catalog_id)
    files = _walk_folder_files(root)
    if not files:
        raise CatalogEmptyError(
            f"catalog rocket '{catalog_id}' has no files at {root}"
        )
    return CatalogSnapshot(
        catalog_id=catalog_id,
        files=files,
        root_sha256=_root_sha256_from_files(files),
        lineage_kind=lineage_kind,
    )


def build_board_snapshot(board_id: str) -> BoardSnapshot:
    """Walk the ``embedded/boards/<board_id>/`` folder + hash every file.

    Mirror of :func:`build_catalog_snapshot` for the board surface. The
    lock manifest captures the board files so a tampered ``board.yaml``
    or ``default.bsp`` between lock + firmware build surfaces as drift
    on the verify endpoint."""
    root = board_root() / board_id
    if not root.is_dir():
        raise BoardNotFoundError(
            f"board '{board_id}' not found at {root}"
        )
    files = _walk_folder_files(root)
    if not files:
        raise BoardEmptyError(
            f"board '{board_id}' has no files at {root}"
        )
    return BoardSnapshot(
        board_id=board_id,
        files=files,
        root_sha256=_root_sha256_from_files(files),
    )


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UNKNOWN_VERSION_LABELS = frozenset(
    {"", "unknown", "unset", "none", "null", "n/a", "0.0.0"}
)


def _expected_sha256(env_name: str) -> Optional[str]:
    """Return a validated expected SHA pin from ``env_name``.

    SHA envs are assertions made by the deployment pipeline, not alternate
    sources of truth. A malformed assertion is therefore a loud deployment
    error instead of a value that may be frozen into a signed manifest.
    """
    raw = os.environ.get(env_name)
    if raw is None:
        return None
    value = raw.strip()
    if _SHA256_RE.fullmatch(value) is None:
        raise InvalidBuildArtifactIdentityError(
            f"{env_name} must be exactly 64 lowercase hexadecimal characters"
        )
    return value


def _cpp_binary_path() -> Path:
    """Resolve the C++ artifact whose code is executing in this process."""
    # Local import avoids making the shared schema module participate in the
    # package's native-extension bootstrap cycle. ``m13_py.jihad_py`` is the
    # exact singleton module re-exported by ``m13_py.__init__``.
    from m13_py import jihad_py  # pylint: disable=import-outside-toplevel

    module_path = getattr(jihad_py, "__file__", None)
    if not module_path:
        raise BuildArtifactNotFoundError(
            "loaded m13_py.jihad_py module has no __file__; cannot identify "
            "the executing C++ binary"
        )
    return Path(module_path).resolve()


_CPP_BINARY_PATH_AT_IMPORT = _cpp_binary_path()
try:
    _CPP_BINARY_SHA256_AT_IMPORT, _ = hash_file(_CPP_BINARY_PATH_AT_IMPORT)
except OSError as exc:  # fail module bootstrap loudly; native identity is core
    raise BuildArtifactNotFoundError(
        f"cannot fingerprint loaded C++ binary at "
        f"{_CPP_BINARY_PATH_AT_IMPORT}: {exc}"
    ) from exc


def _loaded_cpp_binary_identity() -> Tuple[Path, str]:
    """Return the path+SHA captured when the native module was imported."""
    return _CPP_BINARY_PATH_AT_IMPORT, _CPP_BINARY_SHA256_AT_IMPORT


def _wasm_blob_path() -> Path:
    """Resolve the WASM blob served to the browser."""
    override = os.environ.get("JIHAD_WASM_BLOB_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return (
        Path(__file__).resolve().parents[3]
        / "web"
        / "public"
        / "wasm"
        / "jihad_core.wasm"
    )


def _artifact_sha256(
    *,
    label: str,
    path: Path,
    expected_env: str,
) -> str:
    """Hash ``path`` and enforce the optional deployment pin.

    The artifact bytes are mandatory. Split frontend/backend deployments must
    mount the deployed blob (or an immutable byte-identical build artifact)
    via the path override; a SHA label without bytes is not evidence.
    """
    expected = _expected_sha256(expected_env)
    if not path.is_file():
        raise BuildArtifactNotFoundError(
            f"{label} artifact not found at {path}"
        )
    try:
        actual, _ = hash_file(path)
    except OSError as exc:
        raise BuildArtifactNotFoundError(
            f"cannot read {label} artifact at {path}: {exc}"
        ) from exc
    if expected is not None and actual != expected:
        raise BuildArtifactHashMismatchError(
            f"{expected_env} mismatch for {label}: expected={expected} "
            f"actual={actual} path={path}"
        )
    return actual


def _server_source_sha256() -> str:
    """Fingerprint the Python server source bytes behind the release label.

    A package version alone is not a reproducibility identity during active
    development: many source revisions may still report ``0.1.0``. Fold the
    relative path + SHA + size of every server ``.py`` file (plus the package
    bootstrap) into one deterministic root so ``server_version`` changes when
    executable Python changes, even before the next formal release bump.
    """
    server_root = Path(__file__).resolve().parent
    source_paths = sorted(server_root.rglob("*.py"))
    package_init = server_root.parent / "__init__.py"
    if package_init.is_file():
        source_paths.append(package_init)
    entries = []
    for path in sorted(set(source_paths)):
        sha256, size_bytes = hash_file(path)
        try:
            relative_path = path.relative_to(server_root.parent).as_posix()
        except ValueError:  # defensive; every current path is below m13_py/
            relative_path = path.name
        entries.append(
            {
                "path": relative_path,
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        )
    if not entries:
        raise BuildArtifactNotFoundError(
            f"Python server source not found under {server_root}"
        )
    canonical = json.dumps(
        entries, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


_SERVER_SOURCE_SHA256_AT_IMPORT = _server_source_sha256()
"""Python server source identity captured when this process imported it.

Hashing lazily at sign time could claim newly-written source bytes while the
process still executes older already-imported bytecode. The import-time pin is
the closest reproducible identity for the running Python server.
"""


def _server_version() -> str:
    configured = os.environ.get("JIHAD_SERVER_VERSION")
    if configured is None:
        from m13_py import __version__ as package_version  # local: see above

        configured = package_version
    value = str(configured).strip()
    if value.lower() in _UNKNOWN_VERSION_LABELS:
        raise InvalidBuildArtifactIdentityError(
            "server version is missing or a placeholder; set a concrete "
            "JIHAD_SERVER_VERSION or build m13_py with a real __version__"
        )
    return f"{value}+server.sha256.{_SERVER_SOURCE_SHA256_AT_IMPORT}"


def build_environment_incomplete_fields(env: BuildEnvironment) -> List[str]:
    """List fields that cannot carry sign/lock authority.

    Kept separate from the tolerant Pydantic schema so historical manifests
    containing ``unknown`` / ``null`` remain readable and hash-stable while
    every authority decision can quarantine them consistently.
    """
    invalid: List[str] = []
    server_version = (env.server_version or "").strip().lower()
    if server_version in _UNKNOWN_VERSION_LABELS:
        invalid.append("server_version")
    if env.cpp_binary_sha is None or _SHA256_RE.fullmatch(env.cpp_binary_sha) is None:
        invalid.append("cpp_binary_sha")
    if env.wasm_blob_sha is None or _SHA256_RE.fullmatch(env.wasm_blob_sha) is None:
        invalid.append("wasm_blob_sha")
    python_version = (env.python_version or "").strip().lower()
    if python_version in _UNKNOWN_VERSION_LABELS:
        invalid.append("python_version")
    return invalid


def require_complete_build_environment(env: BuildEnvironment) -> None:
    """Raise when ``env`` cannot be used as signed authority evidence."""
    invalid = build_environment_incomplete_fields(env)
    if invalid:
        raise BuildEnvironmentIncompleteError(invalid)


def compare_build_environments(
    captured: BuildEnvironment,
    current: BuildEnvironment,
) -> List[str]:
    """Return actionable completeness/drift notes for two environments."""
    captured_invalid = build_environment_incomplete_fields(captured)
    if captured_invalid:
        return [
            "captured build_environment incomplete: "
            + ", ".join(captured_invalid)
            + " — fork and re-sign; historical signed bytes are immutable"
        ]
    current_invalid = build_environment_incomplete_fields(current)
    if current_invalid:
        return [
            "current build_environment incomplete: "
            + ", ".join(current_invalid)
        ]

    notes: List[str] = []
    if captured.server_version != current.server_version:
        notes.append(
            f"server_version changed: '{captured.server_version}' -> "
            f"'{current.server_version}'"
        )
    if captured.python_version != current.python_version:
        notes.append(
            f"python_version changed: '{captured.python_version}' -> "
            f"'{current.python_version}'"
        )
    if captured.cpp_binary_sha != current.cpp_binary_sha:
        notes.append("cpp_binary_sha changed")
    if captured.wasm_blob_sha != current.wasm_blob_sha:
        notes.append("wasm_blob_sha changed")
    return notes


def build_environment() -> BuildEnvironment:
    """Capture a complete, byte-derived build identity for sign / lock.

    The loaded C++ extension and deployed WASM are hashed directly. Optional
    ``JIHAD_*_SHA`` variables are verified expected pins. This function never
    returns ``unknown`` / ``None``: missing or mismatched authority inputs
    raise :class:`BuildEnvironmentError` before a caller mutates a record.
    """
    cpp_path, loaded_cpp_sha = _loaded_cpp_binary_identity()
    disk_cpp_sha = _artifact_sha256(
        label="C++ pybind",
        path=cpp_path,
        expected_env="JIHAD_CPP_BINARY_SHA",
    )
    if disk_cpp_sha != loaded_cpp_sha:
        raise BuildArtifactHashMismatchError(
            "loaded C++ identity no longer matches the artifact on disk: "
            f"loaded={loaded_cpp_sha} disk={disk_cpp_sha} path={cpp_path}. "
            "Restart from a trusted build; do not sign during a native "
            "hot-rebuild."
        )
    cpp_sha = loaded_cpp_sha
    wasm_path = _wasm_blob_path()
    wasm_sha = _artifact_sha256(
        label="WASM",
        path=wasm_path,
        expected_env="JIHAD_WASM_BLOB_SHA",
    )
    env = BuildEnvironment(
        server_version=_server_version(),
        cpp_binary_sha=cpp_sha,
        wasm_blob_sha=wasm_sha,
        python_version=(
            f"{sys.version_info.major}."
            f"{sys.version_info.minor}."
            f"{sys.version_info.micro}"
        ),
    )
    require_complete_build_environment(env)
    return env


# ---------------------------------------------------------------------------
# Canonical-JSON hash (the single sign / lock primitive)
# ---------------------------------------------------------------------------


def build_toolchain_snapshot() -> ToolchainSnapshot:
    """Capture the build server's toolchain identity for release provenance.

    Founded J-PIPELINE.RULE67.BURN 2026-06-05. The values come from
    ``JIHAD_TOOLCHAIN_*`` env vars (Rule #42 naming convention) which
    the build pipeline populates by running:

        sha256sum $(which arm-none-eabi-gcc) | awk '{print $1}'
        # → JIHAD_TOOLCHAIN_BINARY_SHA
        arm-none-eabi-gcc --version | head -1
        # → JIHAD_TOOLCHAIN_VERSION_STRING
        sha256sum $(which arm-none-eabi-ld) | awk '{print $1}'
        # → JIHAD_TOOLCHAIN_LINKER_SHA
        # JIHAD_TOOLCHAIN_FLAGS_HASH is computed by
        #   `tools/capture_toolchain_fingerprint.py` (built in B5)
        #   from the canonical flags in embedded/cmake/arm-none-eabi.cmake.

    The ``id`` field MUST be set explicitly via JIHAD_TOOLCHAIN_ID so
    that the allow-list lookup is deterministic (the binary SHA alone
    can match multiple host platforms; the id disambiguates).

    Test fixtures override via the env vars directly.

    Raises:
        ProvenanceError: if any of the 5 env vars is missing. We
            fail-loud rather than fabricating defaults (Rule #13 +
            Rule #36 — the manifest would carry a lie otherwise).
    """
    missing: List[str] = []
    env_map = {
        "toolchain_id": "JIHAD_TOOLCHAIN_ID",
        "version_string": "JIHAD_TOOLCHAIN_VERSION_STRING",
        "binary_sha256": "JIHAD_TOOLCHAIN_BINARY_SHA",
        "linker_sha256": "JIHAD_TOOLCHAIN_LINKER_SHA",
        "flags_canonical_hash": "JIHAD_TOOLCHAIN_FLAGS_HASH",
    }
    values = {}
    for field_name, env_name in env_map.items():
        v = os.environ.get(env_name)
        if not v:
            missing.append(env_name)
        else:
            values[field_name] = v
    if missing:
        raise ProvenanceError(
            "Cannot build ToolchainSnapshot — these env vars are not "
            "set on the build server: " + ", ".join(missing) + ". "
            "Run `tools/capture_toolchain_fingerprint.py --export` to "
            "populate them, or set them manually in the deployment env. "
            "Founded J-PIPELINE.RULE67.BURN 2026-06-05."
        )
    return ToolchainSnapshot(**values)


def manifest_hash(
    model: _AliasModel,
    *,
    version: int = _hash_stability.CURRENT_MANIFEST_HASH_VERSION,
) -> str:
    """SHA-256 over the canonical-JSON of any manifest model.

    Round-trips through ``json.loads`` + ``json.dumps(sort_keys=True,
    separators=(",", ":"))`` so the hash is independent of Pydantic's
    serialisation ordering quirks — an offline verifier with just the
    manifest JSON + a JSON parser can recompute it bit-identically.

    Works on any ``CamelAliasModel`` subclass, including
    :class:`vehicles.SignManifest` and
    :class:`missions.SimulationScenarioSignManifest`.

    J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema Evolution):
    delegates to :func:`_hash_stability.dispatch_manifest_hash`, which
    routes on ``version`` so a record signed under v1 keeps verifying
    via v1 even after the server starts signing new records under v2.
    The default keeps every legacy call site (which passes no
    ``version``) hashing under v1 — the existing recipe."""
    return _hash_stability.dispatch_manifest_hash(model, version=version)


def manifest_hash_matches(
    model: _AliasModel,
    captured_hash: Optional[str],
    *,
    version: int,
) -> bool:
    """Verify that a stored manifest is still bound to its record hash.

    Completeness validation alone is insufficient: an attacker (or accidental
    in-memory mutation) could replace legacy ``unknown`` / ``null`` values
    with plausible live values while leaving the historical ``signed_hash``
    untouched. Every authority path calls this helper before trusting the
    manifest fields.
    """
    if captured_hash is None or _SHA256_RE.fullmatch(captured_hash) is None:
        return False
    try:
        current = manifest_hash(model, version=version)
    except _hash_stability.HashStabilityError:
        return False
    return hmac.compare_digest(current, captured_hash)


def draft_hash_matches(
    captured_hash: Optional[str],
    current_hash: Optional[str],
) -> bool:
    """Constant-time binding check for a manifest's draft sub-hash."""
    if (
        captured_hash is None
        or current_hash is None
        or _SHA256_RE.fullmatch(captured_hash) is None
        or _SHA256_RE.fullmatch(current_hash) is None
    ):
        return False
    return hmac.compare_digest(captured_hash, current_hash)


# ---------------------------------------------------------------------------
# Generic drift enumeration (shared by every verify endpoint)
# ---------------------------------------------------------------------------


def enumerate_file_drift(
    captured: List[CatalogFileHash],
    current: List[CatalogFileHash],
) -> List[ProvenanceDrift]:
    """Return a sorted list of ``ProvenanceDrift`` for every changed file.

    Common helper used by both ``vehicles.verify_provenance`` and the
    two mission verify endpoints (and the future burn / cert_pack
    endpoints) so the "added / removed / modified" enumeration shape
    is byte-identical across surfaces."""
    captured_by_path = {f.path: f for f in captured}
    current_by_path = {f.path: f for f in current}
    drift_rows: List[ProvenanceDrift] = []
    for path in sorted(set(captured_by_path) | set(current_by_path)):
        cap = captured_by_path.get(path)
        cur = current_by_path.get(path)
        if cap is None:
            assert cur is not None  # set arithmetic guarantees one or the other
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="added",
                    captured_sha256=None,
                    current_sha256=cur.sha256,
                )
            )
        elif cur is None:
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="removed",
                    captured_sha256=cap.sha256,
                    current_sha256=None,
                )
            )
        elif cap.sha256 != cur.sha256:
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="modified",
                    captured_sha256=cap.sha256,
                    current_sha256=cur.sha256,
                )
            )
    return drift_rows


__all__ = [
    # Exceptions
    "ProvenanceError",
    "CatalogNotFoundError",
    "CatalogEmptyError",
    "BoardNotFoundError",
    "BoardEmptyError",
    "BuildEnvironmentError",
    "BuildArtifactNotFoundError",
    "BuildArtifactHashMismatchError",
    "InvalidBuildArtifactIdentityError",
    "BuildEnvironmentIncompleteError",
    # Schemas
    "CatalogFileHash",
    "CatalogSnapshot",
    "BoardSnapshot",
    "BuildEnvironment",
    "ProvenanceDrift",
    "ProvenanceVerification",
    # Helpers
    "catalog_root",
    "board_root",
    "hash_file",
    "build_catalog_snapshot",
    "build_board_snapshot",
    "build_environment",
    "build_environment_incomplete_fields",
    "require_complete_build_environment",
    "compare_build_environments",
    "manifest_hash",
    "manifest_hash_matches",
    "draft_hash_matches",
    "enumerate_file_drift",
]
