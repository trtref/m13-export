import { describe, expect, it, vi } from "vitest";
import {
  BoxGeometry,
  Group,
  Mesh,
  MeshStandardMaterial,
  SphereGeometry,
} from "three";

import { suppressUnauthoredCesiumNoseTip } from "@/components/preview/suppressUnauthoredCesiumNoseTip";

describe("suppressUnauthoredCesiumNoseTip", () => {
  it("removes only the un-authored sphere beyond the procedural nose tip", () => {
    const material = new MeshStandardMaterial({ color: "#4a5240" });
    const authoredBody = new Mesh(new BoxGeometry(1, 1, 1), material);
    const bodySphere = new Mesh(new SphereGeometry(0.1), material);
    bodySphere.position.y = 0;
    const apexBead = new Mesh(new SphereGeometry(0.012), material);
    apexBead.position.y = 1.005;
    const dispose = vi.spyOn(apexBead.geometry, "dispose");
    const group = new Group();
    group.add(authoredBody, bodySphere, apexBead);

    expect(
      suppressUnauthoredCesiumNoseTip({
        group,
        metadata: {
          total_length_m: 2,
          body_length_m: 1.5,
          nose_length_m: 0.5,
          radius_m: 0.1,
        },
      }),
    ).toBe(true);
    expect(group.children).toContain(authoredBody);
    expect(group.children).toContain(bodySphere);
    expect(group.children).not.toContain(apexBead);
    expect(dispose).toHaveBeenCalledOnce();
  });
});
