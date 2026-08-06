/**
 * R5.13 — `useArchiveReplay` composable.
 *
 * Drives the post-mortem timeline scrubber:
 *
 *   1. Loads every record from `GET /api/mcap/{id}/messages`.
 *   2. Splits records into channels + messages (sorted by time).
 *   3. Exposes a reactive `cursor_ns` plus per-channel "latest message
 *      whose publish_time_ns ≤ cursor".
 *   4. Provides play/pause/seek with configurable rate (1×/2×/4×/0.5×).
 *
 * The replay is purely local once the archive is loaded — no further
 * server calls. This keeps the scrubber feeling instant.
 */
import {
  computed,
  onUnmounted,
  ref,
  type ComputedRef,
  type Ref,
} from 'vue'

import {
  fetchAllRecords,
  extractHeader,
  extractMessages,
  indexChannels,
  type ArchiveChannelRecord,
  type ArchiveHeader,
  type ArchiveMessageRecord,
  type ArchiveRecord,
} from '../api/mcap'

export interface UseArchiveReplayOptions {
  /** Wall-clock interval used to advance the cursor while playing. Default 50 ms. */
  tickMs?: number
  /** Auto-load the archive if `archiveId` is non-null. Default true. */
  autoLoad?: boolean
}

export interface UseArchiveReplay {
  // ---- archive metadata ------------------------------------------------
  header: Ref<ArchiveHeader | null>
  channels: Ref<Record<number, ArchiveChannelRecord>>
  topics: ComputedRef<string[]>

  // ---- record stores ---------------------------------------------------
  messages: Ref<ArchiveMessageRecord[]>
  isLoading: Ref<boolean>
  loadError: Ref<string | null>

  // ---- cursor + playback ----------------------------------------------
  cursorNs: Ref<number>
  startNs: ComputedRef<number>
  endNs: ComputedRef<number>
  playbackRate: Ref<number>
  isPlaying: Ref<boolean>
  progress: ComputedRef<number>

  /** Latest message per channel at `cursor_ns`. */
  latestByChannel: ComputedRef<Record<number, ArchiveMessageRecord | null>>
  /** Latest message per topic name. */
  latestByTopic: ComputedRef<Record<string, ArchiveMessageRecord | null>>

  // ---- actions ---------------------------------------------------------
  load: (archiveId: string) => Promise<void>
  reset: () => void
  play: () => void
  pause: () => void
  togglePlay: () => void
  seekNs: (ns: number) => void
  /** Seek by fraction of the timeline ∈ [0,1]. */
  seekFraction: (fraction: number) => void
  setRate: (rate: number) => void
}

export function useArchiveReplay(
  archiveId: Ref<string | null> | string | null = null,
  options: UseArchiveReplayOptions = {},
): UseArchiveReplay {
  const { tickMs = 50, autoLoad = true } = options

  const header = ref<ArchiveHeader | null>(null)
  const channels = ref<Record<number, ArchiveChannelRecord>>({})
  const messages = ref<ArchiveMessageRecord[]>([])
  const isLoading = ref(false)
  const loadError = ref<string | null>(null)

  const cursorNs = ref(0)
  const playbackRate = ref(1.0)
  const isPlaying = ref(false)

  const startNs = computed(() =>
    messages.value.length > 0 ? messages.value[0].publish_time_ns : 0,
  )
  const endNs = computed(() =>
    messages.value.length > 0
      ? messages.value[messages.value.length - 1].publish_time_ns
      : 0,
  )
  const progress = computed(() => {
    const span = endNs.value - startNs.value
    if (span <= 0) return 0
    return (cursorNs.value - startNs.value) / span
  })

  const topics = computed<string[]>(() => {
    const set = new Set<string>()
    for (const ch of Object.values(channels.value)) set.add(ch.topic)
    return Array.from(set).sort()
  })

  /**
   * Walk messages once + return one map keyed by channel_id of the
   * **latest** message whose publish_time_ns ≤ cursor.  Vue's
   * computed-cache means we only re-run when cursor or messages change.
   *
   * For typical archives (≤ 100k messages, ≤ 50 channels) this is a
   * sub-millisecond pass. A binary-search variant is overkill at this
   * scale.
   */
  const latestByChannel = computed<
    Record<number, ArchiveMessageRecord | null>
  >(() => {
    const out: Record<number, ArchiveMessageRecord | null> = {}
    for (const ch of Object.values(channels.value)) {
      out[ch.channel_id] = null
    }
    const cur = cursorNs.value
    for (const msg of messages.value) {
      if (msg.publish_time_ns > cur) break
      out[msg.channel_id] = msg
    }
    return out
  })

  const latestByTopic = computed<Record<string, ArchiveMessageRecord | null>>(
    () => {
      const out: Record<string, ArchiveMessageRecord | null> = {}
      for (const [chIdStr, msg] of Object.entries(latestByChannel.value)) {
        const ch = channels.value[Number(chIdStr)]
        if (ch) out[ch.topic] = msg
      }
      return out
    },
  )

  // ---- timer ----------------------------------------------------------

  let timer: ReturnType<typeof setInterval> | null = null

  function play(): void {
    if (timer !== null) return
    if (cursorNs.value >= endNs.value) cursorNs.value = startNs.value
    isPlaying.value = true
    timer = setInterval(_tick, tickMs)
  }

  function pause(): void {
    if (timer === null) return
    clearInterval(timer)
    timer = null
    isPlaying.value = false
  }

  function togglePlay(): void {
    if (isPlaying.value) pause()
    else play()
  }

  function _tick(): void {
    const advance_ns = Math.round(tickMs * 1e6 * playbackRate.value)
    const next = cursorNs.value + advance_ns
    if (next >= endNs.value) {
      cursorNs.value = endNs.value
      pause()
      return
    }
    cursorNs.value = next
  }

  function seekNs(ns: number): void {
    if (messages.value.length === 0) {
      cursorNs.value = 0
      return
    }
    cursorNs.value = Math.max(startNs.value, Math.min(endNs.value, ns))
  }

  function seekFraction(fraction: number): void {
    const f = Math.max(0, Math.min(1, fraction))
    seekNs(startNs.value + f * (endNs.value - startNs.value))
  }

  function setRate(rate: number): void {
    if (rate <= 0) return
    playbackRate.value = rate
  }

  // ---- loading --------------------------------------------------------

  async function load(id: string): Promise<void> {
    pause()
    isLoading.value = true
    loadError.value = null
    try {
      const records: ArchiveRecord[] = await fetchAllRecords(id)
      header.value = extractHeader(records)
      channels.value = indexChannels(records)
      messages.value = extractMessages(records)
      cursorNs.value = startNs.value
    } catch (err) {
      loadError.value = (err as Error).message ?? 'failed to load archive'
    } finally {
      isLoading.value = false
    }
  }

  function reset(): void {
    pause()
    header.value = null
    channels.value = {}
    messages.value = []
    cursorNs.value = 0
    loadError.value = null
  }

  if (autoLoad) {
    if (typeof archiveId === 'string' && archiveId) {
      void load(archiveId)
    } else if (
      archiveId !== null &&
      typeof archiveId === 'object' &&
      'value' in archiveId &&
      archiveId.value
    ) {
      void load(archiveId.value)
    }
  }

  onUnmounted(() => pause())

  return {
    header,
    channels,
    topics,
    messages,
    isLoading,
    loadError,
    cursorNs,
    startNs,
    endNs,
    playbackRate,
    isPlaying,
    progress,
    latestByChannel,
    latestByTopic,
    load,
    reset,
    play,
    pause,
    togglePlay,
    seekNs,
    seekFraction,
    setRate,
  }
}
