"""PDF rendering for the Compare Workbench (R3.11.5).

Produces a reviewer-friendly PDF of the multi-flight comparison report,
optionally with a paired Monte Carlo statistics section.

Determinism contract
--------------------
Re-running ``render_comparison_pdf`` against the same payload returns a PDF
whose **content** is bit-identical (same text, same tables, same SHA in the
footer). ReportLab embeds a few timestamp-style markers in the PDF binary
itself (``/CreationDate``, ``/ModDate``, document ID) which we cannot easily
eliminate without reaching into the low-level ``PDFDocument`` API — so the
binary itself is not bit-stable across calls. Instead, this module returns
``(pdf_bytes, canonical_sha256)`` where ``canonical_sha256`` is the SHA-256
of the canonicalised JSON payload (sorted keys, no whitespace). The same
hash is rendered into the PDF footer so a reviewer can re-derive it from
the source ``/api/gcs/comparison`` + ``/api/gcs/comparison/paired_mc``
responses without re-running the export.

@req SR-CMP-PDF-001 SR-CMP-PDF-002
"""
from __future__ import annotations

import hashlib
import io
import json
from typing import Any, Dict, List, Optional, Tuple

from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import (  # type: ignore[import-untyped]
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import cm  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .paired_mc import KPI_LABELS


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def canonical_sha256(payload: Dict[str, Any]) -> str:
    """Hash the canonical JSON of ``payload`` — stable across re-renders."""
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def render_comparison_pdf(
    comparison: Dict[str, Any],
    paired: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, str]:
    """Render the report and return ``(pdf_bytes, canonical_sha256)``.

    ``comparison`` must match the shape of ``GET /api/gcs/comparison`` —
    ``{columns, deltas, recommendationsSummary}``. ``paired`` (optional)
    must match ``GET /api/gcs/comparison/paired_mc``.
    """
    # Compute the canonical hash before laying anything out — it gets
    # rendered into the footer.
    canonical_input = {"comparison": comparison, "paired": paired}
    sha = canonical_sha256(canonical_input)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=1.5 * cm,
        rightMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.8 * cm,
        title="JIHAD Comparison Report",
        author="JIHAD Compare Workbench",
        subject=f"Comparison of {len(comparison.get('columns', []))} flights",
    )
    styles = _build_styles()
    flow: List[Any] = []

    flow.extend(_title_block(comparison, paired, styles))
    flow.append(Spacer(1, 0.4 * cm))
    flow.extend(_metadata_table(comparison, styles))
    flow.append(Spacer(1, 0.6 * cm))
    flow.extend(_kpi_matrix(comparison, styles))

    if paired:
        flow.append(PageBreak())
        flow.extend(_paired_mc_section(paired, styles))

    flow.append(Spacer(1, 0.6 * cm))
    flow.extend(_recommendations_section(comparison, styles))

    # Render with a footer-stamped page template carrying the canonical SHA.
    doc.build(
        flow,
        onFirstPage=lambda c, d: _draw_footer(c, d, sha),
        onLaterPages=lambda c, d: _draw_footer(c, d, sha),
    )
    return buf.getvalue(), sha


# ---------------------------------------------------------------------------
# Layout building blocks
# ---------------------------------------------------------------------------

def _build_styles() -> Dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "title", parent=base["Title"], fontSize=18, leading=22,
            textColor=colors.HexColor("#0f172a"),
        ),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base["Normal"], fontSize=10, leading=13,
            textColor=colors.HexColor("#475569"),
        ),
        "h2": ParagraphStyle(
            "h2", parent=base["Heading2"], fontSize=13, leading=16,
            textColor=colors.HexColor("#0f172a"),
        ),
        "h3": ParagraphStyle(
            "h3", parent=base["Heading3"], fontSize=10.5, leading=13,
            textColor=colors.HexColor("#1e293b"),
        ),
        "body": ParagraphStyle(
            "body", parent=base["Normal"], fontSize=9, leading=12,
            textColor=colors.HexColor("#0f172a"),
        ),
        "muted": ParagraphStyle(
            "muted", parent=base["Normal"], fontSize=8, leading=11,
            textColor=colors.HexColor("#64748b"),
        ),
        "mono": ParagraphStyle(
            "mono", parent=base["Code"], fontSize=8, leading=11,
            textColor=colors.HexColor("#1e293b"),
        ),
    }


def _title_block(
    comparison: Dict[str, Any],
    paired: Optional[Dict[str, Any]],
    styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    n = len(comparison.get("columns", []))
    sub = f"{n} flights compared side-by-side"
    if paired:
        sub += f" · paired MC across {paired.get('nPairsUsed', 0)} pairs"
    return [
        Paragraph("JIHAD — Comparison Report", styles["title"]),
        Paragraph(sub, styles["subtitle"]),
    ]


def _metadata_table(
    comparison: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    cols = comparison.get("columns", [])
    if not cols:
        return [Paragraph("No flights in the comparison set.", styles["muted"])]

    rows: List[List[Any]] = [[
        Paragraph("<b>#</b>", styles["body"]),
        Paragraph("<b>Mission</b>", styles["body"]),
        Paragraph("<b>Rocket</b>", styles["body"]),
        Paragraph("<b>Status</b>", styles["body"]),
        Paragraph("<b>Flight ID</b>", styles["body"]),
    ]]
    for i, col in enumerate(cols):
        rows.append([
            Paragraph("baseline" if i == 0 else str(i), styles["body"]),
            Paragraph(_safe_str(col.get("missionName")), styles["body"]),
            Paragraph(_safe_str(col.get("rocketId")), styles["body"]),
            Paragraph(_safe_str(col.get("status")), styles["body"]),
            Paragraph(_safe_str(col.get("flightId")), styles["mono"]),
        ])
    table = Table(
        rows, colWidths=[1.5 * cm, 5.0 * cm, 3.5 * cm, 2.5 * cm, 5.5 * cm],
        hAlign="LEFT",
    )
    table.setStyle(_table_style(header_rows=1))
    return [Paragraph("Flights", styles["h2"]), Spacer(1, 0.15 * cm), table]


def _kpi_matrix(
    comparison: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    cols = comparison.get("columns", [])
    deltas = comparison.get("deltas", [])
    if not cols or not deltas:
        return [Paragraph("No KPI data available.", styles["muted"])]

    header: List[Any] = [Paragraph("<b>KPI</b>", styles["body"])]
    for i, col in enumerate(cols):
        label = _safe_str(col.get("missionName")) or _safe_str(col.get("flightId"))
        suffix = " (base)" if i == 0 else ""
        header.append(Paragraph(f"<b>{label}{suffix}</b>", styles["body"]))
    rows: List[List[Any]] = [header]

    for delta_row in deltas:
        key = delta_row.get("key", "?")
        label_obj = KPI_LABELS.get(key)
        label = label_obj.label if label_obj else key
        unit = label_obj.unit if label_obj else ""
        row: List[Any] = [Paragraph(label + (f" ({unit})" if unit else ""), styles["body"])]
        for i, cell in enumerate(delta_row.get("values", [])):
            value = cell.get("value")
            pct = cell.get("deltaPct")
            value_str = _fmt_number(value, unit)
            if i == 0 or pct is None:
                row.append(Paragraph(value_str, styles["body"]))
            else:
                sign = "+" if pct >= 0 else ""
                pct_str = f"{sign}{pct:.1f}%"
                row.append(Paragraph(f"{value_str}<br/><font size=7 color=\"#64748b\">{pct_str}</font>", styles["body"]))
        rows.append(row)

    n_cols = 1 + len(cols)
    available = 18.0 * cm
    label_w = 4.5 * cm
    data_w = (available - label_w) / max(1, len(cols))
    widths = [label_w] + [data_w] * len(cols)
    if n_cols > len(widths):  # safety pad
        widths += [data_w] * (n_cols - len(widths))
    table = Table(rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(_table_style(header_rows=1))
    return [Paragraph("KPI matrix", styles["h2"]), Spacer(1, 0.15 * cm), table]


def _paired_mc_section(
    paired: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    block: List[Any] = [Paragraph("Paired Monte Carlo", styles["h2"])]
    block.append(Spacer(1, 0.1 * cm))
    block.append(Paragraph(
        f"n requested = {paired.get('nPairsRequested', '?')}, "
        f"n used = {paired.get('nPairsUsed', '?')} pairs · two-tailed paired t-test (α = 0.05).",
        styles["muted"],
    ))
    warnings = paired.get("warnings") or []
    for warning in warnings:
        block.append(Paragraph(f"⚠ {warning}", styles["muted"]))
    block.append(Spacer(1, 0.2 * cm))

    # Group ID echo
    group_a = paired.get("groupA") or []
    group_b = paired.get("groupB") or []
    if group_a and group_b:
        ga = ", ".join(_safe_str(g.get("flightId")) for g in group_a)
        gb = ", ".join(_safe_str(g.get("flightId")) for g in group_b)
        block.append(Paragraph(f"<b>Group A (baseline)</b>: {ga}", styles["body"]))
        block.append(Paragraph(f"<b>Group B (challenger)</b>: {gb}", styles["body"]))
        block.append(Spacer(1, 0.2 * cm))

    # Stats table
    header: List[Any] = [
        Paragraph("<b>KPI</b>", styles["body"]),
        Paragraph("<b>n</b>", styles["body"]),
        Paragraph("<b>mean A</b>", styles["body"]),
        Paragraph("<b>mean B</b>", styles["body"]),
        Paragraph("<b>Δ (B−A)</b>", styles["body"]),
        Paragraph("<b>95% CI</b>", styles["body"]),
        Paragraph("<b>p</b>", styles["body"]),
        Paragraph("<b>sig?</b>", styles["body"]),
    ]
    rows: List[List[Any]] = [header]
    sig_row_indexes: List[int] = []
    for i, kpi in enumerate(paired.get("kpis", []), start=1):
        key = kpi.get("key", "?")
        label_obj = KPI_LABELS.get(key)
        label = label_obj.label if label_obj else key
        unit = label_obj.unit if label_obj else ""
        ci_low = kpi.get("ci95Low")
        ci_high = kpi.get("ci95High")
        ci_str = (
            f"[{_fmt_number(ci_low, unit)}, {_fmt_number(ci_high, unit)}]"
            if ci_low is not None and ci_high is not None
            else "—"
        )
        sig = kpi.get("significant5pct")
        sig_str = "✓" if sig else ("·" if sig is False else "—")
        if sig:
            sig_row_indexes.append(i)
        rows.append([
            Paragraph(label, styles["body"]),
            Paragraph(_safe_str(kpi.get("n")), styles["body"]),
            Paragraph(_fmt_number(kpi.get("meanA"), unit), styles["body"]),
            Paragraph(_fmt_number(kpi.get("meanB"), unit), styles["body"]),
            Paragraph(_fmt_number(kpi.get("meanDelta"), unit), styles["body"]),
            Paragraph(ci_str, styles["body"]),
            Paragraph(_fmt_pvalue(kpi.get("pValue")), styles["body"]),
            Paragraph(sig_str, styles["body"]),
        ])

    widths = [4.2 * cm, 1.0 * cm, 2.2 * cm, 2.2 * cm, 2.2 * cm, 3.6 * cm, 1.6 * cm, 1.0 * cm]
    table = Table(rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
    style = _table_style(header_rows=1)
    # Highlight significant rows (light green tint).
    for idx in sig_row_indexes:
        style.add("BACKGROUND", (0, idx), (-1, idx), colors.HexColor("#dcfce7"))
    table.setStyle(style)
    block.append(table)
    block.append(Spacer(1, 0.15 * cm))
    block.append(Paragraph(
        "Pairs are formed positionally — A[i] is paired with B[i]. "
        "The test assumes both flights in a pair used the same dispersion seed; "
        "this is the operator's responsibility to ensure.",
        styles["muted"],
    ))
    return block


def _recommendations_section(
    comparison: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    recs = comparison.get("recommendationsSummary", [])
    if not recs:
        return [
            Paragraph("Recommendations", styles["h2"]),
            Spacer(1, 0.1 * cm),
            Paragraph("All flights stayed within their rule envelopes.", styles["muted"]),
        ]
    block: List[Any] = [Paragraph("Recommendations", styles["h2"]), Spacer(1, 0.15 * cm)]
    for rec in recs:
        title = _safe_str(rec.get("title"))
        sev = _safe_str(rec.get("severity"))
        fired = rec.get("fired_in") or []
        action = rec.get("action")
        block.append(Paragraph(
            f"<b>[{sev}] {title}</b> — fired in {len(fired)} flight(s)",
            styles["h3"],
        ))
        if action:
            block.append(Paragraph(f"Suggested action: {_safe_str(action)}", styles["body"]))
        if fired:
            block.append(Paragraph(
                f"<font color=\"#64748b\">flight ids: {', '.join(_safe_str(f) for f in fired)}</font>",
                styles["muted"],
            ))
        block.append(Spacer(1, 0.15 * cm))
    return block


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _table_style(header_rows: int = 1) -> TableStyle:
    return TableStyle([
        ("FONTNAME", (0, 0), (-1, header_rows - 1), "Helvetica-Bold"),
        ("BACKGROUND", (0, 0), (-1, header_rows - 1), colors.HexColor("#f1f5f9")),
        ("TEXTCOLOR", (0, 0), (-1, header_rows - 1), colors.HexColor("#0f172a")),
        ("LINEBELOW", (0, header_rows - 1), (-1, header_rows - 1), 0.5, colors.HexColor("#94a3b8")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LINEABOVE", (0, header_rows), (-1, header_rows), 0.25, colors.HexColor("#e2e8f0")),
        ("ROWBACKGROUNDS", (0, header_rows), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ])


def _draw_footer(canvas_obj: Any, doc: Any, sha: str) -> None:
    """Footer with canonical SHA-256 + page number on every page."""
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica", 7)
    canvas_obj.setFillColorRGB(0.4, 0.45, 0.55)
    width = doc.pagesize[0]
    y = 1.0 * cm
    canvas_obj.drawString(
        1.5 * cm, y,
        f"JIHAD compare · canonical SHA-256: {sha[:32]}…",
    )
    canvas_obj.drawRightString(
        width - 1.5 * cm, y,
        f"page {canvas_obj.getPageNumber()}",
    )
    canvas_obj.restoreState()


def _fmt_number(value: Any, unit: str = "") -> str:
    if value is None:
        return "—"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return _safe_str(value)
    if abs(f) >= 100:
        digits = 0
    elif abs(f) >= 10:
        digits = 1
    else:
        digits = 2
    out = f"{f:.{digits}f}"
    if unit:
        out = f"{out} {unit}"
    return out


def _fmt_pvalue(p: Any) -> str:
    if p is None:
        return "—"
    try:
        f = float(p)
    except (TypeError, ValueError):
        return _safe_str(p)
    if f < 1e-4:
        return "<1e-4"
    if f < 1e-3:
        return f"{f:.1e}"
    return f"{f:.3f}"


def _safe_str(v: Any) -> str:
    if v is None:
        return "—"
    return str(v)


def _json_default(o: Any) -> Any:
    """JSON serialiser fallback for objects that aren't primitives.

    Floats / ints / strings / bools / None / lists / dicts already round-trip
    natively. Anything else gets coerced to ``str(o)`` so the canonical hash
    is stable even when an analysis dict contains, say, numpy scalars (the
    server already coerces these but defending in depth keeps the hash
    insulated from future shape drift).
    """
    return str(o)
