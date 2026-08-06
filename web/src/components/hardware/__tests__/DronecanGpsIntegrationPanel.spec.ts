// @vitest-environment jsdom
// @req SR-DRV-DRONECAN-GPS-001
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import DronecanGpsIntegrationPanel from "@/components/hardware/DronecanGpsIntegrationPanel.vue";
import { MESSAGES } from "@/i18n/messages";
import { useI18n } from "@/i18n/useI18n";
import type {
  HardwareAssignment,
  HardwareComponentV2,
  HardwareDriverV2,
  HardwareEndpointV2,
  HardwareProtocolV2,
  RuntimeStatus,
  StatValue,
} from "@/types/hardwareConfiguration";

const componentSource = readFileSync(
  resolve(
    process.cwd(),
    "src/components/hardware/DronecanGpsIntegrationPanel.vue",
  ),
  "utf-8",
);
const viewSource = readFileSync(
  resolve(process.cwd(), "src/views/stage6/HardwareConfiguratorView.vue"),
  "utf-8",
);

function gpsComponent(
  stats: Record<string, StatValue> = {},
  runtimeStatus: RuntimeStatus = "available",
): HardwareComponentV2 {
  return {
    id: "component/gps-dronecan-fix2",
    category: "gps",
    name: "DroneCAN GPS Fix2",
    manufacturer: "mPilot donor",
    mass_g: 32,
    dimensions_mm: [40, 40, 12],
    stats: {
      protocol_name: "DroneCAN v0 Fix2",
      data_type_name: "uavcan.equipment.gnss.Fix2",
      subject_dtid: 1063,
      expected_source_node_id: 125,
      nominal_rate_hz: 9,
      rx_fifo_depth: 64,
      max_frames_per_read: 32,
      crc: "CRC-16/CCITT-FALSE (signature-seeded)",
      data_type_signature: "0xCA41E7000F37435F",
      max_payload_bytes: 128,
      stale_timeout_ms: 500,
      bitrate_bps: 1000000,
      can_frame_format: "classic_can_2_0a",
      navigation_policy: "diagnostic_hot_standby_only",
      donor_validation_level: "donor_bench_only",
      donor_evidence_ref:
        "goz/mPilot/firmware/test/dronecan_fix2_node125_capture.txt",
      ...stats,
    },
    source_path: "embedded/drivers/gps/dronecan_fix2/metadata.yaml",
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
    id: "endpoint/mpilot-h753/gps_redundant",
    board_id: "board/mpilot-h753",
    slot: "gps_redundant",
    role: "gps",
    transport: "can",
    bus_instance: "FDCAN1",
    pin_aliases: ["RX=PD0", "TX=PD1", "AF=AF9"],
    driver_id: "driver/drivers_gps_dronecan_fix2",
    compatible_driver_ids: ["driver/drivers_gps_dronecan_fix2"],
    binding_domain: "installation",
    required_peer_endpoint_ids: [],
    compatible_item_ids: ["component/gps-dronecan-fix2"],
    compatible_protocol_ids: ["protocol/dronecan-fix2-v0"],
    electrical_level_v: 3.3,
    bandwidth_hz: 1000000,
    capacity: 1,
    data_ready_mode: "polled",
    data_ready_pin_aliases: [],
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "endpoint runtime unavailable",
    source: "embedded/boards/mpilot-h753/pin_map.hpp",
    source_line: 79,
  };
}

function driver(runtimeStatus: RuntimeStatus = "available"): HardwareDriverV2 {
  return {
    id: "driver/drivers_gps_dronecan_fix2",
    token: "drivers_gps_dronecan_fix2",
    applicable_profiles: ["mcu"],
    endpoint_ids: ["endpoint/mpilot-h753/gps_redundant"],
    component_ids: ["component/gps-dronecan-fix2"],
    protocol_ids: ["protocol/dronecan-fix2-v0"],
    implementation_paths: ["embedded/drivers/gps/dronecan_fix2"],
    electrical_level_v: 3.3,
    bandwidth_hz: 1000000,
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "driver runtime unavailable",
  };
}

function protocol(
  runtimeStatus: RuntimeStatus = "available",
): HardwareProtocolV2 {
  return {
    id: "protocol/dronecan-fix2-v0",
    display_name: "DroneCAN v0 GNSS Fix2",
    kind: "telemetry",
    transports: ["can"],
    dal_target: "B",
    applicable_profiles: ["mcu"],
    driver_ids: ["driver/drivers_gps_dronecan_fix2"],
    implementation_path: "embedded/drivers/gps/dronecan_fix2",
    source_path: "data/hw_catalog/protocols.yaml",
    runtime_status: runtimeStatus,
    unavailable_reason:
      runtimeStatus === "available" ? null : "protocol runtime unavailable",
  };
}

function assignment(): HardwareAssignment {
  return {
    component_instance_id: "gps-redundant-1",
    board_endpoint_id: "endpoint/mpilot-h753/gps_redundant",
    transport: "can",
    bus_instance: "FDCAN1",
    address_or_node: "125",
    application_protocol_id: "protocol/dronecan-fix2-v0",
    driver_id: "driver/drivers_gps_dronecan_fix2",
    power_rail_id: "rail/5v",
    connector_id: null,
    pin_aliases: ["RX=PD0", "TX=PD1", "AF=AF9"],
    actuator_channels: [],
  };
}

function mountPanel(
  overrides: {
    component?: HardwareComponentV2;
    endpoint?: HardwareEndpointV2 | null;
    driver?: HardwareDriverV2 | null;
    protocol?: HardwareProtocolV2 | null;
    assignment?: HardwareAssignment | null;
  } = {},
) {
  return mount(DronecanGpsIntegrationPanel, {
    props: {
      component: overrides.component ?? gpsComponent(),
      endpoint:
        overrides.endpoint === undefined ? endpoint() : overrides.endpoint,
      driver: overrides.driver === undefined ? driver() : overrides.driver,
      protocol:
        overrides.protocol === undefined ? protocol() : overrides.protocol,
      assignment:
        overrides.assignment === undefined
          ? assignment()
          : overrides.assignment,
      sensorEvidence: null,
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

describe("DronecanGpsIntegrationPanel", () => {
  it("renders only for the exact DroneCAN Fix2 component identity", () => {
    expect(
      mountPanel()
        .find('[data-testid="dronecan-gps-integration-panel"]')
        .exists(),
    ).toBe(true);

    const otherGps = mountPanel({
      component: {
        ...gpsComponent(),
        id: "component/gps-uart-ubx",
        name: "UART GPS",
      },
    });
    expect(
      otherGps.find('[data-testid="dronecan-gps-integration-panel"]').exists(),
    ).toBe(false);
  });

  it("reports SOFTWARE READY only for an available four-layer tuple and its exact saved assignment", () => {
    const wrapper = mountPanel();
    expect(
      wrapper.get('[data-testid="dronecan-gps-software-state"]').text(),
    ).toBe("SOFTWARE READY");
    expect(
      wrapper
        .get('[data-testid="dronecan-gps-integration-panel"]')
        .attributes("data-software-state"),
    ).toBe("ready");
    expect(
      wrapper.get('[data-testid="dronecan-gps-layer-readiness"]').text(),
    ).toContain("Matched");
  });

  it.each([
    {
      field: "endpoint",
      changed: {
        ...assignment(),
        board_endpoint_id: "endpoint/mpilot-h753/gps_primary",
      },
    },
    {
      field: "driver",
      changed: {
        ...assignment(),
        driver_id: "driver/drivers_gps_ubx_uart",
      },
    },
    {
      field: "protocol",
      changed: {
        ...assignment(),
        application_protocol_id: "protocol/ubx-nav-pvt",
      },
    },
    {
      field: "transport",
      changed: {
        ...assignment(),
        transport: "fdcan" as const,
      },
    },
    {
      field: "bus",
      changed: {
        ...assignment(),
        bus_instance: "FDCAN2",
      },
    },
    {
      field: "source node",
      changed: {
        ...assignment(),
        address_or_node: "126",
      },
    },
    {
      field: "pin aliases",
      changed: {
        ...assignment(),
        pin_aliases: ["RX=PD0", "TX=PD1"],
      },
    },
  ])(
    "reports CONFIGURATION REQUIRED when the saved $field does not match",
    ({ changed }) => {
      const wrapper = mountPanel({ assignment: changed });
      expect(
        wrapper.get('[data-testid="dronecan-gps-software-state"]').text(),
      ).toBe("CONFIGURATION REQUIRED");
      expect(
        wrapper
          .get('[data-testid="dronecan-gps-configuration-required"]')
          .text(),
      ).toContain("exact CAN transport, FDCAN1 bus, source node, pins");
    },
  );

  it("accepts the CAN transport token case-insensitively", () => {
    const wrapper = mountPanel({
      assignment: {
        ...assignment(),
        transport: "CAN" as unknown as HardwareAssignment["transport"],
      },
    });
    expect(
      wrapper.get('[data-testid="dronecan-gps-software-state"]').text(),
    ).toBe("SOFTWARE READY");
  });

  it("reports CONFIGURATION REQUIRED when the available tuple has no saved assignment", () => {
    const wrapper = mountPanel({ assignment: null });
    expect(
      wrapper.get('[data-testid="dronecan-gps-software-state"]').text(),
    ).toBe("CONFIGURATION REQUIRED");
  });

  it.each([
    {
      layer: "component",
      overrides: { component: gpsComponent({}, "unavailable") },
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
    {
      layer: "protocol",
      overrides: { protocol: protocol("unavailable") },
      reason: "protocol runtime unavailable",
    },
  ])(
    "reports BLOCKED when the $layer is unavailable",
    ({ overrides, reason }) => {
      const wrapper = mountPanel(overrides);
      expect(
        wrapper.get('[data-testid="dronecan-gps-software-state"]').text(),
      ).toBe("BLOCKED");
      expect(
        wrapper.get('[data-testid="dronecan-gps-blocked"]').text(),
      ).toContain(reason);
    },
  );

  it("renders the endpoint, Fix2 and bounded-transfer facts from catalog props", () => {
    const wrapper = mountPanel();
    const text = wrapper
      .get('[data-testid="dronecan-gps-integration-panel"]')
      .text();

    for (const value of [
      "FDCAN1",
      "RX=PD0",
      "TX=PD1",
      "AF=AF9",
      "1000000",
      "classic_can_2_0a",
      "DroneCAN v0 Fix2",
      "uavcan.equipment.gnss.Fix2",
      "1063",
      "125",
      "9",
      "64",
      "32",
      "CRC-16/CCITT-FALSE (signature-seeded)",
      "0xCA41E7000F37435F",
      "128",
      "500",
    ]) {
      expect(text).toContain(value);
    }
  });

  it("uses an em dash instead of inventing a missing catalog fact", () => {
    const wrapper = mountPanel({
      component: gpsComponent({
        subject_dtid: "",
        data_type_signature: "",
        max_payload_bytes: "",
      }),
    });
    expect(wrapper.text()).not.toContain("0xCA41E7000F37435F");
    expect(wrapper.text()).toContain("—");
  });

  it("keeps navigation promotion locked and physical HIL explicitly not captured", () => {
    const wrapper = mountPanel();
    expect(
      wrapper.get('[data-testid="dronecan-gps-nav-policy"]').text(),
    ).toContain("UART5 remains primary");
    expect(
      wrapper
        .get('[data-testid="dronecan-gps-physical-evidence"]')
        .attributes("data-evidence-state"),
    ).toBe("not-captured");
    expect(
      wrapper.get('[data-testid="dronecan-gps-physical-evidence"]').text(),
    ).toContain("M13 PHYSICAL HIL EVIDENCE NOT CAPTURED");
    expect(wrapper.text()).toContain(
      "goz/mPilot/firmware/test/dronecan_fix2_node125_capture.txt",
    );
    expect(wrapper.text()).toContain("m13 validation");
    expect(wrapper.text()).toContain("catalog_only");
    expect(wrapper.text()).toContain("Donor validation");
    expect(wrapper.text()).toContain("donor_bench_only");
    expect(wrapper.text()).not.toContain("FLIGHT READY");
  });

  it("is read-only and exposes no raw CAN or promotion action control", () => {
    const wrapper = mountPanel();
    expect(wrapper.findAll("button")).toHaveLength(0);
    expect(wrapper.findAll("input")).toHaveLength(0);
    expect(wrapper.findAll("select")).toHaveLength(0);
    expect(wrapper.text()).toContain("No raw CAN command controls");
    expect(componentSource).not.toMatch(/@(click|submit|change)=/);
  });

  it("is identity-wired into the inspector before assignment authoring", () => {
    const panelIndex = viewSource.indexOf("<DronecanGpsIntegrationPanel");
    const assignmentIndex = viewSource.indexOf(
      't("hardwareWorkspace.inspector.assignment")',
      panelIndex,
    );
    expect(viewSource).toContain(
      'const DRONECAN_GPS_CATALOG_ID = "component/gps-dronecan-fix2"',
    );
    expect(viewSource).toContain(
      'const DRONECAN_GPS_PROTOCOL_ID = "protocol/dronecan-fix2-v0"',
    );
    expect(viewSource).not.toContain("mpilot-h753");
    expect(viewSource).toContain(
      'v-if="selectedCatalogComponent?.id === DRONECAN_GPS_CATALOG_ID"',
    );
    expect(panelIndex).toBeGreaterThan(-1);
    expect(assignmentIndex).toBeGreaterThan(panelIndex);
  });

  it("keeps Arabic message parity, RTL-safe identifiers, and a 320px-safe layout", () => {
    useI18n().setLocale("ar");
    const wrapper = mountPanel();
    const identifiers = wrapper
      .get('[data-testid="dronecan-gps-integration-panel"]')
      .findAll(".dronecan-gps__identifier");

    expect(wrapper.text()).toContain("تَكامُل GPS عَبر DroneCAN");
    expect(identifiers.length).toBeGreaterThan(10);
    for (const identifier of identifiers) {
      expect(identifier.attributes("dir")).toBe("ltr");
    }
    expect(componentSource).toMatch(
      /\.dronecan-gps__identifier \{[\s\S]*?unicode-bidi: isolate;/,
    );
    expect(componentSource).toMatch(
      /@media \(max-width: 420px\)[\s\S]*?\.dronecan-gps__layer-strip,[\s\S]*?grid-template-columns: 1fr;/,
    );
    expect(componentSource).toContain("container-type: inline-size");

    const english = (MESSAGES.en.hardwareWorkspace as Record<string, unknown>)
      .dronecanGps;
    const arabic = (MESSAGES.ar.hardwareWorkspace as Record<string, unknown>)
      .dronecanGps;
    expect(leafKeys(arabic).sort()).toEqual(leafKeys(english).sort());
  });
});
