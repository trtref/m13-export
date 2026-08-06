/**
 * R-PBR.A4 — Graphics quality preset state.
 *
 * One reactive ref + LocalStorage-persisted choice for the whole app:
 *
 *   - 'ultra'  → SSAO + bloom + ACES tone map + HDR studio env
 *   - 'high'   → bloom + ACES + HDR
 *   - 'medium' → ACES + RoomEnvironment fallback (no bloom, no SSAO)
 *   - 'low'    → bare RenderPass + DOM HUDs only
 *
 * The composable also exposes a heuristic auto-detector that reads
 * `navigator.gpu` + the device pixel ratio + the renderer's UNMASKED
 * vendor string (when WebGL2 is available) to pick a sensible default
 * the first time the user lands on a 3D page.
 *
 * Persistence key: `jihad.graphicsQuality.v1` in LocalStorage.
 *
 * @req SR-UX-052  (zero JS frame budget for status indicators)
 * @req SR-UX-055  (every visual addition must be opt-in via settings)
 */
import { ref, watch, type Ref } from 'vue'

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

export type GraphicsQuality = 'ultra' | 'high' | 'medium' | 'low'

export const QUALITY_PRESETS: GraphicsQuality[] = [
  'ultra',
  'high',
  'medium',
  'low',
]

export interface QualityFeatureMatrix {
  /** Apply HDR environment via PMREMGenerator. */
  hdr: boolean
  /** Insert UnrealBloomPass for emissive highlights. */
  bloom: boolean
  /** Insert SSAOPass (heaviest single pass — desktop-only). */
  ssao: boolean
  /** Insert ACES tone-mapping pass. */
  aces: boolean
  /** Multiplier on bloom strength (1.0 baseline). */
  bloomStrength: number
  /** SSAO kernel radius. */
  ssaoRadius: number
  /** Maximum window.devicePixelRatio applied to renderer. */
  maxDpr: number
  /**
   * Allow a second, full-viewport WebGL context for transparent cinematic
   * effects over Cesium. Integrated GPUs stay on the single Cesium renderer;
   * compiling and drawing both engines caused multi-hundred-millisecond frame
   * stalls even though the visible vehicle already lives in Cesium.
   */
  layeredWebglEffects: boolean
  /**
   * J-CINEMA-REALISM.1 — enable dynamic sun shadows (PCF soft). The
   * single biggest realism win: without it the rocket/launcher float on
   * the ground with no contact shadow, reading as "toy". Off on
   * medium/low (a directional shadow map is a second scene render pass).
   */
  shadows: boolean
  /**
   * Sun shadow-map resolution (px, square). 0 ⇒ shadows disabled. Higher
   * = crisper contact shadow at a VRAM + fill cost.
   */
  shadowMapSize: number
}

/**
 * Capability matrix per quality preset. Every consumer reads its
 * required flag (`hdr`, `bloom`, etc.) from this map; nothing should
 * hard-code "if quality === 'ultra'" inline.
 */
export const QUALITY_FEATURES: Record<GraphicsQuality, QualityFeatureMatrix> = {
  ultra: {
    hdr: true, bloom: true, ssao: true, aces: true,
    bloomStrength: 0.65, ssaoRadius: 0.45, maxDpr: 2.0,
    layeredWebglEffects: true,
    shadows: true, shadowMapSize: 2048,
  },
  high: {
    hdr: true, bloom: true, ssao: false, aces: true,
    bloomStrength: 0.55, ssaoRadius: 0.0, maxDpr: 1.5,
    layeredWebglEffects: true,
    shadows: true, shadowMapSize: 1024,
  },
  medium: {
    hdr: false, bloom: false, ssao: false, aces: true,
    bloomStrength: 0.0, ssaoRadius: 0.0, maxDpr: 1.0,
    layeredWebglEffects: false,
    shadows: false, shadowMapSize: 0,
  },
  low: {
    hdr: false, bloom: false, ssao: false, aces: false,
    bloomStrength: 0.0, ssaoRadius: 0.0, maxDpr: 1.0,
    layeredWebglEffects: false,
    shadows: false, shadowMapSize: 0,
  },
}

const STORAGE_KEY = 'jihad.graphicsQuality.v1'

// ---------------------------------------------------------------------------
// Module-level singleton
// ---------------------------------------------------------------------------

const _detected = autoDetectQuality()
const _persisted = _loadPersisted()
const _qualityOrder: GraphicsQuality[] = ['low', 'medium', 'high', 'ultra']
const _detectedRank = _qualityOrder.indexOf(_detected)
const _persistedRank = _persisted ? _qualityOrder.indexOf(_persisted) : -1
const _initial = (_persistedRank > _detectedRank) ? _detected : (_persisted ?? _detected)
const _quality = ref<GraphicsQuality>(_initial)

// `flush: 'sync'` so persistence happens during the same tick as the
// `setQuality()` call. Otherwise the watch fires on the next microtask
// and tests (or rapid re-renders) see stale LocalStorage values.
watch(
  _quality,
  (next) => {
    try {
      localStorage.setItem(STORAGE_KEY, next)
    } catch {
      /* ignore — non-critical */
    }
  },
  { flush: 'sync' },
)

// ---------------------------------------------------------------------------
// Composable
// ---------------------------------------------------------------------------

export interface UseGraphicsSettings {
  quality: Ref<GraphicsQuality>
  features: Ref<QualityFeatureMatrix>
  setQuality: (q: GraphicsQuality) => void
  reset: () => void
  /** Probe + update the active quality from system capabilities. */
  redetect: () => void
}

export function useGraphicsSettings(): UseGraphicsSettings {
  const features = ref<QualityFeatureMatrix>(QUALITY_FEATURES[_quality.value])

  watch(
    _quality,
    (next) => {
      features.value = QUALITY_FEATURES[next]
    },
    { immediate: true, flush: 'sync' },
  )

  return {
    quality: _quality,
    features,
    setQuality: (q: GraphicsQuality) => {
      _quality.value = q
    },
    reset: () => {
      _quality.value = autoDetectQuality()
    },
    redetect: () => {
      _quality.value = autoDetectQuality()
    },
  }
}

// ---------------------------------------------------------------------------
// Heuristic auto-detect
// ---------------------------------------------------------------------------

/**
 * Pick a sensible quality preset from device capabilities.
 *
 *   - `navigator.gpu`               → modern WebGPU-capable device → 'high'
 *   - WebGL2 + dpr ≥ 1.5            → 'high'
 *   - WebGL2 + integrated GPU vendor → 'medium'
 *   - WebGL1 / no GL                → 'low'
 *
 * The detector is intentionally conservative — users can always bump
 * up via the settings panel; preventing jank on a laptop is more
 * important than wasted GPU on a desktop.
 */
export function autoDetectQuality(): GraphicsQuality {
  if (typeof window === 'undefined') return 'medium' // SSR / tests

  // Probe a throwaway WebGL context first — GPU vendor check must come
  // before the WebGPU signal because `navigator.gpu` exists even on
  // integrated Intel GPUs in modern Chrome, where EffectComposer FBOs
  // can fail silently.
  let gl: WebGL2RenderingContext | WebGLRenderingContext | null = null
  try {
    const canvas = document.createElement('canvas')
    gl = canvas.getContext('webgl2') as WebGL2RenderingContext | null
    if (!gl) {
      gl = canvas.getContext('webgl') as WebGLRenderingContext | null
    }
  } catch {
    return 'low'
  }
  if (!gl) return 'low'

  const finishProbe = (quality: GraphicsQuality): GraphicsQuality => {
    try {
      gl?.getExtension('WEBGL_lose_context')?.loseContext()
    } catch {
      // The quality decision is still valid when a browser omits the explicit
      // loss extension; the detached probe canvas remains GC-eligible.
    }
    return quality
  }

  const isWebGL2 = (typeof WebGL2RenderingContext !== 'undefined') &&
    (gl instanceof WebGL2RenderingContext)

  let vendor = ''
  let rendererStr = ''
  try {
    const ext = gl.getExtension('WEBGL_debug_renderer_info')
    if (ext) {
      vendor = String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) ?? '')
      rendererStr = String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) ?? '')
    }
  } catch {
    /* swallow */
  }

  const isIntegrated = /intel|swiftshader|mesa|llvmpipe/i.test(vendor + ' ' + rendererStr)

  if (!isWebGL2) return finishProbe('low')
  if (isIntegrated) return finishProbe('medium')
  if ('gpu' in navigator) return finishProbe('high')

  const dpr = typeof window.devicePixelRatio === 'number'
    ? window.devicePixelRatio
    : 1.0
  if (dpr >= 1.5) return finishProbe('high')
  return finishProbe('medium')
}

// ---------------------------------------------------------------------------
// Internals
// ---------------------------------------------------------------------------

function _loadPersisted(): GraphicsQuality | null {
  if (typeof window === 'undefined') return null
  try {
    const v = localStorage.getItem(STORAGE_KEY)
    if (v && (QUALITY_PRESETS as string[]).includes(v)) {
      return v as GraphicsQuality
    }
  } catch {
    /* ignore */
  }
  return null
}

/** Test hook — clear LocalStorage + reset to auto-detect default. */
export function _resetGraphicsSettingsForTests(): void {
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    /* ignore */
  }
  _quality.value = autoDetectQuality()
}
