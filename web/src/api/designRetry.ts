/**
 * API client for POST /api/design/retry — re-tune loop.
 *
 * Mirrors `py_glue/m13_py/server/retry_endpoint.py` schemas.
 * @req SR-RETRY-ENDPOINT-001
 */
import { api } from './client'

export interface RetryAttemptResponse {
  attempt_number: number
  mutations_applied: Array<Record<string, unknown>>
  root_cause: string | null
  improved: boolean
  detail: string
}

export interface RetryResponse {
  original_root_cause: string
  attempts: RetryAttemptResponse[]
  final_status: 'resolved' | 'improved' | 'infeasible' | 'max_retries' | 'not_implemented'
  total_attempts: number
  infeasibility_recommendation: string | null
}

export interface RetryRequest {
  real_frames: Array<Record<string, unknown>>
  expected_frames: Array<Record<string, unknown>>
}

export async function retryDesign(req: RetryRequest): Promise<RetryResponse> {
  const { data } = await api.post<RetryResponse>('/design/retry', req)
  return data
}
