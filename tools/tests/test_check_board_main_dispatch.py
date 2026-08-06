from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "check_board_main_dispatch.py"


spec = importlib.util.spec_from_file_location("check_board_main_dispatch", MODULE_PATH)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _write_board(root: Path, board_id: str, status: str = "draft") -> None:
    path = root / "embedded" / "boards" / board_id
    path.mkdir(parents=True)
    (path / "board.yaml").write_text(
        f"schema_version: 1\nboard_id: {board_id}\nstatus: {status}\n",
        encoding="utf-8",
    )


def _write_main(root: Path, body: str) -> None:
    path = root / "embedded" / "firmware"
    path.mkdir(parents=True)
    (path / "main.cpp").write_text(body, encoding="utf-8")


def test_passes_when_every_board_has_dispatch(tmp_path: Path) -> None:
    _write_board(tmp_path, "pixhawk-6x", "production")
    _write_board(tmp_path, "badr3-h753", "draft")
    _write_main(
        tmp_path,
        """
        #if defined(JIHAD_BOARD_PIXHAWK_6X)
        namespace jihad::boards::pixhawk_6x { int board_init() noexcept; }
        static int do_board_init() { return jihad::boards::pixhawk_6x::board_init(); }
        #elif defined(JIHAD_BOARD_BADR3_H753)
        namespace jihad::boards::badr3_h753 { int board_init() noexcept; }
        static int do_badr3_board_init() { return jihad::boards::badr3_h753::board_init(); }
        #endif
        """,
    )
    summary = mod.run_checks(tmp_path)
    assert summary["issues"] == []


def test_fails_when_macro_missing(tmp_path: Path) -> None:
    _write_board(tmp_path, "badr3-h753")
    _write_main(tmp_path, "static int do_board_init() { return 0; }\n")
    summary = mod.run_checks(tmp_path)
    assert any("JIHAD_BOARD_BADR3_H753" in issue for issue in summary["issues"])


def test_fails_when_board_init_call_missing(tmp_path: Path) -> None:
    _write_board(tmp_path, "badr3-h753")
    _write_main(
        tmp_path,
        """
        #if defined(JIHAD_BOARD_BADR3_H753)
        namespace jihad::boards::badr3_h753 { int board_init() noexcept; }
        static int do_board_init() { return 0; }
        #endif
        """,
    )
    summary = mod.run_checks(tmp_path)
    assert any("boards::badr3_h753::board_init dispatch missing" in issue for issue in summary["issues"])


def test_reports_board_status_and_manifest_path(tmp_path: Path) -> None:
    _write_board(tmp_path, "pixhawk-6x", "production")
    _write_main(
        tmp_path,
        """
        #if defined(JIHAD_BOARD_PIXHAWK_6X)
        namespace jihad::boards::pixhawk_6x { int board_init() noexcept; }
        static int do_board_init() { return jihad::boards::pixhawk_6x::board_init(); }
        #endif
        """,
    )
    summary = mod.run_checks(tmp_path)
    row = summary["boards"][0]
    assert row["status"] == "production"
    assert row["path"] == "embedded/boards/pixhawk-6x/board.yaml"


def test_live_repo_has_badr3_dispatch() -> None:
    summary = mod.run_checks(ROOT)
    rows = {row["board_id"]: row for row in summary["boards"]}
    assert "badr3-h753" in rows
    assert rows["badr3-h753"]["has_macro"]
    assert rows["badr3-h753"]["has_board_init_call"]
