/**
 * MCAP archive → `TelemetryDataset` adapter for `J-GNC-LIVE-LAB.TELEM-REF`.
 *
 * --------------------------------------------------------------------------
 * The contract (Rule #1 + Rule #36 + Rule #14)
 * --------------------------------------------------------------------------
 *
 * MCAP archives written by `py_glue/m13_py/server/mcap_archive.py` are
 * generic — the `topic` + `data` payload are arbitrary by design (the
 * recorder is a transport, not a schema). To import an archive as a
 * GNC-Live-Lab reference trajectory, we lock the contract to ONE topic
 * + ONE payload shape:
 *
 *   * `topic === "/sim/state"` (declared on the archive's channel record)
 *   * `data` JSON object containing at minimum:
 *       `t`, `alt`, `speed`, `vz`, `g`, `q`, `thrust`,
 *       `pitch`, `roll`, `yaw`, `lat`, `lon`, `phase`
 *     (matches `TelemetrySample` — extra fields are forwarded verbatim,
 *      missing ones FAIL LOUD per Rule #13)
 *
 * Why this strictness:
 *
 *   1. **Rule #36 (output provenance)** — the operator's reference chart
 *      must come from a *known-shape* recording. A fabricated/inferred
 *      sample would lie about provenance.
 *   2. **Rule #13 (fail-loud)** — when the archive doesn't satisfy the
 *      contract, the picker surfaces a clear error naming exactly what's
 *      missing instead of silently dropping samples.
 *   3. **Rule #14 (schema parity)** — the wire shape is the SAME as the
 *      `TelemetrySample` consumed by Plotly/Cesium etc.; no second
 *      definition that could drift.
 *
 * The converter is a PURE function (no I/O — `fetchAllRecords` is called
 * by the store action). Pure → trivially unit-testable + reusable from
 * any future caller (Rule #23).
 *
 * @req Rule #1 Rule #13 Rule #14 Rule #23 Rule #36
 */
import {
  extractHeader,
  extractMessages,
  indexChannels,
  type ArchiveChannelRecord,
  type ArchiveMessageRecord,
  type ArchiveRecord,
  type ArchiveSummary,
} from "@/api/mcap";
import type { TelemetryDataset, TelemetrySample } from "./mock-telemetry";

/** Canonical topic name the GNC Live Lab importer looks for. */
export const SIM_STATE_TOPIC = "/sim/state";

/**
 * Strict error class so callers can distinguish "the archive is not a
 * sim-state recording" from "the network/parse failed". The store
 * surfaces this verbatim to the operator (Rule #13).
 */
export class McapNotSimStateError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "McapNotSimStateError";
  }
}

/** Fields that MUST be present in each `data` payload (numeric + finite). */
const REQUIRED_NUMERIC_FIELDS: ReadonlyArray<keyof TelemetrySample> = [
  "t",
  "alt",
  "speed",
  "vz",
  "g",
  "q",
  "thrust",
  "pitch",
  "roll",
  "yaw",
  "lat",
  "lon",
] as const;

const VALID_PHASES: ReadonlySet<TelemetrySample["phase"]> = new Set([
  "preflight",
  "boost",
  "coast",
  "apogee",
  "terminal",
  "safe",
]);

interface UnknownRecord {
  [k: string]: unknown;
}

function isObject(v: unknown): v is UnknownRecord {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function asFiniteNumber(v: unknown): number | null {
  if (typeof v !== "number") return null;
  return Number.isFinite(v) ? v : null;
}

function asNumberTuple3(v: unknown): [number, number, number] | undefined {
  if (!Array.isArray(v) || v.length !== 3) return undefined;
  const a = asFiniteNumber(v[0]);
  const b = asFiniteNumber(v[1]);
  const c = asFiniteNumber(v[2]);
  if (a === null || b === null || c === null) return undefined;
  return [a, b, c];
}

function asNumberArray(v: unknown): number[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: number[] = [];
  for (const x of v) {
    const n = asFiniteNumber(x);
    if (n === null) return undefined;
    out.push(n);
  }
  return out;
}

/**
 * Convert one MCAP `data` payload into a `TelemetrySample`.
 *
 * Throws `McapNotSimStateError` when a required field is missing or
 * non-finite. The caller (the converter below) catches + rethrows with
 * the message index attached so the operator sees "sample 42" rather
 * than a generic "missing field".
 */
function payloadToSample(data: unknown): TelemetrySample {
  if (!isObject(data)) {
    throw new McapNotSimStateError(
      `payload is not a JSON object (got ${typeof data})`,
    );
  }
  const out: Partial<TelemetrySample> = {};
  for (const key of REQUIRED_NUMERIC_FIELDS) {
    const n = asFiniteNumber(data[key as string]);
    if (n === null) {
      throw new McapNotSimStateError(
        `payload missing required numeric field "${String(key)}"`,
      );
    }
    (out as Record<string, unknown>)[key as string] = n;
  }
  const phaseRaw = data.phase;
  if (
    typeof phaseRaw !== "string" ||
    !VALID_PHASES.has(phaseRaw as TelemetrySample["phase"])
  ) {
    throw new McapNotSimStateError(
      `payload "phase" must be one of ${[...VALID_PHASES].join("|")} (got ${JSON.stringify(phaseRaw)})`,
    );
  }
  out.phase = phaseRaw as TelemetrySample["phase"];

  // Optional pass-throughs — keep if present + valid; drop silently
  // if absent (Rule #36 — the dataset documents that consumers degrade
  // gracefully on missing optionals, NEVER fabricate).
  const north = asFiniteNumber(data.north_m);
  if (north !== null) out.north_m = north;
  const east = asFiniteNumber(data.east_m);
  if (east !== null) out.east_m = east;
  const mach = asFiniteNumber(data.mach);
  if (mach !== null) out.mach = mach;
  const omega = asNumberTuple3(data.omega_body);
  if (omega !== undefined) out.omega_body = omega;
  const vel = asNumberTuple3(data.vel_ned);
  if (vel !== undefined) out.vel_ned = vel;
  const fins = asNumberArray(data.fin_deflections);
  if (fins !== undefined) out.fin_deflections = fins;

  return out as TelemetrySample;
}

/**
 * Find the channel with the canonical `/sim/state` topic, or fail loud
 * (Rule #13). Returns the channel + the message subset that targets it.
 */
function findSimStateChannel(records: ArchiveRecord[]): {
  channel: ArchiveChannelRecord;
  messages: ArchiveMessageRecord[];
} {
  const channels = indexChannels(records);
  const matches = Object.values(channels).filter(
    (c) => c.topic === SIM_STATE_TOPIC,
  );
  if (matches.length === 0) {
    const available = Object.values(channels)
      .map((c) => c.topic)
      .sort();
    const list =
      available.length === 0 ? "(no channels declared)" : available.join(", ");
    throw new McapNotSimStateError(
      `archive does not declare a channel with topic "${SIM_STATE_TOPIC}". ` +
        `Available topics: ${list}`,
    );
  }
  if (matches.length > 1) {
    // Ambiguous — same topic on multiple channel_ids is allowed by the
    // recorder but doesn't fit our 1-stream contract. Fail loud rather
    // than silently picking one.
    throw new McapNotSimStateError(
      `archive declares multiple channels with topic "${SIM_STATE_TOPIC}" ` +
        `(channel_ids: ${matches.map((c) => c.channel_id).join(", ")}); ` +
        `the importer expects exactly one`,
    );
  }
  const channel = matches[0];
  const messages = extractMessages(records).filter(
    (m) => m.channel_id === channel.channel_id,
  );
  if (messages.length === 0) {
    throw new McapNotSimStateError(
      `archive declares topic "${SIM_STATE_TOPIC}" but carries 0 messages on it`,
    );
  }
  return { channel, messages };
}

/**
 * Roll up the per-sample peaks/indices the chart KPIs read. Mirrors the
 * mock generator's logic (`generateMockTelemetry`) so a converted MCAP
 * dataset slots into the panel without special-casing.
 *
 * Returns the `meta` block with everything an MCAP can honestly
 * compute. Fields that DEPEND on RunResponse-only context (e.g. miss
 * distance, terminalVelocityMet) stay `null` — Rule #36.
 */
function deriveMeta(samples: TelemetrySample[]): TelemetryDataset["meta"] {
  let apogeeIndex = 0;
  let apogee_m = -Infinity;
  let max_q_pa = 0;
  let maxQIndex = 0;
  let maxG = 0;
  let minAltitudeM = Number.POSITIVE_INFINITY;
  for (let i = 0; i < samples.length; i++) {
    const s = samples[i];
    if (s.alt > apogee_m) {
      apogee_m = s.alt;
      apogeeIndex = i;
    }
    if (s.q > max_q_pa) {
      max_q_pa = s.q;
      maxQIndex = i;
    }
    if (s.g > maxG) maxG = s.g;
    if (s.alt < minAltitudeM) minAltitudeM = s.alt;
  }
  if (!Number.isFinite(apogee_m)) apogee_m = 0;
  if (!Number.isFinite(minAltitudeM)) minAltitudeM = 0;

  const first = samples[0];
  const last = samples[samples.length - 1];
  const durationSec = Math.max(0, last.t - first.t);

  // Sample spacing — the chart scrubber reads it to snap to grid.
  // Two-sample minimum (else fall back to mock convention 0.05 s — the
  // chart's hardcoded legacy).
  const dtHistorySec =
    samples.length >= 2 ? Math.max(0.001, samples[1].t - samples[0].t) : 0.05;

  return {
    durationSec,
    apogee_m,
    apogeeIndex,
    max_q_pa,
    maxQIndex,
    maxG,
    flight_time_s: durationSec,
    dtHistorySec,
    // Rule #36 — MCAP recordings can't carry a backend-asserted
    // impactEvent (the recorder is generic — there's no `RunResponse`
    // verdict attached). The chart's pin falls back to its
    // `impactEvent == null` branch (grey "from recording" marker), NOT a
    // fabricated "IMPACT" red pin at the last sample.
    impactEvent: null,
    minAltitudeM,
    // No engagement target in a free-form recording → miss is
    // unavailable, not fabricated (Rule #36).
    missDistanceM: null,
    missVerticalM: null,
    missHit: null,
    missSuccessRadiusM: null,
    missPhysicalHit: null,
    missTargetRadiusM: null,
    missTofMet: null,
    missMetricKind: null,
    missIntercepted: null,
    terminalVelocityMps: null,
    terminalVelocityMet: null,
    launchSite: { lat: first.lat, lon: first.lon, alt: first.alt },
    impactSite: { lat: last.lat, lon: last.lon, alt: Math.max(0, last.alt) },
    // J-EXPERT-D7.RULE91 — MCAP recordings carry no stage-event metadata
    // by today's contract (the recorder doesn't emit a separate
    // `/sim/events` topic — slated for a future revision). The downsampler
    // degrades to the default 4 events (launch/apogee/maxQ/impact)
    // through `RequiredSampleIndices` resolution. Empty array is the
    // honest "unknown / not provided" answer (Rule #36) — see the
    // existing mock-generator precedent.
    stageEventIndices: [],
  };
}

/**
 * Build a default "Recording (created_at)" label so the panel header
 * always shows something honest even when the operator doesn't override.
 * Truncates the ISO timestamp at the minute to keep the chart legend
 * narrow.
 */
function defaultLabel(
  summary: ArchiveSummary,
  header: ArchiveRecord | null,
): string {
  // Prefer the operator-visible archive label when set, fall back to the
  // header label, then to the archive ID. The created_at suffix gives
  // the operator a chronological anchor without a full ISO blob.
  const baseLabel =
    (summary.label?.trim() ||
      (header && (header as { label?: string }).label) ||
      summary.archive_id) ??
    summary.archive_id;
  const ts =
    summary.created_at ||
    (header && (header as { created_at?: string }).created_at) ||
    "";
  const tsShort = ts.length >= 16 ? ts.slice(0, 16).replace("T", " ") : ts;
  return tsShort ? `${baseLabel} · ${tsShort}` : baseLabel;
}

/**
 * Convert a complete MCAP archive into a `TelemetryDataset` ready for
 * `loadReferenceFromTelemetry`.
 *
 * @param records  Output of `fetchAllRecords(archiveId)`.
 * @param summary  Output of `getArchive(archiveId)` (or the matching
 *                 row from `listArchives()`). Used for the default
 *                 chart label.
 * @returns        A fully-populated `TelemetryDataset`.
 * @throws         `McapNotSimStateError` when the contract is not met
 *                 (missing topic, malformed payload, empty stream).
 */
export function mcapToTelemetryDataset(
  records: ArchiveRecord[],
  summary: ArchiveSummary,
): { dataset: TelemetryDataset; label: string } {
  const { messages } = findSimStateChannel(records);
  const samples: TelemetrySample[] = [];
  for (let i = 0; i < messages.length; i++) {
    try {
      samples.push(payloadToSample(messages[i].data));
    } catch (e) {
      // Re-throw with the offending index so the picker shows the
      // operator a precise diagnostic instead of a generic "bad
      // field" (Rule #13).
      const detail = e instanceof Error ? e.message : String(e);
      throw new McapNotSimStateError(
        `message #${i + 1}/${messages.length} on "${SIM_STATE_TOPIC}": ${detail}`,
      );
    }
  }
  // Sort by `t` ascending — the recorder writes by publish_time_ns but
  // the chart consumes sample.t, and a misordered stream would scramble
  // the polyline. extractMessages already sorts by publish_time, this
  // is belt-and-braces for the sample-time axis.
  samples.sort((a, b) => a.t - b.t);

  const label = defaultLabel(summary, extractHeader(records));
  return {
    dataset: {
      samples,
      meta: deriveMeta(samples),
    },
    label,
  };
}
