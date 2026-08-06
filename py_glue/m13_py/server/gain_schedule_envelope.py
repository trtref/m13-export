"""J-GNC-GAIN-SCHEDULING-MASTER Session 2 — aero-derived flight-condition grid.

Plan: ``GAIN_SCHEDULING_MASTER_PLAN.md`` §5.1 (AeroSnapshot) + §5.2
(ReachableOperatingEnvelope) + §8 (grid derivation) + §12 Session 2.

This module replaces two founding defects (documented in the plan §0.3):

  1. **Silent nearest-Mach reuse** — ``controls_design._nearest_mach_index``
     snaps an out-of-domain Mach to the closest tabulated row WITHOUT any
     signal, so a grid point at Mach 3.0 on a rocket whose aero table ends at
     Mach 1.0 silently reads the Mach-1.0 row (Qabthah1: 12 of 20 anchors).
     Here the aero coefficients are read by **monotone-linear interpolation
     within the tabulated domain**, and a query OUTSIDE the domain is
     **rejected by name** (``AeroDomainError`` names the table + the missing
     bound) — never snapped.

  2. **Hardcoded Mach grid literals** — the design grid was a fixed
     ``[0.5, 1.0, 1.5, 2.0, 3.0]`` (Vue + ``gnc_design_campaign.ARCHETYPE_GRIDS``)
     independent of what the rocket's aero data actually covers. Here the grid
     is **derived** from the aero snapshot's Mach coverage ∩ the operating
     envelope (Rule #37 input-derived — no invented Mach knots; the same
     pattern ``controls_design.linearize_vehicle_sweep`` already uses).

Disciplines:
* Rule #20 determinism — every output is a pure function of (preset, inputs).
  ``content_sha256`` is stable across process restarts (sorted, rounded).
* Rule #37 input-derived — the grid comes from the aero tables, not a literal.
* Rule #13 fail-loud — an out-of-domain query / requested knot raises by name.
* Rule #36 provenance — the snapshot records the CSV paths + SHA-256 + the
  Mach/alpha coverage each table supplies.
* Rule #23 reuse — the CSV loaders are the SAME ones ``presets`` +
  ``controls_design`` consume (no re-parsing).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

# ── numeric hygiene (Rule #20 — stable hashing) ─────────────────────────────
# Round to a fixed precision before hashing so a bit-noisy re-read of the same
# CSV cannot perturb the content hash (the CSVs are text, so this is belt-and-
# braces). 9 significant decimals is well below float64 round-trip precision.
_HASH_ROUND_DECIMALS = 9


class AeroDomainError(ValueError):
    """Raised when a Mach/alpha query or requested grid knot lies OUTSIDE the
    tabulated aero domain. The message names the table + the violated bound so
    the operator sees WHICH data is missing (Rule #13 fail-loud, never a silent
    nearest-snap)."""


# ── §5.1 AeroSnapshot ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class AeroFileRef:
    """One aero CSV the design depends on: its role, repo-relative path,
    content SHA-256, and the Mach coverage it supplies."""
    role: str          # "aero_coeffs" | "fin_deflection" | "damping"
    path: str          # repo-relative (or absolute if outside the repo)
    sha256: str
    mach_min: float
    mach_max: float


@dataclass(frozen=True)
class AeroSnapshot:
    """Immutable record of a preset's aero-table coverage (plan §5.1).

    The design's valid Mach domain is the INTERSECTION of the tables the
    airframe linearisation reads — ``_build_airframe_at_point`` samples BOTH
    ``aero_coeffs.csv`` (Cm_α, Cn_α) and ``fin_deflection_coeffs.csv`` (Cm_δ,
    Cn_δ) at every point, so a Mach is only designable where BOTH cover it.
    """
    preset_id: str
    files: Tuple[AeroFileRef, ...]
    # Design-valid Mach domain = intersection of the aero + fin coverage.
    mach_min: float
    mach_max: float
    # Angle-of-attack / fin-deflection linear-fit windows (for the LTI validity
    # note — the small-angle slope is only meaningful inside these ranges).
    alpha_min_deg: float
    alpha_max_deg: float
    fin_delta_min_deg: float
    fin_delta_max_deg: float
    interpolation_policy: str = "monotone_linear_v1"
    extrapolation_policy: str = "reject"

    @property
    def content_sha256(self) -> str:
        """Deterministic hash over the file hashes + the coverage ranges.

        A→B→A stability: the hash is a pure function of the sorted file refs +
        rounded ranges, so re-building the snapshot yields the same id (Rule
        #20). Any CSV edit rotates a file SHA-256 → rotates this id.
        """
        parts: List[str] = [self.preset_id, self.interpolation_policy,
                            self.extrapolation_policy]
        for f in sorted(self.files, key=lambda r: (r.role, r.path)):
            parts.append(
                f"{f.role}|{f.path}|{f.sha256}"
                f"|{round(f.mach_min, _HASH_ROUND_DECIMALS)}"
                f"|{round(f.mach_max, _HASH_ROUND_DECIMALS)}"
            )
        for v in (self.mach_min, self.mach_max, self.alpha_min_deg,
                  self.alpha_max_deg, self.fin_delta_min_deg,
                  self.fin_delta_max_deg):
            parts.append(str(round(v, _HASH_ROUND_DECIMALS)))
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


# ── §5.2 ReachableOperatingEnvelope (datum-aware) ───────────────────────────
@dataclass(frozen=True)
class OperatingEnvelope:
    """The (Mach, altitude) box the design grid must stay inside (plan §5.2).

    ``altitude_datum`` is declared explicitly — a grid built against MSL and a
    grid built against WGS84-HAE are NOT interchangeable (the plan flags a
    missing datum as a derivation failure). ``clipped_by`` records which
    constraint bound each axis (aero / vehicle / mission), so the operator can
    see WHY the grid stops where it does.
    """
    mach_min: float
    mach_max: float
    altitude_min_m: float
    altitude_max_m: float
    altitude_datum: str = "MSL"
    clipped_by: Tuple[str, ...] = ()


# ── §5.5 FlightConditionGrid (the derived, content-addressed grid) ──────────
@dataclass(frozen=True)
class FlightConditionGrid:
    """The design Mach × altitude grid derived from aero ∩ envelope (plan §8).

    Every Mach knot is a value the aero tables ACTUALLY cover (Rule #37); the
    grid is content-addressed so the design artifact can pin it (a grid change
    rotates ``content_sha256`` → invalidates downstream design evidence).
    """
    preset_id: str
    mach_axis: Tuple[float, ...]
    altitude_axis_m: Tuple[float, ...]
    aero_snapshot_sha256: str
    envelope: OperatingEnvelope
    clipped_by: Tuple[str, ...] = ()

    @property
    def content_sha256(self) -> str:
        parts: List[str] = [
            self.preset_id,
            self.aero_snapshot_sha256,
            self.envelope.altitude_datum,
            ",".join(str(round(m, _HASH_ROUND_DECIMALS)) for m in self.mach_axis),
            ",".join(str(round(a, _HASH_ROUND_DECIMALS))
                     for a in self.altitude_axis_m),
        ]
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


# ── file hashing ────────────────────────────────────────────────────────────
def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _repo_relative(path: Path) -> str:
    """Repo-relative path string when possible (stable across machines)."""
    try:
        return str(path.resolve().relative_to(Path.cwd()))
    except ValueError:
        return str(path.resolve())


# ── monotone-linear interpolation (replaces silent nearest) ─────────────────
def interp_coeff_row_at_mach(
    mach_axis: Sequence[float],
    flat_grid: Sequence[float],
    n_cols: int,
    mach: float,
    *,
    table_name: str = "aero",
) -> List[float]:
    """Monotone-linear interpolation of one Mach-major coefficient row.

    ``flat_grid`` is a row-major (Mach-major) flattening of shape
    ``[len(mach_axis)][n_cols]`` (the same layout ``_AeroGrid.cm`` /
    ``_FinDeflGrid.cmd`` use). Returns the ``n_cols``-wide coefficient row
    linearly interpolated between the two bracketing Mach rows.

    Rejects (``AeroDomainError``) a query OUTSIDE ``[mach_axis[0],
    mach_axis[-1]]`` — the founding fix: ``_nearest_mach_index`` would have
    snapped it to an edge row silently. An exact endpoint hit returns that row
    verbatim (no interpolation error). Rule #12: a non-finite ``mach`` is
    rejected before the bracket search.
    """
    n_mach = len(mach_axis)
    if n_mach == 0:
        raise AeroDomainError(f"{table_name}: empty Mach axis")
    if not (mach == mach):  # NaN guard (Rule #12)
        raise AeroDomainError(f"{table_name}: Mach query is NaN")
    lo, hi = mach_axis[0], mach_axis[-1]
    # Tiny tolerance so a float-noisy endpoint (e.g. 1.0000000002) is accepted.
    tol = 1e-9 * max(1.0, abs(hi))
    if mach < lo - tol or mach > hi + tol:
        raise AeroDomainError(
            f"{table_name}: Mach {mach:.4f} is outside the tabulated domain "
            f"[{lo:.4f}, {hi:.4f}] — the aero data does not cover this flight "
            f"condition (no silent nearest-Mach reuse; extend the CSV or clip "
            f"the design grid to the aero envelope)."
        )
    if n_mach == 1:
        return list(flat_grid[0:n_cols])
    # Clamp into the domain to absorb the endpoint tolerance, then bracket.
    m = min(max(mach, lo), hi)
    # Find the upper bracket index j such that mach_axis[j-1] <= m <= mach_axis[j].
    j = 1
    while j < n_mach and mach_axis[j] < m:
        j += 1
    j = min(j, n_mach - 1)
    i = j - 1
    m_i, m_j = mach_axis[i], mach_axis[j]
    row_i = flat_grid[i * n_cols:(i + 1) * n_cols]
    row_j = flat_grid[j * n_cols:(j + 1) * n_cols]
    span = m_j - m_i
    if span <= 0.0:
        return list(row_i)
    t = (m - m_i) / span
    return [ri + t * (rj - ri) for ri, rj in zip(row_i, row_j)]


# ── snapshot construction ───────────────────────────────────────────────────
def build_aero_snapshot(preset_id: str) -> AeroSnapshot:
    """Read the preset's aero CSVs and record their coverage + hashes.

    Reuses the canonical loaders (``presets._read_aero_block`` +
    ``presets._load_aero_coeffs_csv`` + ``presets._load_fin_deflection_coeffs_csv``)
    so the coverage this snapshot reports is exactly what the design linearises
    against (Rule #23). Raises ``AeroDomainError`` when the preset has no v2
    aero block or the required CSVs are missing.
    """
    # Lazy imports (Rule #23 reuse; avoids any import-time ordering surprise).
    from . import presets  # noqa: PLC0415
    from .controls_design import _catalog_yaml_path  # noqa: PLC0415

    yaml_path = _catalog_yaml_path(preset_id)
    block = presets._read_aero_block(yaml_path)
    if not block:
        raise AeroDomainError(
            f"'{preset_id}': no v2 aero block in {yaml_path} — cannot build an "
            "aero snapshot (the design grid must derive from tabulated data)."
        )
    base = yaml_path.parent

    aero_name = block.get("aero_coeffs_csv")
    fin_name = block.get("fin_deflection_csv")
    if not aero_name or not fin_name:
        raise AeroDomainError(
            f"'{preset_id}': aero block missing aero_coeffs_csv / "
            f"fin_deflection_csv (got {sorted(block)})."
        )

    aero_path = (base / aero_name).resolve()
    fin_path = (base / fin_name).resolve()
    aero = presets._load_aero_coeffs_csv(aero_path)
    fin = presets._load_fin_deflection_coeffs_csv(fin_path)

    files: List[AeroFileRef] = [
        AeroFileRef(
            role="aero_coeffs", path=_repo_relative(aero_path),
            sha256=_sha256_file(aero_path),
            mach_min=float(aero.mach_axis[0]), mach_max=float(aero.mach_axis[-1]),
        ),
        AeroFileRef(
            role="fin_deflection", path=_repo_relative(fin_path),
            sha256=_sha256_file(fin_path),
            mach_min=float(fin.mach_axis[0]), mach_max=float(fin.mach_axis[-1]),
        ),
    ]

    # Optional damping table (Cm_q) — recorded for provenance if present.
    damp_name = block.get("damping_coeffs_csv")
    if damp_name:
        damp_path = (base / damp_name).resolve()
        if damp_path.is_file():
            try:
                damp = presets._load_damping_coeffs_csv(damp_path)
                dmin, dmax = float(damp.mach_axis[0]), float(damp.mach_axis[-1])
            except Exception:  # allow-silent-except: damping is an optional small correction; a malformed table degrades to no-coverage provenance, the design already tolerates a missing Cm_q (controls_design._load_cm_q_at_mach returns 0.0)
                dmin = dmax = 0.0
            files.append(AeroFileRef(
                role="damping", path=_repo_relative(damp_path),
                sha256=_sha256_file(damp_path), mach_min=dmin, mach_max=dmax,
            ))

    # Design-valid Mach domain = intersection of the aero + fin coverage (the
    # airframe linearisation needs BOTH tables at every point).
    mach_min = max(float(aero.mach_axis[0]), float(fin.mach_axis[0]))
    mach_max = min(float(aero.mach_axis[-1]), float(fin.mach_axis[-1]))
    if mach_min > mach_max:
        raise AeroDomainError(
            f"'{preset_id}': aero_coeffs Mach range "
            f"[{aero.mach_axis[0]}, {aero.mach_axis[-1]}] and fin_deflection "
            f"Mach range [{fin.mach_axis[0]}, {fin.mach_axis[-1]}] do not "
            "overlap — no Mach is designable."
        )

    return AeroSnapshot(
        preset_id=preset_id,
        files=tuple(files),
        mach_min=mach_min,
        mach_max=mach_max,
        alpha_min_deg=float(aero.alpha_axis[0]),
        alpha_max_deg=float(aero.alpha_axis[-1]),
        fin_delta_min_deg=float(fin.delta_axis_deg[0]),
        fin_delta_max_deg=float(fin.delta_axis_deg[-1]),
    )


def _aero_mach_knots_in_domain(
    preset_id: str, mach_min: float, mach_max: float
) -> List[float]:
    """The aero_coeffs Mach knots that fall within [mach_min, mach_max].

    These are the ORIGINAL tabulated Mach stations (plan §8.2 "knots أصلية من
    جداول الأيرو داخل المجال") — the grid never invents a Mach value.
    """
    from . import presets  # noqa: PLC0415
    from .controls_design import _catalog_yaml_path  # noqa: PLC0415

    yaml_path = _catalog_yaml_path(preset_id)
    block = presets._read_aero_block(yaml_path)
    aero = presets._load_aero_coeffs_csv(
        (yaml_path.parent / block["aero_coeffs_csv"]).resolve())
    tol = 1e-9 * max(1.0, abs(mach_max))
    return [float(m) for m in aero.mach_axis
            if mach_min - tol <= float(m) <= mach_max + tol]


# ── §8 grid derivation ──────────────────────────────────────────────────────
def build_flight_condition_grid(
    preset_id: str,
    *,
    mach_cap: Optional[float] = None,
    altitude_axis_m: Optional[Sequence[float]] = None,
    altitude_cap_m: Optional[float] = None,
    altitude_datum: str = "MSL",
    requested_mach_knots: Optional[Sequence[float]] = None,
) -> FlightConditionGrid:
    """Derive the design grid from the aero domain ∩ operating envelope (§8).

    Mach axis:
      * ``requested_mach_knots`` given → validate each is INSIDE the aero
        domain (∩ ``mach_cap``); any knot outside is **rejected by name**
        (``AeroDomainError``) — this is the §8.4 gate that forbids Mach
        1.5/2.0/3.0 on a rocket whose aero ends at 1.0.
      * otherwise → the aero CSV's OWN Mach knots within the domain (Rule #37
        input-derived; no literal grid).

    Altitude axis:
      * ``altitude_axis_m`` given → used verbatim (clipped to ``altitude_cap_m``
        when supplied); the aero tables are altitude-independent, so altitude
        is bounded by the vehicle/mission envelope, not the aero data.
      * otherwise → a default coarse ladder ``[0, 5k, 10k]`` clipped to the cap.

    Determinism (Rule #20): pure function of the inputs; ``content_sha256`` is
    stable across restarts. Changing ``mach_cap`` or ``altitude_cap_m`` (the
    envelope) OR the aero CSV coverage rotates the grid + its hash.
    """
    snap = build_aero_snapshot(preset_id)

    clipped_by: List[str] = []
    domain_max = snap.mach_max
    if mach_cap is not None:
        if mach_cap < domain_max:
            clipped_by.append("envelope")
        domain_max = min(domain_max, float(mach_cap))
    domain_min = snap.mach_min
    if domain_min > domain_max:
        raise AeroDomainError(
            f"'{preset_id}': mach_cap {mach_cap} clips below the aero domain "
            f"floor {snap.mach_min:.4f} — nothing designable."
        )

    if requested_mach_knots is not None:
        mach_axis: List[float] = []
        outside: List[float] = []
        tol = 1e-9 * max(1.0, abs(domain_max))
        for k in requested_mach_knots:
            kf = float(k)
            if domain_min - tol <= kf <= domain_max + tol:
                mach_axis.append(kf)
            else:
                outside.append(kf)
        if outside:
            raise AeroDomainError(
                f"'{preset_id}': requested Mach knots {outside} lie outside the "
                f"design domain [{domain_min:.4f}, {domain_max:.4f}] "
                f"(aero coverage [{snap.mach_min:.4f}, {snap.mach_max:.4f}]"
                + (f" ∩ mach_cap {mach_cap}" if mach_cap is not None else "")
                + "). The aero data does not cover these conditions — extend "
                "the CSV or remove the out-of-domain knots (plan §8.4)."
            )
        # Deduplicate + sort (Rule #20 canonical order).
        mach_axis = sorted(set(mach_axis))
        if "aero" not in clipped_by and any(
            k > snap.mach_max + tol for k in map(float, requested_mach_knots)
        ):
            clipped_by.append("aero")
    else:
        mach_axis = _aero_mach_knots_in_domain(preset_id, domain_min, domain_max)
        if mach_cap is not None and mach_cap < snap.mach_max:
            # already recorded "envelope"; the aero knots above the cap were dropped
            pass
        if not clipped_by or clipped_by[-1] != "aero":
            clipped_by.append("aero")

    if not mach_axis:
        raise AeroDomainError(
            f"'{preset_id}': empty Mach grid after clipping to the aero domain "
            f"[{domain_min:.4f}, {domain_max:.4f}]."
        )

    # Altitude axis (aero-independent; bounded by the operating envelope).
    if altitude_axis_m is not None:
        alt_axis = [float(a) for a in altitude_axis_m]
    else:
        alt_axis = [0.0, 5000.0, 10000.0]
    if altitude_cap_m is not None:
        capped = [a for a in alt_axis if a <= float(altitude_cap_m) + 1e-6]
        if len(capped) < len(alt_axis):
            clipped_by.append("mission")
        alt_axis = capped
    if not alt_axis:
        raise AeroDomainError(
            f"'{preset_id}': empty altitude grid after clipping to "
            f"altitude_cap_m={altitude_cap_m}."
        )
    alt_axis = sorted(set(alt_axis))

    envelope = OperatingEnvelope(
        mach_min=domain_min,
        mach_max=domain_max,
        altitude_min_m=alt_axis[0],
        altitude_max_m=alt_axis[-1],
        altitude_datum=altitude_datum,
        clipped_by=tuple(dict.fromkeys(clipped_by)),  # ordered-unique
    )
    return FlightConditionGrid(
        preset_id=preset_id,
        mach_axis=tuple(mach_axis),
        altitude_axis_m=tuple(alt_axis),
        aero_snapshot_sha256=snap.content_sha256,
        envelope=envelope,
        clipped_by=tuple(dict.fromkeys(clipped_by)),
    )
