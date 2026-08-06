#!/usr/bin/env python3
"""check_interface_test_coverage.py — Rule #30 / J-R7.18.6 CI gate.

Enforces Liskov Discipline: every derived class of the 5 GNC base
interfaces (`NavigationBackend`, `AutopilotBackend`, `GuidanceLaw`,
`ActuatorAllocator`, `ActuatorModel`) MUST be registered in the
corresponding `TYPED_TEST_SUITE` types list in
`core_cpp/tests/interfaces/test_<interface>_contract.cpp`.

A derived class that ships without contract registration is a Rule #30
F25 fault: it silently bypasses 9-12 invariants that the rest of its
siblings satisfy, and any Liskov violation (NaN propagation, missing
saturation gate, broken reset(), wrong virtual call) escapes until the
algorithm reaches the field.

This gate runs cheaply (<1s, regex-based — the inheritance graph in
JIHAD is shallow and the include layout is stable). It deliberately
keeps the matcher conservative; the exemption file
`docs/system/INTERFACE_TEST_EXEMPTIONS.yaml` carries explicit waivers
with rationale + remove_by_session.

The detection algorithm:

    1. Scan core_cpp/include for every line matching
       `class <Name> : public <Base>` (single-base inheritance — the
       overwhelming majority in JIHAD; multi-base classes get an
       explicit exemption entry).
    2. For each base that we track (the 5 contracts), look up the
       corresponding TYPED_TEST file and parse the
       `::testing::Types<...>` block to extract the registered list.
    3. Fail when a derived class is missing from the registered list
       AND missing from the exemption file.

Exit codes:
    0   every derived class is registered (or exempt with a tracked entry).
    1   one or more derived classes lack contract registration.
    2   tooling error (missing test file, malformed exemption YAML).

Usage:
    python3 tools/check_interface_test_coverage.py [--verbose]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

try:
    import yaml  # PyYAML
except ImportError:  # pragma: no cover — yaml is in py_glue venv
    print("error: PyYAML required; install with `pip install pyyaml`",
          file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# Configuration — the 5 contracts.
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
INCLUDE_ROOT = REPO_ROOT / "core_cpp" / "include" / "jihad"
TESTS_ROOT = REPO_ROOT / "core_cpp" / "tests" / "interfaces"
EXEMPTIONS_PATH = REPO_ROOT / "docs" / "system" / "INTERFACE_TEST_EXEMPTIONS.yaml"

# Each tuple: (base interface class, contract test filename, types-list name).
CONTRACTS: List[Tuple[str, str, str]] = [
    ("NavigationBackend",
     "test_navigation_backend_contract.cpp",
     "NavigationBackendImpls"),
    ("AutopilotBackend",
     "test_autopilot_backend_contract.cpp",
     "AutopilotBackendImpls"),
    ("GuidanceLaw",
     "test_guidance_law_contract.cpp",
     "GuidanceLawImpls"),
    ("ActuatorAllocator",
     "test_actuator_allocator_contract.cpp",
     "ActuatorAllocatorImpls"),
    ("ActuatorModel",
     "test_actuator_model_contract.cpp",
     "ActuatorModelImpls"),
]


# ---------------------------------------------------------------------------
# Scanners
# ---------------------------------------------------------------------------

CLASS_RE = re.compile(
    r"^\s*class\s+(\w+)\s*:\s*public\s+(\w+)",
    re.MULTILINE,
)


def find_derived_classes(base: str) -> List[Tuple[str, Path]]:
    """Return [(class_name, header_path)] for every class deriving from base."""
    found: List[Tuple[str, Path]] = []
    for hpp in INCLUDE_ROOT.rglob("*.hpp"):
        try:
            text = hpp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in CLASS_RE.finditer(text):
            class_name, parent = match.group(1), match.group(2)
            if parent == base:
                found.append((class_name, hpp))
    # Stable order for diff-friendly output.
    found.sort(key=lambda kv: (kv[0], str(kv[1])))
    return found


TYPES_BLOCK_RE = re.compile(
    # Match either form:
    #   using ImplsName = ::testing::Types< T1, T2, ... >;
    # or:
    #   using ActuatorModelImpls = ::testing::Types<ActuatorModel, ActuatorWithBacklash>;
    r"using\s+{name}\s*=\s*::testing::Types\s*<\s*([^>]+?)\s*>\s*;",
    re.DOTALL,
)


def find_registered_types(test_file: Path, types_list_name: str) -> Set[str]:
    """Parse the test source and return the set of registered types."""
    if not test_file.exists():
        return set()
    text = test_file.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(
        TYPES_BLOCK_RE.pattern.format(name=re.escape(types_list_name)),
        re.DOTALL,
    )
    match = pattern.search(text)
    if not match:
        return set()
    body = match.group(1)
    # Split on commas, strip whitespace, drop empties + comments.
    types: Set[str] = set()
    for raw in body.split(","):
        # Strip any inline comments.
        cleaned = raw.split("//")[0].strip()
        if cleaned:
            types.add(cleaned)
    return types


def load_exemptions() -> Dict[str, Dict[str, str]]:
    """Load INTERFACE_TEST_EXEMPTIONS.yaml — empty dict if missing."""
    if not EXEMPTIONS_PATH.exists():
        return {}
    try:
        data = yaml.safe_load(EXEMPTIONS_PATH.read_text()) or {}
    except yaml.YAMLError as exc:
        print(f"error: malformed YAML in {EXEMPTIONS_PATH}: {exc}",
              file=sys.stderr)
        sys.exit(2)
    entries = data.get("exemptions") or []
    out: Dict[str, Dict[str, str]] = {}
    for entry in entries:
        cls = entry.get("class")
        if cls:
            out[cls] = entry
    return out


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def check_contract(
    base: str,
    test_filename: str,
    types_list_name: str,
    exemptions: Dict[str, Dict[str, str]],
    verbose: bool,
) -> Tuple[int, int]:
    """Return (n_violations, n_registered) for one contract."""
    test_file = TESTS_ROOT / test_filename
    derived = find_derived_classes(base)
    registered = find_registered_types(test_file, types_list_name)

    if not test_file.exists():
        print(f"error: missing contract test file: {test_file}",
              file=sys.stderr)
        sys.exit(2)
    if not registered:
        print(f"error: could not parse '{types_list_name}' "
              f"in {test_file}", file=sys.stderr)
        sys.exit(2)

    violations: List[str] = []
    for class_name, hpp in derived:
        if class_name in registered:
            if verbose:
                print(f"  ✅ {base} ← {class_name}  ({hpp.relative_to(REPO_ROOT)})")
            continue
        if class_name in exemptions:
            entry = exemptions[class_name]
            if verbose:
                print(f"  ⏭  {base} ← {class_name}  "
                      f"(exempt — {entry.get('reason', 'no reason')})")
            continue
        violations.append(
            f"  ❌ {base}: derived class '{class_name}' is NOT registered "
            f"in {test_filename}::{types_list_name}\n"
            f"     header: {hpp.relative_to(REPO_ROOT)}\n"
            f"     fix:    add `{class_name}` to the `::testing::Types<...>` "
            f"list, OR add an exemption entry in "
            f"{EXEMPTIONS_PATH.relative_to(REPO_ROOT)}"
        )

    if violations:
        print(f"\n--- {base}: {len(violations)} unregistered derived class(es) "
              f"---")
        for v in violations:
            print(v)
    elif verbose:
        print(f"  → {base}: {len(derived)} derived, all registered")

    return len(violations), len(derived)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="print every derived class checked, not just failures")
    args = parser.parse_args()

    exemptions = load_exemptions()

    total_violations = 0
    total_registered = 0
    print("Rule #30 — Interface Contract Test Coverage")
    print(f"  scan root: {INCLUDE_ROOT.relative_to(REPO_ROOT)}")
    print(f"  tests:     {TESTS_ROOT.relative_to(REPO_ROOT)}")
    print(f"  exempt:    {EXEMPTIONS_PATH.relative_to(REPO_ROOT)} "
          f"({len(exemptions)} entries)")
    print()

    for base, test_filename, types_list_name in CONTRACTS:
        v, n = check_contract(
            base, test_filename, types_list_name, exemptions, args.verbose,
        )
        total_violations += v
        total_registered += n

    print()
    if total_violations == 0:
        print(f"✅ Rule #30 PASS — {total_registered} derived classes across "
              f"{len(CONTRACTS)} interfaces, all registered")
        return 0
    print(f"❌ Rule #30 FAIL — {total_violations} unregistered derived "
          f"class(es); see details above")
    print()
    print("To fix:")
    print("  1. Add the class to its contract test's ::testing::Types<...> list,")
    print("     OR")
    print("  2. Add an exemption entry in INTERFACE_TEST_EXEMPTIONS.yaml with")
    print("     a `remove_by_session: J-RX.Y.Z` reference.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
