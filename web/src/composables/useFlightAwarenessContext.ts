/**
 * R5.14.5 + R5.14.6 — Bridge between `useFlightStore` (live telemetry)
 * and `useMissionAwareness` (advisory backend).
 *
 * The cockpit's GcsLiveView needs to feed the awareness predictor with
 * a `MissionContext` derived from the WS telemetry stream. The flight
 * frames carry `lat / lon / alt / speed / vz / g`; the awareness wire
 * format wants `pos_ned_m / vel_ned_mps / mach / mass_kg / fuel_pct`.
 * This composable does the translation in one place so multiple views
 * stay consistent.
 *
 * Outputs:
 *   • `context: Ref<MissionContext | null>` — null until first telemetry
 *     fix lands (predictor skips polls in that state).
 *   • `origin: ComputedRef<GeoOrigin | null>` — launch site, suitable
 *     for back-projecting NED outputs onto the globe.
 *
 * @req SR-IMP-001 SR-IMP-002
 */
import { computed, type ComputedRef } from "vue";

import type { MissionContext } from "@/api/awareness";
import { geographicToNed, type GeoOrigin } from "@/lib/geo-projection";
import { resolveTelemetryWorldAltitudeM } from "@/lib/cesium/worldAltitude";
import { useFlightStore } from "@/stores/useFlightStore";

/** Sea-level speed of sound (m/s). Mach is rounded from telemetry speed. */
const SPEED_OF_SOUND_MPS = 343.0;

/** Default rocket mass when the flight detail doesn't carry one yet (kg). */
const FALLBACK_MASS_KG = 60.0;

/** Default fuel percentage — telemetry frames don't (currently) include it. */
const FALLBACK_FUEL_PCT = 100.0;

export interface UseFlightAwarenessContext {
  /** Reactive MissionContext (or null until first telemetry fix). */
  context: ComputedRef<MissionContext | null>;
  /** Launch-site geographic origin for NED ↔ geo round-tripping. */
  origin: ComputedRef<GeoOrigin | null>;
  /** Current vehicle position in lat/lon (mirrors the latest WS frame). */
  current: ComputedRef<{ lat: number; lon: number; alt: number } | null>;
}

export function useFlightAwarenessContext(): UseFlightAwarenessContext {
  const flight = useFlightStore();

  const origin = computed<GeoOrigin | null>(() => {
    const site = flight.detail?.launchSite;
    if (!site) return null;
    return { lat: site.lat, lon: site.lon, alt: site.alt };
  });

  /** Pick the most recent telemetry frame, preferring the store's */
  /** denormalised pointer and falling back to the rolling buffer. */
  const latestFrame = computed(() => {
    const direct = flight.detail?.lastTelemetry;
    if (direct) return direct;
    const buf = flight.telemetry;
    return buf.length > 0 ? buf[buf.length - 1] : null;
  });

  const current = computed(() => {
    const frame = latestFrame.value;
    if (!frame) return null;
    if (
      typeof frame.lat !== "number" ||
      !Number.isFinite(frame.lat) ||
      typeof frame.lon !== "number" ||
      !Number.isFinite(frame.lon) ||
      typeof frame.alt !== "number" ||
      !Number.isFinite(frame.alt)
    )
      return null;
    return {
      lat: frame.lat,
      lon: frame.lon,
      // GCS frames carry height above the launch pad. Geographic overlays need
      // the absolute world altitude, while MissionContext below intentionally
      // keeps `frame.alt` as the flight-relative physics quantity.
      alt: resolveTelemetryWorldAltitudeM(
        { alt: frame.alt },
        origin.value?.alt,
        "launch_relative",
      ),
    };
  });

  const context = computed<MissionContext | null>(() => {
    const o = origin.value;
    const cur = current.value;
    const frame = latestFrame.value;
    if (!o || !cur || !frame) return null;
    if (
      typeof frame.alt !== "number" ||
      !Number.isFinite(frame.alt) ||
      typeof frame.speed !== "number" ||
      !Number.isFinite(frame.speed) ||
      typeof frame.vz !== "number" ||
      !Number.isFinite(frame.vz) ||
      typeof frame.g !== "number" ||
      !Number.isFinite(frame.g)
    )
      return null;

    // Project the geographic fix into the launch-anchored NED frame so
    // the awareness predictor sees the same coordinates the C++ sim
    // would emit (parity tests in `test_mission_awareness_endpoint.py`
    // assume this convention).
    const ned = geographicToNed(o, cur);

    // Mach approximation from speed (sea-level c). The awareness rules
    // only branch on Mach > limit, so the 0.1-Mach precision floor is
    // far below the envelope thresholds.
    const mach = SPEED_OF_SOUND_MPS > 0 ? frame.speed / SPEED_OF_SOUND_MPS : 0;

    // Phase mapping — the WS frame uses lower-case underscored phase
    // identifiers identical to the awareness wire format, so we forward
    // verbatim. Unknown phases fall through to the predictor's default.
    return {
      state: {
        pos_ned_m:        { x: ned.north_m, y: ned.east_m, z: ned.down_m ?? 0 },
        vel_ned_mps:      { x: frame.speed, y: 0, z: frame.vz },
        altitude_m:       frame.alt,
        mach,
        speed_mps:        frame.speed,
        accel_body_g:     frame.g,
        mass_kg:          FALLBACK_MASS_KG,
        fuel_remaining_pct: FALLBACK_FUEL_PCT,
      },
      envelope: {},
      flight_phase: frame.phase || "boost",
      geofence_breach_predicted: false,
      backup_controller_available: false,
    };
  });

  return { context, origin, current };
}
