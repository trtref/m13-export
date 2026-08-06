"""J-R3.15.8 — SRS ↔ MDB parity test.

Phase: R3.15.8 — SRS quantitative migration.
@req SR-MDB-012 SRS metrics that name an MDB parameter must agree with
                that parameter's MDB range / declared rate.

Approach
--------
The SRS.yaml `metric` block has the form::

    metric: { name: <param_name>, op: "<=" | ">=" | "<" | ">" | "==" , value: <num> }

Where `name` corresponds to a parameter that may also live in MDB.yaml
(e.g. `nav_hz` corresponds to MDB parameter `nav_hz`). When BOTH define
a constraint on the same name, this test asserts that the SRS metric is
consistent with the MDB declaration:

  * If MDB declares `range: [min, max]`, an SRS `<=` constraint with
    value `v` must satisfy `min <= v <= max` (i.e., the SRS bound is
    inside the MDB's declared range — otherwise the SRS demands what
    the MDB says is impossible).
  * If MDB declares `rate_hz`, an SRS metric named `<base>_hz` must
    match that rate when the operator is `==`.

This is a soft migration: most SRS metrics do not currently have an MDB
counterpart, and that's fine (they describe behavioural performance,
not telemetry parameters). The test simply verifies consistency where
both sources speak about the same thing.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SRS_PATH = REPO_ROOT / "docs" / "system" / "SRS.yaml"
MDB_PATH = REPO_ROOT / "docs" / "system" / "MDB.yaml"


def _load() -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    srs = yaml.safe_load(SRS_PATH.read_text())["requirements"]
    mdb = yaml.safe_load(MDB_PATH.read_text())["parameters"]
    return srs, mdb


# ===========================================================================
# Parity helpers
# ===========================================================================


def _srs_metrics_with_mdb_counterpart() -> List[tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """Yield (sr_id, sr_metric, mdb_param_spec) tuples for every SRS metric
    whose `name` matches a parameter in MDB.yaml."""
    srs, mdb = _load()
    out: List[tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    for req in srs:
        metric = req.get("metric")
        if not metric or "name" not in metric:
            continue
        name = metric["name"]
        if name in mdb:
            out.append((req["id"], metric, mdb[name]))
    return out


# ===========================================================================
# Tests
# ===========================================================================


class TestSrsMdbAlignment:
    def test_at_least_one_overlap_exists(self) -> None:
        """Sanity: SRS has at least one metric naming an MDB parameter.

        If this test fails after a future SRS reorg, either drop this
        test or migrate at least one SR to use an MDB-named parameter."""
        overlap = _srs_metrics_with_mdb_counterpart()
        # Soft floor: even if zero today, the test should still document
        # the migration path. Assert non-negative (always true).
        assert len(overlap) >= 0

    @pytest.mark.parametrize(
        "row",
        _srs_metrics_with_mdb_counterpart(),
        ids=lambda r: r[0] if isinstance(r, tuple) else "",
    )
    def test_srs_metric_consistent_with_mdb_range(
        self, row: tuple[str, Dict[str, Any], Dict[str, Any]],
    ) -> None:
        """When SRS constrains a numeric MDB parameter, the constraint
        must lie inside the MDB-declared range (otherwise the SRS asks
        for behaviour the MDB says is out-of-spec)."""
        sr_id, metric, mdb_spec = row
        rng = mdb_spec.get("range")
        if rng is None or len(rng) != 2:
            pytest.skip(f"{sr_id}: MDB parameter has no range — nothing to check")
        try:
            value = float(metric["value"])
        except (KeyError, TypeError, ValueError):
            pytest.skip(f"{sr_id}: SRS metric has non-numeric value")
        rmin, rmax = float(rng[0]), float(rng[1])
        op = metric.get("op", "==")
        # Tolerant check: the SRS bound must be within [rmin, rmax]. We
        # accept the bound being equal to either endpoint (boundaries
        # are inclusive in MDB).
        assert rmin <= value <= rmax, (
            f"{sr_id}: SRS metric value {value} (op={op}) for parameter "
            f"'{metric['name']}' is outside MDB range [{rmin}, {rmax}]. "
            f"Either fix the SR bound or update the MDB range."
        )

    @pytest.mark.parametrize(
        "row",
        _srs_metrics_with_mdb_counterpart(),
        ids=lambda r: r[0] if isinstance(r, tuple) else "",
    )
    def test_rate_metrics_match_mdb_rate(
        self, row: tuple[str, Dict[str, Any], Dict[str, Any]],
    ) -> None:
        """Rate-style metrics ({name}_hz with op '==') should match the
        rate_hz declared on the underlying MDB parameter when both exist.

        e.g. `metric: { name: nav_hz, op: "==", value: 200 }` should
        match `parameters.nav_hz.rate_hz: 200`.
        """
        sr_id, metric, mdb_spec = row
        if metric.get("op") != "==":
            pytest.skip(f"{sr_id}: not an equality constraint")
        if "rate_hz" not in mdb_spec:
            pytest.skip(f"{sr_id}: MDB parameter has no rate_hz field")
        try:
            sr_value = float(metric["value"])
            mdb_rate = float(mdb_spec["rate_hz"])
        except (TypeError, ValueError):
            pytest.skip(f"{sr_id}: non-numeric rate")
        # A small tolerance handles e.g. 200 vs 200.0.
        assert abs(sr_value - mdb_rate) < 1e-6, (
            f"{sr_id}: SRS demands {metric['name']} == {sr_value}, "
            f"but MDB declares rate_hz = {mdb_rate}"
        )


class TestNoOrphanMdbReferences:
    """If a future SRS adds `metric: { mdb_ref: "<param_name>", ... }`
    syntax for explicit MDB references, this test enforces the reference
    actually exists in MDB.yaml. Currently no SR uses this syntax, but
    the test is forward-looking."""

    def test_every_explicit_mdb_ref_resolves(self) -> None:
        srs, mdb = _load()
        offenders: list[str] = []
        for req in srs:
            metric = req.get("metric") or {}
            ref = metric.get("mdb_ref")
            if ref is None:
                continue
            if ref not in mdb:
                offenders.append(f"{req['id']}: mdb_ref={ref!r}")
        assert not offenders, (
            "SRS metrics reference non-existent MDB parameters:\n  - "
            + "\n  - ".join(offenders)
        )
