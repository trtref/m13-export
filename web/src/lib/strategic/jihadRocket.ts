import * as THREE from "three";

/**
 * Builds the canonical procedural JIHAD rocket used by the introductory
 * marketing scenes. Display-only (DAL D): no stores, telemetry, or backend.
 *
 * Kept as a focused factory so the home multi-domain scene can render the
 * same geometry and materials without coupling them to scene orchestration.
 */
export function buildJihadRocket(): THREE.Group {
  const g = new THREE.Group();

  const padMat = new THREE.MeshStandardMaterial({
    color: 0x14222b,
    metalness: 0.6,
    roughness: 0.55,
    emissive: 0x081420,
    emissiveIntensity: 0.5,
  });
  const pad = new THREE.Mesh(
    new THREE.CylinderGeometry(1.4, 1.55, 0.18, 6),
    padMat,
  );
  pad.position.y = 0.09;
  g.add(pad);

  const ring = new THREE.Mesh(
    new THREE.TorusGeometry(1.05, 0.04, 8, 60),
    new THREE.MeshStandardMaterial({
      color: 0x4fb8d6,
      emissive: 0x4fb8d6,
      emissiveIntensity: 1.6,
      metalness: 0.6,
      roughness: 0.3,
      transparent: true,
      opacity: 0.9,
    }),
  );
  ring.rotation.x = Math.PI / 2;
  ring.position.y = 0.19;
  g.add(ring);

  const bodyMat = new THREE.MeshStandardMaterial({
    color: 0x4a5c3a,
    metalness: 0.35,
    roughness: 0.55,
    emissive: 0x1a2a14,
    emissiveIntensity: 0.3,
  });
  const lower = new THREE.Mesh(
    new THREE.CylinderGeometry(0.2, 0.22, 1.4, 24),
    bodyMat,
  );
  lower.position.y = 0.88;
  g.add(lower);
  const mid = new THREE.Mesh(
    new THREE.CylinderGeometry(0.18, 0.2, 1.2, 24),
    bodyMat,
  );
  mid.position.y = 2.18;
  g.add(mid);
  const upper = new THREE.Mesh(
    new THREE.CylinderGeometry(0.14, 0.18, 0.9, 24),
    bodyMat,
  );
  upper.position.y = 3.23;
  g.add(upper);

  const noseMat = new THREE.MeshStandardMaterial({
    color: 0x2c2c2c,
    metalness: 0.6,
    roughness: 0.3,
  });
  const nose = new THREE.Mesh(
    new THREE.CylinderGeometry(0.02, 0.14, 0.7, 24),
    noseMat,
  );
  nose.position.y = 4.03;
  g.add(nose);
  const tip = new THREE.Mesh(new THREE.SphereGeometry(0.025, 12, 8), noseMat);
  tip.position.y = 4.4;
  g.add(tip);

  const sandMat = new THREE.MeshStandardMaterial({
    color: 0xc2a566,
    metalness: 0.2,
    roughness: 0.5,
  });
  const sandBand = new THREE.Mesh(
    new THREE.CylinderGeometry(0.205, 0.205, 0.1, 24),
    sandMat,
  );
  sandBand.position.y = 1.5;
  g.add(sandBand);
  const bandMat = new THREE.MeshStandardMaterial({
    color: 0x4fb8d6,
    emissive: 0x4fb8d6,
    emissiveIntensity: 2,
    metalness: 0.6,
    roughness: 0.3,
  });
  const band = new THREE.Mesh(
    new THREE.CylinderGeometry(0.19, 0.19, 0.04, 24),
    bandMat,
  );
  band.position.y = 2.7;
  g.add(band);

  const finMat = new THREE.MeshStandardMaterial({
    color: 0x3a4a30,
    metalness: 0.5,
    roughness: 0.45,
  });
  const finShape = new THREE.Shape();
  finShape.moveTo(0, 0);
  finShape.lineTo(0.35, 0);
  finShape.lineTo(0.28, 0.5);
  finShape.lineTo(0, 0.5);
  finShape.lineTo(0, 0);
  for (let i = 0; i < 4; i += 1) {
    const fin = new THREE.Mesh(
      new THREE.ExtrudeGeometry(finShape, {
        depth: 0.025,
        bevelEnabled: true,
        bevelThickness: 0.008,
        bevelSize: 0.008,
        bevelSegments: 1,
      }),
      finMat,
    );
    fin.rotation.y = (i / 4) * Math.PI * 2;
    fin.position.set(0, 0.25, 0);
    fin.translateX(0.22);
    g.add(fin);
  }

  const canardShape = new THREE.Shape();
  canardShape.moveTo(0, 0);
  canardShape.lineTo(0.18, 0);
  canardShape.lineTo(0.14, 0.18);
  canardShape.lineTo(0, 0.18);
  canardShape.lineTo(0, 0);
  for (let i = 0; i < 4; i += 1) {
    const canard = new THREE.Mesh(
      new THREE.ExtrudeGeometry(canardShape, {
        depth: 0.018,
        bevelEnabled: false,
      }),
      finMat,
    );
    canard.rotation.y = (i / 4) * Math.PI * 2 + Math.PI / 4;
    canard.position.set(0, 2.8, 0);
    canard.translateX(0.18);
    g.add(canard);
  }

  const towerMat = new THREE.MeshStandardMaterial({
    color: 0x2a3a44,
    metalness: 0.7,
    roughness: 0.4,
    emissive: 0x081420,
    emissiveIntensity: 0.4,
  });
  const towerLeg = new THREE.Mesh(
    new THREE.CylinderGeometry(0.04, 0.04, 4, 8),
    towerMat,
  );
  towerLeg.position.set(0.85, 2, 0);
  g.add(towerLeg);
  for (const y of [2.2, 3.3]) {
    const towerArm = new THREE.Mesh(
      new THREE.CylinderGeometry(0.03, 0.03, 0.55, 6),
      towerMat,
    );
    towerArm.rotation.z = Math.PI / 2;
    towerArm.position.set(0.6, y, 0);
    g.add(towerArm);
  }

  return g;
}
