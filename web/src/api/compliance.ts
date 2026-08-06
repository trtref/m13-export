/**
 * J-R3.10.6 — Compliance Dashboard API client.
 *
 * Wraps the read-only ``/api/compliance/*`` endpoints exposed by
 * ``py_glue/m13_py/server/compliance.py``. Backend-First: every type
 * here mirrors the FastAPI return shape; there is no client-side
 * fabrication of records.
 *
 * @req SR-CMP-DASH-001
 */
import { api } from './client'

/** Status classification emitted by the server per AIAA-G-077 block. */
export type ComplianceBlockStatus = 'closed' | 'partial' | 'deferred'

/** One AIAA-G-077 evidence block, classified for the heatmap. */
export interface ComplianceBlockClassification {
  status: ComplianceBlockStatus
  closed_claims: string[]
  deferred_claims: string[]
}

/** Per-rocket summary consumed by ``ComplianceDashboardView``. */
export interface ComplianceRocketSummary {
  id: string
  rocket_id: string
  scenario_id: string
  display_name: string
  family: string
  capabilities: {
    guidance: string[]
    control: string[]
    navigation: string[]
    allocation: string[]
  }
  blocks: {
    code_verification: ComplianceBlockClassification
    solution_verification: ComplianceBlockClassification
    validation: ComplianceBlockClassification
    uncertainty_quantification: ComplianceBlockClassification
  }
  validation_snapshot: {
    reference_cep_m: number | null
    reference_source: string | null
    achieved_apogee_km: number | null
    achieved_range_km: number | null
    apogee_drift_pct: number | null
    range_drift_pct: number | null
  }
}

export interface ComplianceFreshness {
  generated_utc: string | null
  age_days: number | null
  stale_soft?: boolean
  stale_hard?: boolean
  stale: boolean
}

export interface ComplianceGlobalInventory {
  cpp_test_files: number
  cpp_test_cases: number
  py_test_files: number
  py_test_cases: number
  vitest_spec_files: number
  vitest_test_cases: number
  playwright_e2e_files: number
}

/**
 * J-ENV-MSIS Phase 5G — one environment-model evidence entry (today: the
 * empirical-atmosphere model). Mirrors `build_vv_evidence.py::
 * _environment_models` (Rule #14 snake_case verbatim). Each profile row
 * carries its Rule #95 `physical_validation_level` (`climatology_msis` /
 * `standard_isa`) so the dashboard can badge MSIS-consuming artifacts.
 */
export interface ComplianceEnvironmentModel {
  id: string
  group: string
  title: string
  references: string[]
  sr_ids: string[]
  ci_gate: string
  profile_count: number
  profiles: Array<{
    id: string
    model: string
    physical_validation_level: string
    sha256: string
  }>
}

export interface ComplianceAiaaSummary {
  standard: string
  standard_title: string
  fleet_count: number
  block_names: Array<keyof ComplianceRocketSummary['blocks']>
  block_status_totals: Record<ComplianceBlockStatus, number>
  global_inventory: ComplianceGlobalInventory
  freshness: ComplianceFreshness
  rule_1_audit_status: string
  /** J-ENV-MSIS Phase 5G — [] for a pre-5G evidence catalog. */
  environment_models?: ComplianceEnvironmentModel[]
  summaries: ComplianceRocketSummary[]
}

export interface ComplianceStandardEntry {
  standard: string
  endpoint?: string
  summary_endpoint?: string
  schema_version?: string
  fleet_count?: number
  sr_count?: number
  rule_count?: number
  hazard_count?: number
  status: 'available' | 'missing' | 'pending'
  session?: string
  fix?: string
  freshness?: ComplianceFreshness
  dal_a_reviewer_required?: boolean
  mil_std_safety_officer_required?: boolean
  /** STANAG 4404 carries a NATO restricted-distribution caveat —
   * the schema ships rule IDs + JIHAD mapping but the full rule
   * text is intentionally placeholder. UI surfaces this flag as a
   * caveat banner on the dashboard tab. */
  nato_restricted_distribution?: boolean
}

export interface ComplianceStandardsIndex {
  available: ComplianceStandardEntry[]
  pending: ComplianceStandardEntry[]
}

// ─── Endpoints ───────────────────────────────────────────────────────────────

export async function fetchStandardsIndex(): Promise<ComplianceStandardsIndex> {
  const r = await api.get<ComplianceStandardsIndex>('/compliance/standards')
  return r.data
}

export async function fetchAiaaSummary(): Promise<ComplianceAiaaSummary> {
  const r = await api.get<ComplianceAiaaSummary>('/compliance/aiaa_g077/summary')
  return r.data
}

/** Returns the full evidence YAML as JSON (verbatim populator output). */
export async function fetchAiaaFull(): Promise<unknown> {
  const r = await api.get('/compliance/aiaa_g077')
  return r.data
}

// ─── DO-178C DAL Mapping (J-R3.10.1) ────────────────────────────────────────

export type Do178cDal = 'A' | 'B' | 'C' | 'D'

export interface Do178cVerificationBreakdown {
  test: number
  review: number
  analysis: number
  other_or_missing?: number
  [method: string]: number | undefined
}

export interface Do178cDalClassification {
  status: ComplianceBlockStatus
  closed_claims: string[]
  deferred_claims: string[]
  test_verification_pct: number
  component_coverage_pct: number
}

export interface Do178cDalRow {
  dal: Do178cDal | string
  sr_count: number
  verification_breakdown: Do178cVerificationBreakdown
  sr_with_component: number
  sr_with_test_file: number
  component_coverage_pct: number
  test_file_link_pct: number
  categories: Record<string, number>
  classification: Do178cDalClassification
}

export type Do178cObjectiveStatus = 'closed' | 'partial' | 'deferred_dal_a_reviewer'

export interface Do178cObjective {
  table: string
  name: string
  objective_id: string
  summary: string
  mandatory_dals: Do178cDal[]
  jihad_evidence_path: string
  jihad_evidence_kind: string
  status: Do178cObjectiveStatus
}

export interface Do178cSummary {
  standard: string
  standard_title: string
  sr_count_total: number
  dal_order: Do178cDal[]
  dal_rows: Do178cDalRow[]
  dal_status_totals: Record<ComplianceBlockStatus, number>
  objectives: Do178cObjective[]
  objective_status_totals: Record<string, number>
  objective_rollup_by_dal: Record<
    Do178cDal,
    { closed: number; partial: number; deferred_dal_a_reviewer: number }
  >
  inherited_test_inventory: Partial<ComplianceGlobalInventory>
  freshness: ComplianceFreshness
  rule_1_audit_status: string
  dependencies: Record<string, string>
}

export async function fetchDo178cSummary(): Promise<Do178cSummary> {
  const r = await api.get<Do178cSummary>('/compliance/do178c/summary')
  return r.data
}

export async function fetchDo178cFull(): Promise<unknown> {
  const r = await api.get('/compliance/do178c')
  return r.data
}

/**
 * Map a DO-178C objective's status → the same tri-state classification
 * used by the AIAA heatmap cells. This keeps the UI colour mapping
 * centralised (one ``statusClass()`` for both standards).
 */
export function do178cObjectiveStatus(
  status: Do178cObjectiveStatus,
): ComplianceBlockStatus {
  if (status === 'closed') return 'closed'
  if (status === 'partial') return 'partial'
  return 'deferred'
}

// ─── MIL-STD-882E Hazard Log (J-R3.10.2) ────────────────────────────────────

export type MilStd882eSeverity = 'I' | 'II' | 'III' | 'IV'

export type MilStd882eRiskLevel = 'high' | 'serious' | 'medium' | 'low'

/**
 * Tri-state status emitted by `compliance.py` per severity row. The
 * extra `deferred_milstd_safety_officer` value is the canonical "all
 * mitigations are verified, but the §4.3.4 probability rating awaits
 * an independent system-safety officer" outcome — it maps onto
 * `'partial'` for the heatmap colour.
 */
export type MilStd882eRowStatus =
  | ComplianceBlockStatus
  | 'deferred_milstd_safety_officer'
  | 'no_hazards'

export interface MilStd882eSeverityRow {
  severity: MilStd882eSeverity | string
  name: string
  description: string
  hazard_count: number
  mitigated_count: number
  unmitigated_count: number
  categories: Record<string, number>
  status: MilStd882eRowStatus
  closed_claims: string[]
  deferred_claims: string[]
}

export interface MilStd882eRiskRollup {
  high: number
  serious: number
  medium: number
  low: number
}

export interface MilStd882eSummary {
  standard: string
  standard_title: string
  hazard_count_total: number
  severity_order: MilStd882eSeverity[]
  severity_rows: MilStd882eSeverityRow[]
  severity_status_totals: Record<string, number>
  risk_rollup: MilStd882eRiskRollup
  inherited_test_inventory: Partial<ComplianceGlobalInventory>
  freshness: ComplianceFreshness
  dependencies: Record<string, string>
}

export async function fetchMilStd882eSummary(): Promise<MilStd882eSummary> {
  const r = await api.get<MilStd882eSummary>('/compliance/milstd882e/summary')
  return r.data
}

export async function fetchMilStd882eFull(): Promise<unknown> {
  const r = await api.get('/compliance/milstd882e')
  return r.data
}

/**
 * Map a MIL-STD-882E severity-row status → the same tri-state used by
 * the AIAA + DO-178C heatmap cells. Centralises the colour mapping so
 * the Vue template never duplicates the logic.
 *
 * ``deferred_milstd_safety_officer`` and ``no_hazards`` both map to
 * ``'partial'``: the row has hard evidence (FDIR mitigation) but is
 * gated by an external review (§4.3.4 probability rating).
 */
export function milStd882eRowStatus(
  s: MilStd882eRowStatus,
): ComplianceBlockStatus {
  if (s === 'closed') return 'closed'
  if (s === 'deferred') return 'deferred'
  return 'partial' // 'partial' | 'deferred_milstd_safety_officer' | 'no_hazards'
}

// ─── STANAG 4404 Munitions Safety (J-R3.10.4) ────────────────────────────

/**
 * Status emitted by the populator per rule. ``na`` is reserved for
 * rules that the catalog flags as not-applicable (none today).
 */
export type Stanag4404Compliance = 'closed' | 'partial' | 'deferred' | 'na'

/** Rule family (DM = Design & Memory, RT = Real-time, ...) */
export type Stanag4404Family = 'DM' | 'RT' | 'FT' | 'SR'

export interface Stanag4404FamilyRow {
  family: Stanag4404Family | string
  family_name: string
  rule_count: number
  status_counts: Record<Stanag4404Compliance, number>
  family_status: Stanag4404Compliance | 'no_rules' | string
}

export interface Stanag4404RuleSummary {
  id: string
  family: Stanag4404Family | string
  family_name: string
  clause: string
  title: string
  principle: string
  dal: 'A' | 'B' | 'C' | 'D' | string
  compliance: Stanag4404Compliance
  compliance_hint: Stanag4404Compliance
  sr_total: number
  sr_with_code: number
  sr_with_test: number
  srs: string[]
  notes: string
}

export interface Stanag4404Summary {
  standard: string
  standard_title: string
  restricted_distribution_note: string
  rule_count_total: number
  family_order: Stanag4404Family[]
  family_rows: Stanag4404FamilyRow[]
  status_counts: Record<Stanag4404Compliance, number>
  coverage_totals: {
    sr_pair_total: number
    sr_pair_with_code: number
    sr_pair_with_test: number
  }
  rule_records: Stanag4404RuleSummary[]
  freshness: ComplianceFreshness
  dependencies: Record<string, string>
}

export async function fetchStanag4404Summary(): Promise<Stanag4404Summary> {
  const r = await api.get<Stanag4404Summary>('/compliance/stanag4404/summary')
  return r.data
}

export async function fetchStanag4404Full(): Promise<unknown> {
  const r = await api.get('/compliance/stanag4404')
  return r.data
}

/**
 * Map STANAG 4404 compliance status → the shared tri-state used by
 * the AIAA + DO-178C + MIL-STD-882E heatmap cells. Keeps the colour
 * palette and `statusClass()`/`statusSymbol()` helpers centralised.
 *
 * ``na`` (not-applicable) maps to ``closed`` for colour purposes —
 * an N/A row needs no action and should not be flagged in red.
 */
export function stanag4404CellStatus(
  s: Stanag4404Compliance,
): ComplianceBlockStatus {
  if (s === 'closed') return 'closed'
  if (s === 'partial') return 'partial'
  if (s === 'na') return 'closed'
  return 'deferred'
}

/** Human-readable family names — mirrors the populator's
 * `RULE_FAMILY_NAMES`. Centralised so a future family addition is a
 * single map update on both sides. */
export const STANAG4404_FAMILY_LABELS: Record<Stanag4404Family, string> = {
  DM: 'Design & Memory',
  RT: 'Real-time & Scheduling',
  FT: 'Fault-tolerance & Redundancy',
  SR: 'Safety-critical Reasoning',
}

/**
 * Available tab identifiers in the Compliance Dashboard. All four
 * in-scope standards (AIAA G-077, DO-178C, MIL-STD-882E,
 * STANAG-4404) ship as available; the pending list is empty after
 * SAE ARP4754A and ECSS-E-ST-40C were removed from the JIHAD roadmap
 * 2026-05-11.
 */
export type ComplianceTab =
  | 'aiaa'
  | 'do178c'
  | 'milstd882e'
  | 'stanag4404'
  | 'traceability'

export const COMPLIANCE_TAB_LABELS: Record<ComplianceTab, string> = {
  aiaa: 'AIAA G-077',
  do178c: 'DO-178C',
  milstd882e: 'MIL-STD-882E',
  stanag4404: 'STANAG-4404',
  traceability: 'Traceability (Tier 1.9)',
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

/**
 * Map AIAA evidence block name → human label. Centralised here so the
 * Vue template and tests agree.
 */
export const BLOCK_LABELS: Record<
  keyof ComplianceRocketSummary['blocks'],
  string
> = {
  code_verification: 'Code verification',
  solution_verification: 'Solution verification',
  validation: 'Validation',
  uncertainty_quantification: 'Uncertainty quantification',
}

/**
 * Map status → CSS class fragment. The heatmap cells consume these
 * for colour. We expose them as a function (not a const map) so the
 * vitest can exhaustive-check the codomain.
 */
export function statusClass(status: ComplianceBlockStatus): string {
  switch (status) {
    case 'closed':
      return 'cmp-cell--closed'
    case 'partial':
      return 'cmp-cell--partial'
    case 'deferred':
      return 'cmp-cell--deferred'
  }
}

export function statusSymbol(status: ComplianceBlockStatus): string {
  switch (status) {
    case 'closed':
      return '✓'
    case 'partial':
      return '◐'
    case 'deferred':
      return '⏳'
  }
}


// ---------------------------------------------------------------------------
// Tier 1.9 — Test Traceability Matrix
// @req SR-TRACEABILITY-001
// ---------------------------------------------------------------------------

export type TraceabilityStatus =
  | 'traced'
  | 'test_missing'
  | 'component_missing'
  | 'orphan'

export interface TraceabilityGap {
  id: string
  dal: string
  status: TraceabilityStatus
  severity: number
  category: string
  test_actual: string[]
  component_actual: string[]
}

export interface TraceabilityOrphanRef {
  sr_id: string
  in_src: string[]
  in_test: string[]
}

export interface TraceabilitySummary {
  schema_version: 'jihad.traceability-matrix.v1'
  total_srs: number
  traced_pct: number
  status_totals: Partial<Record<TraceabilityStatus, number>>
  dal_status_grid: Record<string, Record<TraceabilityStatus, number>>
  top_gaps: TraceabilityGap[]
  orphan_refs: TraceabilityOrphanRef[]
  freshness: string
}

export async function fetchTraceabilitySummary(): Promise<TraceabilitySummary> {
  const r = await api.get<TraceabilitySummary>(
    '/compliance/traceability/summary',
  )
  return r.data
}

export async function fetchTraceabilityFull(): Promise<unknown> {
  const r = await api.get('/compliance/traceability')
  return r.data
}

/**
 * Translate a traceability status → the existing ComplianceBlockStatus
 * tri-state, so the same statusClass()/statusSymbol() helpers render
 * the traceability heatmap with the same colour palette as AIAA / DO-178C.
 */
export function traceabilityCellStatus(
  s: TraceabilityStatus,
): ComplianceBlockStatus {
  if (s === 'traced') return 'closed'
  if (s === 'orphan') return 'deferred'
  return 'partial'    // test_missing / component_missing
}

// ─── J-AUH Phase 5 — Signing-mode timeline ────────────────────────────────

export type SigningModeBucket = 'green' | 'yellow' | 'red'

export interface SigningModeTimelineEvent {
  audit_id: string | null
  ts: string | null
  actor: string | null
  page: string | null
  summary: string | null
  mode: string
  bucket: SigningModeBucket
}

export interface SigningModeSummary {
  totals: Record<SigningModeBucket, number>
  by_mode: Record<string, number>
  unknown_modes: string[]
  timeline: SigningModeTimelineEvent[]
  total_signed_rows: number
}

export async function fetchSigningModeSummary(): Promise<SigningModeSummary> {
  const r = await api.get<SigningModeSummary>(
    '/compliance/signing_mode_summary',
  )
  return r.data
}
