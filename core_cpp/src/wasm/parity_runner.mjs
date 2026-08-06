// SPDX-License-Identifier: Apache-2.0
// parity_runner.mjs — Native ↔ WASM parity harness for the R4.1 Simulator.
//
// Loads the Emscripten-compiled jihad_core module and runs a fixed-seed
// trajectory, dumping every snapshot to stdout as JSON Lines so a sibling
// native runner (Python or C++) can diff against it bit-for-bit.
//
// Usage:
//   node parity_runner.mjs [--steps=N] [--dt=0.01] [--cmd=fin0,fin1,fin2,fin3]
//
// Output (one JSON object per line on stdout):
//   {"t":..,"posNed":[..],"velNed":[..],"quat":[..],"finDeflections":[..],
//    "altitude":..,"mass":..,"flightPhase":..}
//
// Acceptance: every field of every snapshot matches the native run within 4 ULP.
// @req SR-PER-005

import { pathToFileURL } from "node:url";

function fail(message) {
    process.stderr.write(`parity_runner.mjs: ${message}\n`);
    process.exit(2);
}

const decimalNumber = /^-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;

function parseFiniteNumber(text, option) {
    if (!decimalNumber.test(text)) {
        fail(`${option} must be a finite decimal number, got '${text}'`);
    }
    const value = Number(text);
    if (!Number.isFinite(value)) {
        fail(`${option} must be a finite decimal number, got '${text}'`);
    }
    return value;
}

const allowedArgs = new Set(["steps", "dt", "cmd", "module"]);
const args = {};
for (const raw of process.argv.slice(2)) {
    const match = raw.match(/^--([^=]+)=(.*)$/);
    if (!match) fail(`unknown argument '${raw}'`);
    const [, name, value] = match;
    if (!allowedArgs.has(name)) fail(`unknown argument '--${name}'`);
    args[name] = value;
}

const stepsText = args.steps ?? "200";
if (!/^[0-9]+$/.test(stepsText)) {
    fail(`--steps must be an integer in [1, 2147483647], got '${stepsText}'`);
}
const STEPS = Number(stepsText);
if (!Number.isSafeInteger(STEPS) || STEPS < 1 || STEPS > 2147483647) {
    fail(`--steps must be an integer in [1, 2147483647], got '${stepsText}'`);
}

const dtText = args.dt ?? "0.01";
const DT = parseFiniteNumber(dtText, "--dt");
if (DT <= 0) {
    fail(`--dt must be finite and > 0, got '${dtText}'`);
}

const cmdText = args.cmd ?? "0,0,0,0";
const cmdParts = cmdText.split(",");
if (cmdParts.length !== 4) {
    fail("--cmd requires exactly four comma-separated values");
}
const CMD = cmdParts.map((part) => parseFiniteNumber(part, "--cmd"));

const moduleUrl = args.module
    ? pathToFileURL(args.module).href
    : new URL("./jihad_core.js", import.meta.url).href;
const { default: jihadCore } = await import(moduleUrl);
const core = await jihadCore();
const cfg = {
    dt: DT,
    duration: 9999.0,
    historyMinDt: DT,
    logHistory: false,
    stopOnGroundImpact: false,
    groundAltitudeM: 0.0,
};
const sim = core.createDefaultSimulator(cfg);

// Vertical launch + 50 m/s upward initial velocity. Quaternion is
// (cos(π/4), 0, sin(π/4), 0) → body +X aligned with NED -Z (up).
const halfPi2 = Math.PI / 4.0;
sim.initialize(
    [0.0, 0.0, 0.0],
    [0.0, 0.0, -50.0],
    [Math.cos(halfPi2), 0.0, Math.sin(halfPi2), 0.0],
    [0.0, 0.0, 0.0],
    -1.0,
);

for (let i = 0; i < STEPS; ++i) {
    sim.step(CMD);
    const s = sim.snapshot();
    process.stdout.write(JSON.stringify({
        t:              s.t,
        posNed:         [...s.posNed],
        velNed:         [...s.velNed],
        quat:           [...s.quat],
        omegaBody:      [...s.omegaBody],
        finDeflections: [...s.finDeflections],
        altitude:       s.altitude,
        mass:           s.mass,
        machNumber:     s.machNumber,
        dynamicPressurePa: s.dynamicPressurePa,
        thrust:         s.thrust,
        anySaturated:   s.anySaturated,
        flightPhase:    s.flightPhase,
    }) + "\n");
}
