#!/usr/bin/env python3
"""Guard the Stage-6 Hardware Configurator unification contract.

The unification is intentionally structural: one Stage-6 workspace, one
durable configuration service, one catalog service, and one materialized
firmware identity carried into Stage 8.  A visually-correct redirect or a
second Pinia store is not an acceptable substitute for that chain.

This gate rejects regressions in the cut-over seams that are otherwise easy
to reintroduce while the legacy files still exist in git history:

* the canonical route must mount the Stage-6 workspace directly;
* the retired ``useHwConfiguratorStore`` cannot be defined or imported by
  production code;
* production and executable E2E clients cannot call/import any retired
  ``/api/hw/*``, ``/api/components/*``, or split
  ``/api/hardware/{inventory,...}`` surface;
* executable E2E inventories cannot restore deleted Stage-6 page URLs;
* a second configurator component or component-mount route is forbidden;
* FastAPI must mount the V2 catalog/configuration routers, must not mount the
  retired ``hw_catalog`` or ``hw_build`` routers, and the superseded
  ``hardware.py`` / ``components.py`` router modules must remain deleted;
* the runtime catalog wire must not restore one-time migration aliases;
* firmware CMake must compile and retain the generated hardware manifest;
* each supported BSP must consume exact generated driver+endpoint IDs before
  opening a statically linked driver;
* hardware authority remains in the Stage-6 service and firmware materializer;
  the retired Stage-8 Burn producer is outside this contract.

Unit-test files, fixtures, declarations, and generated TypeScript companions
are excluded deliberately: they can mention retired names while proving
migration behaviour, but they are not production consumers. Executable E2E
specs are scanned. The sole endpoint-specific exception is the black-box 404
ratchet that proves the retired calibration authoring route stays unmounted.

Exit codes:
    0 -- contract satisfied (or report mode)
    1 -- one or more contract violations in check mode
    2 -- invalid CLI invocation

@req J-HW-CONFIG-UNIFY (Stage-6 Hardware Configurator unification)
@req Rule #15 (root-cause guard, not a one-file patch)
@req Rule #16 (UI/API choice reaches the firmware hot path)
@req Rule #59 (the gate has a dedicated adversarial test suite)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence


REPO_ROOT = Path(__file__).resolve().parent.parent

CANONICAL_ROUTE_FILE = Path("web/src/router/index.ts")
CANONICAL_WORKSPACE = Path("web/src/views/stage6/HardwareConfiguratorView.vue")
CANONICAL_STORE = Path("web/src/stores/useHardwareStore.ts")
HARDWARE_CONFIGURATION_CLIENT = Path(
    "web/src/api/hardwareConfigurations.ts"
)
APP_FILE = Path("py_glue/m13_py/server/app.py")
HARDWARE_CONFIGURATION_BACKEND = Path(
    "py_glue/m13_py/server/hardware_configurations.py"
)
HARDWARE_CATALOG_BACKEND = Path(
    "py_glue/m13_py/server/hardware_catalog_v2.py"
)
HARDWARE_CATALOG_TYPES = Path(
    "web/src/types/hardwareConfiguration.ts"
)
APPROVAL_BACKEND = Path("py_glue/m13_py/server/approvals.py")
AUDIT_BACKEND = Path("py_glue/m13_py/server/audit.py")
FIRMWARE_CMAKE = Path("embedded/firmware/CMakeLists.txt")
FIRMWARE_RUNTIME_HEADER = Path(
    "embedded/firmware/hardware_configuration_runtime.hpp"
)
FIRMWARE_RUNTIME_SOURCE = Path(
    "embedded/firmware/hardware_configuration_runtime.cpp"
)
FIRMWARE_RUNTIME_TEST = Path(
    "embedded/tests/test_hardware_configuration_runtime.cpp"
)
HARDWARE_MATERIALIZER = Path(
    "py_glue/m13_py/server/hardware_materializer.py"
)

RETIRED_STAGE6_FILES: tuple[Path, ...] = (
    Path("web/src/api/components.ts"),
    Path("web/src/api/hardware.ts"),
    Path("web/src/components/wizard/HardwareWizardNav.vue"),
    *(Path(f"web/src/views/stage6/Page{suffix}.vue") for suffix in (
        "60Components",
        "61Inventory",
        "62Wiring",
        "63Calibration",
        "64Actuator",
        "65Pyrotechnics",
        "65Power",
        "66Comms",
        "67Review",
    )),
)

RETIRED_SERVER_FILES: tuple[Path, ...] = (
    Path("py_glue/m13_py/server/hardware.py"),
    Path("py_glue/m13_py/server/components.py"),
    Path("py_glue/m13_py/server/build_flags.py"),
)

BSP_RUNTIME_CONSUMERS: dict[Path, tuple[tuple[str, str], ...]] = {
    Path("embedded/boards/pixhawk-6x/sensor_buses_init.cpp"): (
        ("driver/drivers_imu_icm45686", "endpoint/pixhawk-6x/imu_primary"),
        (
            "driver/drivers_imu_icm42688p",
            "endpoint/pixhawk-6x/imu_redundant_0",
        ),
        (
            "driver/drivers_imu_bmi088",
            "endpoint/pixhawk-6x/imu_redundant_1",
        ),
    ),
    Path("embedded/boards/micoair-h743/sensor_buses_init.cpp"): (
        ("driver/drivers_imu_bmi270", "endpoint/micoair-h743/imu_primary"),
        (
            "driver/drivers_imu_bmi088",
            "endpoint/micoair-h743/imu_redundant_0",
        ),
        ("driver/drivers_baro_dps310", "endpoint/micoair-h743/baro"),
        ("driver/drivers_mag_ist8310", "endpoint/micoair-h743/mag"),
        (
            "driver/drivers_power_ina226",
            "endpoint/micoair-h743/power_monitor",
        ),
    ),
    Path("embedded/boards/badr3-h753/sensor_buses_init.cpp"): (
        (
            "driver/drivers_storage_fm25v05",
            "endpoint/badr3-h753/config_fram",
        ),
        (
            "driver/drivers_power_ina228",
            "endpoint/badr3-h753/power_monitor",
        ),
        ("driver/drivers_baro_bmp388", "endpoint/badr3-h753/baro"),
    ),
}

BSP_RUNTIME_TESTS: tuple[Path, ...] = (
    Path("embedded/boards/pixhawk-6x/tests/test_sensor_buses_wire.cpp"),
    Path(
        "embedded/boards/micoair-h743/tests/"
        "test_micoair_sensor_buses_wire.cpp"
    ),
    Path(
        "embedded/boards/badr3-h753/tests/"
        "test_badr3_sensor_buses_wire.cpp"
    ),
)

_WEB_SUFFIXES = {".ts", ".tsx", ".vue", ".js", ".jsx"}
_E2E_SUFFIXES = _WEB_SUFFIXES | {".md"}
_IGNORED_PARTS = {"__tests__", "__fixtures__", "tests", "fixtures", "generated"}
_IGNORED_NAME_FRAGMENTS = (".spec.", ".test.", ".generated.", ".d.ts")

# This one E2E family is executable only to assert the retired endpoint
# returns 404 (hard-cutover fail-closed proof).
_E2E_RETIRED_API_ALLOWLIST: dict[Path, frozenset[str]] = {
    Path("web/e2e/calibration_wire_end_to_end.spec.ts"): frozenset(
        {"hardware/calibrate"}
    ),
}

_STORE_TOKEN = re.compile(r"\buseHwConfiguratorStore\b")
_STORE_IMPORT_OR_DEFINITION = re.compile(
    r"(?:\b(?:import|export)\b[^\n;]*\buseHwConfiguratorStore\b"
    r"|\b(?:const|let|var|function|class)\s+useHwConfiguratorStore\b)"
)
_IMPORT_SPECIFIER = re.compile(
    r"(?:\bfrom\s+|\bimport\s*\()\s*['\"](?P<module>[^'\"]+)['\"]"
)
_RETIRED_API_LITERAL = re.compile(
    # `/api/...` may appear inside an absolute URL.  The no-`api` axios form
    # (`"/hw/..."`) is accepted only at the start of a quoted literal; this
    # prevents `@/components/Foo.vue` imports from being mistaken for the
    # retired `/components/*` endpoint family.
    r"(?:/api/|(?<=['\"`])/)(?P<family>"
    r"hw|components|hardware/(?:inventory|wiring|calibrate|actuator|power|comms)"
    r")(?=$|[/#?'\"`\s),])"
)
_LEGACY_HARDWARE_DRAFT = re.compile(
    r"\bHardwareDraft\b|jihad\.hardware\.draft\.v1"
)
_RUNTIME_CATALOG_ALIAS = re.compile(
    r"\blegacy_id\b|\blegacy_aliases\b|\bMigrationAliasV2\b|"
    r"\bMigrationKind\b|\bresolve_canonical_id\b|"
    r"^\s*migrations\s*:",
    re.MULTILINE,
)
_RETIRED_ROUTE_LITERAL = re.compile(
    r"path\s*:\s*['\"](?:/hardware-configurator|"
    r"(?:components|inventory|wiring|calibration|actuator|"
    r"pyrotechnics|power|comms|review))['\"]"
)
_RETIRED_STAGE6_URL_LITERAL = re.compile(
    r"/(?:hardware-configurator|stage/hardware/(?:components|inventory|wiring|"
    r"calibration|actuator|pyrotechnics|power|comms|review))"
    r"(?=$|[/#?'\"`\s),])"
)
_CONFIGURATOR_MOUNT = re.compile(
    r"component\s*:\s*\(\s*\)\s*=>\s*import\s*\(\s*"
    r"['\"](?P<module>[^'\"]*HardwareConfiguratorView\.vue)['\"]\s*\)"
)
_LOCAL_STORAGE_CALL = re.compile(r"\blocalStorage\.(?:getItem|setItem|removeItem)\s*\(")

@dataclass(frozen=True, order=True)
class Finding:
    """One deterministic, user-actionable contract violation."""

    code: str
    path: str
    line: int
    message: str


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _line_number(source: str, position: int) -> int:
    return source.count("\n", 0, position) + 1


def _is_ignored_web_path(path: Path, web_src: Path) -> bool:
    rel = path.relative_to(web_src)
    if any(part in _IGNORED_PARTS for part in rel.parts):
        return True
    return any(fragment in path.name for fragment in _IGNORED_NAME_FRAGMENTS)


def _iter_production_web_files(root: Path) -> Iterable[Path]:
    web_src = root / "web" / "src"
    if not web_src.is_dir():
        return ()
    return (
        path
        for path in sorted(web_src.rglob("*"))
        if path.is_file()
        and path.suffix in _WEB_SUFFIXES
        and not _is_ignored_web_path(path, web_src)
    )


def _iter_e2e_files(root: Path) -> Iterable[Path]:
    e2e_root = root / "web" / "e2e"
    if not e2e_root.is_dir():
        return ()
    return (
        path
        for path in sorted(e2e_root.rglob("*"))
        if path.is_file() and path.suffix in _E2E_SUFFIXES
    )


def _strip_c_like_comments(source: str) -> str:
    """Remove comments while preserving newlines for useful line numbers."""

    def blank_block(match: re.Match[str]) -> str:
        text = match.group(0)
        return "\n" * text.count("\n")

    without_blocks = re.sub(r"/\*[\s\S]*?\*/", blank_block, source)
    return re.sub(r"//[^\n]*", "", without_blocks)


def _mask_c_like_comments_preserving_strings(source: str) -> str:
    """Mask comments without erasing URL literals such as ``http://...``.

    The older structural checks only inspect relative TypeScript strings, but
    executable E2E clients commonly use absolute URLs. A regex-only comment
    stripper mistakes the ``//`` in those strings for a line comment and
    creates a silent false-negative. This small lexer preserves byte offsets
    and quoted literals while replacing comment contents with spaces.
    """

    output = list(source)
    index = 0
    quote: str | None = None
    while index < len(source):
        char = source[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"', "`"}:
            quote = char
            index += 1
            continue
        next_char = source[index + 1] if index + 1 < len(source) else ""
        if char == "/" and next_char == "/":
            output[index] = " "
            output[index + 1] = " "
            index += 2
            while index < len(source) and source[index] != "\n":
                output[index] = " "
                index += 1
            continue
        if char == "/" and next_char == "*":
            output[index] = " "
            output[index + 1] = " "
            index += 2
            while index < len(source):
                if (
                    source[index] == "*"
                    and index + 1 < len(source)
                    and source[index + 1] == "/"
                ):
                    output[index] = " "
                    output[index + 1] = " "
                    index += 2
                    break
                if source[index] != "\n":
                    output[index] = " "
                index += 1
            continue
        index += 1
    return "".join(output)


def _is_test_description(source: str, position: int) -> bool:
    """Return true when an endpoint appears only in a test/describe title."""

    line_start = source.rfind("\n", 0, position) + 1
    prefix = source[line_start:position]
    return bool(
        re.search(
            r"\b(?:test|it|describe)(?:\.[A-Za-z_][\w]*)*\s*\(\s*['\"`]"
            r"[^'\"`]*$",
            prefix,
        )
    )


def _retired_api_matches(source: str) -> Iterable[re.Match[str]]:
    clean = _mask_c_like_comments_preserving_strings(source)
    return (
        match
        for match in _RETIRED_API_LITERAL.finditer(clean)
        if not _is_test_description(clean, match.start())
    )


def _has_local_authoring_storage(source: str) -> bool:
    """Reject browser-owned config state while permitting a cross-tab beacon.

    The storage-event fallback carries only ``configurationId`` plus a nonce;
    it is notification transport, not authored state. Every localStorage call
    must therefore use the fixed ``crossTabChannelName`` first argument.
    """

    for match in _LOCAL_STORAGE_CALL.finditer(source):
        first_argument = source[match.end() : match.end() + 96].lstrip()
        if not first_argument.startswith("crossTabChannelName"):
            return True
    return False


def _required_file(root: Path, relative: Path, findings: list[Finding]) -> str | None:
    path = root / relative
    if not path.is_file():
        findings.append(
            Finding(
                "required-file-missing",
                relative.as_posix(),
                1,
                "Required unification contract file is missing.",
            )
        )
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        findings.append(
            Finding(
                "required-file-unreadable",
                relative.as_posix(),
                1,
                f"Cannot read required contract file: {type(exc).__name__}: {exc}",
            )
        )
        return None


def _smallest_object_containing(source: str, position: int) -> str | None:
    """Return the smallest brace-delimited object containing ``position``.

    Router route records are plain TypeScript object literals.  This tiny
    balanced-brace helper is more local than a wide regex and, importantly,
    keeps a redirect-only legacy alias from borrowing a ``component`` token
    from the next route record.
    """

    stack: list[int] = []
    for index, char in enumerate(source[: position + 1]):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            stack.pop()
    if not stack:
        return None
    start = stack[-1]
    depth = 0
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    return None


def _check_routes_and_components(root: Path, findings: list[Finding]) -> None:
    source = _required_file(root, CANONICAL_ROUTE_FILE, findings)
    workspace = root / CANONICAL_WORKSPACE
    if not workspace.is_file():
        findings.append(
            Finding(
                "canonical-workspace-missing",
                CANONICAL_WORKSPACE.as_posix(),
                1,
                "The sole Stage-6 HardwareConfiguratorView component is missing.",
            )
        )

    duplicate_components = sorted(
        path
        for path in (root / "web" / "src").rglob("HardwareConfiguratorView.vue")
        if path.is_file()
        and path != workspace
        and not _is_ignored_web_path(path, root / "web" / "src")
    ) if (root / "web" / "src").is_dir() else []
    for path in duplicate_components:
        findings.append(
            Finding(
                "duplicate-configurator-component",
                _relative(path, root),
                1,
                "Only web/src/views/stage6/HardwareConfiguratorView.vue may define "
                "the production configurator workspace.",
            )
        )

    if source is None:
        return
    clean = _strip_c_like_comments(source)
    canonical_anchors = list(
        re.finditer(r"name\s*:\s*['\"]stage\.hardware\.configurator['\"]", clean)
    )
    canonical_records: list[tuple[re.Match[str], str]] = []
    canonical_mounts = 0
    for anchor in canonical_anchors:
        route_object = _smallest_object_containing(clean, anchor.start()) or ""
        has_path = bool(
            re.search(
                r"path\s*:\s*['\"](?:/stage/hardware/)?configurator['\"]",
                route_object,
            )
        )
        # Redirect targets also contain ``name: stage.hardware.configurator``.
        # They are allowed aliases, not route definitions, and their smallest
        # object has no path property.
        if not has_path:
            continue
        canonical_records.append((anchor, route_object))
        has_direct_component = bool(
            re.search(
                r"component\s*:\s*\(\s*\)\s*=>\s*import\s*\(\s*"
                r"['\"]@/views/stage6/HardwareConfiguratorView\.vue['\"]\s*\)",
                route_object,
            )
        )
        if has_path and has_direct_component:
            canonical_mounts += 1

    if canonical_mounts != 1 or len(canonical_records) != 1:
        line_anchor = canonical_records[0][0] if canonical_records else (
            canonical_anchors[0] if canonical_anchors else None
        )
        line = _line_number(source, line_anchor.start()) if line_anchor else 1
        findings.append(
            Finding(
                "canonical-route-not-direct",
                CANONICAL_ROUTE_FILE.as_posix(),
                line,
                "Exactly one 'stage.hardware.configurator' route must mount "
                "@/views/stage6/HardwareConfiguratorView.vue directly at the "
                "'configurator' child path.",
            )
        )

    mounts = list(_CONFIGURATOR_MOUNT.finditer(clean))
    for mount in mounts:
        if mount.group("module") != "@/views/stage6/HardwareConfiguratorView.vue":
            findings.append(
                Finding(
                    "duplicate-configurator-route",
                    CANONICAL_ROUTE_FILE.as_posix(),
                    _line_number(source, mount.start()),
                    "A production route mounts a non-canonical configurator "
                    f"component ({mount.group('module')}).",
                )
            )
    if len(mounts) > 1:
        findings.append(
            Finding(
                "duplicate-configurator-route",
                CANONICAL_ROUTE_FILE.as_posix(),
                _line_number(source, mounts[1].start()),
                "More than one route mounts HardwareConfiguratorView; legacy "
                "URLs must be redirect-only aliases.",
            )
        )

    for legacy_path in _RETIRED_ROUTE_LITERAL.finditer(clean):
        findings.append(
            Finding(
                "retired-hardware-route-present",
                CANONICAL_ROUTE_FILE.as_posix(),
                _line_number(source, legacy_path.start()),
                "Phase 11 is complete: retired Stage-6 and standalone hardware "
                "routes must remain absent, not redirect aliases.",
            )
        )


def _is_legacy_hw_api_module(module: str) -> bool:
    normalized = module.replace("\\", "/")
    return bool(
        re.search(
            r"(?:^|/)api/(?:hw|hwCatalog|hardware|components)$",
            normalized,
        )
    )


def _check_web_legacy_consumers(root: Path, findings: list[Finding]) -> None:
    for relative in RETIRED_STAGE6_FILES:
        if (root / relative).is_file():
            findings.append(
                Finding(
                    "retired-stage6-file-present",
                    relative.as_posix(),
                    1,
                    "A deleted Stage-6 page/navigation file was restored; the "
                    "canonical configurator is the only hardware workspace.",
                )
            )

    for path in _iter_production_web_files(root):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            findings.append(
                Finding(
                    "production-source-unreadable",
                    _relative(path, root),
                    1,
                    f"Cannot inspect production source: {type(exc).__name__}: {exc}",
                )
            )
            continue
        clean = _strip_c_like_comments(source)

        store_match = _STORE_IMPORT_OR_DEFINITION.search(clean)
        if path.stem == "useHwConfiguratorStore" and _STORE_TOKEN.search(clean):
            store_match = store_match or _STORE_TOKEN.search(clean)
        if store_match:
            findings.append(
                Finding(
                    "legacy-configurator-store",
                    _relative(path, root),
                    _line_number(source, store_match.start()),
                    "Production code defines/imports useHwConfiguratorStore; "
                    "useHardwareStore is the sole Stage-6 store.",
                )
            )

        import_match = next(
            (
                match
                for match in _IMPORT_SPECIFIER.finditer(clean)
                if _is_legacy_hw_api_module(match.group("module"))
            ),
            None,
        )
        endpoint_match = next(iter(_retired_api_matches(source)), None)
        legacy_match = import_match or endpoint_match
        if legacy_match:
            findings.append(
                Finding(
                    "legacy-hardware-api-client",
                    _relative(path, root),
                    _line_number(source, legacy_match.start()),
                    "Production code imports or calls a retired Stage-6 API "
                    "client (/api/hw/*, /api/components/*, or a split "
                    "/api/hardware authoring route); use the canonical hardware "
                    "catalog/configuration clients.",
                )
            )

        draft_match = _LEGACY_HARDWARE_DRAFT.search(clean)
        if draft_match:
            findings.append(
                Finding(
                    "legacy-hardware-draft",
                    _relative(path, root),
                    _line_number(source, draft_match.start()),
                    "Browser-local HardwareDraft truth is retired; project only "
                    "the durable HardwareConfigurationV2 record and evidence.",
                )
            )

    store_source = _required_file(root, CANONICAL_STORE, findings)
    client_source = _required_file(root, HARDWARE_CONFIGURATION_CLIENT, findings)
    if store_source is not None:
        clean_store = _strip_c_like_comments(store_source)
        missing = [
            token
            for token in (
                "calibrationProjection",
                "captureEvidence",
                "recordHardwareEvidence",
                "createConfigurationRevision",
                "archiveConfiguration",
            )
            if token not in clean_store
        ]
        if _has_local_authoring_storage(clean_store):
            missing.append("no localStorage authoring state")
        if missing:
            findings.append(
                Finding(
                    "durable-stage6-store-contract-missing",
                    CANONICAL_STORE.as_posix(),
                    1,
                    "The canonical store is missing durable lifecycle/evidence "
                    "consumers: " + ", ".join(missing) + ".",
                )
            )
    if client_source is not None:
        missing = [
            token
            for token in (
                "createHardwareConfigurationRevision",
                "archiveHardwareConfiguration",
                "recordHardwareEvidence",
            )
            if token not in _strip_c_like_comments(client_source)
        ]
        if missing:
            findings.append(
                Finding(
                    "durable-stage6-client-contract-missing",
                    HARDWARE_CONFIGURATION_CLIENT.as_posix(),
                    1,
                    "The canonical client is missing durable lifecycle/evidence "
                    "operations: " + ", ".join(missing) + ".",
                )
            )


def _check_e2e_cutover(root: Path, findings: list[Finding]) -> None:
    """Reject executable E2E clients/inventories that restore legacy seams."""

    for path in _iter_e2e_files(root):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            findings.append(
                Finding(
                    "e2e-source-unreadable",
                    _relative(path, root),
                    1,
                    f"Cannot inspect E2E source: {type(exc).__name__}: {exc}",
                )
            )
            continue

        relative = Path(_relative(path, root))
        allowed_families = _E2E_RETIRED_API_ALLOWLIST.get(
            relative, frozenset()
        )
        endpoint_match = next(
            (
                match
                for match in _retired_api_matches(source)
                if match.group("family") not in allowed_families
            ),
            None,
        )
        if endpoint_match is not None:
            findings.append(
                Finding(
                    "legacy-hardware-api-e2e-client",
                    relative.as_posix(),
                    _line_number(source, endpoint_match.start()),
                    "Executable E2E code calls a retired Stage-6 API. The only "
                    "exception is the endpoint-scoped calibration 404 ratchet.",
                )
            )

        clean = _mask_c_like_comments_preserving_strings(source)
        route_match = _RETIRED_STAGE6_URL_LITERAL.search(clean)
        if route_match is not None:
            findings.append(
                Finding(
                    "retired-stage6-e2e-route",
                    relative.as_posix(),
                    _line_number(source, route_match.start()),
                    "E2E route inventories must visit the unified "
                    "/stage/hardware/configurator workspace, not a deleted "
                    "Stage-6 page or standalone configurator URL.",
                )
            )


def _router_mounts(tree: ast.AST) -> set[str]:
    mounted: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "include_router" or not node.args:
            continue
        argument = node.args[0]
        if (
            isinstance(argument, ast.Attribute)
            and argument.attr == "router"
            and isinstance(argument.value, ast.Name)
        ):
            mounted.add(argument.value.id)
    return mounted


def _imported_names(tree: ast.AST) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.asname or alias.name.rsplit(".", 1)[-1] for alias in node.names)
    return imported


def _check_fastapi_routers(root: Path, findings: list[Finding]) -> None:
    for relative in RETIRED_SERVER_FILES:
        if (root / relative).is_file():
            findings.append(
                Finding(
                    "retired-hardware-backend-present",
                    relative.as_posix(),
                    1,
                    "The superseded Stage-6 backend module was restored; "
                    "HardwareCatalogV2 and HardwareConfigurationV2 are the "
                    "only production authoring services.",
                )
            )

    source = _required_file(root, APP_FILE, findings)
    if source is None:
        return
    try:
        tree = ast.parse(source, filename=APP_FILE.as_posix())
    except SyntaxError as exc:
        findings.append(
            Finding(
                "malformed-fastapi-app",
                APP_FILE.as_posix(),
                exc.lineno or 1,
                f"Cannot inspect FastAPI router contract: {exc.msg}.",
            )
        )
        return

    imported = _imported_names(tree)
    mounted = _router_mounts(tree)
    for router_name in ("hardware_catalog_v2", "hardware_configurations"):
        if router_name not in imported or router_name not in mounted:
            findings.append(
                Finding(
                    "canonical-router-missing",
                    APP_FILE.as_posix(),
                    1,
                    f"FastAPI must import and include {router_name}.router.",
                )
            )
    for router_name in ("hw_catalog", "hw_build", "hardware", "components"):
        if router_name in mounted:
            findings.append(
                Finding(
                    "legacy-authoring-router-mounted",
                    APP_FILE.as_posix(),
                    1,
                    f"FastAPI still includes retired {router_name}.router; remove "
                    "the duplicate Stage-6 runtime surface.",
                )
            )


def _check_catalog_cutover(root: Path, findings: list[Finding]) -> None:
    """One-time migration data must never re-enter the runtime wire."""

    for relative in (HARDWARE_CATALOG_BACKEND, HARDWARE_CATALOG_TYPES):
        source = _required_file(root, relative, findings)
        if source is None:
            continue
        clean = _strip_c_like_comments(source)
        match = _RUNTIME_CATALOG_ALIAS.search(clean)
        if match is not None:
            findings.append(
                Finding(
                    "runtime-catalog-alias-restored",
                    relative.as_posix(),
                    _line_number(source, match.start()),
                    "Phase 11 removed one-time migration aliases from the "
                    "runtime HardwareCatalogV2 contract; keep migration "
                    "evidence archival and rebuild stale configurations.",
                )
            )


def _check_durable_authority_chain(root: Path, findings: list[Finding]) -> None:
    """Guard the lifecycle, HAL evidence, approval, and flash authority seams."""

    contracts: tuple[tuple[Path, tuple[str, ...], str], ...] = (
        (
            HARDWARE_CONFIGURATION_BACKEND,
            (
                "supersedes_configuration_id",
                "include_archived",
                '"/{configuration_id}/revisions"',
                "archive_hardware_configuration",
                "configuration_signed_and_frozen",
                "has_real_hal_evidence",
                "capture_real_hal_evidence",
                "probe_channel_ids=list(probe_plan.channel_ids)",
                "_sha256(_model_dict(evidence[kind]))",
                "verify_hardware_configuration_authority",
            ),
            "hardware lifecycle/HAL evidence authority",
        ),
        (
            APPROVAL_BACKEND,
            (
                "_check_hardware_signable",
                "verify_hardware_configuration_authority",
                "signed_hash",
            ),
            "Stage-6 approval authority",
        ),
        (
            AUDIT_BACKEND,
            ("find_verified_approval", "find_verified_burn_commit"),
            "durable signed approval lookup",
        ),
    )
    for relative, required_tokens, label in contracts:
        source = _required_file(root, relative, findings)
        if source is None:
            continue
        clean = _strip_c_like_comments(source)
        missing = [token for token in required_tokens if token not in clean]
        if missing:
            findings.append(
                Finding(
                    "hardware-authority-chain-missing",
                    relative.as_posix(),
                    1,
                    f"Missing {label} hooks: " + ", ".join(missing) + ".",
                )
            )


def _check_firmware_materializer(root: Path, findings: list[Finding]) -> None:
    source = _required_file(root, FIRMWARE_CMAKE, findings)
    if source is None:
        return
    clean = re.sub(r"(?m)#.*$", "", source)
    required_patterns: tuple[tuple[str, str], ...] = (
        (r"set\s*\(\s*JIHAD_HARDWARE_CONFIG_SOURCE\b", "cache input"),
        (
            r"add_library\s*\(\s*jihad_hardware_configuration_runtime\s+STATIC"
            r"[^)]*hardware_configuration_runtime\.cpp[^)]*\)",
            "runtime consumer library",
        ),
        (r"if\s*\(\s*JIHAD_HARDWARE_CONFIG_SOURCE\s*\)", "fail-closed branch"),
        (
            r"target_sources\s*\(\s*jihad_hardware_configuration_runtime\b[^)]*"
            r"_hardware_config_source[^)]*\)",
            "generated source attachment",
        ),
        (
            r"target_compile_definitions\s*\(\s*"
            r"jihad_hardware_configuration_runtime\b[^)]*"
            r"JIHAD_HAS_HARDWARE_CONFIGURATION\s*=\s*1",
            "runtime compile definition",
        ),
        (
            r"target_link_libraries\s*\(\s*jihad_firmware\b[^)]*"
            r"jihad_hardware_configuration_runtime",
            "firmware runtime link",
        ),
        (r"jihad_hardware_configuration_manifest\b", "linker retention symbol"),
    )
    missing = [label for pattern, label in required_patterns if not re.search(pattern, clean)]
    if missing:
        findings.append(
            Finding(
                "firmware-materializer-hook-missing",
                FIRMWARE_CMAKE.as_posix(),
                1,
                "Firmware CMake is missing: " + ", ".join(missing) + ".",
            )
        )


def _check_bsp_runtime_consumers(root: Path, findings: list[Finding]) -> None:
    for relative, required_pairs in BSP_RUNTIME_CONSUMERS.items():
        source = _required_file(root, relative, findings)
        if source is None:
            continue
        clean = _strip_c_like_comments(source)
        missing: list[str] = []
        for token in (
            "active_hardware_configuration_selection",
            "resolve_hardware_configuration",
            "HardwareConfigurationAssignmentSpec",
            "match_assignment",
            "copy_component_instance_id",
            "hardware-assignment-mismatch",
        ):
            if token not in clean:
                missing.append(token)
        for driver_id, endpoint_id in required_pairs:
            if driver_id not in clean or endpoint_id not in clean:
                missing.append(f"{driver_id} + {endpoint_id}")
        if missing:
            findings.append(
                Finding(
                    "bsp-runtime-selection-missing",
                    relative.as_posix(),
                    1,
                    "BSP driver initialization is not bound to the complete "
                    "generated manifest selection contract: "
                    + ", ".join(missing)
                    + ".",
                )
            )


def _check_typed_assignment_abi(root: Path, findings: list[Finding]) -> None:
    contracts = (
        (
            FIRMWARE_RUNTIME_HEADER,
            (
                "HardwareConfigurationAssignmentView",
                "HardwareConfigurationAssignmentTable",
                "HardwareConfigurationAssignmentSpec",
                "assignment_for_endpoint",
                "match_assignment",
                "pin_aliases",
                "address_or_node",
                "application_protocol_id",
                "component_instance_id",
                "copy_component_instance_id",
            ),
        ),
        (
            FIRMWARE_RUNTIME_SOURCE,
            (
                "validate_assignments",
                "valid_assignment_address",
                "AssignmentSetMismatch",
                "find_assignment",
                "match_assignment",
                "copy_component_instance_id",
            ),
        ),
        (
            HARDWARE_MATERIALIZER,
            (
                "_cpp_assignment_table",
                "jihad_hardware_configuration_assignments",
                "jihad_hardware_configuration_assignment_count",
            ),
        ),
    )
    for relative, required_tokens in contracts:
        source = _required_file(root, relative, findings)
        if source is None:
            continue
        missing = [token for token in required_tokens if token not in source]
        if missing:
            findings.append(
                Finding(
                    "firmware-assignment-abi-missing",
                    relative.as_posix(),
                    1,
                    "Generated firmware ABI is missing typed assignment "
                    "tuple fields/consumers: " + ", ".join(missing) + ".",
                )
            )

    test_contracts = (
        (
            FIRMWARE_RUNTIME_TEST,
            (
                "DriverAndEndpointSetsCannotForgeTuplePairing",
                "BusProtocolAddressAndPinsMustMatchBspTuple",
                "InvalidAssignmentAddressFailsClosed",
            ),
        ),
        *(
            (
                path,
                (
                    "AuthoredTuple",
                    "hardware-assignment-mismatch",
                    "configuration_error",
                ),
            )
            for path in BSP_RUNTIME_TESTS
        ),
    )
    for relative, required_tokens in test_contracts:
        source = _required_file(root, relative, findings)
        if source is None:
            continue
        missing = [token for token in required_tokens if token not in source]
        if missing:
            findings.append(
                Finding(
                    "firmware-assignment-influence-test-missing",
                    relative.as_posix(),
                    1,
                    "Firmware assignment A/B influence coverage is missing: "
                    + ", ".join(missing)
                    + ".",
                )
            )


def inspect_repo(root: Path = REPO_ROOT) -> list[Finding]:
    """Inspect ``root`` and return all violations in deterministic order."""

    root = root.resolve()
    findings: list[Finding] = []
    _check_routes_and_components(root, findings)
    _check_web_legacy_consumers(root, findings)
    _check_e2e_cutover(root, findings)
    _check_fastapi_routers(root, findings)
    _check_catalog_cutover(root, findings)
    _check_durable_authority_chain(root, findings)
    _check_firmware_materializer(root, findings)
    _check_typed_assignment_abi(root, findings)
    _check_bsp_runtime_consumers(root, findings)
    return sorted(set(findings))


def _render_text(findings: Sequence[Finding]) -> str:
    if not findings:
        return "Hardware Configurator unification gate: PASS (0 violations)"
    lines = [
        f"Hardware Configurator unification gate: FAIL ({len(findings)} violation(s))"
    ]
    lines.extend(
        f"  {finding.path}:{finding.line}: [{finding.code}] {finding.message}"
        for finding in findings
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on violations")
    mode.add_argument(
        "--report", action="store_true", help="print violations but always exit zero"
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="repository root (primarily for isolated gate tests)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    findings = inspect_repo(args.root)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not findings,
                    "violation_count": len(findings),
                    "findings": [asdict(finding) for finding in findings],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(_render_text(findings))
    if args.report:
        return 0
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
