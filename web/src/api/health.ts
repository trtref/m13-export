import { api } from './client'

export interface HealthResponse {
  status: string
  version?: string
  presets?: string[]
}

export async function fetchHealth(): Promise<HealthResponse> {
  const { data } = await api.get<HealthResponse>('/health')
  return data
}
