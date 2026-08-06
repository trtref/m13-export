from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Iterator

_NATIVE_BINDING_GLOBS = ("py_glue/bindings/*.cpp", "py_glue/bindings/*.cc", "py_glue/bindings/*.cxx")
_NATIVE_HEADER_GLOBS = ("core_cpp/include/jihad/**/*.h", "core_cpp/include/jihad/**/*.hpp", "core_cpp/include/jihad/**/*.inl")


def find_repo_root(start: Path | None = None) -> Path | None:
    """Return the repository root containing the native-ABI source tree.

    The helper intentionally keys off the two directories that define the
    extension ABI: ``py_glue/`` for the binding TU(s) and
    ``core_cpp/include/jihad/`` for the public headers. If either side is
    missing, the caller is not on a source checkout and the freshness check
    must be skipped.
    """

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "py_glue").is_dir() and (candidate / "core_cpp").is_dir():
            return candidate
    return None


def _iter_native_sources(repo_root: Path) -> Iterator[Path]:
    seen: set[Path] = set()
    for rel_glob in _NATIVE_BINDING_GLOBS + _NATIVE_HEADER_GLOBS:
        for path in repo_root.glob(rel_glob):
            if path.is_file():
                seen.add(path.resolve())
    for path in sorted(seen, key=lambda p: p.relative_to(repo_root).as_posix()):
        yield path


def compute_fingerprint(repo_root: Path) -> str:
    """Return the deterministic ABI fingerprint for the native module."""

    root = repo_root.resolve()
    digest = sha256()
    files = list(_iter_native_sources(root))
    if not files:
        raise FileNotFoundError(
            f"no native ABI sources found under {root} "
            f"(bindings={_NATIVE_BINDING_GLOBS}, headers={_NATIVE_HEADER_GLOBS})"
        )
    for path in files:
        rel = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(rel)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
