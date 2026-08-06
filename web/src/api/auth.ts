/**
 * /api/auth/* client.
 *
 * Wraps the FastAPI auth router. The token returned by login is
 * stored via `setAuthToken()` so the global axios interceptor attaches it
 * to every subsequent request.
 */
import { api, setAuthToken } from './client'

export interface LoginResponse {
  token: string
  username: string
  expiresAt: number
}

export interface MeResponse {
  username: string
  roles: string[]
}

export async function login(username: string, password: string): Promise<LoginResponse> {
  const res = await api.post<LoginResponse>('/auth/login', { username, password })
  setAuthToken(res.data.token)
  return res.data
}

export async function me(): Promise<MeResponse> {
  const res = await api.get<MeResponse>('/auth/me')
  return res.data
}

export async function logout(): Promise<void> {
  try {
    // Revoke the server-side session before discarding the credential. A
    // network failure still clears the browser copy in the finally block.
    await api.post('/auth/logout')
  } finally {
    setAuthToken(null)
  }
}
