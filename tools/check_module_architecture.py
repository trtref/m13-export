#!/usr/bin/env python3
"""Rule #22 ratchet for Python server module size and import cycles."""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = ROOT / "docs/system/MODULE_ARCHITECTURE_BASELINE.yaml"


def _load_yaml_text(text: str) -> dict[str, Any]:
    payload = yaml.safe_load(text)
    if not isinstance(payload, dict):
        raise ValueError("baseline root must be a mapping")
    return payload


def _module_graph(server: Path) -> tuple[dict[str, set[str]], list[str]]:
    paths = {p.stem: p for p in server.glob("*.py") if p.name != "__init__.py"}
    graph = {name: set() for name in paths}
    findings: list[str] = []
    for name, path in sorted(paths.items()):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            findings.append(f"{path.name}: cannot parse imports: {exc}")
            continue
        for node in ast.walk(tree):
            candidates: list[str] = []
            if isinstance(node, ast.ImportFrom):
                if node.level and node.module is None:
                    candidates.extend(alias.name.split(".")[0] for alias in node.names)
                elif node.level and node.module:
                    candidates.append(node.module.split(".")[0])
                elif node.module and node.module.startswith("m13_py.server."):
                    candidates.append(node.module.split(".")[2])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("m13_py.server."):
                        candidates.append(alias.name.split(".")[2])
            graph[name].update(item for item in candidates if item in paths)
    return graph, findings


def _strong_components(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(vertex: str) -> None:
        nonlocal index
        indices[vertex] = index
        lowlinks[vertex] = index
        index += 1
        stack.append(vertex)
        on_stack.add(vertex)
        for neighbor in sorted(graph[vertex]):
            if neighbor not in indices:
                visit(neighbor)
                lowlinks[vertex] = min(lowlinks[vertex], lowlinks[neighbor])
            elif neighbor in on_stack:
                lowlinks[vertex] = min(lowlinks[vertex], indices[neighbor])
        if lowlinks[vertex] == indices[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            if len(component) > 1 or vertex in graph[vertex]:
                components.append(sorted(component))

    for vertex in sorted(graph):
        if vertex not in indices:
            visit(vertex)
    return sorted(components)


def _baseline_ratchet_findings(current: dict[str, Any], base: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    current_limit = current.get("new_module_max_bytes")
    base_limit = base.get("new_module_max_bytes")
    if isinstance(current_limit, int) and isinstance(base_limit, int) and current_limit > base_limit:
        findings.append(
            f"new_module_max_bytes increased: base={base_limit} current={current_limit}"
        )
    current_legacy = current.get("legacy_oversized_modules") or {}
    base_legacy = base.get("legacy_oversized_modules") or {}
    if isinstance(current_legacy, dict) and isinstance(base_legacy, dict):
        for path, cap in current_legacy.items():
            if path not in base_legacy:
                findings.append(f"new legacy oversized exemption is forbidden: {path}")
            elif isinstance(cap, int) and isinstance(base_legacy[path], int) and cap > base_legacy[path]:
                findings.append(
                    f"legacy cap increased for {path}: base={base_legacy[path]} current={cap}"
                )
    current_cycle = current.get("import_cycle_ratchet") or {}
    base_cycle = base.get("import_cycle_ratchet") or {}
    if isinstance(current_cycle, dict) and isinstance(base_cycle, dict):
        if current_cycle.get("max_cyclic_modules", 0) > base_cycle.get("max_cyclic_modules", 0):
            findings.append("max_cyclic_modules cannot increase")
        current_nodes = {
            item
            for component in current_cycle.get("acknowledged_components", [])
            if isinstance(component, list)
            for item in component
        }
        base_nodes = {
            item
            for component in base_cycle.get("acknowledged_components", [])
            if isinstance(component, list)
            for item in component
        }
        added = sorted(current_nodes - base_nodes)
        if added:
            findings.append("cyclic-module baseline expanded: " + ", ".join(added))
    return findings


def audit(
    root: Path,
    baseline_path: Path,
    *,
    base_baseline_text: str | None = None,
) -> list[str]:
    findings: list[str] = []
    try:
        baseline = _load_yaml_text(baseline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [f"baseline unreadable: {type(exc).__name__}: {exc}"]
    if baseline.get("schema_version") != 1:
        findings.append("schema_version must equal 1")
    scope = baseline.get("scope")
    limit = baseline.get("new_module_max_bytes")
    legacy = baseline.get("legacy_oversized_modules")
    if not isinstance(scope, str) or not (root / scope).is_dir():
        return findings + [f"scope directory missing: {scope}"]
    if not isinstance(limit, int) or limit <= 0:
        return findings + ["new_module_max_bytes must be positive"]
    if not isinstance(legacy, dict):
        return findings + ["legacy_oversized_modules must be a mapping"]

    server = root / scope
    live_paths = {p.name: p for p in server.glob("*.py")}
    for filename, path in sorted(live_paths.items()):
        size = path.stat().st_size
        if filename in legacy:
            cap = legacy[filename]
            if not isinstance(cap, int) or cap <= 0:
                findings.append(f"{filename}: legacy cap must be positive")
            elif size > cap:
                findings.append(f"{filename}: grew beyond ratchet cap ({size} > {cap})")
            elif size < cap:
                findings.append(f"{filename}: lower stale ratchet cap from {cap} to {size}")
        elif size > limit:
            findings.append(f"{filename}: unapproved oversized module ({size} > {limit})")
    for filename in sorted(set(legacy) - set(live_paths)):
        findings.append(f"{filename}: stale legacy entry for missing module")

    graph, graph_findings = _module_graph(server)
    findings.extend(graph_findings)
    components = _strong_components(graph)
    cycle_cfg = baseline.get("import_cycle_ratchet")
    if not isinstance(cycle_cfg, dict):
        findings.append("import_cycle_ratchet must be a mapping")
    else:
        acknowledged = cycle_cfg.get("acknowledged_components")
        max_nodes = cycle_cfg.get("max_cyclic_modules")
        if not isinstance(acknowledged, list) or not isinstance(max_nodes, int):
            findings.append("import cycle baseline is malformed")
        else:
            allowed = [set(component) for component in acknowledged if isinstance(component, list)]
            cyclic_nodes = sum(len(component) for component in components)
            if cyclic_nodes > max_nodes:
                findings.append(f"cyclic module count grew ({cyclic_nodes} > {max_nodes})")
            for component in components:
                if not any(set(component).issubset(base_component) for base_component in allowed):
                    findings.append("new or expanded import cycle: " + ", ".join(component))

    if base_baseline_text is not None:
        try:
            base = _load_yaml_text(base_baseline_text)
        except (ValueError, yaml.YAMLError) as exc:
            findings.append(f"base baseline unreadable: {type(exc).__name__}: {exc}")
        else:
            findings.extend(_baseline_ratchet_findings(baseline, base))
    return sorted(findings)


def _git_baseline(root: Path, ref: str, baseline: Path) -> str | None:
    relative = baseline.resolve().relative_to(root.resolve()).as_posix()
    commit = subprocess.run(
        ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if commit.returncode != 0:
        raise RuntimeError(commit.stderr.strip() or f"invalid base ref: {ref}")
    result = subprocess.run(
        ["git", "show", f"{ref}:{relative}"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        # The founding change has no baseline in its ancestor.  Subsequent
        # changes compare monotonically against the committed file.
        return None
    return result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="blocking mode")
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--base-ref", default="")
    args = parser.parse_args(argv)
    base_text = None
    if args.base_ref:
        try:
            base_text = _git_baseline(args.repo_root, args.base_ref, args.baseline)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"module architecture base-ref failure: {exc}", file=sys.stderr)
            return 2
    findings = audit(args.repo_root.resolve(), args.baseline.resolve(), base_baseline_text=base_text)
    if findings:
        print(f"Module architecture ratchet: {len(findings)} issue(s)", file=sys.stderr)
        for finding in findings:
            print(f"  - {finding}", file=sys.stderr)
        return 1
    print("Module architecture ratchet: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
