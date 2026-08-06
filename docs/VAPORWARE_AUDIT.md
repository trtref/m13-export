# VAPORWARE AUDIT — Historical Record

> **Status**: living document. Restored 2026-05-20 in session **J-R7.7.5.5**
> (F-WEB-2) after it was found missing during the frontend audit. The
> registry it codifies has been in force since **J-R3.0.1 (2026-05-03)**;
> the regression guards in `py_glue/tests/test_no_vaporware_in_ui.py`,
> `py_glue/tests/test_algorithms_meta.py`, and
> `py_glue/tests/test_mdb_algorithms.py` reference this file by name.

---

## 1. Purpose

This document is the **single historical ledger** of identifiers that
were surfaced in the JIHAD UI / API / catalog as if they were real GNC
backends, but had **no live C++ implementation** behind them. Per the
project Backend-First Discipline (User Rule #1 — see `AGENTS.md` §1),
such identifiers are a critical-class fault: a user can select them,
the request reaches the runner, and the system either crashes or
silently substitutes a different algorithm. Both outcomes are F1
integration-gap faults of the kind R7 was created to eliminate.

The contract enforced by the test suite is:

1. **Removed tokens never reappear** in any live source / config /
   Vue / YAML / JSON file (the file-scan rule).
2. **Removed tokens are recorded here** so the next agent learns
   *why* they were removed and does not re-introduce them under a
   different name.
3. **A token may be readmitted only when**:
   * a C++ class with the same conceptual scope lands in
     `core_cpp/src/`, **and**
   * unit / integration tests exercise it, **and**
   * an SR is registered in `docs/system/SRS.yaml`, **and**
   * the entry below is updated with the readmission session id.

Anything weaker than that bar is, by definition, vaporware.

---

## 2. Token Registry

### 2.1 `lyapunov` — **REMOVED**, **stays removed**

| Field | Value |
|---|---|
| Token | `lyapunov` |
| Status | Removed (no readmission) |
| First removal session | **J-R3.0.1** (2026-05-03) |
| Where it used to appear | Guidance backend dropdown in the Stage 3 GNC wizard; `/api/gnc/backends/guidance` value list; `algorithms.yaml` catalog entry; one stale MDB row |
| Why it was vaporware | Advertised "Lyapunov-stable guidance" as a UI option with no implementing C++ class. Selecting it either fell through to a default backend or raised an opaque downstream error — both Rule #1 violations |
| What would let it return | A real `core_cpp/src/gnc/guidance/lyapunov_*` implementation with control-Lyapunov-function design (e.g. backstepping or CLF-QP), full unit tests, an SR in `SRS.yaml`, and a registration entry in the engine capability map. None of this exists today |
| Current guard | `FORBIDDEN_TOKENS = {"lyapunov"}` in `py_glue/tests/test_no_vaporware_in_ui.py:45`; `FORBIDDEN_GUIDANCE_TOKENS = {"lyapunov", "kappa"}` in `py_glue/tests/test_algorithms_meta.py:47` (catalog-level negative assertion); HTTP-422 contract tests in `test_run_endpoint_closed_loop.py` + `test_engine_capabilities_match_cl_runner.py`; Playwright specs `closed_loop_run.spec.ts` + `registry_wireup.spec.ts` |
| Math-context exception | The continuous-time **Lyapunov equation** (`A X + X Aᵀ + Q = 0`) is a real mathematical concept with a live C++ backend at `core_cpp/src/math/lyap_eq.cpp` (Bartels-Stewart solver). Three files mention `lyapunov` in this strictly mathematical sense and are exempted via `ALLOWED_RELPATHS` in `test_no_vaporware_in_ui.py`: `core_cpp/src/math/lyap_eq.deps.yaml` (manifest of the solver), `docs/system/SRS.yaml` (`LyapunovError` class name + "Lyapunov-like averaging" in the μ-synthesis D-scaling SR text), and `py_glue/tests/test_design_tools_g6910.py` (PD/non-PD edge-case tests). The catalog-level guard in `test_algorithms_meta.py` still rejects the token if it ever reappears as a *guidance backend value*, which is the actual UI vaporware risk |

### 2.2 `kappa` — **REMOVED 2026-05-03**, **READMITTED 2026-05-10**

| Field | Value |
|---|---|
| Token | `kappa` |
| Status | Readmitted as a **real backend field**, no longer forbidden in the source-scan guard |
| Initial removal session | **J-R3.0.1** (2026-05-03) |
| Readmission session | **R3.5** — UKF15 landing (2026-05-10) |
| Why it was vaporware (first removal) | Surfaced as a "kappa guidance" backend value in the Stage 3 wizard with no implementing class. Same fault pattern as `lyapunov` |
| What changed at readmission | R3.5 delivered a real `jihad::nav::Ukf15Config::kappa` field — the secondary scaling parameter from the Wan / van der Merwe scaled-sigma-point UKF (α, β, κ triple). It is consumed by `core_cpp/src/nav/ukf15.cpp` and exercised by `py_glue/tests/test_ukf15.py`, with SRs `SR-NAV-UKF-001` and `SR-NAV-UKF-002` covering it |
| Configuration in production | α=0.1, β=2.0, κ=0.0 (the project standard). α=0.1 — not the textbook 1e-3 — because at n=15 the textbook value pushes (n+λ) into float64 round-off; see PROGRESS.md "USQUE error-state" decision record |
| Audit constraint that still holds | The token may legitimately appear **only** in nav-filter contexts (`Ukf15Config`, `Ukf15`, `usque`, related tests, related SRs). Any reappearance as a UI guidance option or generic algorithm name is **still vaporware** and must be removed. The negative assertion in `test_algorithms_meta.py::FORBIDDEN_GUIDANCE_TOKENS` still covers this surface |
| Why it is **not** in the source-scan FORBIDDEN_TOKENS | The whole-word `\bkappa\b` regex would now match the legitimate nav code and break every CI run. Removing it from the source-scan list was the correct R3.5 follow-up; the narrower catalog-level guard in `test_algorithms_meta.py` is sufficient for the original concern |

---

## 3. Guard Chain — What Watches What

The audit is enforced by four independent guards. They overlap on
purpose: each catches a different reintroduction path.

| Guard | File | Scope | What it catches |
|---|---|---|---|
| **Source-scan regression** | `py_glue/tests/test_no_vaporware_in_ui.py` | Every `.py`, `.ts`, `.vue`, `.yaml`, `.yml`, `.json` under repo root (minus `node_modules`, `dist`, `_deps`, `6DOF_v4_pure`, etc.) | A token from `FORBIDDEN_TOKENS` appearing anywhere as a whole word |
| **Catalog endpoint** | `py_glue/tests/test_algorithms_meta.py` | The actual response of `GET /api/gnc/backends/guidance` and `/algorithms/meta` | A removed token reaching the wizard via a runtime catalog entry (even if the source-scan was bypassed somehow) |
| **MDB migration** | `py_glue/tests/test_mdb_algorithms.py` | The MDB algorithm rows shipped with every rocket / mission | A removed token surviving in MDB after R3.15.6 |
| **HTTP-422 contract** | `py_glue/tests/test_run_endpoint_closed_loop.py`, `test_engine_capabilities_match_cl_runner.py`, `closed_loop_run.spec.ts`, `registry_wireup.spec.ts` | The `/api/runs` closed-loop runner factory | A request that smuggles a removed token reaches the engine; expected behaviour is HTTP 422, not silent substitution |

### 3.1 Allowlisted files

The four pytest guards each maintain a small allowlist of files that
mention the removed tokens **on purpose** — typically because the
mention is a *negative* assertion (`assert "lyapunov" not in ...`)
rather than a real configuration value. The canonical allowlist lives
in `test_no_vaporware_in_ui.py::ALLOWED_FILENAMES`. Adding a file to
that list requires evidence that every mention is a negative
assertion or a historical record like this document.

---

## 4. Adding a New Removed Token

If a future session needs to remove another vaporware identifier:

1. Add the token to `FORBIDDEN_TOKENS` in
   `py_glue/tests/test_no_vaporware_in_ui.py`.
2. Add a new subsection under §2 of this file with the same field
   structure (Status / removal session / where it appeared / why it
   was vaporware / readmission criteria / current guard).
3. Remove every occurrence from live source. If a removal cannot be
   done in the same commit (e.g. it requires a UI redesign), open a
   PENDING_PLAN session and link it from §2 as a known gap.
4. Run the four guards locally before the PR:
   ```bash
   pytest py_glue/tests/test_no_vaporware_in_ui.py \
          py_glue/tests/test_algorithms_meta.py \
          py_glue/tests/test_mdb_algorithms.py \
          py_glue/tests/test_run_endpoint_closed_loop.py -v
   ```

If a removed token later earns a real backend and you want to
readmit it (the `kappa` story), update its §2 row in place — keep
the removal history, append the readmission session, and remove the
token from `FORBIDDEN_TOKENS`. The narrower catalog-level guard in
`test_algorithms_meta.py` should normally stay in force.

---

## 5. Cross-References

* **Rule #1 — Backend-First Discipline**: the policy this document
  exists to enforce. See `AGENTS.md` §1.
* **Original cleanup**: PROGRESS.md → "J-R3.0.1 (2026-05-03)" entry
  and the post-audit recap dated 2026-05-10 (R3.0 closure).
* **Readmission of `kappa`**: PROGRESS.md → R3.5 UKF15 landing
  (Wan / van der Merwe scaling decision record).
* **Restoration of this file**: PROGRESS.md → J-R7.7.5.5 (2026-05-20).
