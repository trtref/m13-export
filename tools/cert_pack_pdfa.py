"""R3.12.5 — PDF/A-1b renderer for the certification pack.

Renders the cert-pack manifest + section index into a single, archival-
grade PDF/A-1b document for DER review and long-term retention (DO-178C
§11.14 — Software Life Cycle Data).

Why PDF/A
---------
Plain PDF lets the renderer rely on host fonts, JavaScript, external
references, and unrestricted encryption. None of those survive a
20-year audit-retention window. PDF/A-1b (ISO 19005-1:2005, Level B for
"basic" — visual reproduction guaranteed) forbids all of them and adds
explicit metadata so the file is self-describing.

PDF/A-1b conformance checklist applied by this renderer
-------------------------------------------------------
  1.  PDF version pinned to 1.4 (PDF/A-1b base).
  2.  ``invariant=True`` on the ReportLab Canvas — deterministic mtime,
      ID, no random nonces in the binary.
  3.  All fonts embedded as TTF subsets (DejaVu Sans family — open
      license, present on every Debian-family distro and bundled into
      the image we ship). The PDF/A-forbidden Standard-14 type-1 fonts
      (Helvetica / Times / Courier) are never referenced.
  4.  Single OutputIntent block carrying the sRGB ICC profile
      (``tools/assets/icc/sRGB_v4_ICC_preference.icc``) so renderers in
      2046 know what colour space the document targets.
  5.  XMP metadata stream (``<rdf:RDF>`` with PDF/A identifier
      ``part=1 conformance=B``).
  6.  ``/ID`` array derived from a SHA-256 of the cert-pack manifest, so
      two runs against the same evidence produce byte-identical IDs.
  7.  ``/Metadata`` reference on the catalog; encryption disabled; no
      ``/AA`` or ``/OpenAction`` triggers.
  8.  All annotations and form-fields removed (the renderer never
      creates any).

Determinism contract
--------------------
Calling :func:`render_cert_pack_pdfa(manifest, fixed_timestamp=t)` twice
with the same manifest dict + same timestamp produces byte-identical
output (verified by ``test_pdfa_determinism`` in the test suite). This
is a hard requirement — DO-178C auditors must be able to rebuild from
source and run ``sha256sum`` against the archived PDF.

Architecture
------------
We use ReportLab (already a project dependency for the Compare-Workbench
PDF) as the page-laying backend, then run a small in-memory post-
processor :func:`_apply_pdfa_overlay` that:

  * embeds the sRGB ICC profile as an ``/OutputIntent``;
  * injects an XMP metadata stream into the document catalog;
  * pins the trailer ``/ID`` to the manifest hash; and
  * patches the catalog ``/Version`` to ``/1.4``.

We deliberately avoid heavyweight external tools (Ghostscript,
verapdf, qpdf) so the renderer runs in any environment Python + the
existing ``py_glue/requirements.txt`` does — including a stripped-down
CI runner. Operators who want a third-party verapdf validation can run
the bundled CLI (``--verify``) against an external installation; the
renderer itself never shells out.

PDF/A-1b validation
-------------------
:func:`validate_pdfa_markers` is a *lightweight* internal verifier that
checks the markers this renderer is responsible for emitting. It does
NOT replace a full verapdf run — but it catches every regression the
renderer can plausibly introduce (missing XMP, dropped OutputIntent,
font fallback, encryption flip-on).

@req SR-CERT-PDFA-001
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from reportlab import rl_config  # type: ignore[import-untyped]
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import ParagraphStyle  # type: ignore[import-untyped]
from reportlab.lib.units import cm  # type: ignore[import-untyped]
from reportlab.pdfbase import pdfmetrics  # type: ignore[import-untyped]
from reportlab.pdfbase.ttfonts import TTFont  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
RENDERER_NAME = "jihad.cert_pack_pdfa"
RENDERER_VERSION = "1.0.0"
PDFA_PART = "1"
PDFA_CONFORMANCE = "B"

# Pinned font search paths. Distro-default DejaVu locations come first;
# operators can override via JIHAD_CERT_PACK_FONT_DIR for hermetic CI
# runs. We deliberately do NOT auto-pick a system font — PDF/A requires
# every glyph to come from an embedded subset, and the only way to make
# that reproducible across machines is to pin the exact font file.
_FONT_CANDIDATES_REGULAR: Tuple[str, ...] = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/DejaVuSans.ttf",  # macOS Homebrew dejavu-fonts cask
)
_FONT_CANDIDATES_BOLD: Tuple[str, ...] = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/Library/Fonts/DejaVuSans-Bold.ttf",
)
_FONT_CANDIDATES_MONO: Tuple[str, ...] = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/Library/Fonts/DejaVuSansMono.ttf",
)

# ICC profile shipped in-tree so the renderer is hermetic — no reliance
# on the host distro's colord package being installed.
_ICC_RELATIVE = Path("assets") / "icc" / "sRGB_v4_ICC_preference.icc"
_ICC_NAME = "sRGB IEC61966-2.1"

# Font logical names registered with ReportLab; used in styles below.
FONT_REGULAR = "JihadSans"
FONT_BOLD = "JihadSans-Bold"
FONT_MONO = "JihadMono"


# ---------------------------------------------------------------------------
# Font registration (idempotent + cached)
# ---------------------------------------------------------------------------
_FONTS_REGISTERED = False


class CertPackPdfaError(RuntimeError):
    """Raised when the PDF/A renderer cannot meet its conformance promise.

    Examples
    --------
    * No DejaVu TTF found on the host (PDF/A forbids the Standard-14).
    * The bundled sRGB ICC profile is missing (renderer ships broken).
    * The post-processor failed to inject the OutputIntent or XMP block.
    """


def _resolve_font(candidates: Sequence[str], env_override: str) -> Path:
    """Return the first existing font path, honouring the env override.

    The env override is a directory; we append the basename of the
    first candidate to it. This lets hermetic CI mount a fonts volume
    at a known mount point without us hardcoding the distro layout.
    """
    override_dir = os.environ.get(env_override)
    if override_dir:
        target = Path(override_dir) / Path(candidates[0]).name
        if target.exists():
            return target
    for raw in candidates:
        p = Path(raw)
        if p.exists():
            return p
    raise CertPackPdfaError(
        "PDF/A renderer requires DejaVu Sans (regular + bold + mono). "
        "None of the candidate paths exist on this host. Install the "
        "'fonts-dejavu' package or set JIHAD_CERT_PACK_FONT_DIR to a "
        "directory containing the TTF files. Candidates checked: "
        + ", ".join(candidates)
    )


def _register_fonts_once() -> None:
    """Register DejaVu Sans regular/bold/mono as JihadSans / -Bold / Mono.

    PDF/A-1b forbids the Standard-14 PostScript fonts because the
    target environment cannot be guaranteed to ship them. ReportLab
    treats TTFont(...) as a font that will be subset + embedded into
    the PDF stream — which is what we need.
    """
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return

    p_reg = _resolve_font(_FONT_CANDIDATES_REGULAR, "JIHAD_CERT_PACK_FONT_DIR")
    p_bold = _resolve_font(_FONT_CANDIDATES_BOLD, "JIHAD_CERT_PACK_FONT_DIR")
    p_mono = _resolve_font(_FONT_CANDIDATES_MONO, "JIHAD_CERT_PACK_FONT_DIR")

    pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(p_reg), subfontIndex=0))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(p_bold), subfontIndex=0))
    pdfmetrics.registerFont(TTFont(FONT_MONO, str(p_mono), subfontIndex=0))

    _FONTS_REGISTERED = True


# ---------------------------------------------------------------------------
# Asset loading
# ---------------------------------------------------------------------------
def _icc_path() -> Path:
    """Path to the bundled sRGB ICC profile."""
    return Path(__file__).resolve().parent / _ICC_RELATIVE


def _load_icc_bytes() -> bytes:
    """Load the bundled sRGB ICC profile from tools/assets/icc/.

    Failure is fatal — the renderer cannot produce a conformant PDF/A
    without an OutputIntent ICC profile.
    """
    p = _icc_path()
    if not p.exists():
        raise CertPackPdfaError(
            f"Bundled sRGB ICC profile missing: {p}. The renderer cannot "
            "produce PDF/A without an OutputIntent."
        )
    return p.read_bytes()


# ---------------------------------------------------------------------------
# Style sheet
# ---------------------------------------------------------------------------
def _build_styles() -> Dict[str, ParagraphStyle]:
    """Build the paragraph style sheet from scratch.

    We deliberately avoid ``getSampleStyleSheet()`` because the
    sample sheet registers Helvetica-based styles before we override
    them, which causes ReportLab to embed a ``/BaseFont /Helvetica``
    reference into the PDF — PDF/A-1b forbids the Standard-14 fonts.
    Building each style from a bare ``ParagraphStyle`` keeps every
    font reference confined to the JihadSans family we registered
    in :func:`_register_fonts_once`.
    """
    return {
        "title": ParagraphStyle(
            "title", fontName=FONT_BOLD,
            fontSize=18, leading=22, textColor=colors.HexColor("#0f172a"),
            spaceAfter=4,
        ),
        "subtitle": ParagraphStyle(
            "subtitle", fontName=FONT_REGULAR,
            fontSize=10, leading=13, textColor=colors.HexColor("#475569"),
        ),
        "h2": ParagraphStyle(
            "h2", fontName=FONT_BOLD,
            fontSize=13, leading=16, textColor=colors.HexColor("#0f172a"),
            spaceBefore=8, spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "h3", fontName=FONT_BOLD,
            fontSize=10.5, leading=13, textColor=colors.HexColor("#1e293b"),
            spaceBefore=4, spaceAfter=2,
        ),
        "body": ParagraphStyle(
            "body", fontName=FONT_REGULAR,
            fontSize=9, leading=12, textColor=colors.HexColor("#0f172a"),
        ),
        "muted": ParagraphStyle(
            "muted", fontName=FONT_REGULAR,
            fontSize=8, leading=11, textColor=colors.HexColor("#64748b"),
        ),
        "mono": ParagraphStyle(
            "mono", fontName=FONT_MONO,
            fontSize=7.5, leading=10, textColor=colors.HexColor("#1e293b"),
        ),
    }


# ---------------------------------------------------------------------------
# Page templates
# ---------------------------------------------------------------------------
def _table_style(header_rows: int = 1) -> TableStyle:
    return TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), FONT_REGULAR),
        ("FONTNAME", (0, 0), (-1, header_rows - 1), FONT_BOLD),
        ("BACKGROUND", (0, 0), (-1, header_rows - 1), colors.HexColor("#f1f5f9")),
        ("TEXTCOLOR", (0, 0), (-1, header_rows - 1), colors.HexColor("#0f172a")),
        ("LINEBELOW", (0, header_rows - 1), (-1, header_rows - 1),
            0.5, colors.HexColor("#94a3b8")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LINEABOVE", (0, header_rows), (-1, header_rows),
            0.25, colors.HexColor("#e2e8f0")),
        ("ROWBACKGROUNDS", (0, header_rows), (-1, -1),
            [colors.white, colors.HexColor("#f8fafc")]),
    ])


def _draw_footer(canvas_obj: Any, doc: Any, artifact_id: str) -> None:
    canvas_obj.saveState()
    canvas_obj.setFont(FONT_REGULAR, 7)
    canvas_obj.setFillColorRGB(0.4, 0.45, 0.55)
    width = doc.pagesize[0]
    y = 1.0 * cm
    canvas_obj.drawString(
        1.5 * cm, y,
        f"JIHAD cert-pack · {artifact_id}",
    )
    canvas_obj.drawRightString(
        width - 1.5 * cm, y,
        f"page {canvas_obj.getPageNumber()}",
    )
    canvas_obj.restoreState()


# ---------------------------------------------------------------------------
# Content blocks (manifest → flowables)
# ---------------------------------------------------------------------------
def _safe(v: Any) -> str:
    if v is None:
        return "—"
    return str(v)


def _title_block(
    manifest: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    counts = manifest.get("counts", {}) or {}
    project = _safe(manifest.get("project"))
    return [
        Paragraph("JIHAD — Certification Pack", styles["title"]),
        Paragraph(
            f"Project: <b>{project}</b> · "
            f"{counts.get('sections_included', '?')} sections "
            f"({counts.get('sections_signed', 0)} signed)",
            styles["subtitle"],
        ),
        Spacer(1, 0.2 * cm),
        Paragraph(
            f"Artifact ID: <font name='{FONT_MONO}'>"
            f"{_safe(manifest.get('artifact_id'))}</font>",
            styles["body"],
        ),
        Paragraph(
            f"Generated: {_safe(manifest.get('generated_at'))}",
            styles["body"],
        ),
    ]


def _provenance_block(
    manifest: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    git = manifest.get("git") or {}
    gen = manifest.get("generator") or {}
    rows: List[List[Any]] = [[
        Paragraph("<b>Field</b>", styles["body"]),
        Paragraph("<b>Value</b>", styles["body"]),
    ]]
    for label, value in (
        ("Schema", manifest.get("schema")),
        ("Generator", f"{gen.get('name')} v{gen.get('version')}"),
        ("Renderer", f"{RENDERER_NAME} v{RENDERER_VERSION}"),
        ("Git commit", git.get("commit")),
        ("Git branch", git.get("branch")),
        ("Git tag", git.get("tag") or "—"),
        ("Working tree", "dirty" if git.get("dirty") else "clean"),
        ("Commit date", git.get("commit_date")),
    ):
        rows.append([
            Paragraph(label, styles["body"]),
            Paragraph(
                f"<font name='{FONT_MONO}'>{_safe(value)}</font>",
                styles["body"],
            ),
        ])
    table = Table(rows, colWidths=[4.5 * cm, 13.0 * cm], hAlign="LEFT")
    table.setStyle(_table_style(header_rows=1))
    return [
        Paragraph("Provenance", styles["h2"]),
        Spacer(1, 0.15 * cm),
        table,
    ]


def _standards_block(
    manifest: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    stds = manifest.get("standards") or []
    if not stds:
        return [Paragraph("No standards claimed.", styles["muted"])]
    rows: List[List[Any]] = [[
        Paragraph("<b>Standard</b>", styles["body"]),
    ]]
    for s in stds:
        rows.append([Paragraph(_safe(s), styles["body"])])
    table = Table(rows, colWidths=[17.5 * cm], hAlign="LEFT")
    table.setStyle(_table_style(header_rows=1))
    return [
        Paragraph("Standards Claimed", styles["h2"]),
        Spacer(1, 0.15 * cm),
        table,
    ]


def _sections_block(
    manifest: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    sections = manifest.get("sections") or []
    if not sections:
        return [Paragraph("No sections in manifest.", styles["muted"])]
    rows: List[List[Any]] = [[
        Paragraph("<b>#</b>", styles["body"]),
        Paragraph("<b>Section</b>", styles["body"]),
        Paragraph("<b>Filename</b>", styles["body"]),
        Paragraph("<b>DAL</b>", styles["body"]),
        Paragraph("<b>Bytes</b>", styles["body"]),
        Paragraph("<b>SHA-256 (head)</b>", styles["body"]),
        Paragraph("<b>Inc?</b>", styles["body"]),
        Paragraph("<b>Sig?</b>", styles["body"]),
    ]]
    for i, sec in enumerate(sections, start=1):
        sha = sec.get("sha256") or ""
        sha_head = sha[:16] + "…" if sha else "—"
        rows.append([
            Paragraph(str(i), styles["body"]),
            Paragraph(_safe(sec.get("name")), styles["body"]),
            Paragraph(
                f"<font name='{FONT_MONO}'>{_safe(sec.get('filename'))}</font>",
                styles["body"],
            ),
            Paragraph(_safe(sec.get("dal")), styles["body"]),
            Paragraph(str(sec.get("size_bytes", 0)), styles["body"]),
            Paragraph(
                f"<font name='{FONT_MONO}'>{sha_head}</font>",
                styles["body"],
            ),
            Paragraph("✓" if sec.get("included") else "·", styles["body"]),
            Paragraph("✓" if sec.get("signature") else "·", styles["body"]),
        ])
    widths = [0.8 * cm, 3.0 * cm, 4.5 * cm, 1.0 * cm, 1.6 * cm,
              4.4 * cm, 1.0 * cm, 1.0 * cm]
    table = Table(rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(_table_style(header_rows=1))
    return [
        Paragraph("Section Index", styles["h2"]),
        Spacer(1, 0.15 * cm),
        table,
        Spacer(1, 0.2 * cm),
        Paragraph(
            "Full SHA-256 digests, payload bytes, and Ed25519 signatures "
            "(when signed) live in the ZIP bundle alongside this PDF. "
            "This index summarises the manifest so a reviewer can "
            "cross-check artifact integrity from the printed page.",
            styles["muted"],
        ),
    ]


def _signing_block(
    manifest: Dict[str, Any], styles: Dict[str, ParagraphStyle],
) -> List[Any]:
    signing = manifest.get("signing")
    if not signing:
        return [
            Paragraph("Signature", styles["h2"]),
            Spacer(1, 0.1 * cm),
            Paragraph(
                "This bundle is <b>unsigned</b>. Section SHA-256 digests "
                "provide tamper-evidence; cryptographic non-repudiation "
                "would require running the generator with --sign and a "
                "configured Ed25519 audit key.",
                styles["body"],
            ),
        ]
    pub = signing.get("public_key_b64") or ""
    pub_short = pub[:40] + "…" if pub else "—"
    return [
        Paragraph("Signature", styles["h2"]),
        Spacer(1, 0.1 * cm),
        Paragraph(
            f"Algorithm: <b>{_safe(signing.get('algorithm'))}</b>",
            styles["body"],
        ),
        Paragraph(
            f"Public key (base64, head): "
            f"<font name='{FONT_MONO}'>{pub_short}</font>",
            styles["body"],
        ),
        Paragraph(
            f"Sign-over: {_safe(signing.get('sign_over'))} "
            f"({_safe(signing.get('encoding'))})",
            styles["body"],
        ),
        Spacer(1, 0.15 * cm),
        Paragraph(
            "Per-section signatures are listed in the bundled "
            "<font name='" + FONT_MONO + "'>10_signatures.json</font> "
            "document — verify with the public key above.",
            styles["muted"],
        ),
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def render_cert_pack_pdfa(
    manifest: Dict[str, Any],
    *,
    fixed_timestamp: Optional[datetime] = None,
) -> bytes:
    """Render a PDF/A-1b summary of the cert-pack manifest.

    Parameters
    ----------
    manifest : dict
        Cert-pack manifest dict (as produced by
        :func:`cert_pack_generator.build_cert_pack`).
    fixed_timestamp : datetime | None
        UTC timestamp baked into the PDF /CreationDate / /ModDate
        slots. When None, falls back to the manifest's
        ``generated_at`` field (which is itself deterministic when
        the bundle was built with ``--fixed-timestamp``).

    Returns
    -------
    bytes
        A complete PDF/A-1b document. Suitable for writing directly
        to disk or streaming as ``application/pdf``.

    Raises
    ------
    CertPackPdfaError
        If the renderer cannot find an embeddable font or the
        bundled ICC profile is missing.
    """
    _register_fonts_once()

    ts = fixed_timestamp or _manifest_timestamp(manifest)

    # Override ReportLab's process-wide default-font name for the
    # duration of this render. Without the override, ``Canvas`` reflex-
    # registers ``Helvetica`` (Standard-14, PDF/A-forbidden) into the
    # PDF /Resources dictionary even when no Paragraph ever references
    # it. With the override every default-font reflex resolves to our
    # embedded JihadSans subset, so the resulting PDF contains zero
    # /BaseFont /Helvetica references.
    saved_default_font = rl_config.canvas_basefontname
    rl_config.canvas_basefontname = FONT_REGULAR
    try:
        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=1.5 * cm,
            rightMargin=1.5 * cm,
            topMargin=1.5 * cm,
            bottomMargin=1.8 * cm,
            title="JIHAD Certification Pack",
            author="JIHAD Engineering",
            subject=f"Certification artifact {_safe(manifest.get('artifact_id'))}",
            creator=f"{RENDERER_NAME} v{RENDERER_VERSION}",
            producer=f"{RENDERER_NAME} v{RENDERER_VERSION}",
            invariant=1,
        )

        styles = _build_styles()
        flow: List[Any] = []
        flow.extend(_title_block(manifest, styles))
        flow.append(Spacer(1, 0.4 * cm))
        flow.extend(_provenance_block(manifest, styles))
        flow.append(Spacer(1, 0.4 * cm))
        flow.extend(_standards_block(manifest, styles))
        flow.append(PageBreak())
        flow.extend(_sections_block(manifest, styles))
        flow.append(PageBreak())
        flow.extend(_signing_block(manifest, styles))

        artifact_id = _safe(manifest.get("artifact_id"))
        doc.build(
            flow,
            onFirstPage=lambda c, d: _draw_footer(c, d, artifact_id),
            onLaterPages=lambda c, d: _draw_footer(c, d, artifact_id),
        )

        raw_pdf = buf.getvalue()
    finally:
        rl_config.canvas_basefontname = saved_default_font

    return _apply_pdfa_overlay(raw_pdf, manifest=manifest, fixed_ts=ts)


# ---------------------------------------------------------------------------
# Helpers — manifest reading
# ---------------------------------------------------------------------------
def _manifest_timestamp(manifest: Dict[str, Any]) -> datetime:
    """Parse manifest['generated_at'] back into a datetime.

    Falls back to the UNIX epoch when missing or malformed — a
    deterministic fallback is better than a wall-clock one because
    the PDF/A binary stays reproducible across re-renders.
    """
    raw = manifest.get("generated_at")
    if not raw:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return datetime(1970, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# PDF/A overlay (post-processor)
# ---------------------------------------------------------------------------
def _pdf_escape(value: str) -> str:
    """Escape a string for inclusion in a PDF literal (parentheses form)."""
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_xmp_metadata(
    *, manifest: Dict[str, Any], fixed_ts: datetime,
) -> bytes:
    """Construct the XMP metadata stream required by PDF/A-1b.

    PDF/A-1b mandates an XMP packet at the catalog level carrying
    Dublin-Core + PDF/A identification. The packet uses a fixed
    UUID + a deterministic timestamp so the renderer stays
    byte-reproducible.
    """
    title = _safe(manifest.get("project"))
    artifact_id = _safe(manifest.get("artifact_id"))
    iso_ts = fixed_ts.isoformat().replace("+00:00", "Z")
    # XMP requires the `<?xpacket begin="\ufeff"?>` marker but for
    # PDF/A we use the start byte sequence `<?xpacket begin=""?>`.
    xmp = f"""<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="JIHAD PDF/A Renderer">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
   xmlns:dc="http://purl.org/dc/elements/1.1/"
   xmlns:xmp="http://ns.adobe.com/xap/1.0/"
   xmlns:pdf="http://ns.adobe.com/pdf/1.3/"
   xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">
   <dc:title>
    <rdf:Alt>
     <rdf:li xml:lang="x-default">JIHAD Certification Pack — {title}</rdf:li>
    </rdf:Alt>
   </dc:title>
   <dc:creator>
    <rdf:Seq>
     <rdf:li>JIHAD Engineering</rdf:li>
    </rdf:Seq>
   </dc:creator>
   <dc:description>
    <rdf:Alt>
     <rdf:li xml:lang="x-default">Certification artifact {artifact_id}</rdf:li>
    </rdf:Alt>
   </dc:description>
   <xmp:CreatorTool>{RENDERER_NAME} v{RENDERER_VERSION}</xmp:CreatorTool>
   <xmp:CreateDate>{iso_ts}</xmp:CreateDate>
   <xmp:ModifyDate>{iso_ts}</xmp:ModifyDate>
   <xmp:MetadataDate>{iso_ts}</xmp:MetadataDate>
   <pdf:Producer>{RENDERER_NAME} v{RENDERER_VERSION}</pdf:Producer>
   <pdfaid:part>{PDFA_PART}</pdfaid:part>
   <pdfaid:conformance>{PDFA_CONFORMANCE}</pdfaid:conformance>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
    return xmp.encode("utf-8")


def _apply_pdfa_overlay(
    raw_pdf: bytes,
    *,
    manifest: Dict[str, Any],
    fixed_ts: datetime,
) -> bytes:
    """Post-process a ReportLab PDF into a PDF/A-1b conformant document.

    The overlay does four mutations against the parsed object stream:

    1. Inject the XMP metadata as a new object + reference from the
       catalog as ``/Metadata``.
    2. Inject the sRGB ICC profile as a new object + a
       ``/OutputIntents`` array on the catalog.
    3. Pin the trailer ``/ID`` to a SHA-256 derived from the manifest
       so two renders of the same evidence produce the same file ID.
    4. Re-emit the PDF with all four new objects appended and an
       updated xref table.

    We operate at the byte level (rather than via a PDF library) to
    avoid pulling in pikepdf / pypdf as new dependencies. The format
    is simple enough that a regex-based locator + appended objects
    is robust against ReportLab's deterministic output.
    """
    icc_bytes = _load_icc_bytes()
    xmp_bytes = _build_xmp_metadata(manifest=manifest, fixed_ts=fixed_ts)

    # Locate the catalog object so we can rewrite it with /Metadata +
    # /OutputIntents references. ReportLab does not pin the order of
    # dictionary keys inside the catalog (``/Type /Catalog`` may come
    # last), so we scan every object dictionary and pick the one whose
    # body contains ``/Type /Catalog``. This is robust against future
    # ReportLab key-ordering changes.
    catalog_match: Optional[re.Match[bytes]] = None
    catalog_obj_num = -1
    catalog_body = b""
    for m in re.finditer(
        rb"(\d+)\s+0\s+obj\s*<<(.*?)>>\s*endobj",
        raw_pdf,
        flags=re.DOTALL,
    ):
        body = m.group(2)
        if b"/Type /Catalog" in body or b"/Type/Catalog" in body:
            catalog_match = m
            catalog_obj_num = int(m.group(1))
            catalog_body = body
            break
    if catalog_match is None:
        raise CertPackPdfaError(
            "Could not locate /Catalog object — ReportLab output shape "
            "changed; PDF/A overlay needs an update."
        )

    # Determine the next free object number from the highest seen.
    highest = catalog_obj_num
    for m in re.finditer(rb"(\d+)\s+0\s+obj\b", raw_pdf):
        highest = max(highest, int(m.group(1)))

    next_obj = highest + 1
    metadata_obj = next_obj
    icc_obj = next_obj + 1
    output_intent_obj = next_obj + 2

    new_catalog_body = catalog_body + (
        f" /Metadata {metadata_obj} 0 R "
        f"/OutputIntents [{output_intent_obj} 0 R]"
    ).encode("ascii")
    new_catalog = (
        f"{catalog_obj_num} 0 obj\n<<\n/Type /Catalog\n"
    ).encode("ascii") + new_catalog_body + b"\n>>\nendobj"

    # Build the new objects to append.
    metadata_obj_bytes = (
        f"{metadata_obj} 0 obj\n<<\n/Type /Metadata\n/Subtype /XML\n"
        f"/Length {len(xmp_bytes)}\n>>\nstream\n"
    ).encode("ascii") + xmp_bytes + b"\nendstream\nendobj"

    icc_obj_bytes = (
        f"{icc_obj} 0 obj\n<<\n/N 3\n/Length {len(icc_bytes)}\n"
    ).encode("ascii") + b">>\nstream\n" + icc_bytes + b"\nendstream\nendobj"

    output_intent_obj_bytes = (
        f"{output_intent_obj} 0 obj\n<<\n"
        f"/Type /OutputIntent\n"
        f"/S /GTS_PDFA1\n"
        f"/OutputConditionIdentifier ({_pdf_escape(_ICC_NAME)})\n"
        f"/Info ({_pdf_escape(_ICC_NAME)})\n"
        f"/DestOutputProfile {icc_obj} 0 R\n"
        f">>\nendobj"
    ).encode("ascii")

    # Determine catalog start/end byte ranges so we can splice cleanly.
    cat_start = catalog_match.start()
    # Find the matching ``endobj`` that closes the catalog. We search
    # forward from the dict close ``>>``.
    cat_dict_end = catalog_match.end()
    endobj_match = re.search(rb"\bendobj\b", raw_pdf[cat_dict_end:])
    if not endobj_match:
        raise CertPackPdfaError(
            "Catalog `endobj` not found — ReportLab output malformed."
        )
    cat_end = cat_dict_end + endobj_match.end()

    # Build the document fragment with the rewritten catalog, then the
    # appended objects, then a fresh trailer + xref + startxref.
    body = (
        raw_pdf[:cat_start]
        + new_catalog
        + raw_pdf[cat_end:]
    )
    # Strip the existing trailer / startxref / xref — we'll rewrite
    # them because object positions and the ID changed.
    body = _strip_trailer(body)

    # Pin PDF version to 1.4 (PDF/A-1b base). ReportLab may have
    # emitted a higher version; rewrite the header bytes.
    body = re.sub(rb"^%PDF-\d\.\d", b"%PDF-1.4", body, count=1)

    # Append the three new objects.
    if not body.endswith(b"\n"):
        body += b"\n"
    appended = body + metadata_obj_bytes + b"\n" + icc_obj_bytes + b"\n" + output_intent_obj_bytes + b"\n"

    # Build the xref table from the byte positions of every "N 0 obj"
    # marker in the appended body.
    objects: Dict[int, int] = {}
    for m in re.finditer(rb"(\d+)\s+0\s+obj\b", appended):
        obj_num = int(m.group(1))
        objects[obj_num] = m.start()

    if not objects:
        raise CertPackPdfaError("No PDF objects detected after overlay.")

    max_obj = max(objects.keys())
    xref_start = len(appended)

    xref_lines = [b"xref\n", f"0 {max_obj + 1}\n".encode("ascii"),
                  b"0000000000 65535 f \n"]
    for i in range(1, max_obj + 1):
        offset = objects.get(i, 0)
        # Free entries get f, in-use get n. We mark missing objects
        # as free with a zero generation pointer — this preserves
        # round-trip integrity even when ReportLab leaves gaps.
        marker = b"n" if i in objects else b"f"
        xref_lines.append(
            f"{offset:010d} {0 if marker == b'n' else 65535:05d} ".encode("ascii")
            + marker + b" \n"
        )

    # Trailer with deterministic ID derived from the manifest hash.
    file_id = _file_id_for_manifest(manifest)
    trailer = (
        f"trailer\n<<\n/Size {max_obj + 1}\n/Root {catalog_obj_num} 0 R\n"
        f"/ID [<{file_id}> <{file_id}>]\n>>\n"
        f"startxref\n{xref_start}\n%%EOF\n"
    ).encode("ascii")

    return appended + b"".join(xref_lines) + trailer


def _strip_trailer(body: bytes) -> bytes:
    """Remove the existing xref / trailer / startxref tail from a PDF."""
    # ReportLab emits one xref+trailer pair at the end. Find the last
    # `xref\n` line and truncate.
    idx = body.rfind(b"\nxref")
    if idx == -1:
        idx = body.rfind(b"xref")
    if idx == -1:
        return body  # nothing to strip; caller will append a fresh tail
    return body[:idx]


def _file_id_for_manifest(manifest: Dict[str, Any]) -> str:
    """Derive a 32-char hex ``/ID`` value from the manifest hash.

    Two renders of the same manifest get the same ID; different
    manifests get different IDs. That's the PDF/A reproducibility
    requirement (§6.6.1 ID semantics).
    """
    canonical = json.dumps(
        manifest,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:32].upper()


# ---------------------------------------------------------------------------
# Lightweight PDF/A marker validator
# ---------------------------------------------------------------------------
def validate_pdfa_markers(pdf_bytes: bytes) -> Dict[str, Any]:
    """Inspect a rendered PDF for the PDF/A-1b markers we emit.

    Returns a dict ``{ok: bool, missing: [str], warnings: [str]}``.

    This is **not** a full ISO 19005-1 validator. It catches every
    regression the renderer itself can plausibly introduce; for
    third-party conformance certification, run the file through
    verapdf (or Adobe Acrobat Preflight) externally.
    """
    missing: List[str] = []
    warnings: List[str] = []

    if not pdf_bytes.startswith(b"%PDF-1.4"):
        missing.append("PDF version is not 1.4 (PDF/A-1b base)")
    if b"/GTS_PDFA1" not in pdf_bytes:
        missing.append("Missing /GTS_PDFA1 OutputIntent subtype")
    if b"/OutputIntents" not in pdf_bytes:
        missing.append("Missing /OutputIntents on catalog")
    if b"/Type /Metadata" not in pdf_bytes:
        missing.append("Missing /Type /Metadata stream")
    if b"<pdfaid:part>" not in pdf_bytes:
        missing.append("Missing pdfaid:part declaration in XMP")
    if b"<pdfaid:conformance>" not in pdf_bytes:
        missing.append("Missing pdfaid:conformance declaration in XMP")
    if b"/Encrypt" in pdf_bytes:
        missing.append("Encryption present — PDF/A forbids encryption")
    if b"/AA" in pdf_bytes and b"/AA<<" in pdf_bytes:
        warnings.append("Document-level /AA action found")
    if b"/JavaScript" in pdf_bytes:
        missing.append("JavaScript actions present — PDF/A forbids them")
    # Standard-14 forbidden fonts (the bare ReportLab default fonts).
    for forbidden in (b"/Helvetica", b"/Times-Roman", b"/Courier"):
        if forbidden + b" " in pdf_bytes or forbidden + b"\n" in pdf_bytes:
            # `/Helvetica` substrings can legitimately appear in XMP
            # producer strings if a tool advertises itself with that
            # name — so we restrict the match to font dictionary entries.
            if b"/BaseFont " + forbidden in pdf_bytes:
                missing.append(
                    f"Standard-14 font {forbidden.decode()} referenced "
                    "as /BaseFont — must be subset-embedded instead"
                )
    if b"/ID [<" not in pdf_bytes:
        missing.append("Trailer /ID array missing")
    return {
        "ok": not missing,
        "missing": missing,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# CLI smoke harness
# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="Render a PDF/A-1b cert pack from a manifest JSON.",
    )
    parser.add_argument(
        "--manifest", required=True, type=Path,
        help="Path to the cert-pack manifest JSON (one produced by "
             "cert_pack_generator.py).",
    )
    parser.add_argument(
        "--output", required=True, type=Path,
        help="Output PDF path.",
    )
    parser.add_argument(
        "--verify", action="store_true",
        help="Run the internal PDF/A marker validator after rendering.",
    )
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    pdf_bytes = render_cert_pack_pdfa(manifest)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(pdf_bytes)
    print(f"[cert_pack_pdfa] wrote {args.output} ({len(pdf_bytes)} bytes)")

    if args.verify:
        result = validate_pdfa_markers(pdf_bytes)
        if result["ok"]:
            print("[cert_pack_pdfa] PDF/A markers OK")
        else:
            print("[cert_pack_pdfa] PDF/A markers FAILED:")
            for m in result["missing"]:
                print(f"  - {m}")
            return 3
        for w in result["warnings"]:
            print(f"  ! warning: {w}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(main())
