import type {
  SensorCalibrationCoefficients,
  SensorCalibrationsBySensor,
  SensorId,
} from "@/types/hardware";
import type {
  HardwareConfigurationRecord,
  HardwareEvidenceRecord,
} from "@/types/hardwareConfiguration";

export interface HardwareCalibrationProjection {
  sensorCalibrations: SensorCalibrationsBySensor;
  evidenceId: string | null;
  measuredAt: string | null;
}

const SENSOR_IDS = ["accel", "gyro", "mag", "pitot", "baro"] as const;

function finiteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function finiteVec3(value: unknown): value is [number, number, number] {
  return (
    Array.isArray(value) && value.length === 3 && value.every(finiteNumber)
  );
}

function finiteScalarOrVec3(
  value: unknown,
): value is number | [number, number, number] {
  return finiteNumber(value) || finiteVec3(value);
}

function finiteMat3(value: unknown): value is number[][] {
  return Array.isArray(value) && value.length === 3 && value.every(finiteVec3);
}

function parseFit(
  sensorId: SensorId,
  raw: unknown,
): SensorCalibrationCoefficients | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const row = raw as Record<string, unknown>;
  if (
    row.sensorId !== sensorId ||
    typeof row.componentInstanceId !== "string" ||
    row.componentInstanceId.length === 0 ||
    !Array.isArray(row.channelIds) ||
    row.channelIds.length === 0 ||
    !row.channelIds.every(
      (channelId) => typeof channelId === "string" && channelId.length > 0,
    ) ||
    row.source !== "hardware" ||
    typeof row.fittedAt !== "string" ||
    !Number.isFinite(Date.parse(row.fittedAt)) ||
    !Number.isInteger(row.sampleCount) ||
    (row.sampleCount as number) <= 0 ||
    !finiteNumber(row.residualRms) ||
    !finiteScalarOrVec3(row.bias) ||
    !finiteScalarOrVec3(row.scale)
  ) {
    return null;
  }
  if (
    sensorId === "mag" &&
    row.softIron !== undefined &&
    !finiteMat3(row.softIron)
  ) {
    return null;
  }
  if (row.hardIron !== undefined && !finiteVec3(row.hardIron)) return null;
  if (row.zeroOffset !== undefined && !finiteNumber(row.zeroOffset))
    return null;
  return {
    sensorId,
    // Provenance is inherited from the server-owned evidence envelope. A
    // nested HAL/browser string can never forge it.
    source: "hardware",
    fittedAt: row.fittedAt,
    residualRms: row.residualRms,
    // A calibration payload reaches this projection only when the enclosing
    // server-owned evidence verdict is true. The HAL has no `passed` field.
    passed: true,
    bias: row.bias,
    scale: row.scale,
    ...(row.hardIron !== undefined
      ? { hardIron: row.hardIron as [number, number, number] }
      : {}),
    ...(row.softIron !== undefined
      ? { softIron: row.softIron as number[][] }
      : {}),
    ...(row.zeroOffset !== undefined
      ? { zeroOffset: row.zeroOffset as number }
      : {}),
    ...(typeof row.notes === "string" ? { notes: row.notes } : {}),
  };
}

/** Project only current, exact, server-recorded HAL calibration evidence. */
export function projectHardwareCalibrationEvidence(
  record: HardwareConfigurationRecord | null,
  evidence: readonly HardwareEvidenceRecord[],
): HardwareCalibrationProjection {
  if (!record) {
    return { sensorCalibrations: {}, evidenceId: null, measuredAt: null };
  }
  const current = evidence
    .filter(
      (item) =>
        item.kind === "calibration" &&
        item.source === "hardware" &&
        item.passed === true &&
        item.configuration_id === record.configuration_id &&
        item.configuration_version === record.version &&
        item.topology_fingerprint === record.topology_fingerprint,
    )
    .sort((left, right) =>
      right.recorded_at.localeCompare(left.recorded_at),
    )[0];
  if (!current) {
    return { sensorCalibrations: {}, evidenceId: null, measuredAt: null };
  }
  if (current.payload.kind !== "calibration") {
    return {
      sensorCalibrations: {},
      evidenceId: current.evidence_id,
      measuredAt: current.measured_at,
    };
  }
  const sensorCalibrations: SensorCalibrationsBySensor = {};
  // The authority payload covers every configured sensor instance, including
  // redundant IMUs. The legacy runtime calibration map is keyed only by
  // sensor kind, so select the first canonical (server-sorted) passing row.
  for (const row of current.payload.calibrations) {
    const sensorId = SENSOR_IDS.find((candidate) => candidate === row.sensorId);
    if (!sensorId || sensorCalibrations[sensorId]) continue;
    const parsed = parseFit(sensorId, row);
    if (parsed) sensorCalibrations[sensorId] = parsed;
  }
  return {
    sensorCalibrations,
    evidenceId: current.evidence_id,
    measuredAt: current.measured_at,
  };
}
