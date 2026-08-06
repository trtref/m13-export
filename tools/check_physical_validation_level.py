#!/usr/bin/env python3
"""Rule #95 physical-validation provenance gate.

``--check`` blocks registry/evidence/wiring defects. ``--release`` additionally
enforces the >50% ``catalog_only`` release alarm. ``--report`` is diagnostic.
"""
from __future__ import annotations

import argparse
import ast
from datetime import date
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import sys
from types import ModuleType
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _load_contract() -> ModuleType:
    module_path = ROOT / "py_glue/m13_py/server/physical_validation.py"
    spec = importlib.util.spec_from_file_location(
        "m13_rule95_physical_validation", module_path
    )
    if spec is None or spec.loader is None:  # pragma: no cover - importlib guard
        raise RuntimeError(f"cannot load Rule #95 contract: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pv = _load_contract()


ENDPOINT_CONTRACTS = (
    ("py_glue/m13_py/server/vehicles.py", "sign_vehicle", "advisory"),
    # Stage 2 is a design-only SimulationScenario authority.  It cannot grant
    # flight authority, so Rule #95 must not reintroduce the retired mission
    # lock as a blocking release gate.  Blocking physical-evidence enforcement
    # belongs on the future release/hardware authority when that path lands.
)
GOZ_DISPOSITION_REGISTRY = "docs/system/GOZ_ASSET_DISPOSITION.yaml"
SOURCE_SNAPSHOT_HEADING = "## Immutable source snapshot"
SOURCE_EVIDENCE_BOUNDARY_HEADING = "## Evidence boundary"
SUPPORTED_LEVEL_RE = re.compile(
    r"^- m13 validation level supported by this evidence: `([^`]+)`\.\s*$",
    re.MULTILINE,
)
DONOR_ROOT_RE = re.compile(
    r"^- Donor root \(repository-relative\): `([^`]+)`\s*$",
    re.MULTILINE,
)
DONOR_HEAD_RE = re.compile(
    r"^- Donor HEAD: `([0-9a-f]{40})`\s*$",
    re.MULTILINE,
)
SOURCE_ROW_RE = re.compile(
    r"\|\s*`([^`]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|[^\n]*\|"
)


class UniqueKeyLoader(yaml.SafeLoader):
    """Safe loader that rejects YAML's otherwise-silent duplicate keys."""


def _construct_mapping(loader: UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def _function_enforcer_failure_mode(path: Path, function_name: str) -> str | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                fn = child.func
                calls_enforcer = (
                    isinstance(fn, ast.Attribute) and fn.attr == "enforce_artifacts"
                ) or (isinstance(fn, ast.Name) and fn.id == "enforce_artifacts")
                if not calls_enforcer:
                    continue
                for keyword in child.keywords:
                    if keyword.arg != "failure_mode":
                        continue
                    if isinstance(keyword.value, ast.Constant) and isinstance(
                        keyword.value.value, str
                    ):
                        return keyword.value.value
                    return "dynamic"
                return "block"
    return None


def _function_calls_enforcer(path: Path, function_name: str) -> bool:
    return _function_enforcer_failure_mode(path, function_name) is not None


def _resolve_inside_repo(
    repo_root: Path,
    relative_path: str,
    *,
    label: str,
    issues: list[str],
) -> Path | None:
    candidate = (repo_root / relative_path).resolve()
    try:
        candidate.relative_to(repo_root.resolve())
    except ValueError:
        issues.append(f"{label} escapes repository: {relative_path}")
        return None
    return candidate


def _is_canonical_relative_posix(value: str) -> bool:
    """Return whether *value* is an unambiguous repository-relative path."""

    if not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return (
        not path.is_absolute()
        and path.as_posix() == value
        and all(part not in {"", ".", ".."} for part in path.parts)
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_goz_source_hashes(
    repo_root: Path,
    *,
    issues: list[str],
) -> dict[str, str] | None:
    registry_path = repo_root / GOZ_DISPOSITION_REGISTRY
    try:
        raw = yaml.load(
            registry_path.read_text(encoding="utf-8"),
            Loader=UniqueKeyLoader,
        )
    except FileNotFoundError:
        issues.append(f"GOZ source-lock registry missing: {GOZ_DISPOSITION_REGISTRY}")
        return None
    except yaml.YAMLError as exc:
        issues.append(f"GOZ source-lock registry YAML invalid: {exc}")
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
        issues.append("GOZ source-lock registry entries must be a list")
        return None

    hashes: dict[str, str] = {}
    for index, row in enumerate(raw["entries"]):
        if not isinstance(row, dict):
            issues.append(f"GOZ source-lock registry entries[{index}] must be a mapping")
            continue
        source_path = row.get("source_path")
        sha256 = row.get("sha256")
        if not isinstance(source_path, str) or not isinstance(sha256, str):
            issues.append(
                f"GOZ source-lock registry entries[{index}] lacks source_path/sha256"
            )
            continue
        if source_path in hashes:
            issues.append(f"GOZ source-lock registry duplicates source_path: {source_path}")
            continue
        hashes[source_path] = sha256
    return hashes


def _audit_source_snapshot(
    report: Path,
    *,
    artifact_id: str,
    registry_level: str,
    repo_root: Path,
    goz_hashes: dict[str, str] | None,
) -> list[str]:
    """Validate a Markdown evidence source lock against the durable GOZ index."""

    issues: list[str] = []
    try:
        text = report.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{artifact_id}: cannot read evidence report: {exc}"]
    if SOURCE_SNAPSHOT_HEADING not in text:
        return issues
    if text.count(SOURCE_SNAPSHOT_HEADING) != 1:
        issues.append(
            f"{artifact_id}: evidence report must contain one immutable source snapshot"
        )
        return issues

    supported_levels = SUPPORTED_LEVEL_RE.findall(text)
    if len(supported_levels) != 1:
        issues.append(
            f"{artifact_id}: source-locked evidence must declare exactly one supported level"
        )
    elif supported_levels[0] != registry_level:
        issues.append(
            f"{artifact_id}: evidence supports {supported_levels[0]}, "
            f"but registry says {registry_level}"
        )

    section = text.split(SOURCE_SNAPSHOT_HEADING, 1)[1]
    next_section = re.search(r"^##\s+", section, re.MULTILINE)
    if next_section is not None:
        section = section[: next_section.start()]

    roots = DONOR_ROOT_RE.findall(section)
    if len(roots) != 1 or not _is_canonical_relative_posix(roots[0]):
        issues.append(
            f"{artifact_id}: source snapshot donor root must be one canonical "
            "repository-relative POSIX path"
        )
        return issues
    root_text = roots[0]
    root_path = PurePosixPath(root_text)
    if root_path.parts[0] != "goz":
        issues.append(f"{artifact_id}: source snapshot donor root must be under goz/")
        return issues

    if len(DONOR_HEAD_RE.findall(section)) != 1:
        issues.append(f"{artifact_id}: source snapshot must declare one 40-hex donor HEAD")

    section_lines = section.splitlines()
    header_indexes = [
        index
        for index, line in enumerate(section_lines)
        if line.strip() == "| Source | SHA-256 | Role |"
    ]
    rows: list[tuple[str, str]] = []
    if len(header_indexes) != 1:
        issues.append(f"{artifact_id}: immutable source snapshot must have one source table")
        return issues
    header_index = header_indexes[0]
    if (
        header_index + 1 >= len(section_lines)
        or section_lines[header_index + 1].strip() != "| --- | --- | --- |"
    ):
        issues.append(f"{artifact_id}: immutable source table separator is malformed")
        return issues
    for line in section_lines[header_index + 2 :]:
        if not line.strip():
            break
        if not line.lstrip().startswith("|"):
            break
        match = SOURCE_ROW_RE.fullmatch(line.strip())
        if match is None:
            issues.append(f"{artifact_id}: immutable source table row is malformed: {line}")
            continue
        rows.append((match.group(1), match.group(2)))
    if not rows:
        issues.append(f"{artifact_id}: immutable source snapshot has no source rows")
        return issues

    donor_root = _resolve_inside_repo(
        repo_root,
        root_text,
        label=f"{artifact_id}.source_snapshot.donor_root",
        issues=issues,
    )
    local_snapshot_available = donor_root is not None and donor_root.is_dir()
    seen_sources: set[str] = set()
    for source_text, claimed_hash in rows:
        if not _is_canonical_relative_posix(source_text):
            issues.append(
                f"{artifact_id}: source snapshot path is not canonical and relative: "
                f"{source_text}"
            )
            continue
        if source_text in seen_sources:
            issues.append(f"{artifact_id}: duplicate source snapshot path: {source_text}")
            continue
        seen_sources.add(source_text)

        locked_path = (root_path / PurePosixPath(source_text)).as_posix()
        if goz_hashes is not None:
            locked_hash = goz_hashes.get(locked_path)
            if locked_hash is None:
                issues.append(
                    f"{artifact_id}: source is not recorded in GOZ source lock: {locked_path}"
                )
            elif locked_hash != claimed_hash:
                issues.append(
                    f"{artifact_id}: source hash disagrees with GOZ source lock: "
                    f"{locked_path}"
                )

        if not local_snapshot_available or donor_root is None:
            continue
        local_source = (donor_root / source_text).resolve()
        try:
            local_source.relative_to(donor_root.resolve())
        except ValueError:
            issues.append(
                f"{artifact_id}: source snapshot path escapes donor root: {source_text}"
            )
            continue
        if not local_source.is_file():
            issues.append(
                f"{artifact_id}: source snapshot file missing locally: {locked_path}"
            )
            continue
        if _sha256(local_source) != claimed_hash:
            issues.append(
                f"{artifact_id}: local source bytes do not match claimed hash: "
                f"{locked_path}"
            )
    return issues


def _audit_source_evidence(
    entry: pv.ValidationEntry,
    *,
    repo_root: Path,
) -> list[str]:
    """Validate non-promotional evidence that explains catalog data origins."""

    evidence = entry.source_evidence
    if evidence is None:
        return []
    issues: list[str] = []
    report = _resolve_inside_repo(
        repo_root,
        evidence.report_path,
        label=f"{entry.artifact_id}.source_evidence.report_path",
        issues=issues,
    )
    if report is not None and not report.is_file():
        issues.append(
            f"{entry.artifact_id}: source-evidence report missing: "
            f"{evidence.report_path}"
        )
    elif report is not None:
        try:
            report_text = report.read_text(encoding="utf-8")
        except OSError as exc:
            issues.append(
                f"{entry.artifact_id}: cannot read source-evidence report: {exc}"
            )
        else:
            if SOURCE_EVIDENCE_BOUNDARY_HEADING not in report_text:
                issues.append(
                    f"{entry.artifact_id}: source-evidence report must contain "
                    f"{SOURCE_EVIDENCE_BOUNDARY_HEADING!r}"
                )
    try:
        recorded_at = date.fromisoformat(evidence.recorded_at)
    except ValueError:
        issues.append(
            f"{entry.artifact_id}: source_evidence.recorded_at is not ISO date"
        )
    else:
        if recorded_at > date.today():
            issues.append(
                f"{entry.artifact_id}: source_evidence.recorded_at is in the future"
            )

    source_paths = {source.path for source in evidence.source_files}
    if entry.artifact_path not in source_paths:
        issues.append(
            f"{entry.artifact_id}: source_evidence must hash its artifact_path "
            f"{entry.artifact_path}"
        )
    for index, source in enumerate(evidence.source_files):
        label = f"{entry.artifact_id}.source_evidence.source_files[{index}].path"
        if not _is_canonical_relative_posix(source.path):
            issues.append(f"{label} is not a canonical repository-relative POSIX path")
            continue
        source_path = _resolve_inside_repo(
            repo_root,
            source.path,
            label=label,
            issues=issues,
        )
        if source_path is None:
            continue
        if not source_path.is_file():
            issues.append(
                f"{entry.artifact_id}: source-evidence file missing: {source.path}"
            )
            continue
        actual_hash = _sha256(source_path)
        if actual_hash != source.sha256:
            issues.append(
                f"{entry.artifact_id}: source-evidence hash mismatch for "
                f"{source.path}: expected {source.sha256}, got {actual_hash}"
            )
    return issues


def audit_registry(
    registry_path: Path,
    *,
    repo_root: Path,
    check_runtime_wiring: bool = True,
) -> tuple[list[str], pv.PhysicalValidationRegistry | None]:
    issues: list[str] = []
    goz_hashes: dict[str, str] | None = None
    goz_hashes_loaded = False
    try:
        raw = yaml.load(registry_path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except FileNotFoundError:
        return [f"registry missing: {registry_path}"], None
    except yaml.YAMLError as exc:
        return [f"registry YAML invalid: {exc}"], None
    if not isinstance(raw, dict):
        return ["registry root must be a mapping"], None

    try:
        registry = pv.load_registry(registry_path, repo_root=repo_root)
    except pv.PhysicalValidationRegistryError as exc:
        return [str(exc)], None

    for entry in registry.entries.values():
        artifact = _resolve_inside_repo(
            repo_root,
            entry.artifact_path,
            label=f"{entry.artifact_id}.artifact_path",
            issues=issues,
        )
        if artifact is not None and not artifact.exists():
            issues.append(f"{entry.artifact_id}: artifact_path missing: {entry.artifact_path}")
        issues.extend(_audit_source_evidence(entry, repo_root=repo_root))
        if entry.kind == "atmosphere_profile":
            continue
        if entry.level == "catalog_only" and entry.evidence is not None:
            issues.append(f"{entry.artifact_id}: catalog_only must not claim validation_evidence")
        if entry.level != "catalog_only":
            if entry.evidence is None:
                issues.append(f"{entry.artifact_id}: {entry.level} requires validation_evidence")
            else:
                report = _resolve_inside_repo(
                    repo_root,
                    entry.evidence.report_path,
                    label=f"{entry.artifact_id}.validation_evidence.report_path",
                    issues=issues,
                )
                if report is not None and not report.is_file():
                    issues.append(
                        f"{entry.artifact_id}: evidence report missing: {entry.evidence.report_path}"
                    )
                elif report is not None:
                    try:
                        report_text = report.read_text(encoding="utf-8")
                    except OSError as exc:
                        issues.append(
                            f"{entry.artifact_id}: cannot read evidence report: {exc}"
                        )
                    else:
                        if SOURCE_SNAPSHOT_HEADING in report_text:
                            if not goz_hashes_loaded:
                                goz_hashes = _load_goz_source_hashes(
                                    repo_root,
                                    issues=issues,
                                )
                                goz_hashes_loaded = True
                            issues.extend(
                                _audit_source_snapshot(
                                    report,
                                    artifact_id=entry.artifact_id,
                                    registry_level=entry.level,
                                    repo_root=repo_root,
                                    goz_hashes=goz_hashes,
                                )
                            )
                if entry.evidence.environment in (None, "", {}, []):
                    issues.append(f"{entry.artifact_id}: evidence.environment is empty")
                try:
                    performed_at = date.fromisoformat(entry.evidence.performed_at)
                except ValueError:
                    issues.append(f"{entry.artifact_id}: evidence.performed_at is not ISO date")
                else:
                    if performed_at > date.today():
                        issues.append(f"{entry.artifact_id}: evidence.performed_at is in the future")
            if not entry.history:
                issues.append(f"{entry.artifact_id}: promoted level requires validation_history")
        if entry.aero_source == "synthetic" and entry.level != "catalog_only":
            issues.append(
                f"{entry.artifact_id}: synthetic aero cannot be promoted above catalog_only"
            )
        previous_rank = 0
        expected_from = "catalog_only"
        for index, row in enumerate(entry.history):
            from_level = row.get("from")
            to_level = row.get("to")
            if from_level != expected_from or to_level not in pv.LEVEL_RANK:
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}] is not contiguous"
                )
                break
            rank = pv.LEVEL_RANK[str(to_level)]
            if rank <= previous_rank or rank <= pv.LEVEL_RANK[str(from_level)]:
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}] regresses or repeats"
                )
                break
            evidence = row.get("evidence")
            history_report = (
                _resolve_inside_repo(
                    repo_root,
                    evidence,
                    label=(
                        f"{entry.artifact_id}.validation_history[{index}].evidence"
                    ),
                    issues=issues,
                )
                if isinstance(evidence, str)
                else None
            )
            if not isinstance(evidence, str) or (
                history_report is not None and not history_report.is_file()
            ):
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}] evidence is missing"
                )
                break
            promoted_at_raw = row.get("promoted_at")
            try:
                promoted_at = date.fromisoformat(str(promoted_at_raw))
            except ValueError:
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}].promoted_at "
                    "is not an ISO date"
                )
                break
            if promoted_at > date.today():
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}].promoted_at "
                    "is in the future"
                )
                break
            if not isinstance(row.get("reason"), str) or not row["reason"].strip():
                issues.append(
                    f"{entry.artifact_id}: validation_history[{index}].reason is empty"
                )
                break
            previous_rank = rank
            expected_from = str(to_level)
        if entry.history and expected_from != entry.level:
            issues.append(
                f"{entry.artifact_id}: history ends at {expected_from}, registry says {entry.level}"
            )
        if (
            entry.history
            and entry.evidence is not None
            and entry.history[-1].get("evidence") != entry.evidence.report_path
        ):
            issues.append(
                f"{entry.artifact_id}: current evidence does not match latest history"
            )

    registered_vehicle_paths = {
        entry.artifact_path
        for entry in registry.entries.values()
        if entry.kind == "vehicle"
    }
    discovered_vehicle_paths = {
        str(path.relative_to(repo_root))
        for path in (repo_root / "web/public/data/rocket_models").glob(
            "*/rocket_properties.yaml"
        )
    }
    for path in sorted(discovered_vehicle_paths - registered_vehicle_paths):
        issues.append(f"unregistered vehicle artifact: {path}")
    for path in sorted(registered_vehicle_paths - discovered_vehicle_paths):
        issues.append(f"stale vehicle registry artifact: {path}")

    registered_board_paths = {
        entry.artifact_path
        for entry in registry.entries.values()
        if entry.kind == "board"
    }
    discovered_board_paths = {
        str(path.relative_to(repo_root))
        for path in (repo_root / "embedded/boards").glob("*/board.yaml")
    }
    for path in sorted(discovered_board_paths - registered_board_paths):
        issues.append(f"unregistered board artifact: {path}")
    for path in sorted(registered_board_paths - discovered_board_paths):
        issues.append(f"stale board registry artifact: {path}")

    if check_runtime_wiring:
        for rel_path, function_name, expected_mode in ENDPOINT_CONTRACTS:
            path = repo_root / rel_path
            actual_mode = _function_enforcer_failure_mode(path, function_name)
            if actual_mode is None:
                issues.append(
                    f"{rel_path}::{function_name} does not call enforce_artifacts"
                )
            elif actual_mode != expected_mode:
                issues.append(
                    f"{rel_path}::{function_name} physical-validation mode is "
                    f"{actual_mode!r}; expected {expected_mode!r}"
                )
    return issues, registry


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--release", action="store_true")
    mode.add_argument("--report", action="store_true")
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--registry", type=Path, default=pv.REGISTRY_PATH)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--skip-runtime-wiring", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    issues, registry = audit_registry(
        args.registry.resolve(),
        repo_root=args.repo_root.resolve(),
        check_runtime_wiring=not args.skip_runtime_wiring,
    )
    release_pct = 0.0
    below_release_tag = 0
    source_evidence_artifacts: list[str] = []
    if registry is not None:
        source_evidence_artifacts = sorted(
            entry.artifact_id
            for entry in registry.entries.values()
            if entry.source_evidence is not None
        )
        assessments = pv.assess_artifacts(
            list(registry.entries), action="release", registry=registry
        )
        release_pct = pv.release_catalog_only_percentage(assessments)
        below_release_tag = sum(
            item.current_level in pv.LEVEL_RANK
            and pv.LEVEL_RANK[item.current_level]
            < pv.LEVEL_RANK[registry.required_release_tag_level]
            for item in assessments
        )
        if args.release:
            if release_pct > registry.max_catalog_only_pct:
                issues.append(
                    f"release blocked: catalog_only={release_pct:.1f}% exceeds "
                    f"{registry.max_catalog_only_pct:.1f}%"
                )
            if below_release_tag:
                issues.append(
                    f"release blocked: {below_release_tag} artifact(s) are below "
                    f"{registry.required_release_tag_level}"
                )

    payload = {
        "issues": issues,
        "issue_count": len(issues),
        "entry_count": len(registry.entries) if registry is not None else 0,
        "catalog_only_pct": round(release_pct, 3),
        "below_release_tag": below_release_tag,
        "source_evidence_count": len(source_evidence_artifacts),
        "source_evidence_artifacts": source_evidence_artifacts,
    }
    if args.json_output:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(
            "Rule #95 physical-validation gate: "
            f"entries={payload['entry_count']} issues={len(issues)} "
            f"catalog_only={release_pct:.1f}% "
            f"source_evidence={len(source_evidence_artifacts)}"
        )
        for issue in issues:
            print(f"FAIL: {issue}", file=sys.stderr)
        if not issues:
            print("PASS: registry, evidence, coverage, and authority wiring are valid")
    if args.report:
        return 0
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
