#!/usr/bin/env python3
"""Rotate Rule #11's current-session record into an immutable archive file."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import tempfile
from pathlib import Path

import check_session_record_location as contract


ROOT = Path(__file__).resolve().parent.parent
_HEADING_RE = re.compile(
    r"^### (?P<record_id>[A-Za-z0-9][A-Za-z0-9._+-]*) "
    r"— (?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2}) — (?P<status>.+)$"
)


class ArchiveError(RuntimeError):
    """Raised when rotating would lose, overwrite, or ambiguously index data."""


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _extract_record(text: str) -> tuple[str, int, int]:
    bounds = contract._current_record_bounds(text)
    if bounds is None:
        raise ArchiveError("current-session markers are missing, duplicated, or reversed")
    begin, end = bounds
    record = text[begin:end].strip()
    if not record:
        raise ArchiveError("current-session record is empty")
    if len(record.encode("utf-8")) > contract.MAX_CURRENT_RECORD_BYTES:
        raise ArchiveError("current-session record exceeds the 2 KiB budget")
    return record, begin, end


def _record_identity(record: str) -> tuple[str, str, str]:
    first_line = record.splitlines()[0]
    match = _HEADING_RE.fullmatch(first_line)
    if match is None:
        raise ArchiveError(
            "record heading must be: "
            "'### J-ID — YYYY-MM-DD — STATUS'"
        )
    return (
        match.group("record_id"),
        match.group("date"),
        match.group("status"),
    )


def _archive_payload(record_id: str, date: str, record: str) -> bytes:
    return (
        f"# Session Closure — {record_id}\n\n"
        "<!-- SESSION_ARCHIVE_RECORD -->\n\n"
        f"> Rotated from `PENDING_PLAN.md` on {date} by Rule #11.\n\n"
        f"{record}\n"
    ).encode("utf-8")


def rotate(root: Path = ROOT) -> Path:
    pending_path = root / contract.PENDING_REL
    index_path = root / contract.ARCHIVE_INDEX_REL
    if not pending_path.is_file():
        raise ArchiveError(f"missing {contract.PENDING_REL}")
    if not index_path.is_file():
        raise ArchiveError(f"missing {contract.ARCHIVE_INDEX_REL}")

    pending_text = pending_path.read_text(encoding="utf-8")
    record, begin, end = _extract_record(pending_text)
    record_id, date, status = _record_identity(record)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", record_id).strip("-")
    filename = f"{date}_{slug}.md"
    archive_path = root / contract.ARCHIVE_DIR_REL / filename
    payload = _archive_payload(record_id, date, record)
    digest = hashlib.sha256(payload).hexdigest()

    if archive_path.exists():
        if archive_path.read_bytes() == payload:
            raise ArchiveError(f"record is already archived: {filename}")
        raise ArchiveError(f"archive target exists with different content: {filename}")

    index_text = index_path.read_text(encoding="utf-8")
    if index_text.count(contract.ARCHIVE_INDEX_MARKER) != 1:
        raise ArchiveError("archive index marker is missing or duplicated")
    if f"path={filename} " in index_text:
        raise ArchiveError(f"archive index already contains: {filename}")
    rotation_heading = "\n## Rotation\n"
    if rotation_heading not in index_text:
        raise ArchiveError("archive index has no Rotation section")

    entry = (
        f"<!-- SESSION_ARCHIVE_FILE path={filename} bytes={len(payload)} "
        f"sha256={digest} -->\n\n"
        f"- [{record_id} — {date}]({filename}) — bytes: `{len(payload)}`; "
        f"sha256: `{digest}`; status: `{status}`.\n\n"
    )
    next_index = index_text.replace(rotation_heading, f"\n{entry}## Rotation\n", 1)
    next_pending = (
        pending_text[:begin].rstrip()
        + "\n"
        + pending_text[end:].lstrip("\n")
    )

    # Preserve the source record until both durable archive artefacts exist.
    _atomic_write(archive_path, payload)
    _atomic_write(index_path, next_index.encode("utf-8"))
    _atomic_write(pending_path, next_pending.encode("utf-8"))
    return archive_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="validate only")
    mode.add_argument("--archive", action="store_true", help="rotate the record")
    args = parser.parse_args()

    if args.check:
        result = contract.audit(ROOT)
        for issue in result["issues"]:
            print(f"ERROR: {issue}")
        return 1 if result["issues"] else 0

    try:
        archive_path = rotate(ROOT)
    except ArchiveError as error:
        print(f"ERROR: {error}")
        return 1
    print(f"Archived current session record: {archive_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
