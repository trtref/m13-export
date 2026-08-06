"""Stage-6 hardware API hard-cutover contract.

The historical probe router is intentionally no longer mounted.  Physical
evidence now belongs to the exact HardwareConfigurationV2 identity and the
canonical catalog is the only ``/api/hardware`` read surface.
"""

from m13_py.server.app import create_app


_RETIRED_PATHS = {
    "/api/hardware/inventory/probe",
    "/api/hardware/wiring/probe",
    "/api/hardware/calibrate",
    "/api/hardware/actuator/sweep",
    "/api/hardware/power",
    "/api/hardware/power/analyze",
    "/api/hardware/comms",
}


def _route_paths() -> set[str]:
    return {route.path for route in create_app().routes}


def test_canonical_hardware_surfaces_are_mounted() -> None:
    paths = _route_paths()
    assert "/api/hardware/catalog" in paths
    assert "/api/hardware-configurations" in paths
    assert "/api/hardware-configurations/{configuration_id}/evidence" in paths


def test_legacy_probe_surfaces_are_not_mounted() -> None:
    paths = _route_paths()
    assert _RETIRED_PATHS.isdisjoint(paths)


def test_parallel_component_and_hw_catalog_apis_are_not_mounted() -> None:
    paths = _route_paths()
    assert not any(path == "/api/components" or path.startswith("/api/components/") for path in paths)
    assert not any(path == "/api/hw" or path.startswith("/api/hw/") for path in paths)
