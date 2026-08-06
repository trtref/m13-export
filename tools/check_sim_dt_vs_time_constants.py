#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R7.CH1.D — Rule #34 + Zarchan Ch.1 «sim_dt vs τ_min» CI gate.

Closes GAP D of ``ZARCHAN_CH1_CLOSURE_PLAN.md``.

Why this gate matters: Zarchan, *Tactical and Strategic Missile Guidance*,
Ch.1 §"Numerical Integration of Differential Equations" (page 5):

  «… an initial step size is chosen to be SEVERAL TIMES SMALLER than the
   smallest time constant of the system. Integration of the differential
   equation then takes place with the chosen step size. The step size is
   then halved and integration is repeated. If the answers do not change
   substantially, the integration interval is multiplied by two. If the
   answers change substantially, the integration interval is again halved
   and the process is repeated.»

JIHAD's Rule #32 already pins ``sim-integration-dt`` to the *envelope*
``[1e-6, 0.1] s`` (``physical_envelope.hpp::kSimIntegrationDtMaxS``), but
that bound cannot see the loop's *fastest* time constant. A perfectly
"in-envelope" ``dt = 0.01 s`` is still wrong for a rocket whose actuator
has ``τ = 0.005 s`` — the dominant pole gets aliased and RK4 starts
producing fiction within the first second (see the J-R7.36.8 commit
message + Rule #32 §kSimIntegrationDtMaxS comment).

This gate scans every preset under ``web/public/data/rocket_models/`` and
verifies:

  effective_sim_dt_s  ≤  min(observed_τ_s) / k_factor

with ``k_factor = 5.0`` by default (Zarchan's «several times smaller»
interpreted conservatively — RK4 holds accuracy at k = 2 per the
``kIntegrationStepRk4Factor`` constant, but the conservative author-time
gate uses k = 5 to leave room for the slowest pole of an overdamped
second-order actuator. Use ``--k-factor`` to relax for a focused audit).

Scope
-----
* ``recommended_mission.sim_dt_s`` (when present in
  ``rocket_properties.yaml``); else the system default ``dt = 0.01 s``
  (mirrors ``py_glue/m13_py/server/schemas.py::RunRequest.dt`` default).
* Time-constant fields, recursively, in EVERY ``.yaml`` file inside the
  preset folder (``rocket_properties.yaml`` + ``hardware.yaml`` +
  ``stages/<id>/hardware.yaml`` + ``stages/<id>/rocket_properties.yaml``):

    * ``tau_servo`` / ``tau_servo_s`` (scalar)
    * ``tau_servo_per_fin`` (list — take min positive)
    * any leaf key ending in ``_tau_s`` or ``_tau`` (scalar or list)
    * any leaf key ending in ``_cutoff_hz`` → ``τ = 1/(2π × f_c)``
    * any leaf key ending in ``_bandwidth_hz`` → same conversion

Sample-rate fields (``imu_rate_hz``, ``rate_max``) are NOT cutoffs and
are excluded by construction.

Waivers
-------
Honest exceptions live in ``docs/system/SIM_DT_WAIVER.yaml``. Each entry
declares the violating preset id, the observed ``sim_dt_s`` and
``tau_min_s``, the justification, the session that added it, and an
explicit ``remove_by_session`` so the gate becomes self-cleaning (Rule #11).

Usage
-----
::

    python3 tools/check_sim_dt_vs_time_constants.py            # --check (default)
    python3 tools/check_sim_dt_vs_time_constants.py --report   # advisory, exit 0
    python3 tools/check_sim_dt_vs_time_constants.py --check \\
        --catalog-root web/public/data/rocket_models \\
        --waiver docs/system/SIM_DT_WAIVER.yaml \\
        --k-factor 5.0 --default-sim-dt 0.01

Companion of ``tools/check_approximation_contract.py`` (Rule #34 contract
#7, J-R7.CH1.B) — same Ch.1 anchor; this gate fires on the *runtime data*
side rather than the *registry* side.

@req SR-DSN-RULE34-SIM-DT-001 (Zarchan Ch.1 sim-dt vs τ_min gate)
"""
from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover — PyYAML is a project dependency
    print(
        "ERROR: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr
    )
    sys.exit(2)


# ──────────────────────────────────────────────────────────────────────
# Defaults (mirror the live system + the J-R7.CH1.D plan)
# ──────────────────────────────────────────────────────────────────────
DEFAULT_CATALOG_ROOT = Path("web/public/data/rocket_models")
DEFAULT_WAIVER_PATH = Path("docs/system/SIM_DT_WAIVER.yaml")
DEFAULT_K_FACTOR = 5.0   # Zarchan Ch.1 «several times smaller»
DEFAULT_SIM_DT_S = 0.01  # RunRequest.dt default in schemas.py
ZARCHAN_PAGE_5_QUOTE = (
    'Zarchan Ch.1 page 5: integration step must be «several times '
    'smaller than the smallest time constant».'
)


# Explicit-name τ fields (recognised regardless of suffix). Values are
# expected in seconds (scalar or list-of-scalars; lists yield min positive).
TAU_EXACT_NAMES = frozenset({
    "tau_servo",
    "tau_servo_s",
    "tau_servo_per_fin",
})

# Suffix-based τ recognition. Order matters: longer suffix first so
# ``_tau_s`` is matched before the broader ``_tau`` fallback.
TAU_SUFFIXES_SECONDS: tuple[str, ...] = ("_tau_s", "_tau")
# Frequency-based fields (Hz). The conversion to τ uses the first-order
# roll-off relation τ = 1 / (2 π f_c) — the canonical reading for an
# RC-style low-pass or a single-pole sensor anti-alias filter.
CUTOFF_SUFFIXES_HZ: tuple[str, ...] = ("_cutoff_hz", "_bandwidth_hz")


# ──────────────────────────────────────────────────────────────────────
# YAML walker — recursive (key_path, value) emitter
# ──────────────────────────────────────────────────────────────────────
def walk_yaml(
    value: Any, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], Any]]:
    """Yield ``(path_tuple, leaf_value)`` for every leaf in a YAML tree.

    The ``path_tuple`` is the chain of dict keys leading to the leaf. List
    indices are NOT included in the path — when a leaf is a list, the
    list itself is yielded (the τ-extraction layer handles list→min).
    """
    if isinstance(value, dict):
        for key, sub in value.items():
            yield from walk_yaml(sub, path + (str(key),))
    else:
        yield (path, value)


def _positive_floats(value: Any) -> list[float]:
    """Return the list of positive, finite ``float`` values contained in
    ``value`` (single scalar or list). Non-numeric / non-finite / non-
    positive entries are silently dropped — Rule #12 / Rule #36 honesty:
    a ``tau = 0`` or ``tau = NaN`` is physically meaningless, NOT a
    "fast actuator" the gate should pretend to honour.
    """
    out: list[float] = []
    if isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_positive_floats(v))
        return out
    try:
        f = float(value)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(f) or f <= 0.0:
        return []
    return [f]


def _key_matches_tau_seconds(key: str) -> bool:
    """Return True when ``key`` names a time constant in seconds."""
    if key in TAU_EXACT_NAMES:
        return True
    return any(key.endswith(s) for s in TAU_SUFFIXES_SECONDS)


def _key_matches_cutoff_hz(key: str) -> bool:
    """Return True when ``key`` names a cutoff / bandwidth in Hz."""
    return any(key.endswith(s) for s in CUTOFF_SUFFIXES_HZ)


def _extract_taus(yaml_tree: Any) -> dict[str, float]:
    """Walk ``yaml_tree`` and harvest every recognised time constant
    (in seconds), keyed by the dotted YAML path. Cutoff frequencies
    are converted via ``τ = 1 / (2 π f_c)``.
    """
    out: dict[str, float] = {}
    for path, value in walk_yaml(yaml_tree):
        if not path:
            continue
        key = path[-1]
        dotted = ".".join(path)
        if _key_matches_tau_seconds(key):
            for f in _positive_floats(value):
                # When ``value`` is a list we record each element under a
                # synthetic indexed key so the diagnostic can point at
                # the right entry.
                if isinstance(value, (list, tuple)) and len(value) > 1:
                    idx = _positive_floats(value).index(f)
                    out[f"{dotted}[{idx}]"] = f
                else:
                    out[dotted] = f
        elif _key_matches_cutoff_hz(key):
            for f_c in _positive_floats(value):
                tau = 1.0 / (2.0 * math.pi * f_c)
                if isinstance(value, (list, tuple)) and len(value) > 1:
                    idx = _positive_floats(value).index(f_c)
                    out[f"{dotted}[{idx}] (→τ via 1/2πfc)"] = tau
                else:
                    out[f"{dotted} (→τ via 1/2πfc)"] = tau
    return out


# ──────────────────────────────────────────────────────────────────────
# Per-preset scan
# ──────────────────────────────────────────────────────────────────────
def _safe_load_yaml(path: Path) -> Any:
    """Return the parsed YAML tree, or ``None`` on read/parse failure
    (with a stderr note — Rule #38 honest emptiness: a missing
    ``hardware.yaml`` is NOT silently treated as "no time constants").
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(
            f"WARN: could not read {path}: {exc}", file=sys.stderr
        )
        return None
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        print(
            f"WARN: YAML parse error in {path}: {exc}", file=sys.stderr
        )
        return None


def _preset_yaml_files(preset_dir: Path) -> list[Path]:
    """Return every ``.yaml`` file the preset owns: top-level pair
    (``rocket_properties.yaml`` + ``hardware.yaml``) plus the same pair
    under each ``stages/<id>/`` subfolder (multi-stage layouts). Order is
    deterministic to keep diagnostic output stable across runs.
    """
    files: list[Path] = []
    for name in ("rocket_properties.yaml", "hardware.yaml"):
        candidate = preset_dir / name
        if candidate.is_file():
            files.append(candidate)
    stages_dir = preset_dir / "stages"
    if stages_dir.is_dir():
        for stage_dir in sorted(stages_dir.iterdir()):
            if not stage_dir.is_dir():
                continue
            for name in ("rocket_properties.yaml", "hardware.yaml"):
                candidate = stage_dir / name
                if candidate.is_file():
                    files.append(candidate)
    return files


def scan_preset(
    preset_dir: Path, default_sim_dt: float = DEFAULT_SIM_DT_S
) -> tuple[float, dict[str, float]]:
    """Inspect one preset folder and return ``(effective_sim_dt_s, taus)``.

    * ``effective_sim_dt_s`` is ``recommended_mission.sim_dt_s`` when
      declared in ``rocket_properties.yaml``; otherwise ``default_sim_dt``
      (mirrors ``RunRequest.dt`` = 0.01 s).
    * ``taus`` is a flat ``{dotted_yaml_path: tau_seconds}`` map over
      every YAML file the preset owns — empty when no time constants
      are declared (a preset that authors no actuator dynamics passes
      the gate vacuously, Rule #38).
    """
    sim_dt = default_sim_dt
    taus: dict[str, float] = {}

    for yaml_path in _preset_yaml_files(preset_dir):
        tree = _safe_load_yaml(yaml_path)
        if tree is None:
            continue
        # Authoritative sim_dt_s lives ONLY at the top-level
        # ``recommended_mission`` of the preset's own ``rocket_properties
        # .yaml`` (per the J-R7.CH1.D brief). Stage-level overrides are
        # not yet a schema concept; ignored on purpose so a stage author
        # cannot silently relax the parent budget.
        if (
            yaml_path.name == "rocket_properties.yaml"
            and yaml_path.parent == preset_dir
            and isinstance(tree, dict)
        ):
            rec = tree.get("recommended_mission")
            if isinstance(rec, dict):
                declared = rec.get("sim_dt_s")
                taus_from_rec = _positive_floats(declared)
                if taus_from_rec:
                    sim_dt = taus_from_rec[0]
        # Time constants — collected from every file with file-scoped
        # path prefix so the diagnostic identifies the source.
        file_taus = _extract_taus(tree)
        rel = yaml_path.relative_to(preset_dir)
        for dotted, tau_s in file_taus.items():
            taus[f"{rel}::{dotted}"] = tau_s

    return sim_dt, taus


# ──────────────────────────────────────────────────────────────────────
# Waivers
# ──────────────────────────────────────────────────────────────────────
def load_waiver(path: Path) -> set[str]:
    """Return the set of ``preset_id`` strings whose violations should be
    skipped. Missing file ⇒ empty set (Rule #38 honest emptiness).
    """
    if not path.is_file():
        return set()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        print(f"WARN: could not load waiver {path}: {exc}", file=sys.stderr)
        return set()
    if not isinstance(raw, dict):
        return set()
    waivers = raw.get("waivers", [])
    if not isinstance(waivers, list):
        return set()
    out: set[str] = set()
    for entry in waivers:
        if isinstance(entry, dict):
            pid = entry.get("preset_id")
            if isinstance(pid, str) and pid:
                out.add(pid)
    return out


# ──────────────────────────────────────────────────────────────────────
# Per-preset violation check
# ──────────────────────────────────────────────────────────────────────
def check_preset(
    preset_dir: Path,
    *,
    k_factor: float = DEFAULT_K_FACTOR,
    default_sim_dt: float = DEFAULT_SIM_DT_S,
) -> list[str]:
    """Return a list of violation strings for this preset (empty when OK).

    The error message cites Zarchan Ch.1 page 5 verbatim per the
    J-R7.CH1.D brief, and tells the operator both fix paths (refine
    ``sim_dt`` or add a waiver).
    """
    sim_dt, taus = scan_preset(preset_dir, default_sim_dt=default_sim_dt)
    if not taus:
        return []
    # min(taus.values()) is well-defined: _extract_taus filters out
    # non-positive / non-finite values upstream.
    tau_min_name, tau_min = min(taus.items(), key=lambda kv: kv[1])
    limit = tau_min / k_factor
    if sim_dt <= limit:
        return []
    preset_id = preset_dir.name
    return [
        f"{preset_id}: sim_dt_s={sim_dt} exceeds tau_min/{k_factor}="
        f"{limit:.6g} s "
        f"(tau_min={tau_min:.6g} s from {tau_min_name}). "
        f"{ZARCHAN_PAGE_5_QUOTE} "
        f"Either refine sim_dt to ≤ {limit:.6g} s, or add a waiver in "
        f"docs/system/SIM_DT_WAIVER.yaml with `preset_id: {preset_id}` + "
        f"justification + remove_by_session."
    ]


# ──────────────────────────────────────────────────────────────────────
# Catalog scan
# ──────────────────────────────────────────────────────────────────────
def _preset_dirs(catalog_root: Path) -> list[Path]:
    """Return every preset folder under ``catalog_root`` — i.e. every
    direct subdirectory that owns a ``rocket_properties.yaml``. The
    sibling ``_schema/`` and ``index.json`` are skipped naturally
    because neither carries the canonical file. Deterministic order.
    """
    if not catalog_root.is_dir():
        return []
    out: list[Path] = []
    for entry in sorted(catalog_root.iterdir()):
        if not entry.is_dir():
            continue
        if (entry / "rocket_properties.yaml").is_file():
            out.append(entry)
    return out


def scan_catalog(
    catalog_root: Path,
    *,
    waiver_path: Path | None,
    k_factor: float = DEFAULT_K_FACTOR,
    default_sim_dt: float = DEFAULT_SIM_DT_S,
) -> tuple[list[str], int, int]:
    """Walk ``catalog_root`` and return ``(violations, n_scanned, n_waived)``.

    ``violations`` is the flat list of error strings (already excluding
    waived presets). ``n_scanned`` is the total preset count (pre-
    filtering). ``n_waived`` is the count of waived violations that
    would otherwise have surfaced.
    """
    waived_ids = (
        load_waiver(waiver_path) if waiver_path is not None else set()
    )
    presets = _preset_dirs(catalog_root)
    violations: list[str] = []
    n_waived = 0
    for preset_dir in presets:
        msgs = check_preset(
            preset_dir,
            k_factor=k_factor,
            default_sim_dt=default_sim_dt,
        )
        if not msgs:
            continue
        if preset_dir.name in waived_ids:
            n_waived += len(msgs)
            continue
        violations.extend(msgs)
    return violations, len(presets), n_waived


# ──────────────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────────────
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog-root",
        type=Path,
        default=DEFAULT_CATALOG_ROOT,
        help=(
            f"preset catalog root (default: {DEFAULT_CATALOG_ROOT})"
        ),
    )
    parser.add_argument(
        "--waiver",
        type=Path,
        default=DEFAULT_WAIVER_PATH,
        help=(
            f"waiver YAML path (default: {DEFAULT_WAIVER_PATH})"
        ),
    )
    parser.add_argument(
        "--k-factor",
        type=float,
        default=DEFAULT_K_FACTOR,
        help=(
            f"Zarchan «several times smaller» factor "
            f"(default: {DEFAULT_K_FACTOR})"
        ),
    )
    parser.add_argument(
        "--default-sim-dt",
        type=float,
        default=DEFAULT_SIM_DT_S,
        help=(
            f"sim_dt_s used when the preset does not declare its own "
            f"(default: {DEFAULT_SIM_DT_S})"
        ),
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--check", action="store_true",
        help="exit 1 on any violation (default mode)",
    )
    group.add_argument(
        "--report", action="store_true",
        help="print violations + exit 0 (advisory mode)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    catalog_root: Path = args.catalog_root
    waiver_path: Path = args.waiver

    if not catalog_root.is_dir():
        print(
            f"ERROR: catalog root not found: {catalog_root}",
            file=sys.stderr,
        )
        return 2

    violations, n_scanned, n_waived = scan_catalog(
        catalog_root,
        waiver_path=waiver_path,
        k_factor=args.k_factor,
        default_sim_dt=args.default_sim_dt,
    )

    advisory = bool(args.report)

    if not violations:
        # Honest "no findings" output — surfaces the empty-catalog case
        # explicitly so a vacuous PASS cannot masquerade as a real one
        # (Rule #38).
        if n_scanned == 0:
            print(
                "Rule #34 + Zarchan Ch.1 sim_dt vs τ_min gate ✅ "
                "(vacuous: catalog root contains no presets with "
                "rocket_properties.yaml)"
            )
        else:
            print(
                f"Rule #34 + Zarchan Ch.1 sim_dt vs τ_min gate ✅ — "
                f"{n_scanned} preset(s) scanned, {n_waived} waived, "
                f"0 active violation(s)."
            )
        return 0

    print(
        f"Rule #34 + Zarchan Ch.1 sim_dt vs τ_min: "
        f"{len(violations)} violation(s) across {n_scanned} preset(s) "
        f"({n_waived} additional violation(s) currently waived):"
    )
    for v in violations:
        print(f"  - {v}")
    print(
        "\nFix: either tighten the preset's recommended_mission.sim_dt_s "
        "(or the system default) below τ_min / k_factor, or add a "
        "documented waiver in docs/system/SIM_DT_WAIVER.yaml. See Rule "
        "#34 + ZARCHAN_CH1_CLOSURE_PLAN.md §J-R7.CH1.D."
    )
    return 0 if advisory else 1


if __name__ == "__main__":
    raise SystemExit(main())
