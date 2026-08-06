# SPDX-License-Identifier: Apache-2.0
"""Single-source Sanaa imagery pyramid contract tests."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "build_sanaa_uniform_imagery.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "build_sanaa_uniform_imagery",
        TOOL_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


imagery = _load_tool()


def _source_tree(root: Path) -> None:
    for tile in imagery.tiles_at_level(imagery.SOURCE_ZOOM):
        path = imagery.source_path(root, tile)
        path.parent.mkdir(parents=True, exist_ok=True)
        # A coordinate-dependent gradient catches child ordering and accidental
        # independent-parent substitution without relying on external imagery.
        image = Image.new(
            "RGB",
            (256, 256),
            (
                (tile.x * 17) % 256,
                (tile.y * 29) % 256,
                ((tile.x + tile.y) * 11) % 256,
            ),
        )
        image.save(path, format="JPEG", quality=95)


def _small_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imagery, "ROOT_ZOOM", imagery.SOURCE_ZOOM - 1)
    monkeypatch.setattr(imagery, "ROOT_X_MAX", imagery.ROOT_X_MIN)
    monkeypatch.setattr(imagery, "ROOT_Y_MAX", imagery.ROOT_Y_MIN)


def _jpeg_bytes(color: tuple[int, int, int] = (50, 100, 150)) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (256, 256), color).save(stream, format="JPEG", quality=95)
    return stream.getvalue()


def test_fixed_sanaa_coverage_and_tile_count() -> None:
    assert len(imagery.tiles_at_level(10)) == 1
    assert len(imagery.tiles_at_level(11)) == 4
    assert len(imagery.tiles_at_level(12)) == 16
    assert len(imagery.tiles_at_level(13)) == 64
    assert len(imagery.tiles_at_level(14)) == 256
    assert len(imagery.tiles_at_level(15)) == 1024
    assert len(imagery.tiles_at_level(16)) == 4096
    assert len(imagery.tiles_at_level(17)) == 16384
    assert len(imagery.tiles_at_level(18)) == 65536
    assert len(imagery.all_tiles()) == 87381

    source = imagery.build_manifest()["sources"][0]
    assert source["rectangle"] == pytest.approx(
        {
            "west": 43.9453125,
            "south": 15.284185114076433,
            "east": 44.296875,
            "north": 15.623036831528252,
        }
    )


def test_manifest_requires_one_z18_derived_source() -> None:
    document = imagery.build_manifest()
    assert document["version"] == 2
    assert document["complete"] is True
    assert document["resolutionProfile"] == "sanaa-single-source-z18"
    assert document["derivation"] == "downsampled-single-source"
    assert document["sourceLevel"] == 18
    assert len(document["sources"]) == 1
    source = document["sources"][0]
    assert source["id"] == "sanaa-uniform"
    assert source["url"] == "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg"
    assert (source["minimumLevel"], source["maximumLevel"]) == (10, 18)
    assert source["credit"].endswith("derived from Z18")


def test_build_derives_every_parent_and_check_rejects_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _small_coverage(monkeypatch)
    source_root = tmp_path / "source-z18"
    output_root = tmp_path / "sanaa-uniform"
    manifest = tmp_path / "offline-imagery.json"
    _source_tree(source_root)

    imagery.build(source_root, output_root, manifest)
    imagery.check_tiles(output_root)
    imagery.check_manifest(manifest)
    assert len(list(output_root.glob("*/*/*.jpg"))) == 5
    assert json.loads(manifest.read_text()) == imagery.build_manifest()

    parent = imagery.tiles_at_level(imagery.SOURCE_ZOOM - 1)[0]
    Image.new("RGB", (256, 256), (255, 0, 255)).save(
        imagery.tile_path(output_root, parent),
        format="JPEG",
    )
    with pytest.raises(imagery.UniformImageryError, match="parent/child imagery drift"):
        imagery.check_tiles(output_root)


def test_build_fails_before_publication_when_a_z18_source_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _small_coverage(monkeypatch)
    source_root = tmp_path / "source-z18"
    output_root = tmp_path / "sanaa-uniform"
    manifest = tmp_path / "offline-imagery.json"
    _source_tree(source_root)
    imagery.source_path(
        source_root,
        imagery.tiles_at_level(imagery.SOURCE_ZOOM)[0],
    ).unlink()

    with pytest.raises(imagery.UniformImageryError, match="source is incomplete"):
        imagery.build(source_root, output_root, manifest)
    assert not output_root.exists()
    assert not manifest.exists()


class _Response:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self.payload


def test_source_download_retries_validates_and_publishes_atomically(
    tmp_path: Path,
) -> None:
    tile = imagery.tiles_at_level(imagery.SOURCE_ZOOM)[0]
    replies = iter([b"<html>temporary error</html>", _jpeg_bytes()])
    calls: list[str] = []

    def opener(request, *, timeout):
        calls.append(request.full_url)
        assert timeout == 1.0
        return _Response(next(replies))

    status = imagery.fetch_source_tile(
        tmp_path,
        tile,
        retries=2,
        timeout_s=1.0,
        opener=opener,
        sleep=lambda _delay: None,
    )

    assert status == "ok"
    assert calls == [imagery.source_url(tile), imagery.source_url(tile)]
    imagery.open_tile(imagery.source_path(tmp_path, tile))
    assert not list(tmp_path.rglob("*.part"))
    assert (
        imagery.fetch_source_tile(
            tmp_path,
            tile,
            opener=lambda *_args, **_kwargs: pytest.fail("valid tile re-fetched"),
        )
        == "skip"
    )


def test_remote_reader_reuses_one_persistent_session_per_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _jpeg_bytes()
    sessions: list[object] = []

    class Response(_Response):
        content = payload

        def raise_for_status(self) -> None:
            return None

    class Session:
        def __init__(self):
            self.headers: dict[str, str] = {}
            self.urls: list[str] = []
            sessions.append(self)

        def get(self, url: str, *, timeout: float):
            assert timeout == 2.0
            self.urls.append(url)
            return Response(payload)

    monkeypatch.setattr(imagery, "requests", SimpleNamespace(Session=Session))
    monkeypatch.delattr(imagery._HTTP_THREAD_STATE, "session", raising=False)
    request = imagery.urllib.request.Request("https://example.invalid/tile.jpg")

    assert imagery.read_remote_payload(request, 2.0) == payload
    assert imagery.read_remote_payload(request, 2.0) == payload
    assert len(sessions) == 1
    session = sessions[0]
    assert isinstance(session, Session)
    assert session.urls == [request.full_url, request.full_url]
    assert session.headers["User-Agent"] == imagery.USER_AGENT


def test_run_rejects_unsafe_download_controls() -> None:
    with pytest.raises(imagery.UniformImageryError, match="workers"):
        imagery.run(["--workers", "0"])
    with pytest.raises(imagery.UniformImageryError, match="retries"):
        imagery.run(["--retries", "0"])
    with pytest.raises(imagery.UniformImageryError, match="timeout-s"):
        imagery.run(["--timeout-s", "nan"])
