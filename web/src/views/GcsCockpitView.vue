<!--
  R5.14 — GCS Cockpit view (wired to the live WS stream as of R5.14.13).

  Composes the three R5.14 components:

    ┌──────────────────────────────────────┐
    │ <header: phase + last update>        │
    ├──────────────┬───────────────────────┤
    │              │                       │
    │ Recom-       │ ImpactPredictionMap   │
    │ mendations   │                       │
    │              │                       │
    └──────────────┴───────────────────────┘
    [GlanceableStatusBar — full width, bottom]

  Data flow (post-R5.14.13):

    * Recommendations + `overall_severity` come from
      `useAwarenessStore` (Pinia + WS, push-based, server-classified).
    * Impact prediction stays on the HTTP composable
      `useMissionAwareness` because there is no streaming impact
      surface today — the WS endpoint only carries recommendations.
    * Both subscribe to the same reactive `context` ref so the demo
      sliders drive both surfaces consistently.

  @req SR-AWARE-WS-001 SR-AWARE-WS-002
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch, ref } from 'vue'

import { t } from '@/i18n/useI18n'
import RecommendationsList from '../components/awareness/RecommendationsList.vue'
import ImpactPredictionMap from '../components/awareness/ImpactPredictionMap.vue'
import GlanceableStatusBar from '../components/awareness/GlanceableStatusBar.vue'
import SoundProfileToggle from '../components/awareness/SoundProfileToggle.vue'
import SoundIndicator from '../components/awareness/SoundIndicator.vue'
import type {
  MissionContext,
  Recommendation,
  Vector3,
} from '../api/awareness'
import { useMissionAwareness } from '../composables/useMissionAwareness'
import { useAwarenessStore } from '../stores/useAwarenessStore'
import { useSoundStore } from '../stores/useSoundStore'
import { fetchBridgeStatus, type BridgeStatus } from '../api/bridge'

// ---- Demo state slider ---------------------------------------------------
//
// In a production build this slider goes away and `context.value` is
// driven by `useTelemetryStream()`. For local development we expose a
// few sliders so we can exercise every rule.

const altitudeKm = ref(35)
const machRef = ref(2.0)
const fuelPct = ref(70)
const accelG = ref(4)
const phase = ref<'boost' | 'coast' | 'descent'>('boost')
const geofence = ref(false)
const backup = ref(false)

const target: Vector3 = { x: 60_000, y: 0, z: 0 }

const context = computed<MissionContext>(() => ({
  state: {
    pos_ned_m: { x: 0, y: 0, z: -altitudeKm.value * 1000 },
    vel_ned_mps: { x: 250, y: 0, z: -50 },
    altitude_m: altitudeKm.value * 1000,
    mach: machRef.value,
    speed_mps: machRef.value * 343.0,
    accel_body_g: accelG.value,
    mass_kg: 60.0,
    fuel_remaining_pct: fuelPct.value,
  },
  envelope: {},
  flight_phase: phase.value,
  geofence_breach_predicted: geofence.value,
  backup_controller_available: backup.value,
}))

// ── Recommendations + severity: WS stream via the Pinia store ────────
//
// R5.14.13 wire-up: `useAwarenessStore` opens a single WebSocket
// (`/api/awareness/ws`) on mount, pushes every reactive context
// change, and exposes server-classified `overallSeverity` directly
// — no client-side dominantSeverity recomputation (Rule #1
// Backend-First). Reference-counted, so `GcsLiveView` sharing the
// same view session does not open a second socket.
const awarenessStore = useAwarenessStore()
onMounted(() => awarenessStore.subscribe())
onBeforeUnmount(() => awarenessStore.unsubscribe())

// Forward every demo-slider change into the WS stream. The store
// buffers pushes that happen before the socket opens and flushes
// them on the first `open` event, so this fires correctly even on
// page mount.
watch(
  context,
  (ctx) => {
    awarenessStore.pushContext(ctx)
  },
  { immediate: true, deep: true },
)

const dominantSeverity = computed(() => awarenessStore.overallSeverity)

// ── Impact prediction: still HTTP-polled via the composable ──────────
//
// There is no streaming impact surface yet — the WS endpoint only
// carries recommendations. The MC dispersion pass (32 samples @ 1
// Hz) is cheap enough that polling stays well under the cockpit's
// frame budget. When a streaming impact surface lands, this block
// migrates to a second WS subscription on the same store.
const awareness = useMissionAwareness(context, {
  pollMs: 1000,
  target,
  impactOverrides: { drag_coeff: 0.3, ref_area_m2: 0.05, max_horizon_s: 200 },
})

// J-R5.14.8 — wire the dominant severity into the sound store. The
// store's scheduler then plays whatever the operator-selected profile
// dictates (silent / tick / beep / continuous). Default profile is
// `silent`, so this is opt-in by construction (SR-UX-055). Bound to
// the WS-driven `dominantSeverity` so audio cues react in <50 ms
// rather than the 1 s HTTP poll window.
const sound = useSoundStore()
const stopBindSeverity = sound.bindSeverity(dominantSeverity)
onBeforeUnmount(() => stopBindSeverity())

function onAction(rec: Recommendation): void {
  // Recommendations are diagnostic/configuration hints only. They never
  // dispatch a post-launch stop command.
  // eslint-disable-next-line no-console
  console.info(`[cockpit] action requested: ${rec.action} (rule=${rec.rule_id})`)
}

function onAcknowledgeCritical(): void {
  sound.acknowledge()
}

// ── Bridge daemon health indicator (J-R7.39.2) ───────────────────────
//
// Closes Rule #10/#16 finding H2: the `GET /api/bridge/status` endpoint
// (bridge.py) now has a real operator-facing consumer. Polls every 2 s
// so the operator sees whether the HIL servo bridge daemon is live —
// the Wi-Fi-router-LED model the bridge.py docstring promised.
//
// Provenance (Rule #36): the chip reads real `BridgeStatus` fields only
// (alive / tick_count / watchdog_tripped). On a fetch error we surface
// an explicit "unavailable" state — never a fabricated alive/stopped
// flag (Rule #13 fail-loud, extended to DAL D display surfaces).
const bridgeStatus = ref<BridgeStatus | null>(null)
const bridgeUnavailable = ref(false)
let bridgePollTimer: ReturnType<typeof setInterval> | null = null

async function refreshBridgeStatus(): Promise<void> {
  try {
    bridgeStatus.value = await fetchBridgeStatus()
    bridgeUnavailable.value = false
  } catch {
    // Network / 5xx — show "unavailable", never a stale or fake state.
    bridgeStatus.value = null
    bridgeUnavailable.value = true
  }
}

onMounted(() => {
  void refreshBridgeStatus()
  bridgePollTimer = setInterval(() => void refreshBridgeStatus(), 2000)
})
onBeforeUnmount(() => {
  if (bridgePollTimer !== null) {
    clearInterval(bridgePollTimer)
    bridgePollTimer = null
  }
})
</script>

<template>
  <main class="relative mx-auto max-w-7xl space-y-6 p-6 pb-12">
    <header class="flex items-end justify-between">
      <div>
        <h1 class="text-2xl font-bold">{{ t('gcs.cockpitTitle') }}</h1>
        <p class="text-sm text-zinc-500">
          {{ t('gcs.cockpitSubtitle') }}
        </p>
      </div>
      <div class="flex items-center gap-3">
        <SoundIndicator />
        <button
          v-if="dominantSeverity === 'critical' && sound.profile === 'continuous' && !sound.acknowledged"
          type="button"
          class="rounded border border-amber-500 bg-amber-500/10 px-2 py-0.5 text-xs font-medium text-amber-600 hover:bg-amber-500/20"
          data-testid="sound-acknowledge-critical"
          @click="onAcknowledgeCritical"
        >
          {{ t('gcs.silenceAlarm') }}
        </button>
        <!--
          R5.14.13 — explicit connection-state chip for the WS stream.
          The cockpit operator must know when recommendations are not
          live (e.g. server restart, network drop). We surface every
          state of the 4-state machine: idle / connecting / open / closed.
        -->
        <span
          class="text-xs font-mono"
          :class="{
            'text-emerald-600': awarenessStore.connState === 'open',
            'text-amber-600':   awarenessStore.connState === 'connecting',
            'text-red-600':     awarenessStore.connState === 'closed' || awarenessStore.lastError,
            'text-zinc-500':    awarenessStore.connState === 'idle',
          }"
          data-testid="awareness-ws-status"
        >
          <template v-if="awarenessStore.connState === 'open'">
            {{ t('gcs.wsLive', { n: awarenessStore.lastTick }) }}
          </template>
          <template v-else-if="awarenessStore.connState === 'connecting'">
            {{ t('gcs.wsConnecting') }}
          </template>
          <template v-else-if="awarenessStore.connState === 'closed'">
            {{ t('gcs.wsDropped') }}
          </template>
          <template v-else>
            {{ t('gcs.wsIdle') }}
          </template>
          <template v-if="awarenessStore.lastError">
            {{ t('gcs.wsErr', { detail: awarenessStore.lastError.detail }) }}
          </template>
        </span>

        <!--
          J-R7.39.2 — bridge daemon health chip. Closes Rule #10/#16
          finding H2: GET /api/bridge/status now has a real operator
          consumer. Reads BridgeStatus fields only (Rule #36); shows an
          explicit "unavailable" when the fetch fails (Rule #13).
        -->
        <span
          class="text-xs font-mono"
          :class="{
            'text-emerald-600': bridgeStatus?.alive,
            'text-red-600':     bridgeUnavailable,
            'text-zinc-500':    !bridgeStatus?.alive && !bridgeUnavailable,
          }"
          data-testid="bridge-status"
        >
          <template v-if="bridgeUnavailable">
            {{ t('gcs.bridgeUnavailable') }}
          </template>
          <template v-else-if="bridgeStatus?.alive">
            {{ t('gcs.bridgeLive', { n: bridgeStatus.tick_count, wd: bridgeStatus.watchdog_tripped ? 'TRIP' : 'ok' }) }}
          </template>
          <template v-else>
            {{ t('gcs.bridgeStopped') }}
          </template>
        </span>
      </div>
    </header>

    <!-- J-R5.14.8 sonification controls (operator opt-in) -->
    <SoundProfileToggle size="compact" />

    <!-- Demo controls (production: replace with telemetry stream) -->
    <section
      class="rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
      :aria-label="t('gcs.demoControlsAria')"
    >
      <h2 class="mb-3 text-sm font-semibold uppercase tracking-wide text-zinc-500">
        {{ t('gcs.liveStateDemo') }}
      </h2>
      <div class="grid grid-cols-2 gap-4 md:grid-cols-4">
        <label class="text-xs">
          <span class="block text-zinc-500">{{ t('gcs.altitudeKm') }}</span>
          <input
            v-model.number="altitudeKm" type="range" min="0" max="120" step="1"
            class="w-full"
          />
          <span class="font-mono">{{ altitudeKm }} km</span>
        </label>
        <label class="text-xs">
          <span class="block text-zinc-500">{{ t('gcs.mach') }}</span>
          <input
            v-model.number="machRef" type="range" min="0" max="12" step="0.1"
            class="w-full"
          />
          <span class="font-mono">{{ machRef.toFixed(1) }}</span>
        </label>
        <label class="text-xs">
          <span class="block text-zinc-500">{{ t('gcs.fuelPct') }}</span>
          <input
            v-model.number="fuelPct" type="range" min="0" max="100" step="1"
            class="w-full"
          />
          <span class="font-mono">{{ fuelPct }}%</span>
        </label>
        <label class="text-xs">
          <span class="block text-zinc-500">{{ t('gcs.lateralG') }}</span>
          <input
            v-model.number="accelG" type="range" min="0" max="20" step="0.5"
            class="w-full"
          />
          <span class="font-mono">{{ accelG }} g</span>
        </label>

        <label class="text-xs">
          <span class="block text-zinc-500">{{ t('gcs.phase') }}</span>
          <select v-model="phase" class="w-full rounded border px-1 py-0.5">
            <option value="boost">boost</option>
            <option value="coast">coast</option>
            <option value="descent">descent</option>
          </select>
        </label>
        <label class="flex items-center gap-2 text-xs">
          <input v-model="geofence" type="checkbox" />
          {{ t('gcs.geofenceBreach') }}
        </label>
        <label class="flex items-center gap-2 text-xs">
          <input v-model="backup" type="checkbox" />
          {{ t('gcs.backupAvailable') }}
        </label>
      </div>
    </section>

    <!-- Main grid -->
    <div class="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <RecommendationsList
        :recommendations="awarenessStore.recommendations"
        :loading="!awarenessStore.isLive"
        :on-action="onAction"
      />
      <ImpactPredictionMap
        :impact="awareness.impact.value"
        :target="target"
      />
    </div>

    <GlanceableStatusBar
      :severity="dominantSeverity"
      edge="bottom"
    />
  </main>
</template>
