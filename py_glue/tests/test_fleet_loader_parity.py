# SPDX-License-Identifier: Apache-2.0
"""R3.13b — Bit-exact parity gate for the C++ fleet rocket loaders.

For every rocket directory under ``web/public/data/rocket_models/``
(including stage subdirs), this test loads each present aero CSV via two
independent codepaths:

1. **C++**: ``jihad_py.fleet.load_*`` (the R3.13 + R3.13b binding suite).
2. **Python reference**: pandas + a minimal axis/grid builder that mirrors
   the C++ column-resolution rules and dense-grid layout.

The two paths must agree:

* **Axes**: identical sorted unique values (``np.array_equal``).
* **Coefficients**: identical to ULP ≤ 4 (functionally bit-exact at
  IEEE 754 double precision; the 4-ULP slack absorbs any rounding
  difference between ``std::strtod`` and ``pandas.read_csv`` numeric
  parsing).

@req SR-DSN-FLEET-PYBIND-001
@req SR-DSN-FLEET-PARITY-LOADER-001
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import jihad_py


# ---------------------------------------------------------------------------
# Project-root + skip lists.
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROCKETS_DIR = PROJECT_ROOT / "web" / "public" / "data" / "rocket_models"

# Mirror of `BuildsEveryFullyDenseSolidRocket` skip list in
# core_cpp/tests/test_rocket_simulator_factory.cpp. When the catalog
# regenerates a corrupted CSV, drop the entry — the test for that
# rocket will then start asserting parity automatically.
_SKIP_PER_ROCKET_DIR: dict[str, dict[str, str]] = {
    # rocket_dir relative to ROCKETS_DIR : { csv_basename : reason }
    "rocket_canard_warhead_ZO_n/stages/warhead": {
        "aero_coeffs.csv": "scatter (R3.13a known-skip)",
    },
    "rocket_canard_warhead_ph2_n/stages/warhead": {
        "aero_coeffs.csv": "scatter (R3.13a known-skip)",
    },
    "rocket_canard_single_ba_s": {
        "fin_deflection_coeffs.csv": "alpha-only Mach×alpha form",
    },
}


def _skip_reason(rocket_rel: str, csv_name: str) -> str | None:
    entry = _SKIP_PER_ROCKET_DIR.get(rocket_rel, {})
    return entry.get(csv_name)


# ---------------------------------------------------------------------------
# Column-resolution helpers (mirror the C++ loader rules byte-for-byte).
# ---------------------------------------------------------------------------

def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    """Lower-case + strip-whitespace match against the candidate list.

    Mirrors `jihad::fleet::find_column` in csv_table.cpp. Returns the
    actual DataFrame column name (preserving case) or None.
    """
    norm = {c.lower().strip(): c for c in df.columns}
    for cand in candidates:
        c = cand.lower().strip()
        if c in norm:
            return norm[c]
    return None


def _read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, comment="#")


def _ulp_close(a: np.ndarray, b: np.ndarray, max_ulp: int = 4) -> bool:
    """Bit-exact-or-N-ULP equality for float64 arrays.

    Both loader paths read the same CSV via strtod-equivalent parsers, so
    we expect ``np.array_equal`` to succeed in the common case. The ULP
    fallback uses ``np.allclose`` with rtol = max_ulp * eps as a robust
    proxy for true ULP distance — it absorbs any sub-eps drift between
    ``std::strtod`` (C++) and ``pd.read_csv`` (Python) without the
    sign-magnitude / overflow gymnastics required for an exact ULP count.

    Matches the JIHAD canonical parity rule (memory
    user_16854364334414222608, القاعدة الرابِعة §Macros).
    """
    if a.shape != b.shape:
        return False
    if not (np.isfinite(a).all() and np.isfinite(b).all()):
        return False
    # Fast path: most cells from CSV are bit-identical.
    if np.array_equal(a, b):
        return True
    # Slow path: ULP-equivalent allclose. rtol = max_ulp * eps catches
    # cells that drifted by ≤ max_ulp ULPs at any magnitude; atol covers
    # the near-zero band where rtol degenerates.
    eps = float(np.finfo(np.float64).eps)
    return bool(np.allclose(a, b, rtol=max_ulp * eps, atol=max_ulp * eps))


def _assert_axes_equal(name: str, py_axis: np.ndarray, cpp_axis: list[float]) -> None:
    cpp_arr = np.asarray(cpp_axis, dtype=np.float64)
    py_arr = np.asarray(py_axis, dtype=np.float64)
    assert cpp_arr.shape == py_arr.shape, (
        f"axis '{name}' length mismatch: C++={cpp_arr.shape} Py={py_arr.shape}"
    )
    assert np.array_equal(cpp_arr, py_arr), (
        f"axis '{name}' contents differ:\n"
        f"  C++: {cpp_arr.tolist()}\n"
        f"  Py:  {py_arr.tolist()}"
    )


def _assert_coeffs_ulp(name: str, py_flat: np.ndarray, cpp_flat: list[float],
                       max_ulp: int = 4) -> None:
    cpp_arr = np.asarray(cpp_flat, dtype=np.float64)
    py_arr = np.asarray(py_flat, dtype=np.float64)
    assert cpp_arr.shape == py_arr.shape, (
        f"coefficient '{name}' length mismatch: C++={cpp_arr.shape} Py={py_arr.shape}"
    )
    if not _ulp_close(cpp_arr, py_arr, max_ulp=max_ulp):
        # Surface the worst offender for debugging.
        diff = np.abs(cpp_arr - py_arr)
        idx = int(np.argmax(diff))
        pytest.fail(
            f"coefficient '{name}' diverges at flat-index {idx}: "
            f"C++={cpp_arr[idx]!r}, Py={py_arr[idx]!r}, |Δ|={diff[idx]!r}"
        )


# ---------------------------------------------------------------------------
# Per-CSV reference builders.
# Each function returns (axes_dict, coeffs_dict) by loading the CSV via
# pandas and applying the same column-resolution + grid-building rules
# as the C++ loader.
# ---------------------------------------------------------------------------

def _ref_aero_coeffs(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    alpha = _find_col(df, ["alpha_deg", "alpha"])
    cd = _find_col(df, ["Ca"]) or _find_col(df, ["Cd"])
    cn = _find_col(df, ["Cn"])
    cm = _find_col(df, ["Cm"])
    mach_axis = np.sort(df[mach].unique())
    alpha_axis = np.sort(df[alpha].unique())
    M, A = len(mach_axis), len(alpha_axis)
    cd_arr = np.zeros((M, A), dtype=np.float64)
    cn_arr = np.zeros((M, A), dtype=np.float64)
    cm_arr = np.zeros((M, A), dtype=np.float64)
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        j = int(np.searchsorted(alpha_axis, row[alpha]))
        cd_arr[i, j] = row[cd]
        cn_arr[i, j] = row[cn]
        cm_arr[i, j] = row[cm]
    return (
        {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis},
        {"cd": cd_arr.ravel(), "cn": cn_arr.ravel(), "cm": cm_arr.ravel()},
    )


def _ref_thrust_curve(path: Path):
    """Mirror of `jihad::fleet::load_thrust_curve` column resolution.

    Keyword sets are byte-identical to ``thrust_curve.cpp`` (lower-case,
    no internal whitespace strip). Positional fallback triggers when
    either time or thrust keyword fails — and in that case ALL THREE
    columns (time, thrust, mdot) revert to positional.
    """
    df = _read_csv(path)
    # Drop trailing pandas-artifact "Unnamed: N" columns to match the
    # C++ csv_table.cpp Pandas-cleanup code path.
    keep_cols = [c for c in df.columns if not str(c).lower().startswith("unnamed:")]
    df = df[keep_cols]

    time_keys   = ["time", "t", "time_s", "time(s)"]
    thrust_keys = ["thrust", "thrust_n", "thrust(n)", "f"]
    mdot_keys   = ["mass_flow", "mdot", "mass_flow_kg_s", "mdot(kg/s)"]
    time_col   = _find_col(df, time_keys)
    thrust_col = _find_col(df, thrust_keys)
    mdot_col   = _find_col(df, mdot_keys)

    # Positional fallback exactly like C++.
    if time_col is None or thrust_col is None:
        cols = list(df.columns)
        time_col   = cols[0]
        thrust_col = cols[1]
        if len(cols) >= 3 and mdot_col is None:
            mdot_col = cols[2]

    out = {
        "time_s":   df[time_col].to_numpy(dtype=np.float64),
        "thrust_n": df[thrust_col].to_numpy(dtype=np.float64),
    }
    if mdot_col is not None:
        out["mass_flow_kg_s"] = df[mdot_col].to_numpy(dtype=np.float64)
    else:
        out["mass_flow_kg_s"] = np.zeros(0, dtype=np.float64)
    return ({}, out)


def _ref_damping_coeffs(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    alpha = _find_col(df, ["alpha_deg", "alpha"])
    cmq = _find_col(df, ["Cmq"])
    cnq = _find_col(df, ["Cnq"])
    clp = _find_col(df, ["Clp"])
    clnr = _find_col(df, ["Clnr"])
    cyr = _find_col(df, ["Cyr"])
    mach_axis = np.sort(df[mach].unique())
    alpha_axis = np.sort(df[alpha].unique())
    M, A = len(mach_axis), len(alpha_axis)
    cmq_arr = np.zeros((M, A), dtype=np.float64)
    cnq_arr = np.zeros((M, A), dtype=np.float64)
    clp_arr = np.zeros((M, A), dtype=np.float64)
    clnr_arr = np.zeros((M, A), dtype=np.float64) if clnr else None
    cyr_arr = np.zeros((M, A), dtype=np.float64) if cyr else None
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        j = int(np.searchsorted(alpha_axis, row[alpha]))
        cmq_arr[i, j] = row[cmq]
        cnq_arr[i, j] = row[cnq]
        clp_arr[i, j] = row[clp]
        if clnr_arr is not None:
            clnr_arr[i, j] = row[clnr]
        if cyr_arr is not None:
            cyr_arr[i, j] = row[cyr]
    coeffs = {
        "cmq": cmq_arr.ravel(),
        "cnq": cnq_arr.ravel(),
        "clp": clp_arr.ravel(),
    }
    if clnr_arr is not None:
        coeffs["clnr"] = clnr_arr.ravel()
    if cyr_arr is not None:
        coeffs["cyr"] = cyr_arr.ravel()
    return (
        {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis},
        coeffs,
    )


def _ref_fin_deflection_coeffs(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    alpha = _find_col(df, ["alpha_deg", "alpha"])
    delta = _find_col(df, ["delta_deg", "def_deg", "def_pitch", "delta"])
    cn = _find_col(df, ["CN_delta", "Cn_delta", "CNd", "Cnd", "CND", "Cn_d"])
    cm = _find_col(df, ["CM_delta", "Cm_delta", "CMd", "Cmd", "CMD", "Cm_d"])
    is_3d = (alpha is not None) and (delta is not None)
    if not is_3d and delta is None:
        # alpha-only — unsupported, mirrors C++ rejection.
        raise AssertionError("alpha-only fin_def unsupported (parity skip via _SKIP)")
    if is_3d:
        mach_axis = np.sort(df[mach].unique())
        alpha_axis = np.sort(df[alpha].unique())
        delta_axis = np.sort(df[delta].unique())
        M, A, D = len(mach_axis), len(alpha_axis), len(delta_axis)
        cn_arr = np.zeros((M, A, D), dtype=np.float64)
        cm_arr = np.zeros((M, A, D), dtype=np.float64)
        for _, row in df.iterrows():
            i = int(np.searchsorted(mach_axis, row[mach]))
            j = int(np.searchsorted(alpha_axis, row[alpha]))
            k = int(np.searchsorted(delta_axis, row[delta]))
            cn_arr[i, j, k] = row[cn]
            cm_arr[i, j, k] = row[cm]
        # Degenerate-axis collapse — mirrors the C++ loader's
        # behaviour added in R3.13b Session 3C: when alpha_axis has a
        # single value, the (M, 1, D) array's ravel is byte-identical
        # to a (M, D) ravel, so we drop the alpha axis from the
        # reference dict so the parity comparator stops looking for
        # a 3D ``alpha_axis_deg`` on the C++ side.
        if A == 1:
            return (
                {"mach_axis": mach_axis, "delta_axis_deg": delta_axis,
                 "is_3d": False},
                {"cn_delta": cn_arr.ravel(), "cm_delta": cm_arr.ravel()},
            )
        return (
            {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis,
             "delta_axis_deg": delta_axis, "is_3d": True},
            {"cn_delta": cn_arr.ravel(), "cm_delta": cm_arr.ravel()},
        )
    # 2D Mach × delta
    mach_axis = np.sort(df[mach].unique())
    delta_axis = np.sort(df[delta].unique())
    M, D = len(mach_axis), len(delta_axis)
    cn_arr = np.zeros((M, D), dtype=np.float64)
    cm_arr = np.zeros((M, D), dtype=np.float64)
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        k = int(np.searchsorted(delta_axis, row[delta]))
        cn_arr[i, k] = row[cn]
        cm_arr[i, k] = row[cm]
    return (
        {"mach_axis": mach_axis, "delta_axis_deg": delta_axis, "is_3d": False},
        {"cn_delta": cn_arr.ravel(), "cm_delta": cm_arr.ravel()},
    )


def _ref_fin_deflection_drag(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    delta = _find_col(df, ["delta_deg", "def_deg", "delta"])
    cd = _find_col(df, ["Cd_delta", "Cd_d"])
    mach_axis = np.sort(df[mach].unique())
    delta_axis = np.sort(df[delta].unique())
    M, D = len(mach_axis), len(delta_axis)
    arr = np.zeros((M, D), dtype=np.float64)
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        k = int(np.searchsorted(delta_axis, row[delta]))
        arr[i, k] = row[cd]
    return (
        {"mach_axis": mach_axis, "delta_axis_deg": delta_axis},
        {"cd_delta": arr.ravel()},
    )


def _ref_ca_3d(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    alpha = _find_col(df, ["alpha_deg", "alpha"])
    re = _find_col(df, ["Reynolds", "Re"])
    ca = _find_col(df, ["Ca", "CA", "ca_motor_on", "ca_motor_off"])
    has_re = re is not None
    if has_re:
        mach_axis = np.sort(df[mach].unique())
        alpha_axis = np.sort(df[alpha].unique())
        re_axis = np.sort(df[re].unique())
        M, A, R = len(mach_axis), len(alpha_axis), len(re_axis)
        arr = np.zeros((M, A, R), dtype=np.float64)
        for _, row in df.iterrows():
            i = int(np.searchsorted(mach_axis, row[mach]))
            j = int(np.searchsorted(alpha_axis, row[alpha]))
            k = int(np.searchsorted(re_axis, row[re]))
            arr[i, j, k] = row[ca]
        return (
            {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis,
             "reynolds_axis": re_axis, "has_reynolds": True},
            {"ca": arr.ravel()},
        )
    mach_axis = np.sort(df[mach].unique())
    alpha_axis = np.sort(df[alpha].unique())
    M, A = len(mach_axis), len(alpha_axis)
    arr = np.zeros((M, A), dtype=np.float64)
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        j = int(np.searchsorted(alpha_axis, row[alpha]))
        arr[i, j] = row[ca]
    return (
        {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis,
         "has_reynolds": False},
        {"ca": arr.ravel()},
    )


def _ref_roll_aero(path: Path):
    df = _read_csv(path)
    mach = _find_col(df, ["Mach"])
    alpha = _find_col(df, ["alpha_deg", "alpha"])
    droll = _find_col(df, ["def_roll", "delta_roll", "def_roll_deg"])
    cll = _find_col(df, ["Cll_body"])
    mach_axis = np.sort(df[mach].unique())
    alpha_axis = np.sort(df[alpha].unique())
    droll_axis = np.sort(df[droll].unique())
    M, A, R = len(mach_axis), len(alpha_axis), len(droll_axis)
    arr = np.zeros((M, A, R), dtype=np.float64)
    for _, row in df.iterrows():
        i = int(np.searchsorted(mach_axis, row[mach]))
        j = int(np.searchsorted(alpha_axis, row[alpha]))
        k = int(np.searchsorted(droll_axis, row[droll]))
        arr[i, j, k] = row[cll]
    return (
        {"mach_axis": mach_axis, "alpha_axis_deg": alpha_axis,
         "def_roll_axis_deg": droll_axis},
        {"cll": arr.ravel()},
    )


# ---------------------------------------------------------------------------
# Iteration helpers — discover every (rocket_dir, csv_basename) pair.
# ---------------------------------------------------------------------------

# (csv_basename, cpp_loader, ref_builder, getters)
# `getters` is a list of (axis_or_coeff_name, struct_attribute_name).
_LOADERS = [
    (
        "aero_coeffs.csv",
        lambda p: jihad_py.fleet.load_aero_coeffs(str(p)),
        _ref_aero_coeffs,
        {"axes": ["mach_axis", "alpha_axis_deg"],
         "coeffs": ["cd", "cn", "cm"]},
    ),
    (
        "thrust_curve.csv",
        lambda p: jihad_py.fleet.load_thrust_curve(str(p)),
        _ref_thrust_curve,
        {"axes": [],
         "coeffs": ["time_s", "thrust_n", "mass_flow_kg_s"]},
    ),
    (
        "damping_coeffs.csv",
        lambda p: jihad_py.fleet.load_damping_coeffs(str(p)),
        _ref_damping_coeffs,
        {"axes": ["mach_axis", "alpha_axis_deg"],
         "coeffs": ["cmq", "cnq", "clp"]},
    ),
    (
        "fin_deflection_coeffs.csv",
        lambda p: jihad_py.fleet.load_fin_deflection_coeffs(str(p)),
        _ref_fin_deflection_coeffs,
        {"axes": ["mach_axis", "delta_axis_deg"],   # alpha appended dynamically
         "coeffs": ["cn_delta", "cm_delta"]},
    ),
    (
        "fin_deflection_drag.csv",
        lambda p: jihad_py.fleet.load_fin_deflection_drag(str(p)),
        _ref_fin_deflection_drag,
        {"axes": ["mach_axis", "delta_axis_deg"],
         "coeffs": ["cd_delta"]},
    ),
    (
        "ca_3d_coeffs_motor_on.csv",
        lambda p: jihad_py.fleet.load_ca_3d_coeffs(str(p)),
        _ref_ca_3d,
        {"axes": ["mach_axis", "alpha_axis_deg"],   # reynolds appended dynamically
         "coeffs": ["ca"]},
    ),
    (
        "ca_3d_coeffs_motor_off.csv",
        lambda p: jihad_py.fleet.load_ca_3d_coeffs(str(p)),
        _ref_ca_3d,
        {"axes": ["mach_axis", "alpha_axis_deg"],
         "coeffs": ["ca"]},
    ),
    (
        "roll_aero_coeffs.csv",
        lambda p: jihad_py.fleet.load_roll_aero_coeffs(str(p)),
        _ref_roll_aero,
        {"axes": ["mach_axis", "alpha_axis_deg", "def_roll_axis_deg"],
         "coeffs": ["cll"]},
    ),
]


def _all_rocket_dirs() -> list[Path]:
    """Every directory containing rocket_properties.json under ROCKETS_DIR."""
    out: list[Path] = []
    for p in ROCKETS_DIR.rglob("rocket_properties.json"):
        out.append(p.parent)
    return sorted(out)


def _parametrize_id(rocket_dir: Path, csv_name: str) -> str:
    rel = rocket_dir.relative_to(ROCKETS_DIR).as_posix()
    return f"{rel}::{csv_name}"


_PARAMS = []
for _rocket_dir in _all_rocket_dirs():
    for _csv_name, _, _, _ in _LOADERS:
        _csv_path = _rocket_dir / _csv_name
        if not _csv_path.exists():
            continue
        _PARAMS.append((_rocket_dir, _csv_name, _csv_path))


# ---------------------------------------------------------------------------
# The actual parity test — one assertion per (rocket, csv) pair.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("rocket_dir", "csv_name", "csv_path"),
    _PARAMS,
    ids=[_parametrize_id(rd, c) for rd, c, _ in _PARAMS],
)
def test_loader_parity(rocket_dir: Path, csv_name: str, csv_path: Path):
    """Bit-exact parity (ULP ≤ 4) for one (rocket × CSV) loaded via C++ + Python."""
    rocket_rel = rocket_dir.relative_to(ROCKETS_DIR).as_posix()
    skip = _skip_reason(rocket_rel, csv_name)
    if skip is not None:
        pytest.skip(f"{rocket_rel}/{csv_name}: {skip}")

    # Find loader entry.
    cpp_loader, ref_builder, getters = next(
        (cl, rb, g) for n, cl, rb, g in _LOADERS if n == csv_name
    )

    cpp = cpp_loader(csv_path)
    py_axes, py_coeffs = ref_builder(csv_path)

    # --- Axis equality ------------------------------------------------------
    for axis_name in getters["axes"]:
        if axis_name not in py_axes:
            continue
        cpp_axis = getattr(cpp, axis_name)
        _assert_axes_equal(f"{csv_name}/{axis_name}", py_axes[axis_name], cpp_axis)

    # Conditional axes (3D variants).
    if csv_name == "fin_deflection_coeffs.csv" and py_axes.get("is_3d", False):
        cpp_alpha = getattr(cpp, "alpha_axis_deg")
        _assert_axes_equal(f"{csv_name}/alpha_axis_deg",
                           py_axes["alpha_axis_deg"], cpp_alpha)
    if csv_name in ("ca_3d_coeffs_motor_on.csv", "ca_3d_coeffs_motor_off.csv"):
        if py_axes.get("has_reynolds", False):
            cpp_re = getattr(cpp, "reynolds_axis")
            _assert_axes_equal(f"{csv_name}/reynolds_axis",
                               py_axes["reynolds_axis"], cpp_re)

    # --- Coefficient equality ----------------------------------------------
    for coeff in getters["coeffs"]:
        # mass_flow_kg_s is optional in thrust_curve.
        if csv_name == "thrust_curve.csv" and coeff == "mass_flow_kg_s":
            cpp_arr = getattr(cpp, coeff)
            if len(cpp_arr) == 0 and len(py_coeffs[coeff]) == 0:
                continue
        cpp_arr = getattr(cpp, coeff)
        if coeff not in py_coeffs:
            continue
        _assert_coeffs_ulp(f"{csv_name}/{coeff}", py_coeffs[coeff], cpp_arr)

    # --- Damping optional Clnr/Cyr -----------------------------------------
    if csv_name == "damping_coeffs.csv":
        cpp_clnr = cpp.clnr_opt
        cpp_cyr = cpp.cyr_opt
        if "clnr" in py_coeffs:
            assert cpp_clnr is not None, "C++ damping has no Clnr but Python source does"
            _assert_coeffs_ulp(f"{csv_name}/clnr", py_coeffs["clnr"], cpp_clnr)
        else:
            assert cpp_clnr is None, "C++ damping has Clnr but Python source does not"
        if "cyr" in py_coeffs:
            assert cpp_cyr is not None, "C++ damping has no Cyr but Python source does"
            _assert_coeffs_ulp(f"{csv_name}/cyr", py_coeffs["cyr"], cpp_cyr)
        else:
            assert cpp_cyr is None, "C++ damping has Cyr but Python source does not"


# ---------------------------------------------------------------------------
# Catalog inventory test — protect against silent shrinkage.
# ---------------------------------------------------------------------------

def test_parity_catalog_size_sentinel():
    """Sentinel: at least 100 (rocket × CSV) pairs are exercised by the parity gate."""
    # Skips don't reduce the parametrization count, only the assertion count.
    assert len(_PARAMS) >= 100, (
        f"parity test catalog shrank to {len(_PARAMS)} pairs — expected ≥100. "
        f"This test surfaces accidental catalog deletions."
    )
