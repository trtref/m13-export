/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * useAuthStore — zero-test Pinia store from the A19 matrix. Wraps the
 * `/api/auth/{login,logout,me}` endpoints with reactive session
 * state. Pre-fix any regression that swallowed the login error or that
 * left `user.value` non-null on failure would let an unauthenticated
 * actor pass downstream gates (e.g. the burn-sign actor field is read
 * from `user.value.username` per J-R7.A18-P3 audit A10).
 *
 * Source-text contract test (mirrors the canonical wizard-page pattern
 * established by J-R7.A18-P1/P3-FOLLOWUPS/P3-FOLLOWUP-ZERO-TEST-STAGES
 * — 27 spec files now share this regex-AST contract style). Locks the
 * Rule #13 fail-loud login path + the Rule #36 user/state
 * cleanup on failure + the Rule #16 token-driven restore() guard.
 *
 * @req SR-AUTH-SESSION-001 Rule #13 + Rule #16 + Rule #36
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('useAuthStore — contract', () => {
  const src = readSrc('src/stores/useAuthStore.ts')

  it('Rule #13 — login surfaces backend detail to lastError (no silent swallow)', () => {
    // Pre-fix the catch could have set a hardcoded "login failed" and
    // hidden the backend's structured error.detail. The contract is
    // detail → message → fallback (3-tier honest fall-through).
    expect(src).toMatch(
      /async function login[\s\S]{0,700}err\.response\?\.data\?\.detail \?\? err\.message \?\? 'login failed'/,
    )
  })

  it('Rule #36 — login failure clears user (no stale session on bad auth)', () => {
    // The catch MUST nullify user.value so a failed login can't leave
    // the previous session active. A regression that skipped the
    // cleanup would let a wrong password keep the previous user.
    expect(src).toMatch(
      /async function login[\s\S]{0,500}catch[\s\S]{0,300}user\.value = null[\s\S]{0,100}return false/,
    )
  })

  it('does not expose self-registration from the session store', () => {
    // Account creation is an authenticated operator-only server action.
    // A public store method would silently re-open the removed login-page
    // registration path.
    expect(src).not.toMatch(/async function register/)
    expect(src).not.toMatch(/\bregister,\s*\n/)
  })

  it('Rule #16 — restore() only fires when a token is cached (no wasted /me call)', () => {
    // Pre-fix the boot path could have always called /api/auth/me even
    // without a token, generating 401 spam on every cold boot. The
    // early-return on getAuthToken() is the contract.
    expect(src).toMatch(/async function restore[\s\S]{0,200}if \(!getAuthToken\(\)\) return/)
  })

  it('Rule #13 — restore() failure nullifies user (401 → cold session)', () => {
    // If the cached token is invalid (server says 401), restore MUST
    // self-clear user.value so the UI shows the login page, not a
    // stale "authenticated" state with a dead token.
    expect(src).toMatch(/async function restore[\s\S]{0,400}catch[\s\S]{0,100}user\.value = null/)
  })

  it('Rule #20 — restore() restoring flag is properly cleared in finally', () => {
    // The restoring spinner MUST always clear, including on exception
    // paths. A regression that cleared only on success would leave the
    // UI stuck in a "loading" state after a 401.
    expect(src).toMatch(/restoring\.value = true[\s\S]{0,400}finally[\s\S]{0,100}restoring\.value = false/)
  })

  it('Rule #36 — isAuthenticated is computed from user (not a fabricated flag)', () => {
    // Single source of truth — a regression that hardcoded
    // isAuthenticated to true (e.g. during dev) would let any visitor
    // pass auth gates.
    expect(src).toMatch(/isAuthenticated = computed\(\(\) => user\.value !== null\)/)
  })

  it('logout calls authApi.logout AND nullifies user (Rule #16 + Rule #36)', () => {
    // Both must happen — clearing user without telling the API leaves
    // the server-side session alive; calling the API without clearing
    // user leaves the UI thinking the user is authed.
    expect(src).toMatch(/function logout[\s\S]{0,200}authApi\.logout\(\)[\s\S]{0,100}user\.value = null/)
  })

  it('uses defineStore from pinia (canonical Pinia setup-store pattern)', () => {
    expect(src).toMatch(/import \{ defineStore \} from 'pinia'/)
    expect(src).toMatch(/export const useAuthStore = defineStore\('auth', \(\) => \{/)
  })

  it('does NOT persist user state to localStorage (Rule #11 — server is SoT)', () => {
    // The token lives in `client.ts`'s localStorage mirror. The user
    // object MUST NOT be persisted separately — restore() rehydrates
    // it from /api/auth/me on boot so the server is always SoT.
    // Pre-fix a regression that wrote user to localStorage would let a
    // stale username survive across logouts.
    expect(src).not.toMatch(/localStorage\.setItem.*user/)
    expect(src).not.toMatch(/localStorage\.setItem.*'auth-/)
  })
})
