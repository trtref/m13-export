"""R5.13 — Parity comparator for two telemetry archives.

Goal: detect numerical divergence between two flight reconstructions —
e.g. **simulator vs real-flight** or **C++ vs Python** — by aligning
messages by ``(channel_id, sequence)`` and computing per-field RMS
error.

Design
------
* Loads the two JSONL archives produced by ``mcap_archive``.
* Builds an index ``(channel_id → topic, schema_name)`` from each.
* Aligns messages with the same ``(channel_id, sequence)`` pair.
* For every leaf numeric field reachable in both messages, accumulates
  ``Σ(a − b)²`` and ``max |a − b|`` per topic.
* Emits a ``ParityReport`` with:
    * ``rms_per_field`` and ``max_per_field``
    * ``first_divergence`` (timestamp + path) per topic
    * ``unmatched_messages`` (one side only)
    * ``unmatched_topics``  (channels present in one side only)

Endpoints
---------

``POST /api/mcap/parity``  body ``{archive_a, archive_b, threshold?}``
returns a ``ParityReport``.

Lossless: the comparator only reads files; nothing is written.

@req SR-MCAP-005 @req SR-MCAP-006
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import current_user
from . import mcap_archive

# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

class ParityRequest(BaseModel):
    archive_a: str = Field(..., description="archive_id of side A.")
    archive_b: str = Field(..., description="archive_id of side B.")
    threshold: float = Field(
        default=0.0, ge=0.0,
        description=(
            "Per-field absolute tolerance. Differences ≤ threshold are "
            "treated as zero. Default 0 (bit-exact)."
        ),
    )


class FieldStat(BaseModel):
    path: str
    samples: int
    rms: float
    max_abs: float
    first_divergence_ns: Optional[int] = None


class TopicReport(BaseModel):
    topic: str
    channel_id_a: int
    channel_id_b: int
    matched: int
    unmatched_a: int
    unmatched_b: int
    fields: List[FieldStat] = Field(default_factory=list)


class ParityReport(BaseModel):
    archive_a: str
    archive_b: str
    threshold: float
    overall_rms: float = 0.0
    overall_max_abs: float = 0.0
    matched_messages: int = 0
    unmatched_a: int = 0
    unmatched_b: int = 0
    unmatched_topics: List[str] = Field(default_factory=list)
    topics: List[TopicReport] = Field(default_factory=list)
    is_within_threshold: bool = True


# ---------------------------------------------------------------------------
# Internal accumulators
# ---------------------------------------------------------------------------

@dataclass
class _FieldAcc:
    sum_sq: float = 0.0
    max_abs: float = 0.0
    samples: int = 0
    first_divergence_ns: Optional[int] = None

    def push(self, diff: float, ts: int, threshold: float) -> None:
        d = abs(diff)
        # Treat sub-threshold differences as zero to keep "zero divergence"
        # well-defined under floating-point noise.
        if d <= threshold:
            d = 0.0
        self.sum_sq += d * d
        self.samples += 1
        if d > self.max_abs:
            self.max_abs = d
        if d > 0.0 and self.first_divergence_ns is None:
            self.first_divergence_ns = ts

    def stat(self, path: str) -> FieldStat:
        rms = math.sqrt(self.sum_sq / self.samples) if self.samples else 0.0
        return FieldStat(
            path=path,
            samples=self.samples,
            rms=rms,
            max_abs=self.max_abs,
            first_divergence_ns=self.first_divergence_ns,
        )


# ---------------------------------------------------------------------------
# Parity logic
# ---------------------------------------------------------------------------

def _index_archive(archive_id: str) -> Tuple[Dict[int, str], Dict[Tuple[int, int], dict]]:
    """Read every record + return ``(channel_to_topic, message_index)``.

    ``message_index`` maps ``(channel_id, sequence)`` to the message dict.
    """
    channels: Dict[int, str] = {}
    messages: Dict[Tuple[int, int], dict] = {}
    for rec in mcap_archive.iter_records(archive_id):
        t = rec.get("type")
        if t == "channel":
            channels[int(rec["channel_id"])] = str(rec.get("topic", ""))
        elif t == "message":
            key = (int(rec["channel_id"]), int(rec.get("sequence", 0)))
            messages[key] = rec
    return channels, messages


def _walk_numeric(prefix: str, value: Any) -> List[Tuple[str, float]]:
    """Yield ``(field_path, numeric)`` pairs for every leaf number."""
    out: List[Tuple[str, float]] = []
    if isinstance(value, bool):
        return out  # don't compare bools as 0/1
    if isinstance(value, (int, float)):
        out.append((prefix or "<root>", float(value)))
        return out
    if isinstance(value, dict):
        for k, v in value.items():
            sub = f"{prefix}.{k}" if prefix else str(k)
            out.extend(_walk_numeric(sub, v))
        return out
    if isinstance(value, list):
        for i, v in enumerate(value):
            sub = f"{prefix}[{i}]" if prefix else f"[{i}]"
            out.extend(_walk_numeric(sub, v))
        return out
    return out


def compute_parity(
    archive_a: str, archive_b: str, threshold: float = 0.0,
) -> ParityReport:
    """Top-level comparator entry point used by both the test suite and HTTP."""
    chans_a, msgs_a = _index_archive(archive_a)
    chans_b, msgs_b = _index_archive(archive_b)

    # ------------------------------------------------------------------ topics
    topics_a = {topic: cid for cid, topic in chans_a.items()}
    topics_b = {topic: cid for cid, topic in chans_b.items()}
    common_topics = sorted(set(topics_a) & set(topics_b))
    unmatched_topics = sorted(
        set(topics_a).symmetric_difference(set(topics_b))
    )

    # --------------------------------------------------------------- per-topic
    topic_reports: List[TopicReport] = []
    overall_sum_sq = 0.0
    overall_samples = 0
    overall_max = 0.0
    matched_msg_total = 0
    unmatched_a_total = 0
    unmatched_b_total = 0

    for topic in common_topics:
        cid_a = topics_a[topic]
        cid_b = topics_b[topic]
        # Bucket messages by sequence per side.
        seqs_a = {seq: rec for (cid, seq), rec in msgs_a.items() if cid == cid_a}
        seqs_b = {seq: rec for (cid, seq), rec in msgs_b.items() if cid == cid_b}
        common_seqs = sorted(set(seqs_a) & set(seqs_b))
        unmatched_a_count = len(seqs_a) - len(common_seqs)
        unmatched_b_count = len(seqs_b) - len(common_seqs)

        accs: Dict[str, _FieldAcc] = {}
        for seq in common_seqs:
            ra = seqs_a[seq]
            rb = seqs_b[seq]
            ts = int(ra.get("publish_time_ns", 0))
            fields_a = dict(_walk_numeric("", ra.get("data")))
            fields_b = dict(_walk_numeric("", rb.get("data")))
            for path, va in fields_a.items():
                vb = fields_b.get(path)
                if vb is None:
                    continue  # path missing on B — skip silently
                acc = accs.setdefault(path, _FieldAcc())
                acc.push(va - vb, ts, threshold)

        # Promote per-field accumulators to wire DTOs + roll into overall.
        field_stats: List[FieldStat] = []
        for path, acc in accs.items():
            stat = acc.stat(path)
            field_stats.append(stat)
            overall_sum_sq += acc.sum_sq
            overall_samples += acc.samples
            if acc.max_abs > overall_max:
                overall_max = acc.max_abs

        field_stats.sort(key=lambda s: (-s.max_abs, s.path))
        matched_msg_total += len(common_seqs)
        unmatched_a_total += unmatched_a_count
        unmatched_b_total += unmatched_b_count
        topic_reports.append(TopicReport(
            topic=topic,
            channel_id_a=cid_a,
            channel_id_b=cid_b,
            matched=len(common_seqs),
            unmatched_a=unmatched_a_count,
            unmatched_b=unmatched_b_count,
            fields=field_stats,
        ))

    overall_rms = (
        math.sqrt(overall_sum_sq / overall_samples)
        if overall_samples else 0.0
    )

    return ParityReport(
        archive_a=archive_a,
        archive_b=archive_b,
        threshold=threshold,
        overall_rms=overall_rms,
        overall_max_abs=overall_max,
        matched_messages=matched_msg_total,
        unmatched_a=unmatched_a_total,
        unmatched_b=unmatched_b_total,
        unmatched_topics=unmatched_topics,
        topics=topic_reports,
        is_within_threshold=(overall_max <= max(threshold, 0.0)),
    )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/mcap", tags=["mcap"])


@router.post("/parity", response_model=ParityReport)
def http_compute_parity(
    body: ParityRequest,
    _: str = Depends(current_user),
) -> ParityReport:
    """Compute a parity report between two finalised archives."""
    try:
        return compute_parity(body.archive_a, body.archive_b, body.threshold)
    except HTTPException:
        raise
    except Exception as err:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(err))


__all__ = [
    "router",
    "ParityRequest",
    "ParityReport",
    "TopicReport",
    "FieldStat",
    "compute_parity",
]
