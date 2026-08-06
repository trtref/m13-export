import {
  defaultNavigationChainConfig,
  defaultNavigationSpec,
  type NavigationBackend,
  type NavigationSpec,
} from "@/types/gnc";

export interface NavigationDiagonalLayout {
  readonly q: {
    readonly keys: readonly string[];
    readonly defaults: readonly number[];
  };
  readonly r: {
    readonly keys: readonly string[];
    readonly defaults: readonly number[];
  };
}

/**
 * Canonical run-wire diagonal layouts.  Keeping this outside the component
 * makes every backend transition use the same dimensional contract as the
 * editor and the Python factory (Rule #14 / Rule #23).
 */
export const NAVIGATION_DIAGONAL_LAYOUTS: Readonly<
  Partial<Record<NavigationBackend, NavigationDiagonalLayout>>
> = Object.freeze({
  ekf15: {
    q: {
      keys: [
        "accel_noise_density",
        "gyro_noise_density",
        "accel_bias_rw",
        "gyro_bias_rw",
      ],
      defaults: [0.05, 0.005, 1e-4, 1e-6],
    },
    r: {
      keys: ["gps_pos_var", "gps_vel_var", "baro_var"],
      defaults: [4.0, 0.04, 1.0],
    },
  },
  ukf15: {
    q: {
      keys: [
        "accel_noise_density",
        "gyro_noise_density",
        "accel_bias_rw",
        "gyro_bias_rw",
      ],
      defaults: [0.05, 0.005, 1e-4, 1e-6],
    },
    r: {
      keys: ["gps_pos_var", "gps_vel_var", "baro_var"],
      defaults: [4.0, 0.04, 1.0],
    },
  },
  ckf15: {
    q: {
      keys: [
        "accel_noise_density",
        "gyro_noise_density",
        "accel_bias_rw",
        "gyro_bias_rw",
      ],
      defaults: [0.05, 0.005, 1e-4, 1e-6],
    },
    r: {
      keys: ["gps_pos_var", "gps_vel_var", "baro_var"],
      defaults: [4.0, 0.04, 1.0],
    },
  },
  ekf22: {
    q: {
      keys: [
        "accel_noise_density",
        "gyro_noise_density",
        "accel_bias_rw",
        "gyro_bias_rw",
        "mag_earth_rw",
        "mag_bias_rw",
        "baro_bias_rw",
      ],
      defaults: [0.05, 0.005, 1e-4, 1e-6, 1e-6, 1e-8, 1e-6],
    },
    r: {
      keys: ["gps_pos_var", "gps_vel_var", "baro_var", "mag_var"],
      defaults: [4.0, 0.04, 1.0, 0.01],
    },
  },
});

function resizePositiveDiagonal(
  current: readonly number[] | null | undefined,
  defaults: readonly number[],
): number[] {
  return defaults.map((fallback, index) => {
    const value = current?.[index];
    return typeof value === "number" && Number.isFinite(value) && value > 0
      ? value
      : fallback;
  });
}

function resizePersistDiagonal(
  current: readonly number[] | null | undefined,
  defaults: readonly number[],
  length: number,
): number[] {
  const tailFallback = defaults[defaults.length - 1] ?? 0;
  return Array.from({ length }, (_, index) => {
    const value = current?.[index];
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return value;
    }
    return defaults[index] ?? tailFallback;
  });
}

function isNavigationChainConfig(
  value: NavigationSpec["chain"],
): value is NonNullable<NavigationSpec["chain"]> {
  if (!value || !Array.isArray(value.stages)) return false;
  if (value.stages.length < 1 || value.stages.length > 8) return false;
  if (!Number.isFinite(value.wcetBudgetUs)) return false;
  if (value.policy !== "phase_priority" && value.policy !== "wcet_only") {
    return false;
  }
  const seen = new Set<string>();
  let enabled = false;
  for (const stage of value.stages) {
    if (!(stage.backend in NAVIGATION_DIAGONAL_LAYOUTS)) return false;
    if (
      stage.phase !== null &&
      stage.phase !== "boost" &&
      stage.phase !== "coast" &&
      stage.phase !== "terminal"
    ) {
      return false;
    }
    if (typeof stage.enabled !== "boolean" || seen.has(stage.backend)) {
      return false;
    }
    seen.add(stage.backend);
    enabled ||= stage.enabled;
  }
  return enabled;
}

/**
 * Atomically change estimator backend and reshape the associated Q/R wire
 * arrays. Shared entries retain the operator's tuning; target-only entries
 * receive canonical defaults; surplus entries are removed. Consequently no
 * UI transition can emit a dimensionally invalid request (Rule #15).
 */
export function transitionNavigationBackend(
  current: NavigationSpec,
  backend: NavigationBackend,
): NavigationSpec {
  const next: NavigationSpec = { ...current, backend };
  if (backend === "chain") {
    next.chain = current.backend === "chain" && isNavigationChainConfig(current.chain)
      ? {
          ...current.chain,
          stages: current.chain.stages.map((stage) => ({ ...stage })),
        }
      : defaultNavigationChainConfig();
  } else {
    delete next.chain;
  }
  // `q`/`r` are the signed/persisted covariance representation. They are not
  // the run-wire tuning below, but the target backend still imposes a strict
  // dimension (EKF22: 22/10; every other backend: 15/6). Resize both
  // representations in this one transition so a run-valid edit cannot leave
  // a sign-invalid draft behind.
  const persistDefaults = defaultNavigationSpec();
  const persistQSize = backend === "ekf22" ? 22 : 15;
  const persistRSize = backend === "ekf22" ? 10 : 6;
  next.q = resizePersistDiagonal(current.q, persistDefaults.q, persistQSize);
  next.r = resizePersistDiagonal(current.r, persistDefaults.r, persistRSize);
  const layout = NAVIGATION_DIAGONAL_LAYOUTS[backend];
  if (!layout) return next;
  next.ekfQDiag = resizePositiveDiagonal(current.ekfQDiag, layout.q.defaults);
  next.ekfRDiag = resizePositiveDiagonal(current.ekfRDiag, layout.r.defaults);
  return next;
}

/** Repair persisted/scenario snapshots before they become observable. */
export function reconcileNavigationSelection(
  current: NavigationSpec,
): NavigationSpec {
  return transitionNavigationBackend(current, current.backend);
}
