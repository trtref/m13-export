import { SphereGeometry, type Mesh } from "three";

import type { BuiltRocket } from "@/composers/buildRocket";

/**
 * Remove buildRocket's fixed 12 mm decorative apex bead from this Stage-1
 * export instance. It has no authored-spec field and reads as a handle at the
 * scale of the compact Cesium rail. The actual authored nose mesh is untouched.
 *
 * This remains deliberately local to the Stage-1 clone path: changing the
 * shared builder would also change the existing Stage-4/Cinema presentation.
 */
export function suppressUnauthoredCesiumNoseTip(
  built: Pick<BuiltRocket, "group" | "metadata">,
): boolean {
  const authoredNoseTipY = built.metadata.total_length_m / 2;
  const bead = built.group.children.find((object) => {
    const mesh = object as Mesh;
    return (
      mesh.isMesh &&
      mesh.geometry instanceof SphereGeometry &&
      mesh.position.y > authoredNoseTipY
    );
  }) as Mesh | undefined;
  if (!bead) return false;
  built.group.remove(bead);
  bead.geometry.dispose();
  return true;
}
