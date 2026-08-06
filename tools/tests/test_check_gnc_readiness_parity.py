from __future__ import annotations

import pytest

from tools import check_gnc_readiness_parity as gate


def _ts(*entries: str) -> list[str]:
    lines = [
        "const GNC_READINESS_SECTIONS = Object.freeze([",
        *entries,
        "]);",
    ]
    return lines


def _py(*keys: str) -> list[str]:
    return [
        "_GNC_READINESS_SECTIONS = (",
        *(f'    ("{key}", lambda d: None),' for key in keys),
        ")",
    ]


def test_negative_ts_python_section_drift_is_detected() -> None:
    ts_server, _ = gate._parse_ts(_ts("{ key: 'nav', kind: 'server' },"))
    py_keys = gate._parse_py(_py("control"))
    assert ts_server - py_keys == {"nav"}
    assert py_keys - ts_server == {"control"}


def test_positive_matching_server_sections_pass() -> None:
    ts_server, _ = gate._parse_ts(_ts("{ key: 'nav', kind: 'server' },"))
    assert ts_server == gate._parse_py(_py("nav"))


def test_edge_missing_typescript_anchor_fails_loudly() -> None:
    with pytest.raises(SystemExit, match="declaration"):
        gate._parse_ts(["const unrelated = []"])


def test_smoke_live_repository_parsers_agree() -> None:
    ts_server, _ = gate._parse_ts(gate._read_lines(gate.TS_STORE))
    py_keys = gate._parse_py(gate._read_lines(gate.PY_CONFIG))
    assert ts_server == py_keys


def test_positive_ui_only_section_stays_out_of_server_contract() -> None:
    server, ui_only = gate._parse_ts(
        _ts(
            "{ key: 'nav', kind: 'server' },",
            "{ key: 'autothrottle', kind: 'ui-only' },",
        )
    )
    assert server == {"nav"}
    assert ui_only == {"autothrottle"}
