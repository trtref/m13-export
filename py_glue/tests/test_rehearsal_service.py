"""
J-HIL Phase 4 (2026-06-27) — rehearsal service + commissioning tests.

Verifies:
  * start_rehearsal creates a flight + emits CAL receipt.
  * CAL Ok → A03 auto-promoted.
  * CAL UninitializedFlash → A03 NOT promoted.
  * finish_rehearsal appends to log.
  * count_successful tracks per-operator.
  * check_commissioning respects threshold.
"""
import pytest

from m13_py.server import rehearsal_service, flight_state, audit, auth


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    """Fresh registry + rehearsal log per test."""
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv(
        "JIHAD_USERS",
        "fd:pwd:flight_director|engineer|viewer,eng:pwd:engineer|viewer",
    )
    flight_state.REGISTRY._flights.clear()
    flight_state.REGISTRY._writers.clear()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    # Clear rehearsal logs.
    rehearsal_service._ACTIVE_SESSIONS.clear()
    rehearsal_service._COMPLETED_LOG.clear()


class TestStartRehearsal:
    def test_nominal_creates_flight_and_cal_receipt(self):
        session = rehearsal_service.start_rehearsal("test-op", "nominal")
        assert session.operator_id == "test-op"
        assert session.scenario.scenario_id == "nominal"
        assert session.flight_id is not None

        # Flight exists in registry.
        flight = flight_state.REGISTRY.get(session.flight_id)
        assert flight is not None

        # CAL receipt emitted.
        cal = getattr(flight, "cal_load_result", None)
        assert cal is not None
        assert cal["status"] == "Ok"
        assert cal["cal_key_fingerprint"] == "7c4a92f1"

    def test_cal_ok_auto_promotes_a03(self):
        session = rehearsal_service.start_rehearsal("test-op", "nominal")
        flight = flight_state.REGISTRY.get(session.flight_id)
        a03 = flight.checklist.get("A03")
        assert a03 is not None
        assert a03.status == "green"

    def test_uninitialized_cal_does_not_promote_a03(self):
        session = rehearsal_service.start_rehearsal("test-op", "uninitialized-cal")
        flight = flight_state.REGISTRY.get(session.flight_id)
        cal = getattr(flight, "cal_load_result", None)
        assert cal["status"] == "UninitializedFlash"
        # A03 should NOT be promoted.
        a03 = flight.checklist.get("A03")
        assert a03 is None or a03.status != "green"


class TestFinishRehearsal:
    def test_finish_appends_to_log(self):
        session = rehearsal_service.start_rehearsal("test-op", "nominal")
        finished = rehearsal_service.finish_rehearsal(
            session.session_id, "success", "clean run",
        )
        assert finished.outcome == "success"
        assert finished.operator_notes == "clean run"
        assert finished.finished_at is not None

        log = rehearsal_service.get_log()
        assert len(log) == 1
        assert log[0]["outcome"] == "success"

    def test_count_successful_tracks_per_operator(self):
        s1 = rehearsal_service.start_rehearsal("op-A", "nominal")
        rehearsal_service.finish_rehearsal(s1.session_id, "success")
        s2 = rehearsal_service.start_rehearsal("op-A", "nominal")
        rehearsal_service.finish_rehearsal(s2.session_id, "cancelled")
        s3 = rehearsal_service.start_rehearsal("op-B", "nominal")
        rehearsal_service.finish_rehearsal(s3.session_id, "success")

        assert rehearsal_service.count_successful("op-A") == 1
        assert rehearsal_service.count_successful("op-B") == 1
        assert rehearsal_service.count_successful("op-C") == 0


class TestCommissioning:
    def test_check_commissioning_default_off(self):
        status = rehearsal_service.check_commissioning("new-op")
        assert status["commissioned"] is True  # default required=0 in dev
        assert status["completed"] == 0

    def test_check_commissioning_after_success(self):
        s = rehearsal_service.start_rehearsal("op", "nominal")
        rehearsal_service.finish_rehearsal(s.session_id, "success")
        status = rehearsal_service.check_commissioning("op")
        assert status["completed"] == 1


class TestInjectFault:
    def test_inject_records_in_session(self):
        session = rehearsal_service.start_rehearsal("op", "stuck-tvc")
        result = rehearsal_service.inject_fault(session.session_id, "stuck_servo_ch2")
        assert result["ok"] is True
        assert "stuck_servo_ch2" in result["session"]["faults_injected"]


class TestScenarioCatalogue:
    """J-HIL Phase 5 — curated scenario catalogue completeness."""

    EXPECTED_IDS = {
        # Founding 4
        "nominal", "uninitialized-cal", "signature-failed",
        # Actuator faults
        "stuck-tvc", "over-current-rcs", "servo-stuck", "fin-loss",
        # Telemetry faults
        "bridge-drop", "link-lost-then-recover",
        # Operator-decision drills
        "conditional-go-on-cal-mismatch", "no-go-override",
    }

    def test_catalogue_has_11_scenarios(self):
        assert len(rehearsal_service.SCENARIOS) == 11

    def test_all_expected_ids_present(self):
        assert set(rehearsal_service.SCENARIOS.keys()) == self.EXPECTED_IDS

    def test_every_scenario_startable(self):
        for sid in self.EXPECTED_IDS:
            session = rehearsal_service.start_rehearsal("test-op", sid)
            assert session.scenario.scenario_id == sid
            assert session.flight_id is not None
