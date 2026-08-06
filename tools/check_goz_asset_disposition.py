#!/usr/bin/env python3
"""GOZ Phase-0 asset-disposition inventory and source-lock gate.

The checked-in YAML is a deterministic, per-file projection of the local
``goz`` donor tree.  ``--check`` requires the donor tree and verifies coverage,
SHA-256, classification and taxonomy.  ``--registry-only`` is intended for CI
checkouts where the 2.3 GiB donor snapshot is deliberately not versioned; it
still validates the registry schema and its self-hash.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import yaml


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE_ROOT = ROOT / "goz"
DEFAULT_REGISTRY = ROOT / "docs" / "system" / "GOZ_ASSET_DISPOSITION.yaml"
SCHEMA_VERSION = 1
CLASSIFIER_VERSION = 1

DISPOSITIONS = ("port", "audit", "evidence", "archive", "reject")
STATUSES = ("planned", "imported", "verified", "retired")


@dataclass(frozen=True)
class ExclusionRule:
    id: str
    description: str


EXCLUSION_RULES = (
    ExclusionRule("git_metadata", "Any path component named .git."),
    ExclusionRule("node_dependencies", "Any path component named node_modules."),
    ExclusionRule("python_cache", "Any __pycache__ directory or *.pyc file."),
    ExclusionRule("agent_worktree", "The donor .claude/worktrees duplicate trees."),
    ExclusionRule("electron_dist", "The donor app/dist Electron bundle."),
    ExclusionRule("electron_out", "The donor app/out packaged Electron binaries."),
    ExclusionRule("cube_build", "The donor firmware/target/build generated output."),
    ExclusionRule("runtime_server_log", "RealFlightDB server stdout/stderr logs."),
)


POLICIES: dict[str, dict[str, Any]] = {
    "mpilot_board_imported": {
        "disposition": "port",
        "status": "imported",
        "beneficiaries": ["embedded-bsp", "hardware-configurator", "verification"],
        "runtime_consumers": [
            "embedded/boards/mpilot-h753/board.yaml",
            "embedded/boards/mpilot-h753/pin_map.hpp",
        ],
        "destination_paths": ["embedded/boards/mpilot-h753"],
        "acceptance_gates": [
            "python3 tools/check_board_manifest_schema.py --check",
            "python3 tools/check_board_payload_inventory.py --check",
        ],
        "classification_reason": "Source pin/clock facts were ported into the independent mPilot BSP.",
    },
    "ac160_imported": {
        "disposition": "port",
        "status": "imported",
        "beneficiaries": ["embedded-actuation", "gnc-runtime", "stage6-operator"],
        "runtime_consumers": [
            "embedded/drivers/actuator/ac160_uart/ac160_uart_driver.cpp",
            "embedded/firmware/flight_bindings.cpp",
        ],
        "destination_paths": [
            "embedded/drivers/actuator/ac160_uart",
            "web/src/components/hardware/Ac160IntegrationPanel.vue",
        ],
        "acceptance_gates": [
            "embedded/drivers/actuator/ac160_uart/tests/test_ac160_uart_driver.cpp",
            "embedded/boards/mpilot-h753/tests/test_mpilot_ac160_flight_wire.cpp",
        ],
        "classification_reason": "AC160 protocol/driver facts have a tested m13 consumer; donor HIL claims remain separate.",
    },
    "navdata160_gps_imported": {
        "disposition": "port",
        "status": "imported",
        "beneficiaries": ["embedded-navigation", "embedded-bsp", "verification"],
        "runtime_consumers": [
            "embedded/drivers/gps/navdata160/navdata160_driver.cpp",
            "embedded/boards/mpilot-h753/sensor_buses_init.cpp",
        ],
        "destination_paths": [
            "embedded/drivers/gps/navdata160",
            "embedded/boards/mpilot-h753",
        ],
        "acceptance_gates": [
            "embedded/drivers/gps/navdata160/tests/test_navdata160_driver.cpp",
            "embedded/boards/mpilot-h753/tests/test_mpilot_sensor_buses_wire.cpp",
            "embedded/boards/mpilot-h753/tests/test_mpilot_navdata160_flight_wire.cpp",
            "python3 tools/check_board_protocols_truth.py --check",
        ],
        "classification_reason": (
            "The donor UART5 NavData160 framing, field offsets, CRC and nominal "
            "rate were independently decoded into a bounded m13 IGPS driver; "
            "receiver identity and physical HIL remain explicitly open."
        ),
    },
    "board_platform_port": {
        "disposition": "port",
        "status": "planned",
        "beneficiaries": ["embedded-bsp", "hardware-vv"],
        "runtime_consumers": ["embedded/boards/mpilot-h753"],
        "destination_paths": ["embedded/boards/mpilot-h753", "embedded/platform/stm32"],
        "acceptance_gates": ["board-register-capture", "cold-warm-boot", "pin-conflict-gate"],
        "classification_reason": "Board-specific bring-up facts are candidates for the mPilot BSP, not a parallel firmware tree.",
    },
    "driver_audit": {
        "disposition": "audit",
        "status": "planned",
        "beneficiaries": ["embedded-drivers", "sensor-vv"],
        "runtime_consumers": ["embedded/drivers", "embedded/boards/mpilot-h753"],
        "destination_paths": ["embedded/drivers", "embedded/boards/mpilot-h753"],
        "acceptance_gates": ["register-trace-parity", "timeout-corrupt-frame-tests", "hardware-replay"],
        "classification_reason": "m13 retains its HAL contract; donor driver behavior is differential evidence.",
    },
    "firmware_logic_audit": {
        "disposition": "audit",
        "status": "planned",
        "beneficiaries": ["embedded-runtime", "gnc-vv"],
        "runtime_consumers": ["embedded/runtime", "core_cpp"],
        "destination_paths": ["embedded/runtime", "core_cpp/tests"],
        "acceptance_gates": ["behavioral-diff-test", "no-parallel-gnc", "source-provenance-review"],
        "classification_reason": "Legacy runtime/GNC code is an audit oracle only; m13 remains the implementation authority.",
    },
    "ghp_port": {
        "disposition": "port",
        "status": "planned",
        "beneficiaries": ["hil", "backend", "telemetry-ui"],
        "runtime_consumers": ["shared/protocol", "py_glue/m13_py/server", "web/src"],
        "destination_paths": ["shared/protocol", "py_glue/m13_py/server"],
        "acceptance_gates": ["cpp-python-ts-codec-parity", "captured-frame-goldens", "oracle-isolation"],
        "classification_reason": "GHP semantics are useful only behind a generated cross-language HIL contract.",
    },
    "safety_protocol_port": {
        "disposition": "port",
        "status": "planned",
        "beneficiaries": ["embedded-safety", "preflight", "independent-review"],
        "runtime_consumers": ["embedded/drivers/pyro", "embedded/runtime"],
        "destination_paths": ["embedded/drivers/pyro"],
        "acceptance_gates": ["authority-chain-review", "load-hil", "fail-safe-timeout"],
        "classification_reason": "Ignition/fuze facts require an isolated m13 authority path and independent safety review.",
    },
    "bench_tool_port": {
        "disposition": "port",
        "status": "planned",
        "beneficiaries": ["bench-engineer", "calibration", "hil"],
        "runtime_consumers": ["embedded/bench", "tools"],
        "destination_paths": ["embedded/bench", "tools"],
        "acceptance_gates": ["fixture-replay", "typed-output-schema", "signed-campaign-bundle"],
        "classification_reason": "Useful bench procedure is migrated behind bounded typed tooling, not run from goz at runtime.",
    },
    "hardware_evidence": {
        "disposition": "evidence",
        "status": "planned",
        "beneficiaries": ["embedded-bsp", "manufacturing-qa", "reviewer"],
        "runtime_consumers": ["docs/validation", "data/components"],
        "destination_paths": ["docs/validation/mpilot-h753"],
        "acceptance_gates": ["immutable-hash", "unit-serial-binding", "evidence-level-review"],
        "classification_reason": "Schematics, captures and measurements are evidence candidates, never runtime source code.",
    },
    "calibration_evidence": {
        "disposition": "evidence",
        "status": "planned",
        "beneficiaries": ["calibration", "navigation", "hardware-vv"],
        "runtime_consumers": ["docs/validation", "py_glue/m13_py/server"],
        "destination_paths": ["docs/validation/mpilot-h753", "data/calibration"],
        "acceptance_gates": ["unit-identity", "setup-provenance", "signed-calibration-receipt"],
        "classification_reason": "Calibration and bench outputs need identity/setup provenance before promotion.",
    },
    "realflight_evidence": {
        "disposition": "evidence",
        "status": "planned",
        "beneficiaries": ["gnc-vv", "data-engineer", "postflight-operator"],
        "runtime_consumers": ["tools", "py_glue/m13_py/server", "web/src"],
        "destination_paths": ["data/validation/realflight", "docs/validation/realflight"],
        "acceptance_gates": ["raw-byte-sha256", "versioned-decoder", "62-anchor-regression", "source-labels"],
        "classification_reason": "Recorded flight data supports replay/model validation but cannot certify the current controller.",
    },
    "realflight_tool_audit": {
        "disposition": "audit",
        "status": "planned",
        "beneficiaries": ["data-engineer", "postflight-operator"],
        "runtime_consumers": ["tools", "py_glue/m13_py/server"],
        "destination_paths": ["tools", "py_glue/m13_py/server"],
        "acceptance_gates": ["decoder-differential-test", "privacy-test", "deterministic-rebuild"],
        "classification_reason": "Importer/decoder behavior is audited and re-expressed in m13 rather than hosted as a second app.",
    },
    "legacy_gcs_audit": {
        "disposition": "audit",
        "status": "planned",
        "beneficiaries": ["backend", "operator-workflow", "gnc-vv"],
        "runtime_consumers": ["py_glue/m13_py/server", "web/src"],
        "destination_paths": ["py_glue/m13_py/server", "web/src"],
        "acceptance_gates": ["workflow-differential-test", "no-js-gnc-runtime", "typed-wire-contract"],
        "classification_reason": "Legacy GCS behavior supplies requirements and scenarios, not a second application.",
    },
    "third_party_audit": {
        "disposition": "audit",
        "status": "planned",
        "beneficiaries": ["embedded-drivers", "license-review"],
        "runtime_consumers": ["embedded/platform/stm32", "embedded/drivers"],
        "destination_paths": ["embedded/platform/stm32", "embedded/drivers"],
        "acceptance_gates": ["license-preservation", "no-verbatim-copy-without-attribution", "differential-test"],
        "classification_reason": "Third-party code is retained as attributed audit reference; it is not silently copied.",
    },
    "vendor_bundle_reject": {
        "disposition": "reject",
        "status": "verified",
        "beneficiaries": ["supply-chain-review"],
        "runtime_consumers": [],
        "destination_paths": [],
        "acceptance_gates": ["absent-from-build-graph", "no-new-runtime-dependency"],
        "classification_reason": "Bundled/minified vendor artifact is excluded from m13 runtime and dependency authority.",
    },
    "release_artifact_evidence": {
        "disposition": "evidence",
        "status": "planned",
        "beneficiaries": ["firmware-forensics", "field-maintenance"],
        "runtime_consumers": ["artifact-vault"],
        "destination_paths": ["docs/validation/mpilot-h753"],
        "acceptance_gates": ["artifact-sha256", "build-identity-binding", "spare-unit-only"],
        "classification_reason": "Legacy binaries are forensic evidence only and are never flashed without identity proof.",
    },
    "duplicate_archive": {
        "disposition": "archive",
        "status": "verified",
        "beneficiaries": ["project-history"],
        "runtime_consumers": [],
        "destination_paths": [],
        "acceptance_gates": ["absent-from-build-graph", "duplicate-hash-recorded"],
        "classification_reason": "Backup/revert/staged copy is historical context and cannot become runtime authority.",
    },
    "governance_archive": {
        "disposition": "archive",
        "status": "verified",
        "beneficiaries": ["project-history"],
        "runtime_consumers": [],
        "destination_paths": [],
        "acceptance_gates": ["m13-rules-remain-authoritative", "absent-from-build-graph"],
        "classification_reason": "Governance from the donor project is historical only; m13 rules remain authoritative.",
    },
    "documentation_archive": {
        "disposition": "archive",
        "status": "verified",
        "beneficiaries": ["engineering-review"],
        "runtime_consumers": [],
        "destination_paths": [],
        "acceptance_gates": ["claim-requires-source-or-test", "absent-from-build-graph"],
        "classification_reason": "Narrative/handoff material is indexed as context and does not become engineering truth by itself.",
    },
    "packaging_archive": {
        "disposition": "archive",
        "status": "verified",
        "beneficiaries": ["operator-workflow"],
        "runtime_consumers": [],
        "destination_paths": [],
        "acceptance_gates": ["no-second-server", "no-second-electron-product", "absent-from-build-graph"],
        "classification_reason": "Legacy packaging/UI deployment is a workflow reference, not an m13 product surface.",
    },
}


class InventoryError(RuntimeError):
    """Raised when the source tree cannot be inventoried safely."""


def _posix(path: Path) -> str:
    return path.as_posix()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _excluded_rule(relative: PurePosixPath) -> str | None:
    parts = relative.parts
    if ".git" in parts:
        return "git_metadata"
    if "node_modules" in parts:
        return "node_dependencies"
    if "__pycache__" in parts or relative.suffix == ".pyc":
        return "python_cache"
    if len(parts) >= 3 and parts[1:3] == (".claude", "worktrees"):
        return "agent_worktree"
    if len(parts) >= 3 and parts[1:3] == ("app", "dist"):
        return "electron_dist"
    if len(parts) >= 3 and parts[1:3] == ("app", "out"):
        return "electron_out"
    if len(parts) >= 4 and parts[1:4] == ("firmware", "target", "build"):
        return "cube_build"
    if parts[0] == "RealFlightDB" and relative.name in {
        "server.out.log",
        "server.err.log",
    }:
        return "runtime_server_log"
    return None


def _inner_parts(relative: PurePosixPath) -> tuple[str, ...]:
    if relative.parts[0] == "RealFlightDB":
        return relative.parts
    return relative.parts[1:]


def _is_ac160_source(inner: tuple[str, ...], name_lower: str) -> bool:
    joined = "/".join(inner).lower()
    return (
        "drv_servo" in joined
        or joined.endswith("docs/hardware/servo_protocol.md")
        or name_lower in {"servo_cur_read.py", "servo_bw_read.py"}
    )


def _policy_for(relative: PurePosixPath) -> str:
    parts = relative.parts
    inner = _inner_parts(relative)
    joined = "/".join(inner)
    joined_lower = joined.lower()
    name_lower = relative.name.lower()

    if parts[0] == "RealFlightDB":
        if len(parts) >= 2 and parts[1] in {"raw_logs", "exports", "data"}:
            return "realflight_evidence"
        if len(parts) >= 2 and parts[1] in {"tools", "firmware_ref"}:
            return "realflight_tool_audit"
        if len(parts) >= 2 and parts[1] in {"webapp", "docs"}:
            return "documentation_archive"
        return "packaging_archive"

    if len(inner) >= 2 and inner[:2] == (".claude", "worktrees"):
        raise InventoryError(f"excluded worktree reached classifier: {relative}")
    if inner and inner[0] == ".claude":
        return "governance_archive"
    if any(
        marker in joined_lower
        for marker in ("/_archive_", "/_backup_", "/_revert_", "/staged/")
    ):
        return "duplicate_archive"
    if name_lower.endswith((".rar", ".zip")):
        return "duplicate_archive"
    if inner and inner[0] == "app":
        return "packaging_archive"
    if len(inner) >= 2 and inner[:2] == ("GCS", "vendor"):
        return "vendor_bundle_reject"
    if "staged/vendor/" in joined_lower:
        return "vendor_bundle_reject"
    if inner and inner[0] == "PX4_DRIVERS":
        return "third_party_audit"
    if len(inner) >= 3 and inner[:3] == ("firmware", "target", "Drivers"):
        return "third_party_audit"
    if len(inner) >= 3 and inner[:3] == ("firmware", "target", "Middlewares"):
        return "third_party_audit"
    if len(inner) >= 4 and inner[:4] == ("firmware", "target", "net", "lwip"):
        return "third_party_audit"
    if joined == "firmware/board/board_mpilot_h753.h":
        return "mpilot_board_imported"
    if _is_ac160_source(inner, name_lower):
        return "ac160_imported"
    if joined == "firmware/hal/drv_gps.cpp":
        return "navdata160_gps_imported"
    if len(inner) >= 2 and inner[:2] == ("firmware", "board"):
        return "board_platform_port"
    if len(inner) >= 2 and inner[:2] == ("firmware", "proto") and "ghp" in name_lower:
        return "ghp_port"
    if len(inner) >= 2 and inner[:2] == ("firmware", "releases"):
        return "release_artifact_evidence"
    if len(inner) >= 2 and inner[:2] == ("firmware", "hal"):
        if any(token in joined_lower for token in ("ign", "fuze", "pyro")):
            return "safety_protocol_port"
        return "driver_audit"
    if inner and inner[0] == "firmware":
        if any(token in joined_lower for token in ("ignition", "fuze", "pyro")):
            return "safety_protocol_port"
        if "/gnc/" in f"/{joined_lower}/" or "/app/" in f"/{joined_lower}/":
            return "firmware_logic_audit"
        return "board_platform_port"
    if inner and inner[0] == "scripts":
        return "bench_tool_port"
    if inner and inner[0] in {"scratchpad_out", "REAL_LOG_STUDY"}:
        return "calibration_evidence"
    if len(inner) >= 2 and inner[:2] in {("DOCS", "HARDWARE"), ("DOCS", "CAL")}:
        return "hardware_evidence"
    if inner and inner[0] == "GCS":
        if len(inner) >= 2 and inner[1] in {"core", "tools", "vehicles", "station"}:
            return "legacy_gcs_audit"
        return "documentation_archive"
    if inner and inner[0] == "DOCS":
        return "documentation_archive"
    if name_lower in {"ground_truth.md", "findings.md", "interfaces.md"}:
        return "documentation_archive"
    if name_lower.startswith(("handoff_", "claude", "governance_")):
        return "governance_archive"
    return "documentation_archive"


def _ownership_for(relative: PurePosixPath, policy_id: str) -> tuple[str, str]:
    inner = _inner_parts(relative)
    joined = "/".join(inner)
    if inner and inner[0] == "PX4_DRIVERS":
        if "nuttx_" in joined.lower():
            return (
                "NuttX-derived source headers in donor snapshot",
                "Apache-2.0; source headers + PX4_DRIVERS/README.md",
            )
        return (
            "PX4 Development Team source headers in donor snapshot",
            "BSD-3-Clause; PX4_DRIVERS/LICENSE_PX4",
        )
    if len(inner) >= 3 and inner[:3] == ("firmware", "target", "Drivers"):
        return (
            "STMicroelectronics/CMSIS vendor tree in donor snapshot",
            "Vendor license files under firmware/target/Drivers",
        )
    if len(inner) >= 3 and inner[:3] == ("firmware", "target", "Middlewares"):
        return (
            "FreeRTOS/vendor middleware source in donor snapshot",
            "License files under firmware/target/Middlewares",
        )
    if len(inner) >= 4 and inner[:4] == ("firmware", "target", "net", "lwip"):
        return (
            "lwIP third-party source in donor snapshot",
            "BSD-style license; firmware/target/net/lwip/COPYING",
        )
    if policy_id == "vendor_bundle_reject":
        return (
            "Bundled third-party artifact with no m13 authority",
            "Not imported; rejected pending independent dependency/license review",
        )
    return (
        "goz internal-project snapshot; path-level first-party classification",
        "Internal project asset; external headers are classified by dedicated rules",
    )


def _iter_files(source_root: Path) -> Iterable[tuple[Path, PurePosixPath, str | None]]:
    if not source_root.is_dir():
        raise InventoryError(f"source root is missing or not a directory: {source_root}")
    for directory, dirnames, filenames in os.walk(source_root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        directory_path = Path(directory)
        for filename in filenames:
            path = directory_path / filename
            relative_path = path.relative_to(source_root)
            relative = PurePosixPath(relative_path.as_posix())
            if path.is_symlink():
                raise InventoryError(f"symbolic links are forbidden in donor inventory: {relative}")
            if not path.is_file():
                raise InventoryError(f"non-regular donor entry is unsupported: {relative}")
            yield path, relative, _excluded_rule(relative)


def _entry_for(path: Path, relative: PurePosixPath) -> dict[str, Any]:
    policy_id = _policy_for(relative)
    policy = POLICIES[policy_id]
    owner, license_basis = _ownership_for(relative, policy_id)
    return {
        "source_path": f"goz/{relative.as_posix()}",
        "sha256": _sha256(path),
        "size_bytes": path.stat().st_size,
        "owner_provenance": owner,
        "license_or_internal_ownership": license_basis,
        "disposition": policy["disposition"],
        "beneficiaries": list(policy["beneficiaries"]),
        "runtime_consumers": list(policy["runtime_consumers"]),
        "destination_paths": list(policy["destination_paths"]),
        "acceptance_gates": list(policy["acceptance_gates"]),
        "status": policy["status"],
        "policy_id": policy_id,
        "classification_reason": policy["classification_reason"],
    }


def _inventory_digest(entries: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        entries,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_registry(source_root: Path = DEFAULT_SOURCE_ROOT) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    excluded_counts: Counter[str] = Counter()
    total_files = 0
    for path, relative, exclusion_id in _iter_files(source_root):
        total_files += 1
        if exclusion_id is not None:
            excluded_counts[exclusion_id] += 1
            continue
        entries.append(_entry_for(path, relative))
    entries.sort(key=lambda item: item["source_path"])
    dispositions = Counter(item["disposition"] for item in entries)
    statuses = Counter(item["status"] for item in entries)
    return {
        "schema_version": SCHEMA_VERSION,
        "classifier_version": CLASSIFIER_VERSION,
        "source_root": "goz",
        "source_snapshot_date": "2026-07-28",
        "taxonomy": {
            "disposition": list(DISPOSITIONS),
            "status": list(STATUSES),
        },
        "exclusion_rules": [
            {"id": rule.id, "description": rule.description}
            for rule in EXCLUSION_RULES
        ],
        "summary": {
            "total_files_at_snapshot": total_files,
            "classified_files": len(entries),
            "excluded_files_at_snapshot": sum(excluded_counts.values()),
            "excluded_by_rule_at_snapshot": {
                key: excluded_counts.get(key, 0)
                for key in sorted(rule.id for rule in EXCLUSION_RULES)
            },
            "by_disposition": {
                key: dispositions.get(key, 0) for key in DISPOSITIONS
            },
            "by_status": {key: statuses.get(key, 0) for key in STATUSES},
            "inventory_sha256": _inventory_digest(entries),
        },
        "entries": entries,
    }


def render_registry(registry: dict[str, Any]) -> str:
    header = (
        "# Generated by tools/check_goz_asset_disposition.py --write.\n"
        "# Edit classifier policies, not individual rows; then regenerate.\n"
        "# Phase-0 source lock: every non-excluded goz file has one SHA-256-bound verdict.\n"
    )
    return header + yaml.safe_dump(
        registry,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )


def write_registry(
    registry: dict[str, Any],
    registry_path: Path = DEFAULT_REGISTRY,
) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(render_registry(registry), encoding="utf-8")


def _load_registry(registry_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    if not registry_path.is_file():
        return None, [f"registry is missing: {registry_path}"]
    try:
        payload = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return None, [f"registry cannot be parsed ({type(exc).__name__}): {exc}"]
    if not isinstance(payload, dict):
        return None, ["registry root must be a YAML mapping"]
    return payload, []


def validate_registry_structure(registry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if registry.get("schema_version") != SCHEMA_VERSION:
        issues.append(
            f"schema_version must be {SCHEMA_VERSION}; got {registry.get('schema_version')!r}"
        )
    if registry.get("classifier_version") != CLASSIFIER_VERSION:
        issues.append(
            f"classifier_version must be {CLASSIFIER_VERSION}; "
            f"got {registry.get('classifier_version')!r}"
        )
    taxonomy = registry.get("taxonomy")
    expected_taxonomy = {
        "disposition": list(DISPOSITIONS),
        "status": list(STATUSES),
    }
    if taxonomy != expected_taxonomy:
        issues.append("taxonomy block is missing or differs from the closed enums")
    rules = registry.get("exclusion_rules")
    expected_rules = [
        {"id": rule.id, "description": rule.description}
        for rule in EXCLUSION_RULES
    ]
    if rules != expected_rules:
        issues.append("exclusion_rules do not match the explicit classifier rules")
    entries = registry.get("entries")
    if not isinstance(entries, list):
        issues.append("entries must be a list")
        return issues

    required = {
        "source_path",
        "sha256",
        "size_bytes",
        "owner_provenance",
        "license_or_internal_ownership",
        "disposition",
        "beneficiaries",
        "runtime_consumers",
        "destination_paths",
        "acceptance_gates",
        "status",
        "policy_id",
        "classification_reason",
    }
    seen: set[str] = set()
    previous = ""
    for index, entry in enumerate(entries):
        context = f"entries[{index}]"
        if not isinstance(entry, dict):
            issues.append(f"{context} must be a mapping")
            continue
        missing = sorted(required - set(entry))
        if missing:
            issues.append(f"{context} missing fields: {', '.join(missing)}")
            continue
        source_path = entry["source_path"]
        if not isinstance(source_path, str) or not source_path.startswith("goz/"):
            issues.append(f"{context}.source_path must be a repo-relative goz path")
            continue
        if source_path in seen:
            issues.append(f"duplicate source_path: {source_path}")
        seen.add(source_path)
        if source_path <= previous:
            issues.append("entries must be strictly sorted by source_path")
        previous = source_path
        if not re.fullmatch(r"[0-9a-f]{64}", str(entry["sha256"])):
            issues.append(f"{source_path}: sha256 must be 64 lowercase hex characters")
        if (
            isinstance(entry["size_bytes"], bool)
            or not isinstance(entry["size_bytes"], int)
            or entry["size_bytes"] < 0
        ):
            issues.append(f"{source_path}: size_bytes must be a non-negative integer")
        if entry["disposition"] not in DISPOSITIONS:
            issues.append(f"{source_path}: invalid disposition {entry['disposition']!r}")
        if entry["status"] not in STATUSES:
            issues.append(f"{source_path}: invalid status {entry['status']!r}")
        if entry["policy_id"] not in POLICIES:
            issues.append(f"{source_path}: unknown policy_id {entry['policy_id']!r}")
        else:
            policy = POLICIES[entry["policy_id"]]
            for field in (
                "disposition",
                "status",
                "beneficiaries",
                "runtime_consumers",
                "destination_paths",
                "acceptance_gates",
                "classification_reason",
            ):
                if entry[field] != policy[field]:
                    issues.append(
                        f"{source_path}: {field} diverges from policy {entry['policy_id']}"
                    )
        for text_field in (
            "owner_provenance",
            "license_or_internal_ownership",
            "classification_reason",
        ):
            if not isinstance(entry[text_field], str) or not entry[text_field].strip():
                issues.append(f"{source_path}: {text_field} must be non-empty")
        for list_field in (
            "beneficiaries",
            "runtime_consumers",
            "destination_paths",
            "acceptance_gates",
        ):
            values = entry[list_field]
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                issues.append(f"{source_path}: {list_field} must be a list of non-empty strings")
        if not entry["beneficiaries"]:
            issues.append(f"{source_path}: beneficiaries cannot be empty")
        if not entry["acceptance_gates"]:
            issues.append(f"{source_path}: acceptance_gates cannot be empty")
        if entry["disposition"] in {"port", "audit", "evidence"}:
            if not entry["runtime_consumers"]:
                issues.append(f"{source_path}: active disposition requires runtime_consumers")
            if not entry["destination_paths"]:
                issues.append(f"{source_path}: active disposition requires destination_paths")

    summary = registry.get("summary")
    if not isinstance(summary, dict):
        issues.append("summary must be a mapping")
        return issues
    digest = summary.get("inventory_sha256")
    expected_digest = _inventory_digest(
        [entry for entry in entries if isinstance(entry, dict)]
    )
    if digest != expected_digest:
        issues.append("summary.inventory_sha256 does not match canonical entries")
    by_disposition = Counter(
        entry.get("disposition") for entry in entries if isinstance(entry, dict)
    )
    expected_by_disposition = {
        key: by_disposition.get(key, 0) for key in DISPOSITIONS
    }
    if summary.get("by_disposition") != expected_by_disposition:
        issues.append("summary.by_disposition does not match entries")
    by_status = Counter(entry.get("status") for entry in entries if isinstance(entry, dict))
    expected_by_status = {key: by_status.get(key, 0) for key in STATUSES}
    if summary.get("by_status") != expected_by_status:
        issues.append("summary.by_status does not match entries")
    if summary.get("classified_files") != len(entries):
        issues.append("summary.classified_files does not match entries")
    return issues


def compare_source_to_registry(
    source_root: Path,
    registry: dict[str, Any],
) -> list[str]:
    issues: list[str] = []
    try:
        expected = build_registry(source_root)
    except InventoryError as exc:
        return [str(exc)]
    actual_entries = registry.get("entries")
    if not isinstance(actual_entries, list):
        return ["entries must be a list before source comparison"]
    actual_by_path = {
        entry.get("source_path"): entry
        for entry in actual_entries
        if isinstance(entry, dict) and isinstance(entry.get("source_path"), str)
    }
    expected_by_path = {entry["source_path"]: entry for entry in expected["entries"]}
    for path in sorted(expected_by_path.keys() - actual_by_path.keys()):
        issues.append(f"unclassified donor file: {path}")
    for path in sorted(actual_by_path.keys() - expected_by_path.keys()):
        issues.append(f"registry entry has no current donor file: {path}")
    for path in sorted(expected_by_path.keys() & actual_by_path.keys()):
        actual = actual_by_path[path]
        wanted = expected_by_path[path]
        if actual.get("sha256") != wanted["sha256"]:
            issues.append(
                f"source hash drift: {path} expected {actual.get('sha256')} "
                f"actual {wanted['sha256']}"
            )
            continue
        for key, value in wanted.items():
            if actual.get(key) != value:
                issues.append(f"classification drift: {path} field {key}")
                break
    return issues


def run_checks(
    source_root: Path = DEFAULT_SOURCE_ROOT,
    registry_path: Path = DEFAULT_REGISTRY,
    *,
    registry_only: bool = False,
) -> dict[str, Any]:
    registry, issues = _load_registry(registry_path)
    if registry is None:
        return {
            "issues": issues,
            "registry": str(registry_path),
            "classified_files": 0,
            "by_disposition": {},
            "inventory_sha256": None,
            "mode": "registry-only" if registry_only else "full-source",
        }
    issues.extend(validate_registry_structure(registry))
    if not registry_only:
        issues.extend(compare_source_to_registry(source_root, registry))
    summary = registry.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    return {
        "issues": issues,
        "registry": str(registry_path),
        "classified_files": summary.get("classified_files", 0),
        "excluded_files_at_snapshot": summary.get("excluded_files_at_snapshot", 0),
        "by_disposition": summary.get("by_disposition", {}),
        "inventory_sha256": summary.get("inventory_sha256"),
        "mode": "registry-only" if registry_only else "full-source",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify registry against the donor source (default)")
    mode.add_argument("--registry-only", action="store_true", help="validate the tracked registry without donor bytes")
    mode.add_argument("--write", action="store_true", help="regenerate the per-file registry from donor bytes")
    mode.add_argument("--json", action="store_true", help="full-source check with JSON output")
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    args = parser.parse_args(argv)

    if args.write:
        try:
            registry = build_registry(args.source_root)
            write_registry(registry, args.registry)
        except (InventoryError, OSError) as exc:
            print(
                f"[check_goz_asset_disposition] FAIL: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        summary = registry["summary"]
        print(
            f"[check_goz_asset_disposition] wrote {args.registry}: "
            f"{summary['classified_files']} classified, "
            f"{summary['excluded_files_at_snapshot']} explicitly excluded"
        )
        return 0

    result = run_checks(
        args.source_root,
        args.registry,
        registry_only=args.registry_only,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result["issues"] else 0

    print("GOZ Phase-0 Asset Disposition")
    print(f"  mode:       {result['mode']}")
    print(f"  registry:   {result['registry']}")
    print(f"  classified: {result['classified_files']}")
    print(f"  excluded:   {result.get('excluded_files_at_snapshot', 0)}")
    print(f"  disposition:{json.dumps(result['by_disposition'], sort_keys=True)}")
    print(f"  digest:     {result['inventory_sha256']}")
    if result["issues"]:
        print(f"  FAIL: {len(result['issues'])} issue(s)")
        for issue in result["issues"][:50]:
            print(f"    - {issue}")
        if len(result["issues"]) > 50:
            print(f"    - ... {len(result['issues']) - 50} more")
        return 1
    print("  OK: every non-excluded donor file has one deterministic verdict.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
