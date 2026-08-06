/**
 * Sound store — operator audio cues (DESIGN_VISION §10.1.10 Phase D).
 *
 * Plays short WebAudio tones for the events that matter on a live
 * range: launch, critical anomaly, link loss, and success. We deliberately
 * avoid sample files — every cue is a 100–400 ms synthesised envelope
 * so the bundle stays empty of binary assets and the cues can't be
 * blocked by an over-eager corporate SCM.
 *
 * Browsers require a user gesture before audio can start. The first
 * `play(...)` call lazily creates the AudioContext and resumes it; if
 * the gesture hasn't happened yet the call is silently dropped.
 *
 * Mute is persisted to localStorage so it survives reloads.
 *
 * ───────────────────────────────────────────────────────────────────
 * J-R5.14.8 — Sonification profiles (Helsing-inspired cockpit).
 *
 * Layered on top of the event-based ``play(cue)`` API: a continuous
 * scheduler drives subtle audio cues based on the dominant mission
 * severity coming out of ``useMissionAwareness``. Four profiles are
 * exposed so each operator can pick their tolerance:
 *
 *   silent      no cues, ever (default)
 *   tick        1 Hz subtle heartbeat ("system alive"), accelerated at
 *               warning / critical
 *   beep        silent at nominal/info, slow beep at warning, fast
 *               beep at critical
 *   continuous  silent at nominal/info, slow beep at warning,
 *               sustained tone at critical until ``acknowledge()``
 *
 * Visibility, mute, and the (profile, severity) pair are the only
 * inputs the scheduler reads. No wav assets, no third-party libs,
 * no copyrighted material — everything is generated on the fly.
 *
 * @req SR-UX-053, SR-UX-055
 */
import { defineStore } from "pinia";
import { computed, ref, watch, type Ref, type WatchStopHandle } from "vue";

const STORAGE_KEY = "jihad.sound.muted.v1";
const PROFILE_KEY = "jihad.sound.profile.v1";

export type SoundCue =
  | "launch"
  | "anomaly"
  | "critical"
  | "linkLoss"
  | "success";

/** All four profiles — kept as a const tuple so consumers can iterate. */
export const SOUND_PROFILES = ["silent", "tick", "beep", "continuous"] as const;
export type SoundProfile = (typeof SOUND_PROFILES)[number];

/** Severity feed from ``useMissionAwareness`` (mirrors awareness.Severity). */
export type SoundSeverity = "critical" | "warning" | "info" | null;

type SeverityKey = "nominal" | "info" | "warning" | "critical";
function severityKey(s: SoundSeverity): SeverityKey {
  return s === null ? "nominal" : s;
}

/** Symbolic cue names produced by the profile table. */
type ProfileCueName = "tick" | "beep_low" | "beep_high" | "sustain" | "none";

interface CueSchedule {
  readonly cue: ProfileCueName;
  /** Re-fire interval in ms. ``0`` for sustain or ``none``. */
  readonly cadenceMs: number;
}

/**
 * The single source of truth for ``what plays when``. Reading this
 * table is the cheapest way to understand the feature — every
 * other helper just looks the row up.
 */
export const PROFILE_TABLE: Record<
  SoundProfile,
  Record<SeverityKey, CueSchedule>
> = {
  silent: {
    nominal: { cue: "none", cadenceMs: 0 },
    info: { cue: "none", cadenceMs: 0 },
    warning: { cue: "none", cadenceMs: 0 },
    critical: { cue: "none", cadenceMs: 0 },
  },
  tick: {
    nominal: { cue: "tick", cadenceMs: 1000 },
    info: { cue: "tick", cadenceMs: 1000 },
    warning: { cue: "tick", cadenceMs: 700 },
    critical: { cue: "tick", cadenceMs: 500 },
  },
  beep: {
    nominal: { cue: "none", cadenceMs: 0 },
    info: { cue: "none", cadenceMs: 0 },
    warning: { cue: "beep_low", cadenceMs: 1500 },
    critical: { cue: "beep_high", cadenceMs: 600 },
  },
  continuous: {
    nominal: { cue: "none", cadenceMs: 0 },
    info: { cue: "none", cadenceMs: 0 },
    warning: { cue: "beep_low", cadenceMs: 1500 },
    critical: { cue: "sustain", cadenceMs: 0 },
  },
};

function isSoundProfile(v: unknown): v is SoundProfile {
  return (
    typeof v === "string" && (SOUND_PROFILES as readonly string[]).includes(v)
  );
}

interface ToneSpec {
  freq: number;
  durMs: number;
  type?: OscillatorType;
  gain?: number;
}

// One spec per cue — a sequence is just an array of tones played
// back-to-back. The shape is deliberately minimal so future tweaks
// stay legible (no envelopes, no multi-osc layering).
const CUES: Record<SoundCue, ToneSpec[]> = {
  // Bright rising chime — celebratory but not noisy.
  launch: [
    { freq: 660, durMs: 110 },
    { freq: 880, durMs: 140 },
    { freq: 1320, durMs: 200 },
  ],
  // Single warning blip.
  anomaly: [
    { freq: 880, durMs: 90, type: "square", gain: 0.14 },
    { freq: 0, durMs: 70 },
    { freq: 880, durMs: 90, type: "square", gain: 0.14 },
  ],
  // Three urgent pulses — used for "critical" anomalies.
  critical: [
    { freq: 1100, durMs: 110, type: "square", gain: 0.2 },
    { freq: 0, durMs: 70 },
    { freq: 1100, durMs: 110, type: "square", gain: 0.2 },
    { freq: 0, durMs: 70 },
    { freq: 1100, durMs: 110, type: "square", gain: 0.2 },
  ],
  // Soft sustained tone — link gone.
  linkLoss: [{ freq: 220, durMs: 320, type: "sawtooth", gain: 0.1 }],
  // Quiet confirmation tick.
  success: [{ freq: 1320, durMs: 70, gain: 0.12 }],
};

/** Tone specs for the discrete profile cues (one tone, no sequence). */
const PROFILE_TONES: Record<"tick" | "beep_low" | "beep_high", ToneSpec> = {
  tick: { freq: 880, durMs: 50, type: "sine", gain: 0.06 },
  beep_low: { freq: 660, durMs: 200, type: "square", gain: 0.16 },
  beep_high: { freq: 880, durMs: 200, type: "square", gain: 0.2 },
};

/** Sustain (continuous emergency tone) parameters. */
const SUSTAIN_FREQ_HZ = 1100;
const SUSTAIN_GAIN = 0.18;

export const useSoundStore = defineStore("sound", () => {
  const muted = ref<boolean>(loadMuted());
  const profile = ref<SoundProfile>(loadProfile());
  const severity = ref<SoundSeverity>(null);
  /**
   * When ``true`` the *continuous* profile suppresses the sustained
   * critical tone until ``severity`` next changes (operator pressed
   * "acknowledge"). Auto-clears whenever ``severity`` exits critical.
   */
  const acknowledged = ref<boolean>(false);

  /** True when the document is hidden — scheduler stays silent. */
  const documentHidden = ref<boolean>(
    typeof document !== "undefined" && document.hidden === true,
  );

  /** Test/observability counters — purely diagnostic, no behavioural impact. */
  const profileCueCount = ref(0);
  const sustainStartCount = ref(0);
  const sustainStopCount = ref(0);

  const supported = computed(
    () => typeof window !== "undefined" && "AudioContext" in window,
  );
  let ctx: AudioContext | null = null;

  function loadMuted(): boolean {
    if (typeof window === "undefined") return false;
    return window.localStorage.getItem(STORAGE_KEY) === "1";
  }
  function persistMuted(v: boolean) {
    if (typeof window === "undefined") return;
    window.localStorage.setItem(STORAGE_KEY, v ? "1" : "0");
  }
  function setMuted(v: boolean) {
    muted.value = v;
    persistMuted(v);
  }
  function toggleMuted() {
    setMuted(!muted.value);
  }

  function loadProfile(): SoundProfile {
    if (typeof window === "undefined") return "silent";
    const raw = window.localStorage.getItem(PROFILE_KEY);
    return isSoundProfile(raw) ? raw : "silent";
  }
  function persistProfile(p: SoundProfile) {
    if (typeof window === "undefined") return;
    window.localStorage.setItem(PROFILE_KEY, p);
  }
  function setProfile(p: SoundProfile) {
    if (!isSoundProfile(p)) return;
    if (profile.value === p) return;
    profile.value = p;
    persistProfile(p);
  }
  function setSeverity(s: SoundSeverity) {
    severity.value = s;
  }
  function acknowledge() {
    if (severity.value === "critical") {
      acknowledged.value = true;
    }
  }

  async function ensureCtx(): Promise<AudioContext | null> {
    if (!supported.value) return null;
    if (!ctx) {
      try {
        ctx = new AudioContext();
      } catch {
        return null;
      }
    }
    if (ctx.state === "suspended") {
      try {
        await ctx.resume();
      } catch {
        // Likely no user gesture yet — caller will fall through silently.
        return null;
      }
    }
    return ctx;
  }

  /**
   * Play a single tone. Resolves after the tone has finished so callers
   * that want to chain (`await play(...)` then schedule the next) can do
   * so without juggling timers.
   */
  async function playTone(spec: ToneSpec): Promise<void> {
    const ac = await ensureCtx();
    if (!ac) return;
    const start = ac.currentTime;
    const dur = spec.durMs / 1000;
    if (spec.freq <= 0) {
      // Silent gap (used to space out repeated pulses).
      return new Promise((resolve) => setTimeout(resolve, spec.durMs));
    }
    const osc = ac.createOscillator();
    const gain = ac.createGain();
    osc.type = spec.type ?? "sine";
    osc.frequency.setValueAtTime(spec.freq, start);
    // Tiny ASR envelope to avoid clicks at the edges.
    const peak = spec.gain ?? 0.16;
    gain.gain.setValueAtTime(0, start);
    gain.gain.linearRampToValueAtTime(peak, start + 0.012);
    gain.gain.linearRampToValueAtTime(peak, start + dur - 0.018);
    gain.gain.linearRampToValueAtTime(0, start + dur);
    osc.connect(gain).connect(ac.destination);
    osc.start(start);
    osc.stop(start + dur + 0.02);
    return new Promise((resolve) => setTimeout(resolve, spec.durMs));
  }

  /**
   * Play a named cue. No-op if muted, unsupported, or before the first
   * user gesture; never throws.
   */
  async function play(cue: SoundCue): Promise<void> {
    if (muted.value) return;
    const seq = CUES[cue];
    if (!seq) return;
    for (const tone of seq) {
      await playTone(tone);
    }
  }

  // ───────────────────────────────────────────────────────────────
  // Profile scheduler (J-R5.14.8)
  // ───────────────────────────────────────────────────────────────

  /** What the scheduler should be doing right now, given current state. */
  function effectiveCue(): ProfileCueName {
    if (!supported.value) return "none";
    if (muted.value) return "none";
    if (documentHidden.value) return "none";
    if (profile.value === "silent") return "none";
    // continuous profile: critical sustain is suppressed once acknowledged,
    // but warning/info beeps continue regardless.
    const row = PROFILE_TABLE[profile.value][severityKey(severity.value)];
    if (
      row.cue === "sustain" &&
      profile.value === "continuous" &&
      acknowledged.value
    ) {
      return "none";
    }
    return row.cue;
  }

  function effectiveCadenceMs(): number {
    return PROFILE_TABLE[profile.value][severityKey(severity.value)].cadenceMs;
  }

  /** ``true`` whenever the scheduler is producing audible output. */
  const isAlarming = computed(() => effectiveCue() !== "none");

  /**
   * ``true`` when the operator should see a "sound on" badge — exposed
   * to a11y indicators (deaf operators must have a visual cue that the
   * audio channel is in use, per acceptance criterion 5.8.4).
   */
  const enabled = computed(
    () => profile.value !== "silent" && !muted.value && supported.value,
  );

  let scheduleTimer: ReturnType<typeof setInterval> | null = null;
  let sustainOsc: OscillatorNode | null = null;
  let sustainGain: GainNode | null = null;
  let sustainStarting = false;

  function clearSchedule() {
    if (scheduleTimer !== null) {
      clearInterval(scheduleTimer);
      scheduleTimer = null;
    }
  }

  function stopSustain() {
    if (sustainOsc !== null) {
      try {
        sustainOsc.stop();
      } catch {
        /* already stopped */
      }
      try {
        sustainOsc.disconnect();
      } catch {
        /* idem */
      }
      sustainOsc = null;
      sustainStopCount.value++;
    }
    if (sustainGain !== null) {
      try {
        sustainGain.disconnect();
      } catch {
        /* idem */
      }
      sustainGain = null;
    }
  }

  async function startSustain() {
    if (sustainOsc !== null || sustainStarting) return;
    sustainStarting = true;
    try {
      const ac = await ensureCtx();
      if (!ac) return;
      // Re-check intent: state may have flipped while we awaited the
      // user-gesture promise.
      if (effectiveCue() !== "sustain") return;
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = "square";
      osc.frequency.setValueAtTime(SUSTAIN_FREQ_HZ, ac.currentTime);
      gain.gain.setValueAtTime(SUSTAIN_GAIN, ac.currentTime);
      osc.connect(gain).connect(ac.destination);
      osc.start();
      sustainOsc = osc;
      sustainGain = gain;
      sustainStartCount.value++;
    } finally {
      sustainStarting = false;
    }
  }

  /**
   * Play a single discrete cue. Increments ``profileCueCount`` *before*
   * the await so tests can observe the schedule without juggling
   * microtasks.
   */
  async function playProfileCue(
    cue: "tick" | "beep_low" | "beep_high",
  ): Promise<void> {
    profileCueCount.value++;
    await playTone(PROFILE_TONES[cue]);
  }

  /**
   * Reconcile the running scheduler / sustain oscillator with the
   * current ``effectiveCue()``. Idempotent — safe to call from any
   * watcher.
   */
  function reschedule() {
    const cue = effectiveCue();

    if (cue !== "sustain") {
      stopSustain();
    }

    if (cue === "none") {
      clearSchedule();
      return;
    }

    if (cue === "sustain") {
      clearSchedule();
      void startSustain();
      return;
    }

    // Discrete repeating cue: fire immediately + arm interval.
    clearSchedule();
    void playProfileCue(cue);
    const cad = effectiveCadenceMs();
    if (cad > 0) {
      scheduleTimer = setInterval(() => {
        const c = effectiveCue();
        if (c === "none" || c === "sustain") {
          // Severity / profile flipped between ticks — let the watcher
          // re-arm us with the right cadence.
          reschedule();
          return;
        }
        void playProfileCue(c);
      }, cad);
    }
  }

  // Auto-clear acknowledgement when severity exits critical so the
  // next critical genuinely re-alarms. ``flush: 'sync'`` keeps the
  // observable invariants synchronous from the caller's perspective
  // (tests + UI both rely on this).
  watch(
    severity,
    (next, prev) => {
      if (prev === "critical" && next !== "critical") {
        acknowledged.value = false;
      }
    },
    { flush: "sync" },
  );

  // Reconcile the scheduler whenever any input changes.
  watch(
    [profile, severity, acknowledged, muted, documentHidden],
    () => {
      reschedule();
    },
    { immediate: true, flush: "sync" },
  );

  // ── Page visibility wiring ────────────────────────────────────

  function onVisibilityChange() {
    documentHidden.value =
      typeof document !== "undefined" && document.hidden === true;
  }

  if (
    typeof document !== "undefined" &&
    typeof document.addEventListener === "function"
  ) {
    document.addEventListener("visibilitychange", onVisibilityChange);
  }

  /**
   * Bind a reactive severity source (typically
   * ``useMissionAwareness().dominantSeverity``) into this store.
   * Returns the watch-stop handle so callers can unbind on unmount.
   */
  function bindSeverity(source: Ref<SoundSeverity>): WatchStopHandle {
    return watch(
      source,
      (next) => {
        setSeverity(next);
      },
      { immediate: true },
    );
  }

  /**
   * Tear down timers + sustain oscillator. Mostly useful in tests so
   * a stale store from a previous ``createPinia()`` doesn't keep
   * scheduling against fresh fake timers.
   */
  function _disposeForTests() {
    clearSchedule();
    stopSustain();
    if (
      typeof document !== "undefined" &&
      typeof document.removeEventListener === "function"
    ) {
      document.removeEventListener("visibilitychange", onVisibilityChange);
    }
  }

  return {
    // existing public API
    muted,
    supported,
    setMuted,
    toggleMuted,
    play,
    // profile system (J-R5.14.8)
    profile,
    severity,
    acknowledged,
    enabled,
    isAlarming,
    documentHidden,
    profileCueCount,
    sustainStartCount,
    sustainStopCount,
    setProfile,
    setSeverity,
    acknowledge,
    bindSeverity,
    _disposeForTests,
  };
});
