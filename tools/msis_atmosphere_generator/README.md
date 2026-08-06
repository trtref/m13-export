<!-- SPDX-License-Identifier: Apache-2.0 -->
# MSIS / NRLMSISE-00 Atmosphere Profile Generator (`design_only`)

**Session**: J-ENV-MSIS · Phase 0
**Category**: `design_only` (Rule #6) — nothing here ships in a flight binary.

This tool samples the empirical **NRLMSISE-00 / MSIS 2.1** atmosphere (via the
external [`pymsis`](https://pypi.org/project/pymsis/) package) on an altitude
grid and freezes the result as a committed
`atmosphere_table.csv` + `provenance.yaml` sidecar under
`web/public/data/atmosphere_profiles/<profile_id>/`.

## Why a generator, not an analytic port?

MSIS is an **empirical** model (a data grid — no closed form). The only artefact
worth producing is the sampled table, which the existing consumer
(`jihad::dynamics::AtmosphereModel`) already reads verbatim with pinned 4-axis
parity (C++ / Python / WASM / firmware). So we generate the grid offline once and
hand it to the existing consumer — **no MSIS math runs at run time**, so every run
is deterministic bit-for-bit (Rule #20) regardless of the installed `pymsis`
version.

## Install (design-only toolchain)

```bash
pip install -r tools/msis_atmosphere_generator/requirements.txt
```

`pyhwm2014` (real HWM14 winds) is optional and needs `gfortran`. Without it the
generator falls back to a `simple` jet-stream heuristic tagged `ESTIMATE`.

## Usage

```bash
# MSIS climatology profile (0 → 400 km):
python3 tools/msis_atmosphere_generator/generate.py \
    --out web/public/data/atmosphere_profiles/midlat_avg_solaravg \
    --lat 40 --lon 0 --date 2020-03-20T12:00 \
    --f107 140 --f107a 140 --ap 15 \
    --alt-max-km 400 --wind-model simple

# US-Std-1976 baseline (the historical default, extended to 86 km):
python3 tools/msis_atmosphere_generator/generate.py \
    --out web/public/data/atmosphere_profiles/isa_standard --isa-standard
```

After generating, refresh the manifest + verify seals:

```bash
python3 tools/regenerate_atmosphere_index.py --write
python3 tools/regenerate_atmosphere_index.py --check   # CI gate (SHA-256 + schema)
```

## Column schema

Identical to `AtmosphereTable` and `_schema/atmosphere_table_v1.json`:

```
altitude_m, pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s,
wind_north_m_s, wind_east_m_s, wind_down_m_s
```

Derived quantities:
- `pressure_Pa` = `n_total · k_B · T` (ideal gas; `n` from MSIS species densities)
- `speed_of_sound_m_s` = `sqrt(γ · R_univ · T / M)` (continuum `a`)

## Caveats (Rule #34)

- **Rarefied flow > ~100 km**: `speed_of_sound` is a table-continuity value, not a
  physical acoustic speed (Kn > 0.01). Tracked in
  `APPROXIMATION_REGISTRY.yaml::msis-rarefied-speed-of-sound`.
- **`simple` wind** is a heuristic (`ESTIMATE`), not an observation.
- **Density accuracy** ±10 % up to 100 km, worse above (Picone 2002).

## Determinism & provenance (Rule #20 / #67)

- `pymsis==0.12.0` is pinned; the CSV bytes are sealed with SHA-256 in
  `provenance.yaml`.
- Bumping `pymsis` is a conscious re-generation + review (the seal changes).
- The CI gate (`regenerate_atmosphere_index.py --check`) fails on any CSV whose
  bytes no longer match its sealed `sha256`.
