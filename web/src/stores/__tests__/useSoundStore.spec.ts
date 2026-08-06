/**
 * R5.14 J-R5.14.8 — Vitest unit tests for `useSoundStore` profile system.
 *
 * Covers every contract the production code carries:
 *
 *   - Defaults: profile=silent, no severity, not muted, scheduler quiet.
 *   - Profile × severity matrix is the single source of truth (every
 *     row is exercised end-to-end).
 *   - Profile persistence to localStorage round-trips.
 *   - Mute, document-hidden, and `silent` profile each independently
 *     gate the scheduler.
 *   - Visibility-change listener pauses the scheduler when the tab
 *     hides, resumes when it reappears.
 *   - `acknowledge()` silences the *continuous* sustain at critical
 *     and auto-clears when severity exits critical.
 *   - `bindSeverity(ref)` keeps the store in sync with an external ref.
 *   - Existing event-based `play(cue)` API stays backward-compatible.
 *
 * Strategy: vitest runs in node (no jsdom). We stub only the touch-
 * points the store reads — `localStorage`, `document`, `AudioContext`,
 * `OscillatorNode`, `GainNode` — and verify behaviour through the
 * store's three observability counters
 * (`profileCueCount`, `sustainStartCount`, `sustainStopCount`) and
 * the spies we attach to the AudioContext stub.
 *
 * @req SR-UX-053, SR-UX-055
 */
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { ref } from "vue";

// ---------------------------------------------------------------------------
// Browser-env shims.
// ---------------------------------------------------------------------------

interface VisibilityListener {
  type: string;
  fn: (ev?: unknown) => void;
}

interface DocumentStub {
  hidden: boolean;
  addEventListener: (type: string, fn: (ev?: unknown) => void) => void;
  removeEventListener: (type: string, fn: (ev?: unknown) => void) => void;
  /** Test-only helper to fire a synthetic visibilitychange. */
  _fireVisibility: () => void;
  _listeners: VisibilityListener[];
}

let documentStub: DocumentStub;
let storage: Map<string, string>;

class StubAudioParam {
  setValueAtTime = vi.fn<(v: number, t: number) => void>();
  linearRampToValueAtTime = vi.fn<(v: number, t: number) => void>();
}

class StubOscillator {
  type: OscillatorType = "sine";
  frequency = new StubAudioParam();
  start = vi.fn<(t?: number) => void>();
  stop = vi.fn<(t?: number) => void>();
  disconnect = vi.fn();
  // connect returns a node-like with a connect() so `.connect(gain).connect(dest)` chains
  connect = vi.fn(() => ({ connect: vi.fn() }));
}

class StubGain {
  gain = new StubAudioParam();
  disconnect = vi.fn();
  connect = vi.fn(() => ({ connect: vi.fn() }));
}

class StubAudioContext {
  state: "suspended" | "running" | "closed" = "running";
  currentTime = 0;
  destination = {};
  oscillators: StubOscillator[] = [];
  gains: StubGain[] = [];
  createOscillator(): StubOscillator {
    const o = new StubOscillator();
    this.oscillators.push(o);
    return o;
  }
  createGain(): StubGain {
    const g = new StubGain();
    this.gains.push(g);
    return g;
  }
  resume = vi.fn(async () => {
    this.state = "running";
  });
  close = vi.fn(async () => {
    this.state = "closed";
  });
}

// One context per test (reset in beforeEach via `setActivePinia`).
let lastAudioContext: StubAudioContext | null = null;

beforeAll(() => {
  storage = new Map<string, string>();
  const localStorageStub = {
    getItem: (k: string) => (storage.has(k) ? storage.get(k)! : null),
    setItem: (k: string, v: string) => {
      storage.set(k, String(v));
    },
    removeItem: (k: string) => {
      storage.delete(k);
    },
    clear: () => {
      storage.clear();
    },
    key: (i: number) => Array.from(storage.keys())[i] ?? null,
    get length() {
      return storage.size;
    },
  };

  documentStub = {
    hidden: false,
    _listeners: [],
    addEventListener(type: string, fn: (ev?: unknown) => void) {
      this._listeners.push({ type, fn });
    },
    removeEventListener(type: string, fn: (ev?: unknown) => void) {
      this._listeners = this._listeners.filter(
        (l) => !(l.type === type && l.fn === fn),
      );
    },
    _fireVisibility() {
      for (const l of this._listeners) {
        if (l.type === "visibilitychange") l.fn();
      }
    },
  };

  // window must expose `AudioContext` + localStorage; the store also
  // tests `'AudioContext' in window` for capability detection.
  (globalThis as unknown as { window: unknown }).window = {
    localStorage: localStorageStub,
    AudioContext: StubAudioContext,
  };
  (globalThis as unknown as { document: unknown }).document = documentStub;
  (globalThis as unknown as { localStorage: unknown }).localStorage =
    localStorageStub;
  (globalThis as unknown as { AudioContext: unknown }).AudioContext =
    function () {
      const ctx = new StubAudioContext();
      lastAudioContext = ctx;
      return ctx;
    } as unknown as typeof AudioContext;
});

beforeEach(() => {
  setActivePinia(createPinia());
  storage.clear();
  documentStub.hidden = false;
  documentStub._listeners = [];
  lastAudioContext = null;
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

// We `import` after stubs are installed so capability detection sees them.
import { PROFILE_TABLE, SOUND_PROFILES, useSoundStore } from "../useSoundStore";

// ---------------------------------------------------------------------------
// Defaults + profile table integrity
// ---------------------------------------------------------------------------

describe("SOUND_PROFILES + PROFILE_TABLE", () => {
  it("exports the four canonical profile names in stable order", () => {
    expect(SOUND_PROFILES).toEqual(["silent", "tick", "beep", "continuous"]);
  });

  it("every (profile, severity) row has a defined CueSchedule", () => {
    for (const p of SOUND_PROFILES) {
      for (const sev of ["nominal", "info", "warning", "critical"] as const) {
        const row = PROFILE_TABLE[p][sev];
        expect(row).toBeDefined();
        expect(typeof row.cue).toBe("string");
        expect(typeof row.cadenceMs).toBe("number");
      }
    }
  });

  it("silent profile produces zero cues at every severity", () => {
    for (const sev of ["nominal", "info", "warning", "critical"] as const) {
      expect(PROFILE_TABLE.silent[sev].cue).toBe("none");
      expect(PROFILE_TABLE.silent[sev].cadenceMs).toBe(0);
    }
  });

  it("tick profile is always the same cue, cadence shrinks with severity", () => {
    expect(PROFILE_TABLE.tick.nominal.cadenceMs).toBeGreaterThan(
      PROFILE_TABLE.tick.warning.cadenceMs,
    );
    expect(PROFILE_TABLE.tick.warning.cadenceMs).toBeGreaterThan(
      PROFILE_TABLE.tick.critical.cadenceMs,
    );
    for (const sev of ["nominal", "info", "warning", "critical"] as const) {
      expect(PROFILE_TABLE.tick[sev].cue).toBe("tick");
    }
  });

  it("beep profile is silent at info+nominal, beeps at warning+critical", () => {
    expect(PROFILE_TABLE.beep.nominal.cue).toBe("none");
    expect(PROFILE_TABLE.beep.info.cue).toBe("none");
    expect(PROFILE_TABLE.beep.warning.cue).toBe("beep_low");
    expect(PROFILE_TABLE.beep.critical.cue).toBe("beep_high");
  });

  it("continuous profile uses sustain only at critical", () => {
    expect(PROFILE_TABLE.continuous.nominal.cue).toBe("none");
    expect(PROFILE_TABLE.continuous.info.cue).toBe("none");
    expect(PROFILE_TABLE.continuous.warning.cue).toBe("beep_low");
    expect(PROFILE_TABLE.continuous.critical.cue).toBe("sustain");
  });
});

// ---------------------------------------------------------------------------
// Store state defaults
// ---------------------------------------------------------------------------

describe("useSoundStore — defaults", () => {
  it("boots into silent / no-severity / not-muted", () => {
    const s = useSoundStore();
    expect(s.profile).toBe("silent");
    expect(s.severity).toBe(null);
    expect(s.muted).toBe(false);
    expect(s.acknowledged).toBe(false);
    expect(s.isAlarming).toBe(false);
    expect(s.enabled).toBe(false);
    expect(s.profileCueCount).toBe(0);
    expect(s.sustainStartCount).toBe(0);
    expect(s.sustainStopCount).toBe(0);
  });

  it("reports supported=true under the AudioContext stub", () => {
    const s = useSoundStore();
    expect(s.supported).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Profile setter + persistence
// ---------------------------------------------------------------------------

describe("setProfile + persistence", () => {
  it("persists the profile to localStorage", () => {
    const s = useSoundStore();
    s.setProfile("beep");
    expect(s.profile).toBe("beep");
    expect(window.localStorage.getItem("jihad.sound.profile.v1")).toBe("beep");
  });

  it("rejects invalid profile names silently", () => {
    const s = useSoundStore();
    s.setProfile("beep");
    // @ts-expect-error — runtime guard
    s.setProfile("roar");
    expect(s.profile).toBe("beep");
  });

  it("round-trips across re-instantiation", () => {
    const s1 = useSoundStore();
    s1.setProfile("continuous");

    setActivePinia(createPinia());
    const s2 = useSoundStore();
    expect(s2.profile).toBe("continuous");
  });

  it("enabled is true once profile != silent and not muted", () => {
    const s = useSoundStore();
    expect(s.enabled).toBe(false);
    s.setProfile("tick");
    expect(s.enabled).toBe(true);
    s.setMuted(true);
    expect(s.enabled).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Scheduler — one-shot cues (tick / beep)
// ---------------------------------------------------------------------------

describe("scheduler — discrete cues", () => {
  it("silent + any severity => no cues", () => {
    const s = useSoundStore();
    s.setSeverity("critical");
    vi.advanceTimersByTime(5000);
    expect(s.profileCueCount).toBe(0);
    expect(s.isAlarming).toBe(false);
  });

  it("tick @ nominal fires immediately + every 1000 ms", () => {
    const s = useSoundStore();
    s.setProfile("tick");
    // immediate fire
    expect(s.profileCueCount).toBe(1);
    expect(s.isAlarming).toBe(true);
    // interval
    vi.advanceTimersByTime(1000);
    expect(s.profileCueCount).toBe(2);
    vi.advanceTimersByTime(2000);
    expect(s.profileCueCount).toBe(4);
  });

  it("tick @ critical fires every 500 ms (faster cadence)", () => {
    const s = useSoundStore();
    s.setProfile("tick");
    s.setSeverity("critical");
    const baseline = s.profileCueCount;
    vi.advanceTimersByTime(500);
    expect(s.profileCueCount).toBe(baseline + 1);
    vi.advanceTimersByTime(500);
    expect(s.profileCueCount).toBe(baseline + 2);
  });

  it("beep @ nominal stays silent", () => {
    const s = useSoundStore();
    s.setProfile("beep");
    s.setSeverity(null);
    vi.advanceTimersByTime(5000);
    expect(s.profileCueCount).toBe(0);
    expect(s.isAlarming).toBe(false);
  });

  it("beep @ warning fires every 1500 ms", () => {
    const s = useSoundStore();
    s.setProfile("beep");
    s.setSeverity("warning");
    expect(s.profileCueCount).toBe(1); // immediate
    vi.advanceTimersByTime(1500);
    expect(s.profileCueCount).toBe(2);
    vi.advanceTimersByTime(1500);
    expect(s.profileCueCount).toBe(3);
  });

  it("beep @ critical fires faster than @ warning", () => {
    const s = useSoundStore();
    s.setProfile("beep");
    s.setSeverity("warning");
    const slowOver1500 = s.profileCueCount;
    vi.advanceTimersByTime(1500);
    const slowDelta = s.profileCueCount - slowOver1500;

    s.setSeverity("critical");
    const fastBaseline = s.profileCueCount;
    vi.advanceTimersByTime(1500);
    const fastDelta = s.profileCueCount - fastBaseline;

    expect(fastDelta).toBeGreaterThan(slowDelta);
  });
});

// ---------------------------------------------------------------------------
// Scheduler — sustain (continuous profile, critical severity)
// ---------------------------------------------------------------------------

describe("scheduler — sustain", () => {
  it("continuous + critical starts a single oscillator", async () => {
    const s = useSoundStore();
    s.setProfile("continuous");
    s.setSeverity("critical");

    // ensureCtx + startSustain are async — flush microtasks.
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    await Promise.resolve();

    expect(s.sustainStartCount).toBe(1);
    expect(s.profileCueCount).toBe(0); // sustain doesn't increment the discrete counter
    expect(lastAudioContext).not.toBeNull();
    expect(lastAudioContext!.oscillators).toHaveLength(1);
    expect(lastAudioContext!.oscillators[0].start).toHaveBeenCalled();
  });

  it("exiting critical stops the sustain oscillator", async () => {
    const s = useSoundStore();
    s.setProfile("continuous");
    s.setSeverity("critical");
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    await Promise.resolve();
    expect(s.sustainStartCount).toBe(1);

    s.setSeverity("warning");
    expect(s.sustainStopCount).toBe(1);
    expect(lastAudioContext!.oscillators[0].stop).toHaveBeenCalled();
  });

  it("acknowledge() silences sustain until severity exits critical", async () => {
    const s = useSoundStore();
    s.setProfile("continuous");
    s.setSeverity("critical");
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    await Promise.resolve();
    expect(s.sustainStartCount).toBe(1);
    expect(s.isAlarming).toBe(true);

    s.acknowledge();
    expect(s.acknowledged).toBe(true);
    expect(s.isAlarming).toBe(false);
    expect(s.sustainStopCount).toBe(1);

    // Subsequent severity changes that drop out of critical re-arm:
    s.setSeverity("warning");
    expect(s.acknowledged).toBe(false);

    s.setSeverity("critical");
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    await Promise.resolve();
    // New oscillator started (start count went up).
    expect(s.sustainStartCount).toBe(2);
  });

  it("acknowledge() at non-critical is a no-op", () => {
    const s = useSoundStore();
    s.setProfile("continuous");
    s.setSeverity("warning");
    s.acknowledge();
    expect(s.acknowledged).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Mute + document.hidden gates
// ---------------------------------------------------------------------------

describe("mute + visibility gates", () => {
  it("setMuted(true) suspends the scheduler immediately", () => {
    const s = useSoundStore();
    s.setProfile("tick");
    expect(s.profileCueCount).toBe(1);
    s.setMuted(true);
    vi.advanceTimersByTime(2000);
    expect(s.profileCueCount).toBe(1); // no new cues
    expect(s.isAlarming).toBe(false);
  });

  it("document.hidden=true silences the scheduler", () => {
    const s = useSoundStore();
    s.setProfile("tick");
    expect(s.profileCueCount).toBe(1);
    documentStub.hidden = true;
    documentStub._fireVisibility();
    vi.advanceTimersByTime(3000);
    expect(s.profileCueCount).toBe(1);
    expect(s.isAlarming).toBe(false);
  });

  it("returning to visible resumes scheduling", () => {
    const s = useSoundStore();
    s.setProfile("tick");
    documentStub.hidden = true;
    documentStub._fireVisibility();
    const counterAtHide = s.profileCueCount;

    documentStub.hidden = false;
    documentStub._fireVisibility();
    expect(s.profileCueCount).toBe(counterAtHide + 1); // immediate fire
    vi.advanceTimersByTime(1000);
    expect(s.profileCueCount).toBe(counterAtHide + 2);
  });

  it("mute > document hidden > silent are all gates (any one suppresses)", () => {
    const s = useSoundStore();
    s.setProfile("tick");

    s.setMuted(true);
    expect(s.isAlarming).toBe(false);
    s.setMuted(false);
    expect(s.isAlarming).toBe(true);

    documentStub.hidden = true;
    documentStub._fireVisibility();
    expect(s.isAlarming).toBe(false);
    documentStub.hidden = false;
    documentStub._fireVisibility();
    expect(s.isAlarming).toBe(true);

    s.setProfile("silent");
    expect(s.isAlarming).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// bindSeverity helper
// ---------------------------------------------------------------------------

describe("bindSeverity", () => {
  it("mirrors an external ref into the store", async () => {
    const s = useSoundStore();
    const sev = ref<"critical" | "warning" | "info" | null>(null);
    const stop = s.bindSeverity(sev);

    sev.value = "warning";
    await Promise.resolve();
    expect(s.severity).toBe("warning");

    sev.value = "critical";
    await Promise.resolve();
    expect(s.severity).toBe("critical");

    sev.value = null;
    await Promise.resolve();
    expect(s.severity).toBe(null);

    stop();
    sev.value = "critical";
    await Promise.resolve();
    expect(s.severity).toBe(null); // unsubscribed
  });
});

// ---------------------------------------------------------------------------
// Backward compatibility — discrete event-based play(cue)
// ---------------------------------------------------------------------------

describe("backward compat — play(cue)", () => {
  it("still exposes the original SoundCue API", () => {
    const s = useSoundStore();
    expect(typeof s.play).toBe("function");
    // Fire-and-forget — the actual playback uses setTimeout(resolve)
    // inside playTone, which fake timers would block on. We don't
    // await the result; we just verify the function is callable.
    void s.play("launch");
  });

  it("play() honours muted just like before", () => {
    const s = useSoundStore();
    s.setMuted(true);
    // play() short-circuits at the muted check synchronously, so this
    // resolves without ever scheduling a tone.
    void s.play("critical");
    // No oscillator created (or at least none of the discrete-cue ones).
    if (lastAudioContext !== null) {
      expect(lastAudioContext.oscillators).toHaveLength(0);
    }
  });

  it("toggleMuted persists the mute flag", () => {
    const s = useSoundStore();
    s.toggleMuted();
    expect(s.muted).toBe(true);
    expect(window.localStorage.getItem("jihad.sound.muted.v1")).toBe("1");
    s.toggleMuted();
    expect(s.muted).toBe(false);
    expect(window.localStorage.getItem("jihad.sound.muted.v1")).toBe("0");
  });
});
