"""Rule #59 tests for the Hardware Configurator unification CI gate."""

from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from check_hardware_configurator_unification import (  # noqa: E402
    Finding,
    inspect_repo,
    main,
)


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_compliant_repo(root: Path) -> None:
    _write(
        root,
        "web/src/router/index.ts",
        """
const routes = [
  {
    path: "/stage/hardware",
    children: [
      {
        path: "configurator",
        name: "stage.hardware.configurator",
        component: () => import("@/views/stage6/HardwareConfiguratorView.vue"),
      },
    ],
  },
]
""",
    )
    _write(
        root,
        "web/src/views/stage6/HardwareConfiguratorView.vue",
        "<template><main>hardware</main></template>\n",
    )
    _write(
        root,
        "web/src/stores/useHardwareStore.ts",
        "export const useHardwareStore = () => ({\n"
        "  calibrationProjection, captureEvidence, recordHardwareEvidence,\n"
        "  createConfigurationRevision, archiveConfiguration,\n"
        "})\n",
    )
    _write(
        root,
        "web/src/api/hardwareConfigurations.ts",
        "export const catalogPath = '/hardware/catalog'\n"
        "export function createHardwareConfigurationRevision() {}\n"
        "export function archiveHardwareConfiguration() {}\n"
        "export function recordHardwareEvidence() {}\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/app.py",
        """
from . import hardware_catalog_v2, hardware_configurations

def create_app(app):
    app.include_router(hardware_catalog_v2.router)
    app.include_router(hardware_configurations.router)
    return app
""",
    )
    _write(
        root,
        "py_glue/m13_py/server/hardware_configurations.py",
        '''
supersedes_configuration_id = None
include_archived = False
revision_route = "/{configuration_id}/revisions"
configuration_signed_and_frozen = True
def archive_hardware_configuration(): pass
def has_real_hal_evidence(): pass
def capture_real_hal_evidence(): pass
def evidence_hash(evidence, kind):
    probe_channel_ids=list(probe_plan.channel_ids)
    return _sha256(_model_dict(evidence[kind]))
def verify_hardware_configuration_authority(): pass
''',
    )
    _write(
        root,
        "py_glue/m13_py/server/hardware_catalog_v2.py",
        "class HardwareCatalogV2: pass\n",
    )
    _write(
        root,
        "web/src/types/hardwareConfiguration.ts",
        "export interface HardwareCatalogV2 { snapshot_sha256: string }\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/approvals.py",
        '''
def _check_hardware_signable():
    verify_hardware_configuration_authority()
    return signed_hash
''',
    )
    _write(
        root,
        "py_glue/m13_py/server/audit.py",
        "def find_verified_approval(): pass\n"
        "def find_verified_burn_commit(): pass\n",
    )
    _write(
        root,
        "embedded/firmware/CMakeLists.txt",
        """
set(JIHAD_HARDWARE_CONFIG_SOURCE "" CACHE FILEPATH "generated source")
add_library(jihad_hardware_configuration_runtime STATIC
  hardware_configuration_runtime.cpp)
add_executable(jihad_firmware main.cpp)
if(JIHAD_HARDWARE_CONFIG_SOURCE)
  set(_hardware_config_source "${JIHAD_HARDWARE_CONFIG_SOURCE}")
  target_sources(jihad_hardware_configuration_runtime
    PRIVATE "${_hardware_config_source}")
  target_compile_definitions(jihad_hardware_configuration_runtime PRIVATE
    JIHAD_HAS_HARDWARE_CONFIGURATION=1)
  target_link_options(jihad_firmware PRIVATE
    "-Wl,--undefined=jihad_hardware_configuration_manifest")
endif()
target_link_libraries(jihad_firmware PRIVATE
  jihad_hardware_configuration_runtime)
""",
    )
    _write(
        root,
        "embedded/firmware/hardware_configuration_runtime.hpp",
        """
struct HardwareConfigurationAssignmentView {
  const char* component_instance_id;
  const char* address_or_node;
  const char* application_protocol_id;
  StringTable pin_aliases;
};
struct HardwareConfigurationAssignmentTable {};
struct HardwareConfigurationAssignmentSpec {};
const HardwareConfigurationAssignmentView* assignment_for_endpoint();
bool copy_component_instance_id();
int match_assignment();
""",
    )
    _write(
        root,
        "embedded/firmware/hardware_configuration_runtime.cpp",
        """
void validate_assignments() { valid_assignment_address(); }
void valid_assignment_address() {}
void find_assignment() { AssignmentSetMismatch; }
void copy_component_instance_id() {}
void match_assignment() {}
""",
    )
    _write(
        root,
        "embedded/tests/test_hardware_configuration_runtime.cpp",
        """
TEST(DriverAndEndpointSetsCannotForgeTuplePairing) {}
TEST(BusProtocolAddressAndPinsMustMatchBspTuple) {}
TEST(InvalidAssignmentAddressFailsClosed) {}
""",
    )
    _write(
        root,
        "py_glue/m13_py/server/hardware_materializer.py",
        """
def _cpp_assignment_table():
    return (
        "jihad_hardware_configuration_assignments "
        "jihad_hardware_configuration_assignment_count"
    )
""",
    )
    bsp_pairs = {
        "embedded/boards/pixhawk-6x/sensor_buses_init.cpp": (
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
        "embedded/boards/micoair-h743/sensor_buses_init.cpp": (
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
        "embedded/boards/badr3-h753/sensor_buses_init.cpp": (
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
    for path, pairs in bsp_pairs.items():
        literals = "\n".join(
            f'consume("{driver_id}", "{endpoint_id}");'
            for driver_id, endpoint_id in pairs
        )
        _write(
            root,
            path,
            "auto selection = active_hardware_configuration_selection();\n"
            "auto checked = resolve_hardware_configuration();\n"
            "HardwareConfigurationAssignmentSpec spec;\n"
            "selection.match_assignment(spec);\n"
            "selection.copy_component_instance_id();\n"
            'fail_reason = "hardware-assignment-mismatch";\n'
            + literals
            + "\n",
        )
    for path in (
        "embedded/boards/pixhawk-6x/tests/test_sensor_buses_wire.cpp",
        "embedded/boards/micoair-h743/tests/test_micoair_sensor_buses_wire.cpp",
        "embedded/boards/badr3-h753/tests/test_badr3_sensor_buses_wire.cpp",
    ):
        _write(
            root,
            path,
            "TEST(AuthoredTuple) {\n"
            '  fail_reason = "hardware-assignment-mismatch";\n'
            "  configuration_error = true;\n"
            "}\n",
        )
def _codes(root: Path) -> set[str]:
    return {finding.code for finding in inspect_repo(root)}


def test_positive_unified_repository_passes(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    assert inspect_repo(tmp_path) == []


def test_negative_canonical_route_must_mount_stage6_directly(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    router = tmp_path / "web/src/router/index.ts"
    router.write_text(
        router.read_text(encoding="utf-8").replace(
            "@/views/stage6/HardwareConfiguratorView.vue",
            "@/views/hardware/HardwareConfiguratorView.vue",
        ),
        encoding="utf-8",
    )
    assert "canonical-route-not-direct" in _codes(tmp_path)
    assert "duplicate-configurator-route" in _codes(tmp_path)


def test_negative_duplicate_component_and_mount_are_detected(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/src/views/hardware/HardwareConfiguratorView.vue",
        "<template><main>duplicate</main></template>\n",
    )
    router = tmp_path / "web/src/router/index.ts"
    router.write_text(
        router.read_text(encoding="utf-8")
        + '\nconst duplicate = { path: "/duplicate-hardware", '
        + 'component: () => import("@/views/hardware/HardwareConfiguratorView.vue") }\n',
        encoding="utf-8",
    )
    codes = _codes(tmp_path)
    assert "duplicate-configurator-component" in codes
    assert "duplicate-configurator-route" in codes


def test_negative_legacy_store_definition_and_import_are_detected(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/src/stores/useHwConfiguratorStore.ts",
        "export const useHwConfiguratorStore = defineStore('legacy', () => ({}))\n",
    )
    _write(
        tmp_path,
        "web/src/views/stage6/Consumer.vue",
        "import { useHwConfiguratorStore } from '@/stores/useHwConfiguratorStore'\n",
    )
    findings = inspect_repo(tmp_path)
    paths = {finding.path for finding in findings if finding.code == "legacy-configurator-store"}
    assert paths == {
        "web/src/stores/useHwConfiguratorStore.ts",
        "web/src/views/stage6/Consumer.vue",
    }


def test_negative_legacy_hw_api_import_and_call_are_detected(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/src/api/hwCatalog.ts",
        "export const load = () => api.get('/hw/catalog')\n",
    )
    _write(
        tmp_path,
        "web/src/views/stage6/LegacyBuild.vue",
        "import { load } from '@/api/hwCatalog'\n",
    )
    paths = {
        finding.path
        for finding in inspect_repo(tmp_path)
        if finding.code == "legacy-hardware-api-client"
    }
    assert paths == {"web/src/api/hwCatalog.ts", "web/src/views/stage6/LegacyBuild.vue"}


def test_negative_every_retired_api_family_is_detected_in_production(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    endpoints = (
        "/api/hw/build",
        "/api/components/board-protocols",
        "/api/hardware/inventory/probe",
        "/api/hardware/wiring/probe",
        "/api/hardware/calibrate",
        "/api/hardware/actuator/sweep",
        "/api/hardware/power/analyze",
        "/api/hardware/comms",
    )
    expected_paths = set()
    for index, endpoint in enumerate(endpoints):
        relative = f"web/src/clients/retiredHardware{index}.ts"
        expected_paths.add(relative)
        _write(
            tmp_path,
            relative,
            f"export const endpoint = {endpoint!r}\n",
        )

    paths = {
        finding.path
        for finding in inspect_repo(tmp_path)
        if finding.code == "legacy-hardware-api-client"
    }
    assert paths == expected_paths


def test_component_import_paths_are_not_mistaken_for_api_endpoints(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/src/views/Workspace.vue",
        "import Panel from '@/components/hardware/Panel.vue'\n",
    )

    assert "legacy-hardware-api-client" not in _codes(tmp_path)


def test_negative_absolute_retired_api_url_is_detected_in_e2e(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/e2e/legacy-hardware.spec.ts",
        'await request.post("http://127.0.0.1:8000/api/hw/build")\n',
    )
    findings = [
        finding
        for finding in inspect_repo(tmp_path)
        if finding.code == "legacy-hardware-api-e2e-client"
    ]
    assert len(findings) == 1
    assert findings[0].path == "web/e2e/legacy-hardware.spec.ts"


def test_calibration_404_e2e_allowlist_is_exact_and_endpoint_scoped(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    relative = "web/e2e/calibration_wire_end_to_end.spec.ts"
    _write(
        tmp_path,
        relative,
        'const response = await request.post('
        '"http://127.0.0.1:8000/api/hardware/calibrate")\n'
        "expect(response.status()).toBe(404)\n",
    )
    assert "legacy-hardware-api-e2e-client" not in _codes(tmp_path)

    path = tmp_path / relative
    path.write_text(
        path.read_text(encoding="utf-8")
        + 'await request.get("http://127.0.0.1:8000/api/hardware/power")\n',
        encoding="utf-8",
    )
    assert "legacy-hardware-api-e2e-client" in _codes(tmp_path)


def test_retired_backend_modules_are_rejected_while_404_tests_are_allowed(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "py_glue/m13_py/server/hardware.py",
        'router = APIRouter(prefix="/api/hardware")\n',
    )
    _write(
        tmp_path,
        "py_glue/m13_py/server/components.py",
        'router = APIRouter(prefix="/api/components")\n',
    )
    _write(
        tmp_path,
        "py_glue/m13_py/server/build_flags.py",
        "def boot_synthetic_allowed(): return True\n",
    )
    _write(
        tmp_path,
        "py_glue/m13_py/server/hw_build.py",
        'router = APIRouter(prefix="/api/hw")\n',
    )
    _write(
        tmp_path,
        "py_glue/tests/test_hardware_cutover.py",
        'assert client.get("/api/components/categories").status_code == 404\n',
    )
    findings = inspect_repo(tmp_path)
    codes = {finding.code for finding in findings}
    retired_paths = {
        finding.path
        for finding in findings
        if finding.code == "retired-hardware-backend-present"
    }
    assert retired_paths == {
        "py_glue/m13_py/server/hardware.py",
        "py_glue/m13_py/server/components.py",
        "py_glue/m13_py/server/build_flags.py",
    }
    assert "legacy-hardware-api-client" not in codes
    assert "legacy-hardware-api-e2e-client" not in codes


def test_negative_retired_stage6_urls_are_detected_in_e2e_inventory(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/e2e/sweep.spec.ts",
        'await page.goto("/stage/hardware/review")\n',
    )
    _write(
        tmp_path,
        "web/e2e/README.md",
        "| hardware | /stage/hardware/inventory |\n",
    )
    paths = {
        finding.path
        for finding in inspect_repo(tmp_path)
        if finding.code == "retired-stage6-e2e-route"
    }
    assert paths == {"web/e2e/sweep.spec.ts", "web/e2e/README.md"}


def test_negative_retired_route_page_and_local_draft_are_detected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    router = tmp_path / "web/src/router/index.ts"
    router.write_text(
        router.read_text(encoding="utf-8")
        + '\nconst retired = { path: "wiring", redirect: "/stage/hardware/configurator" }\n',
        encoding="utf-8",
    )
    _write(
        tmp_path,
        "web/src/views/stage6/Page62Wiring.vue",
        "<script setup lang='ts'>const key = 'jihad.hardware.draft.v1'</script>\n",
    )
    codes = _codes(tmp_path)
    assert "retired-hardware-route-present" in codes
    assert "retired-stage6-file-present" in codes
    assert "legacy-hardware-draft" in codes


def test_negative_durable_store_evidence_and_lifecycle_hooks_are_detected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "web/src/stores/useHardwareStore.ts",
        "export const useHardwareStore = () => ({ localStorage })\n",
    )
    _write(
        tmp_path,
        "py_glue/m13_py/server/hardware_configurations.py",
        "def verify_hardware_configuration_authority(): pass\n",
    )
    codes = _codes(tmp_path)
    assert "durable-stage6-store-contract-missing" in codes
    assert "hardware-authority-chain-missing" in codes


def test_cross_tab_local_storage_beacon_is_not_browser_authoring_truth(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    store = tmp_path / "web/src/stores/useHardwareStore.ts"
    store.write_text(
        store.read_text(encoding="utf-8")
        + "\nconst crossTabChannelName = 'jihad.hardware-configuration.v2'\n"
        + "localStorage.setItem(crossTabChannelName, JSON.stringify({ "
        + "configurationId, nonce }))\n",
        encoding="utf-8",
    )
    assert "durable-stage6-store-contract-missing" not in _codes(tmp_path)


def test_local_storage_configuration_payload_is_still_rejected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    store = tmp_path / "web/src/stores/useHardwareStore.ts"
    store.write_text(
        store.read_text(encoding="utf-8")
        + "\nlocalStorage.setItem('hardware-config', JSON.stringify(configuration))\n",
        encoding="utf-8",
    )
    assert "durable-stage6-store-contract-missing" in _codes(tmp_path)


def test_allow_list_redirects_tests_fixtures_and_generated_files(tmp_path: Path) -> None:
    """Explicit exemptions cannot become production false positives."""

    _write_compliant_repo(tmp_path)
    retired = "import { useHwConfiguratorStore } from '@/stores/useHwConfiguratorStore'\n"
    _write(tmp_path, "web/src/__tests__/migration.spec.ts", retired)
    _write(tmp_path, "web/src/fixtures/legacy.ts", "api.get('/hw/catalog')\n")
    _write(tmp_path, "web/src/types/hardware.generated.ts", retired)
    assert inspect_repo(tmp_path) == []


def test_negative_canonical_backend_router_missing(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "py_glue/m13_py/server/app.py",
        """
from . import hardware_catalog_v2
def create_app(app):
    app.include_router(hardware_catalog_v2.router)
""",
    )
    findings = [
        finding for finding in inspect_repo(tmp_path)
        if finding.code == "canonical-router-missing"
    ]
    assert len(findings) == 1
    assert "hardware_configurations.router" in findings[0].message


def test_negative_retired_hardware_routers_mounted(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    app = tmp_path / "py_glue/m13_py/server/app.py"
    app.write_text(
        app.read_text(encoding="utf-8")
        + "\napp.include_router(hw_catalog.router)\n"
        + "app.include_router(hw_build.router)\n"
        + "app.include_router(hardware.router)\n"
        + "app.include_router(components.router)\n",
        encoding="utf-8",
    )
    findings = [
        finding for finding in inspect_repo(tmp_path)
        if finding.code == "legacy-authoring-router-mounted"
    ]
    assert len(findings) == 4
    assert {"hw_catalog", "hw_build", "hardware", "components"} == {
        finding.message.split("retired ", 1)[1].split(".router", 1)[0]
        for finding in findings
    }


def test_negative_runtime_catalog_alias_is_rejected(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "py_glue/m13_py/server/hardware_catalog_v2.py",
        "class MigrationAliasV2: pass\n",
    )
    findings = [
        finding for finding in inspect_repo(tmp_path)
        if finding.code == "runtime-catalog-alias-restored"
    ]
    assert len(findings) == 1
    assert findings[0].path.endswith("hardware_catalog_v2.py")


def test_negative_firmware_materializer_hook_missing(tmp_path: Path) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "embedded/firmware/CMakeLists.txt",
        "add_executable(jihad_firmware main.cpp)\n",
    )
    findings = [
        finding for finding in inspect_repo(tmp_path)
        if finding.code == "firmware-materializer-hook-missing"
    ]
    assert len(findings) == 1
    assert "generated source attachment" in findings[0].message


def test_negative_bsp_driver_without_manifest_selection_is_detected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    path = tmp_path / "embedded/boards/pixhawk-6x/sensor_buses_init.cpp"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "selection.match_assignment(spec);", ""
        ),
        encoding="utf-8",
    )

    findings = [
        finding
        for finding in inspect_repo(tmp_path)
        if finding.code == "bsp-runtime-selection-missing"
    ]
    assert len(findings) == 1
    assert findings[0].path == (
        "embedded/boards/pixhawk-6x/sensor_buses_init.cpp"
    )
    assert "match_assignment" in findings[0].message


def test_negative_generated_abi_without_assignment_tuple_is_detected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "embedded/firmware/hardware_configuration_runtime.hpp",
        "struct HardwareConfigurationManifestView {};\n",
    )
    findings = [
        finding
        for finding in inspect_repo(tmp_path)
        if finding.code == "firmware-assignment-abi-missing"
    ]
    assert len(findings) == 1
    assert "HardwareConfigurationAssignmentView" in findings[0].message


def test_negative_bsp_without_tuple_influence_test_is_detected(
    tmp_path: Path,
) -> None:
    _write_compliant_repo(tmp_path)
    _write(
        tmp_path,
        "embedded/boards/micoair-h743/tests/test_micoair_sensor_buses_wire.cpp",
        "TEST(OnlyMembershipBytesChanged) {}\n",
    )
    findings = [
        finding
        for finding in inspect_repo(tmp_path)
        if finding.code == "firmware-assignment-influence-test-missing"
    ]
    assert len(findings) == 1
    assert findings[0].path.endswith("test_micoair_sensor_buses_wire.cpp")
    assert "AuthoredTuple" in findings[0].message


def test_edge_empty_and_malformed_repository_fail_loud(tmp_path: Path) -> None:
    findings = inspect_repo(tmp_path)
    assert findings
    assert all(isinstance(finding, Finding) for finding in findings)
    assert "required-file-missing" in {finding.code for finding in findings}

    _write_compliant_repo(tmp_path)
    _write(tmp_path, "py_glue/m13_py/server/app.py", "def broken(:\n")
    assert "malformed-fastapi-app" in _codes(tmp_path)


def test_cli_check_and_report_exit_codes(tmp_path: Path, capsys) -> None:
    _write_compliant_repo(tmp_path)
    assert main(["--check", "--root", str(tmp_path)]) == 0
    assert "PASS" in capsys.readouterr().out

    _write(tmp_path, "embedded/firmware/CMakeLists.txt", "add_executable(x main.cpp)\n")
    assert main(["--check", "--root", str(tmp_path)]) == 1
    assert "firmware-materializer-hook-missing" in capsys.readouterr().out
    assert main(["--report", "--root", str(tmp_path)]) == 0


def test_live_repo_smoke_is_deterministic() -> None:
    """The live tree may be mid-cut-over, but the gate must inspect it safely."""

    first = inspect_repo(REPO_ROOT)
    second = inspect_repo(REPO_ROOT)
    assert first == second
    assert all(isinstance(finding, Finding) for finding in first)
