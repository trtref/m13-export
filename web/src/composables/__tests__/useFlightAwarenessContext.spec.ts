import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import { useFlightAwarenessContext } from "../useFlightAwarenessContext";
import { useFlightStore } from "@/stores/useFlightStore";

beforeEach(() => {
  setActivePinia(createPinia());
});

function seedFlight(launchAltitudeM: number, relativeAltitudeM: number) {
  const flight = useFlightStore();
  const frame = {
    t: 4.66,
    alt: relativeAltitudeM,
    speed: 246.8,
    vz: 10,
    g: 10.66,
    q: 29_700,
    thrust: 80,
    pitch: -8,
    roll: 0,
    yaw: 0,
    lat: 15.3694,
    lon: 44.191,
    phase: "coast",
  };
  flight.detail = {
    flightId: "terrain-flight",
    rocketId: "Qabthah1",
    missionName: "terrain truth",
    status: "flying",
    phase: "coast",
    createdAt: "2026-07-11T00:00:00Z",
    armedAt: null,
    launchedAt: null,
    recoveredAt: null,
    sampleCount: 1,
    launchSite: { lat: 15.3694, lon: 44.191, alt: launchAltitudeM },
    geofenceRadiusM: 5000,
    signedCertHash: null,
    lastKnownPosition: null,
    checklist: [],
    lastTelemetry: frame,
    riskAssessment: null,
    riskAcknowledgement: null,
  } as unknown as typeof flight.detail;
  flight.telemetry = [frame];
  return flight;
}

describe("useFlightAwarenessContext terrain altitude", () => {
  it("publishes absolute map height while preserving relative physics altitude", () => {
    seedFlight(2250, 241);
    const awareness = useFlightAwarenessContext();

    expect(awareness.current.value?.alt).toBe(2491);
    expect(awareness.context.value?.state.altitude_m).toBe(241);
  });

  it("preserves below-sea-level launch sites without a zero clamp", () => {
    seedFlight(-50, 0);
    const awareness = useFlightAwarenessContext();

    expect(awareness.current.value?.alt).toBe(-50);
  });
});
