<script setup lang="ts">
/**
 * J-PIPELINE.E2E.CAL-K5-PUSH-UI — Stage 9 calibration push workflow.
 *
 * Backend-first contract:
 *   POST /api/calibration/start  -> opens the audited K5 session.
 *   POST /api/calibration/finish -> verifies the six operator steps and
 *                                   writes the Ed25519 CAL record to board.
 *
 * J-CWE Phase 4 (2026-06-21) — Stage 9 import + board-id discipline.
 *
 * Before this phase Stage 9 had two structural defects (HARDWARE_STAGE6_AUDIT
 * §20 / §54):
 *   (1) `boardId` was hardcoded to `'micoair-h743'` regardless of what Stage 2's
 *       hardware configurator selected — the operator could flash a CAL record
 *       written for a different board id than the one Stage 2 mandated.
 *   (2) The seven coefficient fields started blank, forcing the operator to
 *       re-type 12 numbers from their Stage 6 HAL evidence.
 *       Any typo silently corrupted the EKF.
 *
 * Phase 4 closes both:
 *   (1) `boardId` is now a `computed` reading
 *       `useHardwareStore().selectedBoardRuntimeId`. When Stage 6 has no durable
 *       selection the field stays editable + a `boardSource = 'manual'`
 *       banner warns the operator. When a selection exists it's read-only
 *       + tagged `boardSource = 'hardware-configuration'` (Rule #23 SSOT).
 *   (2) An "Import from Stage 6.3" button reads `sensorCalibrations`
 *       (accel / gyro / mag / pitot / baro) and populates the seven form
 *       refs in one shot. A per-sensor `IMPORTED` badge with `fittedAt`
 *       lights up so the operator sees provenance per row, not just an
 *       opaque "you imported something" toast.
 *
 * @req HARDWARE_STAGE6_AUDIT §20 §54
 * @req J-CWE Phase 4
 * @req Rule #14 cross-language parity, Rule #23 SSOT, Rule #36 honest provenance
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  ArrowRight,
  CheckCircle2,
  Cpu,
  Loader2,
  Radio,
  ShieldCheck,
  Upload,
} from "lucide-vue-next";
import calibrationApi, {
  stepFallbackLabel,
  type CalibrationFinishResponse,
  type CalibrationFlashRequest,
  type CalibrationStartResponse,
  type CalibrationStepId,
} from "@/api/calibration";
import { useHardwareStore } from "@/stores/useHardwareStore";
import { useFlightStore } from "@/stores/useFlightStore";
import CalibrationReceipt from "@/components/calibration/CalibrationReceipt.vue";
import CalibrationCoefficientVisual from "@/components/calibration/CalibrationCoefficientVisual.vue";
import { deriveCalibrationReceiptVerdict } from "@/lib/calibrationReceipt";
import { useI18n } from "@/i18n/useI18n";
import type { SensorCalibrationCoefficients, SensorId } from "@/types/hardware";

type Method = NonNullable<CalibrationFlashRequest["method"]>;
const COEFFICIENT_AXES = ["X", "Y", "Z"] as const;

const hardware = useHardwareStore();
const flight = useFlightStore();
const route = useRoute();
const router = useRouter();
const { t } = useI18n();

const selectedFlightId = computed(() => {
  const raw = route.query.flightId;
  return Array.isArray(raw) ? String(raw[0] ?? "") : String(raw ?? "");
});
const selectedFlight = computed(() =>
  flight.detail?.flightId === selectedFlightId.value ? flight.detail : null,
);
const hasSelectedFlightInList = computed(() =>
  flight.flights.some(
    (candidate) => candidate.flightId === selectedFlightId.value,
  ),
);

let viewMounted = false;
async function attachSelectedFlight() {
  const flightId = selectedFlightId.value;
  if (!flightId) {
    flight.detach();
    return;
  }
  await flight.attach(flightId);
}

onMounted(async () => {
  viewMounted = true;
  await flight.refreshList();
  if (viewMounted) await attachSelectedFlight();
});
watch(selectedFlightId, async (nextFlightId, previousFlightId) => {
  if (previousFlightId !== undefined && nextFlightId !== previousFlightId) {
    clearIdentityBoundWorkflow();
    identityNotice.value = previousFlightId
      ? `Flight target changed from ${previousFlightId} to ${nextFlightId || "none"}; the prior calibration session and proof were discarded.`
      : "";
  }
  if (viewMounted) await attachSelectedFlight();
});
onBeforeUnmount(() => {
  viewMounted = false;
  flight.detach();
});

function selectFlight(event: Event) {
  const flightId = (event.target as HTMLSelectElement).value;
  void router.replace({
    name: "stage.calibration",
    query: { ...route.query, flightId: flightId || undefined },
  });
}

function continueToPreflight() {
  const written = boundResult.value;
  if (!written || written.flightId !== selectedFlightId.value) {
    lastError.value =
      "Continue blocked: calibration result does not belong to the selected flight";
    return;
  }
  if (!receiptVerdict.value.isFullMatch) {
    lastError.value = `Continue blocked: ${receiptVerdict.value.railLabel}`;
    return;
  }
  void router.push({
    name: "gcs.preflight",
    params: { flightId: written.flightId },
  });
}

// boardId precedence:
//   1. Durable HardwareConfigurationV2 catalog identity — wins.
//   2. Manual override (operator typed it) — only when Stage 2 hasn't selected.
// `boardSource` is operator-visible so they always know which path is active.
const manualBoardId = ref("");
const boardId = computed<string>(
  () => hardware.selectedBoardRuntimeId ?? manualBoardId.value,
);
const boardSource = computed<"hardware-configuration" | "manual" | "unset">(() => {
  if (hardware.selectedBoardRuntimeId) return "hardware-configuration";
  if (manualBoardId.value) return "manual";
  return "unset";
});

const method = ref<Method>("dfu");
const port = ref("/dev/ttyACM0");
const operatorId = ref("");
const notes = ref("");
const starting = ref(false);
const finishing = ref(false);
const lastError = ref("");
const identityNotice = ref("");
const session = ref<CalibrationStartResponse | null>(null);
const result = ref<CalibrationFinishResponse | null>(null);
const pushedCalibration = ref<{
  gyroBias: [number, number, number];
  accelBias: [number, number, number];
  magHardIron: [number, number, number];
} | null>(null);
const completedSteps = ref<CalibrationStepId[]>([]);

function clearIdentityBoundWorkflow() {
  session.value = null;
  result.value = null;
  pushedCalibration.value = null;
  completedSteps.value = [];
}

const boundResult = computed(() => {
  if (
    !result.value ||
    !session.value ||
    result.value.flightId !== selectedFlightId.value ||
    session.value.flightId !== selectedFlightId.value ||
    result.value.flightId !== session.value.flightId
  )
    return null;
  return result.value;
});

const receiptVerdict = computed(() =>
  deriveCalibrationReceiptVerdict(
    boundResult.value ? flight.calLoadResult : null,
    {
      gyroBias: pushedCalibration.value?.gyroBias,
      accelBias: pushedCalibration.value?.accelBias,
      magHardIron: pushedCalibration.value?.magHardIron,
      fingerprint: boundResult.value?.flash.keyFingerprint,
    },
  ),
);

const appliedRailClass = computed(
  () =>
    ({
      success: "border-success text-success",
      warning: "border-warning text-warning",
      danger: "border-danger text-danger",
      muted: "border-line text-text-muted",
    })[receiptVerdict.value.tone],
);

const gyroBias = ref<[number, number, number]>([0, 0, 0]);
const accelBias = ref<[number, number, number]>([0, 0, 0]);
const accelScale = ref<[number, number, number]>([1, 1, 1]);
const magHardIron = ref<[number, number, number]>([0, 0, 0]);
const magSoftIron = ref<[number, number, number][]>([
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
]);
const imuTempC = ref(25);
const baroOffsetPa = ref(0);
const pitotZeroPa = ref(0);

/**
 * M11 — physical-envelope clamps (Rule #32 client-side defense).
 *
 * The /api/calibration/finish backend validates finiteness only (no NaN/Inf).
 * These bounds give the operator a VISIBLE physical envelope + browser-level
 * rejection of a typo that is finite yet physically impossible for a MEMS /
 * air-data sensor calibration coefficient. They are intentionally generous —
 * wide enough to never reject a legitimate Stage 6.3 lab fit, tight enough to
 * catch a fat-finger that would silently corrupt the EKF (e.g. a gyro bias of
 * 50 rad/s, or an accel scale of 100). No silent clamping (that would be its
 * own Rule #36 deception): the values are declared `min`/`max` so the browser
 * surfaces them and the operator sees the envelope.
 */
const CAL_ENVELOPE = {
  gyroBiasRadS: { min: -1, max: 1 }, // ±57°/s — a real MEMS gyro bias never approaches this
  accelBiasMS2: { min: -20, max: 20 }, // ±~2 g — bias far beyond any real accel offset
  accelScale: { min: 0.5, max: 1.5 }, // dimensionless scale factor, near 1.0
  magHardIronUt: { min: -1000, max: 1000 }, // hard-iron offset (Earth field ~25–65 µT)
  magSoftIron: { min: -2, max: 2 }, // dimensionless soft-iron inverse-matrix element
  imuTempC: { min: -60, max: 125 }, // IMU operating + storage range (°C)
  baroOffsetPa: { min: -10000, max: 10000 }, // baro zero-offset correction (Pa)
  pitotZeroPa: { min: -5000, max: 5000 }, // pitot differential-pressure zero (Pa)
} as const;

/**
 * Per-sensor provenance — null when the operator typed the values manually
 * or hasn't imported anything yet, the `fittedAt` ISO string from the
 * imported Stage 6.3 block otherwise. The badge in the template renders
 * from this map; the operator sees "IMPORTED · 2026-06-21T10:00:00Z" next
 * to each sensor row that was populated by the import button.
 *
 * Rule #36 honest provenance — if any field is hand-edited after import,
 * the per-sensor badge is cleared (operator authored a deviation; the
 * "IMPORTED" claim would lie). Edge case: an edit that happens to set the
 * field back to the imported value still clears the badge — we can't
 * distinguish without per-field history, and an honest false-negative
 * beats a lying false-positive.
 */
const importedFrom = ref<Partial<Record<SensorId, string>>>({});
const selectedCoefficientInputId = ref<string | null>(null);

const requiredStepIds = computed<CalibrationStepId[]>(() =>
  (session.value?.steps ?? [])
    .filter((step) => step.required)
    .map((step) => step.id),
);

const allStepsComplete = computed(
  () =>
    requiredStepIds.value.length > 0 &&
    requiredStepIds.value.every((id) => completedSteps.value.includes(id)),
);

function isFiniteVec3(value: unknown): value is [number, number, number] {
  return (
    Array.isArray(value) &&
    value.length === 3 &&
    value.every((entry) => typeof entry === "number" && Number.isFinite(entry))
  );
}

function isFiniteMat3(
  value: unknown,
): value is [
  [number, number, number],
  [number, number, number],
  [number, number, number],
] {
  return (
    Array.isArray(value) &&
    value.length === 3 &&
    value.every((row) => isFiniteVec3(row))
  );
}

function isFiniteScalar(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** Only real, complete Stage 6.3 evidence may enter Stage 9 flashable refs. */
function isImportableFit(
  sensorId: SensorId,
  fit: SensorCalibrationCoefficients | undefined,
): fit is SensorCalibrationCoefficients {
  if (!fit || fit.source !== "hardware" || fit.passed !== true) return false;
  if (sensorId === "accel")
    return isFiniteVec3(fit.bias) && isFiniteVec3(fit.scale);
  if (sensorId === "gyro") return isFiniteVec3(fit.bias);
  if (sensorId === "mag") {
    return isFiniteVec3(fit.hardIron ?? fit.bias) && isFiniteMat3(fit.softIron);
  }
  return isFiniteScalar(fit.zeroOffset ?? fit.bias);
}

const importableSensorIds = computed(() => {
  const cal = hardware.calibrationProjection.sensorCalibrations;
  return (["accel", "gyro", "mag", "baro", "pitot"] as const).filter(
    (sensorId) => isImportableFit(sensorId, cal[sensorId]),
  );
});

const presentStage63Fits = computed(() =>
  Object.values(hardware.calibrationProjection.sensorCalibrations).filter(Boolean),
);

const blockedStage63FitCount = computed(
  () => presentStage63Fits.value.length - importableSensorIds.value.length,
);

const hasImportableCalibration = computed(
  () => importableSensorIds.value.length > 0,
);

function selectCoefficientInput(inputId: string) {
  selectedCoefficientInputId.value = inputId;
  void nextTick(() => {
    const input = document.querySelector<HTMLInputElement>(
      `[data-test="${inputId}"]`,
    );
    input?.focus();
  });
}

function coefficientInputClass(inputId: string): Record<string, boolean> {
  return {
    "cal-coefficient-input--selected":
      selectedCoefficientInputId.value === inputId,
  };
}

function setTupleValue(
  target: [number, number, number],
  index: number,
  value: string,
): [number, number, number] {
  const next = [...target] as [number, number, number];
  next[index] = Number(value);
  return next;
}

function clearImported(sensorId: SensorId) {
  if (importedFrom.value[sensorId]) {
    const next = { ...importedFrom.value };
    delete next[sensorId];
    importedFrom.value = next;
  }
}

function setGyroBias(index: number, value: string) {
  gyroBias.value = setTupleValue(gyroBias.value, index, value);
  clearImported("gyro");
}

function setAccelBias(index: number, value: string) {
  accelBias.value = setTupleValue(accelBias.value, index, value);
  clearImported("accel");
}

function setAccelScale(index: number, value: string) {
  accelScale.value = setTupleValue(accelScale.value, index, value);
  clearImported("accel");
}

function setMagHardIron(index: number, value: string) {
  magHardIron.value = setTupleValue(magHardIron.value, index, value);
  clearImported("mag");
}

function setMagSoftIron(row: number, col: number, value: string) {
  const next = magSoftIron.value.map((r) => [...r]) as [
    number,
    number,
    number,
  ][];
  next[row][col] = Number(value);
  magSoftIron.value = next;
  clearImported("mag");
}

function setManualBoardId(value: string) {
  manualBoardId.value = value;
}

/**
 * Read a 3-vector field that may be persisted as `[x, y, z]` or as a
 * scalar (the Phase 1 reducer for pitot/baro emits scalar bias).
 */
function readVec3(
  v: number | readonly number[] | undefined,
  fallback: [number, number, number],
): [number, number, number] {
  if (typeof v === "number") return [v, v, v];
  if (Array.isArray(v) && v.length >= 3) {
    return [Number(v[0]), Number(v[1]), Number(v[2])];
  }
  return fallback;
}

function readScalar(
  v: number | readonly number[] | undefined,
  fallback: number,
): number {
  if (typeof v === "number") return v;
  if (Array.isArray(v) && v.length >= 1) return Number(v[0]);
  return fallback;
}

function readMat3(
  v: number[][] | undefined,
  fallback: [number, number, number][],
): [number, number, number][] {
  if (Array.isArray(v) && v.length >= 3 && v[0]?.length >= 3) {
    return [
      [Number(v[0][0]), Number(v[0][1]), Number(v[0][2])],
      [Number(v[1][0]), Number(v[1][1]), Number(v[1][2])],
      [Number(v[2][0]), Number(v[2][1]), Number(v[2][2])],
    ];
  }
  return fallback;
}

/**
 * Import from the active HardwareConfiguration evidence reducer.
 *
 * Reads `useHardwareStore().calibrationProjection` and projects every
 * present sensor block onto the matching Stage 9
 * form fields. Only complete `passed === true` blocks carrying real
 * `source === 'hardware'` evidence are imported. Synthetic, failed, or
 * malformed fits remain visible in Hardware evidence but never enter the refs that
 * are eligible for a real CAL push.
 *
 * The `importedFrom` map records `fittedAt` per sensor so the per-row
 * IMPORTED badge can render. The badge auto-clears the moment the
 * operator edits a field (Rule #36 — the badge stops claiming
 * provenance the operator no longer owns).
 */
function importFromStage63() {
  const cal = hardware.calibrationProjection.sensorCalibrations;
  const nextImported: Partial<Record<SensorId, string>> = {};

  const accel = cal.accel;
  if (isImportableFit("accel", accel)) {
    accelBias.value = readVec3(accel.bias, accelBias.value);
    accelScale.value = readVec3(accel.scale, accelScale.value);
    nextImported.accel = accel.fittedAt;
  }

  const gyro = cal.gyro;
  if (isImportableFit("gyro", gyro)) {
    gyroBias.value = readVec3(gyro.bias, gyroBias.value);
    nextImported.gyro = gyro.fittedAt;
  }

  const mag = cal.mag;
  if (isImportableFit("mag", mag)) {
    // Prefer the dedicated `hardIron` field; fall back to the
    // shared `bias` field if a legacy block omits it.
    magHardIron.value = readVec3(mag.hardIron ?? mag.bias, magHardIron.value);
    magSoftIron.value = readMat3(mag.softIron, magSoftIron.value);
    nextImported.mag = mag.fittedAt;
  }

  const baro = cal.baro;
  if (isImportableFit("baro", baro)) {
    baroOffsetPa.value = readScalar(
      baro.zeroOffset ?? baro.bias,
      baroOffsetPa.value,
    );
    nextImported.baro = baro.fittedAt;
  }

  const pitot = cal.pitot;
  if (isImportableFit("pitot", pitot)) {
    pitotZeroPa.value = readScalar(
      pitot.zeroOffset ?? pitot.bias,
      pitotZeroPa.value,
    );
    nextImported.pitot = pitot.fittedAt;
  }

  importedFrom.value = nextImported;
}

function importedBadge(
  sensorId: SensorId,
): SensorCalibrationCoefficients["fittedAt"] | null {
  return importedFrom.value[sensorId] ?? null;
}

function toggleStep(id: CalibrationStepId) {
  if (completedSteps.value.includes(id)) {
    completedSteps.value = completedSteps.value.filter((x) => x !== id);
  } else {
    completedSteps.value = [...completedSteps.value, id];
  }
}

async function onStart() {
  lastError.value = "";
  identityNotice.value = "";
  result.value = null;
  pushedCalibration.value = null;
  const routeFlightId = selectedFlightId.value;
  if (!routeFlightId) {
    session.value = null;
    lastError.value = "Start failed: select an explicit GCS flight first";
    return;
  }
  if (flight.detail && flight.detail.flightId !== routeFlightId) {
    session.value = null;
    lastError.value =
      `Start failed: route flight ${routeFlightId} does not match ` +
      `loaded flight ${flight.detail.flightId}`;
    return;
  }
  starting.value = true;
  completedSteps.value = [];
  try {
    const started = await calibrationApi.start({
      flightId: routeFlightId,
      boardId: boardId.value,
      method: method.value,
      port: port.value,
      operatorId: operatorId.value || undefined,
    });
    if (started.flightId !== routeFlightId) {
      throw new Error(
        `calibration start identity mismatch: expected ${routeFlightId}, received ${started.flightId}`,
      );
    }
    session.value = started;
  } catch (e: unknown) {
    const err = e as {
      response?: { data?: { detail?: unknown } };
      message?: string;
    };
    lastError.value = `Start failed: ${String(err.response?.data?.detail ?? err.message ?? e)}`;
  } finally {
    starting.value = false;
  }
}

async function onFinish() {
  if (!session.value || !allStepsComplete.value) return;
  lastError.value = "";
  if (
    selectedFlightId.value !== session.value.flightId ||
    (flight.detail !== null &&
      flight.detail.flightId !== session.value.flightId)
  ) {
    lastError.value =
      `Finish failed: calibration session is bound to flight ${session.value.flightId}; ` +
      `the current route targets ${selectedFlightId.value || "none"}`;
    return;
  }
  finishing.value = true;
  try {
    const pushed = {
      gyroBias: [...gyroBias.value] as [number, number, number],
      accelBias: [...accelBias.value] as [number, number, number],
      magHardIron: [...magHardIron.value] as [number, number, number],
    };
    const finishResult = await calibrationApi.finish({
      sessionId: session.value.sessionId,
      flightId: session.value.flightId,
      boardId: session.value.boardId,
      method: session.value.method as Method,
      port: session.value.port,
      operatorId: operatorId.value || undefined,
      completedSteps: completedSteps.value,
      notes: notes.value || undefined,
      gyroBiasRadS: gyroBias.value,
      accelBiasMS2: accelBias.value,
      accelScale: accelScale.value,
      imuTempC: imuTempC.value,
      magHardIronUt: magHardIron.value,
      // 3×3 by construction (init + setMagSoftIron + readMat3 all preserve
      // shape); narrow the loose ref type to the API's fixed-matrix contract.
      magSoftIron: magSoftIron.value as [
        [number, number, number],
        [number, number, number],
        [number, number, number],
      ],
      baroOffsetPa: baroOffsetPa.value,
      pitotZeroPa: pitotZeroPa.value,
      verifyAfterWrite: true,
    });
    if (finishResult.flightId !== session.value.flightId) {
      throw new Error(
        `calibration finish identity mismatch: expected ${session.value.flightId}, received ${finishResult.flightId}`,
      );
    }
    result.value = finishResult;
    // A receipt from a previous boot is not proof of this write. Start the
    // visible wait only after the backend confirms the new CAL record.
    flight.clearCalLoadResult();
    // Snapshot only after the backend confirms the write. Subsequent form
    // edits cannot rewrite the provenance of what was actually pushed.
    pushedCalibration.value = pushed;
  } catch (e: unknown) {
    const err = e as {
      response?: { data?: { detail?: unknown } };
      message?: string;
    };
    lastError.value = `Finish failed: ${String(err.response?.data?.detail ?? err.message ?? e)}`;
  } finally {
    finishing.value = false;
  }
}

function onReset() {
  clearIdentityBoundWorkflow();
  identityNotice.value = "";
  notes.value = "";
  lastError.value = "";
  importedFrom.value = {};
}
</script>

<template>
  <main class="mx-auto max-w-5xl px-6 pb-24 pt-24">
    <header class="space-y-3 border-b border-line pb-8">
      <div class="flex items-center gap-2 text-2xs text-text-muted">
        <ShieldCheck :size="12" :stroke-width="1.7" />
        <span>Stage 9 · Calibration</span>
      </div>
      <h1
        class="font-display font-light text-text-primary"
        style="font-size: clamp(1.8rem, 3.5vw, 2.5rem); line-height: 1.05"
      >
        Calibration push
      </h1>
      <p
        class="max-w-2xl text-sm font-light leading-relaxed text-text-secondary"
      >
        CAL records use the independent calibration key and write to the CAL
        partition after the flight image is burned.
      </p>
    </header>

    <section class="grid gap-6 py-8 lg:grid-cols-[0.9fr_1.1fr]">
      <div
        class="space-y-4 rounded-md border border-line bg-graphite-surface/35 p-5"
      >
        <h2 class="font-display text-sm font-medium text-text-primary">
          Target
        </h2>

        <div
          class="space-y-2 rounded-md border border-line/80 bg-graphite-deeper/30 p-3"
        >
          <label
            class="flex items-center gap-2 text-2xs text-text-muted"
            for="cal-flight-id"
          >
            <Radio :size="12" :stroke-width="1.7" />
            GCS flight receipt target
          </label>
          <select
            id="cal-flight-id"
            :value="selectedFlightId"
            class="w-full rounded-md border border-line bg-graphite-deeper/70 px-3 py-2 font-mono text-2xs text-text-primary"
            data-test="cal-flight-select"
            :disabled="Boolean(session)"
            :title="
              session
                ? 'Reset the calibration session before changing flight'
                : undefined
            "
            @change="selectFlight"
          >
            <option value="">Select the intended flight…</option>
            <option
              v-if="selectedFlightId && !hasSelectedFlightInList"
              :value="selectedFlightId"
            >
              {{ selectedFlightId }} · loading / unavailable
            </option>
            <option
              v-for="candidate in flight.flights"
              :key="candidate.flightId"
              :value="candidate.flightId"
            >
              {{ candidate.missionName }} · {{ candidate.flightId }}
            </option>
          </select>
          <div
            v-if="selectedFlight"
            class="space-y-1 text-3xs text-text-muted"
            data-test="cal-flight-identity"
          >
            <div class="text-text-secondary">
              {{ selectedFlight.missionName }}
            </div>
            <div class="break-all font-mono">
              flight={{ selectedFlight.flightId }}
            </div>
            <div class="break-all font-mono">
              rocket={{ selectedFlight.rocketId }}
            </div>
          </div>
          <p
            v-else-if="selectedFlightId && flight.linkState === 'connecting'"
            class="flex items-center gap-2 text-3xs text-warning"
          >
            <Loader2 :size="11" class="animate-spin" /> Attaching to the
            selected flight…
          </p>
          <p
            v-else-if="selectedFlightId && flight.linkState === 'closed'"
            class="text-3xs text-danger"
            role="alert"
            data-test="cal-flight-error"
          >
            Flight could not be loaded:
            {{ flight.lastError ?? "unknown error" }}
          </p>
          <p
            v-else-if="!selectedFlightId"
            class="text-3xs leading-relaxed text-warning"
            data-test="cal-flight-empty"
          >
            Select the exact GCS flight that will receive this board's boot
            acknowledgement. No latest-flight guess is made.
          </p>
          <p
            v-if="session"
            class="text-3xs text-text-muted"
            data-test="cal-flight-lock-hint"
          >
            Flight target locked to this session. Use Reset before selecting
            another flight.
          </p>
        </div>

        <p
          v-if="identityNotice"
          class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
          role="status"
          data-test="cal-identity-notice"
        >
          {{ identityNotice }}
        </p>

        <label class="block text-2xs text-text-muted" for="board-id"
          >Board</label
        >
        <input
          v-if="boardSource === 'hardware-configuration'"
          id="board-id"
          :value="boardId"
          readonly
          class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-secondary"
          data-test="cal-board-id"
          data-test-source="hardware-configuration"
        />
        <input
          v-else
          id="board-id"
          :value="manualBoardId"
          class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
          data-test="cal-board-id"
          data-test-source="manual"
          @input="setManualBoardId(($event.target as HTMLInputElement).value)"
        />
        <p
          v-if="boardSource === 'hardware-configuration'"
          class="text-3xs text-text-muted"
          data-test="cal-board-source-banner"
        >
          From the signed Stage 6 HardwareConfiguration board identity.
        </p>
        <p
          v-else
          class="text-3xs text-warning"
          data-test="cal-board-source-banner"
        >
          No flight controller selected in Stage 2 — type the board id manually.
        </p>

        <label class="block text-2xs text-text-muted" for="cal-method"
          >Method</label
        >
        <select
          id="cal-method"
          v-model="method"
          class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
          data-test="cal-method"
        >
          <option value="dfu">dfu</option>
          <option value="swd">swd</option>
          <option value="px4">px4</option>
          <option value="can">can</option>
        </select>

        <label class="block text-2xs text-text-muted" for="cal-port"
          >Port</label
        >
        <input
          id="cal-port"
          v-model="port"
          class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
          data-test="cal-port"
        />

        <label class="block text-2xs text-text-muted" for="operator-id"
          >Operator</label
        >
        <input
          id="operator-id"
          v-model="operatorId"
          class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
          data-test="cal-operator-id"
        />

        <button
          type="button"
          class="inline-flex items-center gap-2 rounded-md border border-accent/40 bg-accent/[0.08] px-4 py-2 text-sm font-medium text-accent transition-colors hover:bg-accent/[0.14] disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="starting || !selectedFlightId || !boardId || !operatorId"
          :aria-busy="starting"
          data-test="cal-start-button"
          @click="onStart"
        >
          <Loader2
            v-if="starting"
            :size="14"
            :stroke-width="1.6"
            class="animate-spin"
          />
          <Cpu v-else :size="14" :stroke-width="1.6" />
          <span>{{ starting ? "Starting" : "Start" }}</span>
        </button>
      </div>

      <div
        class="space-y-4 rounded-md border border-line bg-graphite-surface/35 p-5"
      >
        <div class="flex items-center justify-between gap-3">
          <h2 class="font-display text-sm font-medium text-text-primary">
            Six-step record
          </h2>
          <span
            class="font-mono text-3xs text-text-muted"
            data-test="cal-session-id"
          >
            {{ session?.sessionId ?? "no-session" }}
          </span>
        </div>

        <ol class="space-y-2" data-test="cal-steps">
          <li
            v-for="step in session?.steps ?? []"
            :key="step.id"
            class="flex items-start gap-3 rounded-md border border-line/70 bg-graphite-deeper/25 px-3 py-2"
          >
            <button
              type="button"
              class="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded border border-line text-text-muted transition-colors hover:border-accent hover:text-accent"
              :class="
                completedSteps.includes(step.id)
                  ? 'border-success text-success'
                  : ''
              "
              :aria-pressed="completedSteps.includes(step.id)"
              :data-test="`cal-step-${step.id}`"
              @click="toggleStep(step.id)"
            >
              <CheckCircle2 :size="14" :stroke-width="1.7" />
            </button>
            <div class="min-w-0">
              <div class="font-display text-sm text-text-primary">
                {{ step.label || stepFallbackLabel(step.id) }}
              </div>
              <div class="text-2xs leading-relaxed text-text-muted">
                {{ step.detail }}
              </div>
            </div>
          </li>
        </ol>

        <p
          v-if="!session"
          class="rounded-md border border-line bg-graphite-deeper/30 p-4 text-2xs text-text-muted"
        >
          Start creates the audited calibration session and returns the
          canonical step list.
        </p>
      </div>
    </section>

    <section class="grid gap-6 lg:grid-cols-2">
      <div
        class="space-y-5 rounded-md border border-line bg-graphite-surface/35 p-5"
      >
        <div class="flex items-center justify-between gap-3">
          <h2 class="font-display text-sm font-medium text-text-primary">
            IMU and mag coefficients
          </h2>
          <button
            type="button"
            class="inline-flex items-center gap-2 rounded-md border border-accent/40 bg-accent/[0.06] px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/[0.12] disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="!hasImportableCalibration"
            data-test="cal-import-from-stage6"
            @click="importFromStage63"
          >
            Import from Stage 6.3
          </button>
        </div>

        <p
          v-if="presentStage63Fits.length === 0"
          class="text-3xs text-text-muted"
          data-test="cal-import-empty-hint"
        >
          {{ t("calibrationVisuals.import.none") }}
        </p>
        <p
          v-else-if="blockedStage63FitCount > 0"
          class="rounded-sm border border-warning/30 bg-warning/[0.06] px-3 py-2 text-3xs leading-relaxed text-warning"
          data-test="cal-import-blocked-hint"
          role="status"
        >
          {{
            t("calibrationVisuals.import.blocked", {
              blocked: blockedStage63FitCount,
              ready: importableSensorIds.length,
            })
          }}
        </p>

        <div class="space-y-2">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <span>Gyro bias rad/s</span>
            <span
              v-if="importedBadge('gyro')"
              class="rounded-sm border border-success/40 bg-success/[0.08] px-1.5 py-0.5 font-mono text-3xs text-success"
              data-test="cal-imported-gyro"
              >IMPORTED · {{ importedBadge("gyro") }}</span
            >
          </div>
          <div class="grid grid-cols-3 gap-2">
            <input
              v-for="(_, index) in gyroBias"
              :key="`gyro-${index}`"
              :value="gyroBias[index]"
              type="number"
              step="0.0001"
              :min="CAL_ENVELOPE.gyroBiasRadS.min"
              :max="CAL_ENVELOPE.gyroBiasRadS.max"
              class="rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              :class="coefficientInputClass(`cal-gyro-${index}`)"
              :aria-label="`${COEFFICIENT_AXES[index]} gyro bias`"
              :data-test="`cal-gyro-${index}`"
              @focus="selectedCoefficientInputId = `cal-gyro-${index}`"
              @input="
                setGyroBias(index, ($event.target as HTMLInputElement).value)
              "
            />
          </div>
        </div>

        <div class="space-y-2">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <span>Accel bias m/s2 + scale</span>
            <span
              v-if="importedBadge('accel')"
              class="rounded-sm border border-success/40 bg-success/[0.08] px-1.5 py-0.5 font-mono text-3xs text-success"
              data-test="cal-imported-accel"
              >IMPORTED · {{ importedBadge("accel") }}</span
            >
          </div>
          <div class="grid grid-cols-3 gap-2">
            <input
              v-for="(_, index) in accelBias"
              :key="`accel-bias-${index}`"
              :value="accelBias[index]"
              type="number"
              step="0.0001"
              :min="CAL_ENVELOPE.accelBiasMS2.min"
              :max="CAL_ENVELOPE.accelBiasMS2.max"
              class="rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              :class="coefficientInputClass(`cal-accel-bias-${index}`)"
              :aria-label="`${COEFFICIENT_AXES[index]} accelerometer bias`"
              :data-test="`cal-accel-bias-${index}`"
              @focus="selectedCoefficientInputId = `cal-accel-bias-${index}`"
              @input="
                setAccelBias(index, ($event.target as HTMLInputElement).value)
              "
            />
          </div>
          <div class="grid grid-cols-3 gap-2">
            <input
              v-for="(_, index) in accelScale"
              :key="`accel-scale-${index}`"
              :value="accelScale[index]"
              type="number"
              step="0.0001"
              :min="CAL_ENVELOPE.accelScale.min"
              :max="CAL_ENVELOPE.accelScale.max"
              class="rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              :class="coefficientInputClass(`cal-accel-scale-${index}`)"
              :aria-label="`${COEFFICIENT_AXES[index]} accelerometer scale S${COEFFICIENT_AXES[index].toLowerCase()}${COEFFICIENT_AXES[index].toLowerCase()}`"
              :title="`${COEFFICIENT_AXES[index]} diagonal scale (S${COEFFICIENT_AXES[index].toLowerCase()}${COEFFICIENT_AXES[index].toLowerCase()})`"
              :data-test="`cal-accel-scale-${index}`"
              @focus="selectedCoefficientInputId = `cal-accel-scale-${index}`"
              @input="
                setAccelScale(index, ($event.target as HTMLInputElement).value)
              "
            />
          </div>
        </div>

        <div class="space-y-2">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <span>Mag hard iron uT</span>
            <span
              v-if="importedBadge('mag')"
              class="rounded-sm border border-success/40 bg-success/[0.08] px-1.5 py-0.5 font-mono text-3xs text-success"
              data-test="cal-imported-mag"
              >IMPORTED · {{ importedBadge("mag") }}</span
            >
          </div>
          <div class="grid grid-cols-3 gap-2">
            <input
              v-for="(_, index) in magHardIron"
              :key="`mag-${index}`"
              :value="magHardIron[index]"
              type="number"
              step="0.001"
              :min="CAL_ENVELOPE.magHardIronUt.min"
              :max="CAL_ENVELOPE.magHardIronUt.max"
              class="rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              :class="coefficientInputClass(`cal-mag-${index}`)"
              :aria-label="`${COEFFICIENT_AXES[index]} magnetometer hard-iron microtesla`"
              :data-test="`cal-mag-${index}`"
              @focus="selectedCoefficientInputId = `cal-mag-${index}`"
              @input="
                setMagHardIron(index, ($event.target as HTMLInputElement).value)
              "
            />
          </div>
        </div>

        <div class="space-y-2">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <span>Mag soft iron (3×3 inverse)</span>
          </div>
          <div class="space-y-1">
            <div
              v-for="(row, rowIndex) in magSoftIron"
              :key="`mag-soft-${rowIndex}`"
              class="grid grid-cols-3 gap-2"
            >
              <input
                v-for="(_, colIndex) in row"
                :key="`mag-soft-${rowIndex}-${colIndex}`"
                :value="magSoftIron[rowIndex][colIndex]"
                type="number"
                step="0.001"
                :min="CAL_ENVELOPE.magSoftIron.min"
                :max="CAL_ENVELOPE.magSoftIron.max"
                class="rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
                :class="
                  coefficientInputClass(`cal-mag-soft-${rowIndex}-${colIndex}`)
                "
                :aria-label="`M${COEFFICIENT_AXES[rowIndex].toLowerCase()}${COEFFICIENT_AXES[colIndex].toLowerCase()}: corrected ${COEFFICIENT_AXES[rowIndex]} from raw ${COEFFICIENT_AXES[colIndex]}`"
                :data-test="`cal-mag-soft-${rowIndex}-${colIndex}`"
                @focus="
                  selectedCoefficientInputId = `cal-mag-soft-${rowIndex}-${colIndex}`
                "
                @input="
                  setMagSoftIron(
                    rowIndex,
                    colIndex,
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </div>
          </div>
        </div>
      </div>

      <div
        class="space-y-5 rounded-md border border-line bg-graphite-surface/35 p-5"
      >
        <h2 class="font-display text-sm font-medium text-text-primary">
          Air data and push
        </h2>

        <div class="grid gap-3 sm:grid-cols-3">
          <label class="space-y-1 text-2xs text-text-muted">
            <span>IMU temp C</span>
            <input
              v-model.number="imuTempC"
              type="number"
              step="0.1"
              :min="CAL_ENVELOPE.imuTempC.min"
              :max="CAL_ENVELOPE.imuTempC.max"
              class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              data-test="cal-temp"
            />
          </label>
          <label class="space-y-1 text-2xs text-text-muted">
            <div class="flex items-center gap-2">
              <span>Baro offset Pa</span>
              <span
                v-if="importedBadge('baro')"
                class="rounded-sm border border-success/40 bg-success/[0.08] px-1.5 py-0.5 font-mono text-3xs text-success"
                data-test="cal-imported-baro"
                >IMP</span
              >
            </div>
            <input
              v-model.number="baroOffsetPa"
              type="number"
              step="0.1"
              :min="CAL_ENVELOPE.baroOffsetPa.min"
              :max="CAL_ENVELOPE.baroOffsetPa.max"
              class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              data-test="cal-baro"
              @input="clearImported('baro')"
            />
          </label>
          <label class="space-y-1 text-2xs text-text-muted">
            <div class="flex items-center gap-2">
              <span>Pitot zero Pa</span>
              <span
                v-if="importedBadge('pitot')"
                class="rounded-sm border border-success/40 bg-success/[0.08] px-1.5 py-0.5 font-mono text-3xs text-success"
                data-test="cal-imported-pitot"
                >IMP</span
              >
            </div>
            <input
              v-model.number="pitotZeroPa"
              type="number"
              step="0.1"
              :min="CAL_ENVELOPE.pitotZeroPa.min"
              :max="CAL_ENVELOPE.pitotZeroPa.max"
              class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 font-mono text-2xs text-text-primary"
              data-test="cal-pitot"
              @input="clearImported('pitot')"
            />
          </label>
        </div>

        <label class="block space-y-1 text-2xs text-text-muted">
          <span>Notes</span>
          <textarea
            v-model="notes"
            rows="4"
            class="w-full rounded-md border border-line bg-graphite-deeper/50 px-3 py-2 text-2xs text-text-primary"
            data-test="cal-notes"
          />
        </label>

        <button
          type="button"
          class="inline-flex items-center gap-2 rounded-md border border-success/40 bg-success/[0.08] px-4 py-2 text-sm font-medium text-success transition-colors hover:bg-success/[0.14] disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="!session || !allStepsComplete || finishing"
          :aria-busy="finishing"
          data-test="cal-finish-button"
          @click="onFinish"
        >
          <Loader2
            v-if="finishing"
            :size="14"
            :stroke-width="1.6"
            class="animate-spin"
          />
          <Upload v-else :size="14" :stroke-width="1.6" />
          <span>{{ finishing ? "Pushing" : "Finish + push CAL" }}</span>
        </button>

        <button
          v-if="session || result"
          type="button"
          class="ms-2 rounded-md border border-line px-4 py-2 text-sm text-text-muted transition-colors hover:border-text-muted hover:text-text-primary"
          data-test="cal-reset-button"
          @click="onReset"
        >
          Reset
        </button>

        <p
          v-if="lastError"
          class="rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
          role="alert"
        >
          {{ lastError }}
        </p>

        <div
          v-if="boundResult"
          class="space-y-2 rounded-md border border-success/30 bg-success/[0.06] p-4 text-2xs text-success"
          data-test="cal-done-section"
        >
          <div class="font-display text-sm text-text-primary">
            CAL record written
          </div>
          <div class="grid gap-1 font-mono">
            <span>flight={{ boundResult.flightId }}</span>
            <span>address={{ boundResult.flash.address }}</span>
            <span>bytes={{ boundResult.flash.bytesWritten }}</span>
            <span>crc32={{ boundResult.flash.crc32 }}</span>
            <span>signature={{ boundResult.flash.signatureMode }}</span>
            <span>audit={{ boundResult.flash.auditId }}</span>
          </div>
        </div>

        <section
          v-if="boundResult"
          class="space-y-4 rounded-md border border-line bg-graphite-deeper/25 p-4"
          data-test="cal-proof-chain"
          aria-label="Calibration proof chain"
        >
          <div class="grid gap-2 sm:grid-cols-3">
            <div class="border-s-2 border-success ps-3">
              <div class="text-3xs uppercase tracking-wider text-text-muted">
                01 · Written
              </div>
              <div class="mt-1 text-2xs text-success">
                CAL partition verified
              </div>
            </div>
            <div
              :class="
                flight.calLoadResult ? 'border-success' : 'border-warning'
              "
              class="border-s-2 ps-3"
            >
              <div class="text-3xs uppercase tracking-wider text-text-muted">
                02 · Boot
              </div>
              <div
                class="mt-1 text-2xs"
                :class="flight.calLoadResult ? 'text-success' : 'text-warning'"
              >
                {{
                  flight.calLoadResult
                    ? "Acknowledgement received"
                    : "Awaiting board reboot"
                }}
              </div>
            </div>
            <div
              :class="appliedRailClass"
              class="border-s-2 ps-3"
              data-test="cal-applied-rail"
            >
              <div class="text-3xs uppercase tracking-wider text-text-muted">
                03 · Applied
              </div>
              <div class="mt-1 text-2xs">
                {{ receiptVerdict.railLabel }}
              </div>
            </div>
          </div>

          <CalibrationReceipt
            :receipt="flight.calLoadResult"
            :pushed-gyro-bias="pushedCalibration?.gyroBias ?? null"
            :pushed-accel-bias="pushedCalibration?.accelBias ?? null"
            :pushed-mag-hard-iron="pushedCalibration?.magHardIron ?? null"
            :expected-fingerprint="boundResult.flash.keyFingerprint"
          />

          <div
            class="flex flex-col gap-2 border-t border-line pt-4 sm:flex-row sm:items-center sm:justify-between"
          >
            <p
              class="text-3xs"
              :class="
                receiptVerdict.isFullMatch ? 'text-success' : 'text-warning'
              "
            >
              {{
                receiptVerdict.isFullMatch
                  ? "Receipt fully matches this flight write. Pre-flight handoff is unlocked."
                  : `Pre-flight handoff locked · ${receiptVerdict.railLabel}`
              }}
            </p>
            <button
              type="button"
              class="inline-flex shrink-0 items-center justify-center gap-2 rounded-md border border-accent/40 bg-accent/[0.08] px-4 py-2 text-sm font-medium text-accent transition-colors hover:bg-accent/[0.14] focus:outline-none focus:ring-2 focus:ring-accent/40"
              data-test="cal-continue-preflight"
              :disabled="!receiptVerdict.isFullMatch"
              @click="continueToPreflight"
            >
              {{
                receiptVerdict.isFullMatch
                  ? "Continue to Pre-flight"
                  : "Resolve receipt before Pre-flight"
              }}
              <ArrowRight :size="14" :stroke-width="1.7" />
            </button>
          </div>
        </section>
      </div>
    </section>

    <CalibrationCoefficientVisual
      class="mt-6"
      :gyro-bias="gyroBias"
      :accel-bias="accelBias"
      :accel-scale="accelScale"
      :mag-hard-iron="magHardIron"
      :mag-soft-iron="magSoftIron"
      :provenance="{
        gyro: importedFrom.gyro ?? null,
        accel: importedFrom.accel ?? null,
        mag: importedFrom.mag ?? null,
      }"
      :selected-input-id="selectedCoefficientInputId"
      @select-input="selectCoefficientInput"
    />
  </main>
</template>

<style scoped>
.cal-coefficient-input--selected {
  border-color: rgb(85 216 245 / 0.9);
  box-shadow: 0 0 0 2px rgb(85 216 245 / 0.14);
}
</style>
