from __future__ import annotations

from pathlib import Path
import hashlib

import pytest
import yaml

from tools.convert_legacy_roll_aero import (
    LegacyRollGrid,
    load_legacy_roll_grid,
    normalize_arabic_decimal_tokens,
    render_catalog_csv,
)


ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / "\u200f\u200f\u200f\u200f\u200f\u200fsimulator_rajeh_v4"


@pytest.mark.parametrize(
    "source_name", ("RAJEH_CO_ROLL_S1.dat", "RAJEH_CO_ROLL_S2.dat")
)
def test_rendered_table_is_canonical_negation_of_source(source_name: str) -> None:
    grid = load_legacy_roll_grid(
        LEGACY / source_name,
        normalize_arabic_decimal=(source_name == "RAJEH_CO_ROLL_S2.dat"),
    )
    payload = render_catalog_csv(grid).decode("utf-8").splitlines()

    assert payload[0] == "Mach,alpha_deg,def_roll,Cll_body"
    first_nonzero_source = next(
        (
            (d, a, m, value)
            for d, block in enumerate(grid.cllda)
            for a, row in enumerate(block)
            for m, value in enumerate(row)
            if value != 0.0
        )
    )
    d_index, a_index, m_index, source_value = first_nonzero_source
    expected_row = (
        m_index * len(grid.alpha_deg) * len(grid.def_roll_deg)
        + a_index * len(grid.def_roll_deg)
        + d_index
        + 1
    )
    assert float(payload[expected_row].split(",")[-1]) == -source_value


def test_stage2_unicode_decimal_requires_explicit_normalization() -> None:
    source = LEGACY / "RAJEH_CO_ROLL_S2.dat"

    with pytest.raises(ValueError, match="contains 210 U\\+066B"):
        load_legacy_roll_grid(source)

    grid = load_legacy_roll_grid(
        source,
        normalize_arabic_decimal=True,
    )
    assert grid.normalized_arabic_decimal_tokens == 210


def test_stage2_numeric_source_contract_matches_live_artifacts() -> None:
    source = LEGACY / "RAJEH_CO_ROLL_S2.dat"
    contract_path = (
        ROOT
        / "data/reference_oracles"
        / "raj_v4_stage2_roll_numeric_source_contract_v1.yaml"
    )
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    raw = source.read_text(encoding="utf-8")
    normalized, count = normalize_arabic_decimal_tokens(raw)

    assert contract["runtime_eligible"] is False
    assert contract["raw_source"]["u066b_decimal_tokens"] == count == 210
    assert contract["raw_source"]["sha256"] == hashlib.sha256(
        source.read_bytes()
    ).hexdigest()
    assert contract["explicit_normalization"][
        "normalized_source_sha256"
    ] == hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    catalog = ROOT / contract["modern_canonical_table"]["file"]
    assert contract["modern_canonical_table"]["sha256"] == hashlib.sha256(
        catalog.read_bytes()
    ).hexdigest()
    assert contract["comparison_policy"][
        "do_not_disable_modern_stage2_roll_aero_to_match_raw_parser_failure"
    ] is True


def test_stage2_runtime_roll_table_starts_at_source_clamp_mach() -> None:
    grid = load_legacy_roll_grid(
        LEGACY / "RAJEH_CO_ROLL_S2.dat",
        normalize_arabic_decimal=True,
    )
    rows = render_catalog_csv(grid, minimum_mach=0.8).decode().splitlines()

    mach_values = {float(row.split(",", 1)[0]) for row in rows[1:]}
    assert min(mach_values) == pytest.approx(0.8)
    assert 0.3 not in mach_values
    assert 0.5 not in mach_values


def test_minimum_mach_must_be_an_authored_axis() -> None:
    grid = load_legacy_roll_grid(LEGACY / "RAJEH_CO_ROLL_S1.dat")
    with pytest.raises(ValueError, match="not an authored Mach axis"):
        render_catalog_csv(grid, minimum_mach=0.81)


def test_zero_does_not_render_as_negative_zero() -> None:
    grid = LegacyRollGrid(
        alpha_deg=(0.0, 1.0),
        mach=(0.1, 0.2),
        def_roll_deg=(0.0, 1.0),
        cllda=(
            ((0.0, 0.0), (0.0, 0.0)),
            ((1.0, 1.0), (1.0, 1.0)),
        ),
    )
    assert ",-0\n" not in render_catalog_csv(grid).decode("utf-8")
