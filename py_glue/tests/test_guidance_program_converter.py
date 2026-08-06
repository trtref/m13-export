# SPDX-License-Identifier: Apache-2.0
"""Rule #59 — unit tests for the legacy per-phase → guidance-program converter
(``py_glue/m13_py/server/_guidance_program.py``, J-GNC session 6).

The converter is the SSOT Python mirror of
``web/src/composers/guidanceProgram.ts::perPhaseToProgram`` (Rule #23 — one
logic, two languages). It turns the legacy boost/coast/terminal per-phase map
into an explicit ordered ``guidance_program`` (snake_case
``{law_id, guard, guard_value}`` segments) so the GNC catalog-generation
pipeline + the catalog→UI projection all sequence guidance identically.

Loaded by file path (the module is deliberately standalone — no relative
imports — so it runs without triggering the heavy ``m13_py.server`` package
init / compiled extension; mirrors how ``tools/gnc_design_campaign.py`` and
``tools/write_recommended_gnc.py`` load it).

Conversion rules under test:
  * boost    → guard ``burnout``
  * coast    → guard ``flight_phase_reached`` value 11 (Terminal)
  * terminal → guard ``manual``
  * only present, non-empty buckets emitted (ordered boost→coast→terminal)
  * the LAST present segment is forced to terminal guard ``manual`` (value
    ``None``) so a boost-only / boost+coast schedule still satisfies the
    server's last-segment-is-immediate/manual rule
  * empty / absent input ⇒ ``[]`` (caller decides the fallback)
  * snake_case keys (Rule #14 — run-wire + catalog YAML are snake_case)
  * pure + deterministic (Rule #20)
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "m13_py"
    / "server"
    / "_guidance_program.py"
)


def _load_converter():
    spec = importlib.util.spec_from_file_location(
        "_guidance_program_under_test", _MODULE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def conv():
    return _load_converter()


# ---------------------------------------------------------------------------
# Empty / absent input
# ---------------------------------------------------------------------------


def test_none_input_returns_empty_list(conv) -> None:
    assert conv.perphase_to_program(None) == []


def test_empty_dict_returns_empty_list(conv) -> None:
    assert conv.perphase_to_program({}) == []


def test_all_empty_string_buckets_return_empty_list(conv) -> None:
    """Empty-string law ids are dropped (not segments) ⇒ no program."""
    assert conv.perphase_to_program({"boost": "", "coast": "", "terminal": ""}) == []


# ---------------------------------------------------------------------------
# Full three-bucket schedule
# ---------------------------------------------------------------------------


def test_full_schedule_maps_each_bucket_to_its_canonical_guard(conv) -> None:
    """boost→burnout, coast→flight_phase_reached(11), terminal→manual."""
    assert conv.perphase_to_program(
        {"boost": "pn", "coast": "pn", "terminal": "pn"}
    ) == [
        {"law_id": "pn", "guard": "burnout", "guard_value": None},
        {"law_id": "pn", "guard": "flight_phase_reached", "guard_value": 11},
        {"law_id": "pn", "guard": "manual", "guard_value": None},
    ]


def test_full_schedule_preserves_distinct_law_ids_and_order(conv) -> None:
    assert conv.perphase_to_program(
        {"boost": "pitch-program", "coast": "lambert", "terminal": "apn"}
    ) == [
        {"law_id": "pitch-program", "guard": "burnout", "guard_value": None},
        {"law_id": "lambert", "guard": "flight_phase_reached", "guard_value": 11},
        {"law_id": "apn", "guard": "manual", "guard_value": None},
    ]


# ---------------------------------------------------------------------------
# Partial schedules — last segment forced to a terminal guard
# ---------------------------------------------------------------------------


def test_boost_only_forces_last_segment_to_manual(conv) -> None:
    """A boost-only schedule's last guard would be ``burnout`` (non-terminal);
    it is forced to ``manual`` so the program runs to end-of-flight."""
    assert conv.perphase_to_program({"boost": "pn"}) == [
        {"law_id": "pn", "guard": "manual", "guard_value": None},
    ]


def test_coast_only_forces_last_segment_to_manual(conv) -> None:
    """coast-only: the ``flight_phase_reached`` guard is overridden to manual
    (value cleared) because it is the last/only segment."""
    assert conv.perphase_to_program({"coast": "lambert"}) == [
        {"law_id": "lambert", "guard": "manual", "guard_value": None},
    ]


def test_terminal_only_is_already_manual(conv) -> None:
    assert conv.perphase_to_program({"terminal": "apn"}) == [
        {"law_id": "apn", "guard": "manual", "guard_value": None},
    ]


def test_boost_and_coast_keeps_boost_guard_and_forces_coast_to_manual(conv) -> None:
    """boost stays ``burnout``; coast (now the last segment) is forced manual."""
    assert conv.perphase_to_program({"boost": "pn", "coast": "glide"}) == [
        {"law_id": "pn", "guard": "burnout", "guard_value": None},
        {"law_id": "glide", "guard": "manual", "guard_value": None},
    ]


def test_boost_and_terminal_skips_absent_coast(conv) -> None:
    assert conv.perphase_to_program({"boost": "pn", "terminal": "apn"}) == [
        {"law_id": "pn", "guard": "burnout", "guard_value": None},
        {"law_id": "apn", "guard": "manual", "guard_value": None},
    ]


# ---------------------------------------------------------------------------
# Robustness + purity
# ---------------------------------------------------------------------------


def test_non_string_law_ids_are_dropped(conv) -> None:
    """A non-str / falsy bucket value contributes no segment (Rule #36 — never
    fabricate a law the source did not name)."""
    assert conv.perphase_to_program(
        {"boost": None, "coast": 0, "terminal": "pn"}  # type: ignore[dict-item]
    ) == [
        {"law_id": "pn", "guard": "manual", "guard_value": None},
    ]


def test_deterministic_same_input_same_output(conv) -> None:
    """Rule #20 — pure: repeated calls return equal results."""
    pp = {"boost": "pitch-program", "coast": "lambert", "terminal": "apn"}
    assert conv.perphase_to_program(pp) == conv.perphase_to_program(pp)


def test_does_not_mutate_input(conv) -> None:
    pp = {"boost": "pn", "coast": "lambert", "terminal": "apn"}
    snapshot = dict(pp)
    conv.perphase_to_program(pp)
    assert pp == snapshot


def test_terminal_constant_matches_flight_phase_terminal_ordinal(conv) -> None:
    """The coast guard value is the Terminal FlightPhase ordinal (11) — mirrors
    the generated FlightPhase SSOT + the TS ``FLIGHT_PHASE_TERMINAL``."""
    assert conv.FLIGHT_PHASE_TERMINAL == 11
    seg = conv.perphase_to_program({"coast": "pn", "terminal": "apn"})[0]
    assert seg == {
        "law_id": "pn",
        "guard": "flight_phase_reached",
        "guard_value": 11,
    }
