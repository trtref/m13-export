#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Download and build one visually coherent offline imagery pyramid for Sanaa.

The authoritative pixels are central-Sanaa Z18 Esri World Imagery tiles.
Every lower level is generated locally by downsampling its four children; the
tool never downloads independent Z10..Z17 imagery.  This prevents Cesium
quadtree refinement from mixing unrelated colour treatments at adjacent
levels and provides roughly 0.58 m/pixel near Sanaa.

The fixed Z10 root tile covers the urban mission area:

    west=43.9453125, south=15.2841851141,
    east=44.296875, north=15.6230368315

This focused footprint keeps buildings and roads visible without multiplying
the former broad regional cache into millions of tiles.  Cesium falls back to
the general imagery provider outside this rectangle.  The complete cache is
87,381 tiles.

Examples::

    python3 tools/build_sanaa_uniform_imagery.py --download
    python3 tools/build_sanaa_uniform_imagery.py --check
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Iterable

from PIL import Image, ImageChops, ImageStat

try:
    import requests
except ImportError:  # urllib remains the dependency-free fallback.
    requests = None


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "web" / "public" / "tiles" / "sanaa-uniform"
DEFAULT_SOURCE_ROOT = DEFAULT_OUTPUT_ROOT / "18"
DEFAULT_MANIFEST = REPO_ROOT / "web" / "public" / "tiles" / "offline-imagery.json"

ROOT_ZOOM = 10
SOURCE_ZOOM = 18
ROOT_X_MIN = 637
ROOT_X_MAX = 637
ROOT_Y_MIN = 467
ROOT_Y_MAX = 467
JPEG_QUALITY = 98
MAX_PARENT_RMS = 3.0
DEFAULT_WORKERS = 16
DEFAULT_RETRIES = 3
DEFAULT_TIMEOUT_S = 20.0
DEFAULT_DISK_RESERVE_BYTES = 1 * 1024**3
MAX_ESTIMATED_SOURCE_TILE_BYTES = 64 * 1024
ESRI_WORLD_IMAGERY_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/"
    "World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
USER_AGENT = "JIHAD-Sanaa-uniform-imagery/2.0 (operator-managed cache)"
_HTTP_THREAD_STATE = threading.local()
_REQUEST_EXCEPTIONS: tuple[type[BaseException], ...] = (
    (requests.RequestException,) if requests is not None else ()
)


@dataclass(frozen=True, order=True)
class Tile:
    z: int
    x: int
    y: int


class UniformImageryError(RuntimeError):
    """A visible build/check failure for the Sanaa imagery artifact."""


_DOWNLOAD_EXCEPTIONS = (
    OSError,
    TimeoutError,
    urllib.error.URLError,
    UniformImageryError,
) + _REQUEST_EXCEPTIONS


def latitude_at_tile_edge(y: int, zoom: int) -> float:
    mercator = math.pi * (1.0 - (2.0 * y) / (1 << zoom))
    return math.degrees(math.atan(math.sinh(mercator)))


def longitude_at_tile_edge(x: int, zoom: int) -> float:
    return (x / (1 << zoom)) * 360.0 - 180.0


def tiles_at_level(level: int) -> list[Tile]:
    if not ROOT_ZOOM <= level <= SOURCE_ZOOM:
        raise ValueError(
            f"level must be in [{ROOT_ZOOM}, {SOURCE_ZOOM}], got {level}"
        )
    scale = 1 << (level - ROOT_ZOOM)
    return [
        Tile(level, x, y)
        for x in range(ROOT_X_MIN * scale, (ROOT_X_MAX + 1) * scale)
        for y in range(ROOT_Y_MIN * scale, (ROOT_Y_MAX + 1) * scale)
    ]


def all_tiles() -> list[Tile]:
    return [
        tile
        for level in range(ROOT_ZOOM, SOURCE_ZOOM + 1)
        for tile in tiles_at_level(level)
    ]


def tile_path(root: Path, tile: Tile) -> Path:
    return root / str(tile.z) / str(tile.x) / f"{tile.y}.jpg"


def open_tile(path: Path) -> Image.Image:
    try:
        image = Image.open(path)
        image.load()
    except (OSError, ValueError) as exc:
        raise UniformImageryError(
            f"invalid imagery tile {path}: {type(exc).__name__}: {exc}"
        ) from exc
    if image.size != (256, 256):
        raise UniformImageryError(
            f"imagery tile {path} is {image.size[0]}x{image.size[1]}, expected 256x256"
        )
    return image.convert("RGB")


def validate_source_payload(payload: bytes) -> None:
    """Reject HTML/error bodies, corrupt images, and non-JPEG source tiles."""
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image.load()
            image_format = image.format
            image_size = image.size
    except (OSError, ValueError) as exc:
        raise UniformImageryError(
            f"downloaded imagery is invalid: {type(exc).__name__}: {exc}"
        ) from exc
    if image_format != "JPEG":
        raise UniformImageryError(
            f"downloaded imagery format is {image_format or 'unknown'}, expected JPEG"
        )
    if image_size != (256, 256):
        raise UniformImageryError(
            f"downloaded imagery is {image_size[0]}x{image_size[1]}, expected 256x256"
        )


def validate_source_file(path: Path) -> None:
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise UniformImageryError(
            f"source imagery is unreadable at {path}: {type(exc).__name__}: {exc}"
        ) from exc
    validate_source_payload(payload)


def source_path(source_root: Path, tile: Tile) -> Path:
    if tile.z != SOURCE_ZOOM:
        raise ValueError(
            f"only authoritative Z{SOURCE_ZOOM} source tiles may be copied"
        )
    return source_root / str(tile.x) / f"{tile.y}.jpg"


def source_url(tile: Tile) -> str:
    if tile.z != SOURCE_ZOOM:
        raise ValueError(
            f"only authoritative Z{SOURCE_ZOOM} source tiles may be downloaded"
        )
    return ESRI_WORLD_IMAGERY_URL.format(z=tile.z, y=tile.y, x=tile.x)


def atomic_write_source(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.part"
    )
    try:
        with temporary.open("wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_remote_payload(request: urllib.request.Request, timeout_s: float) -> bytes:
    """Read through one persistent HTTPS session per download worker."""
    if requests is None:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.read()

    session = getattr(_HTTP_THREAD_STATE, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(
            {"User-Agent": USER_AGENT, "Accept": "image/jpeg"}
        )
        _HTTP_THREAD_STATE.session = session
    with session.get(request.full_url, timeout=timeout_s) as response:
        response.raise_for_status()
        return response.content


def fetch_source_tile(
    source_root: Path,
    tile: Tile,
    *,
    retries: int = DEFAULT_RETRIES,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    opener: Callable[..., BinaryIO] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Fetch one source tile atomically, or skip an already valid tile."""
    destination = source_path(source_root, tile)
    if destination.is_file():
        try:
            validate_source_file(destination)
            return "skip"
        except UniformImageryError:
            pass

    last_error: BaseException | None = None
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(
                source_url(tile),
                headers={"User-Agent": USER_AGENT, "Accept": "image/jpeg"},
            )
            if opener is None:
                payload = read_remote_payload(request, timeout_s)
            else:
                with opener(request, timeout=timeout_s) as response:
                    payload = response.read()
            validate_source_payload(payload)
            atomic_write_source(destination, payload)
            return "ok"
        except _DOWNLOAD_EXCEPTIONS as exc:
            last_error = exc
            if attempt < retries:
                sleep(float(attempt))

    assert last_error is not None
    raise UniformImageryError(
        f"failed to download Z{tile.z}/{tile.x}/{tile.y} after {retries} "
        f"attempt(s): {type(last_error).__name__}: {last_error}"
    )


def preflight_download(source_root: Path, missing_tiles: int) -> None:
    probe = source_root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free_bytes = shutil.disk_usage(probe).free
    required_bytes = (
        missing_tiles * MAX_ESTIMATED_SOURCE_TILE_BYTES
        + DEFAULT_DISK_RESERVE_BYTES
    )
    if free_bytes < required_bytes:
        raise UniformImageryError(
            "insufficient disk space for Sanaa imagery: "
            f"need {required_bytes / 1024**3:.2f} GiB including reserve, "
            f"have {free_bytes / 1024**3:.2f} GiB"
        )


def download_source_tiles(
    source_root: Path,
    *,
    workers: int = DEFAULT_WORKERS,
    retries: int = DEFAULT_RETRIES,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> None:
    source_tiles = tiles_at_level(SOURCE_ZOOM)
    missing_or_invalid: list[Tile] = []
    for tile in source_tiles:
        path = source_path(source_root, tile)
        try:
            validate_source_file(path)
        except UniformImageryError:
            missing_or_invalid.append(tile)
    if not missing_or_invalid:
        print(
            f"Sanaa Z{SOURCE_ZOOM} source already complete: "
            f"{len(source_tiles)} tiles"
        )
        return

    preflight_download(source_root, len(missing_or_invalid))
    print(
        f"Downloading {len(missing_or_invalid)} Sanaa Z{SOURCE_ZOOM} "
        f"source tiles with {workers} workers...",
        flush=True,
    )
    completed = 0
    failures: list[str] = []
    executor = ThreadPoolExecutor(max_workers=workers)
    futures = {}
    try:
        futures = {
            executor.submit(
                fetch_source_tile,
                source_root,
                tile,
                retries=retries,
                timeout_s=timeout_s,
            ): tile
            for tile in missing_or_invalid
        }
        for future in as_completed(futures):
            tile = futures[future]
            try:
                future.result()
            except UniformImageryError as exc:
                failures.append(f"Z{tile.z}/{tile.x}/{tile.y}: {exc}")
            completed += 1
            if completed % 250 == 0 or completed == len(futures):
                print(
                    f"  source progress {completed}/{len(futures)}; "
                    f"failures={len(failures)}",
                    flush=True,
                )
    except KeyboardInterrupt:
        for future in futures:
            future.cancel()
        executor.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)
    if failures:
        failures.sort()
        raise UniformImageryError(
            f"Sanaa source download incomplete: {len(failures)} failure(s); "
            f"first={failures[0]}"
        )


def compose_parent(root: Path, parent: Tile) -> Image.Image:
    canvas = Image.new("RGB", (512, 512))
    for dx in range(2):
        for dy in range(2):
            child = Tile(parent.z + 1, parent.x * 2 + dx, parent.y * 2 + dy)
            canvas.paste(open_tile(tile_path(root, child)), (dx * 256, dy * 256))
    return canvas.resize((256, 256), Image.Resampling.LANCZOS)


def save_jpeg(path: Path, image: Image.Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(
        path,
        format="JPEG",
        quality=JPEG_QUALITY,
        subsampling=0,
        optimize=True,
    )


def build_manifest() -> dict[str, object]:
    return {
        "version": 2,
        "complete": True,
        "resolutionProfile": f"sanaa-single-source-z{SOURCE_ZOOM}",
        "derivation": "downsampled-single-source",
        "sourceLevel": SOURCE_ZOOM,
        "sources": [
            {
                "id": "sanaa-uniform",
                "label": "Sanaa uniform offline imagery",
                "url": "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
                "minimumLevel": ROOT_ZOOM,
                "maximumLevel": SOURCE_ZOOM,
                "rectangle": {
                    "west": longitude_at_tile_edge(ROOT_X_MIN, ROOT_ZOOM),
                    "south": latitude_at_tile_edge(ROOT_Y_MAX + 1, ROOT_ZOOM),
                    "east": longitude_at_tile_edge(ROOT_X_MAX + 1, ROOT_ZOOM),
                    "north": latitude_at_tile_edge(ROOT_Y_MIN, ROOT_ZOOM),
                },
                "tileCount": len(all_tiles()),
                "complete": True,
                "credit": (
                    "Offline cache · Esri World Imagery · lower levels derived "
                    f"from Z{SOURCE_ZOOM}"
                ),
            }
        ],
    }


def atomic_write_json(path: Path, document: dict[str, object]) -> None:
    payload = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        with temporary.open("wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build(source_root: Path, output_root: Path, manifest_path: Path) -> None:
    source_tiles = tiles_at_level(SOURCE_ZOOM)
    missing = [
        source_path(source_root, tile)
        for tile in source_tiles
        if not source_path(source_root, tile).is_file()
    ]
    if missing:
        raise UniformImageryError(
            f"authoritative Z{SOURCE_ZOOM} source is incomplete: "
            f"{len(missing)} tile(s) missing; "
            f"first={missing[0]}"
        )

    output_root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".sanaa-uniform-build-",
        dir=output_root.parent,
    ) as temporary_directory:
        staged_root = Path(temporary_directory) / output_root.name
        for tile in source_tiles:
            source = source_path(source_root, tile)
            open_tile(source)
            destination = tile_path(staged_root, tile)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

        for level in range(SOURCE_ZOOM - 1, ROOT_ZOOM - 1, -1):
            for parent in tiles_at_level(level):
                save_jpeg(tile_path(staged_root, parent), compose_parent(staged_root, parent))

        check_tiles(staged_root)
        backup = output_root.with_name(f".{output_root.name}.old-{os.getpid()}")
        if backup.exists():
            shutil.rmtree(backup)
        if output_root.exists():
            output_root.rename(backup)
        try:
            staged_root.rename(output_root)
        except Exception:
            if backup.exists() and not output_root.exists():
                backup.rename(output_root)
            raise
        if backup.exists():
            shutil.rmtree(backup)

    atomic_write_json(manifest_path, build_manifest())


def parent_rms(root: Path, parent: Tile) -> float:
    expected = compose_parent(root, parent)
    actual = open_tile(tile_path(root, parent))
    return max(ImageStat.Stat(ImageChops.difference(actual, expected)).rms)


def check_tiles(root: Path) -> None:
    expected = all_tiles()
    expected_paths = {tile_path(root, tile) for tile in expected}
    actual_paths = set(root.glob("*/*/*.jpg")) if root.is_dir() else set()
    missing = sorted(expected_paths - actual_paths)
    extra = sorted(actual_paths - expected_paths)
    if missing or extra:
        detail = (
            f"missing={len(missing)} extra={len(extra)}"
            f" first_missing={missing[0] if missing else 'none'}"
            f" first_extra={extra[0] if extra else 'none'}"
        )
        raise UniformImageryError(f"Sanaa cache tile set mismatch: {detail}")
    for path in sorted(expected_paths):
        open_tile(path)
    for level in range(ROOT_ZOOM, SOURCE_ZOOM):
        for parent in tiles_at_level(level):
            rms = parent_rms(root, parent)
            if rms > MAX_PARENT_RMS:
                raise UniformImageryError(
                    f"parent/child imagery drift at z={level} x={parent.x} "
                    f"y={parent.y}: RMS={rms:.3f} > {MAX_PARENT_RMS:.3f}"
                )


def check_manifest(path: Path) -> None:
    try:
        actual = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UniformImageryError(
            f"offline imagery manifest is unreadable: {type(exc).__name__}: {exc}"
        ) from exc
    expected = build_manifest()
    if actual != expected:
        expected_hash = hashlib.sha256(
            json.dumps(expected, sort_keys=True).encode()
        ).hexdigest()
        actual_hash = hashlib.sha256(
            json.dumps(actual, sort_keys=True).encode()
        ).hexdigest()
        raise UniformImageryError(
            "offline imagery manifest does not match the Sanaa single-source "
            f"contract: expected_sha256={expected_hash} actual_sha256={actual_hash}"
        )


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument(
        "--download",
        action="store_true",
        help=f"download/resume the authoritative Z{SOURCE_ZOOM} source before building",
    )
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--check", action="store_true")
    return parser.parse_args(list(argv) if argv is not None else None)


def run(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    if args.workers < 1 or args.workers > 64:
        raise UniformImageryError("workers must be in [1, 64]")
    if args.retries < 1 or args.retries > 10:
        raise UniformImageryError("retries must be in [1, 10]")
    if not math.isfinite(args.timeout_s) or args.timeout_s <= 0:
        raise UniformImageryError("timeout-s must be finite and > 0")
    if args.check:
        check_tiles(args.output_root)
        check_manifest(args.manifest)
        print(
            f"Sanaa imagery cache OK: {len(all_tiles())} tiles, "
            f"z{ROOT_ZOOM}..{SOURCE_ZOOM}, all lower levels derived from Z{SOURCE_ZOOM}"
        )
        return 0
    if args.download:
        download_source_tiles(
            args.source_root,
            workers=args.workers,
            retries=args.retries,
            timeout_s=args.timeout_s,
        )
    build(args.source_root, args.output_root, args.manifest)
    print(
        f"Built Sanaa imagery cache: {len(all_tiles())} tiles, "
        f"z{ROOT_ZOOM}..{SOURCE_ZOOM}, all lower levels derived from Z{SOURCE_ZOOM}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
