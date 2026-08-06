import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import {
  compileFlightGncPackage,
  getFlightExecutionAuthoringStatus,
  isFlightExecutionV2Contained,
  listFlightGncPackages,
  listFlightExecutionPackages,
  listFlightReleases,
  readFlightRelease,
  signFlightGncPackage,
  type CompileFlightGncRequest,
} from "../flightPackages";

beforeEach(() => {
  vi.restoreAllMocks();
});

const gncRequest: CompileFlightGncRequest = {
  gnc_design_id: "gnc-design-signed-1",
};

describe("FlightGncPackage API wire", () => {
  it("sends only the inherited GNC identity", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: { status: "compiled" } } as never);
    await compileFlightGncPackage(gncRequest);

    expect(spy).toHaveBeenCalledWith(
      "/flight-packages/gnc/compile",
      gncRequest,
    );
    const body = spy.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(Object.keys(body)).toEqual(["gnc_design_id"]);
    expect(body).not.toHaveProperty("compiler_version");
    expect(body).not.toHaveProperty("scheduler_rates");
    expect(body).not.toHaveProperty("qualified_envelope");
    expect(body).not.toHaveProperty("derived_runtime_models");
    expect(body).not.toHaveProperty("compatible_firmware_hashes");
    expect(body).not.toHaveProperty("board_profiles");
    expect(body).not.toHaveProperty("design_evidence_hash");
    expect(body).not.toHaveProperty("vehicle_design_hash");
    expect(body).not.toHaveProperty("vehicle");
    expect(body).not.toHaveProperty("vehicle_draft");
    expect(body).not.toHaveProperty("mission");
    expect(body).not.toHaveProperty("simulation_scenario");
  });

  it("lists durable GNC package history", async () => {
    const spy = vi.spyOn(api, "get").mockResolvedValue({ data: [] } as never);
    await expect(listFlightGncPackages()).resolves.toEqual([]);
    expect(spy).toHaveBeenCalledWith("/flight-packages/gnc");
  });

  it("URL-encodes the GNC package id on sign", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: { status: "signed" } } as never);
    await signFlightGncPackage("gnc package/1");
    expect(spy).toHaveBeenCalledWith(
      "/flight-packages/gnc/gnc%20package%2F1/sign",
    );
  });
});

describe("FlightExecutionPackage API wire", () => {
  it("reads the server-owned fail-closed authoring status", async () => {
    const status = {
      schema_version: "m13.flight-execution-authoring-status.v1",
      authoring_enabled: false,
      signing_enabled: false,
      build_enabled: false,
      release_enabled: false,
      upload_enabled: false,
      operational_mission_enabled: false,
      certificate_signing_enabled: false,
      history_read_enabled: true,
      integrity_verification_enabled: true,
      revocation_enabled: true,
      contained_schema: "m13.flight-execution-package.v2",
      replacement_artifact: "FlightEventPlan",
      reason: "flight_execution_v2_contained",
      message: "FlightExecution v2 is contained.",
    } as const;
    const spy = vi.spyOn(api, "get").mockResolvedValue({ data: status });

    await expect(getFlightExecutionAuthoringStatus()).resolves.toEqual(status);
    expect(spy).toHaveBeenCalledWith(
      "/flight-packages/execution/authoring-status",
    );
    expect(isFlightExecutionV2Contained(status)).toBe(true);
  });

  it("rejects partial or forward-enabled containment responses", () => {
    const complete = {
      schema_version: "m13.flight-execution-authoring-status.v1",
      authoring_enabled: false,
      signing_enabled: false,
      build_enabled: false,
      release_enabled: false,
      upload_enabled: false,
      operational_mission_enabled: false,
      certificate_signing_enabled: false,
      history_read_enabled: true,
      integrity_verification_enabled: true,
      revocation_enabled: true,
      contained_schema: "m13.flight-execution-package.v2",
      replacement_artifact: "FlightEventPlan",
      reason: "flight_execution_v2_contained",
      message: "FlightExecution v2 is contained.",
    } as const;

    expect(isFlightExecutionV2Contained(null)).toBe(false);
    expect(
      isFlightExecutionV2Contained({
        ...complete,
        upload_enabled: true,
      } as never),
    ).toBe(false);
    const { revocation_enabled: _missing, ...partial } = complete;
    expect(isFlightExecutionV2Contained(partial as never)).toBe(false);
  });

  it("lists the durable execution package history", async () => {
    const spy = vi.spyOn(api, "get").mockResolvedValue({ data: [] } as never);
    await expect(listFlightExecutionPackages()).resolves.toEqual([]);
    expect(spy).toHaveBeenCalledWith("/flight-packages/execution");
  });

  it("propagates status read failures so consumers remain blocked", async () => {
    vi.spyOn(api, "get").mockRejectedValue(new Error("status unavailable"));
    await expect(getFlightExecutionAuthoringStatus()).rejects.toThrow(
      "status unavailable",
    );
  });
});

describe("FlightRelease API wire", () => {
  it("lists the server-owned durable release evidence", async () => {
    const spy = vi.spyOn(api, "get").mockResolvedValue({ data: [] } as never);
    await expect(listFlightReleases()).resolves.toEqual([]);
    expect(spy).toHaveBeenCalledWith("/flight-packages/releases");
  });

  it("URL-encodes the release id on read", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: { build_id: "build-1" } } as never);
    await readFlightRelease("release id/1");
    expect(spy).toHaveBeenCalledWith(
      "/flight-packages/releases/release%20id%2F1",
    );
  });

  it("propagates authority read failures for fail-closed consumers", async () => {
    vi.spyOn(api, "get").mockRejectedValue(new Error("authority offline"));
    await expect(listFlightReleases()).rejects.toThrow("authority offline");
  });
});
