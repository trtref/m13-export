#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_gain_table_lipschitz.py — J-GS.2.5 Lipschitz-continuity gate.

For every rocket gain-table sidecar, bound the rate-of-change of the gain set
between adjacent grid points (per Mach step, per altitude step):

  L_mach[i, j] = ‖K[i+1, j] - K[i, j]‖_F / (mach[i+1] - mach[i])
  L_alt [i, j] = ‖K[i, j+1] - K[i, j]‖_F / (alt[j+1]  - alt[j])

A failure means two adjacent design points landed on very different gain
schedules — almost always a sign of one of:

  * DARE / H-infinity solver picked a different *family* of solutions either
    side of a transonic / aero discontinuity (real but needs smoothing or a
    finer grid)
  * The aero CSV had a discontinuity that the solver amplified
  * The Q/R weights were silently changed mid-build (the gain landscape
    changes abruptly under inconsistent costs)

The downstream runtime ``LqrScheduler2D``/``ThreeLoopScheduler``/
``HinfScheduler`` interpolate linearly between anchors, so a violation here
predicts a control-transient spike at the in-flight Mach / altitude where the
interpolation crosses the discontinuity. Catching it at design time keeps
the operator out of that surprise.

Defaults (override via CLI):
  * --mach-bound 50.0     — Frobenius units per Mach for LQR/H-infinity
  * --alt-bound 0.01      — Frobenius units per metre   for LQR/H-infinity
  * --three-loop-mach-bound 50.0  — scalar gain delta per Mach
  * --three-loop-alt-bound  0.01  — scalar gain delta per metre

Per-``controller_kind`` semantics:
  * "lqr"          — ‖K (3×6)‖_F                                  (uses --mach-bound / --alt-bound)
  * "three-loop"   — max(|Δk_a|, |Δk_q|, |Δk_d|, |Δk_roll|)        (uses --three-loop-* bounds)
  * "three-loop-q-normalised" — IDENTICAL formula to "three-loop"  (uses --three-loop-* bounds)
                     Rationale (J-GS.QNORM.E): the q-normalised JSON sidecar
                     PRESERVES the classical `k_a`/`k_q`/`k_d`/`k_roll` fields
                     alongside the new `k_*_star` ones (Phase B contract,
                     `controls_design.design_three_loop_schedule_q_normalised`).
                     At every anchor `k_* == k_*_star / q_design`, so the
                     classical `k_*` IS the runtime-effective K at that anchor
                     when `q_runtime ≈ q_design`. Measuring rate-of-change on
                     `k_*` therefore captures the physically meaningful
                     anchor-to-anchor effective-gain drift in IDENTICAL units
                     to classical three-loop, and the existing
                     `LIPSCHITZ_BOUNDS.yaml` per-archetype entries continue
                     to apply WITHOUT widening (Rule #15 root-cause: gate
                     measures effective K, not storage representation).
                     NB: the "~50× smoother" benefit of q-normalised
                     (docs/Q_NORMALISED_SCHEDULER_DESIGN.md §3) lives in the
                     RUNTIME interpolation surface BETWEEN anchors (k_*_star
                     bilinear ÷ smooth q-field), which this anchor-to-anchor
                     gate cannot observe. Honest reporting (Rule #38).
  * "h-infinity"   — max ‖A_K‖_F, ‖B_K‖_F, ‖C_K‖_F, ‖D_K‖_F        (uses --mach-bound / --alt-bound)
  * (other)        — skipped with a soft warning + reported in `--report`,
                     blocker in `--check` (J-GS.2.5 has only the three
                     controllers wired; a new family needs its own rate law)

Per-archetype Lipschitz bounds (J-GS.VERIFY.F4 — Rule #15 root-cause)
---------------------------------------------------------------------
The default ``50.0 per Mach`` / ``0.01 per metre`` bounds are calibrated for
tactical airframes (Mach 0.5..2, alt 0..10km). Cruise/SAM/SRBM/hypersonic
envelopes have intrinsically larger dynamic-pressure variation
(q = ½·ρ·V² varies 10×..120× across their operating envelope), so the
gain rate-of-change is naturally higher per Mach unit. Tightening the
default to fit those archetypes would either reject valid schedules
(false positives) or weaken the bound for tactical (false negatives).

Recommended invocation::

    python3 tools/check_gain_table_lipschitz.py --check

The gate auto-discovers ``docs/system/LIPSCHITZ_BOUNDS.yaml`` when no
explicit ``--bounds-yaml`` flag is passed — equivalent to
``--bounds-yaml docs/system/LIPSCHITZ_BOUNDS.yaml``. Pass
``--bounds-yaml <path>`` to override the canonical file. The auto-discovery
is a soft fallback (parse failures degrade to CLI defaults with a warning);
the explicit-flag pathway is fail-loud (Rule #13 — exit 2 on missing /
unparseable file).

Schema (see ``docs/system/LIPSCHITZ_BOUNDS.yaml`` for the live tuning)::

    default:
      mach_bound: <float>          # fallback when no archetype matches
      alt_bound:  <float>
    A1_tactical:
      mach_bound: <float>
      alt_bound:  <float>
      rationale:  <text>           # optional — documents the engineering
    A2_sam: { ... }                  #            judgment behind the bound
    A3_srbm: { ... }
    A4_cruise: { ... }
    A6_hgv: { ... }
    <rocket_id>:                    # optional per-rocket override (wins
      mach_bound: <float>           # over archetype + yaml-default + CLI)
      alt_bound:  <float>
      rationale:  <text>

Resolution order per rocket: per-rocket → per-archetype → yaml-default →
CLI default. When the YAML resolver hits, the resolved ``(mach_bound,
alt_bound)`` pair applies UNIFORMLY to whichever ``controller_kind`` the
sidecar uses (the kind-specific CLI knobs only fire on the CLI-default
path). Bounds are derived from measured rates per archetype + engineering
margin and documented in the YAML's ``rationale:`` fields (Rule #34).

Skip-when-absent (Rule #38): a clean tree → exit 0 + "0 rockets to check".
A single-anchor grid (no adjacent pairs) also vacuously passes.

Exit codes (Rule #13 fail-loud):
  * default / ``--check`` : 1 on any violation, 2 on CLI usage error
  * ``--report``         : 0 always; violations printed for triage

@req SR-DSN-GAIN-SCHEDULE-LIPSCHITZ-001 — adjacent-cell rate-of-change bound
"""
from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gain_table_loader import (  # noqa: E402
    DEFAULT_CATALOG_ROOT,
    REPO_ROOT,
    RocketGainTable,
    iter_rockets_with_gain_table,
    load_sidecar,
)

_PREFIX = "[check_gain_table_lipschitz.py]"

# Canonical location of the per-archetype / per-rocket bounds (Rule #18
# derive-cache-verify, Rule #15 root-cause). The gate auto-discovers this
# path when the operator omits ``--bounds-yaml``; the explicit-flag pathway
# is preserved for tests + overrides. Defined as a module attribute so
# tests can ``monkeypatch.setattr`` it at a tmp path.
DEFAULT_BOUNDS_YAML = REPO_ROOT / "docs" / "system" / "LIPSCHITZ_BOUNDS.yaml"

# Known controller_kind values that the gate knows how to bound. A new
# controller MUST extend this set (no silent widening — Rule #11 + #15).
KNOWN_KINDS: frozenset[str] = frozenset(
    {"lqr", "three-loop", "three-loop-q-normalised", "h-infinity"}
)

# Q-normalised three-loop reuses the classical three-loop dispatch path —
# both consume the same `k_a` / `k_q` / `k_d` / `k_roll` fields on each
# anchor (Phase B contract, J-GS.QNORM.B: the q-normalised JSON sidecar
# carries BOTH classical and q-invariant scalars). Single source of truth
# for which kinds share the three-loop family so the CLI default selector,
# `_sidecar_is_three_loop`, and any future YAML resolver all read the same
# set instead of repeating string literals (Rule #23).
THREE_LOOP_KINDS: frozenset[str] = frozenset(
    {"three-loop", "three-loop-q-normalised"}
)


# ---------------------------------------------------------------------------
# J-GS.VERIFY.F4 — per-archetype / per-rocket Lipschitz bounds resolver.
#
# The resolver mirrors the Rule #18 pattern (derive-cache-verify): the
# bounds themselves are an ENGINEERING DECISION (per-archetype + per-rocket
# tuning vs measured rates + 20% margin), captured in
# `docs/system/LIPSCHITZ_BOUNDS.yaml`. The YAML's `rationale:` field is
# the audit trail (Rule #34).
#
# The lookup order is: per-rocket → per-archetype → yaml `default` →
# CLI argument default. First match wins; the `source` string surfaces in
# the per-rocket log line so the operator can see WHICH bound fired.
#
# When `--bounds-yaml` is absent the gate keeps its original pure-stdlib
# behaviour (the YAML import is lazy + guarded so the CI sandbox / host
# bootstrap path that ships without PyYAML is unaffected).
# ---------------------------------------------------------------------------
# Order matters: most-specific archetype wins. A `tactical_ballistic_missile`
# resolves to A3_srbm (ballistic precedence over tactical), and a
# `hypersonic_glide_vehicle` resolves to A6_hgv (the glide token also matches
# the broader A6 family). Air-to-air / air-to-ground / single-stage tactical /
# ATGM are all funneled to A1_tactical via the final `tactical/atgm/air_to_`
# catch-all.
_ARCHETYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("A4_cruise", ("cruise", "anti_ship")),
    ("A2_sam", ("surface_to_air", "sam")),
    ("A6_hgv", ("hypersonic", "hgv", "glide", "waverider")),
    ("A3_srbm", ("ballistic", "srbm", "icbm")),
    ("A1_tactical", ("tactical", "atgm", "air_to_")),
)


def _load_bounds_yaml(path: Path) -> dict[str, dict[str, float]] | None:
    """Load per-rocket / per-archetype bounds from ``path``.

    Returns ``{key: {"mach_bound": float, "alt_bound": float}}`` or ``None``
    on read / parse / missing-PyYAML errors. The gate fail-loud message is
    emitted by ``main()`` — this helper is the pure data layer.
    """
    if not path.is_file():
        return None
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(doc, dict):
        return None
    table: dict[str, dict[str, float]] = {}
    for key, val in doc.items():
        if not isinstance(val, dict):
            continue
        entry: dict[str, float] = {}
        mb = val.get("mach_bound")
        if isinstance(mb, (int, float)) and not isinstance(mb, bool):
            entry["mach_bound"] = float(mb)
        ab = val.get("alt_bound")
        if isinstance(ab, (int, float)) and not isinstance(ab, bool):
            entry["alt_bound"] = float(ab)
        if entry:
            table[str(key)] = entry
    return table


def _read_archetype(rocket_id: str, catalog_root: Path) -> str | None:
    """Map ``rocket_properties.yaml::meta.family`` to a canonical archetype.

    Returns ``None`` when PyYAML is unavailable, the YAML is missing, or the
    family doesn't match any known archetype (in which case the caller falls
    through to the YAML's ``default`` entry or the CLI default).
    """
    yml = catalog_root / rocket_id / "rocket_properties.yaml"
    if not yml.is_file():
        return None
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        doc = yaml.safe_load(yml.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(doc, dict):
        return None
    meta = doc.get("meta", {})
    if not isinstance(meta, dict):
        return None
    family = meta.get("family", "")
    if not isinstance(family, str):
        return None
    norm = family.lower().replace("-", "_")
    for archetype, tokens in _ARCHETYPE_RULES:
        if any(tok in norm for tok in tokens):
            return archetype
    return None


def _resolve_bounds_for_rocket(
    rocket_id: str,
    *,
    catalog_root: Path,
    bounds_table: dict[str, dict[str, float]] | None,
    default_mach: float,
    default_alt: float,
) -> tuple[float, float, str]:
    """Resolve ``(mach_bound, alt_bound, source)`` for a single rocket.

    The ``source`` string surfaces in the per-rocket log line and the
    violation diagnostic so the operator can audit which knob fired.
    """
    if bounds_table:
        # 1. Per-rocket override wins outright.
        if rocket_id in bounds_table:
            entry = bounds_table[rocket_id]
            return (
                entry.get("mach_bound", default_mach),
                entry.get("alt_bound", default_alt),
                f"per-rocket={rocket_id}",
            )
        # 2. Per-archetype (meta.family → archetype id → table entry).
        archetype = _read_archetype(rocket_id, catalog_root)
        if archetype and archetype in bounds_table:
            entry = bounds_table[archetype]
            return (
                entry.get("mach_bound", default_mach),
                entry.get("alt_bound", default_alt),
                f"archetype={archetype}",
            )
        # 3. YAML-level default.
        if "default" in bounds_table:
            entry = bounds_table["default"]
            return (
                entry.get("mach_bound", default_mach),
                entry.get("alt_bound", default_alt),
                "yaml-default",
            )
    # 4. CLI-default (also the path taken when --bounds-yaml is absent).
    return (default_mach, default_alt, "cli-default")


# ---------------------------------------------------------------------------
# Norm helpers — pure stdlib (math + comprehensions) so the gate has zero
# third-party dependency (CI sandbox, host bootstrap, embedded mirror, etc).
# ---------------------------------------------------------------------------
def _frobenius_norm(matrix: object) -> float | None:
    """Return ‖matrix‖_F for a list-of-lists of floats. ``None`` on shape error."""
    if not isinstance(matrix, list) or not matrix:
        return None
    total = 0.0
    n_cols: int | None = None
    for row in matrix:
        if not isinstance(row, list):
            return None
        if n_cols is None:
            n_cols = len(row)
        elif len(row) != n_cols:
            return None  # ragged → caller surfaces shape error
        for v in row:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            total += float(v) * float(v)
    return math.sqrt(total)


def _frobenius_diff(a: object, b: object) -> float | None:
    """Return ‖a - b‖_F or ``None`` if shapes don't match / inputs invalid."""
    if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b):
        return None
    total = 0.0
    for ra, rb in zip(a, b):
        if (
            not isinstance(ra, list)
            or not isinstance(rb, list)
            or len(ra) != len(rb)
        ):
            return None
        for va, vb in zip(ra, rb):
            if (
                isinstance(va, bool)
                or isinstance(vb, bool)
                or not isinstance(va, (int, float))
                or not isinstance(vb, (int, float))
            ):
                return None
            d = float(va) - float(vb)
            total += d * d
    return math.sqrt(total)


def _three_loop_delta(a: dict, b: dict) -> float | None:
    """Max |Δgain| across {k_a, k_q, k_d, k_roll}. None on missing/invalid key."""
    keys = ("k_a", "k_q", "k_d", "k_roll")
    best = 0.0
    for k in keys:
        va = a.get(k)
        vb = b.get(k)
        if (
            isinstance(va, bool)
            or isinstance(vb, bool)
            or not isinstance(va, (int, float))
            or not isinstance(vb, (int, float))
        ):
            return None
        best = max(best, abs(float(va) - float(vb)))
    return best


def _h_infinity_delta(a: dict, b: dict) -> float | None:
    """Max Frobenius diff across {A_K, B_K, C_K, D_K}. None on missing/invalid."""
    matrices = ("A_K", "B_K", "C_K", "D_K")
    best = 0.0
    for k in matrices:
        diff = _frobenius_diff(a.get(k), b.get(k))
        if diff is None:
            return None
        best = max(best, diff)
    return best


def _anchor_delta(kind: str, a: dict, b: dict) -> float | None:
    if kind == "lqr":
        return _frobenius_diff(a.get("K"), b.get("K"))
    if kind in THREE_LOOP_KINDS:
        # Classical AND q-normalised both measure rate-of-change on the
        # classical `k_*` fields. For q-normalised, those fields are
        # preserved by Phase B alongside `k_*_star` and equal the
        # runtime-effective K at each anchor (= k_*_star / q_design at the
        # design point) — the physically meaningful metric for the
        # anchor-to-anchor Lipschitz contract (see module docstring).
        return _three_loop_delta(a, b)
    if kind == "h-infinity":
        return _h_infinity_delta(a, b)
    return None


# ---------------------------------------------------------------------------
# Anchor indexing — sidecar stores anchors row-major; the gate doesn't
# trust that order blindly. It builds a {(i_mach, i_alt): anchor} dict from
# the explicit indices when present, falls back to the row-major formula
# otherwise.
# ---------------------------------------------------------------------------
def _index_anchors(
    anchors: Sequence[object],
    mach_count: int,
    alt_count: int,
) -> dict[tuple[int, int], dict] | None:
    """Return ``{(i_mach, i_alt): anchor_dict}`` or ``None`` on shape error."""
    if mach_count <= 0 or alt_count <= 0:
        return None
    grid: dict[tuple[int, int], dict] = {}
    for pos, anchor in enumerate(anchors):
        if not isinstance(anchor, dict):
            return None
        i_mach = anchor.get("i_mach")
        i_alt = anchor.get("i_alt")
        if (
            not isinstance(i_mach, int)
            or isinstance(i_mach, bool)
            or not isinstance(i_alt, int)
            or isinstance(i_alt, bool)
        ):
            # Fall back to row-major position.
            i_mach, i_alt = divmod(pos, alt_count)
        if not (0 <= i_mach < mach_count and 0 <= i_alt < alt_count):
            return None
        grid[(i_mach, i_alt)] = anchor
    return grid


# ---------------------------------------------------------------------------
# Per-rocket gate
# ---------------------------------------------------------------------------
def check_rocket(
    rocket: RocketGainTable,
    *,
    mach_bound: float,
    alt_bound: float,
    three_loop_mach_bound: float,
    three_loop_alt_bound: float,
    resolved_bound: tuple[float, float, str] | None = None,
) -> list[str]:
    """Return Lipschitz violations for ``rocket`` (empty == OK).

    When ``resolved_bound`` is provided (the J-GS.VERIFY.F4 per-archetype
    pathway), its ``(mach, alt)`` pair is applied UNIFORMLY regardless of
    ``controller_kind`` — the kind-specific CLI knobs only fire on the
    CLI-default path (``resolved_bound is None``).
    """
    errors: list[str] = []
    sidecar = load_sidecar(rocket.sidecar_path)
    if sidecar is None:
        return [
            f"{rocket.rocket_id}: could not parse sidecar JSON at {rocket.sidecar_path}"
        ]

    kind = sidecar.get("controller_kind")
    if not isinstance(kind, str) or kind not in KNOWN_KINDS:
        return [
            f"{rocket.rocket_id}: controller_kind={kind!r} not in "
            f"{sorted(KNOWN_KINDS)}. A new family needs the Lipschitz gate "
            f"extended with its own rate-of-change formula (Rule #11 + #15)."
        ]

    mach_axis = sidecar.get("mach_axis")
    alt_axis = sidecar.get("altitude_axis_m")
    mach_count = sidecar.get("mach_count")
    alt_count = sidecar.get("altitude_count")
    anchors = sidecar.get("anchors")
    if (
        not isinstance(mach_axis, list)
        or not isinstance(alt_axis, list)
        or not isinstance(mach_count, int)
        or not isinstance(alt_count, int)
        or not isinstance(anchors, list)
        or isinstance(mach_count, bool)
        or isinstance(alt_count, bool)
    ):
        return [
            f"{rocket.rocket_id}: sidecar shape unusable for Lipschitz check "
            f"— run check_gain_table_parity.py to see structural details."
        ]
    if len(mach_axis) != mach_count or len(alt_axis) != alt_count:
        return [
            f"{rocket.rocket_id}: axis lengths inconsistent with counts "
            f"(parity gate will diagnose)."
        ]

    grid = _index_anchors(anchors, mach_count, alt_count)
    if grid is None or len(grid) != mach_count * alt_count:
        return [
            f"{rocket.rocket_id}: anchors cannot be indexed onto the "
            f"{mach_count}×{alt_count} grid — run check_gain_table_parity.py."
        ]

    # Pick thresholds. With a YAML-resolved bound, the per-archetype /
    # per-rocket pair applies uniformly across controller kinds (Rule #15
    # root-cause fix in J-GS.VERIFY.F4 — the gate's sophistication is the
    # right knob, not weakening per-kind defaults). Without it, the original
    # kind-specific CLI knob path applies (full backward-compat).
    if resolved_bound is not None:
        mach_thresh, alt_thresh, bound_source = resolved_bound
    elif kind == "three-loop":
        mach_thresh = three_loop_mach_bound
        alt_thresh = three_loop_alt_bound
        bound_source = "cli-default"
    else:
        mach_thresh = mach_bound
        alt_thresh = alt_bound
        bound_source = "cli-default"

    # Adjacent pairs along the Mach axis (same i_alt).
    for j in range(alt_count):
        for i in range(mach_count - 1):
            dm = float(mach_axis[i + 1]) - float(mach_axis[i])
            if dm <= 0.0 or not math.isfinite(dm):
                errors.append(
                    f"{rocket.rocket_id}: mach_axis must be strictly "
                    f"ascending — mach[{i+1}]={mach_axis[i+1]} <= "
                    f"mach[{i}]={mach_axis[i]}"
                )
                continue
            delta = _anchor_delta(kind, grid[(i, j)], grid[(i + 1, j)])
            if delta is None:
                errors.append(
                    f"{rocket.rocket_id}: anchor[{i},{j}] / [{i+1},{j}] "
                    f"missing or malformed {kind} payload"
                )
                continue
            rate = delta / dm
            if rate > mach_thresh:
                errors.append(
                    f"{rocket.rocket_id}: mach-direction Lipschitz violated "
                    f"at (i_mach={i}->{i+1}, i_alt={j}): rate={rate:.3f} > "
                    f"bound={mach_thresh:.3f} "
                    f"(Δgain={delta:.3f}, Δmach={dm:.3f}, kind={kind}, "
                    f"bound_src={bound_source})"
                )

    # Adjacent pairs along the altitude axis (same i_mach).
    for i in range(mach_count):
        for j in range(alt_count - 1):
            da = float(alt_axis[j + 1]) - float(alt_axis[j])
            if da <= 0.0 or not math.isfinite(da):
                errors.append(
                    f"{rocket.rocket_id}: altitude_axis_m must be strictly "
                    f"ascending — alt[{j+1}]={alt_axis[j+1]} <= "
                    f"alt[{j}]={alt_axis[j]}"
                )
                continue
            delta = _anchor_delta(kind, grid[(i, j)], grid[(i, j + 1)])
            if delta is None:
                errors.append(
                    f"{rocket.rocket_id}: anchor[{i},{j}] / [{i},{j+1}] "
                    f"missing or malformed {kind} payload"
                )
                continue
            rate = delta / da
            if rate > alt_thresh:
                errors.append(
                    f"{rocket.rocket_id}: altitude-direction Lipschitz "
                    f"violated at (i_mach={i}, i_alt={j}->{j+1}): "
                    f"rate={rate:.6f} > bound={alt_thresh:.6f} "
                    f"(Δgain={delta:.3f}, Δalt={da:.3f}, kind={kind}, "
                    f"bound_src={bound_source})"
                )

    return errors


def run(
    catalog_root: Path,
    *,
    mach_bound: float,
    alt_bound: float,
    three_loop_mach_bound: float,
    three_loop_alt_bound: float,
    bounds_table: dict[str, dict[str, float]] | None = None,
    verbose_resolution: bool = False,
) -> tuple[int, list[str]]:
    """Iterate every rocket with a gain_table.json and accumulate violations.

    When ``bounds_table`` is provided, the per-rocket / per-archetype /
    yaml-default lookup overrides the CLI defaults uniformly. When ``None``,
    the original kind-specific CLI knob behaviour is preserved (the
    --bounds-yaml-less invocation path is fully backward-compatible with
    every existing test).
    """
    violations: list[str] = []
    checked = 0
    for rocket in iter_rockets_with_gain_table(catalog_root):
        checked += 1
        if bounds_table is not None:
            resolved = _resolve_bounds_for_rocket(
                rocket.rocket_id,
                catalog_root=catalog_root,
                bounds_table=bounds_table,
                # When the YAML doesn't list a rocket / archetype / default
                # entry, fall through to the kind-aware CLI default for that
                # rocket (so a partial YAML degrades gracefully).
                default_mach=(
                    three_loop_mach_bound
                    if _sidecar_is_three_loop(rocket.sidecar_path)
                    else mach_bound
                ),
                default_alt=(
                    three_loop_alt_bound
                    if _sidecar_is_three_loop(rocket.sidecar_path)
                    else alt_bound
                ),
            )
            if verbose_resolution:
                print(
                    f"{_PREFIX}   - {rocket.rocket_id}: "
                    f"bounds resolved via {resolved[2]} → "
                    f"mach<= {resolved[0]:.3f}, alt<= {resolved[1]:.6f}"
                )
            violations.extend(check_rocket(
                rocket,
                mach_bound=mach_bound,
                alt_bound=alt_bound,
                three_loop_mach_bound=three_loop_mach_bound,
                three_loop_alt_bound=three_loop_alt_bound,
                resolved_bound=resolved,
            ))
        else:
            violations.extend(check_rocket(
                rocket,
                mach_bound=mach_bound,
                alt_bound=alt_bound,
                three_loop_mach_bound=three_loop_mach_bound,
                three_loop_alt_bound=three_loop_alt_bound,
            ))
    return checked, violations


def _sidecar_is_three_loop(sidecar_path: Path) -> bool:
    """Tiny peek used by ``run()`` when picking which CLI default applies as
    the fall-through for a rocket the YAML has no entry for. Returns False on
    parse error so the LQR/H-inf bounds become the safer default.

    Recognises BOTH ``three-loop`` and ``three-loop-q-normalised`` (Rule #23
    via ``THREE_LOOP_KINDS``): the q-normalised variant is a sibling of the
    classical three-loop, scheduled by the same ``--three-loop-mach-bound``
    / ``--three-loop-alt-bound`` CLI knobs since the gate measures the same
    classical ``k_*`` fields for both (Phase B preserves them in the
    q-normalised JSON sidecar).
    """
    doc = load_sidecar(sidecar_path)
    if doc is None:
        return False
    return doc.get("controller_kind") in THREE_LOOP_KINDS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_gain_table_lipschitz.py",
        description=(
            "Bound the rate-of-change of gain anchors between adjacent grid "
            "cells in Mach and altitude. Catches DARE / H-infinity solver "
            "jumps, aero discontinuities, and silent Q/R drift mid-build. "
            "J-GS.2.5."
        ),
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode (default): exit 1 on any violation.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print violations but always exit 0.",
    )
    parser.add_argument(
        "--catalog-root", type=Path, default=None,
        help="Override the rocket catalog root. Used by tests.",
    )
    parser.add_argument(
        "--mach-bound", type=float, default=50.0,
        help=(
            "Maximum allowed Frobenius-norm rate per unit Mach for LQR / "
            "H-infinity (default 50.0)."
        ),
    )
    parser.add_argument(
        "--alt-bound", type=float, default=0.01,
        help=(
            "Maximum allowed Frobenius-norm rate per metre of altitude for "
            "LQR / H-infinity (default 0.01)."
        ),
    )
    parser.add_argument(
        "--three-loop-mach-bound", type=float, default=50.0,
        help=(
            "Maximum allowed scalar-gain delta per unit Mach for the "
            "three-loop autopilot (default 50.0)."
        ),
    )
    parser.add_argument(
        "--three-loop-alt-bound", type=float, default=0.01,
        help=(
            "Maximum allowed scalar-gain delta per metre of altitude for "
            "the three-loop autopilot (default 0.01)."
        ),
    )
    parser.add_argument(
        "--bounds-yaml", type=Path, default=None,
        help=(
            "Optional YAML file with per-archetype / per-rocket Lipschitz "
            "bounds (J-GS.VERIFY.F4). Schema: "
            "{<archetype_id_or_rocket_id_or_'default'>: "
            "{mach_bound: <float>, alt_bound: <float>}}. Resolution order: "
            "per-rocket → per-archetype → yaml-default → CLI default. "
            "When omitted, the gate auto-discovers "
            "docs/system/LIPSCHITZ_BOUNDS.yaml if present (J-GS.5.2-"
            "CRUISE-FOLLOWUP H1). Pass an explicit path to override; "
            "explicit-flag failures are fail-loud (exit 2 on missing / "
            "unparseable)."
        ),
    )
    args = parser.parse_args(argv)

    catalog_root = (
        args.catalog_root.resolve()
        if args.catalog_root is not None
        else DEFAULT_CATALOG_ROOT
    )

    print(f"{_PREFIX} === gain_table Lipschitz gate (J-GS.2.5) ===")
    print(f"{_PREFIX} catalog root: {catalog_root}")

    bounds_table: dict[str, dict[str, float]] | None = None
    bounds_path: Path | None = None
    bounds_source_label: str | None = None  # "explicit" | "auto-discovered"
    if args.bounds_yaml is not None:
        # Fail-loud (Rule #13): if the operator asked for the YAML pathway
        # but the file is unreadable or PyYAML is missing, surface a clear
        # diagnostic instead of silently degrading to CLI-default bounds.
        bounds_path = args.bounds_yaml.resolve()
        if not bounds_path.is_file():
            print(
                f"{_PREFIX} \u274c --bounds-yaml path does not exist: "
                f"{bounds_path}",
                file=sys.stderr,
            )
            return 2
        bounds_table = _load_bounds_yaml(bounds_path)
        if bounds_table is None:
            print(
                f"{_PREFIX} \u274c --bounds-yaml could not be parsed "
                f"(check PyYAML is installed and the schema is "
                f"{{key: {{mach_bound: float, alt_bound: float}}}}): "
                f"{bounds_path}",
                file=sys.stderr,
            )
            return 2
        bounds_source_label = "explicit"
    elif DEFAULT_BOUNDS_YAML.is_file():
        # Auto-discover the canonical YAML (Rule #18 derive-cache-verify +
        # Rule #15 root-cause — the YAML IS the canonical truth, the gate
        # should consume it by default). Soft fallback: parse failures
        # degrade to the CLI-default pathway with a warning, so a missing
        # PyYAML on the host bootstrap path still passes the rest of the
        # gate. The explicit-flag pathway above stays fail-loud.
        try:
            bounds_table = _load_bounds_yaml(DEFAULT_BOUNDS_YAML)
        except Exception as exc:  # allow-silent-except: documented soft fallback — prints warning to stderr then degrades to CLI defaults (explicit-flag pathway stays fail-loud)
            print(
                f"{_PREFIX} \u26a0 auto-discovery failed "
                f"({type(exc).__name__}: {exc}); falling through to "
                f"CLI defaults",
                file=sys.stderr,
            )
            bounds_table = None
        if bounds_table is not None:
            bounds_path = DEFAULT_BOUNDS_YAML
            bounds_source_label = "auto-discovered"
        else:
            # _load_bounds_yaml returned None — either PyYAML missing or
            # parse error. Either way: warn + fall through to CLI defaults.
            print(
                f"{_PREFIX} \u26a0 auto-discovery skipped "
                f"({DEFAULT_BOUNDS_YAML.relative_to(REPO_ROOT)} present but "
                f"unparseable — check PyYAML is installed); falling through "
                f"to CLI defaults",
                file=sys.stderr,
            )

    if bounds_table is not None and bounds_path is not None:
        n_archetype = sum(
            1 for k in bounds_table if k.startswith("A") and "_" in k
        )
        n_per_rocket = sum(
            1
            for k in bounds_table
            if not k.startswith("A") and k != "default"
        )
        has_default = "default" in bounds_table
        # Show repo-relative when possible (cleaner audit log).
        try:
            display_path = bounds_path.relative_to(REPO_ROOT)
        except ValueError:
            display_path = bounds_path
        if bounds_source_label == "auto-discovered":
            print(
                f"{_PREFIX} \u24d8 auto-discovered bounds from "
                f"{display_path} (pass --bounds-yaml to override)"
            )
        print(
            f"{_PREFIX} bounds source: per-archetype YAML "
            f"({bounds_source_label}) — {display_path}"
        )
        print(
            f"{_PREFIX}   {n_archetype} archetype entries, "
            f"{n_per_rocket} per-rocket overrides, "
            f"default={'yes' if has_default else 'no'} "
            f"(CLI fall-through: LQR/H-inf {args.mach_bound}/{args.alt_bound}, "
            f"three-loop {args.three_loop_mach_bound}/{args.three_loop_alt_bound})"
        )
    else:
        print(
            f"{_PREFIX} bounds (LQR/H-inf): mach<= {args.mach_bound} per Mach, "
            f"alt<= {args.alt_bound} per metre"
        )
        print(
            f"{_PREFIX} bounds (three-loop): mach<= {args.three_loop_mach_bound} "
            f"per Mach, alt<= {args.three_loop_alt_bound} per metre"
        )

    checked, violations = run(
        catalog_root,
        mach_bound=args.mach_bound,
        alt_bound=args.alt_bound,
        three_loop_mach_bound=args.three_loop_mach_bound,
        three_loop_alt_bound=args.three_loop_alt_bound,
        bounds_table=bounds_table,
        verbose_resolution=(bounds_table is not None),
    )
    print(f"{_PREFIX} rockets with gain_table.json: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(
            f"{_PREFIX} \u2705 0 rockets to check (no gain_table.json sidecars "
            f"yet) — vacuous PASS (Rule #38 honest emptiness)"
        )
    else:
        print(
            f"{_PREFIX} \u2705 all {checked} rocket(s) pass adjacent-cell "
            f"Lipschitz bounds"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
