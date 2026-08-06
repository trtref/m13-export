"""J-REPORT-DISP Work C — Flight-Report PDF backend tests.

Covers ``py_glue/m13_py/server/flight_report_pdf.py``:

1. ``POST /api/runs/report.pdf`` returns 200 with ``application/pdf``
   body bytes that start with ``%PDF-`` for a real run obtained from
   ``POST /api/runs`` (Rule #14 — a genuine wire payload, not mocked).
2. ``X-Flight-Report-SHA256`` response header is a 64-char lowercase
   hex string, and equals the canonical SHA the render helper derives
   from the same payload (no canonicalisation drift wire↔route).
3. ``Content-Disposition`` carries the vehicle id in the filename and
   is ``inline`` (matching the in-browser-view download behaviour).
4. :func:`render_flight_report_pdf` returns a DETERMINISTIC canonical
   SHA across re-renders even though the PDF bytes drift (ReportLab +
   matplotlib both embed timestamps / doc ids) — the determinism
   contract a reviewer relies on to re-derive the hash (Rule #20/#67).
5. **Section deletion (Rule #36)** — a payload with only a cover +
   summary (no history, no sidecars) still renders a valid PDF, and a
   payload with a rich history grows a strictly larger PDF (the extra
   trajectory / velocity / thrust pages actually materialise).
6. **Provenance seal (Rule #67/#88)** — an explicit ``vehicle_id`` in
   the provenance overrides ``preset`` on the cover + in the filename.
7. **Unreliable run (Rule #13/#36)** — ``reliable=false`` still yields
   a valid PDF (the KPIs blank to '—', the run is not dropped).
8. **Per-burn table parity (Rule #14/#23)** — the Python burn-window
   reconstruction agrees with the TS ``stagePropulsionTimeline`` idiom
   on a synthetic two-burn thrust profile.

@req SR-REPORT-PDF-001 SR-REPORT-PDF-002 Rule #14 Rule #20 Rule #36 Rule #67
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
if str(REPO_ROOT / "py_glue" / "m13_py") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue" / "m13_py"))

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("reportlab")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import flight_report_pdf as frp  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Fixtures — drive a real run, then feed it to the report endpoint
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(scope="module")
def real_run(client: TestClient) -> Dict[str, Any]:
    """A genuine ``RunResponse`` from ``POST /api/runs`` (Qabthah1 boost).

    Using the real endpoint means the report generator is exercised
    against the true wire shape (Rule #14) — every optional sidecar the
    server chooses to attach — rather than a hand-authored stub that
    could drift from the schema.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "integration_frame": "flat_ned",
            "dt": 0.01,
            "duration": 8.0,
            "history_min_dt": 0.1,
            "launch_pitch_deg": 80.0,
            "stop_on_ground_impact": True,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # A real multi-sample flight (not a degenerate 1-tick run) so the
    # trajectory / velocity / thrust pages have data to draw.
    assert len(body.get("history", [])) > 10, "run produced too little history"
    return body


# ---------------------------------------------------------------------------
# Endpoint contract tests
# ---------------------------------------------------------------------------

def test_report_pdf_returns_200_and_pdf_bytes(
    client: TestClient, real_run: Dict[str, Any],
) -> None:
    """``POST /api/runs/report.pdf`` → 200 + ``%PDF-`` body ≥ 1 KB."""
    r = client.post("/api/runs/report.pdf", json={"run": real_run})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf"), (
        r.headers["content-type"]
    )
    assert r.content[:5] == b"%PDF-", r.content[:32]
    # Cover + summary + at least a trajectory page easily clears 1 KB.
    assert len(r.content) >= 1024, f"PDF too small: {len(r.content)} bytes"


def test_report_pdf_sha_header_is_hex_and_matches_helper(
    client: TestClient, real_run: Dict[str, Any],
) -> None:
    """``X-Flight-Report-SHA256`` is a 64-char hex digest == helper SHA."""
    r = client.post("/api/runs/report.pdf", json={"run": real_run})
    assert r.status_code == 200, r.text
    header_sha = r.headers.get("x-flight-report-sha256")
    assert header_sha is not None, "X-Flight-Report-SHA256 header missing"
    assert _SHA256_RE.match(header_sha), f"not a SHA-256: {header_sha!r}"

    # The endpoint hashes the serialised FlightReportRequest — re-derive
    # it here from the same {run} body to prove no canonicalisation drift.
    request = frp.schemas.FlightReportRequest.model_validate(
        {"run": real_run, "provenance": None, "title": None}
    )
    payload = frp._authoritative_report_payload(request)
    _, helper_sha = frp.render_flight_report_pdf(payload)
    assert header_sha == helper_sha, (
        f"header SHA {header_sha!r} != helper SHA {helper_sha!r}"
    )


def test_report_pdf_filename_header_inline(
    client: TestClient, real_run: Dict[str, Any],
) -> None:
    """``Content-Disposition`` carries the vehicle id + is ``inline``."""
    r = client.post("/api/runs/report.pdf", json={"run": real_run})
    assert r.status_code == 200, r.text
    cd = r.headers.get("content-disposition", "")
    assert "Qabthah1_flight_report.pdf" in cd, cd
    assert cd.startswith("inline"), cd


def test_report_pdf_canonical_hash_deterministic(
    real_run: Dict[str, Any],
) -> None:
    """``render_flight_report_pdf`` → same SHA, drifting bytes.

    The PDF bytes drift because ReportLab embeds ``/CreationDate`` + a
    per-call document id, and matplotlib stamps its own metadata. The
    canonical SHA is computed from the source payload (sorted-key JSON),
    so it MUST stay constant across re-renders (Rule #20). This is the
    contract a reviewer relies on when re-deriving the hash from the
    upstream ``RunResponse``.
    """
    payload = {"run": real_run, "provenance": None, "title": None}
    bytes1, sha1 = frp.render_flight_report_pdf(payload)
    bytes2, sha2 = frp.render_flight_report_pdf(payload)
    assert sha1 == sha2, "canonical SHA must be deterministic"
    assert _SHA256_RE.match(sha1), f"not a SHA-256: {sha1!r}"
    assert bytes1 != bytes2, (
        "ReportLab/matplotlib usually drift bytes per call; if this no "
        "longer holds, revisit the determinism comment in "
        "flight_report_pdf.render_flight_report_pdf"
    )


def test_report_pdf_provenance_vehicle_id_overrides_preset(
    client: TestClient, real_run: Dict[str, Any],
) -> None:
    """An explicit ``provenance.vehicle_id`` overrides ``preset`` on the
    cover + in the download filename (Rule #67/#88 — stamp what the
    chain actually knows)."""
    signed_run = copy.deepcopy(real_run)
    signed_run["run_snapshot"].update(
        {
            "vehicle_id": "MyCustomVehicle",
            "vehicle_execution_mode": "signed",
            "signed_vehicle_hash": "a" * 64,
            "catalog_snapshot_sha256": "b" * 64,
        }
    )
    r = client.post(
        "/api/runs/report.pdf",
        json={
            "run": signed_run,
            "provenance": {
                "vehicle_id": "MyCustomVehicle",
                "signed_vehicle_hash": "a" * 64,
                "catalog_snapshot_sha": "b" * 64,
                "atmosphere_profile": "us_standard_1976",
                "binary_version": "v9.9.9",
            },
        },
    )
    assert r.status_code == 200, r.text
    cd = r.headers.get("content-disposition", "")
    assert "MyCustomVehicle_flight_report.pdf" in cd, cd
    # The custom id + provenance strings ride through the PDF DocInfo /
    # cover table as literal ReportLab text objects.
    assert b"MyCustomVehicle" in r.content


def test_report_pdf_rejects_live_ui_identity_that_contradicts_run(
    client: TestClient,
    real_run: Dict[str, Any],
) -> None:
    """A report cannot relabel a sandbox result as a different live vehicle."""

    response = client.post(
        "/api/runs/report.pdf",
        json={
            "run": real_run,
            "provenance": {
                "vehicle_id": "currently-open-vehicle",
                "signed_vehicle_hash": "d" * 64,
            },
        },
    )
    assert response.status_code == 422, response.text
    assert "contradicts run snapshot" in response.json()["detail"]["message"]


# ---------------------------------------------------------------------------
# Section-deletion (Rule #36) — pages materialise only when data exists
# ---------------------------------------------------------------------------

def _cover_only_run() -> Dict[str, Any]:
    """A minimal RunResponse-shaped dict: KPIs but NO history / sidecars.

    Exercises the "cover + summary only" degenerate path — every plot
    page must self-skip (Rule #36), and the render must still produce a
    valid PDF (never a 500 on missing series).
    """
    return {
        "preset": "MinimalVehicle",
        "duration": 1.0,
        "steps": 100,
        "final_time": 1.0,
        "max_altitude": 42.0,
        "peak_q_pa": 1000.0,
        "peak_lateral_g": 1.0,
        "impact_event": {"kind": "horizon", "t_s": 1.0, "altitude_m": 42.0},
        "history": [],
        "reliable": True,
        "run_snapshot": {"request_hash": "c" * 64},
    }


def test_report_pdf_cover_only_renders_valid_pdf() -> None:
    """A payload with no history + no sidecars still renders a valid PDF
    (all plot pages self-skip — Rule #36 — instead of drawing a flat
    zero line or raising)."""
    payload = {"run": _cover_only_run(), "provenance": None, "title": None}
    body, sha = frp.render_flight_report_pdf(payload)
    assert body[:5] == b"%PDF-"
    assert _SHA256_RE.match(sha)
    assert b"MinimalVehicle" in body


def test_report_pdf_history_grows_the_document(
    real_run: Dict[str, Any],
) -> None:
    """A rich-history run yields a strictly larger PDF than the
    cover-only run — proof the trajectory / velocity / thrust pages
    actually materialise (they are not silently dropped)."""
    thin, _ = frp.render_flight_report_pdf(
        {"run": _cover_only_run(), "provenance": None, "title": None}
    )
    thick, _ = frp.render_flight_report_pdf(
        {"run": real_run, "provenance": None, "title": None}
    )
    # The extra pages (each an embedded PNG) add tens of KB. Guard with a
    # comfortable margin so a minor layout tweak doesn't flake the test.
    assert len(thick) > len(thin) + 5000, (
        f"expected the history pages to grow the PDF: "
        f"thin={len(thin)} thick={len(thick)}"
    )


def test_report_pdf_unreliable_run_still_renders() -> None:
    """An ``reliable=false`` run renders a valid PDF with a warning +
    blanked KPIs (Rule #13/#36 — the run is disclosed, not dropped)."""
    run = _cover_only_run()
    run["reliable"] = False
    run["unreliable_reason"] = "non_finite"
    payload = {"run": run, "provenance": None, "title": None}
    body, sha = frp.render_flight_report_pdf(payload)
    assert body[:5] == b"%PDF-"
    assert _SHA256_RE.match(sha)


# ---------------------------------------------------------------------------
# Per-burn window reconstruction (Rule #14 — parity with the TS idiom)
# ---------------------------------------------------------------------------

def _snap(t: float, thrust: float, mass: float) -> Dict[str, Any]:
    return {"t": t, "thrust": thrust, "mass": mass}


def test_reconstruct_two_burn_windows_matches_ts_idiom() -> None:
    """Two thrust pulses separated by a coast ⇒ two burn windows with
    honest per-window propellant (mass delta) — the same reconstruction
    the wizard's ``stagePropulsionTimeline.ts`` performs (Rule #14/#23).
    """
    history = [
        _snap(0.0, 0.0, 100.0),      # pre-ignition
        _snap(1.0, 20000.0, 95.0),   # burn 1
        _snap(2.0, 20000.0, 90.0),
        _snap(3.0, 0.0, 88.0),       # coast (thrust off)
        _snap(4.0, 0.0, 88.0),
        _snap(5.0, 15000.0, 84.0),   # burn 2
        _snap(6.0, 15000.0, 80.0),
        _snap(7.0, 0.0, 78.0),       # burnout
    ]
    windows = frp._reconstruct_burn_windows(history)
    assert len(windows) == 2, f"expected 2 burns, got {len(windows)}"

    b1, b2 = windows
    # Burn 1 ignites at t=1 (first sample above the 1 kN on-threshold).
    assert b1["ignition_s"] == pytest.approx(1.0)
    assert b1["burnout_s"] == pytest.approx(3.0)  # closed at first off-sample
    assert b1["peak_thrust_n"] == pytest.approx(20000.0)
    assert b1["propellant_kg"] is not None
    assert b1["propellant_kg"] > 0.0

    assert b2["ignition_s"] == pytest.approx(5.0)
    assert b2["peak_thrust_n"] == pytest.approx(15000.0)
    assert b2["propellant_kg"] is not None
    assert b2["propellant_kg"] > 0.0


def test_reconstruct_single_burn_is_one_window() -> None:
    """A single continuous boost ⇒ exactly one window (the PDF then
    suppresses the per-stage table — a one-row table is noise)."""
    history = [
        _snap(0.0, 0.0, 100.0),
        _snap(1.0, 30000.0, 90.0),
        _snap(2.0, 30000.0, 80.0),
        _snap(3.0, 0.0, 78.0),
    ]
    windows = frp._reconstruct_burn_windows(history)
    assert len(windows) == 1


def test_reconstruct_no_mass_yields_null_propellant() -> None:
    """When mass is absent, propellant is ``None`` (Rule #36 — never a
    fabricated zero) but the window still forms from the thrust curve."""
    history = [
        {"t": 0.0, "thrust": 0.0},
        {"t": 1.0, "thrust": 20000.0},
        {"t": 2.0, "thrust": 0.0},
    ]
    windows = frp._reconstruct_burn_windows(history)
    assert len(windows) == 1
    assert windows[0]["propellant_kg"] is None
