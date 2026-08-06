#!/usr/bin/env python3
"""R3.15.7-ext — Twin composer uses MDB as the source of truth.

Verifies the bench/twin.py refactor:

  * ``_resolve_metadata(slot_id, driver)`` returns canonical
    ``(kind, dal, srs_refs, label)`` from MDB when ``slot_id``
    matches an MDB component.
  * Falls back to ``_kind_for(driver)`` when ``slot_id`` is *not* in MDB.
  * ``compose_twin_state()`` populates ``dal`` / ``srs_refs``
    on every TwinComponent that maps to an MDB entry.
  * The new ``ComponentKind.COMMS`` value is reachable via the telemetry
    slot (used to be UNKNOWN before the refactor).
  * MDB-sourced labels override the title-cased fallback.

Note: behaviour-preserving for existing tests — see
``test_bench_router.py`` which still passes after this refactor.

@req SR-MDB-008
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Auth env so anything that pulls in app.py still imports cleanly.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

from m13_py.mdb import COMPONENTS as MDB_COMPONENTS  # noqa: E402
from m13_py.server.bench.twin import (  # noqa: E402
    ComponentKind,
    _kind_for,
    _resolve_metadata,
    compose_twin_state,
)


# ===========================================================================
# _resolve_metadata — primary path (MDB lookup)
# ===========================================================================


class TestResolveMetadataMdbHit:
    def test_imu_primary_pulls_full_mdb_metadata(self) -> None:
        kind, dal, srs, label = _resolve_metadata(
            "imu_primary", "drivers_imu_icm42688p"
        )
        assert kind == ComponentKind.IMU
        assert dal == "A"
        assert isinstance(srs, list) and len(srs) > 0
        assert "SR-MDB-008" in srs
        assert label != "Imu Primary"  # MDB label overrides title-case fallback
        # Must equal the canonical MDB label byte-for-byte.
        assert label == MDB_COMPONENTS["imu_primary"].label

    def test_pyro_is_dal_a_without_component_rate(self) -> None:
        """Component cadence was retired from MDB by J-PIPELINE.E2E.12.2."""
        kind, dal, srs, _label = _resolve_metadata(
            "pyro", "drivers_pyro_irf7416"
        )
        assert kind == ComponentKind.PYRO
        assert dal == "A"
        assert "SR-MDB-008" in srs

    def test_telemetry_resolves_to_comms_kind(self) -> None:
        """Pre-refactor, telemetry was UNKNOWN — MDB lookup makes it COMMS."""
        kind, dal, _srs, _label = _resolve_metadata(
            "telemetry", "stm32_uart_telemetry"
        )
        assert kind == ComponentKind.COMMS
        # DAL C is what MDB.yaml currently assigns to telemetry.
        assert dal in {"C", "D"}

    def test_fts_kind_removed_from_componentkind(self) -> None:
        """Negative regression: removed legacy hardware kind stays absent."""
        assert not hasattr(ComponentKind, "FTS"), (
            "ComponentKind.FTS must remain removed — fire-and-forget tactical, "
            "see HARDWARE_MASTER_PLAN.md v1.15."
        )
        # And the "fts" string value must no longer round-trip into the enum.
        with pytest.raises(ValueError):
            ComponentKind("fts")

    @pytest.mark.parametrize("slot_id", sorted(MDB_COMPONENTS.keys()))
    def test_every_mdb_slot_returns_non_none_metadata(self, slot_id: str) -> None:
        kind, dal, srs, label = _resolve_metadata(slot_id, "")
        assert kind != ComponentKind.UNKNOWN, (
            f"{slot_id}: MDB lookup must produce a known kind"
        )
        assert dal in {"A", "B", "C", "D"}
        assert isinstance(srs, list) and len(srs) > 0
        assert label  # non-empty


# ===========================================================================
# _resolve_metadata — fallback path (legacy / non-MDB slots)
# ===========================================================================


class TestResolveMetadataFallback:
    def test_unknown_slot_falls_back_to_string_match(self) -> None:
        kind, dal, srs, label = _resolve_metadata(
            "legacy_widget", "drivers_imu_legacy"
        )
        # Driver name contains "imu" → string-match fallback yields IMU.
        assert kind == ComponentKind.IMU
        assert dal is None
        assert srs == []
        assert label == "Legacy Widget"  # title-cased fallback

    def test_completely_unknown_slot_returns_unknown_kind(self) -> None:
        kind, dal, srs, _label = _resolve_metadata(
            "alien_module", "alien_driver_xyz"
        )
        assert kind == ComponentKind.UNKNOWN
        assert dal is None
        assert srs == []


# ===========================================================================
# _kind_for — string-matching is still callable + COMMS hint added
# ===========================================================================


class TestKindForFallbackString:
    def test_telemetry_driver_string_match_now_comms(self) -> None:
        """Refactor added 'telemetry'/'lora'/'radio' → COMMS."""
        assert _kind_for("stm32_uart_telemetry") == ComponentKind.COMMS
        assert _kind_for("drivers_radio_sx1276_lora") == ComponentKind.COMMS

    def test_pre_existing_kinds_still_work(self) -> None:
        assert _kind_for("drivers_imu_icm42688p") == ComponentKind.IMU
        assert _kind_for("drivers_servo_canopen") == ComponentKind.SERVO
        assert _kind_for("drivers_pyro_irf7416") == ComponentKind.PYRO
        # "fts" driver match REMOVED 2026-05-12 — fire-and-forget tactical
        # scope, no RF uplink (HARDWARE_MASTER_PLAN.md v1.15). Negative
        # regression: an "fts"-containing legacy driver must fall through
        # to UNKNOWN (validation gate in test_bsp_components_match_mdb).
        assert _kind_for("drivers_fts_xbee_pro_900hp") == ComponentKind.UNKNOWN
        assert _kind_for("drivers_storage_sdmmc") == ComponentKind.STORAGE


# ===========================================================================
# compose_twin_state — twin output now carries MDB metadata
# ===========================================================================


class TestComposeTwinStateCarriesMdbMetadata:
    @pytest.fixture(scope="class")
    def twin(self):
        return compose_twin_state()

    def test_fc_has_mdb_metadata(self, twin) -> None:
        fc = next((c for c in twin.components if c.id == "fc"), None)
        assert fc is not None
        assert fc.dal == "A"
        assert fc.rate_hz is None
        assert isinstance(fc.srs_refs, list) and len(fc.srs_refs) > 0

    def test_imu_primary_has_mdb_metadata(self, twin) -> None:
        imu = next((c for c in twin.components if c.id == "imu_primary"), None)
        assert imu is not None
        assert imu.dal == "A"
        assert imu.rate_hz is None
        assert "SR-MDB-008" in imu.srs_refs
        assert imu.kind == "imu"  # use_enum_values → str

    def test_telemetry_kind_is_comms(self, twin) -> None:
        """Pre-refactor this slot was 'unknown' — now resolves via MDB."""
        tel = next((c for c in twin.components if c.id == "telemetry"), None)
        # telemetry only exists if it's listed in default.bsp; assert
        # conditionally so this test stays useful across boards.
        if tel is not None:
            assert tel.kind == "comms", (
                f"telemetry should be 'comms' kind via MDB, got {tel.kind!r}"
            )
            assert tel.dal in {"C", "D"}

    def test_all_servos_inherit_mdb_metadata(self, twin) -> None:
        servos = [c for c in twin.components if c.kind == "servo"]
        assert len(servos) == 4
        for s in servos:
            assert s.dal == "A"
            assert s.rate_hz is None
            assert isinstance(s.srs_refs, list) and len(s.srs_refs) > 0

    def test_every_known_slot_carries_dal(self, twin) -> None:
        """Every component whose id is in MDB must surface a DAL."""
        for c in twin.components:
            base_id = c.id
            # servo_0..3 inherit from MDB "servo".
            if base_id.startswith("servo_"):
                base_id = "servo"
            if base_id in MDB_COMPONENTS:
                assert c.dal is not None, (
                    f"{c.id} (MDB={base_id}) must carry a DAL"
                )

    def test_no_kind_unknown_for_mdb_slots(self, twin) -> None:
        """Refactor goal: MDB-defined slots must not fall to UNKNOWN."""
        for c in twin.components:
            base_id = c.id
            if base_id.startswith("servo_"):
                base_id = "servo"
            if base_id in MDB_COMPONENTS:
                assert c.kind != "unknown", (
                    f"{c.id} (MDB={base_id}) resolved to UNKNOWN; MDB lookup failed"
                )
