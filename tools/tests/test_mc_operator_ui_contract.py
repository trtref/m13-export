"""Cross-language gate for the 12 operator MC/Sensitivity dimensions.

This is intentionally source-based: it compares the authoritative Pydantic
``le=`` constraints with both Vue surfaces without importing the native
extension. A backend envelope change therefore cannot leave either operator
input accepting a value that the server will reject.

@req Rule #14 Rule #16 Rule #47 Rule #59
"""

from __future__ import annotations

import ast
import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = REPO_ROOT / "py_glue/m13_py/server/schemas.py"
SIM_TS = REPO_ROOT / "web/src/api/sim.ts"
MONTE_CARLO = REPO_ROOT / "web/src/components/gnc/GncMonteCarloPanel.vue"
SENSITIVITY = REPO_ROOT / "web/src/components/gnc/GncSensitivityCard.vue"
SENSITIVITY_API = REPO_ROOT / "web/src/api/sensitivity.ts"

FIELD_TO_UI = {
    "isp_sigma_pct": "isp-sigma",
    "burn_duration_sigma_pct": "burn-duration-sigma",
    "cy_beta_sigma_pct": "cy-beta-sigma",
    "cl_p_sigma_pct": "cl-p-sigma",
    "cn_r_sigma_pct": "cn-r-sigma",
    "cn_delta_sigma_pct": "cn-delta-sigma",
    "cm_delta_sigma_pct": "cm-delta-sigma",
    "cp_shift_sigma_m": "cp-shift-sigma",
    "magnus_sigma_pct": "magnus-sigma",
    "base_drag_sigma_pct": "base-drag-sigma",
    "compressibility_sigma_pct": "compressibility-sigma",
    "fin_effectiveness_sigma_pct": "fin-effectiveness-sigma",
}


def _server_maxima() -> dict[str, float]:
    tree = ast.parse(SCHEMAS.read_text(encoding="utf-8"))
    model = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "MCDispersions"
    )
    maxima: dict[str, float] = {}
    for statement in model.body:
        if not isinstance(statement, ast.AnnAssign):
            continue
        if not isinstance(statement.target, ast.Name):
            continue
        if not isinstance(statement.value, ast.Call):
            continue
        if getattr(statement.value.func, "id", None) != "Field":
            continue
        le_keyword = next(
            (kw for kw in statement.value.keywords if kw.arg == "le"),
            None,
        )
        if le_keyword is not None:
            maxima[statement.target.id] = float(ast.literal_eval(le_keyword.value))
    return maxima


def test_all_12_fields_exist_in_the_typescript_wire_contract() -> None:
    source = SIM_TS.read_text(encoding="utf-8")
    interface = re.search(
        r"export interface MCDispersionsRequest\s*\{(?P<body>.*?)^\}",
        source,
        re.MULTILINE | re.DOTALL,
    )
    assert interface is not None
    for field in FIELD_TO_UI:
        assert re.search(rf"^\s*{field}\?:\s*number;", interface["body"], re.MULTILINE)


def test_monte_carlo_exposes_each_field_at_the_pydantic_maximum() -> None:
    source = MONTE_CARLO.read_text(encoding="utf-8")
    maxima = _server_maxima()
    for field, ui_name in FIELD_TO_UI.items():
        input_tag = re.search(
            rf'<input(?=[^>]*data-field="{re.escape(ui_name)}")'
            rf'(?=[^>]*max="(?P<max>[0-9.]+)")[^>]*>',
            source,
            re.DOTALL,
        )
        assert input_tag is not None, f"missing Monte Carlo input for {field}"
        assert float(input_tag["max"]) == maxima[field]


def test_sensitivity_exposes_each_field_at_the_pydantic_maximum() -> None:
    source = SENSITIVITY.read_text(encoding="utf-8")
    maxima = _server_maxima()
    max_block = re.search(
        r"const DIM_MAXES:[^{]+\{(?P<body>.*?)^\}",
        source,
        re.MULTILINE | re.DOTALL,
    )
    assert max_block is not None
    for field in FIELD_TO_UI:
        value = re.search(
            rf"^\s*{field}:\s*(?P<max>[0-9.]+),",
            max_block["body"],
            re.MULTILINE,
        )
        assert value is not None, f"missing Sensitivity maximum for {field}"
        assert float(value["max"]) == maxima[field]


def test_both_panels_forward_each_field_instead_of_rendering_dead_controls() -> None:
    monte_carlo = MONTE_CARLO.read_text(encoding="utf-8")
    sensitivity = SENSITIVITY.read_text(encoding="utf-8")
    for field in FIELD_TO_UI:
        assert f"dispersions.{field} =" in monte_carlo
        assert re.search(rf"^\s*{field}:\s*0,", sensitivity, re.MULTILINE)
    assert "dispersions: { ...dispersions.value }" in sensitivity


def test_sensitivity_labels_cover_each_new_operator_dimension() -> None:
    source = SENSITIVITY_API.read_text(encoding="utf-8")
    for field in FIELD_TO_UI:
        assert re.search(rf"^\s*{field}:\s*'[^']+',", source, re.MULTILINE)
