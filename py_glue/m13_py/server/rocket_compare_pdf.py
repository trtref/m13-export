"""Rocket comparison PDF generator.

Endpoint: ``GET /api/rockets/compare.pdf?ids=aim9_lite,meteor_lite,...``
Response: ``application/pdf`` side-by-side comparison table (A4 landscape).

Determinism contract
--------------------
Same as :mod:`comparison_pdf` and :mod:`datasheet_pdf` — the PDF binary
itself is not bit-stable (ReportLab embeds ``/CreationDate`` etc.), but
:func:`render_comparison_pdf` returns ``(pdf_bytes, canonical_sha256)``
where the SHA hashes the canonical JSON of the source payload (sorted
keys, no whitespace). The hash is stamped into the PDF footer and
re-emitted in the ``X-Comparison-SHA256`` response header.

@req SR-COMPARE-PDF-001
"""
from __future__ import annotations

import hashlib
import io
import json
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4, landscape  # type: ignore[import-untyped]
from reportlab.lib.styles import (  # type: ignore[import-untyped]
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import cm  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from . import rocket_product

# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/rockets", tags=["rockets"])


@router.get("/compare.pdf")
def get_comparison_pdf(
    ids: str = Query(..., description="Comma-separated rocket IDs"),
) -> StreamingResponse:
    """Render and stream a side-by-side rocket comparison PDF.

    Query param ``ids`` is a comma-separated list of 2–6 rocket IDs.
    Each ID is resolved via :func:`rocket_product.build_product_card`;
    an unknown ID propagates as ``404``.
    """
    rocket_ids = [x.strip() for x in ids.split(",") if x.strip()]
    if len(rocket_ids) < 2:
        raise HTTPException(422, "Need at least 2 rocket IDs")
    if len(rocket_ids) > 6:
        raise HTTPException(400, "Maximum 6 rockets for comparison")

    cards = []
    for rid in rocket_ids:
        try:
            cards.append(rocket_product.build_product_card(rid))
        except HTTPException:
            raise HTTPException(404, f"Unknown rocket: {rid}")

    pdf_bytes, sha = render_comparison_pdf([c.model_dump() for c in cards])
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="rocket_comparison.pdf"',
            "X-Comparison-SHA256": sha,
        },
    )


# ---------------------------------------------------------------------------
# Public render API
# ---------------------------------------------------------------------------

def canonical_sha256(payload: Dict[str, Any]) -> str:
    """Hash the canonical JSON of *payload* — stable across re-renders."""
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def render_comparison_pdf(
    cards: List[Dict[str, Any]],
) -> Tuple[bytes, str]:
    """Render *cards* to ``(pdf_bytes, canonical_sha256)``.

    *cards* is a list of :class:`rocket_product.ProductCard` dicts
    (``model_dump()`` output). The comparison layout uses A4 landscape
    with a specs table + capabilities matrix.
    """
    sha = canonical_sha256({"cards": cards})

    buf = io.BytesIO()
    n = len(cards)
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=1.5 * cm,
        rightMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.8 * cm,
        title="JIHAD — Rocket Comparison Report",
        author="JIHAD Compare Page",
        subject=f"Comparison of {n} rockets",
    )
    styles = _build_styles()
    story: List[Any] = []

    story.extend(_title_block(cards, styles))
    story.append(Spacer(1, 0.4 * cm))
    story.extend(_tech_specs_table(cards, styles))
    story.append(Spacer(1, 0.5 * cm))
    story.extend(_capabilities_table(cards, styles))

    doc.build(
        story,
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
        "body": ParagraphStyle(
            "body", parent=base["Normal"], fontSize=9, leading=12,
            textColor=colors.HexColor("#0f172a"),
        ),
        "muted": ParagraphStyle(
            "muted", parent=base["Normal"], fontSize=8, leading=11,
            textColor=colors.HexColor("#64748b"),
        ),
    }


def _title_block(
    cards: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    names = [
        _escape(_safe_str(c.get("display_name") or c.get("id")))
        for c in cards
    ]
    return [
        Paragraph("JIHAD — Rocket Comparison Report", styles["title"]),
        Paragraph(
            f"Comparison of {len(cards)} rockets: {', '.join(names)}",
            styles["subtitle"],
        ),
    ]


def _tech_specs_table(
    cards: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    all_labels: List[str] = []
    seen: set = set()
    for card in cards:
        for row in card.get("technical_specs") or []:
            label = row.get("label", "")
            if label and label not in seen:
                all_labels.append(label)
                seen.add(label)

    if not all_labels:
        return [
            Paragraph("Technical Specifications", styles["h2"]),
            Paragraph("No specifications available.", styles["muted"]),
        ]

    spec_maps: List[Dict[str, str]] = []
    for card in cards:
        m: Dict[str, str] = {}
        for row in card.get("technical_specs") or []:
            m[row.get("label", "")] = _safe_str(row.get("value"))
        spec_maps.append(m)

    header: List[Any] = [Paragraph("<b>Specification</b>", styles["body"])]
    for card in cards:
        name = _escape(_safe_str(card.get("display_name") or card.get("id")))
        header.append(Paragraph(f"<b>{name}</b>", styles["body"]))
    rows: List[List[Any]] = [header]

    for label in all_labels:
        row: List[Any] = [Paragraph(_escape(label), styles["body"])]
        for i in range(len(cards)):
            val = spec_maps[i].get(label, "\u2014")
            row.append(Paragraph(_escape(val), styles["body"]))
        rows.append(row)

    available = 26.0 * cm
    label_w = 4.5 * cm
    data_w = (available - label_w) / max(1, len(cards))
    widths = [label_w] + [data_w] * len(cards)

    table = Table(rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(_table_style(header_rows=1))
    return [
        Paragraph("Technical Specifications", styles["h2"]),
        Spacer(1, 0.15 * cm),
        table,
    ]


def _capabilities_table(
    cards: List[Dict[str, Any]], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    all_caps: List[str] = []
    seen: set = set()
    for card in cards:
        for cap in card.get("mission_capabilities") or []:
            if isinstance(cap, str) and cap.strip() and cap not in seen:
                all_caps.append(cap)
                seen.add(cap)

    if not all_caps:
        return [
            Paragraph("Mission Capabilities", styles["h2"]),
            Paragraph("No capabilities declared.", styles["muted"]),
        ]

    cap_sets = [set(card.get("mission_capabilities") or []) for card in cards]

    header: List[Any] = [Paragraph("<b>Capability</b>", styles["body"])]
    for card in cards:
        name = _escape(_safe_str(card.get("display_name") or card.get("id")))
        header.append(Paragraph(f"<b>{name}</b>", styles["body"]))
    rows: List[List[Any]] = [header]

    for cap in all_caps:
        row: List[Any] = [Paragraph(_escape(cap), styles["body"])]
        for i in range(len(cards)):
            mark = "\u2713" if cap in cap_sets[i] else "\u2014"
            row.append(Paragraph(mark, styles["body"]))
        rows.append(row)

    available = 26.0 * cm
    label_w = 5.0 * cm
    data_w = (available - label_w) / max(1, len(cards))
    widths = [label_w] + [data_w] * len(cards)

    table = Table(rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(_table_style(header_rows=1))
    return [
        Paragraph("Mission Capabilities", styles["h2"]),
        Spacer(1, 0.15 * cm),
        table,
    ]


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
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica", 7)
    canvas_obj.setFillColorRGB(0.4, 0.45, 0.55)
    width = doc.pagesize[0]
    y = 1.0 * cm
    canvas_obj.drawString(
        1.5 * cm, y,
        f"JIHAD compare \u00b7 canonical SHA-256: {sha[:32]}\u2026",
    )
    canvas_obj.drawRightString(
        width - 1.5 * cm, y,
        f"Generated by JIHAD \u00b7 page {canvas_obj.getPageNumber()}",
    )
    canvas_obj.restoreState()


def _safe_str(value: Any) -> str:
    if value is None:
        return "\u2014"
    return str(value)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
