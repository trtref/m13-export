// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  CompileFlightGncRequest,
  FlightExecutionAuthoringStatus,
  FlightExecutionPackageRecord,
  FlightGncPackageRecord,
  FlightPackageStatus,
} from "@/api/flightPackages";
import { useI18n } from "@/i18n/useI18n";
import FlightExecutionView from "./FlightExecutionView.vue";

const flightGncCompilerSource = readFileSync(
  resolve(process.cwd(), "src/views/execution/FlightGncCompiler.vue"),
  "utf8",
);

const apiMocks = vi.hoisted(() => ({
  compileGnc: vi.fn(),
  getExecutionStatus: vi.fn(),
  listExecution: vi.fn(),
  listGnc: vi.fn(),
  signGnc: vi.fn(),
}));

const gncApiMocks = vi.hoisted(() => ({
  getDraft: vi.fn(),
}));

vi.mock("@/api/flightPackages", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/flightPackages")>();
  return {
    ...actual,
    compileFlightGncPackage: apiMocks.compileGnc,
    getFlightExecutionAuthoringStatus: apiMocks.getExecutionStatus,
    listFlightExecutionPackages: apiMocks.listExecution,
    listFlightGncPackages: apiMocks.listGnc,
    signFlightGncPackage: apiMocks.signGnc,
  };
});

vi.mock("@/api/gnc", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/gnc")>();
  return {
    ...actual,
    getGncDraft: gncApiMocks.getDraft,
  };
});

const schedulerRates = {
  nav_hz: 100,
  guidance_hz: 50,
  control_hz: 200,
  allocation_hz: 200,
  telemetry_hz: 20,
  health_hz: 10,
};

const qualifiedEnvelope = {
  altitude_m_min: -100,
  altitude_m_max: 120_000,
  speed_m_s_min: 0,
  speed_m_s_max: 3_000,
  mach_min: 0,
  mach_max: 10,
  qbar_pa_min: 0,
  qbar_pa_max: 150_000,
  mass_kg_min: 10,
  mass_kg_max: 10_000,
  max_target_range_m: 500_000,
  max_waypoints: 16,
  allowed_launch_modes: ["ground" as const],
};

function gncRecord(
  status: FlightPackageStatus = "compiled",
  gncDesignHash = "9".repeat(64),
): FlightGncPackageRecord {
  return {
    package: {
      package_id: "gnc-server-package-001",
      schema_version: "m13.flight-gnc-package.v1",
      created_at: "2026-08-05T12:00:00.000Z",
      compiler_version: "m13-flight-gnc-1.0.0",
      navigation_id: "server-navigation-ekf22",
      control_id: "server-control-lqr",
      allocation_id: "server-allocation-qpsolver",
      gain_schedule_artifact: null,
      guidance_program: [
        {
          law_id: "server-terminal-pn",
          guard: "terminal_enable",
          guard_value: null,
          reference_epoch: "target_track",
          preactivation_policy: "hold",
          reset_policy: "reset_on_entry",
          guard_dwell_s: 0.2,
          handoff_type: "crossfade",
          handoff_duration_s: 0.5,
          handoff_slew_rate_mps3: 30,
        },
      ],
      runtime_parameters: [
        {
          path: "control.max_accel_mps2",
          value: 72,
          unit: "m/s2",
          source: "gnc_design",
        },
        {
          path: "actuators.fin_servo.tau_servo_s",
          value: 0.031,
          unit: "s",
          source: "gnc_design",
        },
        {
          path: "actuators.fin_servo.rate_max_dps",
          value: 492,
          unit: "deg/s",
          source: "gnc_design",
        },
      ],
      scheduler_rates: { ...schedulerRates },
      sensor_acceptance_matrix: [
        { phase: "boost", sensor: "imu", accepted: true },
        { phase: "terminal", sensor: "gps", accepted: false },
      ],
      seeker: null,
      execution_topology: "separated",
      derived_runtime_models: [
        {
          field_id: "server.aero.reference_area_m2",
          value: 0.18,
          unit: "m2",
          frame: "body",
          derivation_id: "server-qualified-projection-v2",
          source_hash: "b".repeat(64),
        },
      ],
      qualified_envelope: { ...qualifiedEnvelope },
      gnc_design_hash: gncDesignHash,
    },
    payload_sha256: "f".repeat(64),
    status,
    compiled_by: "gnc-compiler-operator",
    signed_at: status === "signed" ? "2026-08-05T12:05:00.000Z" : null,
    signed_by: status === "signed" ? "independent-gnc-release" : null,
    signer_role: status === "signed" ? "gnc_release_authority" : null,
    signature_b64: status === "signed" ? "signature" : null,
    public_key_b64: status === "signed" ? "public-key" : null,
    revoked_at: null,
    revoked_by: null,
    revocation_reason: null,
    version: status === "signed" ? 2 : 1,
  };
}

function signedGncSource(signed = true) {
  return {
    id: "signed-gnc-design-001",
    ownerActor: "gnc-engineer",
    draft: {},
    version: 4,
    signedAt: signed ? "2026-08-05T11:55:00.000Z" : null,
    signedBy: signed ? "gnc-approver" : null,
    signedHash: signed ? "9".repeat(64) : null,
    signMarginGate: null,
    createdAt: "2026-08-05T11:00:00.000Z",
    lastEditedAt: "2026-08-05T11:50:00.000Z",
  };
}

function executionRecord(): FlightExecutionPackageRecord {
  return {
    package: {
      package_id: "execution-package-001",
      schema_version: "m13.flight-execution-package.v2",
      created_at: "2026-08-05T12:10:00.000Z",
      compiler_version: "m13-flight-exec-1.0.0",
      flight_gnc_package_hash: "1".repeat(64),
      hardware_configuration_hash: "2".repeat(64),
      board_profiles: ["pixhawk6x"],
      compatible_firmware_hashes: ["a".repeat(64)],
      flight_phase_policy: {
        stage_burnout_times_s: [5],
        stage_ignition_delays_s: [0],
        burnout_accel_g: 1,
        burnout_hold_s: 0.2,
        burnout_detection_ratio: 1,
        start_in_free_flight: false,
      },
      lifecycle: [
        {
          from_phase: "boot",
          to_phase: "standby",
          guard: "systems_ready",
          guard_value: null,
          dwell_s: 0,
        },
      ],
      capabilities: [],
      event_profiles: [],
    },
    payload_sha256: "3".repeat(64),
    status: "compiled",
    compiled_by: "flight-software-operator",
    signed_at: null,
    signed_by: null,
    signer_role: null,
    signature_b64: null,
    public_key_b64: null,
    revoked_at: null,
    revoked_by: null,
    revocation_reason: null,
    version: 1,
  };
}

function containedStatus(): FlightExecutionAuthoringStatus {
  return {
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
    message: "FlightExecution v2 is contained by server policy.",
  };
}

let wrapper: VueWrapper | null = null;

async function mountView(): Promise<VueWrapper> {
  wrapper = mount(FlightExecutionView, { attachTo: document.body });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  useI18n().setLocale("en");
  setActivePinia(createPinia());
  apiMocks.getExecutionStatus.mockResolvedValue(containedStatus());
  apiMocks.listExecution.mockResolvedValue([]);
  apiMocks.listGnc.mockResolvedValue([]);
  apiMocks.compileGnc.mockResolvedValue(gncRecord());
  gncApiMocks.getDraft.mockResolvedValue(signedGncSource());
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("Flight GNC and Execution authority workflow", () => {
  it("inherits the signed GNC identity and sends no editable package facts", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    apiMocks.listGnc
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([gncRecord()]);
    const view = await mountView();

    expect(view.get('[data-testid="inherited-gnc-source"]').text()).toContain(
      "Inherited from signed GNC stage",
    );
    expect(view.get('[data-testid="inherited-gnc-status"]').text()).toContain(
      "Signed · ready",
    );
    const compiler = view.get('[data-testid="gnc-compiler"]');
    expect(
      compiler.find('[data-testid="advanced-gnc-qualification"]').exists(),
    ).toBe(false);
    expect(compiler.findAll("input, select, textarea")).toHaveLength(0);
    expect(view.find('[data-testid="gnc-design-id"]').exists()).toBe(false);
    expect(view.find('[data-testid="gnc-firmware-hashes"]').exists()).toBe(
      false,
    );
    expect(view.find('[data-testid="gnc-board-profiles"]').exists()).toBe(
      false,
    );
    expect(view.find('[data-testid="gnc-design-evidence-hash"]').exists()).toBe(
      false,
    );
    expect(view.find('[data-testid="gnc-vehicle-design-hash"]').exists()).toBe(
      false,
    );

    await view.get('[data-testid="compile-gnc-package"]').trigger("click");
    await flushPromises();

    const body = apiMocks.compileGnc.mock
      .calls[0]?.[0] as CompileFlightGncRequest;
    expect(body).toEqual({
      gnc_design_id: "signed-gnc-design-001",
    });
    expect(Object.keys(body)).toEqual(["gnc_design_id"]);
    expect(body).not.toHaveProperty("scheduler_rates");
    expect(body).not.toHaveProperty("qualified_envelope");
    expect(body).not.toHaveProperty("derived_runtime_models");

    const facts = view.get('[data-testid="gnc-package-facts"]');
    expect(facts.text()).toContain("server-navigation-ekf22");
    expect(facts.text()).toContain("server-terminal-pn");
    expect(facts.text()).toContain("guard terminal_enable = null");
    expect(facts.text()).toContain("Allocation");
    expect(facts.text()).toContain("backend · server-allocation-qpsolver");
    expect(facts.text()).toContain("Actuators");
    expect(facts.text()).toContain("fin_servo.tau_servo_s");
    expect(facts.text()).toContain("492");
    expect(facts.text()).toContain("f".repeat(64));
    expect(view.find('[data-testid="use-gnc-package"]').exists()).toBe(false);
  });

  it("fails closed when the inherited GNC record is unsigned", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "unsigned-gnc-design-001");
    gncApiMocks.getDraft.mockResolvedValue(signedGncSource(false));

    const view = await mountView();

    expect(view.get('[data-testid="gnc-source-blocker"]').text()).toContain(
      "Return to the GNC stage",
    );
    expect(
      (
        view.get('[data-testid="compile-gnc-package"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(apiMocks.compileGnc).not.toHaveBeenCalled();
  });

  it("keeps RTL direction local without transforming structural containers", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    useI18n().setLocale("ar");

    const view = await mountView();
    const workflow = view.get("section.gnc-workflow");

    expect(workflow.attributes("dir")).toBe("rtl");
    expect(workflow.attributes("style")).toBeUndefined();
    expect(view.get("form.gnc-compiler").attributes("style")).toBeUndefined();
    expect(flightGncCompilerSource.includes(':global([dir="rtl"])')).toBe(
      false,
    );
    expect(flightGncCompilerSource).not.toMatch(
      /\[dir=["']rtl["']\]\s+(?:html|main|section)\b/,
    );
    expect(flightGncCompilerSource).toContain(
      '.gnc-workflow[dir="rtl"] .wide-arrow',
    );
  });

  it("lets the operator sign the compiled package and then hand it off", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    apiMocks.listGnc.mockResolvedValue([gncRecord()]);
    apiMocks.signGnc.mockResolvedValueOnce(gncRecord("signed"));
    const view = await mountView();

    const lifecycle = view.get('[data-testid="selected-gnc-lifecycle"]');
    expect(lifecycle.text()).toContain("gnc_release_authority");
    expect(view.find('[data-testid="use-gnc-package"]').exists()).toBe(false);

    await view.get('[data-testid="sign-gnc-package"]').trigger("click");
    await flushPromises();
    await view.get('[data-testid="use-gnc-package"]').trigger("click");
    expect(view.get('[data-testid="gnc-unaffected-note"]').text()).toContain(
      "gnc-server-package-001",
    );
    expect(view.get('[data-testid="flight-authority-map"]').text()).toContain(
      "Bound",
    );
  });

  it("does not select archived Flight GNC packages from another signed GNC hash", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    apiMocks.listGnc.mockResolvedValue([gncRecord("signed", "e".repeat(64))]);

    const view = await mountView();

    expect(
      view.get('[data-testid="gnc-register-current-empty"]').text(),
    ).toContain(
      "No Flight GNC package has been compiled for the current signed GNC",
    );
    expect(
      view.get('[data-testid="gnc-register-current-empty"]').text(),
    ).toContain("older package");
    expect(view.find('[data-testid="selected-gnc-lifecycle"]').exists()).toBe(
      false,
    );
    expect(view.find('[data-testid="gnc-package-facts"]').exists()).toBe(false);
    expect(view.find('[data-testid="use-gnc-package"]').exists()).toBe(false);
  });

  it("contains the obsolete editor while preserving read-only history", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    apiMocks.listGnc.mockResolvedValue([gncRecord("signed")]);
    apiMocks.listExecution.mockResolvedValue([executionRecord()]);
    const view = await mountView();

    expect(
      view.get('[data-testid="execution-containment-panel"]').text(),
    ).toContain("FlightExecution v2 is contained");
    expect(view.get("h1").classes()).toContain("text-lg");
    expect(view.get("h1").classes()).toContain("sm:text-xl");
    expect(view.get("h1").classes()).not.toContain("sm:text-3xl");
    expect(
      view.get('[data-testid="execution-containment-panel"]').classes(),
    ).toContain("scroll-mt-24");
    expect(
      view.get('[data-testid="execution-authority-rail"]').text(),
    ).toContain("GNC available");
    expect(
      view.get('[data-testid="execution-authority-rail"]').text(),
    ).toContain("Execution v2 read-only");
    expect(
      view.get('[data-testid="execution-authority-rail"]').text(),
    ).toContain("FlightEventPlan pending");
    expect(
      view.find('[data-testid="compile-execution-package"]').exists(),
    ).toBe(false);
    expect(
      view.find('[data-testid="execution-lifecycle-visual"]').exists(),
    ).toBe(false);
    expect(
      view
        .findAll("button")
        .filter((button) =>
          button.text().includes("Sign as release authority"),
        ),
    ).toHaveLength(0);
    expect(view.get("#history-title").text()).toBe(
      "Historical FlightExecution v2 records",
    );
    const history = view.get('[data-testid="execution-history-list"]');
    expect(history.text()).toContain("execution-package-001");
    expect(history.text()).toContain("NON-RELEASABLE");
    expect(apiMocks.listExecution).toHaveBeenCalledOnce();
  });

  it("states the post-GNC contract as GNC plus discrete event handoff without mission re-authoring", async () => {
    localStorage.setItem("jihad.gnc.serverId.v1", "signed-gnc-design-001");
    apiMocks.listGnc.mockResolvedValue([gncRecord("signed")]);

    const view = await mountView();
    const contract = view.get('[data-testid="post-gnc-contract"]');

    expect(contract.text()).toContain("This screen does not design the mission again");
    expect(contract.text()).toContain("GNC package is active");
    expect(contract.text()).toContain("Events become FlightEventPlan/JBEB");
    expect(contract.text()).toContain("separate_stage");
    expect(contract.text()).toContain("pyro endpoint");
    expect(contract.get('[data-testid="post-gnc-separation-command"]').text()).toContain(
      "Stage separation is displayed as a board-event command",
    );
    expect(contract.text()).toContain("Board and HIL come later");
    expect(contract.findAll("input, select, textarea")).toHaveLength(0);
    expect(contract.findAll("button")).toHaveLength(0);
    expect(view.get('[data-testid="flight-authority-map"]').text()).toContain(
      "BoardEventBindingPackage",
    );
    expect(view.get('[data-testid="flight-authority-map"]').text()).toContain(
      "OperationalMission · GCS later",
    );
  });

  it("fails closed when containment status cannot be verified", async () => {
    apiMocks.getExecutionStatus.mockRejectedValue(
      new Error("authority status offline"),
    );
    apiMocks.listExecution.mockResolvedValue([executionRecord()]);

    const view = await mountView();

    expect(
      view.get('[data-testid="execution-containment-error"]').text(),
    ).toContain("could not be verified");
    expect(
      view.get('[data-testid="execution-containment-badge"]').text(),
    ).toContain("STATUS UNVERIFIED");
    expect(
      view.find('[data-testid="compile-execution-package"]').exists(),
    ).toBe(false);
    expect(view.get('[data-testid="execution-history-list"]').text()).toContain(
      "execution-package-001",
    );
  });

  it("localizes the safety-critical containment surface in Arabic", async () => {
    useI18n().setLocale("ar");
    apiMocks.listExecution.mockResolvedValue([executionRecord()]);

    const view = await mountView();

    expect(view.get("main").attributes("dir")).toBe("rtl");
    expect(view.get("h1").text()).toBe("سلطة تنفيذ الطيران");
    expect(view.get('[data-testid="post-gnc-contract"]').text()).toContain(
      "هذه الشاشة لا تعيد تصميم المهمة",
    );
    expect(
      view.get('[data-testid="execution-containment-panel"]').text(),
    ).toContain("تم احتواء FlightExecution v2");
    expect(view.get('[data-testid="execution-authority-rail"]').text()).toContain(
      "Execution v2 للقراءة فقط",
    );
    expect(view.get("#history-title").text()).toBe(
      "سجلات FlightExecution v2 التاريخية",
    );
    expect(view.get('[data-testid="execution-history-list"]').text()).toContain(
      "غير قابلة للإصدار",
    );
  });
});
