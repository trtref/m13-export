"""J-REPORT-DISP Work C — Flight-Report PDF generator (design/server only).

Renders a :class:`schemas.RunResponse` into a multi-page, archival flight
report using the SAME proven pattern as :mod:`datasheet_pdf`:

* **ReportLab** builds the document (tables, paragraphs, page frame,
  footer). Already a pinned dependency — no new hard requirement.
* **matplotlib** renders the time-history plots (trajectory, velocity,
  thrust curve, …) to PNG bytes that are embedded as ReportLab ``Image``
  flowables. matplotlib is a *design/server-only* dependency (Rule #6
  ``design_only`` — it never enters a flight binary; this module is
  imported only by the FastAPI server).
* **canonical-SHA determinism** (Rule #20 / #67): the PDF bytes are NOT
  bit-stable (ReportLab + matplotlib both embed timestamps / document
  ids), so :func:`render_flight_report_pdf` returns
  ``(pdf_bytes, canonical_sha256)`` where the SHA hashes the canonical
  JSON of the *source payload* (sorted keys, no whitespace). The same
  hash is stamped in the footer and echoed in the ``X-Flight-Report-
  SHA256`` response header so a reviewer can re-derive it from the
  upstream ``RunResponse`` without re-running the export.

Endpoint contract (router prefix ``/api/runs``)
-----------------------------------------------

* ``POST /api/runs/report.pdf`` — body is a
  :class:`schemas.FlightReportRequest` (``{run, provenance?, title?}``).
  Runs are not persisted by id (``POST /api/runs`` returns the
  ``RunResponse`` synchronously), so the report endpoint takes that
  object back in the body. Streams ``application/pdf`` with
  ``Content-Disposition: inline`` + the ``X-Flight-Report-SHA256`` echo.

Source of truth (Rule #36 / #51)
--------------------------------

Every number is sourced exclusively from the ``RunResponse`` (+ optional
``FlightReportProvenance``). Nothing is recomputed here — no parallel
physics, no fabricated fields. When a sidecar / series is absent the
corresponding page or row is **skipped**, never filled with a zero
(Rule #36). Arabic labels render when an Arabic-capable TTF is available;
otherwise the report degrades to Latin-only so it still generates on
every host (Rule #21 portability).

@req SR-REPORT-PDF-001 SR-REPORT-PDF-002 Rule #6 Rule #20 Rule #36 Rule #67
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import (  # type: ignore[import-untyped]
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import cm  # type: ignore[import-untyped]
from reportlab.pdfbase import pdfmetrics  # type: ignore[import-untyped]
from reportlab.pdfbase.ttfonts import TTFError, TTFont  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from . import schemas


router = APIRouter(prefix="/api/runs", tags=["runs"])
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

@router.post("/report.pdf")
def post_flight_report_pdf(req: schemas.FlightReportRequest) -> StreamingResponse:
    """Render and stream the archival flight-report PDF for a run.

    The body carries the ``RunResponse`` (echoed back from ``POST
    /api/runs`` — runs are not persisted by id) plus an optional
    provenance stamp + title. The generator is a pure presentation layer
    over that payload; it never recomputes physics (Rule #36 / #51).
    """
    payload = _authoritative_report_payload(req)
    pdf_bytes, sha = render_flight_report_pdf(payload)
    vehicle = _report_vehicle_id(payload)
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'inline; filename="{_safe_filename(vehicle)}_flight_report.pdf"'
            ),
            "X-Flight-Report-SHA256": sha,
        },
    )


def _authoritative_report_payload(
    req: schemas.FlightReportRequest,
) -> Dict[str, Any]:
    """Bind report identity fields to the run snapshot, never live UI state."""

    payload = req.model_dump()
    snapshot = req.run.run_snapshot
    if snapshot is None:
        return payload

    supplied = req.provenance
    expected = {
        "vehicle_id": snapshot.vehicle_id,
        "signed_vehicle_hash": snapshot.signed_vehicle_hash,
        "catalog_snapshot_sha": snapshot.catalog_snapshot_sha256,
    }
    for field, expected_value in expected.items():
        supplied_value = getattr(supplied, field) if supplied is not None else None
        if supplied_value is not None and supplied_value != expected_value:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "flight-report provenance contradicts run snapshot",
                    "field": field,
                    "supplied": supplied_value,
                    "expected": expected_value,
                    "rule": "Rules #36/#73/#89 — run/display identity atomicity",
                },
            )

    provenance = payload.get("provenance") or {}
    provenance.update(expected)
    payload["provenance"] = provenance
    return payload


# ---------------------------------------------------------------------------
# Canonical SHA (identical semantics to datasheet_pdf / comparison_pdf)
# ---------------------------------------------------------------------------

def canonical_sha256(payload: Dict[str, Any]) -> str:
    """Hash the canonical JSON of ``payload`` — stable across re-renders."""
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


# ---------------------------------------------------------------------------
# Arabic-capable font registration (fail-soft — Rule #21)
# ---------------------------------------------------------------------------

# Candidate TTF paths for an Arabic-capable face. We try a repo-bundled
# font first (portable), then a few common system locations. If NONE is
# found the report renders Latin-only — it still generates everywhere
# (Rule #21), and the section titles fall back to their English label.
_ARABIC_FONT_CANDIDATES: Tuple[str, ...] = (
    os.path.join(os.path.dirname(__file__), "fonts", "NotoNaskhArabic-Regular.ttf"),
    "/usr/share/fonts/truetype/kacst/KacstNaskh.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # not Arabic, last resort
)
_ARABIC_FONT_NAME = "JihadArabic"
_arabic_font_ready: Optional[bool] = None


def _ensure_arabic_font() -> bool:
    """Register the Arabic TTF once; return True if a face is available.

    Idempotent + cached. Registration failures are swallowed (Rule #21 —
    a missing font must not 500 the export); the caller then uses the
    Latin fallback path.
    """
    global _arabic_font_ready
    if _arabic_font_ready is not None:
        return _arabic_font_ready
    for path in _ARABIC_FONT_CANDIDATES:
        try:
            if path and os.path.isfile(path):
                pdfmetrics.registerFont(TTFont(_ARABIC_FONT_NAME, path))
                _arabic_font_ready = True
                return True
        except (OSError, TTFError) as exc:
            logger.warning("Arabic PDF font rejected at %s: %s", path, exc)
            continue
    _arabic_font_ready = False
    return False


def _shape_arabic(text: str) -> Optional[str]:
    """Reshape + bidi-reorder Arabic text for ReportLab's LTR glyph layout.

    ReportLab has no native BiDi / Arabic-shaping engine, so raw Arabic
    renders disconnected + reversed. ``arabic_reshaper`` joins the glyphs
    and ``python-bidi`` reorders them for visual LTR placement. Returns
    ``None`` when either library is missing OR no Arabic font is
    registered — the caller then omits the Arabic line (Rule #36 — never
    render broken glyphs as if they were correct).
    """
    if not _ensure_arabic_font():
        return None
    try:
        import arabic_reshaper  # type: ignore[import-untyped]
        from bidi.algorithm import get_display  # type: ignore[import-untyped]

        return get_display(arabic_reshaper.reshape(text))
    except ImportError:
        return None


# ---------------------------------------------------------------------------
# Public render API
# ---------------------------------------------------------------------------

def render_flight_report_pdf(payload: Dict[str, Any]) -> Tuple[bytes, str]:
    """Render the flight-report dict to ``(pdf_bytes, canonical_sha256)``.

    ``payload`` is a serialised :class:`schemas.FlightReportRequest`
    (``{run, provenance?, title?}``). Pages, in order, each SKIPPED when
    its source data is absent (Rule #36):

      1. Cover + summary  — KPIs + provenance seal (always present).
      2. Trajectory       — altitude / range / Mach / q vs t.
      3. Velocity + attitude — speed + α/β vs t.
      4. Thrust curve + per-stage table — thrust / mass-flow + burn windows.
      5. Acceptance + sidecars — 8 metrics + envelope / g-load / miss / …
      6. Diagnostics      — nav / controller residuals from ``gnc_trace``.

    The footer SHA equals the second return element, so a reviewer can
    re-derive it from the upstream ``RunResponse`` payload.
    """
    sha = canonical_sha256(payload)
    run: Dict[str, Any] = payload.get("run") or {}
    provenance: Dict[str, Any] = payload.get("provenance") or {}
    history: List[Dict[str, Any]] = _history(run)

    styles = _build_styles()
    buf = io.BytesIO()
    title = _report_title(payload)
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=1.6 * cm,
        rightMargin=1.6 * cm,
        topMargin=1.6 * cm,
        bottomMargin=2.0 * cm,
        title=f"{title} — Flight Report",
        author="JIHAD Flight Report",
        subject="6-DoF flight report",
    )

    story: List[Any] = []
    story.extend(_cover_block(payload, run, provenance, styles))
    story.append(Spacer(1, 0.4 * cm))
    story.extend(_summary_block(run, styles))

    # ── Trajectory page ──
    traj = _trajectory_page(history, styles)
    if traj:
        story.append(PageBreak())
        story.extend(traj)

    # ── Velocity + attitude page ──
    vel = _velocity_page(history, styles)
    if vel:
        story.append(PageBreak())
        story.extend(vel)

    # ── Thrust curve + per-stage table page ──
    thrust = _thrust_page(run, history, styles)
    if thrust:
        story.append(PageBreak())
        story.extend(thrust)

    # ── Acceptance + sidecars page ──
    accept = _acceptance_page(run, styles)
    if accept:
        story.append(PageBreak())
        story.extend(accept)

    # ── Diagnostics page (gnc_trace) ──
    diag = _diagnostics_page(run, styles)
    if diag:
        story.append(PageBreak())
        story.extend(diag)

    doc.build(
        story,
        onFirstPage=lambda c, d: _draw_footer(c, d, sha),
        onLaterPages=lambda c, d: _draw_footer(c, d, sha),
    )
    return buf.getvalue(), sha


# ---------------------------------------------------------------------------
# Cover + summary
# ---------------------------------------------------------------------------

def _cover_block(
    payload: Dict[str, Any],
    run: Dict[str, Any],
    provenance: Dict[str, Any],
    styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    vehicle = _report_vehicle_id(payload)
    out: List[Any] = [Paragraph(_escape(_report_title(payload)), styles["title"])]

    ar = _shape_arabic("تقرير طيران — محاكاة 6 درجات حرّيّة")
    if ar:
        out.append(Paragraph(_escape(ar), styles["subtitle_ar"]))
    out.append(Paragraph("6-DoF Flight Report", styles["subtitle"]))
    out.append(Spacer(1, 0.3 * cm))

    # Provenance seal (Rule #67 / #88) — stamp what we actually know.
    snap = run.get("run_snapshot") or {}
    rows: List[List[Any]] = []

    def add(label: str, value: Any) -> None:
        s = _safe_str(value).strip()
        if s:
            rows.append([
                Paragraph(_escape(label), styles["body"]),
                Paragraph(
                    f'<font face="Helvetica-Bold">{_escape(s)}</font>',
                    styles["body"],
                ),
            ])

    add("Vehicle", vehicle)
    add("Preset", run.get("preset"))
    add("Signed vehicle hash", provenance.get("signed_vehicle_hash"))
    add("Catalog snapshot SHA", provenance.get("catalog_snapshot_sha"))
    add("Atmosphere profile", provenance.get("atmosphere_profile"))
    add("Binary version", provenance.get("binary_version"))
    add("Run request hash", snap.get("request_hash"))
    add("Report SHA-256", canonical_sha256(payload))
    reliable = run.get("reliable", True)
    add("Result trust", "reliable" if reliable else "UNRELIABLE — see divergence")

    if rows:
        table = Table(rows, colWidths=[6.0 * cm, 11.0 * cm], hAlign="LEFT")
        table.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1),
             [colors.HexColor("#f8fafc"), colors.white]),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5f5")),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
        ]))
        out.append(Paragraph("Provenance", styles["h2"]))
        out.append(table)

    if not reliable:
        reason = _safe_str(run.get("unreliable_reason")) or "non-physical output"
        out.append(Spacer(1, 0.2 * cm))
        out.append(Paragraph(
            f"⚠ This run failed on a non-physical output ({_escape(reason)}). "
            "The KPIs below are not trustworthy.",
            styles["warn"],
        ))
    return out


def _summary_block(
    run: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    reliable = run.get("reliable", True)

    def kpi(label: str, value: Optional[float], unit: str, decimals: int = 1) -> List[Any]:
        if not reliable or value is None or not _is_finite(value):
            txt = "—"
        else:
            txt = f"{float(value):.{decimals}f} {unit}".strip()
        return [
            Paragraph(_escape(label), styles["kpi_label"]),
            Paragraph(f'<font face="Helvetica-Bold">{_escape(txt)}</font>', styles["kpi_value"]),
        ]

    grid = [
        kpi("Flight time", run.get("final_time"), "s", 2),
        kpi("Apogee", run.get("max_altitude"), "m", 0),
        kpi("Peak dynamic pressure", run.get("peak_q_pa"), "Pa", 0),
        kpi("Peak g-load", run.get("peak_lateral_g"), "g", 1),
        kpi("Integration steps", run.get("steps"), "", 0),
    ]
    # Impact event kind (honest — Rule #56).
    impact = run.get("impact_event") or {}
    kind = _safe_str(impact.get("kind"))
    if kind:
        grid.append([
            Paragraph("End-of-run event", styles["kpi_label"]),
            Paragraph(f'<font face="Helvetica-Bold">{_escape(kind)}</font>', styles["kpi_value"]),
        ])

    table = Table(grid, colWidths=[8.5 * cm, 8.5 * cm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5f5")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
    ]))
    return [Paragraph("Summary", styles["h2"]), table]


# ---------------------------------------------------------------------------
# Trajectory page
# ---------------------------------------------------------------------------

def _trajectory_page(
    history: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    if len(history) < 2:
        return []
    ts = [_snap_t(s) for s in history]
    alt = [_get(s, "altitude") for s in history]
    rng = [_range_m(s) for s in history]
    mach = [_get(s, "mach") for s in history]
    q = [_get(s, "dynamic_pressure") for s in history]

    panels: List[Tuple[str, str, List[float]]] = []
    if _any_finite(alt):
        panels.append(("Altitude", "m", alt))
    if _any_finite(rng):
        panels.append(("Ground range", "m", rng))
    if _any_finite(mach):
        panels.append(("Mach", "", mach))
    if _any_finite(q):
        panels.append(("Dynamic pressure", "Pa", q))
    if not panels:
        return []

    png = _plot_stacked(ts, panels, xlabel="time (s)")
    if png is None:
        return []
    out: List[Any] = [
        Paragraph("Trajectory", styles["h2"]),
        _png_image(png),
    ]
    ar = _shape_arabic("المسار: الارتفاع / المدى / ماخ / الضغط الديناميكيّ مقابل الزمن")
    if ar:
        out.append(Paragraph(_escape(ar), styles["caption_ar"]))
    return out


# ---------------------------------------------------------------------------
# Velocity + attitude page
# ---------------------------------------------------------------------------

def _velocity_page(
    history: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    if len(history) < 2:
        return []
    ts = [_snap_t(s) for s in history]
    speed = [_speed_mps(s) for s in history]
    alpha = [_deg(_get(s, "alpha")) for s in history]
    beta = [_deg(_get(s, "beta")) for s in history]

    panels: List[Tuple[str, str, List[float]]] = []
    if _any_finite(speed):
        panels.append(("Speed", "m/s", speed))
    if _any_finite(alpha):
        panels.append(("Angle of attack α", "deg", alpha))
    if _any_finite(beta):
        panels.append(("Sideslip β", "deg", beta))
    if not panels:
        return []

    png = _plot_stacked(ts, panels, xlabel="time (s)")
    if png is None:
        return []
    out: List[Any] = [
        Paragraph("Velocity & incidence", styles["h2"]),
        _png_image(png),
    ]
    ar = _shape_arabic("السرعة وزوايا الورود والانحراف الجانبيّ مقابل الزمن")
    if ar:
        out.append(Paragraph(_escape(ar), styles["caption_ar"]))
    return out


# ---------------------------------------------------------------------------
# Thrust curve + per-stage table page
# ---------------------------------------------------------------------------

def _thrust_page(
    run: Dict[str, Any],
    history: List[Dict[str, Any]],
    styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    if len(history) < 2:
        return []
    ts = [_snap_t(s) for s in history]
    thrust = [_get(s, "thrust") for s in history]
    mass_flow = [_get(s, "mass_flow") for s in history]
    # Cumulative impulse via trapezoid over the thrust curve.
    cum_impulse = _cumulative_trapz(ts, thrust)

    panels: List[Tuple[str, str, List[float]]] = []
    if _any_finite(thrust) and any(_is_finite(v) and v > 1.0 for v in thrust):
        panels.append(("Thrust", "N", thrust))
    if _any_finite(mass_flow) and any(_is_finite(v) and v > 0.0 for v in mass_flow):
        panels.append(("Mass flow", "kg/s", mass_flow))
    if _any_finite(cum_impulse) and cum_impulse[-1] > 0:
        panels.append(("Cumulative impulse", "N·s", cum_impulse))

    # If there is no thrust at all (unpowered glide) there is no thrust
    # page (Rule #36 — nothing to draw, not a flat zero line).
    if not panels:
        return []

    out: List[Any] = [Paragraph("Propulsion", styles["h2"])]
    png = _plot_stacked(ts, panels, xlabel="time (s)")
    if png is not None:
        out.append(_png_image(png))

    # Per-stage / per-burn table reconstructed from thrust + mass windows.
    windows = _reconstruct_burn_windows(history)
    if len(windows) > 1:
        out.append(Spacer(1, 0.3 * cm))
        out.append(Paragraph("Per-stage propulsion", styles["h3"]))
        out.append(_burn_window_table(windows, styles))
    return out


# ---------------------------------------------------------------------------
# Acceptance + sidecars page
# ---------------------------------------------------------------------------

def _acceptance_page(
    run: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    out: List[Any] = []

    acc = run.get("acceptance")
    if isinstance(acc, dict):
        rows = [
            ("Rise time", acc.get("rise_time_s"), "s", 3),
            ("Settling time", acc.get("settling_time_s"), "s", 3),
            ("Overshoot", acc.get("overshoot_pct"), "%", 1),
            ("Steady-state error", acc.get("steady_state_error_pct"), "%", 2),
            ("Gain margin", acc.get("gain_margin_db"), "dB", 1),
            ("Phase margin", acc.get("phase_margin_deg"), "°", 1),
            ("Cross-coupling", acc.get("cross_coupling_pct"), "%", 1),
            ("Command-to-motion lag", acc.get("command_to_motion_lag_ms"), "ms", 1),
        ]
        tbl = _labelled_value_table(rows, styles)
        if tbl is not None:
            out.append(Paragraph("Controller acceptance (Rule #17)", styles["h2"]))
            out.append(tbl)
            out.append(Spacer(1, 0.35 * cm))

    # Compact sidecar summaries (each skipped when its report is absent).
    sidecar_specs: List[Tuple[str, str, List[Tuple[str, Any, str, int]]]] = []

    env = run.get("envelope")
    if isinstance(env, dict):
        sidecar_specs.append(("Envelope", "envelope", [
            ("Peak Q", env.get("peak_q_pa"), "Pa", 0),
            ("Peak range", env.get("peak_range_m"), "m", 0),
            ("Peak altitude", env.get("peak_altitude_m"), "m", 0),
            ("Violated", 1.0 if env.get("violated") else 0.0, "bool", 0),
        ]))

    miss = run.get("miss")
    if isinstance(miss, dict):
        sidecar_specs.append(("Miss", "miss", [
            ("Miss distance", miss.get("miss_distance_m"), "m", 2),
            ("Vertical miss", miss.get("miss_vertical_m"), "m", 2),
            ("Min range", miss.get("min_range_m"), "m", 2),
        ]))

    prop = run.get("propulsion")
    if isinstance(prop, dict):
        sidecar_specs.append(("Propulsion", "propulsion", [
            ("Burn time", prop.get("burn_time_s"), "s", 2),
            ("Total impulse", prop.get("total_impulse_Ns"), "N·s", 0),
            ("Propellant", prop.get("propellant_consumed_kg"), "kg", 2),
            ("Avg Isp", prop.get("avg_isp_s"), "s", 0),
        ]))

    for heading, _key, rows in sidecar_specs:
        tbl = _labelled_value_table(
            [(r[0], r[1], r[2], r[3]) for r in rows], styles,
        )
        if tbl is not None:
            out.append(Paragraph(heading, styles["h3"]))
            out.append(tbl)
            out.append(Spacer(1, 0.25 * cm))

    return out


# ---------------------------------------------------------------------------
# Diagnostics page (gnc_trace)
# ---------------------------------------------------------------------------

def _diagnostics_page(
    run: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    trace = run.get("gnc_trace")
    if not isinstance(trace, list) or len(trace) < 2:
        return []

    ts = [_get(s, "t") for s in trace]
    # Pull a couple of controller-health series when present (nested dicts
    # vary by backend; we probe common keys and skip what is absent).
    def series(path: Sequence[str]) -> List[float]:
        out: List[float] = []
        for s in trace:
            node: Any = s
            for key in path:
                node = node.get(key) if isinstance(node, dict) else None
            out.append(_to_float(node))
        return out

    panels: List[Tuple[str, str, List[float]]] = []
    for label, unit, path in (
        ("Nav position σ", "m", ("nav", "pos_sigma_m")),
        ("Guidance accel cmd", "m/s²", ("guidance", "accel_cmd_mps2")),
        ("Control effort ‖u‖", "", ("control", "effort_norm")),
    ):
        s = series(path)
        if _any_finite(s):
            panels.append((label, unit, s))

    if not panels:
        return []
    png = _plot_stacked(ts, panels, xlabel="time (s)")
    if png is None:
        return []
    return [
        Paragraph("GNC diagnostics", styles["h2"]),
        _png_image(png),
    ]


# ---------------------------------------------------------------------------
# Per-burn window reconstruction (mirror of the TS stagePropulsionTimeline)
# ---------------------------------------------------------------------------

_IGNITION_ON_THRUST_N = 1000.0
_IGNITION_OFF_THRUST_N = 100.0


def _reconstruct_burn_windows(
    history: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Reconstruct motor-burn windows from thrust + mass discontinuities.

    Mirror of ``web/src/lib/stagePropulsionTimeline.ts`` so the PDF table
    and the wizard table agree (Rule #14 cross-language parity in spirit,
    Rule #23 shared idiom). Propellant is the mass delta across each
    window (derived, Rule #37); ``None`` when mass is unavailable
    (Rule #36 — no fabricated zero).
    """
    if len(history) < 2:
        return []
    windows: List[Dict[str, Any]] = []
    is_open = False
    start = 0
    ordinal = 0

    def close(end: int) -> None:
        nonlocal ordinal
        seg = history[start:end + 1]
        if not seg:
            return
        ts = [_snap_t(s) for s in seg]
        thrust = [_get(s, "thrust") for s in seg]
        impulse = _trapz(ts, [v if _is_finite(v) else 0.0 for v in thrust])
        peak = max((v for v in thrust if _is_finite(v)), default=0.0)
        m0 = _get(seg[0], "mass")
        m1 = _get(seg[-1], "mass")
        propellant: Optional[float] = None
        if _is_finite(m0) and _is_finite(m1) and m0 >= m1:
            propellant = m0 - m1
        ordinal += 1
        windows.append({
            "index": ordinal,
            "ignition_s": _snap_t(seg[0]),
            "burnout_s": _snap_t(seg[-1]),
            "duration_s": _snap_t(seg[-1]) - _snap_t(seg[0]),
            "peak_thrust_n": peak,
            "impulse_ns": impulse,
            "propellant_kg": propellant,
        })

    for i, s in enumerate(history):
        thrust = _get(s, "thrust")
        thrust = thrust if _is_finite(thrust) else 0.0
        if not is_open and thrust > _IGNITION_ON_THRUST_N:
            is_open = True
            start = i
        elif is_open and thrust < _IGNITION_OFF_THRUST_N:
            close(i)
            is_open = False
    if is_open:
        close(len(history) - 1)
    return windows


def _burn_window_table(
    windows: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> Table:
    header = ["burn", "ignite (s)", "burnout (s)", "dur (s)",
              "peak (kN)", "impulse (kN·s)", "prop (kg)"]
    rows: List[List[Any]] = [[Paragraph(f'<b>{h}</b>', styles["cell"]) for h in header]]
    for w in windows:
        prop = w.get("propellant_kg")
        rows.append([
            Paragraph(f"#{w['index']}", styles["cell"]),
            Paragraph(f"{w['ignition_s']:.2f}", styles["cell"]),
            Paragraph(f"{w['burnout_s']:.2f}", styles["cell"]),
            Paragraph(f"{w['duration_s']:.2f}", styles["cell"]),
            Paragraph(f"{w['peak_thrust_n'] / 1000.0:.1f}", styles["cell"]),
            Paragraph(f"{w['impulse_ns'] / 1000.0:.1f}", styles["cell"]),
            Paragraph("—" if prop is None else f"{prop:.2f}", styles["cell"]),
        ])
    table = Table(rows, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f8fafc")]),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5f5")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
    ]))
    return table


# ---------------------------------------------------------------------------
# matplotlib plotting (design/server only — Rule #6)
# ---------------------------------------------------------------------------

def _plot_stacked(
    xs: List[float],
    panels: List[Tuple[str, str, List[float]]],
    xlabel: str,
) -> Optional[bytes]:
    """Render a vertical stack of small line charts to PNG bytes.

    One subplot per (title, unit, ys) tuple sharing the x axis. Returns
    ``None`` (skip the whole figure) if matplotlib is unavailable or the
    input is degenerate — the caller then omits the page (Rule #36).
    Non-finite y values are masked so a NaN tick doesn't blank the trace.
    """
    if not panels or len(xs) < 2:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")  # headless; no display needed on the server
        import matplotlib.pyplot as plt
    except ImportError:
        return None

    fig = None
    try:
        n = len(panels)
        fig, axes = plt.subplots(
            n, 1, figsize=(7.0, 1.7 * n + 0.4), sharex=True, squeeze=False,
        )
        for i, (title, unit, ys) in enumerate(panels):
            ax = axes[i][0]
            mx = [x for x, y in zip(xs, ys) if _is_finite(y)]
            my = [y for y in ys if _is_finite(y)]
            if len(mx) >= 2:
                ax.plot(mx, my, color="#0284c7", linewidth=1.1)
            ax.set_ylabel(f"{title}\n({unit})" if unit else title, fontsize=8)
            ax.tick_params(labelsize=7)
            ax.grid(True, alpha=0.25, linewidth=0.4)
        axes[-1][0].set_xlabel(xlabel, fontsize=8)
        fig.tight_layout(pad=0.6)
        out = io.BytesIO()
        fig.savefig(out, format="png", dpi=130)
        return out.getvalue()
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        # Plotting is an optional report section.  The omission is made
        # observable in the server log instead of being silently confused
        # with a report that never had time-series data.
        logger.exception("flight-report plot omitted: %s", exc)
        return None
    finally:
        if fig is not None:
            plt.close(fig)


def _png_image(png: bytes) -> Image:
    """Wrap PNG bytes in a width-fitted ReportLab Image flowable."""
    img = Image(io.BytesIO(png))
    # Fit to the text frame width (A4 minus 2×1.6 cm margins ≈ 17.7 cm),
    # preserving aspect ratio.
    max_w = 17.4 * cm
    if img.drawWidth > max_w:
        scale = max_w / img.drawWidth
        img.drawWidth *= scale
        img.drawHeight *= scale
    return img


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def _build_styles() -> Dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    arabic_font = _ARABIC_FONT_NAME if _ensure_arabic_font() else "Helvetica"
    return {
        "title": ParagraphStyle(
            "title", parent=base["Title"], fontSize=20, leading=24,
            textColor=colors.HexColor("#0f172a"),
        ),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base["Normal"], fontSize=10, leading=13,
            textColor=colors.HexColor("#475569"),
        ),
        "subtitle_ar": ParagraphStyle(
            "subtitle_ar", parent=base["Normal"], fontSize=11, leading=15,
            textColor=colors.HexColor("#475569"), fontName=arabic_font,
            alignment=2,  # right-align Arabic
        ),
        "h2": ParagraphStyle(
            "h2", parent=base["Heading2"], fontSize=13, leading=16,
            textColor=colors.HexColor("#0f172a"), spaceBefore=2, spaceAfter=5,
        ),
        "h3": ParagraphStyle(
            "h3", parent=base["Heading3"], fontSize=10.5, leading=13,
            textColor=colors.HexColor("#1e293b"), spaceBefore=2, spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "body", parent=base["Normal"], fontSize=9.5, leading=12,
            textColor=colors.HexColor("#0f172a"),
        ),
        "cell": ParagraphStyle(
            "cell", parent=base["Normal"], fontSize=8, leading=10,
            textColor=colors.HexColor("#0f172a"),
        ),
        "kpi_label": ParagraphStyle(
            "kpi_label", parent=base["Normal"], fontSize=9.5, leading=12,
            textColor=colors.HexColor("#64748b"),
        ),
        "kpi_value": ParagraphStyle(
            "kpi_value", parent=base["Normal"], fontSize=10.5, leading=13,
            textColor=colors.HexColor("#0f172a"),
        ),
        "caption_ar": ParagraphStyle(
            "caption_ar", parent=base["Normal"], fontSize=9, leading=12,
            textColor=colors.HexColor("#64748b"), fontName=arabic_font,
            alignment=2,
        ),
        "warn": ParagraphStyle(
            "warn", parent=base["Normal"], fontSize=9.5, leading=12,
            textColor=colors.HexColor("#b91c1c"),
        ),
        "muted": ParagraphStyle(
            "muted", parent=base["Normal"], fontSize=8, leading=11,
            textColor=colors.HexColor("#64748b"),
        ),
    }


# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------

def _draw_footer(canvas_obj: Any, doc: Any, sha: str) -> None:
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica", 7)
    canvas_obj.setFillColorRGB(0.4, 0.45, 0.55)
    width = doc.pagesize[0]
    y = 1.0 * cm
    canvas_obj.drawString(
        1.6 * cm, y, f"JIHAD flight report · SHA-256: {sha[:32]}…",
    )
    canvas_obj.drawRightString(
        width - 1.6 * cm, y,
        f"Generated by JIHAD · page {canvas_obj.getPageNumber()}",
    )
    canvas_obj.restoreState()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _history(run: Dict[str, Any]) -> List[Dict[str, Any]]:
    h = run.get("history")
    if isinstance(h, list) and h:
        return [s for s in h if isinstance(s, dict)]
    # Legacy alias.
    t = run.get("trajectory")
    if isinstance(t, list) and t:
        return [s for s in t if isinstance(s, dict)]
    return []


def _labelled_value_table(
    rows: List[Tuple[str, Any, str, int]],
    styles: Dict[str, ParagraphStyle],
) -> Optional[Table]:
    """Build a 2-col label/value table. Rows whose value is non-finite
    still render with '—' (honest — Rule #36). Returns None only when
    EVERY row is unavailable (nothing worth a heading)."""
    data: List[List[Any]] = []
    any_present = False
    for label, value, unit, decimals in rows:
        if unit == "bool":
            txt = "yes" if bool(value) else "no"
            any_present = True
        elif value is None or not _is_finite(value):
            txt = "—"
        else:
            txt = f"{float(value):.{decimals}f} {unit}".strip()
            any_present = True
        data.append([
            Paragraph(_escape(label), styles["body"]),
            Paragraph(f'<font face="Helvetica-Bold">{_escape(txt)}</font>', styles["body"]),
        ])
    if not any_present:
        return None
    table = Table(data, colWidths=[8.5 * cm, 8.5 * cm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1),
         [colors.HexColor("#f8fafc"), colors.white]),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5f5")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
    ]))
    return table


def _report_vehicle_id(payload: Dict[str, Any]) -> str:
    prov = payload.get("provenance") or {}
    vid = _safe_str(prov.get("vehicle_id")).strip()
    if vid:
        return vid
    run = payload.get("run") or {}
    return _safe_str(run.get("preset")).strip() or "vehicle"


def _report_title(payload: Dict[str, Any]) -> str:
    title = _safe_str(payload.get("title")).strip()
    if title:
        return title
    return _report_vehicle_id(payload)


def _snap_t(s: Dict[str, Any]) -> float:
    return _get(s, "t")


def _range_m(s: Dict[str, Any]) -> float:
    pos = s.get("pos_ned")
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        n, e = _to_float(pos[0]), _to_float(pos[1])
        if _is_finite(n) and _is_finite(e):
            return math.hypot(n, e)
    return float("nan")


def _speed_mps(s: Dict[str, Any]) -> float:
    vel = s.get("vel_ned")
    if isinstance(vel, (list, tuple)) and len(vel) >= 3:
        vals = [_to_float(v) for v in vel[:3]]
        if all(_is_finite(v) for v in vals):
            return math.sqrt(sum(v * v for v in vals))
    return float("nan")


def _deg(rad: float) -> float:
    return rad * 180.0 / math.pi if _is_finite(rad) else float("nan")


def _get(s: Dict[str, Any], key: str) -> float:
    return _to_float(s.get(key))


def _to_float(v: Any) -> float:
    try:
        if v is None or isinstance(v, bool):
            return float("nan")
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def _is_finite(v: Any) -> bool:
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _any_finite(xs: Sequence[float]) -> bool:
    return any(_is_finite(x) for x in xs)


def _trapz(xs: Sequence[float], ys: Sequence[float]) -> float:
    acc = 0.0
    for i in range(1, len(xs)):
        dt = xs[i] - xs[i - 1]
        if dt > 0:
            acc += 0.5 * (ys[i] + ys[i - 1]) * dt
    return acc


def _cumulative_trapz(xs: Sequence[float], ys: Sequence[float]) -> List[float]:
    out: List[float] = [0.0] * len(xs)
    acc = 0.0
    for i in range(1, len(xs)):
        dt = xs[i] - xs[i - 1]
        y0 = ys[i - 1] if _is_finite(ys[i - 1]) else 0.0
        y1 = ys[i] if _is_finite(ys[i]) else 0.0
        if dt > 0:
            acc += 0.5 * (y0 + y1) * dt
        out[i] = acc
    return out


def _safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _safe_filename(value: str) -> str:
    keep = "-_."
    return "".join(c if (c.isalnum() or c in keep) else "_" for c in value) or "vehicle"


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
