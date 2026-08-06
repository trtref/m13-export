/**
 * Auth store — wraps `api/auth.ts` with reactive session state.
 *
 * Persists nothing itself: the token lives in `client.ts`'s localStorage
 * mirror. On boot `restore()` calls `/api/auth/me` to validate the cached
 * token; on 401 the store self-clears.
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import * as authApi from '@/api/auth'
import { getAuthToken } from '@/api/client'

interface SessionUser {
  username: string
  roles: string[]
}

export const useAuthStore = defineStore('auth', () => {
  const user = ref<SessionUser | null>(null)
  const restoring = ref(false)
  const lastError = ref<string | null>(null)

  const isAuthenticated = computed(() => user.value !== null)

  async function login(username: string, password: string): Promise<boolean> {
    lastError.value = null
    try {
      const r = await authApi.login(username, password)
      const me = await authApi.me()
      user.value = { username: r.username, roles: me.roles }
      return true
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string }
      lastError.value = err.response?.data?.detail ?? err.message ?? 'login failed'
      user.value = null
      return false
    }
  }

  async function logout(): Promise<void> {
    try {
      await authApi.logout()
    } finally {
      user.value = null
    }
  }

  /** Re-hydrate session from a cached token on app boot. */
  async function restore(): Promise<void> {
    if (!getAuthToken()) return
    restoring.value = true
    try {
      const me = await authApi.me()
      user.value = { username: me.username, roles: me.roles }
    } catch {
      user.value = null
    } finally {
      restoring.value = false
    }
  }

  return {
    user,
    restoring,
    lastError,
    isAuthenticated,
    login,
    logout,
    restore,
  }
})
