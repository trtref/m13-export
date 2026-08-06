from pathlib import Path

import pytest

from m13_py.csv_table import CsvTableFormatError, read_csv_path, read_csv_text


def test_resolves_real_header_after_bom_comments_and_blanks() -> None:
    table = read_csv_text(
        "\ufeff# provenance\n"
        "\n"
        "  # another comment\n"
        "time_s,thrust_n\n"
        "# data note\n"
        "0,100\n"
        "\n"
        "1,0\n",
        source="fixture.csv",
    )

    assert table.header.line_number == 4
    assert table.header.cells == ("time_s", "thrust_n")
    assert [row.cells for row in table.rows] == [("0", "100"), ("1", "0")]
    assert [row.line_number for row in table.rows] == [6, 8]


def test_preserves_quoted_hash_cell_as_data() -> None:
    table = read_csv_text('name,note\nrow,"# value, not a comment"\n')

    assert table.rows[0].cells == ("row", "# value, not a comment")


def test_fails_clearly_when_no_header_survives() -> None:
    with pytest.raises(
        CsvTableFormatError,
        match="CSV has no header row after comments and blank lines",
    ):
        read_csv_text("\n# provenance\n  # still a comment\n", source="only-comments.csv")


def test_reads_path_with_same_contract(tmp_path: Path) -> None:
    path = tmp_path / "table.csv"
    path.write_text("# comment\n\nx,y\n1,2\n", encoding="utf-8")

    table = read_csv_path(path)

    assert table.header.cells == ("x", "y")
    assert table.rows[0].cells == ("1", "2")
