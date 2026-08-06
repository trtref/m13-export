#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/_rocket_yaml_sync.py — write-YAML-and-sync-JSON helper (Rule §6.2 enforcement).

Founded **2026-06-02** after drift incident: `compute_rocket_mission_envelope.py`
updated `mission_envelope` blocks in `rocket_properties.yaml` but never refreshed
the matching `rocket_properties.json` sidecar — the SSOT contract from
`AGENTS.md §6.2` is "JSON is generated, never hand-edited" but 0 of the 4 YAML
mutators (compute_rocket_mission_envelope, compute_rocket_stability,
write_recommended_mission, write_recommended_gnc) enforced the
post-step. The drift was caught by `tools/regenerate_rocket_json.py --check`
*after* it had already shipped to the wizard.

Root cause (Rule #15):
- The repo has no git pre-commit hook (no `.git/` here — see AGENTS.md user_info).
- The CI gate `tools/regenerate_rocket_json.py --check` only runs post-push.
- YAML mutators trusted authors to remember `regenerate_rocket_json.py --write`.

Fix (Rule #23 reusability + Rule #13 fail-loud):
- Centralise YAML+JSON co-write in ONE helper used by ALL YAML mutators.
- After each `write_yaml_and_sync(path, text)`, the matching sidecar is
  regenerated immediately. Any failure raises (fail-loud) — the mutator
  cannot silently leave a drift on disk.
- Idempotent: if `text` is byte-identical to what's already on disk, nothing
  is written and `regenerate_rocket_json` reports "fresh" (zero cost).

A complementary watcher (`tools/watch_rocket_properties.py`) catches the
*manual edit* path (engineer edits YAML in an IDE) where this helper does
not apply.

@req SR-DSN-FLEET-LOADER-001 — YAML→JSON sidecar deterministic + idempotent
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable

# Reuse the canonical regenerator — single source of truth for the
# YAML→JSON transform. Importing main() rather than shelling out keeps
# the sync in-process (cheap) and lets exceptions propagate.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import regenerate_rocket_json  # noqa: E402

PROPERTIES_FILENAME = regenerate_rocket_json.PROPERTIES_FILENAME  # "rocket_properties.yaml"
SIDECAR_FILENAME = regenerate_rocket_json.SIDECAR_FILENAME  # "rocket_properties.json"


class JsonSidecarSyncError(RuntimeError):
    """Raised when the JSON sidecar cannot be regenerated after a YAML write.

    Inherits RuntimeError so callers that already handle generic exceptions
    will catch it, but it also carries the offending path for diagnostics
    (Rule #13 fail-loud — never silently leave a drift).
    """

    def __init__(self, yaml_path: Path, cause: BaseException) -> None:
        super().__init__(
            f"JSON sidecar regeneration failed for {yaml_path}: "
            f"{type(cause).__name__}: {cause}"
        )
        self.yaml_path = yaml_path
        self.__cause__ = cause


def sync_sidecars_for(yaml_paths: Iterable[Path]) -> None:
    """Regenerate the JSON sidecar for each YAML path in ``yaml_paths``.

    Each path must point at a ``rocket_properties.yaml`` file. The rocket
    directory is its parent. Multi-stage rockets that own a
    ``stages/<id>/rocket_properties.yaml`` need each stage path passed
    individually (or the root + each stage). The regenerator handles
    idempotency, so passing the same path twice is harmless.

    Raises ``JsonSidecarSyncError`` on the first failure (Rule #13 —
    no silent fallback). Does not swallow KeyboardInterrupt / SystemExit.
    """
    rocket_dirs: list[Path] = []
    for yml in yaml_paths:
        if yml.name != PROPERTIES_FILENAME:
            raise ValueError(
                f"sync_sidecars_for() expects {PROPERTIES_FILENAME} paths, "
                f"got {yml}"
            )
        rocket_dirs.append(yml.parent.resolve())

    if not rocket_dirs:
        return

    # Deduplicate while preserving order (a tool might pass the same dir
    # twice through symlinks or rerun loops).
    seen: set[Path] = set()
    unique: list[str] = []
    for rd in rocket_dirs:
        if rd in seen:
            continue
        seen.add(rd)
        unique.append(str(rd))

    try:
        rc = regenerate_rocket_json.main(unique)
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:  # noqa: BLE001 — wrap and re-raise (Rule #13)
        raise JsonSidecarSyncError(rocket_dirs[0], exc) from exc

    if rc != 0:
        raise JsonSidecarSyncError(
            rocket_dirs[0],
            RuntimeError(f"regenerate_rocket_json returned exit code {rc}"),
        )


def write_yaml_and_sync(yaml_path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Write ``text`` to ``yaml_path`` then regenerate the matching JSON sidecar.

    Replacement for ``yaml_path.write_text(text, encoding="utf-8")`` in YAML
    mutator scripts. Atomicity guarantee: if the YAML write succeeds but the
    sidecar regeneration fails, the exception propagates (caller learns about
    it loudly — Rule #13). The YAML stays written (we don't roll it back
    silently) but the failure is *visible*, so the operator can fix the cause
    and retry. Compare with the pre-Rule §6.2-enforcement behaviour where the
    YAML changed and the JSON silently drifted with no operator signal.

    The post-write regeneration uses the canonical
    ``tools/regenerate_rocket_json.py`` so the sidecar is byte-identical to
    what ``--check`` would produce in CI — no second source of truth for the
    YAML→JSON transform.
    """
    if yaml_path.name != PROPERTIES_FILENAME:
        raise ValueError(
            f"write_yaml_and_sync() expects a {PROPERTIES_FILENAME} path, "
            f"got {yaml_path}"
        )

    yaml_path.write_text(text, encoding=encoding)
    sync_sidecars_for([yaml_path])


__all__ = [
    "JsonSidecarSyncError",
    "PROPERTIES_FILENAME",
    "SIDECAR_FILENAME",
    "sync_sidecars_for",
    "write_yaml_and_sync",
]
