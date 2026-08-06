/**
 * J-HIL Phase 3 (2026-06-27) — rehearsal API client.
 */
import { api } from "./client";

export interface RehearsalScenario {
  scenario_id: string;
  label: string;
  description: string;
  cal_boot_status: string;
}

export interface RehearsalSession {
  session_id: string;
  operator_id: string;
  scenario_id: string;
  flight_id: string;
  started_at: string;
  finished_at: string | null;
  outcome: string | null;
  faults_injected: string[];
  operator_notes: string;
}

export interface CommissioningStatus {
  operator_id: string;
  completed: number;
  required: number;
  commissioned: boolean;
}

export async function fetchScenarios(): Promise<RehearsalScenario[]> {
  const res = await api.get<RehearsalScenario[]>("/api/rehearsal/scenarios");
  return res.data;
}

export async function startRehearsal(
  scenarioId: string,
): Promise<RehearsalSession> {
  const res = await api.post<RehearsalSession>("/api/rehearsal/start", {
    scenario_id: scenarioId,
  });
  return res.data;
}

export async function injectFault(
  sessionId: string,
  faultKnob: string,
): Promise<void> {
  await api.post(`/api/rehearsal/${sessionId}/inject`, {
    fault_knob: faultKnob,
  });
}

export async function finishRehearsal(
  sessionId: string,
  outcome: "success" | "cancelled" | "failed",
  notes: string = "",
): Promise<RehearsalSession> {
  const res = await api.post<RehearsalSession>(
    `/api/rehearsal/${sessionId}/finish`,
    {
    outcome,
    operator_notes: notes,
    },
  );
  return res.data;
}

export async function fetchRehearsalLog(
  operatorId?: string,
): Promise<RehearsalSession[]> {
  const url = operatorId
    ? `/api/rehearsal/log?operator_id=${operatorId}`
    : "/api/rehearsal/log";
  const res = await api.get<RehearsalSession[]>(url);
  return res.data;
}

export async function fetchCommissioning(): Promise<CommissioningStatus> {
  const res = await api.get<CommissioningStatus>(
    "/api/rehearsal/commissioning",
  );
  return res.data;
}
