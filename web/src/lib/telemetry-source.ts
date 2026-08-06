import type { TelemetryFrame } from "@/api/gcs";

export type TelemetrySource =
  | "idle"
  | "hardware"
  | "sim"
  | "demo"
  | "replay"
  | "unknown";

/** Never infer hardware from a missing source field or legacy mock=false. */
export function telemetrySourceOf(
  frame: TelemetryFrame | null | undefined,
): TelemetrySource {
  if (!frame) return "idle";
  if (
    frame.source === "hardware" ||
    frame.source === "sim" ||
    frame.source === "demo" ||
    frame.source === "replay" ||
    frame.source === "unknown"
  ) {
    return frame.source;
  }
  return frame.mock === true ? "sim" : "unknown";
}
