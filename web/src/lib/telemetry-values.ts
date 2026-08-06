/** Keep unavailable telemetry out of plots instead of coercing null to zero. */
export function finiteTelemetryValues(values: readonly unknown[]): number[] {
  return values.filter(
    (value): value is number =>
      typeof value === "number" && Number.isFinite(value),
  );
}
