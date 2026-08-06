<script setup lang="ts">
/**
 * Login view — 6DOF-style flight telemetry + clean card
 */
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Loader2, Lock, User, Shield, ChevronRight, Eye, EyeOff } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/useAuthStore'
import { t } from '@/i18n/useI18n'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

const username = ref('')
const password = ref('')
const submitting = ref(false)
const showPw = ref(false)

// Top-nav links — keys live in messages.ts under `login.nav.*` so the
// translation flips with the LanguageToggle (J-I18N.AR-EXPAND Phase 3).
const navLinkKeys = ['simulator', 'learn', 'docs', 'community', 'pricing'] as const
const footerKeys = ['terms', 'privacy', 'security', 'contact'] as const

async function submit() {
  if (!username.value || !password.value) return
  submitting.value = true
  const ok = await auth.login(username.value, password.value)
  submitting.value = false
  if (ok) {
    const target = (route.query.redirect as string) || '/'
    router.replace(target)
  }
}

</script>

<template>
  <div class="page">

    <!-- ═══════ TOP NAV ═══════ -->
    <nav class="topnav">
      <div class="topnav__left">
        <svg viewBox="0 0 28 28" fill="none" class="topnav__logo">
          <path d="M14 2 L24 26 H4 Z" stroke="#4fb8d6" stroke-width="1.5" fill="none" />
          <path d="M14 8 L19 22 H9 Z" fill="rgba(79,184,214,0.2)" />
        </svg>
        <span class="topnav__brand">{{ t('login.brand') }}</span>
      </div>
      <div class="topnav__links">
        <span
          v-for="k in navLinkKeys"
          :key="k"
          class="topnav__link"
        >
          {{ t(`login.nav.${k}`) }}
        </span>
      </div>
      <div class="topnav__right">
        <span class="topnav__lang">{{ t('login.nav.about') }}</span>
      </div>
    </nav>

    <!-- ═══════ MAIN CONTENT ═══════ -->
    <div class="main">

      <!-- ═══════ LEFT: telemetry + rocket photo ═══════ -->
      <div class="left">
        <!-- Rocket photograph background -->
        <img src="/rocket-bg.png" alt="" class="left__photo" aria-hidden="true" />
        <div class="left__overlay" aria-hidden="true" />

        <!-- Footer left -->
        <p class="left__foot">{{ t('login.copyright') }}</p>
      </div>

      <!-- ═══════ RIGHT: white login card ═══════ -->
      <div class="right">
        <div class="card">

          <!-- Brand -->
          <div class="card__brand">
            <svg viewBox="0 0 40 40" class="card__logo" fill="none">
              <circle cx="20" cy="20" r="18" stroke="#3a8ab0" stroke-width="1.2" />
              <path d="M 13 30 L 22 10 L 29 19" stroke="#3a8ab0" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              <circle cx="22" cy="10" r="2" fill="#3a8ab0" />
            </svg>
            <h1 class="card__title">{{ t('login.brand') }}</h1>
            <p class="card__sub">{{ t('login.pipelineAccess') }}</p>
          </div>

          <!-- Form -->
          <form class="card__form" @submit.prevent="submit">
            <label class="fld">
              <span class="fld__label">{{ t('login.username') }}</span>
              <div class="fld__wrap">
                <User :size="16" :stroke-width="1.8" class="fld__ico" />
                <input v-model="username" type="text" autocomplete="username" required
                  :placeholder="t('login.username')" class="fld__input" />
              </div>
            </label>

            <label class="fld">
              <span class="fld__label">{{ t('login.password') }}</span>
              <div class="fld__wrap">
                <Lock :size="16" :stroke-width="1.8" class="fld__ico" />
                <input v-model="password" :type="showPw ? 'text' : 'password'"
                  autocomplete="current-password"
                  required :placeholder="t('login.password')" class="fld__input fld__input--pw" />
                <button
                  type="button"
                  class="fld__eye"
                  :aria-label="showPw ? t('login.hidePassword') : t('login.showPassword')"
                  :title="showPw ? t('login.hidePassword') : t('login.showPassword')"
                  @click="showPw = !showPw"
                  tabindex="-1"
                >
                  <Eye v-if="!showPw" :size="16" :stroke-width="1.8" />
                  <EyeOff v-else :size="16" :stroke-width="1.8" />
                </button>
              </div>
            </label>

            <p v-if="auth.lastError" class="card__error">
              <Shield :size="12" :stroke-width="1.8" />
              {{ auth.lastError }}
            </p>

            <button type="submit" class="card__submit" :disabled="submitting || !username || !password">
              <Loader2 v-if="submitting" :size="16" :stroke-width="2.5" class="animate-spin" />
              <template v-else>
                <span>{{ t('login.submitLogin') }}</span>
                <ChevronRight :size="16" :stroke-width="2.5" />
              </template>
            </button>
          </form>

          <p class="card__dev">{{ t('login.devHint') }}</p>
        </div>

        <!-- Footer right -->
        <div class="right__foot">
          <span
            v-for="k in footerKeys"
            :key="k"
          >
            {{ t(`login.footer.${k}`) }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* ═══════════════════════════════════════════════════════
   BASE
   ═══════════════════════════════════════════════════════ */
.page {
  display: flex;
  flex-direction: column;
  min-height: 100svh;
  background: #060a14;
  font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
}

/* ═══════════════════════════════════════════════════════
   TOP NAV
   ═══════════════════════════════════════════════════════ */
.topnav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 32px;
  height: 52px;
  background: rgba(6,10,20,0.95);
  border-bottom: 1px solid rgba(255,255,255,0.06);
  z-index: 20;
  flex-shrink: 0;
}
.topnav__left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.topnav__logo { width: 22px; height: 22px; }
.topnav__brand {
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 0.14em;
  color: #e4eef6;
}
.topnav__links {
  display: none;
  gap: 28px;
}
@media (min-width: 900px) {
  .topnav__links { display: flex; }
}
.topnav__link {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.1em;
  color: rgba(180,200,220,0.5);
  cursor: pointer;
  transition: color 150ms;
}
.topnav__link:hover { color: rgba(220,235,250,0.85); }
.topnav__right {
  display: flex;
  align-items: center;
  gap: 20px;
}
.topnav__lang {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: rgba(180,200,220,0.55);
  padding: 3px 8px;
  border: 1px solid rgba(255,255,255,0.1);
  border-radius: 4px;
  cursor: pointer;
}

/* ═══════════════════════════════════════════════════════
   MAIN LAYOUT
   ═══════════════════════════════════════════════════════ */
.main {
  flex: 1;
  display: flex;
}

/* ═══════════════════════════════════════════════════════
   LEFT PANEL
   ═══════════════════════════════════════════════════════ */
.left {
  flex: 1;
  position: relative;
  overflow: hidden;
  display: none;
}
@media (min-width: 900px) { .left { display: block; } }

/* Rocket photograph background */
.left__photo {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: left center;
  z-index: 0;
}
/* Dark overlay for text readability */
.left__overlay {
  position: absolute;
  inset: 0;
  z-index: 1;
  background:
    linear-gradient(to right, rgba(4,8,18,0.55) 0%, rgba(4,8,18,0.15) 40%, rgba(4,8,18,0.05) 60%, transparent 100%),
    linear-gradient(to bottom, rgba(4,8,18,0.4) 0%, transparent 30%, transparent 70%, rgba(4,8,18,0.5) 100%);
}

/* Left footer */
.left__foot {
  position: absolute;
  bottom: 16px;
  inset-inline-start: 28px;
  font-size: 10px;
  color: rgba(100,125,150,0.35);
  z-index: 5;
}

/* ═══════════════════════════════════════════════════════
   RIGHT PANEL — WHITE CARD
   ═══════════════════════════════════════════════════════ */
.right {
  width: 100%;
  max-width: 460px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px 40px 24px;
  position: relative;
  background: #060a14;
}
@media (min-width: 900px) {
  .right { width: 420px; }
}

/* Card — dark themed */
.card {
  width: 100%;
  max-width: 340px;
  background: rgba(12,16,28,0.75);
  border: 1px solid rgba(255,255,255,0.06);
  border-radius: 14px;
  padding: 36px 30px 28px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  box-shadow: 0 8px 40px rgba(0,0,0,0.4);
  animation: card-in 0.5s cubic-bezier(0.16,1,0.3,1) both;
}
@keyframes card-in {
  from { opacity: 0; transform: translateY(14px); }
  to { opacity: 1; transform: translateY(0); }
}

/* Brand */
.card__brand { text-align: center; }
.card__logo { width: 40px; height: 40px; margin: 0 auto 12px; }
.card__logo circle { stroke: rgba(79,184,214,0.5); }
.card__logo path { stroke: #4fb8d6; }
.card__logo circle:last-child { fill: #4fb8d6; }
.card__title {
  font-size: 1rem;
  font-weight: 800;
  letter-spacing: 0.12em;
  color: #e4eef6;
  margin-bottom: 4px;
}
.card__sub {
  font-size: 11px;
  color: rgba(160,180,200,0.6);
  line-height: 1.4;
}

/* Form */
.card__form { display: flex; flex-direction: column; gap: 16px; }

.fld { display: flex; flex-direction: column; gap: 5px; }
.fld__label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.06em;
  color: rgba(180,200,220,0.7);
  text-transform: uppercase;
}
.fld__wrap {
  position: relative;
  display: flex;
  align-items: center;
}
.fld__ico {
  position: absolute;
  /* `inset-inline-start` flips left↔right under `<html dir="rtl">`. */
  inset-inline-start: 14px;
  color: rgba(130,155,175,0.45);
  pointer-events: none;
}
.fld__input {
  width: 100%;
  /* Logical-property padding so the icon stays at the start side in
     both LTR (English) and RTL (Arabic) — `padding-inline-start: 40px`
     flips automatically when `<html dir="rtl">`. */
  padding: 12px 16px;
  padding-inline-start: 40px;
  border: 1px solid rgba(255,255,255,0.1);
  border-radius: 8px;
  background: rgba(8,12,24,0.6);
  color: rgba(225,240,255,0.9);
  font-size: 14px;
  outline: none;
  font-family: inherit;
  transition: border-color 180ms ease, box-shadow 180ms ease;
}
.fld__input--pw { padding-inline-end: 44px; }
.fld__input::placeholder { color: rgba(130,155,175,0.45); }
.fld__input:focus {
  border-color: rgba(79,184,214,0.4);
  box-shadow: 0 0 0 3px rgba(79,184,214,0.08);
  background: rgba(8,12,24,0.8);
}

/* Eye toggle */
.fld__eye {
  position: absolute;
  /* `inset-inline-end` flips right↔left under RTL. */
  inset-inline-end: 12px;
  background: none; border: 0;
  color: rgba(130,155,175,0.45);
  cursor: pointer;
  padding: 4px;
  display: flex; align-items: center;
  transition: color 150ms;
}
.fld__eye:hover { color: rgba(200,220,240,0.7); }

/* Submit — blue gradient */
.card__submit {
  width: 100%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 13px;
  border: 0;
  border-radius: 8px;
  background: linear-gradient(135deg, #1a5a78 0%, #2a7a9a 50%, #3a8ab0 100%);
  color: #e4eef6;
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  cursor: pointer;
  transition: all 180ms ease;
  box-shadow: 0 4px 14px rgba(42,122,154,0.3);
  margin-top: 4px;
}
.card__submit:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 6px 22px rgba(42,122,154,0.4);
  filter: brightness(1.06);
}
.card__submit:active:not(:disabled) { transform: translateY(0); }
.card__submit:disabled { opacity: 0.4; cursor: not-allowed; }

/* Error */
.card__error {
  display: flex; align-items: center; gap: 8px;
  font-size: 12px;
  color: rgba(252,165,165,0.9);
  background: rgba(239,68,68,0.08);
  border: 1px solid rgba(239,68,68,0.15);
  border-radius: 8px;
  padding: 10px 14px;
}

/* Switch */
.card__switch { text-align: center; }
.card__switch-text {
  font-size: 13px;
  color: rgba(160,180,200,0.55);
}
.card__switch-link {
  background: none; border: 0;
  font-size: 13px;
  color: #4fb8d6;
  cursor: pointer;
  font-weight: 600;
  /* Logical-property margin so the gap stays on the leading side
     in both LTR + RTL. */
  margin-inline-start: 3px;
  transition: color 150ms;
}
.card__switch-link:hover { color: #6cc8e2; text-decoration: underline; }

/* Dev hint */
.card__dev {
  text-align: center;
  font-size: 10px;
  color: rgba(100,125,150,0.4);
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}

/* Right footer */
.right__foot {
  position: absolute;
  bottom: 16px;
  display: flex;
  align-items: center;
  gap: 24px;
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.1em;
  color: rgba(140,165,185,0.3);
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}
</style>
