#!/usr/bin/env python3
"""One-time Stage 6 legacy hardware identity migration archive.

This tool is intentionally outside every runtime package.  It inventories the
pre-cutover identifiers from ``data/hw_catalog`` and ``data/components``, maps
only identities whose semantics are preserved by ``HardwareCatalogV2``, and
records every other identity as explicitly retired or unmappable.  It never
edits a catalog, database, signed artifact, or input draft.

Default invocation is a pure dry run which prints a deterministic JSON report::

    python3 tools/hardware_stage6_legacy_migration.py

To create the one-time byte-exact backup and report in a new directory::

    python3 tools/hardware_stage6_legacy_migration.py \
      --archive-dir /secure/archive/hardware-stage6-cutover

An exported legacy Pinia draft may be included with ``--legacy-draft``.  The
draft is backed up byte-for-byte and projected into a non-authoritative
migration envelope.  A draft carrying any signing marker is refused: signed
artifacts must be revised through their owning service, never rewritten by a
migration utility.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml


_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCHEMA_VERSION = 1

_LEGACY_CATALOG_FILES = (
    "data/hw_catalog/boards.yaml",
    "data/hw_catalog/sensors.yaml",
    "data/hw_catalog/protocols.yaml",
    "data/components/index.generated.json",
)
_RUNTIME_CATALOG_TREES = (
    "data/hw_catalog",
    "data/components",
)

# The old L2 catalog cannot be mechanically normalised safely.  These are
# one-time, reviewed disposition decisions, not runtime aliases.  In
# particular, a specific ZED-F9P part must not silently become a generic UBX
# driver and a procured pyro computer must not become an empty category.
_L2_DECISIONS: dict[tuple[str, str], tuple[str, str | None, str]] = {
    ("hw_catalog.boards", "px4/fmu-v6x"): (
        "mapped",
        "board/pixhawk-6x",
        "Exact board identity is represented by the on-disk Pixhawk 6X BSP.",
    ),
    ("hw_catalog.boards", "micoair/h743"): (
        "mapped",
        "board/micoair-h743",
        "Exact board identity is represented by the on-disk MicoAir H743 BSP.",
    ),
    ("hw_catalog.boards", "px4/fmu-v6c"): (
        "retired",
        None,
        "No on-disk BSP/pin-map exists; the board cannot enter a flight configuration.",
    ),
    ("hw_catalog.boards", "px4/fmu-v6x-rt"): (
        "retired",
        None,
        "No on-disk BSP/pin-map exists; the board cannot enter a flight configuration.",
    ),
    ("hw_catalog.boards", "cuav/x7-plus"): (
        "retired",
        None,
        "No on-disk BSP/pin-map exists; the board cannot enter a flight configuration.",
    ),
    ("hw_catalog.boards", "ark/fmu-v6x"): (
        "retired",
        None,
        "No on-disk BSP/pin-map exists; the board cannot enter a flight configuration.",
    ),
    ("hw_catalog.sensors", "tdk/icm-45686"): (
        "mapped",
        "component/imu-icm45686",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "tdk/icm-42688p"): (
        "mapped",
        "component/imu-icm42688p",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "bosch/bmi088"): (
        "mapped",
        "component/imu-bmi088",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "bosch/bmi270"): (
        "mapped",
        "component/imu-bmi270",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "bosch/bmp388"): (
        "mapped",
        "component/baro-bmp388",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "tdk/icp-20100"): (
        "mapped",
        "component/baro-icp201xx",
        "The canonical ICP-201xx driver family explicitly includes ICP-20100.",
    ),
    ("hw_catalog.sensors", "infineon/dps310"): (
        "mapped",
        "component/baro-dps310",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "bosch/bmm150"): (
        "mapped",
        "component/mag-bmm150",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "isentek/ist8310"): (
        "mapped",
        "component/mag-ist8310",
        "Exact sensor part and driver family are preserved.",
    ),
    ("hw_catalog.sensors", "ublox/zed-f9p"): (
        "unmappable",
        None,
        "The canonical GPS row is a generic UBX driver, not a procured ZED-F9P part; automatic conversion would erase identity.",
    ),
    ("hw_catalog.sensors", "featherweight/pyro-computer"): (
        "unmappable",
        None,
        "No canonical selectable pyro part or runtime-authoritative driver exists.",
    ),
    ("hw_catalog.sensors", "ti/ina226"): (
        "mapped",
        "component/power-monitor-ina226",
        "Exact power-monitor part and driver family are preserved.",
    ),
    ("hw_catalog.protocols", "mavlink-v2"): (
        "mapped",
        "protocol/mavlink-v2",
        "Application protocol identity is preserved under the canonical namespace.",
    ),
    ("hw_catalog.protocols", "cyphal-v1"): (
        "mapped",
        "protocol/cyphal-v1",
        "Application protocol identity is preserved under the canonical namespace.",
    ),
    ("hw_catalog.protocols", "ubx"): (
        "mapped",
        "protocol/ubx",
        "Application protocol identity is preserved under the canonical namespace.",
    ),
    ("hw_catalog.protocols", "dshot"): (
        "mapped",
        "protocol/dshot",
        "Application protocol identity is preserved under the canonical namespace.",
    ),
    ("hw_catalog.protocols", "sbus"): (
        "mapped",
        "protocol/sbus",
        "Application protocol identity is preserved under the canonical namespace.",
    ),
}

_SIGNED_MARKERS = frozenset(
    {
        "signed_at",
        "signed_by",
        "signed_hash",
        "signed_manifest",
        "signedAt",
        "signedBy",
        "signedHash",
        "signedManifest",
        "signature",
        "signature_b64",
        "signatureB64",
    }
)

_REQUIRED_MANUAL_FIELDS = (
    "identity.vehicle_id + current vehicle_signed_hash",
    "stable component instance_id values and canonical roles",
    "board endpoint + transport + bus instance + address/node per assignment",
    "canonical driver_id per assignment",
    "power source, rails, and known loads",
    "vehicle-family/stabilization applicability inherited from upstream artifacts",
)


class MigrationError(RuntimeError):
    """The one-time migration cannot produce an honest complete report."""


@dataclass(frozen=True, order=True)
class MigrationDecision:
    source: str
    source_path: str
    legacy_id: str
    disposition: str
    canonical_id: str | None
    reason: str


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical_json(payload: Any, *, pretty: bool = False) -> bytes:
    separators = None if pretty else (",", ":")
    return (
        json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            indent=2 if pretty else None,
            separators=separators,
        )
        + "\n"
    ).encode("utf-8")


def _read_yaml_rows(path: Path, label: str) -> list[dict[str, Any]]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise MigrationError(
            f"cannot read {label} from {path}: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, list):
        raise MigrationError(f"{label} must be a YAML list: {path}")
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(payload):
        if not isinstance(row, dict):
            raise MigrationError(f"{label}[{index}] must be a mapping")
        rows.append(row)
    return rows


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MigrationError(
            f"cannot read {label} from {path}: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise MigrationError(f"{label} must be a JSON object: {path}")
    return payload


def _required_id(row: Mapping[str, Any], key: str, label: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise MigrationError(f"{label}.{key} must be a non-empty string")
    return value


def _unique_ids(rows: Iterable[Mapping[str, Any]], key: str, label: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        legacy_id = _required_id(row, key, f"{label}[{index}]")
        if legacy_id in seen:
            raise MigrationError(f"duplicate legacy id {legacy_id!r} in {label}")
        seen.add(legacy_id)
        result.append(legacy_id)
    return sorted(result)


def _component_rows(repo_root: Path) -> list[dict[str, Any]]:
    payload = _read_json_object(
        repo_root / "data/components/index.generated.json", "component catalog"
    )
    rows = payload.get("components")
    if not isinstance(rows, list):
        raise MigrationError("component catalog .components must be a list")
    checked: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise MigrationError(f"component catalog components[{index}] must be an object")
        checked.append(row)
    return checked


def canonical_target_ids(repo_root: Path) -> frozenset[str]:
    """Derive the canonical public identities without importing server runtime."""

    components = _component_rows(repo_root)
    target_ids: set[str] = set()
    for index, row in enumerate(components):
        source_id = _required_id(row, "id", f"components[{index}]")
        category = _required_id(row, "category", f"components[{index}]")
        prefix = "board" if category == "fc" else "component"
        target_ids.add(f"{prefix}/{source_id}")

    protocols = _read_yaml_rows(repo_root / "data/hw_catalog/protocols.yaml", "protocol catalog")
    for protocol_id in _unique_ids(protocols, "catalog_id", "protocols"):
        target_ids.add(f"protocol/{protocol_id}")
    return frozenset(target_ids)


def inventory_decisions(repo_root: Path) -> tuple[MigrationDecision, ...]:
    """Return one explicit decision for every pre-cutover source identity."""

    sources = (
        (
            "hw_catalog.boards",
            "data/hw_catalog/boards.yaml",
            _read_yaml_rows(repo_root / "data/hw_catalog/boards.yaml", "legacy board catalog"),
            "catalog_id",
        ),
        (
            "hw_catalog.sensors",
            "data/hw_catalog/sensors.yaml",
            _read_yaml_rows(repo_root / "data/hw_catalog/sensors.yaml", "legacy sensor catalog"),
            "catalog_id",
        ),
        (
            "hw_catalog.protocols",
            "data/hw_catalog/protocols.yaml",
            _read_yaml_rows(
                repo_root / "data/hw_catalog/protocols.yaml", "legacy protocol catalog"
            ),
            "catalog_id",
        ),
    )
    targets = canonical_target_ids(repo_root)
    decisions: list[MigrationDecision] = []

    observed_l2: set[tuple[str, str]] = set()
    for source, source_path, rows, key in sources:
        for legacy_id in _unique_ids(rows, key, source):
            decision_key = (source, legacy_id)
            observed_l2.add(decision_key)
            raw = _L2_DECISIONS.get(decision_key)
            if raw is None:
                raise MigrationError(
                    f"legacy id {source}:{legacy_id} has no reviewed migration decision"
                )
            disposition, canonical_id, reason = raw
            decisions.append(
                MigrationDecision(
                    source=source,
                    source_path=source_path,
                    legacy_id=legacy_id,
                    disposition=disposition,
                    canonical_id=canonical_id,
                    reason=reason,
                )
            )

    stale_decisions = sorted(set(_L2_DECISIONS) - observed_l2)
    if stale_decisions:
        formatted = ", ".join(f"{source}:{legacy_id}" for source, legacy_id in stale_decisions)
        raise MigrationError(f"reviewed decision(s) no longer have a source row: {formatted}")

    component_source = "components.index"
    component_path = "data/components/index.generated.json"
    for index, row in enumerate(_component_rows(repo_root)):
        legacy_id = _required_id(row, "id", f"components[{index}]")
        category = _required_id(row, "category", f"components[{index}]")
        canonical_id = f"{'board' if category == 'fc' else 'component'}/{legacy_id}"
        decisions.append(
            MigrationDecision(
                source=component_source,
                source_path=component_path,
                legacy_id=legacy_id,
                disposition="mapped",
                canonical_id=canonical_id,
                reason="Generated component identity is preserved under its canonical namespace.",
            )
        )

    for decision in decisions:
        if decision.disposition not in {"mapped", "retired", "unmappable"}:
            raise MigrationError(
                f"invalid disposition {decision.disposition!r} for {decision.source}:{decision.legacy_id}"
            )
        if decision.disposition == "mapped":
            if decision.canonical_id not in targets:
                raise MigrationError(
                    f"mapped target {decision.canonical_id!r} for "
                    f"{decision.source}:{decision.legacy_id} is absent from canonical sources"
                )
        elif decision.canonical_id is not None:
            raise MigrationError(
                f"{decision.disposition} decision {decision.source}:{decision.legacy_id} "
                "must not carry a canonical target"
            )

    ordered = tuple(sorted(decisions))
    identity_keys = [(item.source, item.legacy_id) for item in ordered]
    if len(identity_keys) != len(set(identity_keys)):
        raise MigrationError("migration decisions contain duplicate source/id identities")
    return ordered


def _source_hashes(repo_root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for relative in _LEGACY_CATALOG_FILES:
        path = repo_root / relative
        try:
            hashes[relative] = _sha256_bytes(path.read_bytes())
        except OSError as exc:
            raise MigrationError(
                f"cannot hash migration source {path}: {type(exc).__name__}: {exc}"
            ) from exc
    return hashes


def build_report(repo_root: Path) -> dict[str, Any]:
    decisions = inventory_decisions(repo_root)
    rows = [asdict(item) for item in decisions]
    inventory = [{"source": item.source, "legacy_id": item.legacy_id} for item in decisions]
    summary = {name: 0 for name in ("mapped", "retired", "unmappable")}
    for item in decisions:
        summary[item.disposition] += 1
    summary["total"] = len(decisions)
    return {
        "schema_version": _SCHEMA_VERSION,
        "artifact_kind": "jihad.hardware_stage6_legacy_id_migration_fixture",
        "scope": ["data/hw_catalog", "data/components"],
        "source_file_sha256": _source_hashes(repo_root),
        "legacy_id_inventory_sha256": _sha256_bytes(_canonical_json(inventory)),
        "decision_sha256": _sha256_bytes(_canonical_json(rows)),
        "summary": summary,
        "decisions": rows,
    }


def report_bytes(repo_root: Path) -> bytes:
    return _canonical_json(build_report(repo_root), pretty=True)


def _contains_signing_authority(value: Any) -> tuple[str, ...]:
    found: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key in _SIGNED_MARKERS and child not in (None, "", False, [], {}):
                    found.add(key)
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return tuple(sorted(found))


def _decision_index(
    decisions: Sequence[MigrationDecision],
) -> dict[tuple[str, str], MigrationDecision]:
    return {(item.source, item.legacy_id): item for item in decisions}


def _optional_string(payload: Mapping[str, Any], *keys: str) -> str | None:
    present = [(key, payload[key]) for key in keys if key in payload]
    if not present:
        return None
    normalised: list[tuple[str, str]] = []
    for key, value in present:
        if not isinstance(value, str) or not value.strip():
            raise MigrationError(f"legacy draft field {key} must be a non-empty string")
        normalised.append((key, value))
    distinct = {value for _, value in normalised}
    if len(distinct) != 1:
        details = ", ".join(f"{key}={value!r}" for key, value in normalised)
        raise MigrationError(f"conflicting legacy draft aliases: {details}")
    return normalised[0][1]


def project_legacy_draft(path: Path, decisions: Sequence[MigrationDecision]) -> dict[str, Any]:
    """Project an unsigned exported draft without creating runtime authority."""

    payload = _read_json_object(path, "legacy hardware draft")
    signed_markers = _contains_signing_authority(payload)
    if signed_markers:
        raise MigrationError(
            "signed legacy draft refused; signing marker(s): " + ", ".join(signed_markers)
        )

    by_id = _decision_index(decisions)
    board_id = _optional_string(payload, "selectedBoardId", "selected_board_id", "board_id")
    sensor_rows = payload.get("sensorAssignments", payload.get("sensor_assignments", []))
    protocol_ids = payload.get("selectedProtocolIds", payload.get("protocols", []))
    if not isinstance(sensor_rows, list):
        raise MigrationError("legacy draft sensorAssignments must be a list")
    if not isinstance(protocol_ids, list) or any(
        not isinstance(item, str) for item in protocol_ids
    ):
        raise MigrationError("legacy draft selectedProtocolIds must be a list of strings")

    translations: list[dict[str, Any]] = []
    blocked: list[dict[str, str]] = []

    def translate(source: str, legacy_id: str, field: str) -> str | None:
        item = by_id.get((source, legacy_id))
        if item is None:
            blocked.append(
                {
                    "field": field,
                    "legacy_id": legacy_id,
                    "reason": "unknown legacy id; no reviewed migration decision",
                }
            )
            return None
        translations.append(
            {
                "field": field,
                "legacy_id": legacy_id,
                "disposition": item.disposition,
                "canonical_id": item.canonical_id,
                "reason": item.reason,
            }
        )
        if item.disposition != "mapped" or item.canonical_id is None:
            blocked.append({"field": field, "legacy_id": legacy_id, "reason": item.reason})
            return None
        return item.canonical_id

    canonical_board = (
        translate("hw_catalog.boards", board_id, "selectedBoardId")
        if board_id is not None
        else None
    )
    if board_id is None:
        blocked.append(
            {
                "field": "selectedBoardId",
                "legacy_id": "<missing>",
                "reason": "legacy draft has no board identity; no board default is permitted",
            }
        )
    canonical_sensors: list[dict[str, Any]] = []
    for index, row in enumerate(sensor_rows):
        if not isinstance(row, dict):
            raise MigrationError(f"legacy draft sensorAssignments[{index}] must be an object")
        sensor_id = _required_id(row, "sensor_id", f"sensorAssignments[{index}]")
        canonical_id = translate(
            "hw_catalog.sensors", sensor_id, f"sensorAssignments[{index}].sensor_id"
        )
        canonical_sensors.append(
            {
                "canonical_component_id": canonical_id,
                "legacy_assignment": row,
            }
        )
    canonical_protocols = [
        translate("hw_catalog.protocols", protocol_id, f"selectedProtocolIds[{index}]")
        for index, protocol_id in enumerate(protocol_ids)
    ]

    original = path.read_bytes()
    return {
        "schema_version": _SCHEMA_VERSION,
        "artifact_kind": "jihad.hardware_stage6_legacy_draft_migration_envelope",
        "authority": "none",
        "status": "blocked" if blocked or canonical_board is None else "requires_manual_completion",
        "source_sha256": _sha256_bytes(original),
        "translations": translations,
        "blocked_identities": blocked,
        "canonical_projection": {
            "board_component_id": canonical_board,
            "sensor_assignments": canonical_sensors,
            "application_protocol_ids": canonical_protocols,
        },
        "preserved_legacy_context": {
            key: payload[key]
            for key in ("missionClass", "mission_class", "targetDal", "target_dal", "notes")
            if key in payload
        },
        "required_manual_fields": list(_REQUIRED_MANUAL_FIELDS),
    }


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _validate_archive_target(repo_root: Path, archive_dir: Path) -> None:
    target = archive_dir.resolve(strict=False)
    for relative in _RUNTIME_CATALOG_TREES:
        protected = (repo_root / relative).resolve()
        if _is_within(target, protected) or _is_within(protected, target):
            raise MigrationError(
                f"archive target {target} overlaps protected runtime catalog tree {protected}"
            )
    if archive_dir.exists():
        raise MigrationError(f"archive target already exists; refusing overwrite: {archive_dir}")


def _iter_source_files(repo_root: Path) -> tuple[tuple[str, Path], ...]:
    files: list[tuple[str, Path]] = []
    for relative_root in _RUNTIME_CATALOG_TREES:
        root = repo_root / relative_root
        if not root.is_dir():
            raise MigrationError(f"migration source tree is missing: {root}")
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise MigrationError(f"migration source tree contains a symlink: {path}")
            if path.is_file():
                files.append((path.relative_to(repo_root).as_posix(), path))
    return tuple(files)


def create_archive(
    repo_root: Path,
    archive_dir: Path,
    legacy_drafts: Sequence[Path] = (),
) -> dict[str, Any]:
    """Create a new byte-exact archive atomically, leaving all inputs untouched."""

    repo_root = repo_root.resolve()
    archive_dir = archive_dir.resolve(strict=False)
    _validate_archive_target(repo_root, archive_dir)
    report = build_report(repo_root)
    decisions = inventory_decisions(repo_root)
    source_files = _iter_source_files(repo_root)
    before_hashes = {relative: _sha256_bytes(path.read_bytes()) for relative, path in source_files}

    draft_payloads: list[tuple[Path, bytes, dict[str, Any]]] = []
    for draft in legacy_drafts:
        draft_path = draft.resolve()
        if not draft_path.is_file():
            raise MigrationError(f"legacy draft does not exist: {draft_path}")
        raw = draft_path.read_bytes()
        envelope = project_legacy_draft(draft_path, decisions)
        draft_payloads.append((draft_path, raw, envelope))

    archive_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{archive_dir.name}.tmp-", dir=archive_dir.parent))
    manifest_rows: list[dict[str, Any]] = []
    try:
        backup_root = temporary / "backup"
        for relative, source in source_files:
            target = backup_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            manifest_rows.append(
                {
                    "archive_path": target.relative_to(temporary).as_posix(),
                    "source": relative,
                    "sha256": _sha256_bytes(target.read_bytes()),
                    "size_bytes": target.stat().st_size,
                }
            )

        draft_reports: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for draft_path, raw, envelope in draft_payloads:
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", draft_path.name) or "draft.json"
            archive_name = f"{_sha256_bytes(raw)[:12]}-{safe_name}"
            if archive_name in used_names:
                raise MigrationError(f"duplicate legacy draft content/name: {draft_path}")
            used_names.add(archive_name)
            backup_path = backup_root / "legacy-drafts" / archive_name
            envelope_path = temporary / "draft-migrations" / f"{archive_name}.migration.json"
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            envelope_path.parent.mkdir(parents=True, exist_ok=True)
            backup_path.write_bytes(raw)
            envelope_path.write_bytes(_canonical_json(envelope, pretty=True))
            manifest_rows.append(
                {
                    "archive_path": backup_path.relative_to(temporary).as_posix(),
                    "source": f"legacy-draft:{safe_name}",
                    "sha256": _sha256_bytes(raw),
                    "size_bytes": len(raw),
                }
            )
            draft_reports.append(
                {
                    "source_name": safe_name,
                    "source_sha256": _sha256_bytes(raw),
                    "backup_path": backup_path.relative_to(temporary).as_posix(),
                    "migration_path": envelope_path.relative_to(temporary).as_posix(),
                    "status": envelope["status"],
                }
            )

        report_with_drafts = {**report, "legacy_drafts": draft_reports}
        (temporary / "migration-report.json").write_bytes(
            _canonical_json(report_with_drafts, pretty=True)
        )
        backup_manifest = {
            "schema_version": _SCHEMA_VERSION,
            "artifact_kind": "jihad.hardware_stage6_legacy_backup_manifest",
            "files": sorted(manifest_rows, key=lambda item: item["archive_path"]),
        }
        (temporary / "backup-manifest.json").write_bytes(
            _canonical_json(backup_manifest, pretty=True)
        )

        after_hashes = {
            relative: _sha256_bytes(path.read_bytes()) for relative, path in source_files
        }
        if after_hashes != before_hashes:
            raise MigrationError("protected catalog source changed while creating archive")
        os.rename(temporary, archive_dir)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)

    return {
        "archive_dir": str(archive_dir),
        "report_sha256": _sha256_bytes((archive_dir / "migration-report.json").read_bytes()),
        "backup_manifest_sha256": _sha256_bytes(
            (archive_dir / "backup-manifest.json").read_bytes()
        ),
        "backed_up_files": len(manifest_rows),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=_REPO_ROOT,
        help="Repository root containing data/hw_catalog and data/components.",
    )
    parser.add_argument(
        "--archive-dir",
        type=Path,
        help="Create a new byte-exact backup/report directory; omitted means dry-run.",
    )
    parser.add_argument(
        "--legacy-draft",
        action="append",
        type=Path,
        default=[],
        help="Unsigned exported legacy Pinia draft to back up and project (repeatable).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    repo_root = args.repo_root.resolve()
    if args.archive_dir is None:
        if args.legacy_draft:
            raise MigrationError("--legacy-draft requires --archive-dir for byte-exact backup")
        print(report_bytes(repo_root).decode("utf-8"), end="")
        return 0

    result = create_archive(repo_root, args.archive_dir, args.legacy_draft)
    print(_canonical_json(result, pretty=True).decode("utf-8"), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
