/**
 * Flight store — owns the live view's reactive state for one flight.
 *
 * Holds:
 *   • the current `FlightDetail` (status, checklist, last telemetry, …)
 *   • a rolling buffer of telemetry samples (last 600 s @ 50 Hz = 30 k pts)
 *   • the WS link state (open / lost / reconnecting)
 *
 * `attach(flightId)` wires up `streamFlight()` and re-fetches the detail
 * snapshot on every reconnect.
 */
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import * as gcsApi from "@/api/gcs";
import { telemetrySourceOf } from "@/lib/telemetry-source";
import type {
  CalLoadResultFrame,
  ChecklistSchema,
  FlightDetail,
  FlightStatus,
  FlightSummary,
  GcsStreamHandle,
  TelemetryFrame,
  WsMessage,
} from "@/api/gcs";
import { useToastStore } from "./useToastStore";
import { useSoundStore } from "./useSoundStore";

const TELEMETRY_BUFFER_MAX = 30_000;
// Per DESIGN_VISION §10.1.10: a frame gap > 5s warns (yellow link),
// > 60s flips the operator UI into "recovering" mode automatically.
const LINK_STALE_WARN_MS = 5_000;
const LINK_STALE_RECOVERING_MS = 60_000;

export type LinkState = "idle" | "connecting" | "open" | "lost" | "closed";

export interface ActiveAnomaly {
  level: "warning" | "critical";
  detail: string;
  ts: number; // epoch ms when raised
  id: number; // monotonic counter so banner dismiss is deterministic
}

export const useFlightStore = defineStore("flight", () => {
  const detail = ref<FlightDetail | null>(null);
  const flights = ref<FlightSummary[]>([]);
  const telemetry = ref<TelemetryFrame[]>([]);
  // J-CAR Phase 1 (2026-06-27) — last CAL load result received from
  // the board via WS. Populated on cal_load_result frame receipt.
  const calLoadResult = ref<CalLoadResultFrame | null>(null);
  const linkState = ref<LinkState>("idle");
  const lastError = ref<string | null>(null);
  // J-17.1 — server-authoritative pre-launch schema. Cached at module
  // scope so every Pre-Flight view shares one fetch; the registry's
  // ``schema_version`` will surface here when we add multi-version
  // support, so navigating between flights doesn't refetch.
  const checklistSchema = ref<ChecklistSchema | null>(null);
  // Live timer used to drive `secondsSinceLastFrame` reactivity. Bumped
  // by `bumpClock()` (the live view ticks it every 100 ms) so we never
  // poll inside the store itself.
  const clockTick = ref(Date.now());
  const lastFrameAt = ref<number | null>(null);
  const currentAnomaly = ref<ActiveAnomaly | null>(null);
  let anomalyCounter = 0;

  let stream: GcsStreamHandle | null = null;
  // Invalidates slower GETs when the operator switches flights before a
  // previous attach completes. Without this guard, flight A could overwrite
  // flight B's identity and receipt after the switch.
  let attachmentGeneration = 0;

  const status = computed<FlightStatus | null>(
    () => detail.value?.status ?? null,
  );
  const phase = computed<string>(() => detail.value?.phase ?? "pre_launch");
  const isLive = computed(
    () => status.value === "flying" || status.value === "recovering",
  );

  // Server-authoritative telemetry provenance. Hardware is accepted only
  // from the explicit board transport; a legacy `mock=false` frame remains
  // unknown because that flag does not prove physical origin (Rule #36).
  const telemetrySource = computed(() => {
    if (!detail.value) return "idle";
    return telemetrySourceOf(detail.value.lastTelemetry);
  });

  const elapsedSec = computed(() => {
    const t0 = detail.value?.launchedAt;
    if (!t0) return 0;
    const ms = Date.now() - new Date(t0).getTime();
    return Math.max(0, ms / 1000);
  });

  // Seconds since the last telemetry frame; null if no frames yet. Used
  // by the link-status pill + AnomalyBanner to surface a stale stream.
  const secondsSinceLastFrame = computed<number | null>(() => {
    if (lastFrameAt.value === null) return null;
    return (clockTick.value - lastFrameAt.value) / 1000;
  });

  // Effective link health used by the status pill — combines the WS
  // socket state with the last-frame freshness so a "silent" socket
  // still degrades the visual.
  const linkHealth = computed<
    "open" | "stale" | "lost" | "connecting" | "idle"
  >(() => {
    if (linkState.value === "connecting") return "connecting";
    if (linkState.value === "lost" || linkState.value === "closed")
      return "lost";
    if (linkState.value === "idle") return "idle";
    if (
      isLive.value &&
      lastFrameAt.value !== null &&
      clockTick.value - lastFrameAt.value > LINK_STALE_WARN_MS
    )
      return "stale";
    return "open";
  });

  function bumpClock() {
    clockTick.value = Date.now();
  }

  function dismissAnomaly(id?: number) {
    if (id === undefined || currentAnomaly.value?.id === id) {
      currentAnomaly.value = null;
    }
  }

  function clearCalLoadResult() {
    calLoadResult.value = null;
  }

  // ── Library of recent flights (for /gcs list view) ──────────────────────
  async function refreshList() {
    try {
      flights.value = await gcsApi.listFlights({ limit: 100 });
    } catch (e: unknown) {
      lastError.value = (e as Error).message;
    }
  }

  // ── Single-flight subscription ──────────────────────────────────────────
  async function attach(flightId: string) {
    detach();
    const generation = attachmentGeneration;
    linkState.value = "connecting";
    telemetry.value = [];
    try {
      const snapshot = await gcsApi.getFlight(flightId);
      if (generation !== attachmentGeneration) return;
      detail.value = snapshot;
      calLoadResult.value = snapshot.calLoadResult ?? null;
    } catch (e: unknown) {
      if (generation !== attachmentGeneration) return;
      lastError.value = (e as Error).message;
      linkState.value = "closed";
      return;
    }

    stream = gcsApi.streamFlight(flightId, {
      onOpen: () => {
        if (generation !== attachmentGeneration) return;
        linkState.value = "open";
      },
      onClose: () => {
        if (generation !== attachmentGeneration) return;
        linkState.value = "lost";
      },
      onMessage(msg: WsMessage) {
        if (generation !== attachmentGeneration) return;
        handleMessage(msg);
      },
    });
  }

  function detach() {
    attachmentGeneration += 1;
    stream?.close();
    stream = null;
    linkState.value = "idle";
    detail.value = null;
    telemetry.value = [];
    calLoadResult.value = null;
  }

  function handleMessage(msg: WsMessage) {
    const toasts = useToastStore();
    const sounds = useSoundStore();
    switch (msg.type) {
      case "joined":
        detail.value = msg.flight;
        calLoadResult.value = msg.flight.calLoadResult ?? null;
        break;
      case "status":
        if (detail.value) {
          detail.value = { ...detail.value, status: msg.status };
        }
        if (msg.status === "flying") {
          toasts.success("Launched", `T-0 · by ${msg.by ?? "—"}`);
          void sounds.play("launch");
        } else if (msg.status === "armed") {
          toasts.info("Armed", `by ${msg.by ?? "—"}`);
          void sounds.play("success");
        }
        break;
      case "telemetry": {
        if (telemetry.value.length >= TELEMETRY_BUFFER_MAX) {
          telemetry.value.shift();
        }
        telemetry.value.push(msg.data);
        lastFrameAt.value = Date.now();
        if (detail.value) {
          detail.value = {
            ...detail.value,
            phase: msg.data.phase,
            lastTelemetry: msg.data,
            sampleCount: detail.value.sampleCount + 1,
          };
          }
        break;
        }
      case "command":
        toasts.info(`Command: ${msg.action}`, `by ${msg.by}`);
        break;
      case "cal_load_result":
        // J-CAR Phase 1 — vehicle-emitted CAL load result at boot.
        calLoadResult.value = msg.data;
        break;
      case "cal_load_result_invalidated":
        // A successful CAL write invalidates the proof emitted by the prior
        // boot. Keep live subscribers aligned with REST + joined snapshots.
        if (!detail.value || detail.value.flightId === msg.data.flight_id) {
          calLoadResult.value = null;
        }
        break;
      case "anomaly":
        anomalyCounter += 1;
        currentAnomaly.value = {
          level: msg.level,
          detail: msg.detail,
          ts: Date.now(),
          id: anomalyCounter,
        };
        if (msg.level === "critical") {
          toasts.error("Anomaly", msg.detail);
          void sounds.play("critical");
        } else {
          toasts.warning("Anomaly", msg.detail);
          void sounds.play("anomaly");
        }
        break;
      case "error":
        toasts.error("Stream error", msg.detail);
        break;
    }
  }

  // J-17.1 — fetch the canonical checklist schema once per session.
  // Subsequent calls short-circuit on the cached value so navigating
  // between flights doesn't re-hit the endpoint, but a forced refresh
  // is available for the post-Stage-8.5 case where the operator may
  // have just signed against a newer schema version.
  async function loadChecklistSchema(
    force = false,
  ): Promise<ChecklistSchema | null> {
    if (checklistSchema.value && !force) return checklistSchema.value;
    try {
      checklistSchema.value = await gcsApi.getChecklistSchema();
      return checklistSchema.value;
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      useToastStore().error(
        "Checklist schema unavailable",
        err.response?.data?.detail ?? "unknown",
      );
      return null;
    }
  }

  return {
    // state
    detail,
    flights,
    telemetry,
    linkState,
    lastError,
    lastFrameAt,
    currentAnomaly,
    checklistSchema,
    // computed
    status,
    phase,
    isLive,
    telemetrySource,
    elapsedSec,
    secondsSinceLastFrame,
    linkHealth,
    calLoadResult,
    // actions
    refreshList,
    attach,
    detach,
    loadChecklistSchema,
    bumpClock,
    dismissAnomaly,
    clearCalLoadResult,
  };
});

// Re-exported so views can reference the same thresholds (e.g. the
// recovery pane uses `LINK_STALE_RECOVERING_MS` to label its trigger).
export const LINK_THRESHOLDS = Object.freeze({
  warnMs: LINK_STALE_WARN_MS,
  recoveringMs: LINK_STALE_RECOVERING_MS,
});
