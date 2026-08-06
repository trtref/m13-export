#!/usr/bin/env python3
"""Promote one Rule #95 artifact atomically with durable evidence history."""
from __future__ import annotations

import argparse
from datetime import date
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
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


class PromotionError(RuntimeError):
    pass


def _replace_entry(registry_path: Path, artifact_id: str, updated: dict[str, Any]) -> str:
    text = registry_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    entry_pattern = re.compile(r"^(?P<indent>\s*)-\s+id:\s*")
    starts = [index for index, line in enumerate(lines) if entry_pattern.match(line)]
    target_start: int | None = None
    target_end: int | None = None
    target_indent = ""
    for position, start in enumerate(starts):
        block_end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        block_doc = yaml.safe_load("entries:\n" + "".join(lines[start:block_end]))
        if block_doc["entries"][0].get("id") == artifact_id:
            target_start = start
            target_end = block_end
            match = entry_pattern.match(lines[start])
            target_indent = match.group("indent") if match is not None else ""
            break
    if target_start is None or target_end is None:
        raise PromotionError(f"artifact {artifact_id!r} not found in registry text")
    dumped = yaml.safe_dump(
        [updated], sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    replacement = "".join(
        f"{target_indent}{line}\n" for line in dumped.rstrip().splitlines()
    )
    return "".join(lines[:target_start]) + replacement + "".join(lines[target_end:])


def promote(
    *,
    registry_path: Path,
    repo_root: Path,
    artifact_id: str,
    new_level: str,
    report_path: str,
    performed_at: str,
    performed_by: str,
    environment: Any,
    reason: str,
    dry_run: bool,
) -> dict[str, Any]:
    registry = pv.load_registry(registry_path, repo_root=repo_root)
    entry = registry.entries.get(artifact_id)
    if entry is None:
        raise PromotionError(f"unknown artifact id {artifact_id!r}")
    if entry.kind == "atmosphere_profile":
        raise PromotionError("atmosphere profiles use their domain-specific validation axis")
    if new_level not in pv.LEVEL_RANK:
        raise PromotionError(f"unknown validation level {new_level!r}")
    if entry.aero_source == "synthetic":
        raise PromotionError(
            "synthetic aero cannot be promoted as physical-validation evidence"
        )
    if pv.LEVEL_RANK[new_level] <= pv.LEVEL_RANK[entry.level]:
        raise PromotionError(
            f"promotion must increase level; current={entry.level} requested={new_level}"
        )
    try:
        date.fromisoformat(performed_at)
    except ValueError as exc:
        raise PromotionError("performed_at must be an ISO date") from exc
    evidence_file = (repo_root / report_path).resolve()
    try:
        evidence_file.relative_to(repo_root.resolve())
    except ValueError as exc:
        raise PromotionError("report_path must stay inside the repository") from exc
    if not evidence_file.is_file():
        raise PromotionError(f"evidence report does not exist: {report_path}")
    if environment in (None, "", {}, []):
        raise PromotionError("environment evidence must be non-empty")
    if not performed_by.strip():
        raise PromotionError("performed_by must be non-empty")
    if not reason.strip():
        raise PromotionError("reason must be non-empty")

    raw = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    entries = raw.get("entries", [])
    target = next((item for item in entries if item.get("id") == artifact_id), None)
    if target is None:
        raise PromotionError(f"unknown artifact id {artifact_id!r}")
    target["physical_validation_level"] = new_level
    target["validation_evidence"] = {
        "report_path": report_path,
        "performed_at": performed_at,
        "performed_by": performed_by,
        "environment": environment,
    }
    history = list(target.get("validation_history") or [])
    history.append(
        {
            "from": entry.level,
            "to": new_level,
            "promoted_at": date.today().isoformat(),
            "evidence": report_path,
            "reason": reason,
        }
    )
    target["validation_history"] = history
    updated_text = _replace_entry(registry_path, artifact_id, target)
    if not dry_run:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{registry_path.name}.", dir=registry_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(updated_text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, registry_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise
    return {
        "artifact_id": artifact_id,
        "from": entry.level,
        "to": new_level,
        "evidence": report_path,
        "dry_run": dry_run,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_id")
    parser.add_argument("new_level", choices=pv.LEVELS[1:])
    parser.add_argument("--report-path", required=True)
    parser.add_argument("--performed-at", required=True)
    parser.add_argument("--performed-by", required=True)
    parser.add_argument("--environment", required=True, help="JSON object or non-empty string")
    parser.add_argument("--reason", required=True)
    parser.add_argument("--registry", type=Path, default=pv.REGISTRY_PATH)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        environment: Any = json.loads(args.environment)
    except json.JSONDecodeError:
        environment = args.environment
    try:
        result = promote(
            registry_path=args.registry.resolve(),
            repo_root=args.repo_root.resolve(),
            artifact_id=args.artifact_id,
            new_level=args.new_level,
            report_path=args.report_path,
            performed_at=args.performed_at,
            performed_by=args.performed_by,
            environment=environment,
            reason=args.reason,
            dry_run=args.dry_run,
        )
    except (PromotionError, pv.PhysicalValidationRegistryError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
