// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: core_cpp/src/wasm/wasm_sim_bindings.cpp
// Generator: tools/sim_types_codegen.py
// =============================================================================
// To regenerate: `python3 tools/sim_types_codegen.py`
// CI enforces: `python3 tools/sim_types_codegen.py --check` (exits 1 on drift)
//
// J-R4.1.6 — `SimConfig` + `SnapshotJs` + `ControlMode` are the WASM
// Simulator surface (Phase R4.1). Field names + enum values match the C++
// bindings 1-to-1 so Embind value_object / enum_ marshalling is bit-faithful.
//
// @req SR-PER-005
// =============================================================================


export enum ControlMode {
  Auto = 0,
  Manual = 1,
  Hybrid = 2,
}

/** Mirrors WASM `value_object<SimConfig>`. */
export interface SimConfig {
  dt: number
  duration: number
  historyMinDt: number
  logHistory: boolean
  stopOnGroundImpact: boolean
  groundAltitudeM: number
}

/** Mirrors WASM `value_object<SnapshotJs>`. */
export interface SnapshotJs {
  t: number
  posNed: number[]
  velNed: number[]
  quat: number[]
  omegaBody: number[]
  mass: number
  thrust: number
  altitude: number
  specificForceBodyMS2: number[]
  dynamicPressurePa: number
  machNumber: number
  flightPhase: number
  finDeflections: number[]
  anySaturated: boolean
  motorAnomaly: boolean
  alpha: number
  dragForceN: number
}

/** Mirrors WASM `value_object<LauncherReleaseMetrics>`. */
export interface LauncherReleaseMetrics {
  exitVelocityMps: number
  tipOffOmegaRadS: number
  initialDispersionCepM: number
  releaseTimeS: number
}

/** Mirrors WASM `value_object<WasmAeroOverrides>`. */
export interface WasmAeroOverrides {
  machAxis: number
  alphaAxisDeg: number
  caGrid: number
  cnGrid: number
  cmGrid: number
  sRefM2: number
  lRefM: number
  dBodyM: number
  ixxFullKgM2: number
  iyyFullKgM2: number
  izzFullKgM2: number
  ixxEmptyKgM2: number
  iyyEmptyKgM2: number
  izzEmptyKgM2: number
  xcgFullM: number
  xcgEmptyM: number
}

/** Zero-shaped SimConfig used as a placeholder before the WASM module is loaded. */
export function defaultSimConfig(): SimConfig {
  return {
    dt: 0,
    duration: 0,
    historyMinDt: 0,
    logHistory: false,
    stopOnGroundImpact: false,
    groundAltitudeM: 0,
  }
}

/** Zero-shaped SnapshotJs used as a placeholder before the WASM module is loaded. */
export function defaultSnapshotJs(): SnapshotJs {
  return {
    t: 0,
    posNed: [0, 0, 0],
    velNed: [0, 0, 0],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 0,
    thrust: 0,
    altitude: 0,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 0,
    machNumber: 0,
    flightPhase: 0,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
  }
}

/** Zero-shaped LauncherReleaseMetrics used as a placeholder before the WASM module is loaded. */
export function defaultLauncherReleaseMetrics(): LauncherReleaseMetrics {
  return {
    exitVelocityMps: 0,
    tipOffOmegaRadS: 0,
    initialDispersionCepM: 0,
    releaseTimeS: 0,
  }
}

/** Zero-shaped WasmAeroOverrides used as a placeholder before the WASM module is loaded. */
export function defaultWasmAeroOverrides(): WasmAeroOverrides {
  return {
    machAxis: 0,
    alphaAxisDeg: 0,
    caGrid: 0,
    cnGrid: 0,
    cmGrid: 0,
    sRefM2: 0,
    lRefM: 0,
    dBodyM: 0,
    ixxFullKgM2: 0,
    iyyFullKgM2: 0,
    izzFullKgM2: 0,
    ixxEmptyKgM2: 0,
    iyyEmptyKgM2: 0,
    izzEmptyKgM2: 0,
    xcgFullM: 0,
    xcgEmptyM: 0,
  }
}
