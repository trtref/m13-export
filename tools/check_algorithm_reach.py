#!/usr/bin/env python3
"""
tools/check_algorithm_reach.py — Rule #10 Consumer-Reach Enforcement

Scans every .cpp under core_cpp/src/ and verifies at least one consumer
(WASM / pybind / FastAPI endpoint / CLI tool) references it.

Modes:
  --check    Exit 1 if any NEW unregistered orphan found (CI gate)
  --report   Emit JSON manifest of every source + its consumers
  --orphans  Print only orphan paths

@req SR-RULE10-001
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Implicit flight-essential classification (AGENTS.md Rule #10)
#
# Files in these directories ship in every flight binary by definition.
# They need no explicit external consumer.
# ---------------------------------------------------------------------------

IMPLICIT_FLIGHT_ESSENTIAL_DIRS = frozenset([
    'nav', 'fdir', 'calibration', 'safety', 'bridge', 'rt',
])

IMPLICIT_FLIGHT_ESSENTIAL_IDS = frozenset([
    'math/quaternion',
    'gnc/types', 'gnc/control', 'gnc/lqr_error',
    'gnc/navigation', 'gnc/allocation', 'gnc/registry',
    'gnc/algorithm_registrations', 'gnc/guidance',
    'control/gain_table',
    'dynamics/atmosphere',
])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def stem_to_camel(stem: str) -> str:
    """Convert snake_case stem to CamelCase.

    >>> stem_to_camel('lqr_controller')
    'LqrController'
    >>> stem_to_camel('ekf15')
    'Ekf15'
    >>> stem_to_camel('my_widget')
    'MyWidget'
    """
    return ''.join(part.capitalize() for part in stem.split('_'))


def is_implicit_flight_essential(module_id: str) -> bool:
    """Check if module is implicitly reached (flight-essential infrastructure)."""
    top_dir = module_id.split('/')[0]
    if top_dir in IMPLICIT_FLIGHT_ESSENTIAL_DIRS:
        return True
    return module_id in IMPLICIT_FLIGHT_ESSENTIAL_IDS


def extract_category(cpp_path: Path) -> str:
    """Extract ``// CATEGORY: <tag>`` from file header, or ``'unknown'``."""
    valid = {'flight_essential', 'flight_optional', 'design_only'}
    try:
        with open(cpp_path, errors='replace') as f:
            for i, line in enumerate(f):
                if i > 30:
                    break
                m = re.search(r'//\s*CATEGORY:\s*(\S+)', line)
                if m:
                    cat = m.group(1).lower()
                    return cat if cat in valid else 'unknown'
    except OSError:
        pass
    return 'unknown'


# ---------------------------------------------------------------------------
# Consumer-layer I/O
# ---------------------------------------------------------------------------

def _read_glob(directory: Path, pattern: str) -> str:
    """Concatenate all matching files into one string for text search."""
    if not directory.is_dir():
        return ''
    parts: list[str] = []
    for f in sorted(directory.rglob(pattern)):
        try:
            parts.append(f.read_text(errors='replace'))
        except OSError:
            pass
    return '\n'.join(parts)


def read_consumer_layers(repo_root: Path) -> dict[str, str]:
    """Read and concatenate content of each consumer layer."""
    src = repo_root / 'core_cpp' / 'src'
    return {
        'wasm': _read_glob(src / 'wasm', '*.cpp'),
        'pybind': _read_glob(repo_root / 'py_glue' / 'bindings', '*.cpp'),
        'endpoint': _read_glob(repo_root / 'py_glue' / 'm13_py' / 'server', '*.py'),
        'cli_tool': _read_glob(repo_root / 'tools', '*.py'),
    }


def check_consumer(stem: str, camel: str, content: str) -> bool:
    """Return True if *stem* or *camel* appears anywhere in *content*.

    This is a per-layer NAME reach: it greps the .cpp's own name. So the
    ``endpoint`` layer is True only when the .cpp NAME is referenced DIRECTLY in a
    ``py_glue/m13_py/server/*.py`` file — NOT a test of HTTP reachability.
    Indirect adapters may therefore read ``endpoint: False``. The overall Rule
    #10 reach is ``wired`` whenever ANY layer is True; see the consumers legend
    at the top of docs/system/ALGORITHM_REACH.yaml.
    """
    return (stem in content) or (camel in content)


# ---------------------------------------------------------------------------
# Exception + orphan registry loaders
# ---------------------------------------------------------------------------

def load_exceptions(path: Path) -> dict[str, str]:
    """Load exceptions YAML → ``{module_id: reason}``."""
    if not path.is_file():
        return {}
    try:
        import yaml  # noqa: PLC0415
        with open(path) as f:
            data = yaml.safe_load(f)
        return {e['id']: e['reason'] for e in (data or {}).get('exceptions', [])}
    except Exception:  # allow-silent-except: CI tool graceful fallback to empty set (J-R7.7.0)
        return {}


def load_registered_orphans(path: Path) -> set[str]:
    """Load ALGORITHM_REACH.yaml → set of module IDs with ``status: orphan``."""
    if not path.is_file():
        return set()
    try:
        import yaml  # noqa: PLC0415
        with open(path) as f:
            data = yaml.safe_load(f)
        return {
            e['id'] for e in (data or {}).get('entries', [])
            if e.get('status') == 'orphan'
        }
    except Exception:  # allow-silent-except: missing/malformed orphan registry ⇒ empty set ⇒ all orphans surface as NEW (fail-loud direction, never hides one)
        return set()


# ---------------------------------------------------------------------------
# Main scan
# ---------------------------------------------------------------------------

def scan_all(repo_root: Path) -> list[dict[str, Any]]:
    """Scan all ``.cpp`` files under ``core_cpp/src/`` and classify each."""
    src_dir = repo_root / 'core_cpp' / 'src'
    if not src_dir.is_dir():
        print(f'ERROR: {src_dir} not found', file=sys.stderr)
        sys.exit(2)

    exceptions = load_exceptions(
        repo_root / 'tools' / 'check_algorithm_reach.exceptions.yaml')
    registered = load_registered_orphans(
        repo_root / 'docs' / 'system' / 'ALGORITHM_REACH.yaml')
    consumers = read_consumer_layers(repo_root)

    entries: list[dict[str, Any]] = []
    for cpp in sorted(src_dir.rglob('*.cpp')):
        rel = cpp.relative_to(src_dir)
        rel_posix = str(rel).replace('\\', '/')

        if rel_posix.startswith('wasm/'):
            continue

        module_id = rel_posix.rsplit('.', 1)[0]
        stem = cpp.stem
        camel = stem_to_camel(stem)
        category = extract_category(cpp)

        consumer_hits = {
            layer: check_consumer(stem, camel, content)
            for layer, content in consumers.items()
        }
        any_consumer = any(consumer_hits.values())
        implicit = is_implicit_flight_essential(module_id)
        is_exc = module_id in exceptions

        if implicit:
            status = 'wired'
            notes = 'implicit_flight_essential'
        elif any_consumer:
            status = 'wired'
            notes = ''
        elif is_exc:
            status = 'exception'
            notes = exceptions[module_id]
        elif module_id in registered:
            status = 'orphan'
            notes = ''
        else:
            status = 'orphan'
            notes = 'NEW — unregistered'

        entries.append({
            'id': module_id,
            'cpp_path': f'core_cpp/src/{rel_posix}',
            'category': category,
            'consumers': consumer_hits,
            'status': status,
            'planned_session': 'J-R7.5.1' if status == 'orphan' else None,
            'notes': notes,
        })

    return entries


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------

def cmd_check(entries: list[dict[str, Any]]) -> int:
    """``--check`` mode: exit 1 if NEW unregistered orphans exist."""
    new_orphans = [e for e in entries if 'NEW' in e.get('notes', '')]
    if new_orphans:
        print(
            f'FAIL: {len(new_orphans)} new unregistered orphan(s):',
            file=sys.stderr,
        )
        for e in new_orphans:
            print(f'  {e["id"]}  ({e["cpp_path"]})', file=sys.stderr)
        print(
            '\nRegister in docs/system/ALGORITHM_REACH.yaml '
            'or add to tools/check_algorithm_reach.exceptions.yaml',
            file=sys.stderr,
        )
        return 1

    wired = sum(1 for e in entries if e['status'] == 'wired')
    exc = sum(1 for e in entries if e['status'] == 'exception')
    orphan = sum(1 for e in entries if e['status'] == 'orphan')
    print(f'OK: {wired} wired, {exc} exceptions, {orphan} registered orphans, 0 new')
    return 0


def cmd_report(entries: list[dict[str, Any]]) -> int:
    """``--report`` mode: full JSON manifest to stdout."""
    manifest: dict[str, Any] = {
        'schema_version': 1,
        'generated_by': 'tools/check_algorithm_reach.py',
        'total': len(entries),
        'summary': {
            'wired': sum(1 for e in entries if e['status'] == 'wired'),
            'exception': sum(1 for e in entries if e['status'] == 'exception'),
            'orphan': sum(1 for e in entries if e['status'] == 'orphan'),
        },
        'entries': entries,
    }
    json.dump(manifest, sys.stdout, indent=2)
    sys.stdout.write('\n')
    return 0


def cmd_orphans(entries: list[dict[str, Any]]) -> int:
    """``--orphans`` mode: print orphan ``cpp_path`` lines."""
    for e in entries:
        if e['status'] == 'orphan':
            print(e['cpp_path'])
    return 0


# ---------------------------------------------------------------------------
# YAML registry writer (--write) — root-cause fix for hand-maintained drift.
#
# ALGORITHM_REACH.yaml used to be edited by hand to mirror the live scan, so it
# went stale whenever new .cpp files landed without a matching hand-edit. This
# writer regenerates the registry from the scan while PRESERVING human-curated
# ``notes`` and ``planned_session`` on existing entries.
# ---------------------------------------------------------------------------

_YAML_HEADER = """\
# consumers legend — each flag is a per-layer NAME-reach, detected by
# check_algorithm_reach.py::check_consumer (does the .cpp stem/CamelCase appear
# literally in that layer's source):
#   wasm     — name referenced in core_cpp/src/wasm/*.cpp        (Embind)
#   pybind   — name referenced in py_glue/bindings/*.cpp         (pybind11)
#   endpoint — name referenced DIRECTLY in py_glue/m13_py/server/*.py
#   cli_tool — name referenced in tools/*.py
# IMPORTANT — `endpoint: false` does NOT prove that a component is unreachable
# over HTTP; indirect adapters can hide the .cpp stem from this name scan. The
# flags track per-layer DIRECT name reach only; the
# overall Rule #10 reach is `status: wired` whenever ANY single layer is true.
# This file is regenerated by `tools/check_algorithm_reach.py --write`, which
# preserves human-curated `notes` + `planned_session` on existing entries and
# appends any new source files. Run --write after adding/removing a core_cpp
# source so `--check` stays green (0 drift).
"""


def _load_curated_overlay(path: Path) -> dict[str, dict[str, Any]]:
    """Load existing registry → ``{id: {notes, planned_session}}`` overlay."""
    if not path.is_file():
        return {}
    try:
        import yaml  # noqa: PLC0415
        with open(path) as f:
            data = yaml.safe_load(f)
        return {
            e['id']: {
                'notes': e.get('notes', ''),
                'planned_session': e.get('planned_session'),
            }
            for e in (data or {}).get('entries', [])
        }
    except Exception:  # allow-silent-except: missing/malformed prior registry ⇒ regenerate from scratch
        return {}


_SCANNER_PLACEHOLDER_NOTES = frozenset({'', 'NEW — unregistered'})


def cmd_write(entries: list[dict[str, Any]], repo_root: Path) -> int:
    """``--write`` mode: regenerate ALGORITHM_REACH.yaml (curation-preserving)."""
    import datetime  # noqa: PLC0415

    import yaml  # noqa: PLC0415

    out_path = repo_root / 'docs' / 'system' / 'ALGORITHM_REACH.yaml'
    overlay = _load_curated_overlay(out_path)

    merged: list[dict[str, Any]] = []
    for e in entries:
        old = overlay.get(e['id'], {})
        old_note = (old.get('notes') or '').strip()
        scan_note = e['notes']

        # Prefer human-curated notes; override only scanner placeholders.
        if old_note and old_note not in _SCANNER_PLACEHOLDER_NOTES:
            note: Any = old.get('notes')
        else:
            note = scan_note

        # planned_session only meaningful for orphans; keep the curated target.
        if e['status'] == 'orphan':
            planned = old.get('planned_session') or e['planned_session']
        else:
            planned = None

        merged.append({
            'id': e['id'],
            'cpp_path': e['cpp_path'],
            'category': e['category'],
            'consumers': e['consumers'],
            'status': e['status'],
            'planned_session': planned,
            'notes': note,
        })

    now = datetime.datetime.now(datetime.timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%SZ')
    meta = {
        'schema_version': 1,
        'generated_by': 'tools/check_algorithm_reach.py',
        'generated_at': now,
    }
    summary = {
        'total': len(merged),
        'summary': {
            'wired': sum(1 for e in merged if e['status'] == 'wired'),
            'exception': sum(1 for e in merged if e['status'] == 'exception'),
            'orphan': sum(1 for e in merged if e['status'] == 'orphan'),
        },
        'entries': merged,
    }

    parts = [
        yaml.safe_dump(meta, sort_keys=False, allow_unicode=True),
        _YAML_HEADER,
        yaml.safe_dump(summary, sort_keys=False, allow_unicode=True,
                       default_flow_style=False),
    ]
    out_path.write_text(''.join(parts), encoding='utf-8')
    s = summary['summary']
    print(
        f'WROTE {out_path.relative_to(repo_root)}: {summary["total"]} entries '
        f'({s["wired"]} wired / {s["exception"]} exception / {s["orphan"]} orphan)'
    )
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(
        description='Rule #10 Consumer-Reach Enforcement (AGENTS.md)')
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument('--check', action='store_true',
                     help='CI gate — exit 1 if new unregistered orphans')
    grp.add_argument('--report', action='store_true',
                     help='Full JSON manifest to stdout')
    grp.add_argument('--orphans', action='store_true',
                     help='Print orphan cpp_path lines')
    grp.add_argument('--write', action='store_true',
                     help='Regenerate docs/system/ALGORITHM_REACH.yaml '
                          '(preserves curated notes + planned_session)')
    ap.add_argument('--repo-root', type=Path, default=REPO_ROOT,
                    help='Repository root (default: auto-detect)')
    args = ap.parse_args()

    entries = scan_all(args.repo_root)

    if args.check:
        sys.exit(cmd_check(entries))
    elif args.report:
        sys.exit(cmd_report(entries))
    elif args.orphans:
        sys.exit(cmd_orphans(entries))
    elif args.write:
        sys.exit(cmd_write(entries, args.repo_root))


if __name__ == '__main__':
    main()
