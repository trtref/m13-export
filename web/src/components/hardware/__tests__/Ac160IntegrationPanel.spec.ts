// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import Ac160IntegrationPanel from "@/components/hardware/Ac160IntegrationPanel.vue";
import { MESSAGES } from "@/i18n/messages";
import { useI18n } from "@/i18n/useI18n";
import type {
  HardwareAssignment,
  HardwareComponentV2,
  HardwareDriverV2,
  HardwareEndpointV2,
  RuntimeStatus,
  StatValue,
} from "@/types/hardwareConfiguration";

const componentSource = readFileSync(
  resolve(process.cwd(), "src/components/hardware/Ac160IntegrationPanel.vue"),
  "utf-8",
);
const viewSource = readFileSync(
  resolve(process.cwd(), "src/views/stage6/HardwareConfiguratorView.vue"),
  "utf-8",
);

function ac160Component(
  stats: Record<string, StatValue> = {},
  runtimeStatus: RuntimeStatus = "available",
): HardwareComponentV2 {
  return {
    id: "component/fin-actuator-ac160",
    category: "fin-actuator",
    name: "AC160 fin actuator",
    manufacturer: "Test manufacturer",
    mass_g: 900,
    dimensions_mm: [140, 60, 48],
    stats: {
      baud: 115200,
      serial_format: "8-N-1",
      command_bus: "UART4",
      feedback_buses: "UART4_RX,USART3,UART7",
      feedback_ports_wired: 3,
      feedback_ports_total: 4,
      fourth_feedback_port: "unconnected",
      servo_ids: "1,2,3,4",
      center_count: 8191,
      counts_per_degree: 40,
      min_angle_deg: -25,
      max_angle_deg: 25,
      request_frame_bytes: 5,
      response_frame_bytes: 7,
      feedback_timeout_ms: 500,
      failsafe: "center-on-command-write-failure",
      protocol: "AC160-RS232-v1",
      driver_path: "embedded/drivers/actuator/ac160_uart",
      physical_validation_level: "catalog_only",
      donor_evidence_ref:
        "docs/validation/mpilot-h753/board_bench_2026-07-19.md",
      ...stats,
    },
    source_path: "embedded/drivers/actuator/ac160_uart/metadata.yaml",
    physical_validation_level: "catalog_only",
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "component runtime unavailable",
  };
}

function endpoint(
  runtimeStatus: RuntimeStatus = "available",
): HardwareEndpointV2 {
  return {
    id: "endpoint/mpilot-h753/servo_command",
    board_id: "board/mpilot-h753",
    slot: "servo_command",
    role: "fin-actuator",
    transport: "uart",
    bus_instance: "UART4",
    pin_aliases: ["TX=PH13", "RX=PH14", "FB=PD9/PF6"],
    driver_id: "driver/drivers_actuator_ac160_uart",
    compatible_driver_ids: ["driver/drivers_actuator_ac160_uart"],
    binding_domain: "installation",
    required_peer_endpoint_ids: ["endpoint/mpilot-h753/servo_feedback"],
    compatible_item_ids: ["component/fin-actuator-ac160"],
    compatible_protocol_ids: ["protocol/ac160-rs232-v1"],
    electrical_level_v: 3.3,
    bandwidth_hz: 115200,
    capacity: 4,
    data_ready_mode: "not_applicable",
    data_ready_pin_aliases: [],
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "endpoint runtime unavailable",
    source: "embedded/boards/mpilot-h753/pin_map.hpp",
    source_line: 84,
  };
}

function driver(runtimeStatus: RuntimeStatus = "available"): HardwareDriverV2 {
  return {
    id: "driver/drivers_actuator_ac160_uart",
    token: "drivers_actuator_ac160_uart",
    applicable_profiles: ["mcu"],
    endpoint_ids: ["endpoint/mpilot-h753/servo_command"],
    component_ids: ["component/fin-actuator-ac160"],
    protocol_ids: ["protocol/ac160-rs232-v1"],
    implementation_paths: ["embedded/drivers/actuator/ac160_uart"],
    electrical_level_v: 3.3,
    bandwidth_hz: 115200,
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "driver runtime unavailable",
  };
}

function assignment(): HardwareAssignment {
  return {
    component_instance_id: "fin-actuator-1",
    board_endpoint_id: "endpoint/mpilot-h753/servo_command",
    transport: "uart",
    bus_instance: "UART4",
    address_or_node: null,
    application_protocol_id: "protocol/ac160-rs232-v1",
    driver_id: "driver/drivers_actuator_ac160_uart",
    power_rail_id: "rail/28v",
    connector_id: null,
    pin_aliases: ["TX=PH13", "RX=PH14", "FB=PD9/PF6"],
    actuator_channels: [],
  };
}

function mountPanel(
  overrides: {
    component?: HardwareComponentV2;
    endpoint?: HardwareEndpointV2 | null;
    driver?: HardwareDriverV2 | null;
    assignment?: HardwareAssignment | null;
  } = {},
) {
  return mount(Ac160IntegrationPanel, {
    props: {
      component: overrides.component ?? ac160Component(),
      endpoint:
        overrides.endpoint === undefined ? endpoint() : overrides.endpoint,
      driver: overrides.driver === undefined ? driver() : overrides.driver,
      assignment:
        overrides.assignment === undefined
          ? assignment()
          : overrides.assignment,
      actuatorEvidence: null,
    },
  });
}

function leafKeys(value: unknown, prefix = ""): string[] {
  if (typeof value === "string") return [prefix];
  if (!value || typeof value !== "object") return [];
  return Object.entries(value as Record<string, unknown>).flatMap(
    ([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key),
  );
}

beforeEach(() => useI18n().setLocale("en"));
afterEach(() => useI18n().setLocale("en"));

describe("Ac160IntegrationPanel", () => {
  it("renders only for the exact AC160 catalog identity beside the actuator advisory", () => {
    const ac160 = mountPanel();
    expect(ac160.get('[data-testid="ac160-integration-panel"]')).toBeDefined();

    const other = mountPanel({
      component: {
        ...ac160Component(),
        id: "component/fin-actuator-pwm-dshot",
        name: "PWM fin actuator",
      },
    });
    expect(other.find('[data-testid="ac160-integration-panel"]').exists()).toBe(
      false,
    );

    const advisoryIndex = viewSource.indexOf("<ActuatorSizingAdvisory");
    const ac160Index = viewSource.indexOf("<Ac160IntegrationPanel");
    const assignmentIndex = viewSource.indexOf(
      't("hardwareWorkspace.inspector.assignment")',
      ac160Index,
    );
    expect(viewSource).toContain(
      'v-if="selectedCatalogComponent?.id === AC160_CATALOG_ID"',
    );
    expect(advisoryIndex).toBeGreaterThan(-1);
    expect(ac160Index).toBeGreaterThan(advisoryIndex);
    expect(assignmentIndex).toBeGreaterThan(ac160Index);
  });

  it("reports SOFTWARE READY only for an available catalog tuple with its matching assignment", () => {
    const wrapper = mountPanel();
    const state = wrapper.get('[data-testid="ac160-software-state"]');
    expect(state.text()).toBe("SOFTWARE READY");
    expect(
      wrapper
        .get('[data-testid="ac160-integration-panel"]')
        .attributes("data-software-state"),
    ).toBe("ready");
    expect(
      wrapper.get('[data-testid="ac160-layer-readiness"]').text(),
    ).toContain("Matched");
  });

  it("reports CONFIGURATION REQUIRED when the available tuple has no authored assignment", () => {
    const wrapper = mountPanel({ assignment: null });
    expect(wrapper.get('[data-testid="ac160-software-state"]').text()).toBe(
      "CONFIGURATION REQUIRED",
    );
    expect(
      wrapper.get('[data-testid="ac160-configuration-required"]').text(),
    ).toContain("Save the matching endpoint and driver assignment");
  });

  it.each([
    {
      layer: "component",
      overrides: { component: ac160Component({}, "unavailable") },
      reason: "component runtime unavailable",
    },
    {
      layer: "endpoint",
      overrides: { endpoint: endpoint("disabled") },
      reason: "endpoint runtime unavailable",
    },
    {
      layer: "driver",
      overrides: { driver: driver("unavailable") },
      reason: "driver runtime unavailable",
    },
  ])(
    "reports BLOCKED when the $layer runtime layer is unavailable",
    ({ overrides, reason }) => {
      const wrapper = mountPanel(overrides);
      expect(wrapper.get('[data-testid="ac160-software-state"]').text()).toBe(
        "BLOCKED",
      );
      expect(wrapper.get('[data-testid="ac160-blocked"]').text()).toContain(
        reason,
      );
    },
  );

  it("renders protocol, wiring, servo and frame facts from non-default catalog stats", () => {
    const wrapper = mountPanel({
      component: ac160Component({
        baud: 57600,
        serial_format: "7-E-2",
        command_bus: "TEST_CMD",
        feedback_buses: "TEST_RX_A,TEST_RX_B",
        feedback_ports_wired: 2,
        feedback_ports_total: 6,
        fourth_feedback_port: "fixture-open",
        servo_ids: "9,10,11,12",
        center_count: 7000,
        counts_per_degree: 33,
        min_angle_deg: -17,
        max_angle_deg: 19,
        request_frame_bytes: 9,
        response_frame_bytes: 12,
        feedback_timeout_ms: 730,
        protocol: "AC160-FIXTURE-v9",
        failsafe: "fixture-center",
      }),
    });
    const panel = wrapper.get('[data-testid="ac160-integration-panel"]').text();

    for (const value of [
      "57600",
      "7-E-2",
      "TEST_CMD",
      "TEST_RX_A",
      "TEST_RX_B",
      "2 / 6",
      "fixture-open",
      "9,10,11,12",
      "7000",
      "33",
      "-17° … 19°",
      "9 B → 12 B",
      "730 ms",
      "AC160-FIXTURE-v9",
      "fixture-center",
    ]) {
      expect(panel).toContain(value);
    }
    expect(panel).not.toContain("115200");
    expect(panel).not.toContain("500 ms");
    expect(panel).not.toContain("UART4_RX");
  });

  it("keeps missing physical actuator evidence at NOT CAPTURED despite donor and software facts", () => {
    const wrapper = mountPanel();
    const evidence = wrapper.get('[data-testid="ac160-physical-evidence"]');
    expect(evidence.attributes("data-evidence-state")).toBe("not-captured");
    expect(evidence.text()).toContain("PHYSICAL EVIDENCE NOT CAPTURED");
    expect(evidence.text()).toContain(
      "an ARM build and donor references are not HIL",
    );
    expect(evidence.text()).not.toContain("· PASS");
    expect(wrapper.text()).toContain(
      "docs/validation/mpilot-h753/board_bench_2026-07-19.md",
    );
  });

  it("isolates technical identifiers in Arabic and declares a 375px-safe layout", () => {
    useI18n().setLocale("ar");
    const wrapper = mountPanel();
    const identifiers = wrapper
      .get('[data-testid="ac160-integration-panel"]')
      .findAll(".ac160-identifier");

    expect(identifiers.length).toBeGreaterThan(10);
    for (const identifier of identifiers) {
      expect(identifier.attributes("dir")).toBe("ltr");
    }
    expect(wrapper.text()).toContain("تَكامُل AC160");
    expect(componentSource).toMatch(
      /\.ac160-identifier \{[\s\S]*?unicode-bidi: isolate;/,
    );
    expect(componentSource).toMatch(
      /@media \(max-width: 420px\)[\s\S]*?\.ac160-layer-strip,[\s\S]*?grid-template-columns: 1fr;/,
    );
    expect(componentSource).toContain("container-type: inline-size");
  });

  it("presents the composite materializer bus token without losing its raw source value", () => {
    const compositeAssignment = {
      ...assignment(),
      bus_instance: "USART3_UART7",
    };
    const wrapper = mountPanel({
      component: ac160Component({
        feedback_buses: "UART4_RX,USART3_UART7",
      }),
      assignment: compositeAssignment,
    });
    const rawTokens = wrapper.findAll(
      '.ac160-identifier[title="USART3_UART7"]',
    );

    expect(rawTokens.length).toBe(2);
    for (const token of rawTokens) {
      expect(token.text()).toBe("USART3 + UART7");
      expect(token.attributes("title")).toBe("USART3_UART7");
    }
  });

  it("keeps the English and Arabic AC160 message trees in exact parity", () => {
    const english = (MESSAGES.en.hardwareWorkspace as Record<string, unknown>)
      .ac160;
    const arabic = (MESSAGES.ar.hardwareWorkspace as Record<string, unknown>)
      .ac160;
    expect(leafKeys(arabic).sort()).toEqual(leafKeys(english).sort());
  });
});
