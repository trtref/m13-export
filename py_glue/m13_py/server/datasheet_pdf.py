"""J-R12.1.4 — Rocket Product Datasheet PDF generator.

Renders the :class:`rocket_product.ProductCard` DTO into a reviewer-
ready, Roketsan-style PDF datasheet using ReportLab. Same canonical-
SHA pattern as :mod:`comparison_pdf` for determinism:

* The PDF bytes are **not** bit-stable across calls — ReportLab embeds
  ``/CreationDate``, ``/ModDate``, and a per-document ID into the PDF
  binary itself.
* The :func:`render_datasheet_pdf` helper therefore returns
  ``(pdf_bytes, canonical_sha256)`` where the SHA hashes the canonical
  JSON of the source payload (sorted keys, no whitespace). The same
  hash is stamped into the PDF footer and re-emitted in the HTTP
  ``X-Datasheet-SHA256`` response header so a reviewer can re-derive
  it from the upstream ``/api/rockets/{id}/product_card`` response
  without re-running the export.

Endpoint contract (router prefix ``/api/rockets``)
--------------------------------------------------

* ``GET /api/rockets/{rocket_id}/datasheet.pdf`` — streams the PDF
  bytes back as ``application/pdf`` with ``Content-Disposition:
  inline; filename="<rocket_id>_datasheet.pdf"`` and the
  ``X-Datasheet-SHA256`` echo header. ``404`` propagates straight from
  the underlying :func:`rocket_product.build_product_card` helper when
  the rocket does not exist in the catalog.

Source of truth
---------------

Numbers (mass, length, envelope, capabilities, …) are sourced
exclusively from :func:`rocket_product.build_product_card`. The PDF
module is a pure presentation layer over that DTO — there is no
parallel YAML parsing here. A future schema bump to the ProductCard
DTO automatically propagates to the PDF without touching this file.

@req SR-PRODPAGE-007 SR-PRODPAGE-008
"""
from __future__ import annotations

import hashlib
import io
import json
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import (  # type: ignore[import-untyped]
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import cm  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    KeepTogether,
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


@router.get("/{rocket_id}/datasheet.pdf")
def get_datasheet_pdf(rocket_id: str) -> StreamingResponse:
    """Render and stream the per-rocket PDF datasheet.

    The body comes from :func:`render_datasheet_pdf` which dumps the
    :class:`rocket_product.ProductCard` (a pydantic model) into a
    Roketsan-style A4 layout. The function uses :func:`rocket_product.
    build_product_card` so the numbers always agree with the
    ``/product_card`` JSON endpoint — there is no duplicated assembly
    in this module.

    The ``HTTPException(404)`` raised by ``build_product_card`` for
    unknown rocket ids propagates untouched so FastAPI's default
    handler emits the same ``{"detail": "unknown rocket: ..."}``
    payload the JSON endpoint returns.
    """
    card = rocket_product.build_product_card(rocket_id)
    pdf_bytes, sha = render_datasheet_pdf(card.model_dump())
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'inline; filename="{rocket_id}_datasheet.pdf"'
            ),
            "X-Datasheet-SHA256": sha,
        },
    )


# ---------------------------------------------------------------------------
# Public render API
# ---------------------------------------------------------------------------

def canonical_sha256(payload: Dict[str, Any]) -> str:
    """Hash the canonical JSON of ``payload`` — stable across re-renders.

    Same canonicalisation rules as :func:`comparison_pdf.canonical_sha256`
    (sort keys, no whitespace, ``default=str`` fallback) so the two
    PDF generators agree on hash semantics.
    """
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def render_datasheet_pdf(card: Dict[str, Any]) -> Tuple[bytes, str]:
    """Render the ProductCard dict to ``(pdf_bytes, canonical_sha256)``.

    Layout (A4 portrait, 1.8 cm margins):

      1. Title block — display_name + classification badge + family/nation/op
      2. Summary paragraph
      3. Two-column block — System Capabilities (left) + Potential
         Targets (right). Either column degrades to a "—" placeholder
         row when the source list is empty.
      4. Technical Specifications — one mini-table per group, fixed
         group order (geometry → mass → propulsion → performance →
         envelope → guidance). Empty groups are skipped.
      5. Footer (every page) — SHA preview + page number + "Generated
         by JIHAD" right-aligned attribution.

    The footer SHA matches the second element of the return tuple, so a
    reviewer can re-derive it from the upstream JSON payload.
    """
    sha = canonical_sha256(card)

    buf = io.BytesIO()
    title = card.get("display_name") or card.get("id") or "Rocket"
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.8 * cm,
        bottomMargin=2.0 * cm,
        title=f"{title} — Datasheet",
        author="JIHAD Product Page",
        subject="Rocket datasheet",
    )
    styles = _build_styles()

    story: List[Any] = []
    story.extend(_title_block(card, styles))
    story.append(Spacer(1, 0.4 * cm))
    story.extend(_summary_block(card, styles))
    story.append(Spacer(1, 0.5 * cm))
    story.extend(_two_column_lists(card, styles))
    story.append(Spacer(1, 0.5 * cm))
    story.extend(_tech_specs_block(card, styles))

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
            "title", parent=base["Title"], fontSize=22, leading=26,
            textColor=colors.HexColor("#0f172a"),
        ),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base["Normal"], fontSize=10, leading=13,
            textColor=colors.HexColor("#475569"),
        ),
        "badge": ParagraphStyle(
            "badge", parent=base["Normal"], fontSize=9, leading=11,
            textColor=colors.HexColor("#0f172a"),
            alignment=1,  # centre
        ),
        "h2": ParagraphStyle(
            "h2", parent=base["Heading2"], fontSize=12, leading=15,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=2, spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "h3", parent=base["Heading3"], fontSize=10, leading=12,
            textColor=colors.HexColor("#1e293b"),
            spaceBefore=2, spaceAfter=2,
        ),
        "body": ParagraphStyle(
            "body", parent=base["Normal"], fontSize=10, leading=13,
            textColor=colors.HexColor("#0f172a"),
        ),
        "bullet": ParagraphStyle(
            "bullet", parent=base["Normal"], fontSize=9.5, leading=12,
            textColor=colors.HexColor("#1e293b"),
            leftIndent=10, bulletIndent=2,
        ),
        "muted": ParagraphStyle(
            "muted", parent=base["Normal"], fontSize=8, leading=11,
            textColor=colors.HexColor("#64748b"),
        ),
    }


def _title_block(
    card: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    display_name = _safe_str(card.get("display_name") or card.get("id"))
    classification = _safe_str(card.get("classification")).upper()

    title_para = Paragraph(_escape(display_name), styles["title"])
    classification_para = Paragraph(
        f"<b>{_escape(classification)}</b>", styles["badge"],
    )

    header = Table(
        [[title_para, classification_para]],
        colWidths=[12.5 * cm, 4.5 * cm],
        hAlign="LEFT",
    )
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        # Classification badge — outlined pill.
        ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#e0f2fe")),
        ("BOX", (1, 0), (1, 0), 0.5, colors.HexColor("#0284c7")),
        ("LEFTPADDING", (1, 0), (1, 0), 6),
        ("RIGHTPADDING", (1, 0), (1, 0), 6),
        ("TOPPADDING", (1, 0), (1, 0), 4),
        ("BOTTOMPADDING", (1, 0), (1, 0), 4),
    ]))

    chunks: List[str] = []
    family = _optional_str_field(card, "family")
    nation = _optional_str_field(card, "nation")
    operator_class = _optional_str_field(card, "operator_class")
    if family:
        chunks.append(family)
    if nation:
        chunks.append(nation)
    if operator_class:
        chunks.append(operator_class.replace("_", " "))
    subtitle_text = " · ".join(chunks) if chunks else "—"

    return [
        header,
        Spacer(1, 0.15 * cm),
        Paragraph(_escape(subtitle_text), styles["subtitle"]),
    ]


def _summary_block(
    card: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    summary = _safe_str(card.get("summary"))
    if not summary.strip():
        summary = "—"
    return [
        Paragraph("Summary", styles["h2"]),
        Paragraph(_escape(summary), styles["body"]),
    ]


def _two_column_lists(
    card: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    capabilities = _string_list(card.get("mission_capabilities"))
    targets = _string_list(card.get("potential_targets"))

    left = [Paragraph("System Capabilities", styles["h2"])]
    left.extend(_bullet_paragraphs(capabilities, styles))
    right = [Paragraph("Potential Targets", styles["h2"])]
    right.extend(_bullet_paragraphs(targets, styles))

    table = Table(
        [[left, right]],
        colWidths=[8.6 * cm, 8.6 * cm],
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return [table]


def _bullet_paragraphs(
    items: List[str], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    if not items:
        return [Paragraph("—", styles["muted"])]
    return [
        Paragraph(f"• {_escape(item)}", styles["bullet"]) for item in items
    ]


_GROUP_ORDER: Tuple[str, ...] = (
    "geometry", "mass", "propulsion", "performance", "envelope", "guidance",
)
_GROUP_LABELS: Dict[str, str] = {
    "geometry": "Geometry",
    "mass": "Mass",
    "propulsion": "Propulsion",
    "performance": "Performance",
    "envelope": "Operating Envelope",
    "guidance": "Guidance",
}


def _tech_specs_block(
    card: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    rows = card.get("technical_specs") or []
    if not isinstance(rows, list) or not rows:
        return [
            Paragraph("Technical Specifications", styles["h2"]),
            Paragraph(
                "No technical specifications declared for this rocket.",
                styles["muted"],
            ),
        ]

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        group = _safe_str(row.get("group"))
        grouped.setdefault(group, []).append(row)

    out: List[Any] = [Paragraph("Technical Specifications", styles["h2"])]
    for group in _GROUP_ORDER:
        bucket = grouped.get(group)
        if not bucket:
            continue
        out.append(
            KeepTogether(
                _spec_group_table(group, bucket, styles),
            ),
        )
        out.append(Spacer(1, 0.25 * cm))
    return out


def _spec_group_table(
    group: str,
    bucket: List[Dict[str, Any]],
    styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    label = _GROUP_LABELS.get(group, group.capitalize()).upper()
    table_rows: List[List[Any]] = []
    for row in bucket:
        table_rows.append([
            Paragraph(_escape(_safe_str(row.get("label"))), styles["body"]),
            Paragraph(
                f"<font face=\"Helvetica-Bold\">"
                f"{_escape(_safe_str(row.get('value')))}</font>",
                styles["body"],
            ),
        ])
    table = Table(
        table_rows,
        colWidths=[8.0 * cm, 9.2 * cm],
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1),
         [colors.HexColor("#f8fafc"), colors.white]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5f5")),
    ]))
    return [
        Paragraph(label, styles["h3"]),
        Spacer(1, 0.1 * cm),
        table,
    ]


# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------

def _draw_footer(canvas_obj: Any, doc: Any, sha: str) -> None:
    """Footer with canonical SHA preview + page number on every page."""
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica", 7)
    canvas_obj.setFillColorRGB(0.4, 0.45, 0.55)
    width = doc.pagesize[0]
    y = 1.0 * cm
    canvas_obj.drawString(
        1.8 * cm, y,
        f"JIHAD product · datasheet SHA-256: {sha[:32]}…",
    )
    canvas_obj.drawRightString(
        width - 1.8 * cm, y,
        f"Generated by JIHAD · page {canvas_obj.getPageNumber()}",
    )
    canvas_obj.restoreState()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _optional_str_field(card: Dict[str, Any], key: str) -> Optional[str]:
    raw = card.get(key)
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    return s or None


def _string_list(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for item in raw:
        if isinstance(item, str):
            s = item.strip()
            if s:
                out.append(s)
    return out


# Minimal HTML-safe escaping for ReportLab's mini-HTML parser.
# Anything that lands inside a <Paragraph> needs `<` `>` `&` escaped;
# everything else (attribute values etc.) goes through the standard
# python ``str``.
def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
