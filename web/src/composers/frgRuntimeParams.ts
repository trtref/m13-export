import type { FrgParamsDraft } from "@/types/gnc";
import type { RunRequest } from "@/api/sim";
import { FRG_PROFILE_SUPERSEDED_DRAFT_KEYS } from "@/composers/frgSurfaceContract";

/**
 * Select the only runtime authority for the requested GNC mode.
 *
 * Fused reserve owns guidance, control, and direct-fin allocation. Keeping
 * the separated stack on the same request lets validators and factories make
 * an inactive stack a prerequisite, so clear it at the shared wire boundary.
 */
export function applyGncModeAuthority(request: RunRequest): RunRequest {
  if (request.gnc_mode !== "fused_reserve") return request;

  return {
    ...request,
    guidance_backend: null,
    guidance_per_phase: null,
    guidance_program: null,
    guidance_params: null,
    control_backend: null,
    control_params: null,
    gain_schedule_enabled: null,
    gain_schedule_artifact_id: null,
    gain_schedule_jpid_sha256: null,
    allocation_backend: null,
    allocation_params: null,
  };
}

/**
 * Project the operator draft onto the policy the fused-reserve runtime can
 * actually consume.
 *
 * An enabled causal control profile is a closed policy: its
 * `control_profile.regime_gains` and `control_profile.phases` pages replace
 * the legacy gain/filter/roll/acceleration fallbacks. Old saved drafts can
 * still contain both after a catalog fork. Never forward those inactive
 * fallbacks as if they could influence the run.
 */
export function buildFrgRuntimeParams(
  params: FrgParamsDraft | null | undefined,
): FrgParamsDraft | null {
  if (params == null) return null;
  if (params.control_profile?.enabled !== true) return params;

  const active = { ...params };
  for (const key of FRG_PROFILE_SUPERSEDED_DRAFT_KEYS) delete active[key];
  return active;
}
