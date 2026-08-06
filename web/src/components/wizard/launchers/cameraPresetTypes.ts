/**
 * Shared launcher camera-preset enum — extracted from
 * `LauncherComposer.vue` so the pure `lib/three/launcherCamera.ts`
 * framing module can reference the preset names without importing the
 * Vue SFC (which would create a circular dependency, since the SFC
 * imports the framing module). `LauncherComposer.vue` re-exports this
 * type to preserve its public surface.
 */

/**
 * Camera preset names. The launcher shell mounts a button bar so the
 * operator can frame the launcher cinematically without learning
 * OrbitControls. Preset positions are computed from the live launcher
 * bounds so the same preset frames a 1.1 m Javelin tube and a 70 m
 * Falcon-9 tower without per-archetype tuning.
 */
export type LauncherCameraPreset =
  | 'front'
  | 'side'
  | '3q'
  | 'top'
  | 'operator'
