"""J-R7.3.4b — Flight/Design Library Split verification tests.

Validates that:
  1. Every .cpp under core_cpp/src/ has a valid category header.
  2. jihad_core_flight contains no design_only sources.
  3. jihad_core_design contains no flight_essential sources.
  4. CMake source lists are consistent with the category headers.
  5. No design_only symbol appears in the flight library.

@req SR-FLIGHT-SPLIT-001
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CORE_SRC = ROOT / "core_cpp" / "src"
CMAKE_FILE = ROOT / "core_cpp" / "CMakeLists.txt"

VALID_CATEGORIES = {"flight_essential", "flight_optional", "design_only"}

_CAT_RE = re.compile(r"^\s*//\s*CATEGORY\s*:\s*(\S+)", re.IGNORECASE)

# WASM TUs are only in the jihad_core_wasm executable — they are
# design_only but deliberately not in jihad_core_design (they use
# Emscripten Embind and are only compiled with emcmake).
# HAL mocks live outside core_cpp/src/ (../embedded/).
WASM_EXCLUSIONS = {"wasm/wasm_bindings.cpp", "wasm/wasm_sim_bindings.cpp"}


def _parse_category(path: Path) -> str | None:
    """Extract the category from a .cpp file's header (first 30 lines)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines()[:30]:
        m = _CAT_RE.match(line)
        if m:
            return m.group(1)
    return None


def _all_cpp_files() -> list[Path]:
    return sorted(CORE_SRC.rglob("*.cpp"))


def _parse_cmake_sources(target_name: str) -> set[str]:
    """Extract the source file list for a given CMake target."""
    text = CMAKE_FILE.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"add_library\s*\(\s*{re.escape(target_name)}\s+STATIC\s*(.*?)\n\s*\)",
        re.DOTALL,
    )
    m = pattern.search(text)
    if not m:
        return set()

    block = m.group(1)
    sources: set[str] = set()
    for line in block.splitlines():
        # Drop inline comments (for source rows with reason notes) and trim
        # whitespace before parsing.
        line = line.split("#", 1)[0].strip()
        if not line:
            continue

        # Handle nested generator expressions such as:
        # `$<$<AND:$<NOT:...>,...>:src/path.cpp>`.
        src = line
        if line.startswith("$<") and line.endswith(">"):
            marker = line.rfind(">:")
            if marker != -1:
                src = line[marker + 2 : -1].strip()

        if src.endswith(".cpp"):
            # Normalize: strip leading src/ prefix
            src = src.removeprefix("src/")
            # Handle HAL sources
            src = src.removeprefix("../embedded/")
            sources.add(src)
    return sources


# ── Test 1: Every .cpp has a valid category ──────────────────────────────

def test_all_cpp_files_have_valid_category():
    """Every .cpp under core_cpp/src/ must have a valid category header."""
    missing = []
    invalid = []
    for path in _all_cpp_files():
        cat = _parse_category(path)
        if cat is None:
            missing.append(path.relative_to(ROOT))
        elif cat not in VALID_CATEGORIES:
            invalid.append((path.relative_to(ROOT), cat))

    errors = []
    if missing:
        errors.append(f"{len(missing)} file(s) missing category:\n" +
                      "\n".join(f"  {p}" for p in missing))
    if invalid:
        errors.append(f"{len(invalid)} file(s) with invalid category:\n" +
                      "\n".join(f"  {p}: {c}" for p, c in invalid))
    assert not errors, "\n".join(errors)


# ── Test 2: jihad_core_flight contains no design_only ────────────────────

def test_flight_target_has_no_design_only():
    """No design_only TU may appear in jihad_core_flight."""
    flight_sources = _parse_cmake_sources("jihad_core_flight")
    assert flight_sources, "jihad_core_flight target not found in CMakeLists.txt"

    violations = []
    for src in sorted(flight_sources):
        path = CORE_SRC / src
        if not path.exists():
            continue
        cat = _parse_category(path)
        if cat == "design_only":
            violations.append(src)

    assert not violations, (
        f"design_only TUs in jihad_core_flight:\n" +
        "\n".join(f"  {v}" for v in violations)
    )


# ── Test 3: jihad_core_design contains no flight_essential ───────────────

def test_design_target_has_no_flight_essential():
    """No flight_essential TU may appear in jihad_core_design."""
    design_sources = _parse_cmake_sources("jihad_core_design")
    assert design_sources, "jihad_core_design target not found in CMakeLists.txt"

    violations = []
    for src in sorted(design_sources):
        path = CORE_SRC / src
        if not path.exists():
            continue
        cat = _parse_category(path)
        if cat == "flight_essential":
            violations.append(src)

    assert not violations, (
        f"flight_essential TUs in jihad_core_design:\n" +
        "\n".join(f"  {v}" for v in violations)
    )


# ── Test 4: CMake lists consistent with category headers ─────────────────

def test_cmake_sources_match_categories():
    """Every categorized .cpp must appear in the correct CMake target.

    flight_essential and flight_optional → jihad_core_flight
    design_only → jihad_core_design (or WASM-only exclusion)
    """
    flight_sources = _parse_cmake_sources("jihad_core_flight")
    design_sources = _parse_cmake_sources("jihad_core_design")

    misplaced = []
    for path in _all_cpp_files():
        rel = path.relative_to(CORE_SRC).as_posix()
        cat = _parse_category(path)
        if cat is None:
            continue

        if cat in ("flight_essential", "flight_optional"):
            if rel not in flight_sources:
                misplaced.append(f"  {rel} ({cat}) → NOT in jihad_core_flight")
        elif cat == "design_only":
            if rel not in design_sources and rel not in WASM_EXCLUSIONS:
                misplaced.append(f"  {rel} ({cat}) → NOT in jihad_core_design")

    assert not misplaced, (
        f"CMake target mismatch:\n" + "\n".join(misplaced)
    )


# ── Test 5: Category counts are plausible ────────────────────────────────

def test_category_counts():
    """Sanity check: counts should match the expected split."""
    counts = {"flight_essential": 0, "flight_optional": 0, "design_only": 0}
    for path in _all_cpp_files():
        cat = _parse_category(path)
        if cat in counts:
            counts[cat] += 1

    total = sum(counts.values())
    assert total >= 140, f"Expected ≥ 140 categorized files, got {total}"
    assert counts["flight_essential"] >= 50, (
        f"Expected ≥ 50 flight_essential, got {counts['flight_essential']}"
    )
    assert counts["flight_optional"] >= 45, (
        f"Expected ≥ 45 flight_optional, got {counts['flight_optional']}"
    )
    assert counts["design_only"] >= 35, (
        f"Expected ≥ 35 design_only, got {counts['design_only']}"
    )


# ── Test 6: jihad_core is an INTERFACE target ────────────────────────────

def test_jihad_core_is_interface():
    """jihad_core must be an INTERFACE library linking both sub-libraries."""
    text = CMAKE_FILE.read_text(encoding="utf-8")
    assert re.search(r"add_library\s*\(\s*jihad_core\s+INTERFACE\s*\)", text), (
        "jihad_core must be an INTERFACE library"
    )
    assert re.search(
        r"target_link_libraries\s*\(\s*jihad_core\s+INTERFACE\s+"
        r"jihad_core_flight\s+jihad_core_design\s*\)",
        text,
    ), "jihad_core must link INTERFACE jihad_core_flight jihad_core_design"


# ── Test 7: No design_only symbol in flight CMake source list ────────────


def test_no_design_symbol_in_flight_sources():
    """Verify no known design_only symbol appears in flight source files."""
    design_signatures = [
        "StabilityAnalyzer",
        "TrajectoryDesigner",
        "InterceptSolver",
        "CruisePlanner",
        "TemplateValidator",
        "BalancedTruncation",
        "AblationModel",
        "WordLengthAnalyzer",
    ]

    flight_sources = _parse_cmake_sources("jihad_core_flight")
    violations = []
    for src in sorted(flight_sources):
        path = CORE_SRC / src
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for sig in design_signatures:
            if sig in text and f"// {sig}" not in text:
                violations.append(f"  {src}: contains '{sig}'")

    assert not violations, (
        f"Design-only symbols found in flight sources:\n" +
        "\n".join(violations)
    )
