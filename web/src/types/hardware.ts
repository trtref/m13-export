/** Calibration evidence projected from durable Stage-6 configurations. */

/**
 * Physical calibration evidence must originate from the target HAL. The
 * operator_override value is reserved for the Stage-9 manual authoring path;
 * synthetic evidence is never eligible for automatic runtime wiring.
 */
export type ProbeSource = "hardware" | "synthetic";

export type SensorId = "accel" | "gyro" | "mag" | "pitot" | "baro";

export const SENSOR_IDS: readonly SensorId[] = Object.freeze([
  "accel",
  "gyro",
  "mag",
  "pitot",
  "baro",
] as const);

export interface SensorCalibrationCoefficients {
  sensorId: SensorId;
  source: ProbeSource | "operator_override";
  fittedAt: string;
  /** Native residual except mag, whose ellipsoid-fit residual is normalized. */
  residualRms: number;
  passed: boolean;
  bias: [number, number, number] | number;
  scale: [number, number, number] | number;
  /** Stage-9/CAL wire unit: microtesla (µT). */
  hardIron?: [number, number, number];
  softIron?: number[][];
  zeroOffset?: number;
  notes?: string;
}

export type SensorCalibrationsBySensor = Partial<
  Record<SensorId, SensorCalibrationCoefficients>
>;
