// SPDX-License-Identifier: Apache-2.0
/**
 * HeatShimmer — full-screen UV-distortion post-processing pass that
 * modulates intensity from the live dynamic pressure (R7.35 Phase C, F38).
 *
 * Wave model (cheap, GPU-friendly, deterministic for a given uTime):
 *
 *   distortion.x = sin(vUv.y · uFreq         + uTime · uTimeFreq)        · uAmp · I
 *   distortion.y = cos(vUv.x · uFreq · 0.75  + uTime · uTimeFreq · 0.83) · uAmp · 0.5 · I
 *
 * The 0.75 / 0.83 ratios break the diagonal phase lock so the shimmer
 * doesn't read as a regular grid. The y-distortion gain is half the
 * x-distortion gain to mimic the asymmetric vertical convection above a
 * hot body in trans/supersonic flow.
 *
 * Intensity ramp:
 *
 *   I = clamp((Q - qMinPa) / (qMaxPa - qMinPa), 0, 1)
 *
 * I = 0 short-circuits inside the fragment shader → the pass acts as a
 * straight texture copy. No GPU branch divergence, no extra texel reads.
 *
 * IEEE 754 audit (Rule #12):
 *   - NaN / non-finite / negative / zero Q → I = 0, no crash.
 *   - Q above qMaxPa                       → I clamped to 1.0.
 *   - Non-finite `time_s`                  → uTime left at last-good value
 *                                            (no NaN propagation into shader).
 *
 * Rule #13: a misconfigured (qMaxPa ≤ qMinPa) constructor logs
 * `console.warn` and clamps the denominator to `max(1, qMaxPa - qMinPa)`
 * — the pass keeps producing frames instead of silently dividing by zero.
 *
 * @req SR-UX-073
 * @see PHYSICS_RENDERING_PLAN.md §4  F38 — Heat Shimmer Shader
 * @see AGENTS.md  Rules #12 (adversarial), #13 (fail-loud), #22, #25
 */
import { ShaderPass } from 'three/examples/jsm/postprocessing/ShaderPass.js'

// ---------------------------------------------------------------------------
// Public configuration
// ---------------------------------------------------------------------------

export interface HeatShimmerConfig {
  /** Dynamic pressure (Pa) below which the shimmer is invisible. Default 1000. */
  qMinPa?: number
  /** Dynamic pressure (Pa) at which the shimmer reaches maximum intensity.
   *  Default 60000 (~Max-Q for tactical missiles). */
  qMaxPa?: number
  /** Maximum distortion amplitude in UV space. Default 0.004. */
  maxAmplitudeUV?: number
  /** Shimmer wave frequency (cycles per UV unit). Default 35. */
  frequencyUV?: number
  /** Time-based oscillation frequency (Hz). Default 2.5. */
  timeFrequencyHz?: number
}

const DEFAULT_Q_MIN_PA = 1000
const DEFAULT_Q_MAX_PA = 60000
const DEFAULT_MAX_AMPLITUDE_UV = 0.004
const DEFAULT_FREQUENCY_UV = 35
const DEFAULT_TIME_FREQUENCY_HZ = 2.5

// ---------------------------------------------------------------------------
// GLSL
// ---------------------------------------------------------------------------

const VERTEX_SHADER = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`

const FRAGMENT_SHADER = /* glsl */ `
  uniform sampler2D tDiffuse;
  uniform float uIntensity;
  uniform float uTime;
  uniform float uAmplitudeUV;
  uniform float uFrequencyUV;
  uniform float uTimeFreqHz;
  varying vec2 vUv;

  void main() {
    // Early-out: no distortion when intensity ≈ 0 (perf saver).
    if (uIntensity < 0.001) {
      gl_FragColor = texture2D(tDiffuse, vUv);
      return;
    }
    vec2 distortion = vec2(
      sin(vUv.y * uFrequencyUV       + uTime * uTimeFreqHz)        * uAmplitudeUV * uIntensity,
      cos(vUv.x * (uFrequencyUV * 0.75) + uTime * (uTimeFreqHz * 0.83)) * (uAmplitudeUV * 0.5) * uIntensity
    );
    gl_FragColor = texture2D(tDiffuse, vUv + distortion);
  }
`

// ---------------------------------------------------------------------------
// Class
// ---------------------------------------------------------------------------

export class HeatShimmer {
  readonly pass: ShaderPass

  private readonly qMinPa: number
  private readonly qMaxPa: number
  /** Pre-clamped denominator for the intensity ramp. Never ≤ 0. */
  private readonly qSpanPa: number
  private intensity = 0

  constructor(config: HeatShimmerConfig = {}) {
    this.qMinPa = config.qMinPa ?? DEFAULT_Q_MIN_PA
    this.qMaxPa = config.qMaxPa ?? DEFAULT_Q_MAX_PA

    if (this.qMaxPa <= this.qMinPa) {
      // Rule #13: fail-loud + recover. A silent divide-by-zero would
      // emit NaN per-fragment intensities, smearing the entire scene.
      // Warn so the operator sees the misconfiguration, then clamp so
      // the pass keeps producing frames (intensity saturates immediately
      // above qMinPa instead of NaN).
      console.warn(
        `[HeatShimmer] qMaxPa (${this.qMaxPa}) <= qMinPa (${this.qMinPa}); ` +
          'clamping denominator to max(1, qMaxPa - qMinPa). ' +
          'Intensity will saturate immediately above qMinPa.',
      )
    }
    this.qSpanPa = Math.max(1, this.qMaxPa - this.qMinPa)

    const maxAmplitudeUV = config.maxAmplitudeUV ?? DEFAULT_MAX_AMPLITUDE_UV
    const frequencyUV = config.frequencyUV ?? DEFAULT_FREQUENCY_UV
    const timeFrequencyHz = config.timeFrequencyHz ?? DEFAULT_TIME_FREQUENCY_HZ

    this.pass = new ShaderPass({
      uniforms: {
        // ShaderPass auto-wires tDiffuse on every render — we just have
        // to declare the slot so the shader compiles correctly.
        tDiffuse: { value: null },
        uIntensity: { value: 0 },
        uTime: { value: 0 },
        uAmplitudeUV: { value: maxAmplitudeUV },
        uFrequencyUV: { value: frequencyUV },
        uTimeFreqHz: { value: timeFrequencyHz },
      },
      vertexShader: VERTEX_SHADER,
      fragmentShader: FRAGMENT_SHADER,
    })
    this.pass.material.name = 'HeatShimmerMaterial'
    this.pass.enabled = true
  }

  /**
   * Update intensity from live dynamic pressure + a monotonic time stamp.
   *
   *   intensity = clamp((Q - qMinPa) / (qMaxPa - qMinPa), 0, 1)
   *
   * Non-finite / negative / zero Q collapses to intensity = 0.
   * Non-finite `time_s` leaves `uTime` at its previous value (no NaN leak).
   *
   * @param dynamicPressurePa  dynamic pressure (Pa, ≥ 0)
   * @param time_s             current sim time (s) for the wave phase
   *                           (prefer sim time over wall clock — see Rule #20)
   */
  update(dynamicPressurePa: number, time_s: number): void {
    let intensity = 0
    if (Number.isFinite(dynamicPressurePa) && dynamicPressurePa > 0) {
      const t = (dynamicPressurePa - this.qMinPa) / this.qSpanPa
      intensity = Math.max(0, Math.min(1, t))
    }
    this.intensity = intensity

    const uniforms = this.pass.uniforms
    uniforms.uIntensity.value = intensity
    if (Number.isFinite(time_s)) {
      uniforms.uTime.value = time_s
    }
  }

  /** Test-facing: current normalized intensity (0..1). */
  get currentIntensity(): number {
    return this.intensity
  }

  /** Master toggle — disables the post-fx pass without removing it from
   *  the composer chain (so the pipeline stays warm). */
  setEnabled(on: boolean): void {
    this.pass.enabled = on
  }
}
