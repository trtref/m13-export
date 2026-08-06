<script setup lang="ts">
/**
 * J-AERO-UI-VISIBILITY (2026-06-03) — Catalog aero data pre-flight panel.
 *
 * Renders the load state of every catalog CSV the runtime will consume,
 * BEFORE the operator presses Run. Pre-fix the Page 1.5 Aerodynamics page
 * had no UI affordance for "the catalog CSV is already loaded and ready" —
 * the only visible feedback was the post-run `AeroReportPanel` in Stage 4.
 * Operators on freshly-cloned catalogs assumed they had to upload something,
 * or — worse — assumed synthetic fall-back was their data when the real
 * catalog CSV had silently failed grid integrity (the 8 known
 * sparse legacy catalog families in
 * `MOCK_DEBT::csv-grid-completeness`).
 *
 * This panel closes the Rule #36 + Rule #16 gap on the AUTHORING side:
 * the operator now sees the catalog's load state without having to launch
 * a run + open Stage 4. Three visual states drive the banner colour:
 *
 *   * `catalog_ready`  → emerald (all in-scope files parsed successfully)
 *   * `partial`        → amber (some optional missing or ≥1 malformed)
 *   * `synthetic_only` → red (no aero_coeffs.csv; analytical fall-back)
 *
 * The panel is reactive: it re-fetches whenever `cloneSource` changes (the
 * operator clones a different library rocket). It also no-ops cleanly when
 * `cloneSource` is null (scratch authoring — no catalog data to load).
 *
 * @req SR-AERO-UI-VISIBILITY-001 Rule #16 + Rule #36 + Rule #13 + Rule #34
 */
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import {
  CheckCircle2,
  AlertTriangle,
  ChevronDown,
  XCircle,
  Database,
  HelpCircle,
  FileWarning,
  Loader2,
  Library,
  Upload,
  ArrowRight,
  Eye,
  Pencil,
  Activity,
  CircleSlash2,
} from "lucide-vue-next";
import {
  fetchAeroStatus,
  type AeroStatus,
  type AeroRuntimeCapability,
  type CatalogCsvStatus,
} from "@/api/rockets";
import CatalogCsvViewer from "@/views/stage1/CatalogCsvViewer.vue";
import type { ParsedAeroGrid } from "@/types/vehicle";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  /**
   * Catalog rocket id to query. When null/undefined (scratch authoring
   * with no `cloneSource`), the panel renders a neutral "synthetic mode"
   * notice instead of attempting a fetch.
   */
  cloneSource: string | null | undefined;
  /**
   * Allows Page 1.5 forks to turn the catalog aero_coeffs viewer into an
   * override editor. Locked catalog references pass false: data remains
   * inspectable but cannot mutate the draft.
   */
  editable?: boolean;
  /**
   * J-CAT-DOMAIN-SPLIT (2026-06-21) — restrict the panel to a subset of
   * CSV kinds.
   *
   * The catalog ships 7 CSV files but their domains are heterogeneous:
   * 6 describe aerodynamics (aero_coeffs / damping_coeffs / roll_aero /
   * ca_3d_motor_on / ca_3d_motor_off / fin_deflection) and 1 describes
   * propulsion (thrust_curve). Showing all 7 under the AERODYNAMICS page
   * (Page 1.5) was a UX taxonomy error: an operator looking at the aero
   * card would see `thrust_curve · missing` and reasonably wonder which
   * aero coefficient that was. Worse, the aggregate banner could turn
   * amber because of a propulsion-only gap that has nothing to do with
   * the aero pre-flight check.
   *
   * When `kinds` is provided the panel filters BOTH the per-row list and
   * the aggregate banner reasoning to ONLY consider that subset — so the
   * aero page becomes honest about aero readiness, and a thrust-only
   * mount on the Propulsion page (Page 1.3) becomes honest about thrust
   * readiness. Omitting the prop preserves the legacy "show all 7"
   * behaviour for any caller that wants the full catalog overview.
   */
  kinds?: ReadonlyArray<CatalogCsvStatus["kind"]>;
  /** Zero-based stage selected by the shared StageTabPicker. */
  stageIndex?: number;
}>();

const router = useRouter();

/**
 * UX entry-points exposed in the scratch banner. Two flows close the gap
 * between "I see the panel says scratch" and "I know what to click to get
 * real data":
 *
 *   1. Browse catalog → router.push('/library') opens the rocket library
 *      picker. Picking a rocket sets both `source: 'clone'` and
 *      `cloneSource: <id>` atomically (vehicleDraftFromSpec), and the
 *      panel auto-refreshes via the cloneSource watcher.
 *   2. Upload custom CSV → emit('focus-override') so the parent page can
 *      scroll/focus the AeroOverrideSelector (which has the "Custom CSV"
 *      button that opens the upload dialog).
 */
const emit = defineEmits<{
  (e: "focus-override"): void;
  /**
   * J-AERO-EDIT-UPLIFT — requested from the panel's "Edit tables" button so
   * the parent page opens the comprehensive aero-table editor. Editing now
   * lives with the catalog data surface (the upper panel), not a duplicate
   * lower summary.
   */
  (e: "request-table-edit"): void;
  /**
   * J-CAT-EDIT — bubbled up from `CatalogCsvViewer` when the operator
   * applies cell edits to the aero_coeffs grid. The parent page wires
   * the payload into the vehicle draft's `aerodynamics.csvFilename` +
   * `csvGrid` and flips `preset='custom-csv'` so the next run carries
   * the overlay as `RunRequest.aero_override`.
   */
  (
    e: "apply-aero-override",
    payload: {
      csvGrid: ParsedAeroGrid;
      filename: string;
      /**
       * J-CAT-VALIDATION — un-edited catalog grid for the validator's
       * drift / isolated-edit pass. `null` when the catalog payload was
       * thin or truncated (diff is then skipped, honest fallback).
       */
      baseline: ParsedAeroGrid | null;
    },
  ): void;
  (
    e: "status-state",
    value: {
      status: AeroStatus | null;
      loading: boolean;
      error: string | null;
    },
  ): void;
}>();

function openLibrary() {
  router.push({ name: "rocket-library" });
}

function focusOverride() {
  emit("focus-override");
}

const status = ref<AeroStatus | null>(null);
const loading = ref<boolean>(false);
const error = ref<string | null>(null);
const rowsExpanded = ref<boolean>(false);
let refreshGeneration = 0;

function hasValidDampingSemantics(row: CatalogCsvStatus): boolean {
  if (row.kind !== "damping_coeffs" || row.status !== "loaded") return true;
  const units = row.coefficient_rate_units as unknown;
  const source = row.coefficient_rate_units_source as unknown;
  return (
    (units === "per_radian" || units === "per_degree") &&
    (source === "catalog" || source === "default")
  );
}

/**
 * J-CAT-BROWSE — per-row catalog CSV viewer toggle.
 *
 * Tracks which kinds the operator has expanded into the `CatalogCsvViewer`.
 * Only loaded rows are expandable; missing/malformed rows have no data to
 * show. Kept as a Set so toggling is O(1) and multiple rows can stay open
 * (operators routinely cross-read aero_coeffs vs damping_coeffs).
 */
const viewedKinds = ref<Set<CatalogCsvStatus["kind"]>>(new Set());

function toggleViewed(kind: CatalogCsvStatus["kind"]): void {
  const next = new Set(viewedKinds.value);
  if (next.has(kind)) {
    next.delete(kind);
  } else {
    next.add(kind);
  }
  viewedKinds.value = next;
}

async function refresh(
  rocketId: string | null | undefined,
  stageIndex: number,
): Promise<void> {
  const generation = ++refreshGeneration;
  if (!rocketId) {
    status.value = null;
    loading.value = false;
    error.value = null;
    return;
  }
  loading.value = true;
  error.value = null;
  try {
    const next = await fetchAeroStatus(rocketId, stageIndex);
    if (generation !== refreshGeneration) return;
    status.value = next;
  } catch (e) {
    if (generation !== refreshGeneration) return;
    error.value = e instanceof Error ? e.message : String(e);
    status.value = null;
  } finally {
    if (generation === refreshGeneration) loading.value = false;
  }
}

// Reactive re-fetch: re-runs whenever the operator clones a different
// library rocket. The `immediate: true` flag triggers the initial fetch
// on mount so the panel populates without waiting for a cloneSource change.
watch(
  () => [props.cloneSource, props.stageIndex ?? 0] as const,
  ([nextRocket, nextStage]) => {
    // Rocket and stage identity change atomically: close viewers and clear
    // the prior payload before fetching so booster rows can never flash under
    // the warhead badge (Rule #73 / #89 display atomicity).
    viewedKinds.value = new Set();
    status.value = null;
    void refresh(nextRocket, nextStage);
  },
  { immediate: true },
);
watch(
  status,
  (next) => {
    rowsExpanded.value = Boolean(
      next &&
      (next.overall !== "catalog_ready" ||
        next.files.some((row) => !hasValidDampingSemantics(row))),
    );
  },
  { immediate: true },
);
watch(
  [status, loading, error],
  ([nextStatus, nextLoading, nextError]) => {
    emit("status-state", {
      status: nextStatus,
      loading: nextLoading,
      error: nextError,
    });
  },
  { immediate: true },
);

// ── Display helpers ──────────────────────────────────────────────────────

/** Canonical human label for each CSV kind (matches the wizard's vocabulary). */
const KIND_LABEL_KEYS: Record<CatalogCsvStatus["kind"], string> = {
  aero_coeffs: "catalogDataStatus.kind.aeroCoeffs",
  damping_coeffs: "catalogDataStatus.kind.dampingCoeffs",
  roll_aero: "catalogDataStatus.kind.rollAero",
  ca_3d_motor_on: "catalogDataStatus.kind.dragMotorOn",
  ca_3d_motor_off: "catalogDataStatus.kind.dragMotorOff",
  fin_deflection: "catalogDataStatus.kind.finDeflection",
  fin_deflection_drag: "catalogDataStatus.kind.finDeflectionDrag",
  launcher_support_caa: "catalogDataStatus.kind.launcherSupportCaa",
  thrust_curve: "catalogDataStatus.kind.thrustCurve",
};

const CAPABILITY_LABEL_KEYS: Record<AeroRuntimeCapability["kind"], string> = {
  fin_control: "catalogDataStatus.capability.finControl",
  fin_drag: "catalogDataStatus.capability.finDrag",
  hinge_moment: "catalogDataStatus.capability.hingeMoment",
  bending_load: "catalogDataStatus.capability.bendingLoad",
};

function capabilityTone(capability: AeroRuntimeCapability) {
  if (capability.state === "runtime_live") {
    return { Icon: CheckCircle2, cls: "text-emerald-400" };
  }
  if (capability.state === "unsupported") {
    return { Icon: CircleSlash2, cls: "text-amber-400" };
  }
  return { Icon: HelpCircle, cls: "text-text-muted" };
}

function capabilityStateLabel(capability: AeroRuntimeCapability): string {
  return t(`catalogDataStatus.capabilityState.${capability.state}`);
}

function capabilityReason(capability: AeroRuntimeCapability): string {
  const key = `catalogDataStatus.capabilityReason.${capability.kind}.${capability.state}`;
  const localized = t(key);
  return localized === key ? (capability.reason ?? "") : localized;
}

/** Which kinds are REQUIRED vs OPTIONAL — drives the "missing → red vs amber"
 * decision when the file is absent. Mirrors the server-side aggregation
 * logic in `_build_aero_status`. */
const REQUIRED_KINDS = new Set<CatalogCsvStatus["kind"]>([
  "aero_coeffs",
  "thrust_curve",
]);

/**
 * launcher_support_caa is deliberately optional at vehicle level. An
 * undeclared row (missing + no filename) means "this rocket uses the normal
 * physical-force launcher path", not degraded catalog readiness. A declared
 * filename that is missing on disk still degrades loudly.
 */
function isValidOptionalAbsence(row: CatalogCsvStatus): boolean {
  return (
    row.kind === "launcher_support_caa" &&
    row.status === "missing" &&
    !row.filename
  );
}

/**
 * J-CAT-DOMAIN-SPLIT — apply the optional `kinds` filter to the
 * server-returned status before any rendering/aggregation reads it.
 * Returns the same `AeroStatus` shape (so downstream code stays
 * unchanged) but with `files` narrowed to the subset and `overall`
 * recomputed from that subset alone. When `kinds` is omitted the
 * server status passes through unchanged (legacy behaviour).
 */
const filteredStatus = computed<AeroStatus | null>(() => {
  const s = status.value;
  if (!s) return null;
  const allow =
    props.kinds && props.kinds.length > 0
      ? new Set<CatalogCsvStatus["kind"]>(props.kinds)
      : null;
  const files = s.files
    .filter((row) => !allow || allow.has(row.kind))
    .map((row): CatalogCsvStatus => {
      if (hasValidDampingSemantics(row)) return row;
      return {
        ...row,
        status: "malformed",
        error_detail: t("catalogDataStatus.detail.dampingUnitsMissing"),
      };
    });
  // Recompute the aggregate banner over the FILTERED set so an
  // aero-only mount never turns amber because of a propulsion gap (and
  // vice versa). Logic mirrors `_build_aero_status` server-side: any
  // required kind missing/malformed ⇒ synthetic_only; any non-loaded
  // row at all ⇒ partial; otherwise catalog_ready.
  let overall: AeroStatus["overall"] = "catalog_ready";
  const requiredInScope = files.filter((row) => REQUIRED_KINDS.has(row.kind));
  const anyRequiredMissing = requiredInScope.some(
    (row) => row.status !== "loaded",
  );
  if (anyRequiredMissing) {
    overall = "synthetic_only";
  } else if (
    files.some(
      (row) => row.status !== "loaded" && !isValidOptionalAbsence(row),
    )
  ) {
    overall = "partial";
  }
  return { ...s, files, overall };
});

const dampingSemanticRow = computed(
  () =>
    filteredStatus.value?.files.find((row) => row.kind === "damping_coeffs") ??
    null,
);

const dampingSemanticLabel = computed(() => {
  const row = dampingSemanticRow.value;
  if (!row || row.status !== "loaded" || !hasValidDampingSemantics(row)) {
    return t("catalogDataStatus.dampingSemanticMissing");
  }
  return `${row.coefficient_rate_units} · ${row.coefficient_rate_units_source}`;
});

/**
 * J-RULE113.AERO-SEMANTICS — read-only aero interpretation scalars surfaced
 * beside the aero deck so the operator sees the effective moment-reduction
 * station + low-Mach extrapolation policy with provenance (Rule #113). The
 * catalog authors these values; the C++ `AerodynamicsConfig` consumes them.
 */
const momentReferenceLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  if (s.moment_reference_semantics === "coefficient_about_live_cg") {
    return t("catalogDataStatus.momentReferenceLiveCg", {
      source: t(
        `catalogDataStatus.source.${s.moment_reference_semantics_source}`,
      ),
    });
  }
  if (
    s.moment_reference_point_source === "catalog" &&
    s.moment_reference_point_m !== null
  ) {
    return t("catalogDataStatus.momentReferenceCatalog", {
      value: s.moment_reference_point_m.toFixed(3),
    });
  }
  return t("catalogDataStatus.momentReferenceDefault");
});

const lowMachPolicyLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const policy = t(`catalogDataStatus.lowMachPolicy.${s.low_mach_policy}`);
  const source = t(`catalogDataStatus.source.${s.low_mach_policy_source}`);
  return `${policy} · ${source}`;
});

const staticAlphaPolicyLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const policy = t(
    `catalogDataStatus.staticAlphaPolicy.${s.static_alpha_policy}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.static_alpha_policy_source}`,
  );
  return `${policy} · ${source}`;
});

const sideslipAnglePolicyLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const policy = t(
    `catalogDataStatus.sideslipAnglePolicy.${s.sideslip_angle_policy}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.sideslip_angle_policy_source}`,
  );
  return `${policy} · ${source}`;
});

const forceApplicationPolicyLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const policy = t(
    `catalogDataStatus.forceApplicationPolicy.${s.force_application_policy}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.force_application_policy_source}`,
  );
  return `${policy} · ${source}`;
});

const caReynoldsCoordinateLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const coordinate = t(
    `catalogDataStatus.caReynoldsCoordinate.${s.ca_reynolds_coordinate}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.ca_reynolds_coordinate_source}`,
  );
  return `${coordinate} · ${source}`;
});

/**
 * J-RULE113.PARSER-REACH — the remaining interpretation scalars the parser
 * reads with defaults. Surfaced with effective value + source so the operator
 * sees them even when the catalog is silent (the parser applies the default,
 * so the field still changes the physics).
 */
const dampingRateReferenceLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const frame = t(
    `catalogDataStatus.dampingRateReference.${s.damping_rate_reference}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.damping_rate_reference_source}`,
  );
  return `${frame} · ${source}`;
});

const inertiaInterpolationLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const policy = t(
    `catalogDataStatus.inertiaInterpolation.${s.inertia_interpolation}`,
  );
  const source = t(
    `catalogDataStatus.source.${s.inertia_interpolation_source}`,
  );
  return `${policy} · ${source}`;
});

const inertiaDerivativeLabel = computed<string | null>(() => {
  const s = filteredStatus.value;
  if (!s) return null;
  const state = t(
    `catalogDataStatus.inertiaDerivative.${
      s.use_inertia_derivative ? "enabled" : "disabled"
    }`,
  );
  const source = t(
    `catalogDataStatus.source.${s.use_inertia_derivative_source}`,
  );
  return `${state} · ${source}`;
});

function rowIcon(row: CatalogCsvStatus) {
  if (row.status === "loaded")
    return { Icon: CheckCircle2, cls: "text-emerald-500" };
  if (row.status === "malformed") return { Icon: XCircle, cls: "text-red-500" };
  // missing — optional kinds get a soft "info" tone, required get amber warn
  return REQUIRED_KINDS.has(row.kind)
    ? { Icon: AlertTriangle, cls: "text-amber-500" }
    : { Icon: HelpCircle, cls: "text-text-muted" };
}

function rowLabel(row: CatalogCsvStatus): string {
  return t(KIND_LABEL_KEYS[row.kind]);
}

function rowStatusLabel(row: CatalogCsvStatus): string {
  return t(`catalogDataStatus.status.${row.status}`);
}

const loadedFileCount = computed(
  () =>
    filteredStatus.value?.files.filter((row) => row.status === "loaded")
      .length ?? 0,
);

const fallbackFileCount = computed(
  () =>
    filteredStatus.value?.files.filter(
      (row) => row.status !== "loaded" && !isValidOptionalAbsence(row),
    )
      .length ?? 0,
);

/**
 * J-CAT-DOMAIN-SPLIT — required kinds intersected with the panel's scope.
 * Aero-only mount sees {aero_coeffs}; propulsion-only sees {thrust_curve}.
 * The pill "Required: K/N" reads honestly against the filtered scope —
 * otherwise the aero page would say "1/2 required loaded" while showing
 * only 1 required kind (aero_coeffs), confusing the operator with a
 * propulsion-required count they cannot influence here.
 */
const requiredKindsInScope = computed<Set<CatalogCsvStatus["kind"]>>(() => {
  if (!props.kinds || props.kinds.length === 0) return REQUIRED_KINDS;
  const allow = new Set<CatalogCsvStatus["kind"]>(props.kinds);
  return new Set([...REQUIRED_KINDS].filter((k) => allow.has(k)));
});

const requiredLoadedCount = computed(
  () =>
    filteredStatus.value?.files.filter(
      (row) =>
        requiredKindsInScope.value.has(row.kind) && row.status === "loaded",
    ).length ?? 0,
);

const summaryTone = computed(() => {
  if (!filteredStatus.value)
    return "text-text-secondary border-line bg-graphite-surface/20";
  if (filteredStatus.value.overall === "catalog_ready") {
    return "border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400";
  }
  if (filteredStatus.value.overall === "partial") {
    return "border-amber-500/25 bg-amber-500/[0.06] text-amber-400";
  }
  return "border-red-500/25 bg-red-500/[0.06] text-red-400";
});

function localizeRuntimeDetail(detail: string): string {
  const peakBurnImpulse = detail.match(
    /^Peak:\s*([^·]+)\s*·\s*burn\s*([^·]+)\s*·\s*impulse\s*(.+)$/i,
  );
  if (peakBurnImpulse) {
    return t("catalogDataStatus.detail.peakBurnImpulse", {
      peak: peakBurnImpulse[1].trim(),
      burn: peakBurnImpulse[2].trim(),
      impulse: peakBurnImpulse[3].trim(),
    });
  }

  const peakBurn = detail.match(/^Peak:\s*([^·]+)\s*·\s*burn\s*(.+)$/i);
  if (peakBurn) {
    return t("catalogDataStatus.detail.peakBurn", {
      peak: peakBurn[1].trim(),
      burn: peakBurn[2].trim(),
    });
  }

  const samples = detail.match(/^([\d,]+)\s+samples$/i);
  if (samples) {
    return t("catalogDataStatus.detail.samples", { n: samples[1] });
  }

  const machAlpha = detail.match(
    /^(\d+)\s+Mach\s*×\s*(\d+)\s+α\s*=\s*(\d+)\s+cells$/i,
  );
  if (machAlpha) {
    return t("catalogDataStatus.detail.machAlphaCells", {
      mach: machAlpha[1],
      axis: machAlpha[2],
      cells: machAlpha[3],
    });
  }

  const machDelta = detail.match(
    /^(\d+)\s+Mach\s*×\s*(\d+)\s+δ\s*=\s*(\d+)\s+cells$/i,
  );
  if (machDelta) {
    return t("catalogDataStatus.detail.machDeltaCells", {
      mach: machDelta[1],
      axis: machDelta[2],
      cells: machDelta[3],
    });
  }

  return detail;
}

function rowDescription(row: CatalogCsvStatus): string {
  if (row.status === "malformed") {
    return row.error_detail
      ? t("catalogDataStatus.detail.parserFailedWithDetail", {
          detail: row.error_detail,
        })
      : t("catalogDataStatus.detail.parserFailed");
  }
  if (row.status === "missing") {
    // J-CAT-DOMAIN-SPLIT — read against requiredKindsInScope so a row
    // that is "required globally but optional within this panel's
    // domain" (e.g. thrust_curve on a hypothetical sub-aero mount)
    // narrates honestly. With the default un-filtered set, behaviour
    // matches the legacy un-scoped version.
    if (requiredKindsInScope.value.has(row.kind)) {
      return t("catalogDataStatus.detail.notDeclaredSynthetic");
    }
    return t("catalogDataStatus.detail.notDeclaredNoop");
  }
  // loaded
  const parts: string[] = [];
  if (row.peak_label) parts.push(localizeRuntimeDetail(row.peak_label));
  else if (row.grid_dims) parts.push(localizeRuntimeDetail(row.grid_dims));
  if (row.filename) {
    parts.push(
      t("catalogDataStatus.detail.filename", { filename: row.filename }),
    );
  }
  return parts.join(" ");
}

// ── Aggregate banner ─────────────────────────────────────────────────────

const bannerKind = computed<
  "catalog_ready" | "partial" | "synthetic_only" | "scratch"
>(() => {
  // J-CLONESOURCE-OPT-OUT: reads the prop, not draft — caller is responsible for the lineage gate
  if (!props.cloneSource) return "scratch";
  return filteredStatus.value?.overall ?? "scratch";
});

const BANNER_THEMES = {
  catalog_ready: {
    Icon: CheckCircle2,
    border: "border-emerald-600/30",
    bg: "bg-emerald-600/[0.05]",
    iconCls: "text-emerald-500",
    titleKey: "catalogDataStatus.banner.ready",
  },
  partial: {
    Icon: FileWarning,
    border: "border-amber-500/30",
    bg: "bg-amber-500/[0.05]",
    iconCls: "text-amber-500",
    titleKey: "catalogDataStatus.banner.partial",
  },
  synthetic_only: {
    Icon: XCircle,
    border: "border-red-500/30",
    bg: "bg-red-500/[0.05]",
    iconCls: "text-red-500",
    titleKey: "catalogDataStatus.banner.synthetic",
  },
  scratch: {
    Icon: HelpCircle,
    border: "border-text-muted/30",
    bg: "bg-graphite-surface/20",
    iconCls: "text-text-secondary",
    titleKey: "catalogDataStatus.banner.scratch",
  },
} as const;

const bannerTheme = computed(() => BANNER_THEMES[bannerKind.value]);

const bannerTitle = computed(() => {
  if (loading.value) return t("catalogDataStatus.loadingStageTitle");
  if (error.value) return t("catalogDataStatus.loadErrorTitle");
  return t(bannerTheme.value.titleKey);
});

const showScratchState = computed(
  () => !props.cloneSource && !loading.value && !error.value,
);

const isPropulsionOnlyScope = computed(
  () => props.kinds?.length === 1 && props.kinds[0] === "thrust_curve",
);

const showRuntimeCapabilities = computed(
  () =>
    !isPropulsionOnlyScope.value &&
    Boolean(filteredStatus.value?.capabilities.length),
);

const scratchAdvisoryKey = computed(() =>
  isPropulsionOnlyScope.value
    ? "catalogDataStatus.advisory.scratchPropulsion"
    : "catalogDataStatus.advisory.scratch",
);

const scratchUploadLabelKey = computed(() =>
  isPropulsionOnlyScope.value
    ? "catalogDataStatus.actionUploadThrustCsv"
    : "catalogDataStatus.actionUpload",
);

const scratchTipBodyKey = computed(() =>
  isPropulsionOnlyScope.value
    ? "catalogDataStatus.tipBodyPropulsion"
    : "catalogDataStatus.tipBody",
);

const statusAdvisory = computed(() => {
  if (!filteredStatus.value) return "";
  if (filteredStatus.value.overall === "catalog_ready") {
    return t("catalogDataStatus.advisory.ready", {
      count: filteredStatus.value.files.length,
    });
  }
  if (filteredStatus.value.overall === "partial") {
    return t("catalogDataStatus.advisory.partial");
  }
  return t("catalogDataStatus.advisory.synthetic");
});
</script>

<template>
  <section
    data-testid="catalog-data-status-panel"
    class="space-y-3 rounded-md border px-4 py-3.5"
    :class="[bannerTheme.border, bannerTheme.bg]"
    role="region"
    aria-labelledby="catalog-data-status-heading"
  >
    <!-- ── Banner header ────────────────────────────────────────── -->
    <div class="flex flex-wrap items-start gap-3">
      <component
        :is="bannerTheme.Icon"
        :size="18"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0"
        :class="bannerTheme.iconCls"
      />
      <div class="min-w-0 flex-1 space-y-1">
        <h3
          id="catalog-data-status-heading"
          class="font-display text-sm font-medium"
          :class="bannerTheme.iconCls"
          data-testid="catalog-data-status-title"
        >
          {{ bannerTitle }}
        </h3>
        <p
          v-if="showScratchState"
          class="text-xs leading-relaxed text-text-secondary"
          data-testid="catalog-data-status-advisory"
        >
          {{ t(scratchAdvisoryKey) }}
        </p>
        <!-- ── Action buttons for scratch state ──────────────────── -->
        <div
          v-if="showScratchState"
          class="mt-3 flex flex-wrap gap-2"
          data-testid="catalog-data-status-actions"
        >
          <button
            type="button"
            class="group inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs font-medium text-accent transition-all hover:border-accent hover:bg-accent/[0.12]"
            data-testid="catalog-data-action-browse-catalog"
            @click="openLibrary"
          >
            <Library :size="13" :stroke-width="1.8" />
            {{ t("catalogDataStatus.actionBrowse") }}
            <ArrowRight
              :size="11"
              :stroke-width="1.8"
              class="opacity-60 transition-transform group-hover:translate-x-0.5"
            />
          </button>
          <button
            type="button"
            class="group inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs font-medium text-text-secondary transition-all hover:border-text-muted hover:bg-graphite-surface/60 hover:text-text-primary"
            data-testid="catalog-data-action-upload-csv"
            @click="focusOverride"
          >
            <Upload :size="13" :stroke-width="1.8" />
            {{ t(scratchUploadLabelKey) }}
          </button>
        </div>
        <p
          v-if="showScratchState"
          class="mt-2 text-xs leading-relaxed text-text-secondary"
          data-testid="catalog-data-status-hint"
        >
          <span class="font-medium">{{ t("catalogDataStatus.tipLabel") }}</span>
          {{ t(scratchTipBodyKey) }}
        </p>
        <p
          v-else-if="loading"
          class="flex items-center gap-1.5 text-xs text-text-secondary"
        >
          <Loader2 :size="11" :stroke-width="1.8" class="animate-spin" />
          {{ t("catalogDataStatus.loading") }}
        </p>
        <p
          v-else-if="error"
          class="text-2xs leading-relaxed text-red-400"
          data-testid="catalog-data-status-error"
        >
          {{ t("catalogDataStatus.loadFailed", { error }) }}
        </p>
        <p
          v-else-if="statusAdvisory"
          class="text-xs leading-relaxed text-text-secondary"
          data-testid="catalog-data-status-advisory"
        >
          {{ statusAdvisory }}
        </p>
      </div>
      <div
        v-if="filteredStatus"
        class="flex w-full flex-wrap items-center gap-1.5 pl-7 font-mono text-3xs uppercase tracking-wider text-text-secondary sm:w-auto sm:shrink-0 sm:justify-end sm:pl-0"
        data-testid="catalog-data-identity"
      >
        <span
          class="inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/40 px-2 py-1"
        >
          <Database :size="10" :stroke-width="1.8" />
          {{ filteredStatus.rocket_id }}
        </span>
        <span
          class="inline-flex items-center gap-1 rounded border border-accent/30 bg-accent/[0.06] px-2 py-1 text-accent"
          data-testid="catalog-data-active-stage"
        >
          <Activity :size="10" :stroke-width="1.8" />
          {{
            t("catalogDataStatus.stageBadge", {
              stage: filteredStatus.stage_id,
            })
          }}
        </span>
      </div>
    </div>

    <!-- ── Compact summary + expandable per-file rows ────────────── -->
    <div
      v-if="filteredStatus && filteredStatus.files.length > 0"
      class="space-y-3 border-t pt-3"
      :class="bannerTheme.border"
      data-testid="catalog-data-status-summary"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="summaryTone"
          data-testid="catalog-data-summary-loaded"
        >
          <CheckCircle2 :size="10" :stroke-width="1.8" />
          {{
            t("catalogDataStatus.summary.loaded", { count: loadedFileCount })
          }}
        </span>
        <span
          class="inline-flex items-center gap-1.5 rounded border border-line bg-graphite-surface/30 px-2.5 py-1 font-mono text-3xs uppercase tracking-wider text-text-secondary"
          data-testid="catalog-data-summary-fallbacks"
        >
          <FileWarning :size="10" :stroke-width="1.8" />
          {{
            t("catalogDataStatus.summary.fallbacks", {
              count: fallbackFileCount,
            })
          }}
        </span>
        <span
          class="inline-flex items-center gap-1.5 rounded border border-line bg-graphite-surface/30 px-2.5 py-1 font-mono text-3xs uppercase tracking-wider text-text-secondary"
          data-testid="catalog-data-summary-required"
        >
          <Database :size="10" :stroke-width="1.8" />
          {{
            t("catalogDataStatus.summary.required", {
              count: requiredLoadedCount,
              total: requiredKindsInScope.size,
            })
          }}
        </span>
        <span
          v-if="dampingSemanticRow"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            dampingSemanticRow.status === 'loaded'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-amber-500/30 bg-amber-500/[0.06] text-amber-400'
          "
          data-testid="catalog-data-damping-semantics-summary"
        >
          {{ t("catalogDataStatus.dampingBasis") }}:
          {{ dampingSemanticLabel }}
        </span>
        <span
          v-if="momentReferenceLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            (filteredStatus.moment_reference_semantics_source === 'catalog' ||
              filteredStatus.moment_reference_point_source === 'catalog')
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-moment-reference-summary"
        >
          {{ t("catalogDataStatus.momentReferenceBasis") }}:
          {{ momentReferenceLabel }}
        </span>
        <span
          v-if="lowMachPolicyLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.low_mach_policy_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-low-mach-policy-summary"
        >
          {{ t("catalogDataStatus.lowMachBasis") }}:
          {{ lowMachPolicyLabel }}
        </span>
        <span
          v-if="caReynoldsCoordinateLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.ca_reynolds_coordinate_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-ca-reynolds-coordinate-summary"
        >
          {{ t("catalogDataStatus.caReynoldsBasis") }}:
          {{ caReynoldsCoordinateLabel }}
        </span>
        <span
          v-if="staticAlphaPolicyLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.static_alpha_policy_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-static-alpha-policy-summary"
        >
          {{ t("catalogDataStatus.staticAlphaBasis") }}:
          {{ staticAlphaPolicyLabel }}
        </span>
        <span
          v-if="sideslipAnglePolicyLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.sideslip_angle_policy_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-sideslip-angle-policy-summary"
        >
          {{ t("catalogDataStatus.sideslipAngleBasis") }}:
          {{ sideslipAnglePolicyLabel }}
        </span>
        <span
          v-if="forceApplicationPolicyLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.force_application_policy_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-force-application-policy-summary"
        >
          {{ t("catalogDataStatus.forceApplicationBasis") }}:
          {{ forceApplicationPolicyLabel }}
        </span>
        <span
          v-if="dampingRateReferenceLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.damping_rate_reference_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-damping-rate-reference-summary"
        >
          {{ t("catalogDataStatus.dampingRateBasis") }}:
          {{ dampingRateReferenceLabel }}
        </span>
        <span
          v-if="inertiaInterpolationLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.inertia_interpolation_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-inertia-interpolation-summary"
        >
          {{ t("catalogDataStatus.inertiaInterpolationBasis") }}:
          {{ inertiaInterpolationLabel }}
        </span>
        <span
          v-if="inertiaDerivativeLabel"
          class="inline-flex items-center gap-1.5 rounded border px-2.5 py-1 font-mono text-3xs uppercase tracking-wider"
          :class="
            filteredStatus &&
            filteredStatus.use_inertia_derivative_source === 'catalog'
              ? 'border-emerald-600/25 bg-emerald-600/[0.06] text-emerald-400'
              : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
          data-testid="catalog-data-inertia-derivative-summary"
        >
          {{ t("catalogDataStatus.inertiaDerivativeBasis") }}:
          {{ inertiaDerivativeLabel }}
        </span>
        <button
          v-if="editable && filteredStatus"
          type="button"
          class="ml-auto inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-2.5 py-1 text-3xs font-medium uppercase tracking-wider text-accent transition-colors hover:border-accent hover:bg-accent/[0.16]"
          data-testid="catalog-data-edit-tables"
          @click="emit('request-table-edit')"
        >
          <Pencil :size="11" :stroke-width="1.8" />
          {{ t("catalogDataStatus.editTables") }}
        </button>
        <button
          type="button"
          class="ml-auto inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/30 px-2.5 py-1 text-3xs font-medium uppercase tracking-wider text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
          data-testid="catalog-data-details-toggle"
          :aria-expanded="rowsExpanded"
          :aria-controls="'catalog-data-status-rows'"
          @click="rowsExpanded = !rowsExpanded"
        >
          <ChevronDown
            :size="11"
            :stroke-width="1.8"
            class="transition-transform"
            :class="{ 'rotate-180': rowsExpanded }"
          />
          {{
            rowsExpanded
              ? t("catalogDataStatus.hideDetails")
              : t("catalogDataStatus.showDetails")
          }}
        </button>
      </div>
    </div>

    <ul
      v-if="filteredStatus && filteredStatus.files.length > 0 && rowsExpanded"
      id="catalog-data-status-rows"
      class="space-y-1.5 border-t pt-3"
      :class="bannerTheme.border"
      data-testid="catalog-data-status-rows"
      :aria-label="t('catalogDataStatus.rowsAria')"
    >
      <li
        v-for="row in filteredStatus.files"
        :key="row.kind"
        :data-testid="`catalog-data-row-${row.kind}`"
        :data-status="row.status"
        class="space-y-2 text-xs leading-relaxed"
      >
        <div class="flex items-start gap-3">
          <component
            :is="rowIcon(row).Icon"
            :size="13"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0"
            :class="rowIcon(row).cls"
          />
          <div class="flex-1 min-w-0">
            <div class="flex items-baseline gap-2">
              <span class="font-medium text-text-secondary">{{
                rowLabel(row)
              }}</span>
              <span
                class="font-mono text-3xs uppercase tracking-wider"
                :class="rowIcon(row).cls"
              >
                {{ rowStatusLabel(row) }}
              </span>
            </div>
            <div class="text-text-secondary">{{ rowDescription(row) }}</div>
            <div
              v-if="row.kind === 'damping_coeffs'"
              class="mt-1 inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-mono text-3xs uppercase tracking-wider"
              :class="
                row.status === 'loaded'
                  ? 'border-emerald-600/25 bg-emerald-600/[0.05] text-emerald-400'
                  : 'border-amber-500/30 bg-amber-500/[0.05] text-amber-400'
              "
              data-testid="catalog-data-damping-semantics-row"
            >
              {{ t("catalogDataStatus.dampingBasis") }}:
              {{ dampingSemanticLabel }}
            </div>
          </div>
          <!--
            J-CAT-BROWSE — per-row catalog data viewer toggle. Only loaded
            rows expose the button (there is nothing to browse on a missing
            or malformed file; the parser detail in `rowDescription` is the
            right surface for those states).
          -->
          <button
            v-if="
              row.status === 'loaded' &&
              filteredStatus &&
              filteredStatus.rocket_id
            "
            type="button"
            class="shrink-0 inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/40 px-2 py-0.5 text-3xs font-medium uppercase tracking-wider text-text-secondary transition-colors hover:border-accent hover:text-accent"
            :aria-pressed="viewedKinds.has(row.kind)"
            :aria-controls="`catalog-csv-viewer-${row.kind}`"
            :data-testid="`catalog-data-view-${row.kind}`"
            @click="toggleViewed(row.kind)"
          >
            <Eye :size="10" :stroke-width="1.8" />
            {{
              viewedKinds.has(row.kind)
                ? t("catalogDataStatus.hideRowData")
                : t("catalogDataStatus.viewRowData")
            }}
          </button>
        </div>
        <CatalogCsvViewer
          v-if="
            row.status === 'loaded' &&
            filteredStatus &&
            viewedKinds.has(row.kind)
          "
          :id="`catalog-csv-viewer-${row.kind}`"
          :rocket-id="filteredStatus.rocket_id"
          :stage-index="filteredStatus.stage_index"
          :kind="row.kind"
          :label="rowLabel(row)"
          :editable="props.editable === true && row.kind === 'aero_coeffs'"
          class="ml-6"
          @apply-override="(payload) => emit('apply-aero-override', payload)"
        />
      </li>
    </ul>

    <section
      v-if="filteredStatus && showRuntimeCapabilities"
      class="space-y-2 border-t pt-3"
      :class="bannerTheme.border"
      data-testid="catalog-runtime-capabilities"
      :aria-label="t('catalogDataStatus.runtimeChannels')"
    >
      <div class="flex items-center gap-2">
        <Activity :size="12" :stroke-width="1.8" class="text-text-secondary" />
        <h4
          class="font-display text-2xs font-medium uppercase tracking-wider text-text-secondary"
        >
          {{ t("catalogDataStatus.runtimeChannels") }}
        </h4>
      </div>
      <ul
        class="divide-y divide-line/35 rounded border border-line/60 bg-graphite-deeper/25"
      >
        <li
          v-for="capability in filteredStatus.capabilities"
          :key="capability.kind"
          class="flex items-start gap-3 px-3 py-2"
          :data-testid="`catalog-runtime-${capability.kind}`"
          :data-state="capability.state"
        >
          <component
            :is="capabilityTone(capability).Icon"
            :size="13"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0"
            :class="capabilityTone(capability).cls"
          />
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span class="text-xs font-medium text-text-secondary">
                {{ t(CAPABILITY_LABEL_KEYS[capability.kind]) }}
              </span>
              <span
                class="font-mono text-3xs uppercase tracking-wider"
                :class="capabilityTone(capability).cls"
              >
                {{ capabilityStateLabel(capability) }}
              </span>
              <span
                v-if="capability.filename"
                class="font-mono text-3xs text-text-muted"
              >
                {{ capability.filename }}
              </span>
            </div>
            <p
              v-if="capabilityReason(capability)"
              class="mt-0.5 text-2xs leading-relaxed text-text-muted"
            >
              {{ capabilityReason(capability) }}
            </p>
          </div>
        </li>
      </ul>
    </section>
  </section>
</template>
