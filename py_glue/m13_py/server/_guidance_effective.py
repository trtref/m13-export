"""Build the effective-guidance-program summary (J-GNC-FP plan §5.5).

A pure post-run reducer that turns the per-tick closed-loop trace
(``gnc_trace``) plus the authored request program into the compact
``GuidanceProgramEffective`` summary the run result shows beside the real
flight phase (plan §4.4 / §6.5).

Kept out of ``app.py`` so it is unit-testable without standing up FastAPI
or the C++ runner (Rule #22). Pure + deterministic (Rule #20): same trace +
program ⇒ same summary; no I/O, no global state.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .guidance_reference_contracts import contract_for, effective_output_contract

from .schemas import (
    GncTraceSampleOut,
    GuidancePhaseSpec,
    GuidanceProgramEffective,
    GuidanceProgramEffectiveSegment,
)


def _first_activation_per_index(
    trace: Sequence[GncTraceSampleOut],
) -> Dict[
    int,
    Tuple[float, int, Optional[List[str]], Optional[str], Optional[List[str]]],
]:
    """First ``(t, flight_phase)`` at which each program segment index became
    the active step.

    Only samples whose guidance carries an authored program
    (``guidance.has_program``) contribute — single-law / open-loop ticks are
    ignored. The sequencer's ``program_active_index`` is monotonic
    non-decreasing, so the first time an index appears is its activation
    instant. Returns ``{index: (t, flight_phase)}``.
    """
    activations: Dict[
        int,
        Tuple[float, int, Optional[List[str]], Optional[str], Optional[List[str]]],
    ] = {}
    for s in trace:
        g = getattr(s, "guidance", None)
        if g is None or not getattr(g, "has_program", False):
            continue
        idx = int(g.program_active_index)
        if idx not in activations:
            activations[idx] = (
                float(s.t),
                int(s.flight_phase),
                g.program_effective_output_domains,
                g.program_effective_output_composition,
                g.program_reference_output_domains,
            )
    return activations


def build_guidance_program_effective(
    *,
    request_program: Optional[Sequence[GuidancePhaseSpec]],
    trace: Optional[Sequence[GncTraceSampleOut]],
    guidance_backend: Optional[str],
    request: Optional[Any] = None,
) -> Optional[GuidanceProgramEffective]:
    """Summarise the guidance program that actually drove the run.

    - ``request_program`` non-empty ⇒ ``source='authored'``: one summary
      segment per authored segment, each annotated with the activation window
      observed in ``trace`` (when it activated + at which flight phase, and
      when it exited — the instant the NEXT segment activated). A segment that
      ran to end-of-flight (still active at the last tick) or never activated
      has ``exited_*=None`` — an honest gap, never a fabricated end (Rule #36).
    - no program but a single ``guidance_backend`` ⇒
      ``source='single_law_default'``: one synthetic segment running to
      end-of-flight (``guard='manual'``).
    - neither (open-loop / no guidance) ⇒ ``None`` (no program, no summary).
    """
    trace = trace or []

    if request_program:
        activations = _first_activation_per_index(trace)
        segments: List[GuidanceProgramEffectiveSegment] = []
        for i, seg in enumerate(request_program):
            possible_domains = list(contract_for(seg.law_id).possible_output_domains)
            activated = activations.get(i)
            # The sequencer is sequential, so segment i exits when segment i+1
            # activates. Only meaningful once segment i itself activated.
            exited = activations.get(i + 1) if activated is not None else None
            segments.append(
                GuidanceProgramEffectiveSegment(
                    index=i,
                    law_id=seg.law_id,
                    possible_output_domains=possible_domains,
                    effective_output_domains=activated[2] if activated else None,
                    effective_output_composition=activated[3] if activated else None,
                    reference_output_domains=activated[4] if activated else None,
                    guard=seg.guard,
                    guard_value=seg.guard_value,
                    activated_at_s=activated[0] if activated else None,
                    activated_at_flight_phase=activated[1] if activated else None,
                    exited_at_s=exited[0] if exited else None,
                    exited_at_flight_phase=exited[1] if exited else None,
                )
            )
        return GuidanceProgramEffective(source="authored", segments=segments)

    if guidance_backend:
        effective_domains, effective_composition, reference_domains = (
            effective_output_contract(
                guidance_backend,
                request if request is not None else SimpleNamespace(guidance_params=None),
            )
        )
        first: Optional[
            Tuple[float, int, Optional[List[str]], Optional[str], Optional[List[str]]]
        ] = None
        for s in trace:
            guidance = getattr(s, "guidance", None)
            first = (
                float(s.t),
                int(s.flight_phase),
                list(effective_domains),
                effective_composition,
                list(reference_domains),
            )
            break
        if first is None:
            first = (
                0.0,
                0,
                list(effective_domains),
                effective_composition,
                list(reference_domains),
            )
        return GuidanceProgramEffective(
            source="single_law_default",
            segments=[
                GuidanceProgramEffectiveSegment(
                    index=0,
                    law_id=guidance_backend,
                    possible_output_domains=list(
                        contract_for(guidance_backend).possible_output_domains
                    ),
                    effective_output_domains=first[2] if first else None,
                    effective_output_composition=first[3] if first else None,
                    reference_output_domains=first[4] if first else None,
                    guard="manual",
                    guard_value=None,
                    activated_at_s=first[0] if trace else None,
                    activated_at_flight_phase=first[1] if trace else None,
                    exited_at_s=None,
                    exited_at_flight_phase=None,
                )
            ],
        )

    return None
