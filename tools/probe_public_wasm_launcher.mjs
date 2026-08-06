// Differential black-box probe of the exact WASM artifact served to the UI.
// stdout is JSON only so pytest/CI can consume it deterministically.

import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const modulePath = resolve(
  process.argv[2] ?? "web/public/wasm/jihad_core.js",
);
const imported = await import(pathToFileURL(modulePath).href);
const core = await imported.default();

function vectorValues(value) {
  if (Array.isArray(value)) return value;
  return Array.from({ length: value.size() }, (_unused, index) =>
    value.get(index),
  );
}

function runTube(barrelPressurePeakPa) {
  const sim = core.createDefaultSimulator({
    dt: 0.01,
    duration: 12,
    historyMinDt: 0.01,
    logHistory: false,
    stopOnGroundImpact: false,
    groundAltitudeM: 0,
  });
  sim.attachLauncher(
    "tube",
    JSON.stringify({ barrel_pressure_peak_Pa: barrelPressurePeakPa }),
  );
  const halfPitch = Math.PI / 4;
  sim.initialize(
    [0, 0, 0],
    [0, 0, 0],
    [Math.cos(halfPitch), 0, Math.sin(halfPitch), 0],
    [0, 0, 0],
    -1,
  );

  let releaseSpeedMps = null;
  let maxAltitudeM = 0;
  for (let step = 0; step < 1200; step += 1) {
    const keepRunning = sim.step([0, 0, 0, 0]);
    const snapshot = sim.snapshot();
    maxAltitudeM = Math.max(maxAltitudeM, snapshot.altitude);
    if (releaseSpeedMps === null && sim.launcherReleased()) {
      releaseSpeedMps = Math.hypot(...vectorValues(snapshot.velNed));
    }
    if (!keepRunning) break;
  }

  const metrics = sim.launcherReleaseMetrics();
  const result = {
    barrelPressurePeakPa,
    releaseSpeedMps,
    maxAltitudeM,
    metrics: {
      exitVelocityMps: metrics.exitVelocityMps,
      tipOffOmegaRadS: metrics.tipOffOmegaRadS,
      releaseTimeS: metrics.releaseTimeS,
    },
  };
  sim.delete();
  return result;
}

process.stdout.write(
  JSON.stringify({
    fingerprint: core.physicsBuildFingerprint(),
    zeroPressure: runTube(0),
    nominalPressure: runTube(1e6),
    highPressure: runTube(5e7),
  }),
);
