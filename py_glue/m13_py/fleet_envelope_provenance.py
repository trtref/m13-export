"""Scoped provenance for measured Fleet launch-envelope profiles.

The native extension's ``__build_fingerprint__`` is an ABI freshness guard.  It
intentionally covers every public C++ header, including headers that cannot
influence a passive launch-envelope measurement.  Using that fingerprint as a
physics-evidence identity made unrelated native edits invalidate every rocket.

This module defines the narrower, explicit source manifest consumed by the
measurement route.  The manifest remains conservative: common plant,
environment, launcher and server-run sources are always covered, while the
closed-loop GNC/control sources are added only for air-launched profiles.
Rocket model bytes are pinned separately by ``batch_runs``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[2]
MEASUREMENT_PROVENANCE_SCHEMA = "fleet-envelope-measurement-inputs-v1"

# Files which define how launch conditions are selected, sent through the
# canonical run service, and converted into measured reach.  Keep this list
# explicit so UI, documentation, embedded-board and unrelated native changes
# do not invalidate physical evidence.
_COMMON_FILES = (
    "core_cpp/CMakeLists.txt",
    "docs/system/MISSION_ARCHETYPES.yaml",
    "py_glue/bindings/jihad_py_module.cpp",
    "py_glue/m13_py/fleet_envelope_provenance.py",
    "py_glue/m13_py/server/app.py",
    "py_glue/m13_py/server/batch_runs.py",
    "py_glue/m13_py/server/presets.py",
    "py_glue/m13_py/server/schemas.py",
    "tools/compute_rocket_mission_envelope.py",
    "tools/generate_fleet_launch_envelopes.py",
)

_COMMON_GLOBS = (
    "core_cpp/include/jihad/math/**/*",
    "core_cpp/include/jihad/dynamics/**/*",
    "core_cpp/include/jihad/fleet/**/*",
    "core_cpp/include/jihad/sim/**/*",
    "core_cpp/src/math/*.cpp",
    "core_cpp/src/dynamics/*.cpp",
    "core_cpp/src/fleet/*.cpp",
    "core_cpp/src/sim/*.cpp",
    "core_cpp/src/sim/launchers/*.cpp",
)

_AIR_CLOSED_LOOP_FILES = (
    "py_glue/m13_py/server/gnc_factories.py",
    "py_glue/m13_py/server/gnc_compile.py",
)

_AIR_CLOSED_LOOP_GLOBS = (
    "core_cpp/include/jihad/control/**/*",
    "core_cpp/include/jihad/gnc/**/*",
    "core_cpp/include/jihad/nav/**/*",
    "core_cpp/src/control/*.cpp",
    "core_cpp/src/gnc/*.cpp",
    "core_cpp/src/nav/*.cpp",
)


def _relative_source_paths(launch_mode: str, root: Path) -> list[str]:
    if launch_mode not in {"ground", "air"}:
        raise ValueError(f"unsupported Fleet envelope launch mode: {launch_mode}")
    relative_paths = set(_COMMON_FILES)
    patterns: Iterable[str] = _COMMON_GLOBS
    if launch_mode == "air":
        relative_paths.update(_AIR_CLOSED_LOOP_FILES)
        patterns = (*_COMMON_GLOBS, *_AIR_CLOSED_LOOP_GLOBS)
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.is_file():
                relative_paths.add(path.relative_to(root).as_posix())
    return sorted(relative_paths)


def measurement_source_manifest(
    launch_mode: str,
    *,
    repo_root: Path = REPO_ROOT,
) -> dict[str, str]:
    """Return the deterministic per-file manifest for one measurement mode."""
    root = repo_root.resolve()
    manifest: dict[str, str] = {}
    for relative_path in _relative_source_paths(launch_mode, root):
        path = root / relative_path
        if not path.is_file():
            raise FileNotFoundError(
                f"Fleet envelope provenance input is missing: {relative_path}"
            )
        manifest[relative_path] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not manifest:
        raise RuntimeError("Fleet envelope provenance manifest is empty")
    return manifest


def measurement_inputs_sha256(
    launch_mode: str,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[str, dict[str, str]]:
    """Hash the canonical scoped manifest and return ``(digest, manifest)``."""
    manifest = measurement_source_manifest(launch_mode, repo_root=repo_root)
    return measurement_manifest_sha256(launch_mode, manifest), manifest


def measurement_manifest_sha256(
    launch_mode: str,
    manifest: dict[str, str],
) -> str:
    """Hash a captured manifest using the versioned measurement contract."""
    if launch_mode not in {"ground", "air"}:
        raise ValueError(f"unsupported Fleet envelope launch mode: {launch_mode}")
    canonical = json.dumps(
        {
            "schema": MEASUREMENT_PROVENANCE_SCHEMA,
            "launch_mode": launch_mode,
            "sources": manifest,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def canonical_profile_sha256(profile: dict[str, object]) -> str:
    """Return a per-profile identity unaffected by sibling rocket updates."""
    canonical = json.dumps(
        profile,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
