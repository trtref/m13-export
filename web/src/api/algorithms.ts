/**
 * R3.2.5 — Algorithm registry API client.
 *
 * Fetches algorithm metadata from the C++ registry via
 * `/api/algorithms/list`. Replaces the static hardcoded arrays
 * in the wizard pages.
 *
 * @req SR-GNC-007 Backends advertised in the UI must be backed by C++ classes
 */

import type {
  AvailabilityStatus,
  GuidanceOutputCompositionName,
  GuidanceOutputDomainName,
  GuidanceReferenceRoleName,
} from '@/types/gnc'
import { api } from './client'

export interface AlgorithmEntry {
  id: string
  display_name: string
  description: string
  reference: string
  dal: string
  availability: AvailabilityStatus
  required_capabilities: string[]
  /**
   * WIZARD-BUCKET placement phases {boost,coast,terminal}
   * (`gnc_config.GUIDANCE_PHASE_COMPAT`) — where a law MAY be placed in a
   * per_phase map. Used by `forPhase` filtering. This is NOT the design-regime
   * advisory vocabulary; see `design_phases`. Empty ⇒ phase-agnostic / no phase
   * concept (control / nav / allocation).
   */
  applicable_phases: string[]
  /**
   * J-APE design-regime phases {boost,midcourse,terminal} — the phases each
   * guidance law was DESIGNED for (`gnc_factories.LAW_APPLICABLE_PHASES`, per
   * Zarchan/Bryson). This is the SSOT the run-time advisory
   * `collect_misapplied_guidance_warnings` consumes; the Stage 3.3 per-segment
   * "misapplied guidance" warning uses THIS field (not `applicable_phases`) so
   * the UI vocabulary matches the server exactly (Rule #14 parity / Rule #23).
   * Empty for non-guidance kinds, for the `lambert` planning alias, and for the
   * legacy `/api/algorithms/list` fallback rows (which omit the field) — an
   * empty array means "no design-regime declared ⇒ do not pre-judge".
   */
  design_phases?: string[]
  param_schema: Record<string, unknown>
  /**
   * Runtime-reach (Rule #16 / GAP-1). `availability` says a C++ class exists;
   * `runnable` says it can be the PRIMARY backend in the closed-loop run
   * pipeline. A backend may be available yet not runnable (e.g. an offline
   * smoother / target tracker) — the picker greys those out with `reason`.
   * Defaults to true (legacy `/api/algorithms/list` rows omit the field).
   */
  runnable?: boolean
  /** Human reason shown when `runnable === false`. */
  reason?: string | null
  /** Navigation-only: accepted by the board/flight bake boundary. */
  flight_runnable?: boolean | null
  /** Navigation-only: legal bounded child of the EstimatorChain composer. */
  chain_child?: boolean
  /**
   * Rule #16 transparency (J-R7.GUID-PLAN-ALIAS) — the runtime law this entry
   * ACTUALLY runs as when it is a DESIGN-TIME PLANNING ALIAS. Today only
   * `lambert` → `passthrough` (the Lambert transfer is solved offline in Stage
   * 2.6, so the runtime ballistic coast applies no active steering). `null` /
   * omitted ⇒ the law runs as itself. The picker shows an inline
   * "runs as {runtime_backend} (plan)" marker — on the page, not only the
   * tooltip. Legacy `/api/algorithms/list` rows omit the field ⇒ `null`.
   */
  runtime_backend?: string | null
  /**
   * Rule #18 (actuator dimension) — allocators that can physically realize this
   * guidance law's command (e.g. Bang-Bang RCS → `['blended','rcs']`). Empty /
   * omitted ⇒ actuator-agnostic (continuous command any allocator realizes —
   * PN/APN/pursuit/pitch-program). Sourced from the gated backend
   * `_GUIDANCE_REQUIRED_ACTUATOR` (same dict the run-time warning uses) so the
   * Stage 3.3 picker surfaces the requirement reactively against the chosen
   * allocator BEFORE the run (sandbox: a visible hint, not a hard block).
   * Legacy `/api/algorithms/list` rows omit the field ⇒ `[]`.
   */
  applicable_actuators?: string[]
  /** Allocation-only command channels emitted by the native allocator. */
  allocation_configured_channels?: string[]
  /** Allocation-only: selection needs an attached six-thruster RCS model. */
  allocation_requires_rcs_model?: boolean
  /** Allocation-only: intentionally emits no command (ballistic baseline). */
  allocation_passive?: boolean
  /** Allocation-only: why the command has no simulator-plant consumer. */
  allocation_unavailable_reason?: string | null
  /** All command channels this law can realize. `[] + none` = no command. */
  guidance_possible_output_domains?: GuidanceOutputDomainName[]
  guidance_output_composition?: GuidanceOutputCompositionName | null
  /** Default configured realization selected before law-specific overrides. */
  guidance_default_output_domains?: GuidanceOutputDomainName[]
  guidance_default_output_composition?: GuidanceOutputCompositionName | null
  /** All/default command domains that carry the law's reference meaning. */
  guidance_reference_output_domains?: GuidanceOutputDomainName[]
  guidance_default_reference_output_domains?: GuidanceOutputDomainName[]
  guidance_reference_role?: GuidanceReferenceRoleName | null
  /** Law-owned lifecycle contract read from the executable C++ law. */
  guidance_reference_epoch?: 'mission_start' | 'launch' | 'segment_entry' | null
  guidance_preactivation_policy?:
    | 'none'
    | 'initialize_only'
    | 'full_state_evolution'
    | null
  guidance_reset_policy?: 'mission_start' | 'segment_entry' | null
  guidance_required_inputs?: Array<
    'navigation' | 'target' | 'seeker_los_rate'
  >
  normative_quantities?: string[]
  /** Controller-side accepted guidance channels (law alternatives are selected explicitly). */
  control_guidance_input_domains?: GuidanceOutputDomainName[]
  /** Ordered controller policy used to select one offered alternative. */
  control_guidance_input_priority?: GuidanceOutputDomainName[]
  /** Exact accepted set for the default-constructed controller instance. */
  control_default_guidance_input_domains?: GuidanceOutputDomainName[]
  /**
   * Exact compound command tuple(s) the configured controller can consume.
   * Empty means compound guidance output is rejected rather than partially
   * consumed. The field is optional only for legacy registry responses.
   */
  control_guidance_compound_input_domains?: GuidanceOutputDomainName[]
  /** Compound command tuple(s) accepted by the default controller instance. */
  control_default_guidance_compound_input_domains?: GuidanceOutputDomainName[]
}

export interface RegistrySizes {
  guidance: number
  control: number
  navigation: number
  allocation: number
}

export type AlgorithmKind = 'guidance' | 'control' | 'navigation' | 'allocation'

// Routed through the shared axios singleton (`./client`) so auth headers,
// the 401-redirect interceptor, and the dynamic timeout policy apply
// uniformly (Rule #23 — one HTTP client, not a stray `fetch`). Paths start
// at `/algorithms/...` because `api.baseURL` already carries the `/api`
// prefix — prepending it here would produce `/api/api/...`.

/**
 * List all algorithms for a given kind, optionally filtered by capabilities.
 */
export async function listAlgorithms(
  kind: AlgorithmKind,
  capabilities?: string[],
): Promise<AlgorithmEntry[]> {
  const params = new URLSearchParams({ kind })
  if (capabilities && capabilities.length > 0) {
    params.set('capabilities', capabilities.join(','))
  }
  const { data } = await api.get<AlgorithmEntry[]>(`/algorithms/list?${params}`)
  return data
}

/**
 * Get JSON Schema for a specific algorithm's config.
 */
export async function getAlgorithmSchema(
  kind: AlgorithmKind,
  algorithmId: string,
): Promise<Record<string, unknown>> {
  const { data } = await api.get<Record<string, unknown>>(
    `/algorithms/schema/${kind}/${encodeURIComponent(algorithmId)}`,
  )
  return data
}

/**
 * Get registry sizes (number of algorithms per kind).
 */
export async function getRegistrySizes(): Promise<RegistrySizes> {
  const { data } = await api.get<RegistrySizes>('/algorithms/sizes')
  return data
}
