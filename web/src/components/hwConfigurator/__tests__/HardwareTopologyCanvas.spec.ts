// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import HardwareTopologyCanvas from "@/components/hwConfigurator/HardwareTopologyCanvas.vue";
import type {
  HardwareEvidenceRecord,
  HardwareTopologyProjection,
} from "@/types/hardwareConfiguration";

const topology: HardwareTopologyProjection = {
  configuration_id: "hwcfg-non-default",
  version: 4,
  catalog_snapshot_sha256: "catalog-hash",
  topology_fingerprint: "topology-hash",
  nodes: [
    {
      node_id: "board",
      kind: "board",
      label: "Flight Board",
      catalog_id: "board/test",
    },
    {
      node_id: "imu-1",
      kind: "component",
      label: "Lab IMU",
      catalog_id: "imu/test",
    },
  ],
  edges: [
    {
      edge_id: "data-imu-1",
      kind: "data",
      source_node_id: "board",
      target_node_id: "imu-1",
      endpoint_id: "endpoint/spi2",
      transport: "spi",
      bus_instance: "SPI2",
      address_or_node: "CS0",
      application_protocol_id: null,
      driver_id: "driver/imu",
      connector_id: "J4",
      pin_aliases: ["SPI2_SCK", "IMU_CS"],
    },
  ],
};

const longComponentLabel =
  "Primary redundant inertial measurement unit · forward avionics bay";

const denseTopology: HardwareTopologyProjection = {
  configuration_id: "hwcfg-dense",
  version: 17,
  catalog_snapshot_sha256: "catalog-dense-hash",
  topology_fingerprint: "f".repeat(64),
  nodes: [
    {
      node_id: "board",
      kind: "board",
      label: "mPilot H753 · Rev C",
      catalog_id: "board/mpilot-h753",
    },
    {
      node_id: "gps-1",
      kind: "component",
      label: "Dual-band GNSS receiver",
      catalog_id: "gps/f9p",
    },
    {
      node_id: "imu-primary",
      kind: "component",
      label: longComponentLabel,
      catalog_id: "imu/icm42688p",
    },
    {
      node_id: "imu-redundant",
      kind: "component",
      label: "Redundant IMU",
      catalog_id: "imu/bmi088",
    },
    {
      node_id: "baro-1",
      kind: "component",
      label: "Static pressure sensor",
      catalog_id: "baro/ms5611",
    },
    {
      node_id: "radio-1",
      kind: "component",
      label: "Flight telemetry radio",
      catalog_id: "radio/rfd900x",
    },
    {
      node_id: "storage-1",
      kind: "component",
      label: "Mission data recorder",
      catalog_id: "storage/sd",
    },
    {
      node_id: "fin-left",
      kind: "component",
      label: "Port fin actuator",
      catalog_id: "servo/epos4",
    },
    {
      node_id: "fin-right",
      kind: "component",
      label: "Starboard fin actuator",
      catalog_id: "servo/epos4",
    },
    {
      node_id: "tvc-1",
      kind: "component",
      label: "TVC gimbal controller",
      catalog_id: "tvc/controller",
    },
    {
      node_id: "pyro-stage",
      kind: "component",
      label: "Stage separation initiator",
      catalog_id: "pyro/squib",
    },
    {
      node_id: "pyro-recovery",
      kind: "component",
      label: "Recovery deployment initiator",
      catalog_id: "pyro/squib",
    },
    {
      node_id: "battery-main",
      kind: "component",
      label: "Primary flight battery",
      catalog_id: "battery/main",
    },
    {
      node_id: "power-monitor",
      kind: "component",
      label: "Power quality monitor",
      catalog_id: "power/ina226",
    },
    {
      node_id: "rail-3v3",
      kind: "rail",
      label: "3V3_SENSOR",
      catalog_id: null,
    },
    {
      node_id: "rail-5v",
      kind: "rail",
      label: "5V_AVIONICS",
      catalog_id: null,
    },
    { node_id: "rail-12v", kind: "rail", label: "12V_RADIO", catalog_id: null },
    {
      node_id: "rail-servo-a",
      kind: "rail",
      label: "SERVO_A",
      catalog_id: null,
    },
    {
      node_id: "rail-servo-b",
      kind: "rail",
      label: "SERVO_B",
      catalog_id: null,
    },
    { node_id: "rail-tvc", kind: "rail", label: "TVC_24V", catalog_id: null },
    { node_id: "rail-pyro-a", kind: "rail", label: "PYRO_A", catalog_id: null },
    { node_id: "rail-pyro-b", kind: "rail", label: "PYRO_B", catalog_id: null },
  ],
  edges: [
    {
      edge_id: "data-gps",
      kind: "data",
      source_node_id: "board",
      target_node_id: "gps-1",
      endpoint_id: "endpoint/fdcan1",
      transport: "can",
      bus_instance: "FDCAN1",
      address_or_node: "42",
      application_protocol_id: "protocol/dronecan-fix2",
      driver_id: "driver/ublox-f9p",
      connector_id: "J8",
      pin_aliases: ["FDCAN1_RX", "FDCAN1_TX"],
    },
    {
      edge_id: "data-imu-primary",
      kind: "data",
      source_node_id: "board",
      target_node_id: "imu-primary",
      endpoint_id: "endpoint/spi2",
      transport: "spi",
      bus_instance: "SPI2",
      address_or_node: "CS0",
      application_protocol_id: null,
      driver_id: "driver/icm42688p",
      connector_id: "J4",
      pin_aliases: ["SPI2_SCK", "SPI2_MISO", "IMU1_CS"],
    },
    {
      edge_id: "data-imu-redundant",
      kind: "data",
      source_node_id: "board",
      target_node_id: "imu-redundant",
      endpoint_id: "endpoint/spi3",
      transport: "spi",
      bus_instance: "SPI3",
      address_or_node: "CS1",
      application_protocol_id: null,
      driver_id: "driver/bmi088",
      connector_id: "J5",
      pin_aliases: ["SPI3_SCK", "IMU2_CS"],
    },
    {
      edge_id: "data-baro",
      kind: "data",
      source_node_id: "board",
      target_node_id: "baro-1",
      endpoint_id: "endpoint/i2c2",
      transport: "i2c",
      bus_instance: "I2C2",
      address_or_node: "0x77",
      application_protocol_id: null,
      driver_id: "driver/ms5611",
      connector_id: "J6",
      pin_aliases: ["I2C2_SCL", "I2C2_SDA"],
    },
    {
      edge_id: "data-radio",
      kind: "data",
      source_node_id: "board",
      target_node_id: "radio-1",
      endpoint_id: "endpoint/uart7",
      transport: "uart",
      bus_instance: "UART7",
      address_or_node: "57600",
      application_protocol_id: "protocol/mavlink2",
      driver_id: "driver/rfd900x",
      connector_id: "J9",
      pin_aliases: ["UART7_RX", "UART7_TX"],
    },
    {
      edge_id: "data-storage",
      kind: "data",
      source_node_id: "board",
      target_node_id: "storage-1",
      endpoint_id: "endpoint/sdmmc1",
      transport: "sdmmc",
      bus_instance: "SDMMC1",
      address_or_node: null,
      application_protocol_id: null,
      driver_id: "driver/sdmmc",
      connector_id: null,
      pin_aliases: [],
    },
    {
      edge_id: "data-power-monitor",
      kind: "data",
      source_node_id: "board",
      target_node_id: "power-monitor",
      endpoint_id: "endpoint/i2c1",
      transport: "i2c",
      bus_instance: "I2C1",
      address_or_node: "0x40",
      application_protocol_id: null,
      driver_id: "driver/ina226",
      connector_id: "J3",
      pin_aliases: ["I2C1_SCL", "I2C1_SDA"],
    },
    {
      edge_id: "control-fin-left",
      kind: "control",
      source_node_id: "board",
      target_node_id: "fin-left",
      endpoint_id: "endpoint/tim1-ch1",
      transport: "pwm",
      bus_instance: "TIM1",
      address_or_node: "CH1",
      application_protocol_id: null,
      driver_id: "driver/pwm-servo",
      connector_id: "J11",
      pin_aliases: ["PWM1"],
    },
    {
      edge_id: "control-fin-right",
      kind: "control",
      source_node_id: "board",
      target_node_id: "fin-right",
      endpoint_id: "endpoint/tim1-ch2",
      transport: "pwm",
      bus_instance: "TIM1",
      address_or_node: "CH2",
      application_protocol_id: null,
      driver_id: "driver/pwm-servo",
      connector_id: "J11",
      pin_aliases: ["PWM2"],
    },
    {
      edge_id: "control-tvc",
      kind: "control",
      source_node_id: "board",
      target_node_id: "tvc-1",
      endpoint_id: "endpoint/fdcan2",
      transport: "can",
      bus_instance: "FDCAN2",
      address_or_node: "7",
      application_protocol_id: "protocol/canopen",
      driver_id: "driver/epos4",
      connector_id: "J12",
      pin_aliases: ["FDCAN2_RX", "FDCAN2_TX"],
    },
    {
      edge_id: "pyro-stage",
      kind: "pyro",
      source_node_id: "board",
      target_node_id: "pyro-stage",
      endpoint_id: "endpoint/pyro1",
      transport: "gpio",
      bus_instance: "PYRO_BANK_A",
      address_or_node: "1",
      application_protocol_id: null,
      driver_id: "driver/pyro",
      connector_id: "J14",
      pin_aliases: ["PYRO_FIRE_1", "PYRO_CONT_1"],
    },
    {
      edge_id: "pyro-recovery",
      kind: "pyro",
      source_node_id: "board",
      target_node_id: "pyro-recovery",
      endpoint_id: "endpoint/pyro2",
      transport: "gpio",
      bus_instance: "PYRO_BANK_B",
      address_or_node: "2",
      application_protocol_id: null,
      driver_id: "driver/pyro",
      connector_id: "J15",
      pin_aliases: ["PYRO_FIRE_2", "PYRO_CONT_2"],
    },
    ...[
      "rail-3v3",
      "rail-5v",
      "rail-12v",
      "rail-servo-a",
      "rail-servo-b",
      "rail-tvc",
      "rail-pyro-a",
      "rail-pyro-b",
    ].map((railId, index) => ({
      edge_id: `power-source-${railId}`,
      kind: "power" as const,
      source_node_id: "battery-main",
      target_node_id: railId,
      endpoint_id: `endpoint/power-${index + 1}`,
      transport: "power",
      bus_instance: railId.toUpperCase(),
      address_or_node: null,
      application_protocol_id: null,
      driver_id: null,
      connector_id: index === 0 ? "J1" : null,
      pin_aliases: index === 0 ? ["VBAT", "GND"] : [],
    })),
    {
      edge_id: "power-board",
      kind: "power",
      source_node_id: "rail-5v",
      target_node_id: "board",
      endpoint_id: "endpoint/5v-in",
      transport: "power",
      bus_instance: "5V_AVIONICS",
      address_or_node: null,
      application_protocol_id: null,
      driver_id: null,
      connector_id: "J1",
      pin_aliases: ["5V_IN", "GND"],
    },
    {
      edge_id: "power-fin-left",
      kind: "power",
      source_node_id: "rail-servo-a",
      target_node_id: "fin-left",
      endpoint_id: "endpoint/servo-a-out",
      transport: "power",
      bus_instance: "SERVO_A",
      address_or_node: null,
      application_protocol_id: null,
      driver_id: null,
      connector_id: "P4",
      pin_aliases: ["SERVO_A_V+", "SERVO_A_GND"],
    },
  ],
};

describe("HardwareConfigurationV2 topology integration", () => {
  it("renders the exact server projection and emits selected component identity", async () => {
    const wrapper = mount(HardwareTopologyCanvas, { props: { topology } });
    expect(wrapper.get('[data-node-id="imu-1"]').text()).toContain("Lab IMU");
    expect(
      wrapper.get('[data-edge-id="data-imu-1"]').attributes("aria-label"),
    ).toContain("SPI2");

    await wrapper.get('[data-node-id="imu-1"]').trigger("click");
    expect(wrapper.emitted("selectNode")?.[0]?.[0]).toEqual(topology.nodes[1]);
  });

  it("supports keyboard selection and an honest unenergized state", async () => {
    const wrapper = mount(HardwareTopologyCanvas, { props: { topology } });
    await wrapper
      .get('[data-edge-id="data-imu-1"]')
      .trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("selectEdge")?.[0]?.[0]).toEqual(topology.edges[0]);

    await wrapper.setProps({ topology: null });
    const unenergized = wrapper.get('[data-testid="topology-unenergized"]');
    expect(unenergized.findAll(".onboarding-step")).toHaveLength(4);
    expect(unenergized.find(".unenergized-constellation").exists()).toBe(true);
    expect(unenergized.text()).toContain("Flight computer");
    expect(unenergized.text()).toContain("Vehicle → Mission → GNC");
  });

  it("projects current HAL evidence over the same topology edge", () => {
    const evidence: HardwareEvidenceRecord = {
      kind: "wiring",
      source: "hardware",
      configuration_version: topology.version,
      topology_fingerprint: topology.topology_fingerprint,
      probe_channel_ids: ["data-imu-1"],
      producer: {
        kind: "hal",
        implementation_id: "target-hal",
        device_identity: "board-serial-17",
        sample_count: 32,
      },
      passed: true,
      payload: {
        schema_version: 1,
        kind: "wiring",
        configuration_id: topology.configuration_id,
        configuration_version: topology.version,
        topology_fingerprint: topology.topology_fingerprint,
        probe_channel_ids: ["data-imu-1"],
        channels: [
          {
            channel_id: "data-imu-1",
            channel_kind: "data",
            continuity_ok: true,
            readback_ok: true,
            sample_count: 32,
          },
        ],
      },
      measured_at: "2026-07-21T10:00:00Z",
      evidence_id: "evidence-1",
      configuration_id: topology.configuration_id,
      payload_sha256: "a".repeat(64),
      recorded_at: "2026-07-21T10:00:01Z",
      recorded_by: "operator",
    };
    const wrapper = mount(HardwareTopologyCanvas, {
      props: { topology, evidence: [evidence], evidenceOverlay: true },
    });
    const edge = wrapper.get('[data-edge-id="data-imu-1"]');
    expect(edge.classes()).toContain("evidence-passed");
    expect(edge.find(".evidence-marker").exists()).toBe(true);
    expect(edge.find('[role="img"]').attributes("aria-label")).toContain(
      "passed",
    );
  });

  it("derives a deterministic dense workbench with unique stacked rail rows", () => {
    const wrapper = mount(HardwareTopologyCanvas, {
      props: { topology: denseTopology },
    });
    const reversed = mount(HardwareTopologyCanvas, {
      props: {
        topology: {
          ...denseTopology,
          nodes: [...denseTopology.nodes].reverse(),
          edges: [...denseTopology.edges].reverse(),
        },
      },
    });

    const placement = (root: typeof wrapper) =>
      Object.fromEntries(
        root
          .findAll("[data-node-id]")
          .map((node) => [
            node.attributes("data-node-id"),
            `${node.attributes("data-layout-zone")}:${node.attributes("data-layout-order")}:${node.attributes("data-position")}`,
          ]),
      );

    expect(placement(wrapper)).toEqual(placement(reversed));
    const positions = wrapper
      .findAll("[data-node-id]")
      .map((node) => node.attributes("data-position"));
    expect(new Set(positions).size).toBe(denseTopology.nodes.length);
    expect(
      wrapper
        .get('[data-node-id="imu-primary"]')
        .attributes("data-layout-zone"),
    ).toBe("data");
    expect(
      wrapper.get('[data-node-id="fin-left"]').attributes("data-layout-zone"),
    ).toBe("control");
    expect(
      wrapper.get('[data-node-id="pyro-stage"]').attributes("data-layout-zone"),
    ).toBe("pyro");
    expect(
      wrapper
        .get('[data-node-id="battery-main"]')
        .attributes("data-layout-zone"),
    ).toBe("power");

    const railRows = wrapper
      .findAll('[data-node-id^="rail-"]')
      .map((rail) => rail.attributes("data-rail-row"));
    expect(railRows).toHaveLength(8);
    expect(new Set(railRows).size).toBe(8);
    expect(railRows.sort()).toEqual(["0", "1", "2", "3", "4", "5", "6", "7"]);

    const routes = wrapper
      .findAll("[data-edge-id]")
      .map((edge) => edge.attributes("data-route"))
      .filter((route): route is string => route !== undefined);
    expect(routes.every((route) => route.startsWith("M "))).toBe(true);
    expect(routes.every((route) => !route.includes(" C "))).toBe(true);
  });

  it("keeps full long identities and board port rows visible and accessible", () => {
    const wrapper = mount(HardwareTopologyCanvas, {
      props: { topology: denseTopology },
    });
    const longNode = wrapper.get('[data-node-id="imu-primary"]');
    expect(longNode.get(".component-copy strong").text()).toBe(
      longComponentLabel,
    );
    expect(longNode.get(".component-copy").attributes("title")).toBe(
      longComponentLabel,
    );
    expect(longNode.get(".component-copy strong").text()).not.toBe(
      "Primary redundant inerti",
    );
    expect(wrapper.findAll("[data-port-edge-id]")).toHaveLength(
      denseTopology.edges.filter(
        (edge) =>
          edge.source_node_id === "board" || edge.target_node_id === "board",
      ).length,
    );
  });

  it("filters layers without leaving hidden edge focus targets", async () => {
    const wrapper = mount(HardwareTopologyCanvas, {
      props: { topology: denseTopology },
    });
    const powerFilter = wrapper.get('[data-layer-filter="power"]');
    await powerFilter.trigger("click");

    expect(powerFilter.attributes("aria-pressed")).toBe("true");
    expect(wrapper.find('[data-edge-id="data-imu-primary"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-node-id="imu-primary"]').exists()).toBe(false);
    expect(wrapper.find('[data-node-id="board"]').exists()).toBe(true);
    expect(wrapper.findAll("[data-edge-id]").length).toBeGreaterThan(0);
    expect(
      wrapper
        .findAll("[data-edge-id]")
        .every((edge) => edge.attributes("data-layer") === "power"),
    ).toBe(true);
  });

  it("focuses immediate topology and exposes only exact provided connection fields", async () => {
    const wrapper = mount(HardwareTopologyCanvas, {
      props: {
        topology: denseTopology,
        selectedEdgeId: "data-imu-primary",
      },
    });
    expect(wrapper.get('[data-node-id="board"]').classes()).not.toContain(
      "dimmed",
    );
    expect(wrapper.get('[data-node-id="imu-primary"]').classes()).not.toContain(
      "dimmed",
    );
    expect(wrapper.get('[data-node-id="radio-1"]').classes()).toContain(
      "dimmed",
    );
    expect(wrapper.get('[data-edge-id="data-radio"]').classes()).toContain(
      "dimmed",
    );

    const details = wrapper.get('[data-testid="topology-connection-details"]');
    expect(details.get('[data-detail-field="transport"]').text()).toContain(
      "spi",
    );
    expect(details.get('[data-detail-field="bus"]').text()).toContain("SPI2");
    expect(details.get('[data-detail-field="address"]').text()).toContain(
      "CS0",
    );
    expect(details.get('[data-detail-field="endpoint"]').text()).toContain(
      "endpoint/spi2",
    );
    expect(details.get('[data-detail-field="connector"]').text()).toContain(
      "J4",
    );
    expect(details.get('[data-detail-field="pins"]').text()).toContain(
      "SPI2_SCK, SPI2_MISO, IMU1_CS",
    );

    await wrapper.setProps({ selectedEdgeId: "data-storage" });
    expect(
      wrapper
        .get('[data-testid="topology-connection-details"]')
        .find('[data-detail-field="connector"]')
        .exists(),
    ).toBe(false);
    expect(
      wrapper
        .get('[data-testid="topology-connection-details"]')
        .find('[data-detail-field="pins"]')
        .exists(),
    ).toBe(false);
  });

  it("binds evidence to the exact edge, version, and topology fingerprint", async () => {
    const evidence: HardwareEvidenceRecord = {
      kind: "wiring",
      source: "hardware",
      configuration_version: denseTopology.version,
      topology_fingerprint: denseTopology.topology_fingerprint,
      probe_channel_ids: ["data-imu-primary"],
      producer: {
        kind: "hal",
        implementation_id: "target-hal",
        device_identity: "board-serial-dense",
        sample_count: 64,
      },
      passed: true,
      payload: {
        schema_version: 1,
        kind: "wiring",
        configuration_id: denseTopology.configuration_id,
        configuration_version: denseTopology.version,
        topology_fingerprint: denseTopology.topology_fingerprint,
        probe_channel_ids: ["data-imu-primary"],
        channels: [
          {
            channel_id: "data-imu-primary",
            channel_kind: "data",
            continuity_ok: true,
            readback_ok: true,
            sample_count: 64,
          },
        ],
      },
      measured_at: "2026-08-04T10:00:00Z",
      evidence_id: "dense-evidence-1",
      configuration_id: denseTopology.configuration_id,
      payload_sha256: "b".repeat(64),
      recorded_at: "2026-08-04T10:00:01Z",
      recorded_by: "operator",
    };
    const wrapper = mount(HardwareTopologyCanvas, {
      props: {
        topology: denseTopology,
        evidence: [evidence],
        evidenceOverlay: true,
      },
    });
    expect(
      wrapper.get('[data-edge-id="data-imu-primary"]').classes(),
    ).toContain("evidence-passed");
    expect(wrapper.get('[data-edge-id="data-radio"]').classes()).toContain(
      "evidence-unmeasured",
    );

    await wrapper.setProps({
      evidence: [
        {
          ...evidence,
          topology_fingerprint: "stale-fingerprint",
        },
      ],
    });
    expect(
      wrapper.get('[data-edge-id="data-imu-primary"]').classes(),
    ).toContain("evidence-stale");
  });
});
