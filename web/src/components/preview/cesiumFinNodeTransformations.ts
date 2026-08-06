// SPDX-License-Identifier: Apache-2.0

import { controlSurfaceNodeName } from "@/composers/buildRocket";
import {
  LOGGED_FIN_CHANNEL_COUNT,
  loggedFinDeflectionRad,
} from "./finDeflectionVisual";

type CesiumNS = typeof import("cesium");

/**
 * Create live Cesium glTF-node transforms for the named buildRocket hinges.
 * The callback reads the current interpolated run-log vector at render time;
 * no duplicate clock, smoothing state, or fabricated animation is introduced.
 */
export function createCesiumFinNodeTransformations(
  C: CesiumNS,
  readFinDeflections: () => readonly number[] | null | undefined,
): import("cesium").PropertyBag {
  const nodeTransformations = new C.PropertyBag();
  for (let index = 0; index < LOGGED_FIN_CHANNEL_COUNT; index += 1) {
    const rotation = new C.CallbackProperty(
      (_time, result: import("cesium").Quaternion | undefined) =>
        C.Quaternion.fromAxisAngle(
          C.Cartesian3.UNIT_X,
          loggedFinDeflectionRad(readFinDeflections(), index),
          result ?? new C.Quaternion(),
        ),
      false,
    );
    nodeTransformations.addProperty(
      controlSurfaceNodeName(index),
      new C.NodeTransformationProperty({ rotation }),
    );
  }
  return nodeTransformations;
}
