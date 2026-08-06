// SPDX-License-Identifier: Apache-2.0
// launcherDerivationReference.ts — JS-side mirror of the per-archetype
// release-event derivation status + textbook reference envelopes.
//
// Truth source: docs/system/RELEASE_EVENT_DERIVATIONS.md +
// py_glue/m13_py/server/release_event.py (the SSOT derivation lives in
// Python and runs on the C++/WASM physics output; this table mirrors the
// PUBLISHED textbook envelope each archetype's default-config derivation
// lands inside, so the operator's Stage-2.10 review surface can annotate
// realized launcher metrics with "within ±20% of <reference>" / "pending
// derivation".
//
// Parity discipline (Rule #20 / [[ssot]]): the numeric envelopes here
// are NOT the derivation — Python is the truth. This file carries only
// the published textbook bounds + the derivation-status enum + the
// citation string, so the operator-facing annotation has a stable
// English reference even when offline. New archetype → update both.
//
// J-MOC Phase 4 — Stage 2.10 review launcher card.

import type { LauncherArchetype } from '@/types/rocket'

export type ReleaseEventDerivationStatus =
  | 'identity' // free_body — Rule #20 bit-exact zero
  | 'derived' // formula in release_event.py, ±20% of cited reference
  | 'pending' // placeholder returning zero + structured log
  | 'unknown' // archetype name not in registry (should never happen)

/** Per-output envelope quoted as [low, high] from the cited reference.
 *  `null` means the reference does not bound that output (e.g. tube does
 *  not bound CEP because dispersion at the muzzle is operator-supplied). */
export interface ReleaseEventReferenceEnvelope {
  /** Velocity at release relative to the launcher rail / ground. */
  exitVelocityMps: [number, number] | null
  /** Body-frame tip-off angular rate magnitude at release. */
  tipOffOmegaRadS: [number, number] | null
  /** Initial dispersion CEP (m) seeded by the launcher's release dynamics. */
  initialDispersionCepM: [number, number] | null
  /** Time from ignition command to physical release (s). */
  releaseTimeS: [number, number] | null
}

export interface ReleaseEventReference {
  status: ReleaseEventDerivationStatus
  /** Short citation key — operator-facing label. */
  citation: string
  /** Long-form formula sketch + provenance — operator tooltip. */
  rationale: string
  envelope: ReleaseEventReferenceEnvelope
}

const NULL_ENVELOPE: ReleaseEventReferenceEnvelope = {
  exitVelocityMps: null,
  tipOffOmegaRadS: null,
  initialDispersionCepM: null,
  releaseTimeS: null,
}

/** Source of truth for Stage-2.10 LauncherContributionCard annotation.
 *  Each row mirrors a section of RELEASE_EVENT_DERIVATIONS.md. */
export const RELEASE_EVENT_REFERENCE: Record<
  LauncherArchetype,
  ReleaseEventReference
> = {
  free_body: {
    status: 'identity',
    citation: 'Rule #20 identity (no launcher)',
    rationale:
      'No launcher attached — the 4-tuple is exactly zero (legacy ballistic baseline). Δ vs launcher metric IS the launcher contribution.',
    envelope: NULL_ENVELOPE,
  },
  rail: {
    status: 'derived',
    citation: 'Carlucci §10 / MIL-HDBK-1751 §4.3',
    rationale:
      'Tip-off: ω ≈ |τ·g·(sin(elev) − μ·cos(elev))| / L_rail. Default cfg lands at ω ≈ 0.064 rad/s ∈ [0.02, 0.15] rad/s (tactical rail systems envelope).',
    envelope: {
      exitVelocityMps: null,
      tipOffOmegaRadS: [0.02, 0.15],
      initialDispersionCepM: null,
      releaseTimeS: [0.1, 1.0],
    },
  },
  tube: {
    status: 'derived',
    citation: 'Krier & Summerfield §3.2 / MIL-HDBK-1751 Table 4-3',
    rationale:
      'Muzzle velocity v_exit ≈ √(2·p_peak·V_bore/m); tip-off ω ≈ (τ·g/L)·(p/(p + 1e5)). Default cfg lands at v_exit ≈ 34 m/s within ±20% of Stinger published 32 m/s.',
    envelope: {
      exitVelocityMps: [20, 50],
      tipOffOmegaRadS: [0.0, 0.05],
      initialDispersionCepM: null,
      releaseTimeS: [0.01, 0.1],
    },
  },
  silo: {
    status: 'derived',
    citation: 'START-II Annex §III.B (R-36 cold-launch)',
    rationale:
      'Coupled impulse/energy: v_exit = min(p·A·t_burn/m, √(2·p·A·0.2·D_silo/m)). Default cfg lands at v_exit ≈ 25 m/s within ±20% of R-36 published 30 m/s.',
    envelope: {
      exitVelocityMps: [15, 40],
      tipOffOmegaRadS: [0.0, 0.1],
      initialDispersionCepM: [10, 200],
      releaseTimeS: [0.3, 2.0],
    },
  },
  canister_vls: {
    status: 'derived',
    citation: 'NAVSEA Mk 41 VLS cold-launch',
    rationale:
      'Slack/bore × g coupled ejection. Default cfg envelope mirrors Mk 41 published exit velocity.',
    envelope: {
      exitVelocityMps: [15, 35],
      tipOffOmegaRadS: [0.0, 0.08],
      initialDispersionCepM: [5, 100],
      releaseTimeS: [0.2, 1.5],
    },
  },
  soft_tube: {
    status: 'pending',
    citation: 'Recoilless / shoulder-launch (pending derivation)',
    rationale:
      'Reduced-recoil launch (AT-4 / Javelin family). Derivation pending — J-GLB Phase 1 Part B owed. Until then the simulator returns zero with a `release_event_derivation_pending` log entry.',
    envelope: NULL_ENVELOPE,
  },
  tel: {
    status: 'pending',
    citation: 'Transporter-Erector-Launcher (pending derivation)',
    rationale:
      'Multi-axis articulated TEL (Scud / Iskander family). Derivation pending — J-GLB Phase 1 Part B owed. Until then the simulator returns zero with a `release_event_derivation_pending` log entry.',
    envelope: NULL_ENVELOPE,
  },
  tower: {
    status: 'pending',
    citation: 'Pad/tower hold-down release (pending derivation)',
    rationale:
      'Hold-down → release sequence (Apollo / Falcon class). Derivation pending — J-GLB Phase 1 Part B owed. Until then the simulator returns zero with a `release_event_derivation_pending` log entry.',
    envelope: NULL_ENVELOPE,
  },
  aircraft_pylon: {
    status: 'pending',
    citation: 'Aircraft pylon ejection (pending derivation)',
    rationale:
      'Cartridge-ejector pylon release (Harpoon / AGM family). Derivation pending — J-GLB Phase 1 Part B owed. Until then the simulator returns zero with a `release_event_derivation_pending` log entry.',
    envelope: NULL_ENVELOPE,
  },
  aircraft_rail: {
    status: 'pending',
    citation: 'Aircraft wing-rail release (pending derivation)',
    rationale:
      'Wing-rail kinematic release (Sidewinder / AIM family). Derivation pending — J-GLB Phase 1 Part B owed. Until then the simulator returns zero with a `release_event_derivation_pending` log entry.',
    envelope: NULL_ENVELOPE,
  },
}

/** Look up the reference for an archetype; returns the `unknown` shape
 *  for off-enum strings so renderers never crash on a stale draft. */
export function releaseEventReferenceFor(
  archetype: string | null | undefined,
): ReleaseEventReference {
  if (!archetype) {
    return {
      status: 'unknown',
      citation: 'no archetype',
      rationale: 'No launcher archetype selected; the 6-DOF run uses the free-body baseline.',
      envelope: NULL_ENVELOPE,
    }
  }
  const ref = (RELEASE_EVENT_REFERENCE as Record<string, ReleaseEventReference>)[archetype]
  if (ref) return ref
  return {
    status: 'unknown',
    citation: `unknown archetype "${archetype}"`,
    rationale: 'Archetype name not recognised by the JS reference table. This is a stale mission draft from a future schema version.',
    envelope: NULL_ENVELOPE,
  }
}

/** Coverage check used by tests / lint: does the JS table mention every
 *  member of the canonical 10-enum? Returns the list of missing names. */
export function missingArchetypes(allArchetypes: readonly LauncherArchetype[]): LauncherArchetype[] {
  return allArchetypes.filter((a) => !(a in RELEASE_EVENT_REFERENCE))
}
