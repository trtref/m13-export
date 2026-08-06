<script setup lang="ts">
/**
 * J-R7.21.16 — Schema-driven `launcher_config` form generator (G4 closure).
 *
 * Closes MOCK_DEBT::launcher-config-form-deferred (Finding #2 of the
 * Page 2.3 Rule #31 deep inspection — the MANUAL per-field override
 * half of G4). The PHYSICS-correctness half (auto-sized dimensions
 * from the rocket geometry) closed in J-R7.21.21-F3; this component
 * gives the operator the matching UI knob.
 *
 * What this component does
 * ------------------------
 * 1. Fetches the chosen archetype's full JSON Schema from
 *    `jihad_py.launchers.list()` via `/api/launchers` (the same Schema
 *    the C++ constructor validates against — single source of truth).
 * 2. Fetches AUTO-DERIVED values from
 *    `/api/launchers/{id}/derive` (the same helper
 *    `presets._resolve_launcher_config` calls server-side, Rule #23).
 * 3. Renders one `<input type="number">` per `properties` entry, with
 *    `min`/`max` from the schema bounds and an inline help line from
 *    `description`.
 * 4. PER-FIELD STATE — every field is one of two modes:
 *      * **Auto-sized** — `launcher_config[name]` equals the latest
 *        geometry-derived value. The input shows the value and an
 *        `<EstimateBadge label="auto"
 *        budget-pct=null>` next to it (Rule #34 — the operator must
 *        see that this is a design-time derivation captured by the mission).
 *      * **Manual** — `launcher_config[name]` is a number. The input
 *        shows the typed value, with an `<EstimateBadge>` swapped for
 *        a "✏ manual" pill + a ↺ "revert to auto" button that restores
 *        the current derived value inside the mission-owned config.
 * 5. SIGNED DRAFTS — when `MissionWizardLayout` provides
 *    `wizardSigned=true`, every input is `:disabled` + the revert
 *    buttons stay hidden (the mission is frozen).
 *
 * Why two sources of truth (schema + derive)?
 * -------------------------------------------
 * The schema bounds (`minimum`/`maximum`) clamp what the OPERATOR can
 * type — that's the C++ envelope (Rule #32 + Rule #12).
 * The derive call gives the starting value, which this form materialises
 * into the mission-owned payload before Page 2.3 can continue. The
 * trajectory solver therefore consumes the exact displayed artifact and
 * never needs a catalog fallback (Rule #36).
 *
 * Why persist the derived value?
 * ------------------------------
 * Reference generation is a sealed decision-artifact workflow. A render-only
 * placeholder allowed Page 2.3 to look complete while the operational solver
 * correctly rejected the missing mission-owned payload. Capturing the derived
 * snapshot makes display, signability, and execution consume one artifact.
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-TAX-001 Rule #16 Rule #34 Rule #36
 */
import { computed, inject, ref, watch, type Ref } from "vue";
import {
  ChevronDown,
  Gauge,
  Pencil,
  Rocket,
  Ruler,
  ShieldCheck,
  SlidersHorizontal,
  Wand,
} from "lucide-vue-next";

import EstimateBadge from "@/components/composer/EstimateBadge.vue";
import {
  materializeMissionOwnedLauncherConfig,
  replaceLauncherConfig,
} from "@/composers/launcherTypeTransition";
import { useI18n } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import {
  deriveLauncherConfig,
  fetchLauncherList,
  type DerivedFieldEntry,
  type LauncherEntry,
  type LauncherParamProperty,
} from "@/api/launchers";
import type { SimulationScenarioDraft } from "@/types/simulationScenario";
import type { LauncherArchetype } from "@/types/rocket";

const props = defineProps<{
  /** Currently selected archetype. `null` ⇒ no form. */
  archetype: LauncherArchetype | null;
  /** Rocket reference length (m), used for the auto-derive call. */
  rocketLengthM: number | null;
  /** Rocket body diameter (m), used for the auto-derive call. */
  rocketDiameterM: number | null;
}>();

const { t } = useI18n();
const mission = useSimulationScenarioStore();
// MissionWizardLayout provides `wizardSigned` (Rule #23 — same pattern
// as VehicleWizardLayout). When the mission is signed, every input is
// `:disabled` + revert buttons hide.
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const missionBaseline = inject<Ref<Readonly<SimulationScenarioDraft> | null>>(
  "missionBaseline",
  computed(() => null),
);

// ─── Registry fetch — cached across the page lifetime ──────────────

const registry = ref<readonly LauncherEntry[]>([]);
const registryError = ref<string | null>(null);
const registryLoading = ref(false);

async function loadRegistry(): Promise<void> {
  if (registry.value.length > 0 || registryLoading.value) return;
  registryLoading.value = true;
  try {
    const r = await fetchLauncherList();
    registry.value = r.archetypes;
    registryError.value = null;
  } catch (err) {
    registryError.value =
      err instanceof Error ? err.message : "failed to load launcher registry";
  } finally {
    registryLoading.value = false;
  }
}

void loadRegistry();

const entry = computed<LauncherEntry | null>(() => {
  if (props.archetype === null) return null;
  return registry.value.find((e) => e.id === props.archetype) ?? null;
});

/**
 * Ordered field list. The schema's `properties` is a JS object so
 * iteration order in the JSON is undefined per the spec — but the
 * required fields come first (most-physically-important by convention
 * in the C++ registry), then the optional fields in their declared
 * order. We surface that ordering explicitly so two browsers render
 * the form identically (Rule #20 — deterministic UI).
 */
const fieldOrder = computed<string[]>(() => {
  const e = entry.value;
  if (e === null) return [];
  const props = e.paramSchema.properties ?? {};
  const required = e.paramSchema.required ?? [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const name of required) {
    if (name in props && !seen.has(name)) {
      out.push(name);
      seen.add(name);
    }
  }
  for (const name of Object.keys(props)) {
    if (!seen.has(name)) {
      out.push(name);
      seen.add(name);
    }
  }
  return out;
});

// ─── Auto-derive — refetch when rocket geometry or archetype changes ─

const derived = ref<Record<string, DerivedFieldEntry>>({});
const deriveError = ref<string | null>(null);
const deriveLoading = ref(false);

async function refreshDerive(): Promise<void> {
  const a = props.archetype;
  const len = props.rocketLengthM;
  const diam = props.rocketDiameterM;
  const baseline = catalogLauncherConfig.value;
  const preferred = Object.keys(baseline).length > 0 ? { ...baseline } : null;
  if (
    a === null ||
    len === null ||
    diam === null ||
    !Number.isFinite(len) ||
    !Number.isFinite(diam) ||
    len <= 0 ||
    diam <= 0
  ) {
    derived.value = {};
    deriveError.value = null;
    materializeConfig(a, preferred, {});
    return;
  }
  deriveLoading.value = true;
  try {
    const r = await deriveLauncherConfig(a, {
      rocketLengthM: len,
      rocketDiameterM: diam,
    });
    derived.value = r.fields;
    deriveError.value = null;
    materializeConfig(
      a,
      preferred,
      Object.fromEntries(
        Object.entries(r.fields).map(([name, field]) => [name, field.value]),
      ),
    );
  } catch (err) {
    derived.value = {};
    deriveError.value =
      err instanceof Error ? err.message : "failed to derive launcher config";
  } finally {
    deriveLoading.value = false;
  }
}

// ─── launcher_config read/write helpers ────────────────────────────────
//
// Source of truth lives on `mission.draft.launchMode.launcher_config`.
// We read through a computed so the diff badges + the input bindings
// stay reactive, and write through a small helper that PATCHES the
// dict immutably (so the diff system sees the change).

const launcherConfig = computed<Record<string, unknown>>(() => {
  const lm = mission.draft.launchMode;
  if (lm === null) return {};
  const cfg = lm.launcher_config;
  if (cfg === undefined || cfg === null) return {};
  return cfg as unknown as Record<string, unknown>;
});

const catalogLauncherConfig = computed<Record<string, unknown>>(() => {
  const launchMode = missionBaseline.value?.launchMode;
  if (
    launchMode === null ||
    launchMode === undefined ||
    launchMode.launcher_type !== props.archetype ||
    launchMode.launcher_config === null ||
    launchMode.launcher_config === undefined
  ) {
    return {};
  }
  return launchMode.launcher_config as unknown as Record<string, unknown>;
});

function materializeConfig(
  archetype: LauncherArchetype | null,
  preferred: Record<string, unknown> | null,
  derivedSnapshot: Record<string, unknown>,
): void {
  if (isSigned.value || archetype === null) return;
  const lm = mission.draft.launchMode;
  // Async derive responses may arrive after the operator selected another
  // archetype. Never attach an old variant payload to the new discriminator.
  if (lm === null || lm.launcher_type !== archetype) return;
  const next = materializeMissionOwnedLauncherConfig(
    lm,
    archetype,
    preferred,
    derivedSnapshot,
  );
  if (next !== lm) {
    mission.update({ launchMode: next });
  }
}

watch(
  () => [props.archetype, props.rocketLengthM, props.rocketDiameterM] as const,
  () => {
    void refreshDerive();
  },
  { immediate: true },
);

function patchConfigValue(name: string, value: unknown | undefined): void {
  if (isSigned.value) return;
  if (props.archetype === null) return;
  const lm = mission.draft.launchMode;
  if (lm === null) return;
  // Immutable patch. Required geometry is restored by `revertField`; optional
  // values may be omitted while the non-free-body config object itself stays
  // mission-owned.
  const next: Record<string, unknown> = { ...launcherConfig.value };
  if (value === undefined || Number.isNaN(value)) {
    delete next[name];
  } else {
    next[name] = value;
  }
  mission.update({
    launchMode: replaceLauncherConfig(lm, props.archetype, next),
  });
}

function patchConfig(name: string, value: number | undefined): void {
  patchConfigValue(name, value);
}

type TriggerKind = "time" | "exit_velocity" | "thrust_to_weight";

const triggerSchema = computed<LauncherParamProperty | null>(() => {
  const prop = entry.value?.paramSchema.properties?.trigger;
  return prop?.type === "object" ? prop : null;
});

const triggerValue = computed<Record<string, unknown>>(() => {
  const value = launcherConfig.value.trigger;
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
});

const catalogTriggerValue = computed<Record<string, unknown>>(() => {
  const value = catalogLauncherConfig.value.trigger;
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
});

function triggerMatchesCatalog(): boolean {
  const current = triggerValue.value;
  const catalog = catalogTriggerValue.value;
  const keys = new Set([...Object.keys(current), ...Object.keys(catalog)]);
  return (
    keys.size > 0 &&
    [...keys].every((key) => Object.is(current[key], catalog[key]))
  );
}

function triggerKind(): TriggerKind {
  const value = triggerValue.value.kind;
  return value === "time" ||
    value === "exit_velocity" ||
    value === "thrust_to_weight"
    ? value
    : "exit_velocity";
}

function triggerNumber(name: "threshold" | "fallback_time_s"): string {
  const value = triggerValue.value[name];
  return typeof value === "number" && Number.isFinite(value)
    ? String(value)
    : "";
}

function patchTrigger(
  patch: Partial<Record<"kind" | "threshold" | "fallback_time_s", unknown>>,
): void {
  if (isSigned.value || props.archetype === null) return;
  const lm = mission.draft.launchMode;
  if (lm === null) return;
  const nextConfig: Record<string, unknown> = { ...launcherConfig.value };
  nextConfig.trigger = { ...triggerValue.value, ...patch };
  mission.update({
    launchMode: replaceLauncherConfig(lm, props.archetype, nextConfig),
  });
}

function onTriggerNumber(
  name: "threshold" | "fallback_time_s",
  raw: string,
): void {
  if (raw === "") return;
  const value = Number(raw);
  if (Number.isFinite(value)) {
    patchTrigger({ [name]: value });
  }
}

// ─── Per-field state ───────────────────────────────────────────────────

/** True iff the current stored number differs from the catalog baseline. */
function isManual(fieldName: string): boolean {
  const v = launcherConfig.value[fieldName];
  if (typeof v !== "number" || !Number.isFinite(v)) return false;
  const catalog = catalogLauncherConfig.value[fieldName];
  const auto = derivedValue(fieldName);
  return !(
    (typeof catalog === "number" && Object.is(v, catalog)) ||
    (auto !== undefined && Object.is(v, auto))
  );
}

/** True iff the field is carrying the unchanged catalog-authored value. */
function isCatalog(fieldName: string): boolean {
  const v = launcherConfig.value[fieldName];
  const catalog = catalogLauncherConfig.value[fieldName];
  return (
    typeof v === "number" &&
    Number.isFinite(v) &&
    typeof catalog === "number" &&
    Object.is(v, catalog)
  );
}

/** Stored mission-owned value. */
function manualValue(fieldName: string): number | undefined {
  const v = launcherConfig.value[fieldName];
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

/** Current auto-derived value (may be `undefined` for non-dimensional fields). */
function derivedValue(fieldName: string): number | undefined {
  const e = derived.value[fieldName];
  return e ? e.value : undefined;
}

/**
 * The value shown in the input is always the persisted mission-owned value.
 */
function inputValue(fieldName: string): string {
  const v = manualValue(fieldName);
  if (v === undefined) return "";
  return String(v);
}

function inputPlaceholder(fieldName: string): string {
  const v = derivedValue(fieldName);
  if (v === undefined) return "";
  // Three-decimal display matches the precision the auto-derive math
  // produces (rocket length × factor → typically 2-3 significant
  // decimals). Leading-trailing zeros stripped for readability.
  return String(Number(v.toFixed(3)));
}

function onInput(fieldName: string, raw: string): void {
  if (isSigned.value) return;
  // Empty input restores the catalog value when one exists; scratch missions
  // restore the current backend-derived mission-owned value.
  if (raw === "" || raw === "-") {
    revertField(fieldName);
    return;
  }
  const n = Number(raw);
  if (!Number.isFinite(n)) {
    // Invalid input — leave the previous value untouched. Browsers
    // already reject non-numeric chars on `<input type="number">`, so
    // this only catches NaN/Infinity sneaked in by a paste.
    return;
  }
  patchConfig(fieldName, n);
}

function revertField(fieldName: string): void {
  const catalog = catalogLauncherConfig.value[fieldName];
  const auto = derivedValue(fieldName);
  patchConfig(
    fieldName,
    typeof catalog === "number" && Number.isFinite(catalog) ? catalog : auto,
  );
}

// ─── Display helpers ───────────────────────────────────────────────────

function fieldLabel(fieldName: string): string {
  // Strip the trailing unit suffix so the label reads
  // "Rail length" not "Rail length m". The unit is rendered separately
  // (right of the input) from `fieldUnit`.
  const cleaned = fieldName
    .replace(/_m$/, "")
    .replace(/_mps$/, "")
    .replace(/_m_s$/, "")
    .replace(/_m_s2$/, "")
    .replace(/_Pa$/, "")
    .replace(/_s$/, "")
    .replace(/_deg$/, "")
    .replace(/_kg$/, "")
    .replace(/_N$/, "");
  return cleaned
    .split("_")
    .map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(" ");
}

function fieldUnit(fieldName: string): string {
  if (fieldName.endsWith("_m")) return "m";
  if (fieldName.endsWith("_mps") || fieldName.endsWith("_m_s")) return "m/s";
  if (fieldName.endsWith("_m_s2")) return "m/s²";
  if (fieldName.endsWith("_Pa")) return "Pa";
  if (fieldName.endsWith("_s")) return "s";
  if (fieldName.endsWith("_deg")) return "°";
  if (fieldName.endsWith("_kg")) return "kg";
  if (fieldName.endsWith("_N")) return "N";
  return "";
}

function fieldHelp(fieldName: string): string {
  const e = entry.value;
  if (e === null) return "";
  const prop = e.paramSchema.properties?.[fieldName];
  return prop?.description ?? "";
}

function fieldMin(fieldName: string): number | undefined {
  const e = entry.value;
  if (e === null) return undefined;
  return e.paramSchema.properties?.[fieldName]?.minimum;
}

function fieldMax(fieldName: string): number | undefined {
  const e = entry.value;
  if (e === null) return undefined;
  return e.paramSchema.properties?.[fieldName]?.maximum;
}

function fieldStep(fieldName: string): number {
  const min = fieldMin(fieldName);
  const max = fieldMax(fieldName);
  if (min !== undefined && max !== undefined) {
    // Roughly one step per 0.5% of the range, snapped to a sensible
    // decimal. The placeholder is typically the centre of the range.
    const span = max - min;
    if (span < 1) return 0.01;
    if (span < 10) return 0.1;
    if (span < 1000) return 1;
    return 10;
  }
  return 0.1;
}

/**
 * Heuristic — a property is "numeric" if its `type` is `number` or
 * `integer`. Generic non-numeric properties stay hidden until they have an
 * explicit widget. The rail release-trigger object is handled by the
 * dedicated editor below rather than being silently ignored.
 */
function isNumericProperty(prop: LauncherParamProperty | undefined): boolean {
  if (prop === undefined) return false;
  return prop.type === "number" || prop.type === "integer";
}

type LauncherField = { name: string; prop: LauncherParamProperty };
type LauncherEnumField = {
  name: string;
  prop: LauncherParamProperty & { enum: string[] };
};
type SupportTranslationConstraint = "three_dimensional" | "longitudinal_plane";
type SupportAccelerometerSemantics =
  | "executed_constraint_specific_force"
  | "free_body_force_over_mass";
type FieldGroupId = "geometry" | "impulse" | "release" | "safety" | "advanced";

const FIELD_GROUPS: ReadonlyArray<{
  id: FieldGroupId;
  titleKey: string;
  descKey: string;
  icon: unknown;
}> = Object.freeze([
  {
    id: "geometry",
    titleKey: "launcherCfg.groupGeometry",
    descKey: "launcherCfg.groupGeometryDesc",
    icon: Ruler,
  },
  {
    id: "impulse",
    titleKey: "launcherCfg.groupImpulse",
    descKey: "launcherCfg.groupImpulseDesc",
    icon: Gauge,
  },
  {
    id: "release",
    titleKey: "launcherCfg.groupRelease",
    descKey: "launcherCfg.groupReleaseDesc",
    icon: Rocket,
  },
  {
    id: "safety",
    titleKey: "launcherCfg.groupSafety",
    descKey: "launcherCfg.groupSafetyDesc",
    icon: ShieldCheck,
  },
  {
    id: "advanced",
    titleKey: "launcherCfg.groupAdvanced",
    descKey: "launcherCfg.groupAdvancedDesc",
    icon: SlidersHorizontal,
  },
]);

function fieldGroupId(fieldName: string): FieldGroupId {
  const n = fieldName.toLowerCase();
  if (
    n.includes("trigger") ||
    n.includes("threshold") ||
    n.includes("timeout") ||
    n.includes("interlock") ||
    n.includes("clamp")
  ) {
    return "safety";
  }
  if (
    n.includes("pressure") ||
    n.includes("burn") ||
    n.includes("chamber") ||
    n.includes("eject") ||
    n.includes("thrust") ||
    n.includes("impulse") ||
    n.includes("delta_v") ||
    n.includes("_dv") ||
    n.includes("t_w")
  ) {
    return "impulse";
  }
  if (
    n.includes("tip_off") ||
    n.includes("release") ||
    n.includes("separation") ||
    n.includes("pitch_offset") ||
    n.includes("heading_offset") ||
    n.includes("moment_arm") ||
    n.includes("clearance")
  ) {
    return "release";
  }
  if (
    n.includes("length") ||
    n.includes("diameter") ||
    n.includes("radius") ||
    n.includes("width") ||
    n.includes("height") ||
    n.includes("cell") ||
    n.includes("rail") ||
    n.includes("tube") ||
    n.includes("bore") ||
    n.includes("friction") ||
    n.includes("stroke") ||
    n.includes("area") ||
    n.includes("mass")
  ) {
    return "geometry";
  }
  return "advanced";
}

const fields = computed<LauncherField[]>(() => {
  const e = entry.value;
  if (e === null) return [];
  const props = e.paramSchema.properties ?? {};
  const out: LauncherField[] = [];
  for (const name of fieldOrder.value) {
    const prop = props[name];
    if (isNumericProperty(prop)) {
      out.push({ name, prop: prop as LauncherParamProperty });
    }
  }
  return out;
});

const enumFields = computed<LauncherEnumField[]>(() => {
  const e = entry.value;
  if (e === null) return [];
  const props = e.paramSchema.properties ?? {};
  const out: LauncherEnumField[] = [];
  for (const name of fieldOrder.value) {
    // This physical rail constraint has a dedicated, diagram-backed control
    // below. Duplicating it as a raw enum would create two competing
    // operator surfaces for the same runtime field.
    if (name === "support_translation_constraint") continue;
    const prop = props[name];
    if (
      prop?.type === "string" &&
      Array.isArray(prop.enum) &&
      prop.enum.length > 0
    ) {
      out.push({
        name,
        prop: prop as LauncherParamProperty & { enum: string[] },
      });
    }
  }
  return out;
});

const SUPPORT_TRANSLATION_CONSTRAINT_VALUES = Object.freeze<
  SupportTranslationConstraint[]
>(["three_dimensional", "longitudinal_plane"]);

const supportTranslationConstraintField = computed<LauncherEnumField | null>(
  () => {
    if (props.archetype !== "rail") return null;
    const prop =
      entry.value?.paramSchema.properties?.support_translation_constraint;
    if (
      prop?.type !== "string" ||
      !Array.isArray(prop.enum) ||
      prop.enum.length === 0
    ) {
      return null;
    }
    return {
      name: "support_translation_constraint",
      prop: prop as LauncherParamProperty & { enum: string[] },
    };
  },
);

function isSupportTranslationConstraint(
  value: unknown,
): value is SupportTranslationConstraint {
  return (
    typeof value === "string" &&
    SUPPORT_TRANSLATION_CONSTRAINT_VALUES.includes(
      value as SupportTranslationConstraint,
    )
  );
}

const catalogSupportTranslationConstraint =
  computed<SupportTranslationConstraint | null>(() => {
    const value = catalogLauncherConfig.value.support_translation_constraint;
    return isSupportTranslationConstraint(value) ? value : null;
  });

/**
 * Effective-value precedence is the launcher contract's precedence:
 * authored mission value → catalog baseline → schema default → generic
 * physical default. Reading it never writes, so opening an unchanged catalog
 * fork remains byte-identical.
 */
const supportTranslationConstraint = computed<SupportTranslationConstraint>(
  () => {
    const current = launcherConfig.value.support_translation_constraint;
    if (isSupportTranslationConstraint(current)) return current;

    const catalog = catalogSupportTranslationConstraint.value;
    if (catalog !== null) return catalog;

    const schemaDefault = supportTranslationConstraintField.value?.prop.default;
    if (isSupportTranslationConstraint(schemaDefault)) return schemaDefault;

    return "three_dimensional";
  },
);

type SupportTranslationSource = "catalog" | "manual" | "default";

const supportTranslationConstraintSource = computed<SupportTranslationSource>(
  () => {
    const current = launcherConfig.value.support_translation_constraint;
    const catalog = catalogSupportTranslationConstraint.value;
    if (isSupportTranslationConstraint(current)) {
      return catalog !== null && current === catalog ? "catalog" : "manual";
    }
    return catalog !== null ? "catalog" : "default";
  },
);

const supportTranslationConstraintIsManual = computed(
  () => supportTranslationConstraintSource.value === "manual",
);

function setSupportTranslationConstraint(
  value: SupportTranslationConstraint,
): void {
  const field = supportTranslationConstraintField.value;
  if (field === null || !field.prop.enum.includes(value)) return;
  patchConfigValue(field.name, value);
}

function supportTranslationConstraintOptionAvailable(
  value: SupportTranslationConstraint,
): boolean {
  return (
    supportTranslationConstraintField.value?.prop.enum.includes(value) ?? false
  );
}

const supportTransitionLengthM = computed<number | null>(() => {
  const current = launcherConfig.value.support_transition_length_m;
  if (typeof current === "number" && Number.isFinite(current)) return current;
  const catalog = catalogLauncherConfig.value.support_transition_length_m;
  return typeof catalog === "number" && Number.isFinite(catalog)
    ? catalog
    : null;
});

const supportTranslationConstraintActive = computed(
  () =>
    supportTransitionLengthM.value !== null &&
    supportTransitionLengthM.value > 0,
);

function enumValue(field: LauncherEnumField): string {
  const current = launcherConfig.value[field.name];
  if (typeof current === "string" && field.prop.enum.includes(current)) {
    return current;
  }
  const catalog = catalogLauncherConfig.value[field.name];
  if (typeof catalog === "string" && field.prop.enum.includes(catalog)) {
    return catalog;
  }
  const schemaDefault = field.prop.default;
  if (
    typeof schemaDefault === "string" &&
    field.prop.enum.includes(schemaDefault)
  ) {
    return schemaDefault;
  }
  return field.prop.enum[0] ?? "";
}

function enumMatchesCatalog(field: LauncherEnumField): boolean {
  const current = launcherConfig.value[field.name];
  const catalog = catalogLauncherConfig.value[field.name];
  return (
    typeof current === "string" &&
    typeof catalog === "string" &&
    Object.is(current, catalog)
  );
}

function enumIsManual(field: LauncherEnumField): boolean {
  const current = launcherConfig.value[field.name];
  if (typeof current !== "string") return false;
  return !enumMatchesCatalog(field);
}

function onEnumInput(field: LauncherEnumField, value: string): void {
  if (!field.prop.enum.includes(value)) return;
  patchConfigValue(field.name, value);
}

const supportAccelerometerSemanticsField = computed<LauncherEnumField | null>(
  () =>
    enumFields.value.find(
      (field) => field.name === "support_accelerometer_semantics",
    ) ?? null,
);

const supportAccelerometerSemantics = computed<SupportAccelerometerSemantics>(
  () => {
    const field = supportAccelerometerSemanticsField.value;
    if (field === null) return "executed_constraint_specific_force";
    return enumValue(field) === "free_body_force_over_mass"
      ? "free_body_force_over_mass"
      : "executed_constraint_specific_force";
  },
);

const fieldGroups = computed(() =>
  FIELD_GROUPS.map((group) => {
    const groupFields = fields.value.filter(
      (field) => fieldGroupId(field.name) === group.id,
    );
    return {
      ...group,
      fields: groupFields,
      manualCount: groupFields.filter((field) => isManual(field.name)).length,
    };
  }).filter((group) => group.fields.length > 0),
);

const openGroupIds = ref<Set<FieldGroupId>>(new Set());

watch(
  fieldGroups,
  (groups) => {
    const validIds = new Set(groups.map((group) => group.id));
    const next = new Set(
      [...openGroupIds.value].filter((id) => validIds.has(id)),
    );
    if (next.size === 0 && groups.length > 0) {
      next.add(groups[0].id);
    }
    for (const group of groups) {
      if (group.manualCount > 0) {
        next.add(group.id);
      }
    }
    openGroupIds.value = next;
  },
  { immediate: true },
);

function isGroupOpen(id: FieldGroupId): boolean {
  return openGroupIds.value.has(id);
}

function toggleGroup(id: FieldGroupId): void {
  const next = new Set(openGroupIds.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  openGroupIds.value = next;
}

function groupFieldCountLabel(count: number): string {
  return t(
    count === 1
      ? "launcherCfg.groupFieldCountOne"
      : "launcherCfg.groupFieldCountMany",
    { n: count },
  );
}

function groupManualCountLabel(count: number): string {
  return t(
    count === 1
      ? "launcherCfg.groupManualCountOne"
      : "launcherCfg.groupManualCountMany",
    { n: count },
  );
}

// Restore the catalog launcher block for a catalog-backed mission. Scratch
// missions capture the current backend-derived dimensional snapshot.
function resetAll(): void {
  if (isSigned.value) return;
  if (props.archetype === null) return;
  const lm = mission.draft.launchMode;
  if (lm === null) return;
  const baseline = catalogLauncherConfig.value;
  const derivedSnapshot = Object.fromEntries(
    Object.entries(derived.value).map(([name, field]) => [name, field.value]),
  );
  mission.update({
    launchMode: replaceLauncherConfig(
      lm,
      props.archetype,
      Object.keys(baseline).length > 0 ? { ...baseline } : derivedSnapshot,
    ),
  });
}

const hasAnyManual = computed<boolean>(
  () =>
    fields.value.some((f) => isManual(f.name)) ||
    enumFields.value.some((f) => enumIsManual(f)) ||
    supportTranslationConstraintIsManual.value ||
    (Object.keys(triggerValue.value).length > 0 && !triggerMatchesCatalog()),
);

const hasCatalogLauncherConfig = computed(
  () => Object.keys(catalogLauncherConfig.value).length > 0,
);
</script>

<template>
  <div
    v-if="archetype !== null && entry !== null"
    class="space-y-4"
    data-testid="launcher-config-form"
    :data-launcher-id="archetype"
  >
    <!-- Loading / error banner — registry is cached after the first call. -->
    <p
      v-if="deriveError !== null"
      class="text-2xs text-warning"
      data-testid="launcher-config-derive-error"
      role="status"
    >
      {{ t("launcherCfg.deriveError", { error: deriveError }) }}
    </p>

    <!-- Header — archetype name + auto-size-all action when any field
         is in manual mode. -->
    <header
      v-if="
        fields.length > 0 ||
        enumFields.length > 0 ||
        supportTranslationConstraintField !== null
      "
      class="flex flex-wrap items-center justify-between gap-3 border-b border-line/70 pb-3"
    >
      <div class="space-y-0.5">
        <div class="font-display text-sm font-medium text-text-primary">
          {{ entry.displayName }} · {{ t("launcherCfg.perFieldSuffix") }}
        </div>
        <p class="max-w-2xl text-2xs leading-relaxed text-text-muted">
          {{ t("launcherCfg.desc") }}
        </p>
      </div>
      <button
        v-if="hasAnyManual && !isSigned"
        type="button"
        data-testid="launcher-config-autosize-all"
        class="inline-flex min-h-10 items-center gap-2 rounded-lg border border-accent/45 bg-gradient-to-b from-accent/[0.14] to-accent/[0.04] px-4 py-2 font-mono text-2xs text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_18px_rgba(79,184,214,0.12)] transition-all duration-200 hover:-translate-y-0.5 hover:border-accent/70 hover:from-accent/[0.18] hover:to-accent/[0.06]"
        :title="
          t(
            hasCatalogLauncherConfig
              ? 'launcherCfg.restoreCatalogTitle'
              : 'launcherCfg.autoSizeAllTitle',
          )
        "
        @click="resetAll"
      >
        <Wand :size="12" :stroke-width="1.7" />
        {{
          t(
            hasCatalogLauncherConfig
              ? "launcherCfg.restoreCatalog"
              : "launcherCfg.autoSizeAll",
          )
        }}
      </button>
    </header>

    <!-- Empty-fields case — archetype has no operator-tunable knobs
         (free_body) — render only a one-liner so the wizard isn't
         visually empty. -->
    <p
      v-if="
        fields.length === 0 &&
        enumFields.length === 0 &&
        supportTranslationConstraintField === null
      "
      class="text-2xs text-text-muted"
      data-testid="launcher-config-no-knobs"
    >
      {{ t("launcherCfg.noKnobs", { name: entry.displayName }) }}
    </p>

    <!-- Field groups — compact accordions keep launcher tuning below the
         Rule #94 cognitive-load limit while preserving every schema field. -->
    <div v-if="fields.length > 0" class="space-y-2" role="list">
      <section
        v-for="group in fieldGroups"
        :key="group.id"
        class="overflow-hidden rounded-lg border transition-all duration-200"
        :class="
          isGroupOpen(group.id)
            ? 'border-accent/55 bg-gradient-to-b from-accent/[0.08] to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_24px_rgba(79,184,214,0.12)]'
            : 'border-line bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/15 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.24)]'
        "
        role="listitem"
        :data-testid="`launcher-field-group-${group.id}`"
      >
        <button
          type="button"
          class="group flex min-h-[5rem] w-full items-start justify-between gap-3 px-4 py-3.5 text-left transition-all duration-200 hover:-translate-y-0.5 hover:bg-graphite-elevated/45 focus:outline-none focus:ring-2 focus:ring-accent/35"
          :aria-expanded="isGroupOpen(group.id)"
          :aria-controls="`launcher-field-group-panel-${group.id}`"
          :data-testid="`launcher-field-group-toggle-${group.id}`"
          @click="toggleGroup(group.id)"
        >
          <span class="flex min-w-0 items-start gap-3">
            <span
              class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 transition-colors"
              :class="
                isGroupOpen(group.id)
                  ? 'text-accent ring-accent/45'
                  : 'text-text-secondary ring-line group-hover:text-accent/80 group-hover:ring-accent/25'
              "
            >
              <component
                :is="group.icon as any"
                :size="18"
                :stroke-width="1.7"
                aria-hidden="true"
              />
            </span>
            <span class="min-w-0 space-y-1">
              <span class="flex flex-wrap items-center gap-2">
                <span
                  class="font-display text-sm font-medium"
                  :class="
                    isGroupOpen(group.id) ? 'text-accent' : 'text-text-primary'
                  "
                >
                  {{ t(group.titleKey) }}
                </span>
                <span
                  class="rounded border px-1.5 py-0.5 font-mono text-3xs"
                  :class="
                    isGroupOpen(group.id)
                      ? 'border-accent/45 bg-accent/[0.10] text-accent'
                      : 'border-line/70 bg-graphite-surface/40 text-text-secondary'
                  "
                >
                  {{ groupFieldCountLabel(group.fields.length) }}
                </span>
                <span
                  v-if="group.manualCount > 0"
                  class="rounded border border-warning/50 bg-warning/10 px-1.5 py-0.5 font-mono text-3xs text-warning"
                  :data-testid="`launcher-field-group-manual-${group.id}`"
                >
                  {{ groupManualCountLabel(group.manualCount) }}
                </span>
              </span>
              <span class="block text-2xs leading-relaxed text-text-muted">
                {{ t(group.descKey) }}
              </span>
            </span>
          </span>
          <span
            class="grid h-8 w-8 shrink-0 place-items-center rounded-md border transition-colors"
            :class="
              isGroupOpen(group.id)
                ? 'border-accent/55 bg-accent/[0.12] text-accent'
                : 'border-line/70 bg-graphite-deeper/35 text-text-muted group-hover:border-accent/35 group-hover:text-accent/80'
            "
          >
            <ChevronDown
              :size="16"
              :stroke-width="1.7"
              class="transition-transform duration-200"
              :class="isGroupOpen(group.id) ? 'rotate-180' : ''"
              aria-hidden="true"
            />
          </span>
        </button>

        <ul
          v-if="isGroupOpen(group.id)"
          :id="`launcher-field-group-panel-${group.id}`"
          class="grid gap-3 border-t border-accent/25 bg-graphite-deeper/45 p-4 md:grid-cols-2 xl:grid-cols-3"
          role="list"
          :data-testid="`launcher-field-group-panel-${group.id}`"
        >
          <li
            v-for="field in group.fields"
            :key="field.name"
            class="min-h-[11rem] rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.22)]"
            :data-testid="`launcher-field-${field.name}`"
          >
            <div class="flex min-h-[3.4rem] items-start justify-between gap-3">
              <label :for="`launcher-cfg-${field.name}`" class="min-w-0">
                <span
                  class="block font-display text-xs font-medium text-text-primary"
                >
                  {{ fieldLabel(field.name) }}
                </span>
                <span
                  v-if="fieldHelp(field.name)"
                  class="mt-1 line-clamp-2 block text-3xs leading-relaxed text-text-muted/75"
                  :data-testid="`launcher-help-${field.name}`"
                >
                  {{ fieldHelp(field.name) }}
                </span>
              </label>
              <span
                v-if="isCatalog(field.name)"
                class="inline-flex shrink-0 items-center gap-1 rounded border border-accent/35 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs text-accent"
                :data-testid="`launcher-mode-catalog-${field.name}`"
                :title="t('launcherCfg.catalogTitle')"
              >
                <ShieldCheck :size="9" :stroke-width="1.5" />
                <span>{{ t("launcherCfg.catalog") }}</span>
              </span>
              <span
                v-else-if="isManual(field.name)"
                class="inline-flex shrink-0 items-center gap-1 rounded border border-warning/50 bg-warning/10 px-1.5 py-0.5 font-mono text-3xs text-warning"
                :data-testid="`launcher-mode-manual-${field.name}`"
                :title="t('launcherCfg.manualTitle')"
              >
                <Pencil :size="9" :stroke-width="1.5" />
                <span>{{ t("launcherCfg.manual") }}</span>
              </span>
              <span
                v-else-if="derivedValue(field.name) !== undefined"
                class="inline-flex shrink-0 items-center gap-1 rounded border border-accent/35 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs text-accent"
                :data-testid="`launcher-mode-auto-${field.name}`"
                :title="t('launcherCfg.autoTitle')"
              >
                <Wand :size="9" :stroke-width="1.5" />
                <span>{{ t("launcherCfg.auto") }}</span>
              </span>
            </div>

            <div class="mt-3 min-w-0 space-y-2">
              <!-- Numeric input + unit + revert -->
              <div class="flex items-center gap-2">
                <input
                  :id="`launcher-cfg-${field.name}`"
                  type="number"
                  :value="inputValue(field.name)"
                  :placeholder="inputPlaceholder(field.name)"
                  :min="fieldMin(field.name)"
                  :max="fieldMax(field.name)"
                  :step="fieldStep(field.name)"
                  :disabled="isSigned"
                  :data-testid="`launcher-input-${field.name}`"
                  class="h-11 min-w-0 flex-1 rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 text-right font-mono text-base tabular-nums text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-200 [appearance:textfield] placeholder:text-text-muted/55 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-50 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                  @input="
                    onInput(
                      field.name,
                      ($event.target as HTMLInputElement).value,
                    )
                  "
                />
                <span
                  class="grid h-9 min-w-10 place-items-center rounded-md border border-line/70 bg-graphite-surface/45 px-2 font-mono text-2xs text-text-secondary"
                >
                  {{ fieldUnit(field.name) }}
                </span>
                <!-- Per-field revert — visible only when the field is in
                     manual mode AND the mission isn't signed. -->
                <button
                  v-if="isManual(field.name) && !isSigned"
                  type="button"
                  :data-testid="`launcher-revert-${field.name}`"
                  class="grid h-9 w-9 place-items-center rounded-md border border-warning/45 bg-warning/10 font-mono text-xs text-warning transition-colors hover:border-warning/70 hover:bg-warning/15"
                  :title="
                    t('launcherCfg.revertTitle', {
                      field: fieldLabel(field.name),
                    })
                  "
                  @click="revertField(field.name)"
                >
                  ↺
                </button>
                <!-- Reserve the revert button's footprint when the field
                     is in auto mode so the input column stays aligned
                     across rows (avoids a layout shift on each toggle). -->
                <span v-else class="inline-block w-9" aria-hidden="true" />
              </div>

              <!-- Auto-derived value disclosure — shown only when the field
                   is in auto mode AND we have a derived value. The
                   EstimateBadge keeps the disclosure honest: the operator
                   reads "auto" as a design-time estimate (Rule #34). -->
              <div
                v-if="
                  !isManual(field.name) &&
                  !isCatalog(field.name) &&
                  derivedValue(field.name) !== undefined
                "
                class="flex min-h-8 items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/55 px-2 py-1.5 text-2xs text-text-muted"
              >
                <EstimateBadge
                  label="auto"
                  :budget-pct="null"
                  truth-source="C++ launcher constructor (auto-sized to rocket geometry)"
                  :data-testid="`launcher-estimate-${field.name}`"
                />
                <span class="truncate font-mono tabular-nums">
                  {{ t("launcherCfg.placeholderApprox") }}
                  {{ derivedValue(field.name)?.toFixed(3) }}
                  {{ fieldUnit(field.name) }}
                </span>
              </div>
            </div>
          </li>
        </ul>
      </section>
    </div>

    <section
      v-if="supportTranslationConstraintField !== null"
      class="overflow-hidden rounded-lg border border-line bg-gradient-to-br from-graphite-elevated/60 via-graphite-surface/30 to-graphite-deeper/70 shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_10px_30px_rgba(0,0,0,0.22)]"
      data-testid="launcher-translation-constraint-section"
    >
      <header
        class="flex flex-wrap items-start justify-between gap-3 border-b border-line/70 px-4 py-3.5"
      >
        <div class="max-w-2xl space-y-1">
          <div class="flex flex-wrap items-center gap-2">
            <h4 class="font-display text-sm font-medium text-text-primary">
              {{ t("launcherCfg.translationConstraintTitle") }}
            </h4>
            <span
              class="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-3xs"
              :class="
                supportTranslationConstraintSource === 'manual'
                  ? 'border-warning/50 bg-warning/10 text-warning'
                  : 'border-accent/35 bg-accent/[0.08] text-accent'
              "
              data-testid="launcher-translation-constraint-source"
              :data-source="supportTranslationConstraintSource"
              :title="
                t(
                  supportTranslationConstraintSource === 'catalog'
                    ? 'launcherCfg.translationConstraintCatalogTitle'
                    : supportTranslationConstraintSource === 'manual'
                      ? 'launcherCfg.translationConstraintManualTitle'
                      : 'launcherCfg.translationConstraintDefaultTitle',
                )
              "
            >
              {{
                t(
                  supportTranslationConstraintSource === "catalog"
                    ? "launcherCfg.catalog"
                    : supportTranslationConstraintSource === "manual"
                      ? "launcherCfg.manual"
                      : "launcherCfg.defaultSource",
                )
              }}
            </span>
          </div>
          <p class="text-2xs leading-relaxed text-text-muted">
            {{ t("launcherCfg.translationConstraintDescription") }}
          </p>
        </div>
        <code
          class="rounded border border-line/70 bg-graphite-deeper/65 px-2 py-1 font-mono text-3xs text-text-secondary"
          data-testid="launcher-translation-constraint-enum"
        >
          {{ supportTranslationConstraint }}
        </code>
      </header>

      <div
        class="grid gap-4 p-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(16rem,0.85fr)]"
      >
        <div
          class="grid gap-2 sm:grid-cols-2"
          role="radiogroup"
          :aria-label="t('launcherCfg.translationConstraintTitle')"
        >
          <button
            type="button"
            role="radio"
            :aria-checked="supportTranslationConstraint === 'three_dimensional'"
            :disabled="
              isSigned ||
              !supportTranslationConstraintOptionAvailable('three_dimensional')
            "
            class="group min-h-[8.5rem] rounded-lg border p-3.5 text-start transition-all duration-200 focus:outline-none focus:ring-2 focus:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
            :class="
              supportTranslationConstraint === 'three_dimensional'
                ? 'border-accent/65 bg-accent/[0.10] shadow-[inset_3px_0_0_rgba(79,184,214,0.9),0_0_22px_rgba(79,184,214,0.10)]'
                : 'border-line/80 bg-graphite-deeper/45 hover:border-accent/35 hover:bg-graphite-elevated/45'
            "
            data-testid="launcher-translation-choice-three-dimensional"
            @click="setSupportTranslationConstraint('three_dimensional')"
          >
            <span class="flex items-start justify-between gap-3">
              <span>
                <span
                  class="block font-display text-sm font-medium text-text-primary"
                >
                  {{ t("launcherCfg.translationConstraintThreeDimensional") }}
                </span>
                <span
                  class="mt-1.5 block text-2xs leading-relaxed text-text-muted"
                >
                  {{
                    t(
                      "launcherCfg.translationConstraintThreeDimensionalConsequence",
                    )
                  }}
                </span>
              </span>
              <span
                class="mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full border"
                :class="
                  supportTranslationConstraint === 'three_dimensional'
                    ? 'border-accent bg-accent/20'
                    : 'border-line bg-graphite-deeper'
                "
                aria-hidden="true"
              >
                <span
                  v-if="supportTranslationConstraint === 'three_dimensional'"
                  class="h-1.5 w-1.5 rounded-full bg-accent"
                />
              </span>
            </span>
            <code class="mt-3 block font-mono text-3xs text-text-muted/80">
              three_dimensional
            </code>
          </button>

          <button
            type="button"
            role="radio"
            :aria-checked="
              supportTranslationConstraint === 'longitudinal_plane'
            "
            :disabled="
              isSigned ||
              !supportTranslationConstraintOptionAvailable('longitudinal_plane')
            "
            class="group min-h-[8.5rem] rounded-lg border p-3.5 text-start transition-all duration-200 focus:outline-none focus:ring-2 focus:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50"
            :class="
              supportTranslationConstraint === 'longitudinal_plane'
                ? 'border-accent/65 bg-accent/[0.10] shadow-[inset_3px_0_0_rgba(79,184,214,0.9),0_0_22px_rgba(79,184,214,0.10)]'
                : 'border-line/80 bg-graphite-deeper/45 hover:border-accent/35 hover:bg-graphite-elevated/45'
            "
            data-testid="launcher-translation-choice-longitudinal-plane"
            @click="setSupportTranslationConstraint('longitudinal_plane')"
          >
            <span class="flex items-start justify-between gap-3">
              <span>
                <span
                  class="block font-display text-sm font-medium text-text-primary"
                >
                  {{ t("launcherCfg.translationConstraintLongitudinalPlane") }}
                </span>
                <span
                  class="mt-1.5 block text-2xs leading-relaxed text-text-muted"
                >
                  {{
                    t(
                      "launcherCfg.translationConstraintLongitudinalPlaneConsequence",
                    )
                  }}
                </span>
              </span>
              <span
                class="mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full border"
                :class="
                  supportTranslationConstraint === 'longitudinal_plane'
                    ? 'border-accent bg-accent/20'
                    : 'border-line bg-graphite-deeper'
                "
                aria-hidden="true"
              >
                <span
                  v-if="supportTranslationConstraint === 'longitudinal_plane'"
                  class="h-1.5 w-1.5 rounded-full bg-accent"
                />
              </span>
            </span>
            <code class="mt-3 block font-mono text-3xs text-text-muted/80">
              longitudinal_plane
            </code>
          </button>
        </div>

        <figure
          class="rounded-lg border border-line/80 bg-graphite-deeper/65 p-3"
        >
          <svg
            viewBox="0 0 320 178"
            class="h-auto w-full"
            role="img"
            :aria-label="
              t(
                supportTranslationConstraint === 'longitudinal_plane'
                  ? 'launcherCfg.translationConstraintSchematicPlaneAria'
                  : 'launcherCfg.translationConstraintSchematicThreeDimensionalAria',
              )
            "
            data-testid="launcher-translation-constraint-schematic"
            :data-mode="supportTranslationConstraint"
          >
            <defs>
              <marker
                id="launcher-plane-arrow-accent"
                markerWidth="7"
                markerHeight="7"
                refX="6"
                refY="3.5"
                orient="auto"
              >
                <path
                  d="M0,0 L7,3.5 L0,7 Z"
                  fill="currentColor"
                  class="text-accent"
                />
              </marker>
              <marker
                id="launcher-plane-arrow-muted"
                markerWidth="7"
                markerHeight="7"
                refX="6"
                refY="3.5"
                orient="auto"
              >
                <path
                  d="M0,0 L7,3.5 L0,7 Z"
                  fill="currentColor"
                  class="text-text-muted"
                />
              </marker>
              <linearGradient
                id="launcher-longitudinal-plane-fill"
                x1="0"
                y1="0"
                x2="1"
                y2="1"
              >
                <stop
                  offset="0"
                  stop-color="currentColor"
                  stop-opacity="0.22"
                  class="text-accent"
                />
                <stop
                  offset="1"
                  stop-color="currentColor"
                  stop-opacity="0.03"
                  class="text-accent"
                />
              </linearGradient>
            </defs>

            <g class="text-line">
              <path
                d="M28 145 H294"
                stroke="currentColor"
                stroke-width="1"
                stroke-dasharray="3 5"
                opacity="0.55"
              />
              <path
                d="M152 140 V20"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-dasharray="4 4"
              />
            </g>

            <path
              d="M138 141 L251 63 L267 80 L153 158 Z"
              fill="url(#launcher-longitudinal-plane-fill)"
              stroke="currentColor"
              stroke-width="1.5"
              class="text-accent transition-opacity duration-200"
              :opacity="
                supportTranslationConstraint === 'longitudinal_plane' ? 1 : 0.3
              "
              data-testid="launcher-translation-plane"
            />

            <path
              d="M137 146 L260 61"
              stroke="currentColor"
              stroke-width="5"
              stroke-linecap="round"
              class="text-text-secondary"
            />
            <path
              d="M148 139 L247 70"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              class="text-accent"
              marker-end="url(#launcher-plane-arrow-accent)"
            />
            <circle
              cx="149"
              cy="140"
              r="5"
              fill="currentColor"
              class="text-text-primary"
            />

            <path
              d="M149 140 L72 88"
              stroke="currentColor"
              stroke-width="2.5"
              stroke-linecap="round"
              :stroke-dasharray="
                supportTranslationConstraint === 'longitudinal_plane'
                  ? '5 4'
                  : undefined
              "
              :class="
                supportTranslationConstraint === 'longitudinal_plane'
                  ? 'text-text-muted'
                  : 'text-accent'
              "
              :marker-end="
                supportTranslationConstraint === 'longitudinal_plane'
                  ? 'url(#launcher-plane-arrow-muted)'
                  : 'url(#launcher-plane-arrow-accent)'
              "
              data-testid="launcher-translation-crossrange-arrow"
              :data-reacted="
                supportTranslationConstraint === 'longitudinal_plane'
              "
            />

            <g
              v-if="supportTranslationConstraint === 'longitudinal_plane'"
              class="text-warning"
              data-testid="launcher-translation-guide-reaction"
            >
              <path
                d="M100 102 L116 88 M104 111 L120 97"
                stroke="currentColor"
                stroke-width="3"
                stroke-linecap="round"
              />
              <path
                d="M81 120 L111 99"
                stroke="currentColor"
                stroke-width="2"
                marker-end="url(#launcher-plane-arrow-muted)"
              />
            </g>

            <g class="fill-text-muted font-mono text-[9px]">
              <text x="239" y="51">
                {{ t("launcherCfg.translationConstraintRailAxis") }}
              </text>
              <text x="159" y="27">
                {{ t("launcherCfg.translationConstraintLocalVertical") }}
              </text>
              <text x="68" y="82" text-anchor="middle">
                {{ t("launcherCfg.translationConstraintCrossrange") }}
              </text>
              <text
                v-if="supportTranslationConstraint === 'longitudinal_plane'"
                x="72"
                y="132"
                text-anchor="middle"
                class="fill-warning"
              >
                {{ t("launcherCfg.translationConstraintGuideReaction") }}
              </text>
            </g>
          </svg>
          <figcaption
            class="mt-2 border-t border-line/60 pt-2 text-3xs leading-relaxed text-text-muted"
          >
            {{
              t(
                supportTranslationConstraint === "longitudinal_plane"
                  ? "launcherCfg.translationConstraintSchematicPlaneCaption"
                  : "launcherCfg.translationConstraintSchematicThreeDimensionalCaption",
              )
            }}
          </figcaption>
        </figure>
      </div>

      <p
        class="flex items-start gap-2 border-t px-4 py-3 text-2xs leading-relaxed"
        :class="
          supportTranslationConstraintActive
            ? 'border-accent/25 bg-accent/[0.06] text-text-secondary'
            : 'border-warning/25 bg-warning/[0.06] text-warning'
        "
        role="status"
        data-testid="launcher-translation-constraint-effectiveness"
        :data-state="supportTranslationConstraintActive ? 'active' : 'inactive'"
      >
        <span
          class="mt-1 h-1.5 w-1.5 shrink-0 rounded-full"
          :class="
            supportTranslationConstraintActive ? 'bg-accent' : 'bg-warning'
          "
          aria-hidden="true"
        />
        <span>
          {{
            supportTranslationConstraintActive
              ? t("launcherCfg.translationConstraintActive", {
                  length: supportTransitionLengthM ?? 0,
                })
              : t("launcherCfg.translationConstraintInactive")
          }}
        </span>
      </p>
    </section>

    <section
      v-if="enumFields.length > 0"
      class="rounded-lg border border-accent/35 bg-graphite-deeper/45 p-4"
      data-testid="launcher-enum-editor"
    >
      <div class="mb-3">
        <h4 class="font-display text-sm font-medium text-text-primary">
          Integration and compatibility contracts
        </h4>
        <p class="mt-1 text-2xs leading-relaxed text-text-muted">
          Typed execution policies supplied by the launcher registry. The
          generic physical mode remains the default unless the mission catalog
          explicitly pins a reference-compatibility contract.
        </p>
      </div>
      <div class="grid gap-3 md:grid-cols-2">
        <label
          v-for="field in enumFields"
          :key="field.name"
          class="space-y-1.5 text-2xs text-text-secondary"
          :for="`launcher-cfg-${field.name}`"
          :data-testid="`launcher-enum-field-${field.name}`"
        >
          <span class="flex items-center gap-2">
            <span class="font-display text-xs font-medium text-text-primary">
              {{ fieldLabel(field.name) }}
            </span>
            <span
              v-if="enumMatchesCatalog(field)"
              class="rounded border border-accent/35 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs text-accent"
              :data-testid="`launcher-enum-source-catalog-${field.name}`"
            >
              {{ t("launcherCfg.catalog") }}
            </span>
            <span
              v-else-if="enumIsManual(field)"
              class="rounded border border-warning/50 bg-warning/10 px-1.5 py-0.5 font-mono text-3xs text-warning"
              :data-testid="`launcher-enum-source-manual-${field.name}`"
            >
              {{ t("launcherCfg.manual") }}
            </span>
          </span>
          <select
            :id="`launcher-cfg-${field.name}`"
            :value="enumValue(field)"
            :disabled="isSigned"
            :data-testid="`launcher-enum-${field.name}`"
            class="h-11 w-full rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 font-mono text-sm text-text-primary focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-50"
            @change="
              onEnumInput(field, ($event.target as HTMLSelectElement).value)
            "
          >
            <option
              v-for="option in field.prop.enum"
              :key="option"
              :value="option"
            >
              {{ option }}
            </option>
          </select>
          <span
            v-if="fieldHelp(field.name)"
            class="block text-3xs leading-relaxed text-text-muted/75"
            :data-testid="`launcher-help-${field.name}`"
          >
            {{ fieldHelp(field.name) }}
          </span>
        </label>
      </div>
    </section>

    <figure
      v-if="supportAccelerometerSemanticsField !== null"
      class="overflow-hidden rounded-lg border border-line bg-graphite-deeper/55"
      data-testid="launcher-accelerometer-semantics-schematic"
      :data-mode="supportAccelerometerSemantics"
    >
      <div class="border-b border-line/70 px-4 py-3">
        <h4 class="font-display text-sm font-medium text-text-primary">
          {{ t("launcherCfg.accelerometerSemanticsTitle") }}
        </h4>
        <p class="mt-1 text-2xs leading-relaxed text-text-muted">
          {{ t("launcherCfg.accelerometerSemanticsDescription") }}
        </p>
      </div>
      <div class="grid gap-3 p-4 md:grid-cols-2">
        <div
          class="rounded-lg border p-3 transition-colors"
          :class="
            supportAccelerometerSemantics ===
            'executed_constraint_specific_force'
              ? 'border-accent/60 bg-accent/[0.08]'
              : 'border-line/70 bg-graphite-surface/25 opacity-60'
          "
          data-testid="launcher-accelerometer-executed-flow"
        >
          <div class="flex items-center gap-2 font-mono text-3xs">
            <span class="rounded border border-line px-2 py-1"
              >aero + thrust</span
            >
            <span aria-hidden="true">+</span>
            <span
              class="rounded border border-warning/40 px-2 py-1 text-warning"
            >
              {{ t("launcherCfg.accelerometerGuideReaction") }}
            </span>
            <span aria-hidden="true">→</span>
            <span class="text-accent">sensor</span>
          </div>
          <p class="mt-2 text-3xs leading-relaxed text-text-muted">
            {{ t("launcherCfg.accelerometerExecutedCaption") }}
          </p>
        </div>
        <div
          class="rounded-lg border p-3 transition-colors"
          :class="
            supportAccelerometerSemantics === 'free_body_force_over_mass'
              ? 'border-accent/60 bg-accent/[0.08]'
              : 'border-line/70 bg-graphite-surface/25 opacity-60'
          "
          data-testid="launcher-accelerometer-free-body-flow"
        >
          <div class="flex items-center gap-2 font-mono text-3xs">
            <span class="rounded border border-line px-2 py-1">fngb</span>
            <span aria-hidden="true">÷</span>
            <span class="rounded border border-line px-2 py-1">mass</span>
            <span aria-hidden="true">→</span>
            <span class="text-accent">sensor</span>
          </div>
          <p class="mt-2 text-3xs leading-relaxed text-text-muted">
            {{ t("launcherCfg.accelerometerFreeBodyCaption") }}
          </p>
        </div>
      </div>
      <figcaption
        class="border-t border-line/70 px-4 py-3 text-3xs leading-relaxed text-text-muted"
      >
        {{
          t(
            supportAccelerometerSemantics === "free_body_force_over_mass"
              ? "launcherCfg.accelerometerFreeBodyActive"
              : "launcherCfg.accelerometerExecutedActive",
          )
        }}
      </figcaption>
    </figure>

    <section
      v-if="triggerSchema !== null"
      class="rounded-lg border border-accent/35 bg-graphite-deeper/45 p-4"
      data-testid="launcher-trigger-editor"
    >
      <div class="mb-3">
        <div class="flex items-center gap-2">
          <h4 class="font-display text-sm font-medium text-text-primary">
            Release condition
          </h4>
          <span
            v-if="triggerMatchesCatalog()"
            class="rounded border border-accent/35 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs text-accent"
            data-testid="launcher-trigger-source-catalog"
          >
            {{ t("launcherCfg.catalog") }}
          </span>
          <span
            v-else-if="Object.keys(triggerValue).length > 0"
            class="rounded border border-warning/50 bg-warning/10 px-1.5 py-0.5 font-mono text-3xs text-warning"
            data-testid="launcher-trigger-source-manual"
          >
            {{ t("launcherCfg.manual") }}
          </span>
        </div>
        <p class="mt-1 text-2xs leading-relaxed text-text-muted">
          {{ triggerSchema.description }}
        </p>
      </div>
      <div class="grid gap-3 md:grid-cols-3">
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span class="block">Condition</span>
          <select
            :value="triggerKind()"
            :disabled="isSigned"
            data-testid="launcher-trigger-kind"
            class="h-11 w-full rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 font-mono text-sm text-text-primary focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-50"
            @change="
              patchTrigger({
                kind: ($event.target as HTMLSelectElement).value as TriggerKind,
              })
            "
          >
            <option value="time">Time</option>
            <option value="exit_velocity">Exit velocity</option>
            <option value="thrust_to_weight">Thrust-to-weight ratio</option>
          </select>
        </label>
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span class="block">Threshold</span>
          <input
            type="number"
            :value="triggerNumber('threshold')"
            :min="triggerSchema.properties?.threshold?.minimum"
            :max="triggerSchema.properties?.threshold?.maximum"
            step="0.01"
            :disabled="isSigned"
            data-testid="launcher-trigger-threshold"
            class="h-11 w-full rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 text-right font-mono text-sm text-text-primary focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-50"
            @input="
              onTriggerNumber(
                'threshold',
                ($event.target as HTMLInputElement).value,
              )
            "
          />
        </label>
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span class="block">Fallback time (s)</span>
          <input
            type="number"
            :value="triggerNumber('fallback_time_s')"
            :min="triggerSchema.properties?.fallback_time_s?.minimum"
            :max="triggerSchema.properties?.fallback_time_s?.maximum"
            step="0.01"
            :disabled="isSigned"
            data-testid="launcher-trigger-fallback"
            class="h-11 w-full rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 text-right font-mono text-sm text-text-primary focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-50"
            @input="
              onTriggerNumber(
                'fallback_time_s',
                ($event.target as HTMLInputElement).value,
              )
            "
          />
        </label>
      </div>
    </section>
  </div>
</template>
