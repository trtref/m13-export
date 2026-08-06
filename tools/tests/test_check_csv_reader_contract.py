from pathlib import Path

import check_csv_reader_contract as gate


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_detects_python_csv_reader_bypass(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "py_glue/m13_py/bad.py",
        "import csv\nrows = csv.reader(open('table.csv'))\n",
    )

    issues = gate.audit_root(tmp_path)

    assert any("raw csv.reader/DictReader" in issue for issue in issues)


def test_detects_positional_header_bypass(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "tools/bad.py",
        "header = Path('table.csv').read_text().splitlines()[0]\n",
    )

    issues = gate.audit_root(tmp_path)

    assert any("positional splitlines CSV header" in issue for issue in issues)


def test_detects_typescript_line_split_bypass(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "web/src/bad.ts",
        r"const lines = csvText.split(/\r?\n/)",
    )

    issues = gate.audit_root(tmp_path)

    assert any("raw line-split CSV reader" in issue for issue in issues)


def test_shared_python_reader_is_allowed(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "py_glue/m13_py/good.py",
        "from m13_py.csv_table import read_csv_table\n"
        "rows = read_csv_table('table.csv')\n",
    )

    assert gate.audit_root(tmp_path) == []


def test_non_csv_text_split_is_not_flagged(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "web/src/good.ts",
        "const words = message.split(' ')\n",
    )

    assert gate.audit_root(tmp_path) == []


def test_live_repository_uses_shared_readers() -> None:
    assert gate.audit_root() == []
