import { describe, expect, it } from "vitest";

import { projectHardwareCalibrationEvidence } from "../hardwareCalibrationEvidence";
import type {
  HardwareConfigurationRecord,
  HardwareEvidenceRecord,
} from "@/types/hardwareConfiguration";

const HASH = "a".repeat(64);

function record(): HardwareConfigurationRecord {
  return {
    configuration_id: "cfg-1",
    owner_actor: "operator",
    version: 3,
    configuration: {
      schema_version: 2,
      configuration_purpose: "flight",
      identity: {
        vehicle_id: "vehicle-1",
        vehicle_signed_hash: HASH,
      },
      board: {
        component_id: "board/pixhawk-6x",
        variant_id: "pixhawk-6x",
        board_profile: "mcu",
      },
      components: [],
      assignments: [],
      power: { battery_instance_id: null, rails: [], known_loads: [] },
      applicability: {
        vehicle_family: "single_stage_tactical",
        stabilization_mode: "fin",
        target_profile: "mcu",
      },
      validation: null,
    },
    configuration_hash: HASH,
    topology_fingerprint: HASH,
    catalog_snapshot_sha256: HASH,
    created_at: "2026-07-21T00:00:00Z",
    updated_at: "2026-07-21T00:00:00Z",
    supersedes_configuration_id: null,
    archived_at: null,
    archived_by: null,
    validation_result: null,
    build_result: null,
    signed_at: null,
    signed_by: null,
    signed_hash: null,
    signature_b64: null,
    signed_manifest: null,
  };
}

function evidence(
  overrides: Partial<HardwareEvidenceRecord> = {},
): HardwareEvidenceRecord {
  return {
    kind: "calibration",
    source: "hardware",
    configuration_version: 3,
    topology_fingerprint: HASH,
    probe_channel_ids: ["1234567890abcdef12345678"],
    producer: {
      kind: "hal",
      implementation_id: "target-hal",
      device_identity: "board-serial",
      sample_count: 100,
    },
    passed: true,
    payload: {
      schema_version: 1,
      kind: "calibration",
      configuration_id: "cfg-1",
      configuration_version: 3,
      topology_fingerprint: HASH,
      probe_channel_ids: ["1234567890abcdef12345678"],
      calibrations: [
        {
          componentInstanceId: "accel-primary",
          sensorId: "accel",
          channelIds: ["1234567890abcdef12345678"],
          source: "hardware",
          fittedAt: "2026-07-21T00:00:00Z",
          sampleCount: 100,
          residualRms: 0.01,
          bias: [0.1, 0.2, 0.3],
          scale: [1, 1, 1],
        },
      ],
    },
    measured_at: "2026-07-21T00:00:00Z",
    evidence_id: "evidence-1",
    configuration_id: "cfg-1",
    payload_sha256: HASH,
    recorded_at: "2026-07-21T00:00:01Z",
    recorded_by: "hardware-bridge",
    ...overrides,
  };
}

describe("hardware calibration evidence projection", () => {
  it("projects current HAL evidence and derives provenance from its envelope", () => {
    const projected = projectHardwareCalibrationEvidence(record(), [
      evidence(),
    ]);
    expect(projected.evidenceId).toBe("evidence-1");
    expect(projected.sensorCalibrations.accel).toMatchObject({
      source: "hardware",
      bias: [0.1, 0.2, 0.3],
    });
  });

  it("rejects stale topology/version, synthetic source, and malformed coefficients", () => {
    const candidates = [
      evidence({ configuration_version: 2 }),
      evidence({ topology_fingerprint: "b".repeat(64) }),
      evidence({
        source: "synthetic",
      } as unknown as Partial<HardwareEvidenceRecord>),
      evidence({
        payload: { kind: "calibration", calibrations: [{}] },
      } as Partial<HardwareEvidenceRecord>),
    ];
    for (const candidate of candidates) {
      expect(
        projectHardwareCalibrationEvidence(record(), [candidate])
          .sensorCalibrations,
      ).toEqual({});
    }
  });
});
