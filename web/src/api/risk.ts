/**
 * J-RAG Phase 4 (2026-06-27) — risk assessment client types.
 *
 * Mirrors `py_glue/m13_py/server/risk/aggregator.py` (Pydantic).
 */
export interface RiskSignal {
  name: string
  severity: number
  reason: string
  detail: string
  link: string
}

export type RiskRecommendation = 'GO' | 'CONDITIONAL' | 'NO-GO'

export interface RiskAssessment {
  flight_id: string
  signals: RiskSignal[]
  risk_index: number
  recommendation: RiskRecommendation
  assessed_at: string
}

export interface RiskAcknowledgement {
  assessment_hash: string
  recommendation: RiskRecommendation
  signals_acknowledged: string[]
  override_to_proceed_on_no_go: boolean
  override_reason: string | null
}

export async function fetchRiskAssessment(flightId: string): Promise<RiskAssessment> {
  const res = await api.get<RiskAssessment>(`/api/risk/assess/${flightId}`)
  return res.data
}

export async function acknowledgeRisk(
  flightId: string,
  ack: RiskAcknowledgement,
): Promise<void> {
  await api.post(`/api/risk/acknowledge/${flightId}`, ack)
}

import { api } from './client'
