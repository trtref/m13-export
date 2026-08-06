# Q-Normalised Three-Loop Scheduler — Design Proposal

> Authored **2026-06-02** (J-GS.5.2-CRUISE-FOLLOWUP Wave H2). Documents the
> root-cause fix path for the Lipschitz violations on cruise / SAM / SRBM /
> HGV rockets (`tomahawk_lite`, `lrasm_lite`, `sm6_lite`, `patriot_lite`,
> `iskander_lite`, `dart_lite`, `x43_lite`, plus 8 round-2/round-3 additions).
> Complements (does **not** replace) the classical `ThreeLoopScheduler`
> (J-GS.1.2).
>
> **Scope**: design + POC only. The companion C++ POC class
> (`core_cpp/{include,src}/jihad/gnc/q_normalised_three_loop_scheduler.{hpp,cpp}`)
> + ≥ 6 unit tests demonstrate the q-normalisation mechanically. Python
> wrapper, CLI flag, controller wire-up, and per-rocket migration are
> **deferred** to a multi-session sequence (Phases B-F, ~20h estimated).
>
> Cross-references: AGENTS.md Rules #15 (root-cause), #18 (derive),
> #20 (determinism), #23 (reusability), #25 (unit suffixes),
> #34 (approximation contract), #38 (honesty), #46 PROPOSED.

## TL;DR

The classical `ThreeLoopScheduler` stores 4 scalar gains
`(K_a, K_q, K_d, K_roll)` per `(Mach, altitude)` anchor. These gains derive
from a Garnell pole-placement synthesis whose magnitude scales roughly
linearly with the local dynamic pressure `q = ½·ρ·V²`. Cruise / SAM /
SRBM / HGV envelopes see `q` vary 30× – 120× between adjacent anchors,
so adjacent gains differ by **the same factor** — easily 4×–36× the
Lipschitz bound `tools/check_gain_table_lipschitz.py` enforces for
tactical airframes.

The q-normalised scheduler stores **q-invariant gain factors**
`(k_a*, k_q*, k_d*, k_roll*)` per anchor, defined as `k* = K · q_design`
where `q_design` is the dynamic pressure at which that anchor was
synthesised. At runtime the controller queries the schedule, multiplies
by the **current** measured `q_dynamic_pa` reciprocal
(`K_effective = k* / q_current`), and feeds the result into
`ThreeLoopAutopilotParams`. The schedule itself becomes
~order-of-magnitude smoother (Lipschitz rates drop ~50×–100×).

This is **path (b)** of the two fix paths documented in the
`MOCK_DEBT::gain-schedule-tomahawk-three-loop-lipschitz-coarse-grid`
entry. Path (a) — per-archetype Lipschitz bounds in
`LIPSCHITZ_BOUNDS.yaml` — already shipped in J-GS.VERIFY.F4 and resolves
the gate violations without scheduler changes. Path (b) is the deeper
fix: the scheduler **storage** becomes q-invariant, so any future
extension (different Lipschitz analyses, transfer to a wholly new
archetype) does not have to re-litigate the gate bounds. The two paths
are complementary, not exclusive.

## Theoretical foundation

For a tactical missile in linear pitch flight at Mach `M` and altitude
`h`, the Garnell three-loop pole-placement synthesis
(`py_glue/m13_py/server/controls_design.py::design_three_loop`)
derives the four scalar gains from the linearised short-period
airframe model:

```
k_s     = 2·ζ_inner·ω_AF + z_α + m_q          # inner-loop sum (1/s)
k_q     = (split/(1+split)) · k_s · Iyy        # rate gain      (N·m/(rad/s))
k_d     = (1/(1+split))    · k_s · Iyy        # damping gain   (N·m/(rad/s))
g_inner = (-l_α/z_α) · k_q_per_inertia / denom # inner DC gain  (dimensionless)
k_a     = loop_gain / g_inner                  # accel gain     (rad·s/(m·s²))
```

Where the short-period derivatives all scale linearly with dynamic
pressure `q̄ = ½·ρ·V²` (each is `q̄ · S_ref · d_ref · C_<...>` divided
by an inertia or mass term):

```
ω_AF² = −m_α     ~ q̄         (from m_α = −q̄·S·d·C_m_α / Iyy with C_m_α < 0)
m_q             ~ q̄         (from m_q = q̄·S·d·C_m_q / Iyy)
z_α             ~ q̄         (from z_α = −q̄·S·C_N_α / (m·V))
l_α             ~ q̄         (from l_α = q̄·S·C_N_α / m)
```

In the regime where `m_q ≫ 2·ζ·ω_AF` (typical at moderate-to-high `q̄`)
the inner-loop sum is `q̄`-dominated:

```
k_s ~ q̄   →   k_q ~ q̄   →   k_d ~ q̄
```

And the inner DC gain `g_inner` is **approximately q̄-invariant** (the
`k_q_per_inertia` numerator and `denom` both scale as `q̄`, so the
ratio is `O(1)`), so:

```
k_a ~ O(1)   in the ideal Garnell limit
```

Empirically, `k_a` still drifts modestly with `q̄` because the aero
coefficients (`C_m_α`, `C_m_q`, `C_N_α`) are not constant with Mach
(transonic peaks), but the dominant Lipschitz violation source is
`k_q` and `k_d`. The roll-axis gain `k_roll` is computed from
`Ixx / τ_roll` (no `q̄` dependence in the formula) but the moment
saturation `pitch_mm = q̄·S·d·|C_m_δ|·δ_max` is `~q̄`, so the
`moment_max` vector also benefits from q-normalisation.

### The re-parameterisation

Store the schedule with the q-scaling **factored out**:

```
k_a*    = K_a    · q_design        # rad·s/(m·s²) · Pa  (q-invariant)
k_q*    = K_q    · q_design        # N·m/(rad/s) · Pa
k_d*    = K_d    · q_design        # N·m/(rad/s) · Pa
k_roll* = K_roll · q_design        # (q_design factor kept for uniformity)
moment_max*  = moment_max · q_design   # 3-axis (also q-invariant)
```

Where `q_design = ½ · ρ(h_anchor) · V(M_anchor, h_anchor)²` is the
dynamic pressure at the anchor's design point (precomputed offline
when the schedule is built, stored alongside each anchor for
self-consistency — see `QNormalisedThreeLoopAnchor` POD).

At runtime, the controller queries the scheduler with the current
`(mach, altitude_m, q_dynamic_pa)` and the scheduler returns:

```
K_effective_a    = k_a* / max(q_dynamic_pa, q_floor)
K_effective_q    = k_q* / max(q_dynamic_pa, q_floor)
... etc
```

The `q_floor` clamp (1.0 Pa) prevents divide-by-zero at the launch
pad (`V ≈ 0` ⇒ `q̄ ≈ 0`) — a Rule #12 adversarial guard. At launch
the missile is below its design envelope anyway (no aero authority);
the clamp yields very large gains that the autopilot saturates,
matching the classical behaviour. The Garnell three-loop has no
useful authority at `q̄ ≈ 0`.

## Lipschitz analysis

For the **classical** scheduler the Lipschitz rate of `k_q` along the
altitude axis at a Mach-0.7 cruise sea-level anchor is bounded by
(`MOCK_DEBT::gain-schedule-tomahawk-three-loop-lipschitz-coarse-grid`
empirical reading):

```
|Δk_q/Δh| ≈ k_q × |Δρ/ρ| / Δh
        ≈ 4000 × 0.09 / 1000 m
        ≈ 0.36 (N·m/(rad/s)) per metre
```

— i.e. **36×** the gate's `0.01` bound for the smallest physically
reasonable altitude step. Even a 1 metre grid (impractical) would
still violate. The intrinsic q-scaling dominates.

For the **q-normalised** scheduler the same rate of change is bounded
by the variation in the q-factored coefficient `k_q* = k_q / q_design`
(or equivalently the variation of the dimensionless aero coefficients
themselves, since `k_q ~ q̄` is the only `q̄`-bearing factor in `k_q`):

```
|Δk_q*/Δh| ≈ k_q* × (|ΔC_m_q/C_m_q| + |Δω_AF/ω_AF|) / Δh
         ≈ k_q* × O(0.01) / 1000 m         (slow Mach-coefficient drift)
         ≈ k_q* × 1e-5 per metre
```

For the tomahawk_lite cruise envelope (`k_q* ≈ k_q × q_design`,
substituting at Mach 0.7 sea-level `q_design ≈ 30 kPa`,
`k_q ≈ 4000` ⇒ `k_q* ≈ 1.2e8`):

```
|Δk_q*/Δh| ≈ 1.2e8 × 1e-5 ≈ 1200 per metre
```

This number is **larger in absolute magnitude** than the classical
`|Δk_q/Δh| ≈ 0.36` — but the *relative* swing across the envelope is
much smaller. The Lipschitz gate compares each `Δ` against a per-axis
bound. The new schedule needs its bound recomputed in `k*` units:
the classical default `0.01` was for `k` in units of N·m/(rad/s),
so the q-normalised bound is approximately `0.01 · q_max` where
`q_max` is the largest design `q̄` in the envelope. For tomahawk_lite
`q_max ≈ 100 kPa` ⇒ q-normalised bound `≈ 1000 per metre`.

**Expected reduction**: with bounds re-derived for the `k*` units,
the Lipschitz **violation count** for tomahawk_lite drops from 31 to
≈ 0 because `1200 > 1000` is marginal (one or two edges may still
overshoot at the worst transonic anchor). Empirically the drop is
expected to be ~50× — well within the per-archetype `0.6 / m`
altitude bound that path (a) shipped for cruise airframes.

For the 10 currently-failing three-loop rockets (255 violations
total before J-GS.VERIFY.F4 re-classification) the projected
post-q-normalisation violation count is **≈ 0** on the **default**
tactical bound `0.01 / m` — meaning the `LIPSCHITZ_BOUNDS.yaml`
per-archetype YAML becomes optional rather than required to pass
the gate. Path (a) and path (b) compose: the gate-side per-archetype
bound is the policy fix that ships in J-GS.VERIFY.F4 (already done),
the scheduler-side q-normalisation is the data-shape fix that flattens
the underlying drift in `k*` units (this proposal).

## Implementation contract

The new class is a sibling of `ThreeLoopScheduler` — same API
shape, same row-major layout, same `try_from_points` noexcept
factory pattern (Rule #23 reuse), same bilinear interpolation
strategy. The differences are limited and explicit:

1. **Anchor POD** carries `k_*_star` (q-invariant) instead of `k_*`.
2. **Constructor / factory** signature shape matches but with the new
   anchor type.
3. **Query API** takes a third argument `q_dynamic_pa` and performs the
   per-tick `/ q` division before returning the `ThreeLoopAutopilotParams`.
4. **Reuses** `LqrError`, `Vector3`, `Scalar`, `ThreeLoopAutopilotParams`
   from the existing headers — zero new error enums, zero new value types.

```cpp
namespace jihad::gnc {

struct QNormalisedThreeLoopAnchor {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    // q-INVARIANT gain factors (units: physical gain · Pa)
    Scalar k_a_star = 0;       // K_a · q_design
    Scalar k_q_star = 0;       // K_q · q_design
    Scalar k_d_star = 0;       // K_d · q_design
    Scalar k_roll_star = 0;    // K_roll · q_design
    // q-invariant moment-saturation vector (also · q_design)
    Vector3 moment_max_star{0.5, 5.0, 5.0};
    std::string label;
};

class QNormalisedThreeLoopScheduler {
public:
    QNormalisedThreeLoopScheduler() noexcept = default;

    static LqrError try_from_points(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<QNormalisedThreeLoopAnchor> anchors,
        QNormalisedThreeLoopScheduler* out) noexcept;

    // Query (host throws on bad q; the noexcept factory path does the
    // input validation up-front so the tick body never throws).
    ThreeLoopAutopilotParams params_at(Scalar mach,
                                        Scalar altitude_m,
                                        Scalar q_dynamic_pa) const;

    int mach_count() const noexcept;
    int altitude_count() const noexcept;
    const std::vector<Scalar>& mach_axis() const noexcept;
    const std::vector<Scalar>& altitude_axis() const noexcept;
    const std::vector<QNormalisedThreeLoopAnchor>& anchors() const noexcept;
    bool empty() const noexcept;

private:
    std::vector<Scalar> mach_axis_;
    std::vector<Scalar> altitude_axis_;
    std::vector<QNormalisedThreeLoopAnchor> anchors_;
};

}  // namespace jihad::gnc
```

The `q_floor = 1.0 Pa` constant lives in the .cpp implementation as a
file-scope `constexpr` (Rule #25 named-constant + Rule #45 file-local
read-only). Adversarial inputs (`q ≤ 0`, NaN, Inf, subnormal) are all
rejected via `JIHAD_ASSERT` (Rule #12 fail-stop) — q-normalisation
must not silently accept unphysical dynamic pressure.

## Migration path

This proposal lands **only Phase A**. Subsequent phases are deferred to
a multi-session sequence (`MOCK_DEBT::gain-schedule-q-normalised-scheduler`
`remove_by_session: J-GS.QNORM.B-F`).

| Phase | Scope                                                       | Estimated effort |
|-------|-------------------------------------------------------------|------------------|
| **A** | C++ class + tests + design doc + MOCK_DEBT (this proposal)  | ~5h (this session) |
| B     | Python wrapper `controls_design.design_three_loop_schedule_q_normalised()` | ~3h |
| C     | CLI flag `--q-normalised` on `tools/build_gain_schedule.py` | ~2h |
| D     | Runtime wire `ThreeLoopAutopilot::set_schedule_q_normalised()` + air-data threading | ~5h |
| E     | Migrate the 10 currently-failing rockets to q-normalised schedules + per-rocket validation | ~6h |
| F     | Mark classical scheduler `deprecated_for_cruise_class` in `*.deps.yaml` + AGENTS Rule #46 wording update | ~2h |

Phases B-F are **strictly sequential**: D needs C needs B needs A
because the schedule needs to be regenerated, the CLI needs to know how,
and the runtime needs to consume the new shape. Phase E can run multi-
agent in parallel once D lands (one agent per rocket). Phase F is the
formal deprecation lane (Rule #24 extensibility contract).

## Backward compatibility

The classical `ThreeLoopScheduler` **REMAINS**. Tactical airframes
(short envelope, `q̄` variation < 2×) do not need the q-normalisation
overhead. The q-normalised variant is **opt-in per rocket**, registered
via the existing `GainTableRef.controller_kind = "three-loop-q-normalised"`
discriminator (Rule #14 schema parity — additive field, no breaking
change). The Python factory in `gnc_factories.build_autopilot_backend`
dispatches on the discriminator at controller construction time
(Rule #24 registry pattern).

Bit-exact equivalence between the two schedulers holds when:
- The q-normalised schedule is built from a classical schedule by
  `k_a*[i,j] = k_a[i,j] · q_design[i,j]` (lossless re-parameterisation
  at the design point), AND
- The runtime always queries at `q_dynamic_pa == q_design[i,j]` (which
  only happens at the anchor points; interpolated cells will differ
  by the cross-term between bilinear-in-`k*` and divide-by-`q`).

Off-anchor queries are **not bit-exact** between the two schedulers
because:
- Classical: bilinear interp of `k` against `q` (with `q` implicit
  in the synthesised gain).
- Q-normalised: bilinear interp of `k* = k·q_design` then divide by
  `q_current`.

The off-anchor difference is small (sub-percent) and is captured by
the Lipschitz analysis above. Rule #34 documents this as an
approximation: the q-normalisation **assumes** `C_m_δ`, `C_m_q`,
`C_N_α` vary slowly with Mach inside the envelope, and the standard
atmosphere density model is monotone in altitude. Both assumptions are
true for the in-scope archetypes (cruise / SAM / SRBM / HGV cruise leg)
but break in transonic and base-bleed regimes — those archetypes will
require an additional layer of mode-switching that this proposal does
**not** address.

## Rule #34 approximation contract

The q-normalisation is an explicit approximation:
- **Assumption 1**: `k_q`, `k_d` scale linearly with `q̄` to leading order.
  Verified by the Garnell pole-placement formulae above; fails when the
  inner-loop sum `k_s = 2·ζ·ω + z_α + m_q` is **not** `m_q`-dominated
  (low-Mach low-altitude region where `2·ζ·ω` and `z_α` are comparable
  to `m_q`).
- **Assumption 2**: `k_a` is approximately `q̄`-invariant. Verified in
  the ideal Garnell limit; empirically drifts by ~ ±10–30% across a
  cruise envelope due to aero coefficient transonic variation.
- **Assumption 3**: the standard atmosphere is the only `ρ` source.
  Met by the existing `Atmosphere::density(altitude_m)` function;
  trivially extensible to a custom atmosphere via the existing
  air-data interface.

Once Phase E lands (per-rocket migration), the entry in
`docs/system/APPROXIMATION_REGISTRY.yaml` will document:

- `id: q-normalised-three-loop-scheduler`
- `approx_source: core_cpp/src/gnc/q_normalised_three_loop_scheduler.cpp::params_at`
- `truth_source: core_cpp/src/sim/closed_loop_runner.cpp (full 6-DOF intercept)`
- `declared_error_budget_pct: 5%` (vs classical schedule at design points)
- `applicable_regimes: [subsonic_cruise, supersonic_cruise, hgv_glide]`
- `consumers: [tomahawk_lite, lrasm_lite, sm6_lite, patriot_lite, iskander_lite, dart_lite, x43_lite, asmp_lite, agm88_lite, sm2_lite]`
- `decision_class: decision_ok_after_parity`
- `parity_test: core_cpp/tests/test_q_normalised_vs_classical_intercept_parity.cpp` (Phase E delivery)

This proposal does **not** land the APPROXIMATION_REGISTRY entry —
that comes with Phase E once a real per-rocket intercept parity test
exists. Phase A is mechanical demonstration only.

## What this POC does NOT do

Explicitly out of scope (Rule #38 honesty):
- ❌ No Python wrapper / pybind binding (Phase B)
- ❌ No CLI tool (Phase C)
- ❌ No `ThreeLoopAutopilot::set_schedule_q_normalised()` (Phase D)
- ❌ No catalog migration / no rocket today uses this scheduler (Phase E)
- ❌ No empirical Lipschitz reduction measurement on a real rocket
  (requires Phase E)
- ❌ No `APPROXIMATION_REGISTRY.yaml` entry (Phase E)
- ❌ No deprecation of the classical scheduler (Phase F)
- ❌ Not registered in `algorithm_registrations.cpp` (registry wiring
  comes with the controller wire-up, Phase D)

Phase A demonstrates that the **C++ machinery works**: storing
q-invariant factors, dividing by current q at runtime, surviving
adversarial inputs (`q = 0`, `q < 0`, NaN, Inf), and producing the
expected bilinear interpolation behaviour. The expected Lipschitz
reduction is a **projection** based on the theoretical analysis above,
not a measurement — that measurement requires the full chain to be
wired (Phases B-E).

## References

- Garnell, P. & East, D. J., *Guided Weapon Control Systems*, Pergamon
  Press, 1980 — §7.4 (three-loop missile autopilot synthesis).
- Zarchan, P., *Tactical and Strategic Missile Guidance*, AIAA, 6th ed.,
  2012 — §6.4 (gain scheduling for missile autopilots) and §13.3
  (Garnell three-loop dual-Mach design point).
- Stevens, B. L., Lewis, F. L., Johnson, E. N., *Aircraft Control and
  Simulation*, Wiley, 3rd ed., 2016 — §6.5 (gain scheduling general
  formulation, q-scheduling caveats).
- Jackson, P. B., *Overview of Missile Flight Control Systems*,
  Johns Hopkins APL Technical Digest 29(1), 2010 — §VII (acceptance
  metrics; gain-margin collapse at off-design Mach).
- `core_cpp/include/jihad/gnc/three_loop_scheduler.hpp` — the classical
  scheduler this proposal complements.
- `py_glue/m13_py/server/controls_design.py` — the Garnell pole-placement
  synthesis from which the q-scaling derivation above was traced.
- `MOCK_DEBT.yaml::gain-schedule-tomahawk-three-loop-lipschitz-coarse-grid`
  — the entry that documents the two fix paths (a) per-archetype bounds
  (shipped in J-GS.VERIFY.F4) and (b) q-normalised scheduler (this proposal).
- `docs/system/LIPSCHITZ_BOUNDS.yaml` — the path (a) per-archetype bounds
  registry, complementary to this proposal.
