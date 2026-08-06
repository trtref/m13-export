"""Shared deterministic provenance helpers for generated evidence catalogs."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Iterable

IGNORED_DIRS = {".git", "__pycache__", "build", "node_modules"}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def path_sha256(path: Path) -> str:
    """Hash one file or a directory tree including relative path identity."""
    if path.is_file():
        return _sha256_file(path)
    if not path.is_dir():
        raise FileNotFoundError(path)
    digest = hashlib.sha256()
    files = sorted(
        candidate for candidate in path.rglob("*")
        if candidate.is_file()
        and not (set(candidate.relative_to(path).parts) & IGNORED_DIRS)
    )
    for candidate in files:
        relative = candidate.relative_to(path).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(_sha256_file(candidate)))
    return digest.hexdigest()


def build_input_manifest(root: Path, inputs: Iterable[Path]) -> dict[str, str]:
    manifest: dict[str, str] = {}
    for path in inputs:
        resolved = path.resolve()
        try:
            label = resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            label = str(resolved)
        if label in manifest:
            raise ValueError(f"duplicate provenance input: {label}")
        manifest[label] = path_sha256(resolved)
    return dict(sorted(manifest.items()))


def git_context(root: Path, inputs: Iterable[Path]) -> dict[str, object]:
    paths = []
    for path in inputs:
        try:
            paths.append(path.resolve().relative_to(root.resolve()).as_posix())
        except ValueError:
            continue
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", *paths],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"git_sha": "unknown", "dirty_inputs": None}
    return {
        "git_sha": sha or "unknown",
        "dirty_inputs": None if status.returncode != 0 else bool(status.stdout.strip()),
    }


def strip_volatile_metadata(text: str) -> str:
    """Normalize only context fields; content hashes remain authoritative."""
    volatile = {"generated_utc:", "git_sha:", "dirty_inputs:", "git_dirty_inputs:"}
    return "\n".join(
        line for line in text.splitlines()
        if not any(line.lstrip().startswith(prefix) for prefix in volatile)
    )
