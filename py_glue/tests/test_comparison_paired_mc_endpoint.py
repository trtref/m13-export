"""Endpoint tests for /api/gcs/comparison/paired_mc (R3.11.4) +
/api/gcs/comparison/pdf (R3.11.5).

Pure-stats coverage lives in ``test_paired_mc.py``. This file exercises
the FastAPI surface: validation, error codes, PDF magic bytes, the
canonical-SHA-256 footer, and the response shape the Vue UI consumes.

@req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003 SR-CMP-PDF-001 SR-CMP-PDF-002
"""
from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


_USERS_ENV = (
    "fd:pwd:flight_director|engineer|viewer,"
    "eng:pwd:engineer|viewer,"
    "view:pwd:viewer"
)

_BB_HEADERS = ["t", "alt", "speed", "vz", "g", "q", "thrust",
               "pitch", "roll", "yaw", "lat", "lon", "phase"]


# ---------------------------------------------------------------------------
# Fixtures + helpers
# ---------------------------------------------------------------------------

def _login(client: TestClient, user: str, pwd: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()  # type: ignore[attr-defined]
    flight_state.REGISTRY._writers.clear()  # type: ignore[attr-defined]
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _make_synthetic_csv(
    tmp_path: Path,
    flight_id: str,
    *,
    peak_alt: float,
    max_g: float = 5.0,
    max_q: float = 25_000.0,
    pitch_dev_deg: float = 1.0,
    boost_seconds: float = 5.0,
    coast_seconds: float = 20.0,
    samples_per_second: int = 10,
) -> None:
    """Write a black_box.csv whose analysed KPIs are predictable.

    The 'flight' has a linear-altitude boost (apogee = peak_alt at boost end),
    held altitude during a fictional coast phase, and the supplied pitch
    deviation applied to boost frames so RMS / peak pitch-dev are well-defined.
    """
    flight_dir = tmp_path / flight_id
    flight_dir.mkdir(parents=True, exist_ok=True)
    csv_path = flight_dir / "black_box.csv"

    boost_steps = int(boost_seconds * samples_per_second)
    coast_steps = int(coast_seconds * samples_per_second)
    rows: List[List[Any]] = []

    # Boost: alt grows linearly to peak_alt; speed grows linearly too so the
    # impulse proxy ∝ ∫speed dt = peak_alt * boost_seconds / 2 (triangle).
    for i in range(boost_steps + 1):
        t = i / samples_per_second
        frac = i / max(1, boost_steps)
        rows.append([
            t,
            peak_alt * frac,
            300.0 * frac,
            300.0 * frac,
            max_g,
            max_q * frac,
            1_900.0,
            90.0 + pitch_dev_deg,  # boost-phase pitch
            0.0, 0.0, 0.0, 0.0,
            "boost",
        ])

    # Coast: held at peak_alt for coast_seconds (so apogee=peak_alt sits at
    # boost_end). Force pitch back to nominal so the boost pitch deviation
    # remains the peak.
    for i in range(1, coast_steps + 1):
        t = boost_seconds + i / samples_per_second
        rows.append([
            t,
            peak_alt,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            90.0,
            0.0, 0.0, 0.0, 0.0,
            "coast",
        ])

    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(_BB_HEADERS)
        for row in rows:
            w.writerow(row)


def _seeded_flight(
    client: TestClient,
    tmp_path: Path,
    token: str,
    *,
    rocket_id: str,
    mission_name: str,
    peak_alt: float,
    **csv_kwargs: float,
) -> str:
    """Register a flight + write its synthetic black-box CSV."""
    r = client.post(
        "/api/gcs/flights",
        json={"rocketId": rocket_id, "missionName": mission_name},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    fid = r.json()["flightId"]
    _make_synthetic_csv(tmp_path, fid, peak_alt=peak_alt, **csv_kwargs)
    return fid


def _make_paired_groups(
    client: TestClient,
    tmp_path: Path,
    token: str,
    n: int,
    *,
    bias_b: float = 0.0,
) -> Tuple[List[str], List[str]]:
    """N synthetic pairs. Each pair shares the same peak_alt (seed effect);
    challenger gets bias_b added on top. Mirrors the paired-MC convention."""
    rng_alt = [900.0 + 50.0 * i for i in range(n)]  # deterministic 'seed' effect
    a_ids = [
        _seeded_flight(
            client, tmp_path, token,
            rocket_id=f"R{i}", mission_name=f"a-{i}", peak_alt=alt,
        )
        for i, alt in enumerate(rng_alt)
    ]
    b_ids = [
        _seeded_flight(
            client, tmp_path, token,
            rocket_id=f"R{i}", mission_name=f"b-{i}", peak_alt=alt + bias_b,
        )
        for i, alt in enumerate(rng_alt)
    ]
    return a_ids, b_ids


# ---------------------------------------------------------------------------
# /api/gcs/comparison/paired_mc — happy paths
# ---------------------------------------------------------------------------

class TestPairedMcEndpointHappy:
    def test_returns_expected_top_level_keys(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=3, bias_b=20.0)

        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids)},
            headers=_h(token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["nPairsRequested"] == 3
        assert body["nPairsUsed"] == 3
        assert body["groupAIds"] == a_ids
        assert body["groupBIds"] == b_ids
        assert "kpis" in body and len(body["kpis"]) == 10

    def test_constant_bias_detected_as_significant(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        """A +20 m bias added to every challenger should yield a perfect-signal
        degenerate paired result (std_delta = 0, p = 0, significant = True)
        on peakAltitudeM."""
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=4, bias_b=20.0)

        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids)},
            headers=_h(token),
        )
        body = r.json()
        peak = next(k for k in body["kpis"] if k["key"] == "peakAltitudeM")
        assert peak["meanDelta"] == pytest.approx(20.0, rel=1e-6)
        assert peak["stdDelta"] == 0.0
        assert peak["pValue"] == 0.0
        assert peak["significant5pct"] is True

    def test_group_metadata_is_echoed(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids)},
            headers=_h(token),
        )
        body = r.json()
        assert len(body["groupA"]) == 2
        assert body["groupA"][0]["missionName"].startswith("a-")
        assert body["groupB"][0]["missionName"].startswith("b-")

    def test_kpi_payload_includes_label_unit_ci(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=3, bias_b=10.0)
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids)},
            headers=_h(token),
        )
        body = r.json()
        peak = next(k for k in body["kpis"] if k["key"] == "peakAltitudeM")
        # UI fields must all be present.
        for field in (
            "label", "unit", "n", "meanA", "meanB", "meanDelta",
            "stdDelta", "tStat", "df", "pValue", "cohensDPaired",
            "ci95Low", "ci95High", "significant5pct", "skippedPairs",
        ):
            assert field in peak, f"missing {field}"
        assert peak["label"] == "peak altitude"
        assert peak["unit"] == "m"


# ---------------------------------------------------------------------------
# /api/gcs/comparison/paired_mc — validation
# ---------------------------------------------------------------------------

class TestPairedMcEndpointValidation:
    def test_requires_auth(self, client: TestClient) -> None:
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": "a", "group_b": "b"},
        )
        assert r.status_code == 401

    def test_unequal_groups_rejected(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=3, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids[:2])},
            headers=_h(token),
        )
        assert r.status_code == 400
        assert "lengths differ" in r.json()["detail"]

    def test_single_pair_rejected(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=1, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(a_ids), "group_b": ",".join(b_ids)},
            headers=_h(token),
        )
        assert r.status_code == 400
        assert "at least 2 pairs" in r.json()["detail"]

    def test_missing_flight_yields_404(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={
                "group_a": ",".join(a_ids),
                "group_b": ",".join([b_ids[0], "nonexistent-id"]),
            },
            headers=_h(token),
        )
        assert r.status_code == 404
        assert "nonexistent-id" in r.json()["detail"]

    def test_cap_at_50_pairs(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        # We don't need to actually create 51 flights — the validator runs
        # before flight lookup so we can use synthetic placeholder IDs.
        token = _login(client, "eng", "pwd")
        ids = [f"id_{i}" for i in range(51)]
        r = client.get(
            "/api/gcs/comparison/paired_mc",
            params={"group_a": ",".join(ids), "group_b": ",".join(ids)},
            headers=_h(token),
        )
        assert r.status_code == 400
        assert "50 pairs" in r.json()["detail"]


# ---------------------------------------------------------------------------
# /api/gcs/comparison/pdf — happy paths + determinism contract
# ---------------------------------------------------------------------------

class TestComparisonPdfEndpoint:
    def test_returns_valid_pdf_bytes(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=0.0)
        ids = ",".join([a_ids[0], b_ids[0]])
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={"ids": ids},
            headers=_h(token),
        )
        assert r.status_code == 200, r.text
        # PDF magic bytes: %PDF- prefix is mandatory per ISO 32000.
        assert r.content[:5] == b"%PDF-"
        # EOF marker should be near the tail.
        assert b"%%EOF" in r.content[-1024:]
        assert r.headers["content-type"] == "application/pdf"

    def test_canonical_sha_header_matches_payload_hash(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        """The X-JIHAD-Canonical-SHA256 header must equal the SHA-256 of the
        canonicalised input payload — the determinism contract documented in
        comparison_pdf.render_comparison_pdf.
        """
        from m13_py.server.comparison_pdf import canonical_sha256

        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=0.0)
        ids = ",".join([a_ids[0], b_ids[0]])

        # Fetch the inputs the endpoint will hash.
        comp = client.get("/api/gcs/comparison", params={"ids": ids}, headers=_h(token)).json()
        expected_sha = canonical_sha256({"comparison": comp, "paired": None})

        r = client.get(
            "/api/gcs/comparison/pdf",
            params={"ids": ids},
            headers=_h(token),
        )
        assert r.status_code == 200
        assert r.headers["x-jihad-canonical-sha256"] == expected_sha

    def test_same_inputs_produce_same_canonical_sha(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=10.0)
        ids = ",".join([a_ids[0], b_ids[0]])
        params = {"ids": ids}
        r1 = client.get("/api/gcs/comparison/pdf", params=params, headers=_h(token))
        r2 = client.get("/api/gcs/comparison/pdf", params=params, headers=_h(token))
        assert r1.status_code == r2.status_code == 200
        # Canonical SHA is reproducible across calls even though ReportLab's
        # binary itself is not (PDF embeds /CreationDate).
        assert r1.headers["x-jihad-canonical-sha256"] == r2.headers["x-jihad-canonical-sha256"]

    def test_with_paired_mc_section(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=3, bias_b=10.0)
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={
                "ids": ",".join(a_ids + b_ids[:0]),  # baseline = group A
                "group_a": ",".join(a_ids),
                "group_b": ",".join(b_ids),
            },
            headers=_h(token),
        )
        assert r.status_code == 200, r.text
        assert r.content[:5] == b"%PDF-"

    def test_unbalanced_paired_groups_rejected(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=3, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={
                "ids": ",".join(a_ids[:2]),
                "group_a": ",".join(a_ids),
                "group_b": ",".join(b_ids[:2]),
            },
            headers=_h(token),
        )
        assert r.status_code == 400
        assert "equal-length groups" in r.json()["detail"]

    def test_one_sided_paired_param_rejected(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, _ = _make_paired_groups(client, tmp_path, token, n=2, bias_b=0.0)
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={
                "ids": ",".join(a_ids),
                "group_a": ",".join(a_ids),
            },
            headers=_h(token),
        )
        assert r.status_code == 400
        assert "group_a and group_b" in r.json()["detail"]

    def test_content_disposition_includes_short_hash(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        token = _login(client, "eng", "pwd")
        a_ids, b_ids = _make_paired_groups(client, tmp_path, token, n=2, bias_b=5.0)
        ids = ",".join([a_ids[0], b_ids[0]])
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={"ids": ids},
            headers=_h(token),
        )
        sha = r.headers["x-jihad-canonical-sha256"]
        cd = r.headers["content-disposition"]
        assert "attachment" in cd
        assert sha[:12] in cd

    def test_requires_auth(self, client: TestClient) -> None:
        r = client.get("/api/gcs/comparison/pdf", params={"ids": "a,b"})
        assert r.status_code == 401

    def test_invalid_id_count_rejected(self, client: TestClient) -> None:
        token = _login(client, "eng", "pwd")
        r = client.get(
            "/api/gcs/comparison/pdf",
            params={"ids": "single"},
            headers=_h(token),
        )
        assert r.status_code == 400
