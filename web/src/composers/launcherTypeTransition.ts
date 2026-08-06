import type { LaunchModeFields, LaunchModeSpec } from "@/types/simulationScenario";
import type { LauncherArchetype } from "@/types/rocket";
import { LAUNCHER_CONFIG_KEYS } from "@/types/launcherConfig.generated";

/** A boundary value that has not yet passed Rule #115 reconciliation. */
export type UntrustedLaunchModeSpec = LaunchModeFields & {
  launcher_type?: LauncherArchetype | null;
  launcher_config?: object | null;
};

/** Patch common launch fields without changing the correlated launcher pair. */
export function patchLaunchModeFields(
  current: LaunchModeSpec,
  patch: Partial<Omit<LaunchModeFields, "launcher_type" | "launcher_config">>,
): LaunchModeSpec {
  return { ...current, ...patch } as LaunchModeSpec;
}

function isConfigRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Operational mirror of
 * `server.launcher_config_authority.mission_owned_launcher_config_error`.
 *
 * Drafts may be incomplete while Page 2.3 is being edited. Continue/sign
 * surfaces may not claim readiness until the selected variant payload is
 * mission-owned and contains the rail geometry consumed by trajectory solve.
 */
export function isMissionOwnedLauncherConfigReady(
  launchMode: UntrustedLaunchModeSpec | null,
): boolean {
  const selected = launchMode?.launcher_type;
  if (launchMode === null || selected == null) return false;
  if (selected === "free_body") return true;

  const config = launchMode.launcher_config;
  if (!isConfigRecord(config)) return false;
  if (selected !== "rail") return true;

  const railLengthM = finiteNumber(config.rail_length_m);
  const effectiveLengthM = finiteNumber(config.rail_effective_length_m);
  if (
    railLengthM === null ||
    effectiveLengthM === null ||
    railLengthM <= 0 ||
    effectiveLengthM <= 0 ||
    effectiveLengthM > railLengthM
  ) {
    return false;
  }
  const transitionLengthM =
    config.support_transition_length_m === undefined
      ? 0
      : finiteNumber(config.support_transition_length_m);
  if (
    transitionLengthM === null ||
    transitionLengthM < 0 ||
    transitionLengthM > effectiveLengthM
  ) {
    return false;
  }
  if (transitionLengthM === 0) return true;

  const supportStationM = finiteNumber(config.support_station_from_nose_m);
  const tipOffS = finiteNumber(config.tip_off_time_constant_s);
  return supportStationM !== null && supportStationM > 0 && tipOffS === 0;
}

/**
 * Change the launcher discriminator without carrying a configuration bag that
 * belongs to the previous archetype.
 *
 * `launcher_config` is a discriminated payload: keys valid for `tube` are not
 * valid for `free_body`, `rail`, or the other launcher schemas. Keeping the
 * old bag while changing only `launcher_type` produces a guaranteed Rule #79
 * boundary rejection. Every launcher-selection surface therefore uses this
 * helper so the discriminator and its payload change atomically.
 *
 * Re-selecting the current archetype is intentionally a no-op; manual values
 * remain intact unless the discriminator actually changes.
 */
export function switchLauncherArchetype(
  current: LaunchModeSpec,
  next: LauncherArchetype,
): LaunchModeSpec {
  if (current.launcher_type === next) return current;

  const { launcher_config: _staleLauncherConfig, ...compatibleFields } =
    current;
  return { ...compatibleFields, launcher_type: next } as LaunchModeSpec;
}

/**
 * Remove keys that do not belong to the selected launcher's registry schema.
 * This repairs drafts persisted before discriminator/config transitions became
 * atomic while preserving every still-valid manual override.
 */
export function reconcileLauncherConfig(
  current: UntrustedLaunchModeSpec,
  allowedKeys: Iterable<string>,
): LaunchModeSpec {
  const config = current.launcher_config;
  if (config == null) return current as LaunchModeSpec;

  const allowed = new Set(allowedKeys);
  const entries = Object.entries(config);
  const compatibleEntries = entries.filter(([key]) => allowed.has(key));
  if (compatibleEntries.length === entries.length)
    return current as LaunchModeSpec;

  const { launcher_config: _staleLauncherConfig, ...compatibleFields } =
    current;
  if (compatibleEntries.length === 0) return compatibleFields as LaunchModeSpec;
  return {
    ...compatibleFields,
    launcher_config: Object.fromEntries(compatibleEntries),
  } as LaunchModeSpec;
}

/**
 * Synchronous hydration guard backed by the generated canonical key map.
 * It repairs localStorage and server records before a watcher can issue the
 * first PATCH, instead of waiting for Page 2.3's async registry request.
 */
export function reconcileLauncherSelection(
  current: UntrustedLaunchModeSpec,
): LaunchModeSpec {
  const selected = current.launcher_type;
  if (selected == null) {
    return reconcileLauncherConfig(current, []);
  }
  return reconcileLauncherConfig(current, LAUNCHER_CONFIG_KEYS[selected]);
}

/**
 * Replace a variant payload through the same canonical-key boundary used by
 * hydration. Dynamic schema-driven forms cannot construct a statically named
 * union member, so they enter here as untrusted records and leave correlated.
 */
export function replaceLauncherConfig(
  current: LaunchModeSpec,
  selected: LauncherArchetype,
  config: Record<string, unknown> | null,
): LaunchModeSpec {
  const transitioned = switchLauncherArchetype(current, selected);
  const { launcher_config: _previousConfig, ...compatibleFields } =
    transitioned;
  return reconcileLauncherConfig(
    {
      ...compatibleFields,
      ...(config === null ? {} : { launcher_config: config }),
    },
    LAUNCHER_CONFIG_KEYS[selected],
  );
}

/**
 * Attach the selected launcher's operational payload without overwriting
 * operator-authored values.
 *
 * `preferredConfig` is the catalog baseline when one exists; `derivedConfig`
 * is the geometry-derived snapshot returned by the backend. Missing fields
 * are filled catalog-first, then derive, while the live mission remains the
 * final authority. A successful derive with no dimensional fields still
 * materialises `{}` for non-free-body variants so ownership is explicit.
 */
export function materializeMissionOwnedLauncherConfig(
  current: LaunchModeSpec,
  selected: LauncherArchetype,
  preferredConfig: Record<string, unknown> | null,
  derivedConfig: Record<string, unknown>,
): LaunchModeSpec {
  const transitioned = switchLauncherArchetype(current, selected);
  if (selected === "free_body") return transitioned;

  const currentConfig = isConfigRecord(transitioned.launcher_config)
    ? transitioned.launcher_config
    : {};
  const nextConfig = {
    ...derivedConfig,
    ...(preferredConfig ?? {}),
    ...currentConfig,
  };
  const currentKeys = Object.keys(currentConfig);
  const nextKeys = Object.keys(nextConfig);
  if (
    currentKeys.length === nextKeys.length &&
    nextKeys.every((key) => Object.is(currentConfig[key], nextConfig[key]))
  ) {
    return transitioned;
  }
  return replaceLauncherConfig(transitioned, selected, nextConfig);
}
