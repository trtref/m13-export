"""J-STAGE3-CONSISTENCY.G8 — GNC readiness checklist contract tests.

The canonical readiness section list lives in TWO places:

  * `web/src/stores/useGncStore.ts::GNC_READINESS_SECTIONS` (UI checklist)
  * `py_glue/m13_py/server/gnc_config.py::_GNC_READINESS_SECTIONS` (persist)

Pre-G8 the two were hand-maintained as parallel string tuples + an
`&& chain` in `useGncStore.isReady` + an inline tuple in `is_ready()` —
4 places that had to stay in sync, and didn't (seeker shipped with
J-ARCH-SEEKER-MOVE without joining either side; autothrottle is UI-only).

G8 closes the drift via:

  1. A canonical constant on each side.
  2. The CI gate `tools/check_gnc_readiness_parity.py` that asserts the
     section keys MATCH (after filtering `kind: ui-only` from the TS side,
     since the server never sees `autothrottle` — it is stripped from the
     validate POST body in `stripNavigationRunWireFields`).
  3. These tests, which lock the seeker / autothrottle gap behaviour and
     the parity contract from the Python perspective.

@req SR-DSN-SANDBOX-WARN-004 SR-GNC-READINESS-001 Rule #14 Rule #29
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[2]

from m13_py.server.app import create_app
from m13_py.server.gnc_config import (
    GncConfig,
    GncDiscreteCommandsConfig,
    NavigationConfig,
    GuidanceConfig,
    ControlConfig,
    ControlGains,
    AllocationConfig,
    SeekerSection,
    default_sensors,
    default_navigation_ekf15,
)


# Helper — build a "full" GncConfig with every required section populated
# so the readiness gate returns ready by default; individual tests then
# null-out / re-add sections to exercise gaps.
def _full_config(**overrides) -> GncConfig:
    base = {
        "sensors": default_sensors(),
        "navigation": default_navigation_ekf15(),
        "guidance": GuidanceConfig(
            per_phase={"boost": "pitch-program", "coast": "lambert", "terminal": "pn"},
            pn_gain=4.0,
        ),
        "control": ControlConfig(
            backend="pid-cascade",
            gains=ControlGains(kp=1.0, ki=0.1, kd=0.05),
        ),
        "allocation": AllocationConfig(backend="fins"),
        "discrete_commands": GncDiscreteCommandsConfig(),
    }
    base.update(overrides)
    return GncConfig(**base)


# ---------------------------------------------------------------------------
# 1. The always-required sections still gate readiness
# ---------------------------------------------------------------------------


class TestUnconditionalSections:
    def test_full_default_is_ready(self) -> None:
        cfg = _full_config()
        assert cfg.is_ready() is True
        assert cfg.readiness_gaps() == []

    @pytest.mark.parametrize(
        "missing", [
            "sensors",
            "navigation",
            "guidance",
            "control",
            "allocation",
            "discrete_commands",
        ]
    )
    def test_each_unconditional_gap_blocks_readiness(self, missing: str) -> None:
        cfg = _full_config(**{missing: None})
        assert cfg.is_ready() is False
        assert missing in cfg.readiness_gaps()
        # No other unrelated section should appear as a gap.
        for other in (
            "sensors",
            "navigation",
            "guidance",
            "control",
            "allocation",
            "discrete_commands",
        ):
            if other != missing:
                assert other not in cfg.readiness_gaps()

    def test_fused_reserve_does_not_require_inert_separated_stack(self) -> None:
        cfg = _full_config(
            gncMode="fused-reserve",
            guidance=None,
            control=None,
            allocation=None,
        )
        assert cfg.is_ready() is True
        assert cfg.readiness_gaps() == []


# ---------------------------------------------------------------------------
# 2. Seeker conditional: enabled=True + config=None ⇒ gap; otherwise ⇒ ready
# ---------------------------------------------------------------------------


class TestSeekerConditional:
    def test_seeker_absent_is_ready(self) -> None:
        """Pre-G8 baseline — every full config without a seeker is ready
        (the most common case: ballistic / artillery / sounding rocket)."""
        cfg = _full_config()
        assert cfg.seeker is None
        assert cfg.is_ready() is True
        assert "seeker" not in cfg.readiness_gaps()

    def test_seeker_disabled_is_ready(self) -> None:
        """An EXPLICIT seeker=disabled (operator authored then turned off)
        is treated the same as absent — no gap."""
        cfg = _full_config(seeker=SeekerSection(enabled=False, config=None))
        assert cfg.is_ready() is True
        assert "seeker" not in cfg.readiness_gaps()

    def test_seeker_enabled_without_config_is_a_gap(self) -> None:
        """G8 founding case — the operator toggled seeker on but never
        authored the config; the run will 422 on submit. Surface as a
        readiness gap so Page 3.7 can refuse the sign-off."""
        cfg = _full_config(seeker=SeekerSection(enabled=True, config=None))
        assert cfg.is_ready() is False
        assert "seeker" in cfg.readiness_gaps()

    def test_seeker_enabled_with_config_is_ready(self) -> None:
        cfg = _full_config(
            seeker=SeekerSection(
                enabled=True,
                config={"mode": "passive_ir", "fov_deg": 5.0},
            ),
        )
        assert cfg.is_ready() is True
        assert "seeker" not in cfg.readiness_gaps()

    def test_seeker_gap_is_independent_of_other_sections(self) -> None:
        """If the operator has BOTH a seeker gap AND a missing control,
        readiness lists BOTH (the wizard renders one row per gap)."""
        cfg = _full_config(
            control=None,
            seeker=SeekerSection(enabled=True, config=None),
        )
        assert cfg.is_ready() is False
        gaps = cfg.readiness_gaps()
        assert "control" in gaps
        assert "seeker" in gaps


# ---------------------------------------------------------------------------
# 3. The canonical constant + parity-with-TS contract
# ---------------------------------------------------------------------------


class TestCanonicalSectionList:
    def test_section_list_exposes_seven_server_sections(self) -> None:
        """Lock the count + the order: any future addition (or accidental
        deletion) flips this test, forcing the parity gate to be re-run.

        The 7 sections mirror the TS `GNC_READINESS_SECTIONS` entries with
        `kind: 'server'`. The TS-side `autothrottle` (kind: 'ui-only') is
        deliberately absent here because it is stripped from the validate
        POST body in `stripNavigationRunWireFields` (server never sees it)."""
        keys = [k for k, _ in GncConfig._GNC_READINESS_SECTIONS]
        assert keys == [
            "sensors",
            "navigation",
            "guidance",
            "control",
            "allocation",
            "discrete_commands",
            "seeker",
        ]

    def test_each_entry_is_attr_plus_callable(self) -> None:
        for key, gap_fn in GncConfig._GNC_READINESS_SECTIONS:
            assert isinstance(key, str) and key
            assert callable(gap_fn)
            # The gap_fn must be safe to call on a brand-new full config —
            # never raises, returns bool (lambdas above are pure predicates).
            full = _full_config()
            result = gap_fn(full)
            assert isinstance(result, bool)


# ---------------------------------------------------------------------------
# 4. Wire-level — /api/gnc-config/validate honours the new gaps end-to-end
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _draft_payload(**overrides) -> dict:
    """Minimal valid draft body that the /api/gnc-config/validate accepts."""
    base = {
        "sensors": {
            "perPhase": {
                "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
                "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
                "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
            },
            "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
        },
        "navigation": {
            "backend": "ekf15",
            "q": [1e-4] * 15,
            "r": [1e-2] * 6,
        },
        "guidance": {
            "perPhase": {
                "boost": "pitch-program", "coast": "lambert", "terminal": "pn",
            },
            "pnGain": 4.0,
        },
        "control": {
            "backend": "pid-cascade",
            "gains": {"kp": 1.0, "ki": 0.1, "kd": 0.05},
        },
        "allocation": {"backend": "fins"},
    }
    base.update(overrides)
    return base


def test_validate_endpoint_full_default_is_ready(client: TestClient) -> None:
    """Sanity baseline — full draft ⇒ readiness.isReady == True."""
    r = client.post("/api/gnc-config/validate", json=_draft_payload())
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["readiness"]["isReady"] is True
    assert body["readiness"]["gaps"] == []


def test_validate_endpoint_fused_reserve_ignores_separated_stack(
    client: TestClient,
) -> None:
    r = client.post(
        "/api/gnc-config/validate",
        json=_draft_payload(
            gncMode="fused-reserve",
            guidance=None,
            control=None,
            allocation=None,
        ),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["readiness"] == {"isReady": True, "gaps": []}


def test_validate_endpoint_seeker_enabled_without_config_blocks_ready(
    client: TestClient,
) -> None:
    """G8 founding case at the wire level: enabling the seeker WITHOUT
    authoring its config ⇒ readiness.gaps includes 'seeker'."""
    r = client.post(
        "/api/gnc-config/validate",
        json=_draft_payload(seeker={"enabled": True, "config": None}),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True  # the draft itself parses
    assert body["readiness"]["isReady"] is False
    assert "seeker" in body["readiness"]["gaps"]


def test_validate_endpoint_seeker_enabled_with_config_is_ready(
    client: TestClient,
) -> None:
    r = client.post(
        "/api/gnc-config/validate",
        json=_draft_payload(
            seeker={
                "enabled": True,
                "config": {"mode": "passive_ir", "fov_deg": 5.0},
            },
        ),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["readiness"]["isReady"] is True
    assert "seeker" not in body["readiness"]["gaps"]


def test_validate_endpoint_seeker_disabled_is_ready(client: TestClient) -> None:
    r = client.post(
        "/api/gnc-config/validate",
        json=_draft_payload(seeker={"enabled": False, "config": None}),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["readiness"]["isReady"] is True
    assert "seeker" not in body["readiness"]["gaps"]


# ---------------------------------------------------------------------------
# 5. Parity gate runs clean on the live code
# ---------------------------------------------------------------------------


def test_parity_gate_passes_on_live_code() -> None:
    """The CI gate `tools/check_gnc_readiness_parity.py` must pass against
    the live TS + Python constants. This protects future changes from
    drifting the two lists silently."""
    import subprocess
    gate = REPO / "tools" / "check_gnc_readiness_parity.py"
    if not gate.exists():
        pytest.skip("parity gate not yet present; will be added in J-STAGE3-CONSISTENCY.G8")
    proc = subprocess.run(
        [sys.executable, str(gate)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, (
        f"parity gate failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
