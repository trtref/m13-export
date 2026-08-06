"""R7.4.2 — Algorithm capability manifest tests.

Six properties this suite enforces on the ``required_capabilities`` field
added to every ``<algo>.deps.yaml`` under ``core_cpp/src/``:

  1. **Presence** — every manifest has a ``required_capabilities`` key.
  2. **Type** — the value is always a list.
  3. **Non-trivial** — every algorithm declares at least one capability.
  4. **UKF15 large_stack** — UKF15 specifically requires ``large_stack``.
  5. **Pyro minimal** — pyro_arming needs only ``timer_1khz``.
  6. **Vocabulary** — all values come from the known capability set.

@req SR-ALGO-CAPABILITIES-001
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOT = REPO_ROOT / "core_cpp" / "src"

KNOWN_CAPABILITIES = frozenset({
    "fp64",
    "eigen_dense",
    "eigen_decomposition",
    "eigen_sparse",
    "timer_1khz",
    "heap_alloc",
    "large_stack",
    # Host-only runtime capabilities — required by design_only / mission /
    # dynamics modules that are excluded from the mcu flight profile
    # (the ARM flight binary builds with -fno-exceptions, no heap-growing
    # containers in the hot path; these tokens mark modules that cannot ship
    # to mcu and run only on linux / accelerated targets or design-time).
    "exceptions",
    "std_vector",
})


def _load_all_manifests() -> list[dict]:
    manifests = []
    for p in sorted(SCAN_ROOT.rglob("*.deps.yaml")):
        with open(p) as f:
            manifests.append(yaml.safe_load(f))
    return manifests


@pytest.fixture(scope="module")
def manifests() -> list[dict]:
    return _load_all_manifests()


@pytest.fixture(scope="module")
def manifest_by_id(manifests) -> dict[str, dict]:
    return {m["algorithm"]: m for m in manifests}


def test_all_manifests_have_required_capabilities(manifests):
    for m in manifests:
        assert "required_capabilities" in m, (
            f"{m['algorithm']} missing required_capabilities"
        )


def test_capabilities_are_lists(manifests):
    for m in manifests:
        caps = m["required_capabilities"]
        assert isinstance(caps, list), (
            f"{m['algorithm']}: required_capabilities is {type(caps).__name__}, expected list"
        )


def test_all_have_fp64_or_timer(manifests):
    for m in manifests:
        caps = set(m["required_capabilities"])
        assert caps & {"fp64", "timer_1khz"}, (
            f"{m['algorithm']} has neither fp64 nor timer_1khz"
        )


def test_ukf15_requires_large_stack(manifest_by_id):
    ukf = manifest_by_id["ukf15"]
    assert "large_stack" in ukf["required_capabilities"]


def test_pyro_minimal_capabilities(manifest_by_id):
    pyro = manifest_by_id["pyro_arming"]
    assert pyro["required_capabilities"] == ["timer_1khz"]


def test_no_unknown_capabilities(manifests):
    for m in manifests:
        for cap in m["required_capabilities"]:
            assert cap in KNOWN_CAPABILITIES, (
                f"{m['algorithm']}: unknown capability '{cap}'"
            )
