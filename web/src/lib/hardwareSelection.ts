import {
  freshComponentsConfig,
  type ComponentsConfig,
} from "@/types/components";

const SINGLE_COMPONENT_SLOTS = [
  "fc",
  "imu",
  "gps",
  "baro",
  "mag",
  "pitot",
  "seeker",
  "battery",
  "radio",
] as const;

export function normalizeComponentsConfig(
  raw: Record<string, unknown> | null,
): ComponentsConfig {
  const base = freshComponentsConfig();
  if (raw === null) return base;

  const candidate = raw as Partial<ComponentsConfig>;
  return {
    ...base,
    ...candidate,
    motors: Array.isArray(candidate.motors) ? [...candidate.motors] : [],
    finActuators: Array.isArray(candidate.finActuators)
      ? [...candidate.finActuators]
      : [],
  };
}

export function hasCurrentComponentsShape(
  raw: Record<string, unknown> | null,
): boolean {
  if (raw === null) return false;
  const base = freshComponentsConfig() as unknown as Record<string, unknown>;
  return (
    Object.keys(base).every((key) => key in raw) &&
    Array.isArray(raw.motors) &&
    Array.isArray(raw.finActuators)
  );
}

export function uniqueComponentIds(
  ids: ReadonlyArray<string | null | undefined>,
): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const id of ids) {
    if (typeof id !== "string" || id.length === 0 || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}

export function vehicleComponentIds(
  raw: Record<string, unknown> | null,
): string[] {
  if (!raw) return [];
  const c = raw as Record<string, string | string[] | boolean | null>;
  const ids: Array<string | null | undefined> = [];
  for (const slot of SINGLE_COMPONENT_SLOTS) {
    ids.push(c[slot] as string | null | undefined);
  }
  for (const id of (c.motors as string[] | undefined) ?? []) ids.push(id);
  for (const id of (c.finActuators as string[] | undefined) ?? []) ids.push(id);
  return uniqueComponentIds(ids);
}
