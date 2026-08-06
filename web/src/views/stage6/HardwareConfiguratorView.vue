<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { storeToRefs } from "pinia";
import { useRoute, useRouter } from "vue-router";
import {
  AlertTriangle,
  Box,
  Boxes,
  Check,
  ChevronDown,
  CircleAlert,
  Clipboard,
  Download,
  FileCode2,
  FlaskConical,
  GitBranch,
  Layers3,
  Loader2,
  LockKeyhole,
  Network,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Trash2,
  Unplug,
  Wrench,
} from "lucide-vue-next";

import ApprovalGate from "@/components/ApprovalGate.vue";
import ActuatorSizingAdvisory from "@/components/hwConfigurator/ActuatorSizingAdvisory.vue";
import Ac160IntegrationPanel from "@/components/hardware/Ac160IntegrationPanel.vue";
import DronecanGpsIntegrationPanel from "@/components/hardware/DronecanGpsIntegrationPanel.vue";
import HardwareTopologyCanvas from "@/components/hwConfigurator/HardwareTopologyCanvas.vue";
import { useI18n } from "@/i18n/useI18n";
import type { ServerSignResult } from "@/lib/signResult";
import { validateHardwareSignOff } from "@/lib/workflowGateValidator";
import { useHardwareStore } from "@/stores/useHardwareStore";
import type {
  BoardProfile,
  HardwareAssignment,
  HardwareComponentV2,
  HardwareComponentInstance,
  HardwareConfigurationPurpose,
  HardwareEvidenceKind,
  HardwareEvidenceRecord,
  HardwareDriverV2,
  HardwareEndpointV2,
  HardwareFinding,
  HardwareKnownLoad,
  HardwarePowerRail,
  HardwareProbeEntry,
  HardwarePreflightDeviceSample,
  HardwareTopologyEdge,
  HardwareTopologyNode,
  PhysicalValidationLevel,
  RuntimeStatus,
} from "@/types/hardwareConfiguration";

type WorkspaceMode =
  | "configure"
  | "preflight"
  | "assemble"
  | "bench"
  | "review";

const MODES: readonly WorkspaceMode[] = [
  "configure",
  "preflight",
  "assemble",
  "bench",
  "review",
];
const PREFLIGHT_SAFETY_CHECKS = [
  "board_only_connected",
  "actuator_power_isolated",
  "pyro_power_isolated",
  "current_limited_supply_enabled",
  "swd_wiring_verified",
] as const;
type PreflightSafetyCheck = (typeof PREFLIGHT_SAFETY_CHECKS)[number];
const EVIDENCE_KINDS: readonly HardwareEvidenceKind[] = [
  "inventory",
  "wiring",
  "calibration",
  "actuator",
  "power",
  "comms",
  "hardware_preflight",
];
const BASE_EVIDENCE_KINDS = EVIDENCE_KINDS.filter(
  (kind) => kind !== "hardware_preflight",
);
const HARDWARE_PREFLIGHT_EVIDENCE_KINDS: readonly HardwareEvidenceKind[] = [
  "hardware_preflight",
];
const CONFIGURATION_PURPOSES: readonly HardwareConfigurationPurpose[] = [
  "flight",
  "hardware_preflight",
];
const AC160_CATALOG_ID = "component/fin-actuator-ac160";
const DRONECAN_GPS_CATALOG_ID = "component/gps-dronecan-fix2";
const DRONECAN_GPS_PROTOCOL_ID = "protocol/dronecan-fix2-v0";
const EXTERNAL_DEVICE_CATEGORIES = new Set<HardwareComponentV2["category"]>([
  "gps",
  "pitot",
  "seeker",
  "battery",
  "bms",
  "power-monitor",
  "radio",
  "fin-actuator",
  "tvc",
  "rcs",
  "pyro",
  "propulsion-interface",
  "motor",
]);

const store = useHardwareStore();
const {
  catalog,
  catalogLoading,
  configurations,
  configurationsLoading,
  activeConfiguration,
  activeEtag,
  topology,
  evidence,
  liveBoardSnapshot,
  liveBoardLoading,
  liveBoardError,
  pendingBoardId,
  pendingConfigurationPurpose,
  selectedBoard,
  selectedBoardVariantId,
  selectedBoardVariant,
  upstreamIdentity,
  creationBlockers,
  operation,
  workspaceError,
  occConflict,
  currentValidation,
  currentBuild,
  currentProbePlan,
  liveUpstreamMatchesActive,
  liveCatalogMatchesActive,
  isSigned,
} = storeToRefs(store);
const route = useRoute();
const router = useRouter();
const { t, dir } = useI18n();

const mode = computed<WorkspaceMode>(() => {
  const raw = Array.isArray(route.query.mode)
    ? route.query.mode[0]
    : route.query.mode;
  if (raw === "firmware") return "preflight";
  return MODES.includes(raw as WorkspaceMode)
    ? (raw as WorkspaceMode)
    : "configure";
});

const selectedCategory = ref("fc");
const selectedNodeId = ref<string | null>(null);
const selectedEdgeId = ref<string | null>(null);
const selectedInstanceId = ref<string | null>(null);
const catalogSearch = ref("");
const copiedValue = ref<string | null>(null);
const waiverReasons = ref<Record<string, string>>({});
let liveBoardPollingTimer: number | null = null;

const assignmentDraft = ref<HardwareAssignment | null>(null);
const redundancyGroup = ref("");
const powerRailDraft = ref({
  rail_id: "",
  nominal_voltage_v: "",
  current_limit_a: "",
  source_instance_id: "",
});
const knownLoadDraft = ref({
  component_instance_id: "",
  rail_id: "",
  current_max_a: "",
});
const preflightSafety = ref<Record<PreflightSafetyCheck, boolean>>({
  board_only_connected: false,
  actuator_power_isolated: false,
  pyro_power_isolated: false,
  current_limited_supply_enabled: false,
  swd_wiring_verified: false,
});

const selectedEdge = computed(
  () =>
    topology.value?.edges.find(
      (edge) => edge.edge_id === selectedEdgeId.value,
    ) ?? null,
);

const selectedInstance = computed<HardwareComponentInstance | null>(
  () =>
    activeConfiguration.value?.configuration.components.find(
      (instance) => instance.instance_id === selectedInstanceId.value,
    ) ?? null,
);
const selectedCatalogComponent = computed<HardwareComponentV2 | null>(() => {
  const catalogId = selectedInstance.value?.catalog_id;
  if (!catalogId) return null;
  return (
    catalog.value?.components.find((component) => component.id === catalogId) ??
    null
  );
});
const selectedInstanceAssignments = computed(
  () =>
    activeConfiguration.value?.configuration.assignments.filter(
      (item) => item.component_instance_id === selectedInstanceId.value,
    ) ?? [],
);
const existingAssignment = computed(() => {
  const edgeEndpointId = selectedEdge.value?.endpoint_id;
  return (
    selectedInstanceAssignments.value.find(
      (item) => item.board_endpoint_id === edgeEndpointId,
    ) ??
    selectedInstanceAssignments.value[0] ??
    null
  );
});
const boardEndpoints = computed(() => {
  const boardId = activeConfiguration.value?.configuration.board.component_id;
  if (!catalog.value || !boardId) return [];
  return catalog.value.endpoints.filter(
    (endpoint) => endpoint.board_id === boardId,
  );
});
const catalogDriversById = computed(
  () =>
    new Map(
      (catalog.value?.drivers ?? []).map((driver) => [driver.id, driver]),
    ),
);
const BANDWIDTH_REQUIRED_ROLES = new Set([
  "imu",
  "gps",
  "baro",
  "mag",
  "pitot",
  "seeker",
  "bms",
  "power-monitor",
  "radio",
  "fin-actuator",
  "tvc",
  "rcs",
  "motor",
]);
const DATA_READY_REQUIRED_ROLES = new Set(["imu", "baro", "mag", "pitot"]);
function electricalContractsMatch(
  endpoint: HardwareEndpointV2,
  driver: HardwareDriverV2,
): boolean {
  if (
    endpoint.electrical_level_v !== null &&
    driver.electrical_level_v !== null
  ) {
    return (
      Math.abs(endpoint.electrical_level_v - driver.electrical_level_v) <= 1e-6
    );
  }
  return Boolean(
    endpoint.electrical_standard &&
    endpoint.electrical_standard === driver.electrical_standard,
  );
}

function variantBoundDriverIdForEndpoint(
  endpoint: HardwareEndpointV2,
): string | null {
  if (
    endpoint.board_id !== "board/pixhawk-6x" ||
    selectedBoardVariant.value === null
  )
    return null;
  const sensorPositionBySlot: Readonly<Record<string, string>> = {
    imu_primary: "SPI1",
    imu_redundant_0: "SPI2",
    imu_redundant_1: "SPI3",
  };
  const sensorPosition = sensorPositionBySlot[endpoint.slot];
  if (sensorPosition) {
    const sensor = selectedBoardVariant.value.sensors.find(
      (item) => item.position === sensorPosition,
    );
    return sensor ? `driver/${sensor.driver_token}` : null;
  }
  if (endpoint.slot === "baro" || endpoint.slot === "mag") {
    const device = selectedBoardVariant.value.internal_devices.find(
      (item) => item.role === endpoint.slot,
    );
    return device ? `driver/${device.driver_token}` : null;
  }
  return null;
}

function physicallyBoundDriverIdForEndpoint(
  endpoint: HardwareEndpointV2,
): string | null {
  if (endpointIsBoardIdentityBound(endpoint)) return endpoint.driver_id;
  return variantBoundDriverIdForEndpoint(endpoint);
}

function endpointIsBoardIdentityBound(endpoint: HardwareEndpointV2): boolean {
  return (
    endpoint.binding_domain === "onboard" ||
    endpoint.binding_domain === "variant"
  );
}

function runtimeProtocolsForEndpoint(
  endpoint: HardwareEndpointV2,
  driver: HardwareDriverV2,
) {
  const profile = activeConfiguration.value?.configuration.board.board_profile;
  const endpointTransport = endpoint.transport.trim().toLowerCase();
  return (catalog.value?.protocols ?? []).filter(
    (protocol) =>
      protocol.runtime_status === "available" &&
      protocol.implementation_path !== null &&
      protocol.transports.some(
        (transport) => transport.trim().toLowerCase() === endpointTransport,
      ) &&
      protocol.driver_ids.includes(driver.id) &&
      driver.protocol_ids.includes(protocol.id) &&
      endpoint.compatible_protocol_ids.includes(protocol.id) &&
      (!profile || protocol.applicable_profiles.includes(profile)),
  );
}

function driverHasRuntimeProtocolPath(
  endpoint: HardwareEndpointV2,
  driver: HardwareDriverV2,
): boolean {
  const protocolIsDeclared =
    endpoint.compatible_protocol_ids.length > 0 ||
    driver.protocol_ids.length > 0;
  return (
    !protocolIsDeclared ||
    runtimeProtocolsForEndpoint(endpoint, driver).length > 0
  );
}

function endpointHasRuntimePath(
  endpointId: string,
  componentId: string,
): boolean {
  const endpoint = boardEndpoints.value.find((item) => item.id === endpointId);
  const bandwidthRequired = endpoint
    ? BANDWIDTH_REQUIRED_ROLES.has(endpoint.role)
    : true;
  const dataReadyRequired = endpoint
    ? DATA_READY_REQUIRED_ROLES.has(endpoint.role)
    : true;
  if (
    !endpoint ||
    endpoint.runtime_status !== "available" ||
    !endpoint.compatible_item_ids.includes(componentId) ||
    (endpoint.electrical_level_v === null && !endpoint.electrical_standard) ||
    endpoint.capacity === null ||
    (bandwidthRequired && endpoint.bandwidth_hz === null) ||
    (dataReadyRequired && endpoint.data_ready_mode === "unknown") ||
    (endpoint.data_ready_mode === "dedicated" &&
      endpoint.data_ready_pin_aliases.length === 0)
  )
    return false;
  const physicallyBoundDriverId = physicallyBoundDriverIdForEndpoint(endpoint);
  const compatibleDriverIds = physicallyBoundDriverId
    ? [physicallyBoundDriverId]
    : endpoint.compatible_driver_ids.length > 0
      ? endpoint.compatible_driver_ids
      : [endpoint.driver_id];
  const profile = activeConfiguration.value?.configuration.board.board_profile;
  return compatibleDriverIds.some((driverId) => {
    const driver = catalogDriversById.value.get(driverId);
    return Boolean(
      driver &&
      driver.runtime_status === "available" &&
      driver.endpoint_ids.includes(endpoint.id) &&
      driver.component_ids.includes(componentId) &&
      electricalContractsMatch(endpoint, driver) &&
      driverHasRuntimeProtocolPath(endpoint, driver) &&
      (!bandwidthRequired ||
        (driver.bandwidth_hz !== null &&
          endpoint.bandwidth_hz !== null &&
          endpoint.bandwidth_hz <= driver.bandwidth_hz)) &&
      (!profile || driver.applicable_profiles.includes(profile)),
    );
  });
}
function runtimeDriversForEndpoint(endpointId: string, componentId: string) {
  const endpoint = boardEndpoints.value.find((item) => item.id === endpointId);
  if (!endpoint) return [];
  const physicallyBoundDriverId = physicallyBoundDriverIdForEndpoint(endpoint);
  const driverIds = physicallyBoundDriverId
    ? [physicallyBoundDriverId]
    : endpoint.compatible_driver_ids.length > 0
      ? endpoint.compatible_driver_ids
      : [endpoint.driver_id];
  const profile = activeConfiguration.value?.configuration.board.board_profile;
  const bandwidthRequired = BANDWIDTH_REQUIRED_ROLES.has(endpoint.role);
  return driverIds.flatMap((driverId) => {
    const driver = catalogDriversById.value.get(driverId);
    if (
      !driver ||
      driver.runtime_status !== "available" ||
      !driver.endpoint_ids.includes(endpoint.id) ||
      !driver.component_ids.includes(componentId) ||
      !electricalContractsMatch(endpoint, driver) ||
      !driverHasRuntimeProtocolPath(endpoint, driver) ||
      (bandwidthRequired &&
        (driver.bandwidth_hz === null ||
          endpoint.bandwidth_hz === null ||
          endpoint.bandwidth_hz > driver.bandwidth_hz)) ||
      (profile && !driver.applicable_profiles.includes(profile))
    )
      return [];
    return [driver];
  });
}
const compatibleAssignmentDrivers = computed(() => {
  const endpointId = assignmentDraft.value?.board_endpoint_id;
  const componentId = selectedInstance.value?.catalog_id;
  return endpointId && componentId
    ? runtimeDriversForEndpoint(endpointId, componentId)
    : [];
});
const compatibleEndpoints = computed(() => {
  const componentId = selectedInstance.value?.catalog_id;
  if (!componentId) return [];
  return boardEndpoints.value.filter((endpoint) =>
    endpoint.compatible_item_ids.includes(componentId),
  );
});
const availableCompatibleEndpoints = computed(() => {
  const componentId = selectedInstance.value?.catalog_id;
  if (!componentId) return [];
  return compatibleEndpoints.value.filter((endpoint) =>
    endpointHasRuntimePath(endpoint.id, componentId),
  );
});
const selectedAc160Endpoint = computed(() => {
  if (selectedCatalogComponent.value?.id !== AC160_CATALOG_ID) return null;
  const authoredEndpointId = existingAssignment.value?.board_endpoint_id;
  const authoredCompatibleEndpoint = authoredEndpointId
    ? compatibleEndpoints.value.find(
        (endpoint) => endpoint.id === authoredEndpointId,
      )
    : null;
  return (
    authoredCompatibleEndpoint ??
    availableCompatibleEndpoints.value[0] ??
    compatibleEndpoints.value[0] ??
    null
  );
});
const selectedAc160Driver = computed(() => {
  const endpoint = selectedAc160Endpoint.value;
  if (!endpoint || !selectedCatalogComponent.value) return null;
  const authored = existingAssignment.value?.driver_id;
  return (
    runtimeDriversForEndpoint(
      endpoint.id,
      selectedCatalogComponent.value.id,
    ).find((driver) => driver.id === authored) ??
    runtimeDriversForEndpoint(
      endpoint.id,
      selectedCatalogComponent.value.id,
    )[0] ??
    null
  );
});
const selectedDronecanGpsEndpoint = computed(() => {
  if (selectedCatalogComponent.value?.id !== DRONECAN_GPS_CATALOG_ID)
    return null;
  return (
    compatibleEndpoints.value.find(
      (endpoint) =>
        endpoint.compatible_protocol_ids.includes(DRONECAN_GPS_PROTOCOL_ID) &&
        selectedCatalogComponent.value != null &&
        runtimeDriversForEndpoint(
          endpoint.id,
          selectedCatalogComponent.value.id,
        ).some((driver) =>
          driver.protocol_ids.includes(DRONECAN_GPS_PROTOCOL_ID),
        ),
    ) ?? null
  );
});
const selectedDronecanGpsDriver = computed(() => {
  const endpoint = selectedDronecanGpsEndpoint.value;
  if (!endpoint || !selectedCatalogComponent.value) return null;
  return (
    runtimeDriversForEndpoint(
      endpoint.id,
      selectedCatalogComponent.value.id,
    ).find((driver) =>
      driver.protocol_ids.includes(DRONECAN_GPS_PROTOCOL_ID),
    ) ?? null
  );
});
const selectedDronecanGpsProtocol = computed(() => {
  if (selectedCatalogComponent.value?.id !== DRONECAN_GPS_CATALOG_ID)
    return null;
  return (
    catalog.value?.protocols.find(
      (protocol) => protocol.id === DRONECAN_GPS_PROTOCOL_ID,
    ) ?? null
  );
});
function componentCanBeAdded(component: HardwareComponentV2): boolean {
  if (component.runtime_status !== "available") return false;
  // The battery is the authored power source and intentionally has no board
  // data endpoint. Every battery must instead source an authored power rail.
  if (component.category === "battery") return true;
  return boardEndpoints.value.some(
    (endpoint) =>
      endpoint.binding_domain === "installation" &&
      endpointHasRuntimePath(endpoint.id, component.id),
  );
}

const globalInstallationComponentIds = computed(
  () =>
    new Set(
      (catalog.value?.endpoints ?? []).flatMap((endpoint) =>
        endpoint.binding_domain === "installation"
          ? endpoint.compatible_item_ids
          : [],
      ),
    ),
);
const catalogDriverComponentIds = computed(
  () =>
    new Set(
      (catalog.value?.drivers ?? []).flatMap((driver) => driver.component_ids),
    ),
);

function componentIsExternalCatalogCandidate(
  component: HardwareComponentV2,
): boolean {
  if (component.category === "battery") return true;
  // Physical placement is stronger than a category label: carrier-populated
  // silicon can never become an authored installation on another board.
  if (component.stats.placement === "onboard_only") return false;
  const selectedBoardComponentEndpoints = boardEndpoints.value.filter(
    (endpoint) => endpoint.compatible_item_ids.includes(component.id),
  );
  const isFixedOnSelectedBoard = selectedBoardComponentEndpoints.some(
    endpointIsBoardIdentityBound,
  );
  const isAlsoInstallableOnSelectedBoard = selectedBoardComponentEndpoints.some(
    (endpoint) => endpoint.binding_domain === "installation",
  );
  // A globally installable part can still be soldered to this particular
  // carrier.  In that case it belongs to the immutable board projection and
  // must not leak back into this board's operator-installed catalog.  Keep it
  // visible only when this same board declares a separate installation seat.
  if (isFixedOnSelectedBoard && !isAlsoInstallableOnSelectedBoard) return false;
  if (globalInstallationComponentIds.value.has(component.id)) return true;
  const physicalEndpoints = (catalog.value?.endpoints ?? []).filter(
    (endpoint) => endpoint.compatible_item_ids.includes(component.id),
  );
  // Components referenced only by board-bus endpoints are carrier plumbing,
  // not external devices. This follows backend/BSP topology truth and cannot
  // be overridden by a catalog card.
  if (
    physicalEndpoints.length > 0 &&
    physicalEndpoints.every((endpoint) => endpoint.role === "board-bus")
  )
    return false;
  if (!EXTERNAL_DEVICE_CATEGORIES.has(component.category)) return false;
  return (
    catalogDriverComponentIds.value.has(component.id) ||
    typeof component.stats.driver_path === "string"
  );
}

function selectedBoardInstallationEndpointsFor(
  componentId: string,
): HardwareEndpointV2[] {
  return boardEndpoints.value.filter(
    (endpoint) =>
      endpoint.binding_domain === "installation" &&
      endpoint.compatible_item_ids.includes(componentId),
  );
}

function componentAvailabilityReason(
  component: HardwareComponentV2,
): string | null {
  if (componentCanBeAdded(component)) return null;
  if (component.category === "battery") {
    return (
      component.unavailable_reason ??
      t("hardwareWorkspace.catalog.incompleteRuntimeTuple")
    );
  }

  const installationEndpoints = selectedBoardInstallationEndpointsFor(
    component.id,
  );
  if (installationEndpoints.length === 0) {
    const fixedEndpoint = boardEndpoints.value.find(
      (endpoint) =>
        endpointIsBoardIdentityBound(endpoint) &&
        endpoint.compatible_item_ids.includes(component.id),
    );
    if (fixedEndpoint) {
      return t("hardwareWorkspace.catalog.fixedOnboardReason", {
        endpoint: fixedEndpoint.id,
      });
    }
    return t("hardwareWorkspace.catalog.noBoardInstallationEndpoint", {
      board:
        catalog.value?.boards.find(
          (board) =>
            board.id ===
            activeConfiguration.value?.configuration.board.component_id,
        )?.display_name ??
        activeConfiguration.value?.configuration.board.component_id ??
        "—",
    });
  }

  const endpointReasons = installationEndpoints.flatMap((endpoint) =>
    endpoint.runtime_status !== "available" && endpoint.unavailable_reason
      ? [endpoint.id + ": " + endpoint.unavailable_reason]
      : [],
  );
  if (endpointReasons.length > 0) return endpointReasons.join(" · ");

  const endpointDriverIds = new Set(
    installationEndpoints.flatMap((endpoint) =>
      endpoint.compatible_driver_ids.length > 0
        ? endpoint.compatible_driver_ids
        : [endpoint.driver_id],
    ),
  );
  const driverReasons = (catalog.value?.drivers ?? []).flatMap((driver) =>
    endpointDriverIds.has(driver.id) &&
    driver.runtime_status !== "available" &&
    driver.unavailable_reason
      ? [driver.id + ": " + driver.unavailable_reason]
      : [],
  );
  if (driverReasons.length > 0) return driverReasons.join(" · ");
  if (component.unavailable_reason) return component.unavailable_reason;

  return t("hardwareWorkspace.catalog.incompleteRuntimeTuple");
}

function authorableCategoryCount(categoryId: string): number {
  return (catalog.value?.components ?? []).filter(
    (component) =>
      component.category === categoryId && componentCanBeAdded(component),
  ).length;
}

function externalCatalogCategoryCount(categoryId: string): number {
  return (catalog.value?.components ?? []).filter(
    (component) =>
      component.category === categoryId &&
      componentIsExternalCatalogCandidate(component),
  ).length;
}
const selectedAssignmentEndpoint = computed(
  () =>
    catalog.value?.endpoints.find(
      (endpoint) => endpoint.id === assignmentDraft.value?.board_endpoint_id,
    ) ?? null,
);
const selectedAssignmentIsFixedOnboard = computed(
  () =>
    activeConfiguration.value?.configuration.configuration_purpose ===
      "flight" &&
    selectedAssignmentEndpoint.value != null &&
    endpointIsBoardIdentityBound(selectedAssignmentEndpoint.value),
);
const compatibleProtocols = computed(() => {
  if (!catalog.value || !assignmentDraft.value) return [];
  const endpoint = selectedAssignmentEndpoint.value;
  const driver = catalogDriversById.value.get(assignmentDraft.value.driver_id);
  if (
    !endpoint ||
    !driver ||
    !endpointHasRuntimePath(
      endpoint.id,
      selectedInstance.value?.catalog_id ?? "",
    )
  )
    return [];
  return runtimeProtocolsForEndpoint(endpoint, driver);
});

watch(
  [selectedInstance, existingAssignment, catalog],
  ([instance, assignment]) => {
    if (!instance) {
      assignmentDraft.value = null;
      redundancyGroup.value = "";
      return;
    }
    redundancyGroup.value = instance.redundancy_group ?? "";
    const endpoint = catalog.value?.endpoints.find(
      (item) => item.id === assignment?.board_endpoint_id,
    );
    assignmentDraft.value = assignment
      ? {
          ...assignment,
          connector_id: null,
          pin_aliases: endpoint ? [...endpoint.pin_aliases] : [],
        }
      : null;
  },
  { immediate: true },
);

const catalogItems = computed(() => {
  const query = catalogSearch.value.trim().toLocaleLowerCase();
  return (catalog.value?.components ?? []).filter(
    (item) =>
      item.category === selectedCategory.value &&
      componentIsExternalCatalogCandidate(item) &&
      (!query ||
        `${item.name} ${item.manufacturer ?? ""} ${item.id}`
          .toLocaleLowerCase()
          .includes(query)),
  );
});

const catalogCategoryRows = computed(() => catalog.value?.categories ?? []);
const powerSourceInstances = computed(
  () =>
    activeConfiguration.value?.configuration.components.filter((instance) =>
      catalog.value?.components.some(
        (item) =>
          item.id === instance.catalog_id && item.category === "battery",
      ),
    ) ?? [],
);
const poweredInstances = computed(
  () =>
    activeConfiguration.value?.configuration.components.filter(
      (instance) => instance.role !== "battery",
    ) ?? [],
);
const selectedNode = computed(
  () =>
    topology.value?.nodes.find(
      (node) => node.node_id === selectedNodeId.value,
    ) ?? null,
);
const findings = computed(
  () => activeConfiguration.value?.validation_result?.findings ?? [],
);
const findingsByTarget = computed(() => {
  const groups = new Map<string, HardwareFinding[]>();
  for (const finding of findings.value) {
    const key =
      finding.node_id ??
      finding.field_path ??
      t("hardwareWorkspace.validation.configuration");
    groups.set(key, [...(groups.get(key) ?? []), finding]);
  }
  return [...groups.entries()];
});

function findingWaiverKey(finding: HardwareFinding): string {
  return JSON.stringify([
    finding.code,
    finding.field_path ?? null,
    finding.node_id ?? null,
    finding.edge_id ?? null,
  ]);
}

function updateWaiverReason(finding: HardwareFinding, event: Event): void {
  waiverReasons.value[findingWaiverKey(finding)] = (
    event.target as HTMLTextAreaElement
  ).value;
}

const evidenceByKind = computed<
  Record<HardwareEvidenceKind, HardwareEvidenceRecord | null>
>(() => {
  const out = Object.fromEntries(
    EVIDENCE_KINDS.map((kind) => [kind, null]),
  ) as Record<HardwareEvidenceKind, HardwareEvidenceRecord | null>;
  for (const record of evidence.value) out[record.kind] = record;
  return out;
});
const currentPassingEvidenceKinds = computed(
  () =>
    new Set(
      evidence.value
        .filter(
          (item) =>
            item.passed &&
            item.source === "hardware" &&
            !evidenceIsStale(item) &&
            (item.kind !== "hardware_preflight" ||
              hardwarePreflightEvidenceMatchesCurrent(item)),
        )
        .map((item) => item.kind),
    ),
);
const requiredEvidenceKinds = computed(() =>
  activeConfiguration.value?.configuration.configuration_purpose ===
  "hardware_preflight"
    ? HARDWARE_PREFLIGHT_EVIDENCE_KINDS
    : BASE_EVIDENCE_KINDS,
);
const currentEvidenceCount = computed(
  () =>
    requiredEvidenceKinds.value.filter((kind) =>
      currentPassingEvidenceKinds.value.has(kind),
    ).length,
);
const hardwarePreflightEvidence = computed(
  () => evidenceByKind.value.hardware_preflight,
);
const probePlanEntryGroups = computed(() => {
  const entries = currentProbePlan.value?.entries ?? [];
  const selected = entries.filter((entry) => entry.selected);
  return {
    selected,
    required: selected.filter(
      (entry) => entry.board_preflight_policy === "required",
    ),
    deferred: selected.filter(
      (entry) => entry.board_preflight_policy === "deferred",
    ),
    prohibited: entries.filter(
      (entry) =>
        entry.selected && entry.board_preflight_policy === "prohibited",
    ),
  };
});
const l431BoardEventEntries = computed(() =>
  (currentProbePlan.value?.entries ?? []).filter((entry) => {
    const haystack = [
      entry.probe_key,
      entry.endpoint_id,
      entry.endpoint_slot,
      entry.component_catalog_id,
      entry.handler_id,
      entry.transport,
      entry.bus_instance,
      entry.application_protocol_id,
      entry.driver_id,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return (
      haystack.includes("l431") ||
      haystack.includes("ignition") ||
      haystack.includes("fuze") ||
      haystack.includes("fdcan2")
    );
  }),
);
const l431IgnitionProbe = computed(
  () =>
    l431BoardEventEntries.value.find((entry) => {
      const text = `${entry.probe_key} ${entry.endpoint_slot ?? ""} ${
        entry.handler_id
      } ${entry.driver_id ?? ""}`.toLowerCase();
      return text.includes("ignition");
    }) ?? null,
);
const l431FuzeProbe = computed(
  () =>
    l431BoardEventEntries.value.find((entry) => {
      const text = `${entry.probe_key} ${entry.endpoint_slot ?? ""} ${
        entry.handler_id
      } ${entry.driver_id ?? ""}`.toLowerCase();
      return text.includes("fuze") || text.includes("presence");
    }) ?? null,
);
const l431BoardEventPathRows = computed(() => [
  {
    id: "source",
    label: "JBEB package",
    value: "Signed board-event binding",
    state: "ready",
  },
  {
    id: "board",
    label: "Selected board",
    value: selectedBoard.value?.display_name ?? "No selected board",
    state:
      selectedBoard.value && l431BoardEventEntries.value.length > 0
        ? "ready"
        : "pending",
  },
  {
    id: "bus",
    label: "FDCAN2 safety bus",
    value:
      l431IgnitionProbe.value?.bus_instance ??
      l431FuzeProbe.value?.bus_instance ??
      "waiting for hardware binding",
    state: l431BoardEventEntries.value.length > 0 ? "ready" : "pending",
  },
  {
    id: "l431",
    label: "L431 module",
    value:
      l431FuzeProbe.value?.handler_id ??
      l431IgnitionProbe.value?.handler_id ??
      "not selected in current probe plan",
    state: l431FuzeProbe.value ? "ready" : "pending",
  },
  {
    id: "pulse",
    label: "Arm + continuity + ON/OFF pulse",
    value: l431IgnitionProbe.value
      ? l431IgnitionProbe.value.safety_class === "active_test_prohibited"
        ? "physical pulse test prohibited until HIL harness exists"
        : "requires live HIL harness"
      : "no ignition endpoint in current plan",
    state:
      l431IgnitionProbe.value?.safety_class === "active_test_prohibited"
        ? "blocked"
        : "pending",
  },
]);
const l431BenchChecklist = computed(() => [
  {
    id: "software",
    label: "Software bridge",
    detail: selectedBoard.value
      ? `Host-tested ${selectedBoard.value.display_name} adapter encodes the command-only L431 frame.`
      : "Host-tested board adapter encodes the command-only L431 frame.",
    state: "ready",
  },
  {
    id: "presence",
    label: "Presence check",
    detail: l431FuzeProbe.value
      ? `Non-actuating probe ${l431FuzeProbe.value.probe_key} is in the plan.`
      : "No L431 fuze-presence entry is selected in this configuration.",
    state: l431FuzeProbe.value ? "ready" : "pending",
  },
  {
    id: "continuity",
    label: "Continuity evidence",
    detail: "Must come from a real bench/harness reading, not from simulation.",
    state: "pending",
  },
  {
    id: "arm",
    label: "Independent arm gate",
    detail: "The runtime dispatch path refuses output until board-owned arm is true.",
    state: "pending",
  },
  {
    id: "pulse",
    label: "Measured pulse",
    detail: "Bench must prove ON frame, bounded OFF frame, and pulse width.",
    state: "blocked",
  },
]);
const assembleVisibleProbeEntries = computed<HardwareProbeEntry[]>(() => [
  ...probePlanEntryGroups.value.required.slice(0, 5),
  ...probePlanEntryGroups.value.deferred.slice(0, 7),
  ...probePlanEntryGroups.value.prohibited.slice(0, 3),
]);
const liveBoardMotionDevices = computed(() =>
  liveBoardSnapshot.value?.devices.filter((device) => device.sample) ?? [],
);
const liveBoardState = computed<"unavailable" | "pass" | "fail" | "mismatch">(
  () => {
    const snapshot = liveBoardSnapshot.value;
    if (!snapshot) return "unavailable";
    if (!snapshot.matches_configuration) return "mismatch";
    return snapshot.target_overall_status === 1 ? "pass" : "fail";
  },
);
const selectedAc160ActuatorEvidence = computed(() => {
  const record = evidenceByKind.value.actuator;
  const active = activeConfiguration.value;
  const instanceId = selectedInstance.value?.instance_id;
  const endpointId = selectedAc160Endpoint.value?.id;
  const payload = record?.payload;
  if (
    !record ||
    !active ||
    !instanceId ||
    !endpointId ||
    evidenceIsStale(record) ||
    record.configuration_id !== active.configuration_id ||
    payload?.kind !== "actuator" ||
    payload.configuration_id !== active.configuration_id ||
    payload.configuration_version !== active.version ||
    payload.topology_fingerprint !== active.topology_fingerprint
  ) {
    return null;
  }

  const selectedChannelIds = new Set(
    (topology.value?.edges ?? [])
      .filter(
        (edge) =>
          edge.kind === "control" &&
          edge.target_node_id === instanceId &&
          edge.endpoint_id === endpointId,
      )
      .map((edge) => edge.edge_id),
  );
  const payloadChannelIds = new Set(payload.probe_channel_ids);
  const measuredChannelIds = new Set(
    payload.channels.map((channel) => channel.channel_id),
  );
  const containsSelectedActuatorChannel = record.probe_channel_ids.some(
    (channelId) =>
      selectedChannelIds.has(channelId) &&
      payloadChannelIds.has(channelId) &&
      measuredChannelIds.has(channelId),
  );
  return containsSelectedActuatorChannel ? record : null;
});
const hardwarePreflightPayload = computed(() => {
  const payload = hardwarePreflightEvidence.value?.payload;
  return payload?.kind === "hardware_preflight" ? payload : null;
});
const hardwarePreflightIsStale = computed(() => {
  const evidenceRecord = hardwarePreflightEvidence.value;
  return Boolean(
    evidenceRecord && !hardwarePreflightEvidenceMatchesCurrent(evidenceRecord),
  );
});
const hardwarePreflightState = computed<
  "unavailable" | "stale" | "pass" | "fail"
>(() => {
  const report = hardwarePreflightEvidence.value;
  if (!report) return "unavailable";
  if (hardwarePreflightIsStale.value) return "stale";
  return report.passed ? "pass" : "fail";
});
const canCaptureHardwarePreflight = computed(() =>
  Boolean(
    activeConfiguration.value?.configuration.configuration_purpose ===
      "hardware_preflight" &&
    currentBuild.value &&
    currentProbePlan.value &&
    !isSigned.value &&
    operation.value === null,
  ),
);
const allPreflightSafetyConfirmed = computed(() =>
  PREFLIGHT_SAFETY_CHECKS.every((key) => preflightSafety.value[key]),
);
const canBuildHardwarePreflight = computed(() =>
  Boolean(
    activeConfiguration.value?.configuration.configuration_purpose ===
      "hardware_preflight" &&
    !isSigned.value &&
    currentValidation.value?.ok === true &&
    !currentBuild.value &&
    operation.value === null,
  ),
);
const canFlashHardwarePreflight = computed(() =>
  Boolean(
    activeConfiguration.value?.configuration.configuration_purpose ===
      "hardware_preflight" &&
    currentValidation.value?.ok === true &&
    currentBuild.value &&
    currentProbePlan.value &&
    liveUpstreamMatchesActive.value &&
    !isSigned.value &&
    allPreflightSafetyConfirmed.value &&
    operation.value === null,
  ),
);
const hardwarePreflightFlashReason = computed(() => {
  const record = activeConfiguration.value;
  if (!record) return t("hardwareWorkspace.preflightFlash.requiresRecord");
  if (record.configuration.configuration_purpose !== "hardware_preflight") {
    return t("hardwareWorkspace.preflightFlash.requiresPurpose");
  }
  if (isSigned.value) {
    return t("hardwareWorkspace.preflightFlash.signedReadOnly");
  }
  if (currentValidation.value?.ok !== true) {
    return t("hardwareWorkspace.preflightFlash.requiresValidation");
  }
  if (!currentBuild.value) {
    return t("hardwareWorkspace.preflightFlash.requiresBuild");
  }
  if (!currentProbePlan.value) {
    return t("hardwareWorkspace.preflightFlash.requiresProbePlan");
  }
  if (!allPreflightSafetyConfirmed.value) {
    return t("hardwareWorkspace.preflightFlash.requiresSafety");
  }
  return t("hardwareWorkspace.preflightFlash.ready");
});
const hardwarePreflightCaptureReason = computed(() => {
  const record = activeConfiguration.value;
  if (!record) return t("hardwareWorkspace.livePreflight.requiresRecord");
  if (record.configuration.configuration_purpose !== "hardware_preflight") {
    return t("hardwareWorkspace.livePreflight.requiresPurpose");
  }
  if (isSigned.value) {
    return t("hardwareWorkspace.livePreflight.signedReadOnly");
  }
  if (!currentBuild.value) {
    return t("hardwareWorkspace.livePreflight.requiresBuild");
  }
  if (!currentProbePlan.value) {
    return t("hardwareWorkspace.livePreflight.requiresProbePlan");
  }
  return t("hardwareWorkspace.livePreflight.readyToCapture");
});
const HIL_ATTESTED_VALIDATION_LEVELS = new Set([
  "hil_bench_tested",
  "sub_scale_flown",
  "full_scale_flown",
]);
const selectedBoardHasHilAttestation = computed(() =>
  selectedBoard.value
    ? HIL_ATTESTED_VALIDATION_LEVELS.has(
        selectedBoard.value.physical_validation_level,
      )
    : false,
);
const selectedBoardHilStatus = computed(() =>
  selectedBoardHasHilAttestation.value
    ? t("hardwareWorkspace.status.attested")
    : t("hardwareWorkspace.boardDisclosure.hil.notAttested"),
);
const selectedBoardWorkflowState = computed<"unbound" | "signed" | "draft">(
  () =>
    !activeConfiguration.value
      ? "unbound"
      : isSigned.value
        ? "signed"
        : "draft",
);
const selectedBoardWorkflowStatus = computed(() =>
  t(
    `hardwareWorkspace.boardDisclosure.workflow.${selectedBoardWorkflowState.value}`,
  ),
);
const selectedBoardSourcePaths = computed(() => {
  if (!selectedBoard.value) return [];
  return [
    {
      key: "boardYaml",
      value: selectedBoard.value.source_board_yaml,
    },
    {
      key: "bsp",
      value: selectedBoard.value.source_bsp,
    },
    {
      key: "pinMap",
      value: selectedBoard.value.source_pin_map,
    },
    {
      key: "physicalEvidence",
      value: selectedBoard.value.physical_validation_evidence,
    },
  ] as const;
});

function boardProfileLabel(profile: BoardProfile): string {
  return t(`hardwareWorkspace.boardDisclosure.profileValues.${profile}`);
}

function boardRuntimeLabel(status: RuntimeStatus): string {
  return t(`hardwareWorkspace.boardDisclosure.runtimeValues.${status}`);
}

function validationLevelLabel(level: PhysicalValidationLevel): string {
  return t(`hardwareWorkspace.boardDisclosure.validationValues.${level}`);
}

const selectedEdgeEvidence = computed(() => {
  const edgeId = selectedEdge.value?.edge_id;
  if (!edgeId) return null;
  return (
    evidence.value
      .filter(
        (item) =>
          !evidenceIsStale(item) && item.probe_channel_ids.includes(edgeId),
      )
      .sort((left, right) =>
        right.measured_at.localeCompare(left.measured_at),
      )[0] ?? null
  );
});

function evidenceIsStale(item: HardwareEvidenceRecord): boolean {
  const record = activeConfiguration.value;
  return (
    !record ||
    item.configuration_version !== record.version ||
    item.topology_fingerprint !== record.topology_fingerprint
  );
}

function hardwarePreflightEvidenceMatchesCurrent(
  item: HardwareEvidenceRecord,
): boolean {
  const record = activeConfiguration.value;
  const build = currentBuild.value;
  const payload = item.payload;
  if (
    item.kind !== "hardware_preflight" ||
    payload.kind !== "hardware_preflight" ||
    !record ||
    !build ||
    evidenceIsStale(item)
  ) {
    return false;
  }
  return (
    payload.configuration_id === record.configuration_id &&
    payload.configuration_version === record.version &&
    payload.topology_fingerprint === record.topology_fingerprint &&
    payload.configuration_hash === record.configuration_hash &&
    payload.catalog_snapshot_sha256 === record.catalog_snapshot_sha256 &&
    payload.configuration_purpose ===
      record.configuration.configuration_purpose &&
    payload.board_id === record.configuration.board.component_id &&
    payload.build_audit_id === build.audit_id &&
    payload.artifact_role === build.artifact_role &&
    payload.artifact_sha256 === build.artifact_sha256 &&
    payload.elf_sha256 === build.elf_sha256 &&
    payload.materialization_hash === build.materialization_hash &&
    payload.hardware_config_source_sha256 ===
      build.hardware_config_source_sha256
  );
}

const approvalSnapshot = computed(() => {
  const record = activeConfiguration.value;
  if (!record?.signed_hash) return null;
  const approvalFindings = findings.value.map((finding) => ({
    code: finding.code,
    severity: finding.severity,
    fieldPath: finding.field_path,
    nodeId: finding.node_id,
    edgeId: finding.edge_id ?? null,
  }));
  const waivers = findings.value
    .filter((finding) => finding.severity === "warning")
    .map((finding) => ({
      findingCode: finding.code,
      fieldPath: finding.field_path,
      nodeId: finding.node_id,
      edgeId: finding.edge_id ?? null,
      reason: waiverReasons.value[findingWaiverKey(finding)] ?? "",
    }));
  return {
    configurationId: record.configuration_id,
    version: record.version,
    configurationHash: record.configuration_hash,
    topologyFingerprint: record.topology_fingerprint,
    signedHash: record.signed_hash,
    findings: approvalFindings,
    waivers,
  };
});

watch(
  () => activeConfiguration.value?.signed_hash,
  () => {
    waiverReasons.value = {};
  },
);

const canRequestHardwareSign = computed(() =>
  Boolean(
    activeConfiguration.value &&
    !activeConfiguration.value.signed_at &&
    currentValidation.value?.ok &&
    currentBuild.value &&
    liveUpstreamMatchesActive.value &&
    currentEvidenceCount.value === requiredEvidenceKinds.value.length &&
    operation.value === null,
  ),
);

async function signHardwareOnServer(
  _summary: string,
): Promise<ServerSignResult> {
  // ApprovalGate is mounted only after the durable Stage-6 record is sealed.
  // Reuse that exact server identity before evaluating the pre-seal readiness
  // predicate: a sealed record is intentionally no longer sign-requestable.
  const sealedHash = activeConfiguration.value?.signed_hash;
  if (sealedHash) return { ok: true, hash: sealedHash };

  if (!canRequestHardwareSign.value) {
    return {
      ok: false,
      reason: t("hardwareWorkspace.review.missingRequirements"),
    };
  }

  const signedHash = await store.signConfiguration();
  if (signedHash) return { ok: true, hash: signedHash };

  return {
    ok: false,
    reason:
      workspaceError.value?.message ?? t("hardwareWorkspace.review.signFailed"),
  };
}

const preferredConfigurationId = computed(() => {
  const raw =
    route.query.configurationId ??
    route.query.configuration_id ??
    route.query.configuration;
  return Array.isArray(raw) ? (raw[0] ?? null) : (raw ?? null);
});

let stopCrossTabSync: (() => void) | null = null;
onMounted(async () => {
  stopCrossTabSync = store.startCrossTabSync();
  await store.initialiseWorkspace(preferredConfigurationId.value);
});
onBeforeUnmount(() => {
  stopLiveBoardPolling();
  stopCrossTabSync?.();
});

function stopLiveBoardPolling(): void {
  if (liveBoardPollingTimer === null) return;
  window.clearInterval(liveBoardPollingTimer);
  liveBoardPollingTimer = null;
}

async function pollLiveBoardReadings(): Promise<void> {
  if (
    mode.value !== "assemble" ||
    !activeConfiguration.value ||
    operation.value !== null
  ) {
    return;
  }
  await store.refreshLiveBoardSnapshot(liveBoardSnapshot.value === null);
}

function startLiveBoardPolling(): void {
  if (liveBoardPollingTimer !== null) return;
  void pollLiveBoardReadings();
  liveBoardPollingTimer = window.setInterval(() => {
    void pollLiveBoardReadings();
  }, 1000);
}

watch(
  [mode, () => activeConfiguration.value?.configuration_id],
  ([currentMode, configurationId]) => {
    if (currentMode === "assemble" && configurationId) {
      startLiveBoardPolling();
    } else {
      stopLiveBoardPolling();
    }
  },
  { immediate: true },
);

async function changeMode(nextMode: WorkspaceMode): Promise<void> {
  await router.replace({ query: { ...route.query, mode: nextMode } });
}

async function flashHardwarePreflight(): Promise<void> {
  if (!canFlashHardwarePreflight.value) return;
  try {
    await store.flashHardwarePreflight({
      board_only_connected: true,
      actuator_power_isolated: true,
      pyro_power_isolated: true,
      current_limited_supply_enabled: true,
      swd_wiring_verified: true,
    });
  } finally {
    preflightSafety.value = {
      board_only_connected: false,
      actuator_power_isolated: false,
      pyro_power_isolated: false,
      current_limited_supply_enabled: false,
      swd_wiring_verified: false,
    };
  }
}

async function chooseConfiguration(event: Event): Promise<void> {
  const id = (event.target as HTMLSelectElement).value;
  if (!id) {
    store.clearConfigurationSelection();
    await router.replace({
      query: { ...route.query, configurationId: undefined },
    });
    return;
  }
  if (await store.selectConfiguration(id)) {
    await router.replace({ query: { ...route.query, configurationId: id } });
  }
}

async function createConfiguration(): Promise<void> {
  if (await store.createConfiguration()) {
    await router.replace({
      query: {
        ...route.query,
        configurationId: activeConfiguration.value?.configuration_id,
      },
    });
  }
}

async function changeConfigurationPurpose(
  purpose: HardwareConfigurationPurpose,
): Promise<void> {
  await store.setConfigurationPurpose(purpose);
}

async function createRevision(): Promise<void> {
  if (await store.createConfigurationRevision()) {
    await router.replace({
      query: {
        ...route.query,
        configurationId: activeConfiguration.value?.configuration_id,
      },
    });
  }
}

async function rebindConfiguration(): Promise<void> {
  await store.rebindConfiguration();
}

async function savePowerSource(event: Event): Promise<void> {
  const record = activeConfiguration.value;
  if (!record) return;
  const batteryInstanceId = (event.target as HTMLSelectElement).value || null;
  await store.patchConfiguration({
    power: {
      ...record.configuration.power,
      battery_instance_id: batteryInstanceId,
      rails: record.configuration.power.rails.map((rail) =>
        batteryInstanceId !== null && rail.source_instance_id === null
          ? { ...rail, source_instance_id: batteryInstanceId }
          : rail,
      ),
    },
  });
}

async function savePowerRailSource(
  railId: string,
  event: Event,
): Promise<void> {
  const record = activeConfiguration.value;
  const sourceInstanceId = (event.target as HTMLSelectElement).value;
  if (
    !record ||
    !powerSourceInstances.value.some(
      (item) => item.instance_id === sourceInstanceId,
    )
  )
    return;
  await store.patchConfiguration({
    power: {
      ...record.configuration.power,
      rails: record.configuration.power.rails.map((rail) =>
        rail.rail_id === railId
          ? { ...rail, source_instance_id: sourceInstanceId }
          : rail,
      ),
    },
  });
}

async function addPowerRail(): Promise<void> {
  const record = activeConfiguration.value;
  const voltage = Number(powerRailDraft.value.nominal_voltage_v);
  const limit = Number(powerRailDraft.value.current_limit_a);
  const railId = powerRailDraft.value.rail_id.trim();
  const sourceInstanceId =
    powerRailDraft.value.source_instance_id ||
    record?.configuration.power.battery_instance_id ||
    "";
  if (
    !record ||
    !railId ||
    !Number.isFinite(voltage) ||
    voltage <= 0 ||
    !Number.isFinite(limit) ||
    limit <= 0 ||
    !powerSourceInstances.value.some(
      (item) => item.instance_id === sourceInstanceId,
    )
  )
    return;
  const rail: HardwarePowerRail = {
    rail_id: railId.startsWith("rail/") ? railId : `rail/${railId}`,
    nominal_voltage_v: voltage,
    current_limit_a: limit,
    source_instance_id: sourceInstanceId,
  };
  if (
    record.configuration.power.rails.some(
      (item) => item.rail_id === rail.rail_id,
    )
  )
    return;
  if (
    await store.patchConfiguration({
      power: {
        ...record.configuration.power,
        rails: [...record.configuration.power.rails, rail],
      },
    })
  ) {
    powerRailDraft.value = {
      rail_id: "",
      nominal_voltage_v: "",
      current_limit_a: "",
      source_instance_id: "",
    };
  }
}

async function addKnownLoad(): Promise<void> {
  const record = activeConfiguration.value;
  const current = Number(knownLoadDraft.value.current_max_a);
  if (
    !record ||
    !knownLoadDraft.value.component_instance_id ||
    !knownLoadDraft.value.rail_id ||
    !Number.isFinite(current) ||
    current <= 0
  )
    return;
  const load: HardwareKnownLoad = {
    ...knownLoadDraft.value,
    current_max_a: current,
    evidence_basis: "engineering_limit",
  };
  const loads = record.configuration.power.known_loads.filter(
    (item) =>
      item.component_instance_id !== load.component_instance_id ||
      item.rail_id !== load.rail_id,
  );
  if (
    await store.patchConfiguration({
      power: { ...record.configuration.power, known_loads: [...loads, load] },
    })
  ) {
    knownLoadDraft.value = {
      component_instance_id: "",
      rail_id: "",
      current_max_a: "",
    };
  }
}

async function archiveConfiguration(): Promise<void> {
  if (!window.confirm(t("hardwareWorkspace.archive.confirm"))) return;
  if (await store.archiveConfiguration()) {
    const query = { ...route.query };
    delete query.configurationId;
    await router.replace({ query });
  }
}

async function copyText(value: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(value);
    copiedValue.value = value;
    window.setTimeout(() => {
      if (copiedValue.value === value) copiedValue.value = null;
    }, 1400);
  } catch {
    copiedValue.value = null;
  }
}

function shortHash(value: string | null | undefined): string {
  if (!value) return "—";
  return `${value.slice(0, 8)}…${value.slice(-6)}`;
}

function formatLiveScalar(value: number): string {
  if (!Number.isFinite(value)) return "—";
  return Math.abs(value) >= 10
    ? value.toFixed(2)
    : value.toFixed(3);
}

function formatLiveVector(
  value: readonly [number, number, number] | null | undefined,
): string {
  if (!value) return "—";
  return value.map(formatLiveScalar).join(" / ");
}

function liveSampleRows(
  sample: HardwarePreflightDeviceSample,
): Array<{ label: string; value: string; unit: string }> {
  if (sample.sample_kind === "imu") {
    return [
      {
        label: t("hardwareWorkspace.assemble.accel"),
        value: formatLiveVector(sample.accel_m_s2),
        unit: "m/s²",
      },
      {
        label: t("hardwareWorkspace.assemble.gyro"),
        value: formatLiveVector(sample.gyro_rad_s),
        unit: "rad/s",
      },
      {
        label: t("hardwareWorkspace.assemble.temperature"),
        value:
          sample.temperature_c == null
            ? "—"
            : formatLiveScalar(sample.temperature_c),
        unit: "°C",
      },
    ];
  }
  if (sample.sample_kind === "mag") {
    return [
      {
        label: t("hardwareWorkspace.assemble.magneticField"),
        value: formatLiveVector(sample.field_mgauss),
        unit: "mG",
      },
      {
        label: t("hardwareWorkspace.assemble.temperature"),
        value:
          sample.temperature_c == null
            ? "—"
            : formatLiveScalar(sample.temperature_c),
        unit: "°C",
      },
    ];
  }
  if (sample.sample_kind === "baro") {
    return [
      {
        label: t("hardwareWorkspace.assemble.pressure"),
        value:
          sample.pressure_pa == null ? "—" : formatLiveScalar(sample.pressure_pa),
        unit: "Pa",
      },
      {
        label: t("hardwareWorkspace.assemble.altitude"),
        value:
          sample.altitude_m == null ? "—" : formatLiveScalar(sample.altitude_m),
        unit: "m",
      },
      {
        label: t("hardwareWorkspace.assemble.temperature"),
        value:
          sample.temperature_c == null
            ? "—"
            : formatLiveScalar(sample.temperature_c),
        unit: "°C",
      },
    ];
  }
  if (sample.sample_kind === "power") {
    return [
      {
        label: t("hardwareWorkspace.assemble.voltage"),
        value:
          sample.voltage_v == null ? "—" : formatLiveScalar(sample.voltage_v),
        unit: "V",
      },
      {
        label: t("hardwareWorkspace.assemble.current"),
        value:
          sample.current_a == null ? "—" : formatLiveScalar(sample.current_a),
        unit: "A",
      },
      {
        label: t("hardwareWorkspace.assemble.power"),
        value: sample.power_w == null ? "—" : formatLiveScalar(sample.power_w),
        unit: "W",
      },
      {
        label: t("hardwareWorkspace.assemble.shuntVoltage"),
        value:
          sample.shunt_voltage_v == null
            ? "—"
            : formatLiveScalar(sample.shunt_voltage_v),
        unit: "V",
      },
    ];
  }
  return [
    {
      label: t("hardwareWorkspace.assemble.sample"),
      value: String(sample.timestamp_us),
      unit: "µs",
    },
  ];
}

function selectEdge(edge: HardwareTopologyEdge): void {
  selectedEdgeId.value = edge.edge_id;
  selectedNodeId.value = null;
  selectedInstanceId.value = edge.target_node_id;
}

function selectNode(node: HardwareTopologyNode): void {
  selectedNodeId.value = node.node_id;
  selectedEdgeId.value = null;
  if (node.kind === "component") selectedInstanceId.value = node.node_id;
}

async function addCatalogComponent(catalogId: string): Promise<void> {
  const instanceId = await store.addComponent(catalogId);
  if (instanceId) selectedInstanceId.value = instanceId;
}

function onEndpointChange(event: Event): void {
  const endpointId = (event.target as HTMLSelectElement).value;
  const endpoint = compatibleEndpoints.value.find(
    (item) => item.id === endpointId,
  );
  const instance = selectedInstance.value;
  if (
    !endpoint ||
    !instance ||
    !endpointHasRuntimePath(endpoint.id, instance.catalog_id)
  ) {
    assignmentDraft.value = null;
    return;
  }
  assignmentDraft.value = {
    component_instance_id: instance.instance_id,
    board_endpoint_id: endpoint.id,
    transport: endpoint.transport as HardwareAssignment["transport"],
    bus_instance: endpoint.bus_instance,
    address_or_node: endpoint.address_or_node ?? null,
    application_protocol_id: null,
    driver_id:
      runtimeDriversForEndpoint(endpoint.id, instance.catalog_id).find(
        (driver) => driver.id === endpoint.driver_id,
      )?.id ??
      runtimeDriversForEndpoint(endpoint.id, instance.catalog_id)[0]!.id,
    power_rail_id: null,
    connector_id: null,
    pin_aliases: [...endpoint.pin_aliases],
    actuator_channels: [],
  };
}

function onDriverChange(event: Event): void {
  if (!assignmentDraft.value) return;
  const driverId = (event.target as HTMLSelectElement).value;
  if (
    !compatibleAssignmentDrivers.value.some((driver) => driver.id === driverId)
  ) {
    return;
  }
  assignmentDraft.value.driver_id = driverId;
  if (
    assignmentDraft.value.application_protocol_id !== null &&
    !compatibleProtocols.value.some(
      (protocol) =>
        protocol.id === assignmentDraft.value?.application_protocol_id,
    )
  ) {
    assignmentDraft.value.application_protocol_id = null;
  }
}

async function saveInstance(): Promise<void> {
  if (!selectedInstance.value) return;
  await store.updateComponentInstance(selectedInstance.value.instance_id, {
    redundancy_group: redundancyGroup.value.trim() || null,
  });
}

async function saveAssignment(): Promise<void> {
  if (!assignmentDraft.value) return;
  const endpoint = selectedAssignmentEndpoint.value;
  await store.saveAssignment(
    {
      ...assignmentDraft.value,
      connector_id: null,
      pin_aliases: endpoint ? [...endpoint.pin_aliases] : [],
    },
    existingAssignment.value?.board_endpoint_id,
  );
}

async function deleteSelectedInstance(): Promise<void> {
  if (!selectedInstance.value || selectedAssignmentIsFixedOnboard.value) return;
  if (await store.removeComponent(selectedInstance.value.instance_id)) {
    selectedInstanceId.value = null;
  }
}

function focusEditor(testId: string, controlSelector: string): void {
  const editor = document.querySelector<HTMLElement>(
    `[data-testid="${testId}"]`,
  );
  editor?.scrollIntoView?.({ block: "center" });
  editor?.querySelector<HTMLElement>(controlSelector)?.focus();
}

async function focusFinding(finding: HardwareFinding): Promise<void> {
  await changeMode("configure");
  const assignmentIndex = finding.field_path?.match(
    /^assignments\[(\d+)\]/,
  )?.[1];
  const assignment =
    assignmentIndex === undefined
      ? null
      : (activeConfiguration.value?.configuration.assignments[
          Number(assignmentIndex)
        ] ?? null);
  const edge =
    (finding.edge_id
      ? topology.value?.edges.find((item) => item.edge_id === finding.edge_id)
      : null) ??
    (assignment
      ? topology.value?.edges.find(
          (item) =>
            item.target_node_id === assignment.component_instance_id ||
            item.endpoint_id === assignment.board_endpoint_id,
        )
      : null);
  if (edge) {
    selectEdge(edge);
    await nextTick();
    focusEditor("hardware-inspector", "select, input, button");
    return;
  }
  const componentIndex = finding.field_path?.match(/^components\[(\d+)\]/)?.[1];
  const component =
    componentIndex === undefined
      ? null
      : (activeConfiguration.value?.configuration.components[
          Number(componentIndex)
        ] ?? null);
  if (component) {
    selectedNodeId.value = component.instance_id;
    selectedInstanceId.value = component.instance_id;
    await nextTick();
    focusEditor("hardware-inspector", "input, select, button");
    return;
  }

  const boardId = activeConfiguration.value?.configuration.board.component_id;
  const isBoardFinding =
    finding.field_path?.startsWith("board.") === true ||
    (finding.node_id != null && finding.node_id === boardId);
  if (isBoardFinding) {
    if (boardId) {
      selectedNodeId.value = boardId;
      selectedInstanceId.value = null;
    }
    await nextTick();
    focusEditor("hardware-board-editor", "select");
    return;
  }

  if (finding.field_path?.startsWith("power.") === true) {
    selectedCategory.value = "battery";
    await nextTick();
    focusEditor("hardware-power-authoring", "select, input, button");
    return;
  }
  if (finding.node_id) {
    selectedNodeId.value = finding.node_id;
    selectedInstanceId.value = finding.node_id;
    await nextTick();
    focusEditor("hardware-inspector", "input, select, button");
    return;
  }
  await nextTick();
  focusEditor("hardware-global-editor", "button, select");
}

function downloadProjection(kind: "netlist" | "assembly"): void {
  if (!topology.value) return;
  const filename = `${activeConfiguration.value?.configuration_id ?? "hardware"}-${kind}`;
  let body: string;
  let mime: string;
  let extension: string;
  if (kind === "netlist") {
    body = JSON.stringify(topology.value, null, 2);
    mime = "application/json";
    extension = "json";
  } else {
    const quote = (value: unknown) =>
      `"${String(value ?? "").replaceAll('"', '""')}"`;
    body = [
      [
        "edge_id",
        "kind",
        "source",
        "target",
        "transport",
        "bus",
        "endpoint",
        "driver",
        "connector",
        "pins",
      ],
      ...topology.value.edges.map((edge) => [
        edge.edge_id,
        edge.kind,
        edge.source_node_id,
        edge.target_node_id,
        edge.transport,
        edge.bus_instance,
        edge.endpoint_id,
        edge.driver_id,
        edge.connector_id,
        edge.pin_aliases.join("|"),
      ]),
    ]
      .map((row) => row.map(quote).join(","))
      .join("\n");
    mime = "text/csv";
    extension = "csv";
  }
  const url = URL.createObjectURL(new Blob([body], { type: mime }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${filename}.${extension}`;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
</script>

<template>
  <div
    class="hardware-workspace"
    :dir="dir"
    data-testid="hardware-configurator-v2"
  >
    <section
      class="identity-dossier"
      aria-labelledby="hardware-workspace-title"
      data-testid="hardware-global-editor"
    >
      <div class="identity-title-row">
        <div>
          <p class="section-kicker">
            {{ t("hardwareWorkspace.stageLabel") }}
          </p>
          <h1 id="hardware-workspace-title">
            {{ t("hardwareWorkspace.title") }}
          </h1>
          <p class="identity-subtitle">{{ t("hardwareWorkspace.subtitle") }}</p>
        </div>
        <div class="identity-actions">
          <label class="configuration-selector">
            <span>{{ t("hardwareWorkspace.configuration") }}</span>
            <select
              :value="activeConfiguration?.configuration_id ?? ''"
              :disabled="configurationsLoading || operation !== null"
              data-testid="configuration-selector"
              @change="chooseConfiguration"
            >
              <option value="">
                {{ t("hardwareWorkspace.noConfiguration") }}
              </option>
              <option
                v-for="record in configurations"
                :key="record.configuration_id"
                :value="record.configuration_id"
              >
                {{ record.configuration_id }} · v{{ record.version }}
              </option>
            </select>
          </label>
          <button
            v-if="activeConfiguration?.signed_at"
            type="button"
            class="identity-lifecycle-action"
            :disabled="operation !== null"
            data-testid="create-hardware-revision"
            @click="createRevision"
          >
            <GitBranch :size="12" />
            {{ t("hardwareWorkspace.actions.revision") }}
          </button>
          <button
            v-else-if="
              activeConfiguration &&
              (!liveUpstreamMatchesActive || !liveCatalogMatchesActive)
            "
            type="button"
            class="identity-lifecycle-action"
            :disabled="operation !== null"
            data-testid="rebind-hardware-configuration"
            @click="rebindConfiguration"
          >
            <RefreshCw :size="12" />
            {{ t("hardwareWorkspace.actions.rebind") }}
          </button>
          <button
            v-if="activeConfiguration"
            type="button"
            class="identity-lifecycle-action identity-lifecycle-action--danger"
            :disabled="operation !== null"
            data-testid="archive-hardware-configuration"
            @click="archiveConfiguration"
          >
            <Trash2 :size="12" />
            {{ t("hardwareWorkspace.actions.archive") }}
          </button>
          <span class="mode-stamp">{{
            t(`hardwareWorkspace.modes.${mode}`)
          }}</span>
        </div>
      </div>

      <fieldset
        class="purpose-control"
        :disabled="isSigned || operation !== null"
        data-testid="configuration-purpose-control"
        aria-describedby="configuration-purpose-disclosure"
      >
        <legend>{{ t("hardwareWorkspace.purpose.title") }}</legend>
        <div class="purpose-options">
          <label
            v-for="purpose in CONFIGURATION_PURPOSES"
            :key="purpose"
            class="purpose-option"
            :class="{
              'purpose-option--active':
                (activeConfiguration?.configuration.configuration_purpose ??
                  pendingConfigurationPurpose) === purpose,
              'purpose-option--preflight': purpose === 'hardware_preflight',
            }"
          >
            <input
              type="radio"
              name="configuration-purpose"
              :value="purpose"
              :checked="
                (activeConfiguration?.configuration.configuration_purpose ??
                  pendingConfigurationPurpose) === purpose
              "
              :disabled="isSigned || operation !== null"
              :data-testid="`configuration-purpose-${purpose}`"
              @change="changeConfigurationPurpose(purpose)"
            />
            <span>
              <strong>{{
                t(`hardwareWorkspace.purpose.options.${purpose}.label`)
              }}</strong>
              <small>{{
                t(`hardwareWorkspace.purpose.options.${purpose}.body`)
              }}</small>
            </span>
            <code>{{ purpose }}</code>
          </label>
        </div>
        <p
          id="configuration-purpose-disclosure"
          class="purpose-disclosure"
          data-testid="configuration-purpose-safety-disclosure"
        >
          <CircleAlert :size="15" aria-hidden="true" />
          <span>{{ t("hardwareWorkspace.purpose.safetyDisclosure") }}</span>
          <LockKeyhole v-if="isSigned" :size="14" aria-hidden="true" />
          <b v-if="isSigned">{{ t("hardwareWorkspace.purpose.signedLock") }}</b>
        </p>
      </fieldset>

      <div class="provenance-chain" aria-label="Hardware authority provenance">
        <button
          v-for="item in [
            {
              label: t('hardwareWorkspace.identity.vehicle'),
              id: upstreamIdentity?.vehicle_id,
              hash: upstreamIdentity?.vehicle_signed_hash,
            },
          ]"
          :key="item.label"
          type="button"
          class="identity-chip"
          :class="{ missing: !item.hash }"
          :title="item.hash ?? t('hardwareWorkspace.identity.missing')"
          :disabled="!item.hash"
          @click="item.hash && copyText(item.hash)"
        >
          <span>{{ item.label }}</span>
          <code>{{ item.id ?? "—" }}</code>
          <b>{{ shortHash(item.hash) }}</b>
        </button>
        <div class="identity-fact identity-fact--hardware">
          <div>
            <span>{{ t("hardwareWorkspace.identity.configurationId") }}</span>
            <code :title="activeConfiguration?.configuration_id">{{
              activeConfiguration?.configuration_id ?? "—"
            }}</code>
            <b
              >v{{ activeConfiguration?.version ?? "—" }} ·
              {{ activeEtag ?? t("hardwareWorkspace.identity.noEtag") }}</b
            >
          </div>
          <div class="hardware-provenance-meta">
            <button
              type="button"
              class="provenance-copy"
              :disabled="!activeConfiguration?.topology_fingerprint"
              :title="activeConfiguration?.topology_fingerprint"
              @click="
                activeConfiguration?.topology_fingerprint &&
                copyText(activeConfiguration.topology_fingerprint)
              "
            >
              <span>{{ t("hardwareWorkspace.identity.topology") }}</span>
              <code>{{
                shortHash(activeConfiguration?.topology_fingerprint)
              }}</code>
            </button>
            <button
              type="button"
              class="provenance-copy"
              :disabled="!activeConfiguration?.catalog_snapshot_sha256"
              :title="activeConfiguration?.catalog_snapshot_sha256"
              @click="
                activeConfiguration?.catalog_snapshot_sha256 &&
                copyText(activeConfiguration.catalog_snapshot_sha256)
              "
            >
              <span>{{ t("hardwareWorkspace.identity.catalog") }}</span>
              <code>{{
                shortHash(
                  activeConfiguration?.catalog_snapshot_sha256 ??
                    catalog?.snapshot_sha256,
                )
              }}</code>
            </button>
          </div>
        </div>
      </div>

      <div
        v-if="occConflict"
        class="state-banner state-banner--conflict"
        role="alert"
        aria-live="assertive"
        data-testid="hardware-occ-conflict"
      >
        <AlertTriangle :size="16" aria-hidden="true" />
        <div>
          <strong>{{ t("hardwareWorkspace.conflict.title") }}</strong>
          <p>
            {{
              t("hardwareWorkspace.conflict.body", {
                expected: occConflict.expectedVersion ?? "—",
                stored: occConflict.storedVersion ?? "—",
              })
            }}
          </p>
        </div>
        <button type="button" @click="store.refreshActiveConfiguration()">
          <RefreshCw :size="13" /> {{ t("hardwareWorkspace.actions.refresh") }}
        </button>
      </div>
      <div
        v-else-if="workspaceError"
        class="state-banner state-banner--error"
        role="alert"
        aria-live="assertive"
      >
        <CircleAlert :size="16" aria-hidden="true" />
        <div>
          <strong>{{
            t("hardwareWorkspace.error.title", {
              operation: workspaceError.operation,
            })
          }}</strong>
          <p>{{ workspaceError.message }}</p>
        </div>
        <button type="button" @click="store.clearWorkspaceError()">
          {{ t("hardwareWorkspace.actions.dismiss") }}
        </button>
      </div>
      <div
        v-else-if="operation"
        class="state-banner"
        role="status"
        aria-live="polite"
      >
        <Loader2 :size="15" class="animate-spin" aria-hidden="true" />
        {{ t("hardwareWorkspace.operation", { operation }) }}
      </div>
    </section>

    <nav class="mode-tabs" :aria-label="t('hardwareWorkspace.modeNavigation')">
      <button
        v-for="(tab, tabIndex) in MODES"
        :key="tab"
        type="button"
        :aria-current="mode === tab ? 'page' : undefined"
        :class="{ active: mode === tab }"
        @click="changeMode(tab)"
      >
        <component
          :is="
            tab === 'configure'
              ? Wrench
              : tab === 'preflight'
                ? FileCode2
                : tab === 'assemble'
                  ? Network
                  : tab === 'bench'
                    ? FlaskConical
                    : ShieldCheck
          "
          :size="13"
          aria-hidden="true"
        />
        <span class="mode-step">0{{ tabIndex + 1 }}</span>
        <span>{{ t(`hardwareWorkspace.modes.${tab}`) }}</span>
      </button>
    </nav>

    <div class="workspace-grid">
      <details class="rail catalog-rail" open>
        <summary>
          <Boxes :size="14" /> {{ t("hardwareWorkspace.catalog.title") }}
          <ChevronDown :size="13" />
        </summary>
        <div class="rail-body">
          <div v-if="catalogLoading" class="rail-empty" role="status">
            {{ t("hardwareWorkspace.catalog.loading") }}
          </div>
          <template v-else-if="catalog">
            <section class="board-select" data-testid="hardware-board-editor">
              <h2>{{ t("hardwareWorkspace.catalog.flightComputer") }}</h2>
              <label>
                <span>{{ t("hardwareWorkspace.catalog.boardSelection") }}</span>
                <select
                  :value="
                    activeConfiguration?.configuration.board.component_id ??
                    pendingBoardId ??
                    ''
                  "
                  :disabled="isSigned || operation !== null"
                  data-testid="board-selection"
                  @change="
                    store.selectBoardForConfiguration(
                      ($event.target as HTMLSelectElement).value,
                    )
                  "
                >
                  <option value="">
                    {{ t("hardwareWorkspace.catalog.chooseBoard") }}
                  </option>
                  <option
                    v-for="board in catalog.boards"
                    :key="board.id"
                    :value="board.id"
                    :disabled="board.profile === 'unknown'"
                  >
                    {{ board.display_name }} · {{ board.profile }} ·
                    {{ boardRuntimeLabel(board.runtime_status) }}
                  </option>
                </select>
              </label>
              <p
                v-if="selectedBoard?.unavailable_reason"
                class="availability-reason"
              >
                {{ selectedBoard.unavailable_reason }}
              </p>
              <div
                v-if="selectedBoard?.variants.length"
                class="board-variant-editor"
                data-testid="board-variant-editor"
              >
                <label>
                  <span>{{
                    t("hardwareWorkspace.catalog.variantSelection")
                  }}</span>
                  <select
                    :value="selectedBoardVariantId ?? ''"
                    :disabled="isSigned || operation !== null"
                    data-testid="board-variant-selection"
                    @change="
                      store.selectBoardVariant(
                        ($event.target as HTMLSelectElement).value || null,
                      )
                    "
                  >
                    <option value="">
                      {{ t("hardwareWorkspace.catalog.chooseVariant") }}
                    </option>
                    <option
                      v-for="variant in selectedBoard.variants"
                      :key="variant.id"
                      :value="variant.id"
                    >
                      {{ variant.id }} · {{ variant.runtime_status }}
                    </option>
                  </select>
                </label>
                <p class="variant-authority-note">
                  {{ t("hardwareWorkspace.catalog.variantAuthority") }}
                </p>
                <div
                  v-if="selectedBoardVariant"
                  class="variant-internal-devices"
                  data-testid="variant-internal-devices"
                >
                  <strong>{{
                    t("hardwareWorkspace.catalog.internalSensors")
                  }}</strong>
                  <code
                    v-for="sensor in selectedBoardVariant.sensors"
                    :key="`${sensor.position}:${sensor.driver_token}`"
                    >{{ sensor.position }} · {{ sensor.part }}</code
                  >
                  <code
                    v-for="device in selectedBoardVariant.internal_devices"
                    :key="`${device.role}:${device.bus}:${device.address}`"
                    >{{ device.role }} · {{ device.part }} · {{ device.bus }} ·
                    0x{{ device.address.toString(16) }}</code
                  >
                </div>
                <p class="external-device-independence">
                  {{
                    t("hardwareWorkspace.catalog.externalDeviceIndependence")
                  }}
                </p>
              </div>
              <div
                v-if="selectedBoard"
                class="selected-board-disclosure"
                data-testid="selected-board-disclosure"
              >
                <div class="selected-board-heading">
                  <div>
                    <span>{{
                      t("hardwareWorkspace.identity.immutableSnapshot")
                    }}</span>
                    <strong>{{ selectedBoard.display_name }}</strong>
                  </div>
                  <span
                    class="board-runtime-status"
                    :class="`board-runtime-status--${selectedBoard.runtime_status}`"
                    :title="selectedBoard.runtime_status"
                    data-testid="selected-board-runtime-status"
                  >
                    <span>{{
                      boardRuntimeLabel(selectedBoard.runtime_status)
                    }}</span>
                    <code>{{ selectedBoard.runtime_status }}</code>
                  </span>
                </div>
                <code class="selected-board-id">{{ selectedBoard.id }}</code>
                <dl class="selected-board-facts">
                  <div>
                    <dt>
                      {{ t("hardwareWorkspace.boardDisclosure.profile") }}
                    </dt>
                    <dd>
                      <span>{{
                        boardProfileLabel(selectedBoard.profile)
                      }}</span>
                      <code>{{ selectedBoard.profile }}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>
                      {{ t("hardwareWorkspace.boardDisclosure.dalTarget") }}
                    </dt>
                    <dd>
                      <span>{{ selectedBoard.dal_target ?? "—" }}</span>
                      <code v-if="selectedBoard.dal_target">{{
                        `DAL ${selectedBoard.dal_target}`
                      }}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>
                      {{ t("hardwareWorkspace.boardDisclosure.topology") }}
                    </dt>
                    <dd>
                      <span>
                        {{
                          t(
                            "hardwareWorkspace.boardDisclosure.topologySummary",
                            {
                              endpoints: selectedBoard.endpoint_ids.length,
                              drivers: selectedBoard.driver_ids.length,
                            },
                          )
                        }}
                      </span>
                    </dd>
                  </div>
                </dl>
                <div
                  class="board-truth-boundary"
                  data-testid="selected-board-truth-boundary"
                >
                  <section class="truth-band truth-band--artifact">
                    <span class="truth-band-kicker">{{
                      t("hardwareWorkspace.boardDisclosure.artifact.kicker")
                    }}</span>
                    <strong>{{
                      t("hardwareWorkspace.boardDisclosure.artifact.title")
                    }}</strong>
                    <p>
                      {{
                        validationLevelLabel(
                          selectedBoard.physical_validation_level,
                        )
                      }}
                    </p>
                    <code>{{ selectedBoard.physical_validation_level }}</code>
                  </section>

                  <section class="truth-band truth-band--execution">
                    <span class="truth-band-kicker">{{
                      t("hardwareWorkspace.boardDisclosure.execution.kicker")
                    }}</span>
                    <div class="runtime-truth-row">
                      <span>{{
                        t("hardwareWorkspace.boardDisclosure.execution.runtime")
                      }}</span>
                      <strong>{{
                        boardRuntimeLabel(selectedBoard.runtime_status)
                      }}</strong>
                      <code>{{ selectedBoard.runtime_status }}</code>
                    </div>
                    <div
                      class="hil-attestation"
                      :class="{
                        'hil-attestation--verified':
                          selectedBoardHasHilAttestation,
                        'hil-attestation--warning':
                          !selectedBoardHasHilAttestation,
                      }"
                      data-testid="selected-board-hil-status"
                    >
                      <ShieldCheck
                        v-if="selectedBoardHasHilAttestation"
                        :size="16"
                        aria-hidden="true"
                      />
                      <AlertTriangle v-else :size="16" aria-hidden="true" />
                      <div>
                        <span>{{
                          t("hardwareWorkspace.boardDisclosure.hil.label")
                        }}</span>
                        <strong>{{ selectedBoardHilStatus }}</strong>
                        <p>
                          {{
                            selectedBoardHasHilAttestation
                              ? t(
                                  "hardwareWorkspace.boardDisclosure.hil.attestedBody",
                                )
                              : t(
                                  "hardwareWorkspace.boardDisclosure.hil.notAttestedBody",
                                )
                          }}
                        </p>
                      </div>
                    </div>
                  </section>

                  <section class="truth-band truth-band--workflow">
                    <span class="truth-band-kicker">{{
                      t("hardwareWorkspace.boardDisclosure.workflow.kicker")
                    }}</span>
                    <div>
                      <span>{{
                        t("hardwareWorkspace.boardDisclosure.workflow.evidence")
                      }}</span>
                      <strong>
                        {{
                          t(
                            "hardwareWorkspace.boardDisclosure.workflow.evidenceSummary",
                            {
                              current: currentEvidenceCount,
                              required: requiredEvidenceKinds.length,
                            },
                          )
                        }}
                      </strong>
                    </div>
                    <div>
                      <span>{{
                        t("hardwareWorkspace.boardDisclosure.workflow.state")
                      }}</span>
                      <strong>{{ selectedBoardWorkflowStatus }}</strong>
                      <code>{{ selectedBoardWorkflowState }}</code>
                    </div>
                  </section>
                </div>
                <div
                  class="selected-board-sources"
                  data-testid="selected-board-sources"
                >
                  <span>{{
                    t("hardwareWorkspace.boardDisclosure.sources.title")
                  }}</span>
                  <div
                    v-for="source in selectedBoardSourcePaths"
                    :key="source.key"
                    class="selected-board-source"
                  >
                    <span>{{
                      t(
                        `hardwareWorkspace.boardDisclosure.sources.${source.key}`,
                      )
                    }}</span>
                    <div>
                      <code
                        dir="ltr"
                        :title="source.value ?? undefined"
                        :data-testid="`selected-board-source-${source.key}`"
                      >
                        {{ source.value ?? "—" }}
                      </code>
                      <button
                        v-if="source.value"
                        type="button"
                        class="source-copy"
                        :class="{
                          'source-copy--copied': copiedValue === source.value,
                        }"
                        :aria-label="
                          t(
                            'hardwareWorkspace.boardDisclosure.sources.copyAria',
                            {
                              source: t(
                                `hardwareWorkspace.boardDisclosure.sources.${source.key}`,
                              ),
                            },
                          )
                        "
                        :title="
                          copiedValue === source.value
                            ? t('hardwareWorkspace.actions.copied')
                            : t(
                                'hardwareWorkspace.boardDisclosure.sources.copy',
                              )
                        "
                        @click="copyText(source.value)"
                      >
                        <Check
                          v-if="copiedValue === source.value"
                          :size="13"
                          aria-hidden="true"
                        />
                        <Clipboard v-else :size="13" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <template v-if="!activeConfiguration">
              <section class="create-block">
                <h2>{{ t("hardwareWorkspace.create.title") }}</h2>
                <p>{{ t("hardwareWorkspace.create.body") }}</p>
                <ul v-if="creationBlockers.length">
                  <li v-for="blocker in creationBlockers" :key="blocker">
                    {{ t(`hardwareWorkspace.blockers.${blocker}`) }}
                  </li>
                </ul>
                <button
                  type="button"
                  class="primary-action"
                  :disabled="creationBlockers.length > 0 || operation !== null"
                  data-testid="create-hardware-configuration"
                  @click="createConfiguration"
                >
                  <Plus :size="13" />
                  {{ t("hardwareWorkspace.actions.create") }}
                </button>
              </section>
            </template>

            <template v-else>
              <p class="catalog-scope-note">
                {{ t("hardwareWorkspace.catalog.externalOnly") }}
              </p>
              <label class="catalog-search">
                <span>{{ t("hardwareWorkspace.catalog.search") }}</span>
                <input
                  v-model="catalogSearch"
                  type="search"
                  :placeholder="
                    t('hardwareWorkspace.catalog.searchPlaceholder')
                  "
                />
              </label>
              <div class="category-list" role="list">
                <button
                  v-for="category in catalogCategoryRows"
                  :key="category.id"
                  type="button"
                  :aria-pressed="selectedCategory === category.id"
                  :class="{
                    active: selectedCategory === category.id,
                    unavailable:
                      category.runtime_status !== 'available' ||
                      authorableCategoryCount(category.id) === 0,
                  }"
                  @click="selectedCategory = category.id"
                >
                  <span>{{
                    t(`hardwareWorkspace.categories.${category.id}`)
                  }}</span>
                  <b
                    :title="
                      t('hardwareWorkspace.catalog.categoryAvailability', {
                        available: authorableCategoryCount(category.id),
                        total: externalCatalogCategoryCount(category.id),
                      })
                    "
                    >{{ authorableCategoryCount(category.id) }}/{{
                      externalCatalogCategoryCount(category.id)
                    }}</b
                  >
                  <small v-if="category.unavailable_reason">{{
                    category.unavailable_reason
                  }}</small>
                </button>
              </div>
              <div class="catalog-items">
                <article
                  v-for="item in catalogItems"
                  :key="item.id"
                  class="catalog-item"
                  :class="{
                    'catalog-item--unavailable': !componentCanBeAdded(item),
                  }"
                  :title="componentAvailabilityReason(item) ?? undefined"
                >
                  <div>
                    <strong>{{ item.name }}</strong>
                    <code>{{ item.id }}</code>
                    <span
                      >{{
                        item.manufacturer ??
                        t("hardwareWorkspace.catalog.manufacturerUnavailable")
                      }}
                      · {{ item.physical_validation_level }}</span
                    >
                    <small v-if="item.source_path"
                      ><code>CATALOG</code> · {{ item.source_path }}</small
                    >
                    <small
                      v-if="componentAvailabilityReason(item)"
                      class="catalog-item__availability"
                    >
                      {{ t("hardwareWorkspace.catalog.unavailableOnBoard") }}:
                      {{ componentAvailabilityReason(item) }}
                    </small>
                  </div>
                  <button
                    type="button"
                    :disabled="
                      !componentCanBeAdded(item) ||
                      isSigned ||
                      operation !== null
                    "
                    :aria-label="
                      t('hardwareWorkspace.catalog.addAria', {
                        name: item.name,
                      })
                    "
                    @click="addCatalogComponent(item.id)"
                  >
                    <Plus :size="13" />
                  </button>
                </article>
                <p v-if="catalogItems.length === 0" class="rail-empty">
                  {{ t("hardwareWorkspace.catalog.noItems") }}
                </p>
              </div>
              <section
                class="power-authoring"
                data-testid="hardware-power-authoring"
              >
                <h2>{{ t("hardwareWorkspace.power.title") }}</h2>
                <p>{{ t("hardwareWorkspace.power.disclosure") }}</p>
                <label
                  ><span>{{ t("hardwareWorkspace.power.source") }}</span
                  ><select
                    data-testid="primary-battery-source"
                    :value="
                      activeConfiguration.configuration.power
                        .battery_instance_id ?? ''
                    "
                    :disabled="isSigned || operation !== null"
                    @change="savePowerSource"
                  >
                    <option value="">
                      {{ t("hardwareWorkspace.power.none") }}
                    </option>
                    <option
                      v-for="item in powerSourceInstances"
                      :key="item.instance_id"
                      :value="item.instance_id"
                    >
                      {{ item.instance_id }}
                    </option>
                  </select></label
                >
                <div class="power-draft">
                  <select
                    v-model="powerRailDraft.source_instance_id"
                    data-testid="power-rail-source-draft"
                  >
                    <option value="">
                      {{ t("hardwareWorkspace.power.primarySource") }}
                    </option>
                    <option
                      v-for="item in powerSourceInstances"
                      :key="item.instance_id"
                      :value="item.instance_id"
                    >
                      {{ item.instance_id }}
                    </option>
                  </select>
                  <input
                    v-model="powerRailDraft.rail_id"
                    :placeholder="t('hardwareWorkspace.power.railId')"
                  /><input
                    v-model="powerRailDraft.nominal_voltage_v"
                    type="number"
                    min="0"
                    step="any"
                    :placeholder="t('hardwareWorkspace.power.voltage')"
                  /><input
                    v-model="powerRailDraft.current_limit_a"
                    type="number"
                    min="0"
                    step="any"
                    :placeholder="t('hardwareWorkspace.power.limit')"
                  /><button
                    type="button"
                    :disabled="isSigned || operation !== null"
                    @click="addPowerRail"
                  >
                    {{ t("hardwareWorkspace.power.addRail") }}
                  </button>
                </div>
                <details
                  v-if="activeConfiguration.configuration.power.rails.length"
                  class="power-known-loads"
                >
                  <summary>
                    {{ t("hardwareWorkspace.power.rails") }} ·
                    {{ activeConfiguration.configuration.power.rails.length }}
                  </summary>
                  <div
                    v-for="rail in activeConfiguration.configuration.power
                      .rails"
                    :key="rail.rail_id"
                    class="power-rail-row"
                  >
                    <code
                      >{{ rail.rail_id }} · {{ rail.nominal_voltage_v }} V ·
                      {{ rail.current_limit_a }} A</code
                    >
                    <label>
                      <span>{{ t("hardwareWorkspace.power.railSource") }}</span>
                      <select
                        :value="rail.source_instance_id ?? ''"
                        :disabled="isSigned || operation !== null"
                        :data-testid="`power-rail-source-${rail.rail_id}`"
                        @change="savePowerRailSource(rail.rail_id, $event)"
                      >
                        <option value="" disabled>
                          {{ t("hardwareWorkspace.power.none") }}
                        </option>
                        <option
                          v-for="item in powerSourceInstances"
                          :key="item.instance_id"
                          :value="item.instance_id"
                        >
                          {{ item.instance_id }}
                        </option>
                      </select>
                    </label>
                  </div>
                </details>
                <details
                  v-if="
                    activeConfiguration.configuration.power.known_loads.length >
                    0
                  "
                  class="power-known-loads"
                >
                  <summary>
                    {{ t("hardwareWorkspace.power.knownLoads") }} ·
                    {{
                      activeConfiguration.configuration.power.known_loads.length
                    }}
                  </summary>
                  <div
                    v-for="load in activeConfiguration.configuration.power
                      .known_loads"
                    :key="`${load.component_instance_id}:${load.rail_id}`"
                    class="power-rail-row power-known-load"
                    :data-testid="`power-known-load-${load.component_instance_id}`"
                  >
                    <code
                      >{{ load.component_instance_id }} · {{ load.rail_id }} ·
                      {{ load.current_max_a }} A</code
                    >
                    <small>{{
                      t(
                        `hardwareWorkspace.power.evidenceBasis.${load.evidence_basis}`,
                      )
                    }}</small>
                  </div>
                </details>
                <div class="power-draft">
                  <select v-model="knownLoadDraft.component_instance_id">
                    <option value="">
                      {{ t("hardwareWorkspace.power.load") }}
                    </option>
                    <option
                      v-for="item in poweredInstances"
                      :key="item.instance_id"
                      :value="item.instance_id"
                    >
                      {{ item.instance_id }}
                    </option></select
                  ><select v-model="knownLoadDraft.rail_id">
                    <option value="">
                      {{ t("hardwareWorkspace.power.rail") }}
                    </option>
                    <option
                      v-for="rail in activeConfiguration.configuration.power
                        .rails"
                      :key="rail.rail_id"
                      :value="rail.rail_id"
                    >
                      {{ rail.rail_id }}
                    </option></select
                  ><input
                    v-model="knownLoadDraft.current_max_a"
                    type="number"
                    min="0"
                    step="any"
                    :placeholder="t('hardwareWorkspace.power.loadCurrent')"
                  /><button
                    type="button"
                    :disabled="isSigned || operation !== null"
                    @click="addKnownLoad"
                  >
                    {{ t("hardwareWorkspace.power.addLoad") }}
                  </button>
                </div>
              </section>
            </template>
          </template>
        </div>
      </details>

      <main class="workspace-main">
        <template v-if="mode === 'configure' || mode === 'assemble'">
          <div v-if="mode === 'assemble'" class="projection-actions">
            <div>
              <p class="section-kicker">
                {{ t("hardwareWorkspace.assemble.projection") }}
              </p>
              <strong>{{ t("hardwareWorkspace.assemble.exportTitle") }}</strong>
            </div>
            <button
              type="button"
              :disabled="!topology"
              @click="downloadProjection('netlist')"
            >
              <Download :size="13" /> JSON
            </button>
            <button
              type="button"
              :disabled="!topology"
              @click="downloadProjection('assembly')"
            >
              <Download :size="13" /> CSV
            </button>
          </div>
          <section
            v-if="mode === 'assemble'"
            class="assemble-live-plan"
            data-testid="assemble-live-plan"
          >
            <header>
              <div>
                <p class="section-kicker">
                  {{ t("hardwareWorkspace.assemble.liveKicker") }}
                </p>
                <h2>{{ t("hardwareWorkspace.assemble.liveTitle") }}</h2>
              </div>
              <code v-if="currentProbePlan" dir="ltr">{{
                shortHash(currentProbePlan.probe_plan_hash)
              }}</code>
            </header>
            <p class="mode-intro">
              {{ t("hardwareWorkspace.assemble.liveBody") }}
            </p>
            <div v-if="currentProbePlan" class="assemble-live-plan__summary">
              <div>
                <span>{{
                  t("hardwareWorkspace.assemble.requiredProbes")
                }}</span>
                <strong>{{ probePlanEntryGroups.required.length }}</strong>
              </div>
              <div>
                <span>{{
                  t("hardwareWorkspace.assemble.deferredProbes")
                }}</span>
                <strong>{{ probePlanEntryGroups.deferred.length }}</strong>
              </div>
              <div>
                <span>{{
                  t("hardwareWorkspace.assemble.prohibitedProbes")
                }}</span>
                <strong>{{ probePlanEntryGroups.prohibited.length }}</strong>
              </div>
            </div>
            <div v-if="currentProbePlan" class="assemble-probe-list">
              <article
                v-for="entry in assembleVisibleProbeEntries"
                :key="entry.probe_key"
                :class="`assemble-probe-list__entry assemble-probe-list__entry--${entry.board_preflight_policy}`"
              >
                <strong>{{ entry.endpoint_slot ?? entry.source_kind }}</strong>
                <code dir="ltr">{{ entry.probe_key }}</code>
                <span>{{
                  t(
                    `hardwareWorkspace.assemble.probePolicy.${entry.board_preflight_policy}`,
                  )
                }}</span>
              </article>
            </div>
            <p v-else class="probe-plan-unavailable">
              {{ t("hardwareWorkspace.bench.probePlanUnavailable") }}
            </p>
            <section
              class="assemble-live-readings"
              :class="`assemble-live-readings--${liveBoardState}`"
              data-testid="assemble-live-readings"
            >
              <header>
                <div>
                  <p class="section-kicker">
                    {{ t("hardwareWorkspace.assemble.readingsKicker") }}
                  </p>
                  <h3>{{ t("hardwareWorkspace.assemble.readingsTitle") }}</h3>
                </div>
                <span
                  class="assemble-live-readings__live-badge"
                  data-testid="live-board-stream-state"
                >
                  <Loader2
                    v-if="liveBoardLoading"
                    :size="13"
                    class="spin"
                    aria-hidden="true"
                  />
                  <span v-else class="assemble-live-readings__pulse" />
                  {{ t("hardwareWorkspace.assemble.liveStreaming") }}
                </span>
              </header>
              <p class="mode-intro">
                {{ t("hardwareWorkspace.assemble.readingsBody") }}
              </p>
              <div v-if="liveBoardSnapshot" class="assemble-live-readings__meta">
                <span>{{
                  t(`hardwareWorkspace.assemble.readingState.${liveBoardState}`)
                }}</span>
                <time>{{ liveBoardSnapshot.captured_at }}</time>
                <small v-if="liveBoardError">
                  {{ liveBoardError.message }}
                </small>
                <small v-else-if="!liveBoardSnapshot.matches_configuration">
                  {{
                    t("hardwareWorkspace.assemble.liveIdentityNote")
                  }}
                </small>
              </div>
              <div
                v-if="liveBoardMotionDevices.length"
                class="assemble-live-readings__devices"
              >
                <article
                  v-for="device in liveBoardMotionDevices"
                  :key="device.component_instance_id"
                  class="assemble-live-device"
                  :data-testid="`assemble-live-device-${device.component_instance_id}`"
                >
                  <strong dir="ltr">{{ device.component_instance_id }}</strong>
                  <dl v-if="device.sample">
                    <div
                      v-for="row in liveSampleRows(device.sample)"
                      :key="row.label"
                    >
                      <dt>{{ row.label }}</dt>
                      <dd dir="ltr">{{ row.value }} {{ row.unit }}</dd>
                    </div>
                  </dl>
                </article>
              </div>
              <p v-else class="probe-plan-unavailable">
                {{ t("hardwareWorkspace.assemble.noLiveReadings") }}
              </p>
            </section>
          </section>
          <HardwareTopologyCanvas
            :topology="topology"
            :evidence="mode === 'assemble' ? evidence : undefined"
            :evidence-overlay="mode === 'assemble'"
            :loading="operation === 'topology' || operation === 'load'"
            :selected-edge-id="selectedEdgeId"
            :selected-node-id="selectedNodeId"
            @select-edge="selectEdge"
            @select-node="selectNode"
          />
          <section
            v-if="mode === 'configure' && activeConfiguration"
            class="instance-ledger"
          >
            <header>
              <div>
                <p class="section-kicker">
                  {{ t("hardwareWorkspace.instances.kicker") }}
                </p>
                <h2>{{ t("hardwareWorkspace.instances.title") }}</h2>
              </div>
              <span>{{
                activeConfiguration.configuration.components.length
              }}</span>
            </header>
            <button
              v-for="instance in activeConfiguration.configuration.components"
              :key="instance.instance_id"
              type="button"
              :aria-pressed="selectedInstanceId === instance.instance_id"
              :class="{ active: selectedInstanceId === instance.instance_id }"
              @click="selectedInstanceId = instance.instance_id"
            >
              <Box :size="14" />
              <span
                ><strong>{{ instance.instance_id }}</strong
                ><small>{{ instance.catalog_id }}</small></span
              >
              <code>{{
                instance.redundancy_group ??
                t("hardwareWorkspace.instances.noRedundancy")
              }}</code>
            </button>
          </section>
        </template>

        <section v-else-if="mode === 'bench'" class="mode-panel bench-panel">
          <header class="mode-heading">
            <div>
              <p class="section-kicker">
                {{ t("hardwareWorkspace.bench.kicker") }}
              </p>
              <h2>{{ t("hardwareWorkspace.bench.title") }}</h2>
            </div>
            <span class="blocked-stamp"
              ><Unplug :size="12" />
              {{ t("hardwareWorkspace.bench.hilRequired") }}</span
            >
          </header>
          <p class="mode-intro">
            {{ t("hardwareWorkspace.bench.noMockAuthority") }}
          </p>
          <HardwareTopologyCanvas
            :topology="topology"
            :evidence="evidence"
            evidence-overlay
            :loading="operation === 'topology' || operation === 'load'"
            :selected-edge-id="selectedEdgeId"
            :selected-node-id="selectedNodeId"
            @select-edge="selectEdge"
            @select-node="selectNode"
          />
          <div
            v-if="currentProbePlan"
            class="probe-plan-strip"
            data-testid="hardware-probe-plan"
          >
            <div>
              <span>{{ t("hardwareWorkspace.bench.probeChannels") }}</span>
              <strong>{{ currentProbePlan.channel_ids.length }}</strong>
            </div>
            <div>
              <span>{{ t("hardwareWorkspace.bench.probeFingerprint") }}</span>
              <code :title="currentProbePlan.topology_fingerprint">{{
                shortHash(currentProbePlan.topology_fingerprint)
              }}</code>
            </div>
            <div>
              <span>{{ t("hardwareWorkspace.bench.probeSource") }}</span>
              <strong>{{
                t("hardwareWorkspace.bench.topologyDerived")
              }}</strong>
            </div>
          </div>
          <div v-else-if="activeConfiguration" class="probe-plan-unavailable">
            {{ t("hardwareWorkspace.bench.probePlanUnavailable") }}
          </div>
          <article
            class="l431-bench-card"
            data-testid="l431-board-event-bench-card"
          >
            <header class="l431-bench-card__header">
              <div>
                <p class="section-kicker">BOARD EVENT HIL</p>
                <h3>L431 FDCAN2 event path</h3>
                <p>
                  Bench view for the post-GNC intermittent-command path. It
                  does not fire hardware from the browser; it shows exactly
                  what must be proven before ignition/separation commands are
                  trusted.
                </p>
              </div>
              <span class="l431-bench-card__status">
                HIL pending · no active fire UI
              </span>
            </header>
            <div class="l431-path-strip" aria-label="L431 board event path">
              <div
                v-for="row in l431BoardEventPathRows"
                :key="row.id"
                class="l431-path-step"
                :class="`l431-path-step--${row.state}`"
              >
                <span>{{ row.label }}</span>
                <strong>{{ row.value }}</strong>
              </div>
            </div>
            <div class="l431-bench-card__body">
              <section class="l431-probe-summary">
                <h4>Current probe-plan interpretation</h4>
                <dl>
                  <div>
                    <dt>Fuze presence</dt>
                    <dd>
                      {{
                        l431FuzeProbe
                          ? `${l431FuzeProbe.board_preflight_policy} · ${l431FuzeProbe.observability}`
                          : "not selected"
                      }}
                    </dd>
                  </div>
                  <div>
                    <dt>Ignition endpoint</dt>
                    <dd>
                      {{
                        l431IgnitionProbe
                          ? `${l431IgnitionProbe.board_preflight_policy} · ${l431IgnitionProbe.safety_class}`
                          : "not selected"
                      }}
                    </dd>
                  </div>
                  <div>
                    <dt>Transport</dt>
                    <dd>
                      {{
                        l431IgnitionProbe?.transport ??
                        l431FuzeProbe?.transport ??
                        "—"
                      }}
                      /
                      {{
                        l431IgnitionProbe?.bus_instance ??
                        l431FuzeProbe?.bus_instance ??
                        "—"
                      }}
                    </dd>
                  </div>
                </dl>
              </section>
              <section class="l431-bench-checks">
                <h4>Required bench evidence</h4>
                <ol>
                  <li
                    v-for="item in l431BenchChecklist"
                    :key="item.id"
                    :class="`l431-check l431-check--${item.state}`"
                  >
                    <span class="l431-check__dot" aria-hidden="true" />
                    <div>
                      <strong>{{ item.label }}</strong>
                      <p>{{ item.detail }}</p>
                    </div>
                  </li>
                </ol>
              </section>
            </div>
            <p class="l431-bench-card__truth">
              Software bridge exists in the selected board adapter, but
              physical continuity, independent arm, and measured ON/OFF pulse
              evidence are still required. The reference GNC_STM command-only
              protocol is treated as a frame format, not as flight approval.
            </p>
          </article>
          <div class="evidence-list">
            <article
              v-for="kind in EVIDENCE_KINDS"
              :key="kind"
              class="evidence-row"
              :class="{
                pass:
                  evidenceByKind[kind]?.passed &&
                  evidenceByKind[kind]?.source === 'hardware' &&
                  !evidenceIsStale(evidenceByKind[kind]!),
                fail:
                  evidenceByKind[kind] &&
                  (!evidenceByKind[kind]?.passed ||
                    evidenceByKind[kind]?.source !== 'hardware'),
              }"
            >
              <div class="evidence-status">
                <Check
                  v-if="evidenceByKind[kind]?.passed"
                  :size="15"
                /><FlaskConical v-else :size="15" />
              </div>
              <div>
                <strong>{{ t(`hardwareWorkspace.evidence.${kind}`) }}</strong>
                <code>{{
                  evidenceByKind[kind]?.evidence_id ??
                  t("hardwareWorkspace.evidence.unavailable")
                }}</code>
              </div>
              <dl>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.source") }}</dt>
                  <dd>{{ evidenceByKind[kind]?.source ?? "—" }}</dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.producer") }}</dt>
                  <dd>
                    {{
                      evidenceByKind[kind]?.producer.implementation_id ?? "—"
                    }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.device") }}</dt>
                  <dd>
                    {{ evidenceByKind[kind]?.producer.device_identity ?? "—" }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.samples") }}</dt>
                  <dd>
                    {{ evidenceByKind[kind]?.producer.sample_count ?? "—" }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.probeChannels") }}</dt>
                  <dd>
                    {{
                      evidenceByKind[kind]?.probe_channel_ids.join(", ") ?? "—"
                    }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.version") }}</dt>
                  <dd>
                    {{ evidenceByKind[kind]?.configuration_version ?? "—" }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.evidence.measured") }}</dt>
                  <dd>{{ evidenceByKind[kind]?.measured_at ?? "—" }}</dd>
                </div>
              </dl>
              <span
                v-if="
                  evidenceByKind[kind] && evidenceIsStale(evidenceByKind[kind]!)
                "
                class="stale-stamp"
                >{{ t("hardwareWorkspace.evidence.stale") }}</span
              >
              <button
                v-if="kind !== 'hardware_preflight'"
                type="button"
                class="evidence-capture"
                :data-testid="`capture-evidence-${kind}`"
                :disabled="
                  !activeConfiguration ||
                  !currentProbePlan ||
                  isSigned ||
                  operation !== null
                "
                @click="store.captureEvidence(kind)"
              >
                <Loader2
                  v-if="operation === 'evidence'"
                  :size="12"
                  class="spin"
                />
                <FlaskConical v-else :size="12" />
                {{ t("hardwareWorkspace.actions.captureEvidence") }}
              </button>
            </article>
          </div>
        </section>

        <section
          v-else-if="mode === 'preflight'"
          class="mode-panel firmware-panel"
        >
          <header class="mode-heading">
            <div>
              <p class="section-kicker">
                {{ t("hardwareWorkspace.firmware.kicker") }}
              </p>
              <h2>{{ t("hardwareWorkspace.firmware.title") }}</h2>
            </div>
            <span :class="currentBuild ? 'success-stamp' : 'blocked-stamp'">{{
              currentBuild
                ? t("hardwareWorkspace.firmware.current")
                : t("hardwareWorkspace.firmware.unavailable")
            }}</span>
          </header>
          <aside
            class="preflight-disclosure"
            data-testid="hardware-preflight-disclosure"
          >
            <CircleAlert :size="17" aria-hidden="true" />
            <div>
              <strong>{{
                t("hardwareWorkspace.firmware.preflightTitle")
              }}</strong>
              <p>{{ t("hardwareWorkspace.firmware.preflightBody") }}</p>
              <code>artifact_role · hardware_preflight</code>
            </div>
          </aside>
          <div
            v-if="activeConfiguration?.build_result"
            class="build-identity"
            :class="{ stale: !currentBuild }"
          >
            <dl>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.auditId") }}</dt>
                <dd>{{ activeConfiguration.build_result.audit_id }}</dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.compiler") }}</dt>
                <dd>{{ activeConfiguration.build_result.compiler }}</dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.mcu") }}</dt>
                <dd>{{ activeConfiguration.build_result.mcu_profile }}</dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.materialization") }}</dt>
                <dd>
                  {{ activeConfiguration.build_result.materialization_hash }}
                </dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.artifactRole") }}</dt>
                <dd>{{ activeConfiguration.build_result.artifact_role }}</dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.artifact") }}</dt>
                <dd>{{ activeConfiguration.build_result.artifact_sha256 }}</dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.signature") }}</dt>
                <dd>
                  {{ activeConfiguration.build_result.artifact_signature_b64 }}
                </dd>
              </div>
              <div>
                <dt>{{ t("hardwareWorkspace.firmware.builtAt") }}</dt>
                <dd>{{ activeConfiguration.build_result.built_at }}</dd>
              </div>
            </dl>
            <p v-if="!currentBuild" class="stale-callout">
              {{ t("hardwareWorkspace.firmware.staleBuild") }}
            </p>
            <a
              v-else
              class="artifact-link"
              :href="currentBuild.artifact_url"
              :download="`${activeConfiguration.configuration_id}-v${activeConfiguration.version}.bin`"
            >
              <Download :size="13" />
              {{ t("hardwareWorkspace.firmware.downloadArtifact") }}
            </a>
          </div>
          <div v-else class="unavailable-capability">
            <FileCode2 :size="26" />
            <div>
              <strong>{{ t("hardwareWorkspace.firmware.noBuild") }}</strong>
              <p>{{ t("hardwareWorkspace.firmware.noBuildEndpoint") }}</p>
            </div>
          </div>
          <button
            type="button"
            class="primary-action"
            :disabled="!canBuildHardwarePreflight"
            data-testid="hardware-build"
            @click="store.buildConfiguration()"
          >
            <LockKeyhole :size="13" />
            {{ t("hardwareWorkspace.firmware.build") }}
          </button>
          <p class="action-reason">
            {{
              currentBuild
                ? t("hardwareWorkspace.firmware.buildComplete")
                : currentValidation?.ok
                  ? t("hardwareWorkspace.firmware.endpointMissing")
                  : t("hardwareWorkspace.firmware.validationRequired")
            }}
          </p>

          <fieldset
            class="preflight-safety"
            data-testid="hardware-preflight-safety"
            :disabled="operation !== null"
          >
            <legend>
              {{ t("hardwareWorkspace.preflightFlash.safetyTitle") }}
            </legend>
            <p class="preflight-safety__warning">
              <AlertTriangle :size="15" aria-hidden="true" />
              {{ t("hardwareWorkspace.preflightFlash.safetyDisclosure") }}
            </p>
            <label v-for="check in PREFLIGHT_SAFETY_CHECKS" :key="check">
              <input v-model="preflightSafety[check]" type="checkbox" />
              <span>{{
                t(`hardwareWorkspace.preflightFlash.safety.${check}`)
              }}</span>
            </label>
          </fieldset>
          <button
            type="button"
            class="primary-action"
            :disabled="!canFlashHardwarePreflight"
            data-testid="flash-hardware-preflight"
            @click="flashHardwarePreflight"
          >
            <Loader2
              v-if="operation === 'preflight'"
              :size="13"
              class="spin"
              aria-hidden="true"
            />
            <FileCode2 v-else :size="13" aria-hidden="true" />
            {{ t("hardwareWorkspace.preflightFlash.action") }}
          </button>
          <p class="action-reason">{{ hardwarePreflightFlashReason }}</p>

          <section
            class="live-preflight"
            :class="`live-preflight--${hardwarePreflightState}`"
            data-testid="live-board-preflight"
            aria-labelledby="live-board-preflight-title"
          >
            <header class="live-preflight__header">
              <div>
                <p class="section-kicker">
                  {{ t("hardwareWorkspace.livePreflight.kicker") }}
                </p>
                <h3 id="live-board-preflight-title">
                  {{ t("hardwareWorkspace.livePreflight.title") }}
                </h3>
              </div>
              <span
                class="live-preflight__state"
                :class="`live-preflight__state--${hardwarePreflightState}`"
                :role="
                  hardwarePreflightState === 'fail' ||
                  hardwarePreflightState === 'stale'
                    ? 'alert'
                    : 'status'
                "
                :aria-live="
                  hardwarePreflightState === 'fail' ||
                  hardwarePreflightState === 'stale'
                    ? 'assertive'
                    : 'polite'
                "
                data-testid="live-preflight-state"
              >
                {{
                  t(
                    `hardwareWorkspace.livePreflight.states.${hardwarePreflightState}`,
                  )
                }}
              </span>
            </header>

            <aside class="live-preflight__source-disclosure">
              <Unplug :size="16" aria-hidden="true" />
              <p>{{ t("hardwareWorkspace.livePreflight.sourceDisclosure") }}</p>
            </aside>

            <div
              v-if="!hardwarePreflightEvidence"
              class="live-preflight__empty"
              data-testid="live-preflight-unavailable"
            >
              <FlaskConical :size="22" aria-hidden="true" />
              <div>
                <strong>{{
                  t("hardwareWorkspace.livePreflight.notCaptured")
                }}</strong>
                <p>
                  {{ t("hardwareWorkspace.livePreflight.notCapturedBody") }}
                </p>
              </div>
            </div>

            <template v-else-if="hardwarePreflightPayload">
              <p
                v-if="hardwarePreflightIsStale"
                class="live-preflight__stale"
                data-testid="live-preflight-stale"
              >
                <AlertTriangle :size="15" aria-hidden="true" />
                {{ t("hardwareWorkspace.livePreflight.staleBody") }}
              </p>

              <dl class="live-preflight__identity">
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.source") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.measurement_source"
                      >{{ hardwarePreflightPayload.measurement_source }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.board") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.board_id"
                      >{{ hardwarePreflightPayload.board_id }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.processor") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      data-testid="live-preflight-processor"
                      :title="hardwarePreflightPayload.processor_identity"
                      >{{ hardwarePreflightPayload.processor_identity }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.sram") }}</dt>
                  <dd data-testid="live-preflight-sram">
                    {{
                      hardwarePreflightPayload.memory_self_test_passed
                        ? t("hardwareWorkspace.livePreflight.checkPassed")
                        : t("hardwareWorkspace.livePreflight.checkFailed")
                    }}
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ t("hardwareWorkspace.livePreflight.peripherals") }}
                  </dt>
                  <dd data-testid="live-preflight-peripherals">
                    {{
                      hardwarePreflightPayload.peripheral_bringup_status === 0
                        ? t("hardwareWorkspace.livePreflight.checkPassed")
                        : t("hardwareWorkspace.livePreflight.statusCode", {
                            code: hardwarePreflightPayload.peripheral_bringup_status,
                          })
                    }}
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ t("hardwareWorkspace.livePreflight.targetOverall") }}
                  </dt>
                  <dd data-testid="live-preflight-target-overall">
                    {{
                      t("hardwareWorkspace.livePreflight.statusCode", {
                        code: hardwarePreflightPayload.target_overall_status,
                      })
                    }}
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.report") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightEvidence.evidence_id"
                      >{{ hardwarePreflightEvidence.evidence_id }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.boot") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.boot_id"
                      >{{ hardwarePreflightPayload.boot_id }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.capturedAt") }}</dt>
                  <dd>{{ hardwarePreflightEvidence.measured_at }}</dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.buildAudit") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.build_audit_id"
                      >{{ hardwarePreflightPayload.build_audit_id }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.configHash") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.configuration_hash"
                      >{{
                        shortHash(hardwarePreflightPayload.configuration_hash)
                      }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ t("hardwareWorkspace.livePreflight.catalogHash") }}
                  </dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.catalog_snapshot_sha256"
                      >{{
                        shortHash(
                          hardwarePreflightPayload.catalog_snapshot_sha256,
                        )
                      }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ t("hardwareWorkspace.livePreflight.artifactHash") }}
                  </dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.artifact_sha256"
                      >{{
                        shortHash(hardwarePreflightPayload.artifact_sha256)
                      }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>{{ t("hardwareWorkspace.livePreflight.elfHash") }}</dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.elf_sha256"
                      >{{
                        shortHash(hardwarePreflightPayload.elf_sha256)
                      }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>
                    {{
                      t("hardwareWorkspace.livePreflight.materializationHash")
                    }}
                  </dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="hardwarePreflightPayload.materialization_hash"
                      >{{
                        shortHash(hardwarePreflightPayload.materialization_hash)
                      }}</code
                    >
                  </dd>
                </div>
                <div>
                  <dt>
                    {{
                      t("hardwareWorkspace.livePreflight.hardwareSourceHash")
                    }}
                  </dt>
                  <dd>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="
                        hardwarePreflightPayload.hardware_config_source_sha256
                      "
                      >{{
                        shortHash(
                          hardwarePreflightPayload.hardware_config_source_sha256,
                        )
                      }}</code
                    >
                  </dd>
                </div>
              </dl>

              <div class="live-preflight__devices">
                <article
                  v-for="device in hardwarePreflightPayload.devices"
                  :key="device.component_instance_id"
                  class="live-preflight-device"
                  :class="`live-preflight-device--${device.status}`"
                  :data-testid="`live-preflight-device-${device.component_instance_id}`"
                >
                  <div class="live-preflight-device__status">
                    <Check
                      v-if="device.status === 'ready'"
                      :size="15"
                      aria-hidden="true"
                    />
                    <AlertTriangle v-else :size="15" aria-hidden="true" />
                    <strong>{{
                      t(
                        `hardwareWorkspace.livePreflight.deviceStatus.${device.status}`,
                      )
                    }}</strong>
                  </div>
                  <div class="live-preflight-device__identity">
                    <strong
                      class="technical-identifier"
                      dir="ltr"
                      :title="device.component_instance_id"
                      >{{ device.component_instance_id }}</strong
                    >
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="device.device_identity ?? undefined"
                      >{{ device.device_identity ?? "—" }}</code
                    >
                    <small
                      class="technical-identifier"
                      dir="ltr"
                      :title="device.catalog_id"
                      >{{ device.catalog_id }}</small
                    >
                  </div>
                  <dl>
                    <div>
                      <dt>
                        {{ t("hardwareWorkspace.livePreflight.endpoint") }}
                      </dt>
                      <dd>
                        <code
                          class="technical-identifier"
                          dir="ltr"
                          :title="device.endpoint_id"
                          >{{ device.endpoint_id }}</code
                        >
                      </dd>
                    </div>
                    <div>
                      <dt>{{ t("hardwareWorkspace.livePreflight.driver") }}</dt>
                      <dd>
                        <code
                          class="technical-identifier"
                          dir="ltr"
                          :title="device.driver_id"
                          >{{ device.driver_id }}</code
                        >
                      </dd>
                    </div>
                    <div>
                      <dt>
                        {{ t("hardwareWorkspace.livePreflight.samples") }}
                      </dt>
                      <dd>{{ device.sample_count }}</dd>
                    </div>
                    <div>
                      <dt>
                        {{ t("hardwareWorkspace.livePreflight.attempts") }}
                      </dt>
                      <dd>{{ device.probe_attempt_count }}</dd>
                    </div>
                  </dl>
                  <p
                    v-if="device.status !== 'ready'"
                    class="live-preflight-device__fault"
                    data-testid="live-preflight-device-fault"
                  >
                    <span>{{
                      t("hardwareWorkspace.livePreflight.fault")
                    }}</span>
                    <code
                      class="technical-identifier"
                      dir="ltr"
                      :title="device.fault_code"
                      >{{ device.fault_code }}</code
                    >
                  </p>
                </article>
              </div>
            </template>

            <div class="live-preflight__capture">
              <button
                type="button"
                class="primary-action"
                :disabled="!canCaptureHardwarePreflight"
                data-testid="capture-live-hardware-preflight"
                @click="store.captureEvidence('hardware_preflight')"
              >
                <Loader2
                  v-if="operation === 'evidence'"
                  :size="13"
                  class="spin"
                  aria-hidden="true"
                />
                <RefreshCw v-else :size="13" aria-hidden="true" />
                {{ t("hardwareWorkspace.livePreflight.capture") }}
              </button>
              <p>{{ hardwarePreflightCaptureReason }}</p>
            </div>
          </section>
        </section>

        <section v-else class="mode-panel review-panel">
          <header class="mode-heading">
            <div>
              <p class="section-kicker">
                {{ t("hardwareWorkspace.review.kicker") }}
              </p>
              <h2>{{ t("hardwareWorkspace.review.title") }}</h2>
            </div>
            <span :class="isSigned ? 'success-stamp' : 'blocked-stamp'">{{
              isSigned
                ? t("hardwareWorkspace.review.signed")
                : t("hardwareWorkspace.review.unsigned")
            }}</span>
          </header>
          <div class="review-matrix">
            <div>
              <span>{{ t("hardwareWorkspace.review.validation") }}</span
              ><strong>{{
                currentValidation?.ok
                  ? t("hardwareWorkspace.status.attested")
                  : t("hardwareWorkspace.status.missing")
              }}</strong>
            </div>
            <div>
              <span>{{ t("hardwareWorkspace.review.build") }}</span
              ><strong>{{
                currentBuild
                  ? t("hardwareWorkspace.status.current")
                  : t("hardwareWorkspace.status.missing")
              }}</strong>
            </div>
            <div>
              <span>{{ t("hardwareWorkspace.review.evidence") }}</span
              ><strong
                >{{ currentEvidenceCount }} /
                {{ requiredEvidenceKinds.length }}</strong
              >
            </div>
            <div>
              <span>{{ t("hardwareWorkspace.review.signature") }}</span
              ><strong>{{
                shortHash(activeConfiguration?.signed_hash)
              }}</strong>
            </div>
          </div>
          <div class="review-findings">
            <h3>{{ t("hardwareWorkspace.review.findings") }}</h3>
            <p v-if="findingsByTarget.length === 0">
              {{ t("hardwareWorkspace.review.noFindings") }}
            </p>
            <section
              v-for="[target, targetFindings] in findingsByTarget"
              :key="target"
            >
              <button type="button" @click="focusFinding(targetFindings[0])">
                <Layers3 :size="12" /> {{ target }}
              </button>
              <ul>
                <li
                  v-for="finding in targetFindings"
                  :key="`${finding.code}:${finding.message}`"
                  :class="`severity-${finding.severity}`"
                >
                  <b>{{ finding.code }}</b> · {{ finding.message
                  }}<small v-if="finding.remediation">{{
                    finding.remediation
                  }}</small>
                  <label
                    v-if="finding.severity === 'warning'"
                    class="waiver-reason"
                  >
                    <span>{{
                      t("hardwareWorkspace.review.waiverReason")
                    }}</span>
                    <textarea
                      :value="waiverReasons[findingWaiverKey(finding)] ?? ''"
                      maxlength="500"
                      required
                      :placeholder="
                        t('hardwareWorkspace.review.waiverReasonPlaceholder')
                      "
                      :aria-label="
                        t('hardwareWorkspace.review.waiverReasonAria', {
                          code: finding.code,
                        })
                      "
                      @input="updateWaiverReason(finding, $event)"
                    />
                    <small>{{
                      t("hardwareWorkspace.review.waiverServerAttribution")
                    }}</small>
                  </label>
                </li>
              </ul>
            </section>
          </div>
          <div v-if="!isSigned" class="sign-request">
            <button
              type="button"
              class="primary-action"
              :disabled="!canRequestHardwareSign"
              data-testid="sign-hardware-configuration"
              @click="store.signConfiguration()"
            >
              <ShieldCheck :size="14" />
              {{ t("hardwareWorkspace.review.signConfiguration") }}
            </button>
            <ul v-if="!canRequestHardwareSign">
              <li v-if="!currentValidation?.ok">
                {{ t("hardwareWorkspace.review.requiresValidation") }}
              </li>
              <li v-if="!currentBuild">
                {{ t("hardwareWorkspace.review.requiresBuild") }}
              </li>
              <li v-if="currentEvidenceCount !== requiredEvidenceKinds.length">
                {{
                  t("hardwareWorkspace.review.requiresEvidence", {
                    current: currentEvidenceCount,
                    required: requiredEvidenceKinds.length,
                  })
                }}
              </li>
              <li
                v-if="!liveUpstreamMatchesActive || !liveCatalogMatchesActive"
              >
                {{ t("hardwareWorkspace.review.requiresRebind") }}
              </li>
            </ul>
            <p>{{ t("hardwareWorkspace.review.serverAuthority") }}</p>
          </div>
          <ApprovalGate
            v-else-if="approvalSnapshot"
            stage-id="hardware"
            :payload="approvalSnapshot"
            page-number="6"
            :summary="
              t('hardwareWorkspace.review.approvalSummary', {
                id: approvalSnapshot.configurationId,
                version: approvalSnapshot.version,
              })
            "
            :server-sign="signHardwareOnServer"
            :validator="validateHardwareSignOff"
          />
        </section>
      </main>

      <details
        class="rail inspector-rail"
        data-testid="hardware-inspector"
        open
      >
        <summary>
          <Clipboard :size="14" /> {{ t("hardwareWorkspace.inspector.title") }}
          <ChevronDown :size="13" />
        </summary>
        <div class="rail-body">
          <template v-if="selectedEdge">
            <p class="section-kicker">
              {{ t("hardwareWorkspace.inspector.selectedEdge") }}
            </p>
            <h2>{{ selectedEdge.edge_id }}</h2>
            <div class="comparison-grid">
              <span>{{ t("hardwareWorkspace.inspector.authored") }}</span
              ><span>{{ t("hardwareWorkspace.inspector.expected") }}</span
              ><span>{{ t("hardwareWorkspace.inspector.measured") }}</span>
              <code>{{ selectedEdge.bus_instance ?? "—" }}</code
              ><code>{{ selectedEdge.transport ?? "—" }}</code
              ><code>{{
                selectedEdgeEvidence
                  ? selectedEdgeEvidence.passed
                    ? "PASS"
                    : "FAIL"
                  : "—"
              }}</code>
              <code>{{ selectedEdge.address_or_node ?? "—" }}</code
              ><code>{{ selectedEdge.endpoint_id ?? "—" }}</code
              ><code>{{ selectedEdgeEvidence?.measured_at ?? "—" }}</code>
            </div>
            <p class="measurement-disclosure">
              {{
                selectedEdgeEvidence
                  ? `${selectedEdgeEvidence.source} · ${selectedEdgeEvidence.producer.implementation_id} · ${selectedEdgeEvidence.producer.device_identity}`
                  : t("hardwareWorkspace.inspector.noMeasurement")
              }}
            </p>
          </template>
          <template v-else-if="selectedInstance">
            <p class="section-kicker">
              {{ t("hardwareWorkspace.inspector.component") }}
            </p>
            <h2>{{ selectedInstance.instance_id }}</h2>
            <code class="catalog-ref">{{ selectedInstance.catalog_id }}</code>
            <div class="fact-row">
              <span>{{ t("hardwareWorkspace.inspector.role") }}</span>
              <code>{{ selectedInstance.role }}</code>
            </div>
            <ActuatorSizingAdvisory
              v-if="selectedInstance.role === 'fin-actuator'"
              :component="selectedCatalogComponent"
              :upstream-matches="liveUpstreamMatchesActive"
              :instance-id="selectedInstance.instance_id"
              :catalog-snapshot-sha256="catalog?.snapshot_sha256 ?? null"
            />
            <Ac160IntegrationPanel
              v-if="selectedCatalogComponent?.id === AC160_CATALOG_ID"
              :component="selectedCatalogComponent"
              :endpoint="selectedAc160Endpoint"
              :driver="selectedAc160Driver"
              :assignment="existingAssignment"
              :actuator-evidence="selectedAc160ActuatorEvidence"
            />
            <DronecanGpsIntegrationPanel
              v-if="selectedCatalogComponent?.id === DRONECAN_GPS_CATALOG_ID"
              :component="selectedCatalogComponent"
              :endpoint="selectedDronecanGpsEndpoint"
              :driver="selectedDronecanGpsDriver"
              :protocol="selectedDronecanGpsProtocol"
              :assignment="existingAssignment"
            />
            <label
              ><span>{{ t("hardwareWorkspace.inspector.redundancy") }}</span
              ><input
                v-model="redundancyGroup"
                :disabled="isSigned"
                :placeholder="t('hardwareWorkspace.inspector.none')"
            /></label>
            <button
              type="button"
              :disabled="isSigned || operation !== null"
              @click="saveInstance"
            >
              <Save :size="12" />
              {{ t("hardwareWorkspace.actions.saveInstance") }}
            </button>

            <div class="inspector-divider" />
            <h3>{{ t("hardwareWorkspace.inspector.assignment") }}</h3>
            <label
              ><span>{{ t("hardwareWorkspace.inspector.endpoint") }}</span
              ><select
                :value="assignmentDraft?.board_endpoint_id ?? ''"
                :disabled="isSigned || selectedAssignmentIsFixedOnboard"
                @change="onEndpointChange"
              >
                <option value="">
                  {{ t("hardwareWorkspace.inspector.chooseEndpoint") }}
                </option>
                <option
                  v-for="endpoint in compatibleEndpoints"
                  :key="endpoint.id"
                  :value="endpoint.id"
                  :disabled="
                    !endpointHasRuntimePath(
                      endpoint.id,
                      selectedInstance?.catalog_id ?? '',
                    )
                  "
                >
                  {{ endpoint.slot }} · {{ endpoint.transport }} ·
                  {{ endpoint.bus_instance }} · {{ endpoint.runtime_status }}
                </option>
              </select></label
            >
            <p
              v-if="availableCompatibleEndpoints.length === 0"
              class="availability-reason"
            >
              {{ t("hardwareWorkspace.inspector.noCompatibleEndpoint") }}
            </p>
            <template v-if="assignmentDraft">
              <div class="fact-row">
                <span>{{ t("hardwareWorkspace.inspector.transport") }}</span
                ><code>{{ assignmentDraft.transport }}</code>
              </div>
              <div class="fact-row">
                <span>{{ t("hardwareWorkspace.inspector.bus") }}</span
                ><code>{{ assignmentDraft.bus_instance }}</code>
              </div>
              <label
                ><span>{{ t("hardwareWorkspace.inspector.address") }}</span
                ><input
                  v-model="assignmentDraft.address_or_node"
                  :disabled="isSigned || selectedAssignmentIsFixedOnboard"
                  placeholder="0x68 / 12"
              /></label>
              <label
                ><span>{{ t("hardwareWorkspace.inspector.protocol") }}</span
                ><select
                  v-model="assignmentDraft.application_protocol_id"
                  :disabled="isSigned || selectedAssignmentIsFixedOnboard"
                >
                  <option :value="null">
                    {{ t("hardwareWorkspace.inspector.none") }}
                  </option>
                  <option
                    v-for="protocol in compatibleProtocols"
                    :key="protocol.id"
                    :value="protocol.id"
                  >
                    {{ protocol.display_name }}
                  </option>
                </select></label
              >
              <label
                ><span>{{ t("hardwareWorkspace.inspector.driver") }}</span
                ><select
                  :value="assignmentDraft.driver_id"
                  :disabled="
                    isSigned ||
                    selectedAssignmentIsFixedOnboard ||
                    operation !== null
                  "
                  data-testid="hardware-assignment-driver"
                  @change="onDriverChange"
                >
                  <option
                    v-for="driver in compatibleAssignmentDrivers"
                    :key="driver.id"
                    :value="driver.id"
                  >
                    {{ driver.token }} · {{ driver.runtime_status }}
                  </option>
                </select>
              </label>
              <div v-if="selectedAssignmentEndpoint" class="fact-row">
                <span>BSP</span
                ><code
                  >{{ selectedAssignmentEndpoint.source }}:{{
                    selectedAssignmentEndpoint.source_line
                  }}</code
                >
              </div>
              <div
                v-if="
                  selectedAssignmentEndpoint?.power_supply_voltage_v != null &&
                  selectedAssignmentEndpoint?.power_current_limit_a != null
                "
                class="fact-row"
                data-testid="hardware-endpoint-power-envelope"
              >
                <span>{{
                  t("hardwareWorkspace.inspector.powerEnvelope")
                }}</span>
                <code
                  >{{ selectedAssignmentEndpoint.power_supply_voltage_v }} V ·
                  {{ selectedAssignmentEndpoint.power_current_limit_a }} A ·
                  {{
                    t(
                      `hardwareWorkspace.inspector.powerLimitKind.${selectedAssignmentEndpoint.power_limit_kind}`,
                    )
                  }}</code
                >
                <small>{{
                  selectedAssignmentEndpoint.power_limit_source
                }}</small>
              </div>
              <label
                ><span>{{ t("hardwareWorkspace.inspector.powerRail") }}</span
                ><input
                  v-model="assignmentDraft.power_rail_id"
                  :disabled="isSigned"
                  placeholder="rail/…"
              /></label>
              <div class="fact-row">
                <span>{{ t("hardwareWorkspace.inspector.connector") }}</span>
                <code>{{
                  t("hardwareWorkspace.inspector.notCatalogued")
                }}</code>
              </div>
              <div class="fact-row">
                <span>{{ t("hardwareWorkspace.inspector.pins") }}</span>
                <code>{{
                  selectedAssignmentEndpoint?.pin_aliases.join(", ") ||
                  t("hardwareWorkspace.inspector.notCatalogued")
                }}</code>
              </div>
              <p class="measurement-disclosure">
                {{ t("hardwareWorkspace.inspector.catalogElectricalFacts") }}
              </p>
              <button
                type="button"
                :disabled="isSigned || operation !== null"
                @click="saveAssignment"
              >
                <Save :size="12" />
                {{ t("hardwareWorkspace.actions.saveAssignment") }}
              </button>
            </template>
            <button
              type="button"
              class="danger-action"
              :disabled="
                isSigned ||
                selectedAssignmentIsFixedOnboard ||
                operation !== null
              "
              @click="deleteSelectedInstance"
            >
              <Trash2 :size="12" />
              {{ t("hardwareWorkspace.actions.removeInstance") }}
            </button>
          </template>
          <template v-else-if="selectedNode">
            <p class="section-kicker">
              {{ t("hardwareWorkspace.inspector.node") }}
            </p>
            <h2>{{ selectedNode.label }}</h2>
            <code>{{ selectedNode.node_id }}</code>
          </template>
          <div v-else class="rail-empty">
            <Network :size="23" />
            <p>{{ t("hardwareWorkspace.inspector.empty") }}</p>
          </div>

          <div class="validation-rail">
            <header>
              <div>
                <p class="section-kicker">
                  {{ t("hardwareWorkspace.validation.kicker") }}
                </p>
                <h2>{{ t("hardwareWorkspace.validation.title") }}</h2>
              </div>
              <button
                type="button"
                :disabled="!activeConfiguration || operation !== null"
                @click="store.validateConfiguration()"
              >
                <RefreshCw :size="12" />
                {{ t("hardwareWorkspace.actions.validate") }}
              </button>
            </header>
            <div
              v-if="currentValidation"
              :class="
                currentValidation.ok ? 'validation-ok' : 'validation-failed'
              "
            >
              <ShieldCheck v-if="currentValidation.ok" :size="16" /><CircleAlert
                v-else
                :size="16"
              /><span>{{
                currentValidation.ok
                  ? t("hardwareWorkspace.validation.passed")
                  : t("hardwareWorkspace.validation.failed")
              }}</span
              ><code>{{ currentValidation.validated_at }}</code>
            </div>
            <p v-else class="rail-empty">
              {{ t("hardwareWorkspace.validation.notCurrent") }}
            </p>
            <button
              v-for="finding in findings"
              :key="`${finding.code}:${finding.field_path}`"
              type="button"
              class="finding-row"
              @click="focusFinding(finding)"
            >
              <b :class="`severity-${finding.severity}`">{{
                finding.severity
              }}</b
              ><span>{{ finding.code }} · {{ finding.message }}</span>
            </button>
          </div>
        </div>
      </details>
    </div>

    <span class="sr-only" role="status" aria-live="polite">
      {{ copiedValue ? t("hardwareWorkspace.actions.copied") : "" }}
    </span>
  </div>
</template>

<style scoped>
.hardware-workspace {
  --bench-bg: #070a0d;
  --bench-panel: #0d1216;
  --bench-panel-2: #131a1f;
  --bench-line: rgb(255 255 255 / 0.075);
  --bench-line-strong: rgb(255 255 255 / 0.13);
  --bench-cyan: #58c9e8;
  --bench-amber: #d7b97d;
  --bench-red: #ec7171;
  --bench-green: #6fc898;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1rem;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  padding-bottom: 2rem;
  color: var(--color-text-primary, #f7f8f8);
}

.hardware-workspace > *,
.identity-dossier {
  max-width: 100%;
  min-width: 0;
}

.identity-dossier {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--bench-line);
  border-radius: 18px;
  background:
    radial-gradient(
      circle at 88% -20%,
      rgb(79 184 214 / 0.085),
      transparent 28rem
    ),
    linear-gradient(120deg, rgb(18 24 28 / 0.98), rgb(8 11 14 / 0.98) 62%);
  box-shadow:
    0 22px 58px rgb(0 0 0 / 0.28),
    inset 0 1px rgb(255 255 255 / 0.045);
}

.identity-dossier::before {
  position: absolute;
  inset: 0 20% auto;
  height: 1px;
  background: linear-gradient(
    90deg,
    transparent,
    rgb(79 184 214 / 0.5),
    transparent
  );
  content: "";
  pointer-events: none;
}

.identity-title-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 1.5rem;
  padding: 1.35rem 1.45rem 1.15rem;
}

.identity-title-row > * {
  min-width: 0;
}

.section-kicker {
  margin: 0 0 0.35rem;
  color: var(--bench-cyan);
  font:
    600 0.7rem/1.2 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.13em;
  text-transform: uppercase;
}

h1 {
  margin: 0;
  font: 500 clamp(1.45rem, 2.3vw, 2rem)/1.05 var(--font-display-sans);
  letter-spacing: -0.026em;
}

h2,
h3 {
  margin: 0;
  font-family: var(--font-display-sans);
  font-weight: 520;
  letter-spacing: -0.012em;
}

.identity-subtitle {
  max-width: 42rem;
  margin: 0.5rem 0 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.85rem/1.5 var(--font-ui-sans);
}

.identity-actions {
  display: flex;
  align-items: flex-end;
  justify-content: flex-end;
  gap: 0.55rem;
  flex-wrap: wrap;
}

.identity-lifecycle-action {
  min-height: 2.35rem;
  padding: 0.55rem 0.75rem;
  border-color: var(--bench-line);
  background: rgb(255 255 255 / 0.02);
  color: var(--color-text-secondary, #c2c9d8);
}

.identity-lifecycle-action:hover:not(:disabled) {
  border-color: rgb(79 184 214 / 0.45);
  background: rgb(79 184 214 / 0.055);
  color: var(--color-text-primary, #f7f8f8);
}

.identity-lifecycle-action--danger:hover:not(:disabled) {
  border-color: rgb(236 113 113 / 0.5);
  color: var(--bench-red);
}

.configuration-selector {
  display: grid;
  gap: 0.35rem;
  min-width: min(18rem, 100%);
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.7rem/1.2 var(--font-ui-sans);
}

.purpose-control {
  display: grid;
  grid-template-columns: minmax(8rem, auto) minmax(20rem, 1fr);
  gap: 0.55rem 0.85rem;
  min-width: 0;
  margin: 0 1.45rem 1rem;
  padding: 0.7rem 0.8rem;
  border: 1px solid var(--bench-line);
  border-inline-start: 2px solid var(--bench-cyan);
  background: rgb(0 0 0 / 0.14);
}

.purpose-control legend {
  grid-row: 1 / span 2;
  align-self: center;
  padding: 0 0.35rem;
  color: var(--color-text-muted, #8f98a6);
  font: 650 0.68rem/1.25 var(--font-ui-sans);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.purpose-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.4rem;
  min-width: 0;
}

.purpose-option {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
  padding: 0.55rem 0.65rem;
  border: 1px solid var(--bench-line);
  border-radius: 8px;
  background: rgb(255 255 255 / 0.018);
  cursor: pointer;
}

.purpose-option:hover {
  border-color: rgb(88 201 232 / 0.36);
  background: rgb(88 201 232 / 0.045);
}

.purpose-option--active {
  border-color: rgb(88 201 232 / 0.48);
  background: rgb(88 201 232 / 0.07);
  box-shadow: inset 2px 0 var(--bench-cyan);
}

.purpose-option--active.purpose-option--preflight {
  border-color: rgb(215 185 125 / 0.5);
  background: rgb(215 185 125 / 0.075);
  box-shadow: inset 2px 0 var(--bench-amber);
}

.purpose-option input {
  accent-color: var(--bench-cyan);
}

.purpose-option > span {
  display: grid;
  gap: 0.12rem;
  min-width: 0;
}

.purpose-option strong {
  color: var(--color-text-primary, #f7f8f8);
  font: 650 0.75rem/1.3 var(--font-ui-sans);
}

.purpose-option small {
  color: var(--color-text-muted, #8f98a6);
  font: 0.67rem/1.35 var(--font-ui-sans);
}

.purpose-option code {
  color: var(--color-text-muted, #8f98a6);
  font:
    0.6rem/1.2 "JetBrains Mono",
    ui-monospace,
    monospace;
}

.purpose-control:disabled .purpose-option {
  cursor: default;
  opacity: 0.72;
}

.purpose-disclosure {
  display: flex;
  grid-column: 2;
  align-items: center;
  gap: 0.4rem;
  margin: 0;
  color: var(--bench-amber);
  font: 0.69rem/1.4 var(--font-ui-sans);
}

.purpose-disclosure b {
  margin-inline-start: auto;
  color: var(--color-text-secondary, #c2c9d8);
  font-weight: 650;
}

select,
input,
textarea {
  min-width: 0;
  border: 1px solid var(--bench-line-strong);
  border-radius: 9px;
  background: rgb(4 7 9 / 0.74);
  color: var(--color-text-primary, #f7f8f8);
  font: 0.8125rem/1.35 var(--font-ui-sans);
  box-shadow: inset 0 1px rgb(255 255 255 / 0.025);
}

select {
  padding: 0.62rem 2rem 0.62rem 0.7rem;
}

input,
textarea {
  padding: 0.62rem 0.7rem;
}

select:focus-visible,
input:focus-visible,
textarea:focus-visible,
button:focus-visible,
summary:focus-visible {
  outline: 2px solid var(--bench-cyan);
  outline-offset: 2px;
}

.mode-stamp,
.success-stamp,
.blocked-stamp,
.stale-stamp {
  display: inline-flex;
  align-items: center;
  min-height: 2.35rem;
  gap: 0.35rem;
  padding: 0.52rem 0.7rem;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 9px;
  background: rgb(79 184 214 / 0.055);
  color: var(--bench-cyan);
  font: 600 0.7rem/1 var(--font-ui-sans);
}

.blocked-stamp,
.stale-stamp {
  border-color: rgb(215 185 125 / 0.32);
  background: rgb(215 185 125 / 0.055);
  color: var(--bench-amber);
}

.success-stamp {
  border-color: rgb(111 200 152 / 0.32);
  background: rgb(111 200 152 / 0.055);
  color: var(--bench-green);
}

.provenance-chain {
  display: grid;
  grid-template-columns: repeat(3, minmax(8rem, 0.72fr)) minmax(18rem, 1.55fr);
  gap: 0.4rem;
  min-width: 0;
  padding: 0 1.45rem 1.35rem;
}

.identity-chip,
.identity-fact {
  position: relative;
  display: grid;
  min-width: 0;
  gap: 0.28rem;
  padding: 0.78rem 0.85rem;
  border: 1px solid rgb(255 255 255 / 0.055);
  border-radius: 11px;
  background: rgb(255 255 255 / 0.018);
  text-align: start;
  box-shadow: inset 0 1px rgb(255 255 255 / 0.02);
}

.identity-chip {
  cursor: copy;
}

.identity-chip:not(:last-of-type)::after {
  position: absolute;
  z-index: 2;
  inset-inline-end: -0.43rem;
  top: 50%;
  width: 0.4rem;
  height: 1px;
  background: rgb(79 184 214 / 0.35);
  content: "";
}

.identity-chip:disabled {
  cursor: default;
  opacity: 0.68;
}

.identity-chip.missing {
  border-color: rgb(215 185 125 / 0.15);
  background: rgb(215 185 125 / 0.025);
}

.identity-chip span,
.identity-fact span {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.7rem/1.25 var(--font-ui-sans);
}

.identity-chip code,
.identity-fact code {
  overflow: hidden;
  color: var(--color-text-primary, #f7f8f8);
  font:
    0.71rem/1.3 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.identity-chip b,
.identity-fact b {
  overflow: hidden;
  color: var(--color-text-muted, #8f98a6);
  font:
    500 0.65rem/1.25 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.identity-fact--hardware {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: stretch;
  border-color: rgb(190 149 84 / 0.18);
  background:
    linear-gradient(115deg, rgb(190 149 84 / 0.045), transparent 60%),
    rgb(255 255 255 / 0.018);
}

.hardware-provenance-meta {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.35rem;
}

.provenance-copy {
  display: grid;
  gap: 0.25rem;
  min-width: 5.5rem;
  padding: 0.45rem 0.55rem;
  border: 0;
  border-radius: 7px;
  background: rgb(0 0 0 / 0.18);
  text-align: start;
}

.provenance-copy:hover:not(:disabled) {
  background: rgb(79 184 214 / 0.06);
}

.state-banner {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 0 1.45rem 1.15rem;
  padding: 0.75rem 0.85rem;
  border-inline-start: 2px solid var(--bench-cyan);
  border-radius: 8px;
  background: rgb(88 201 232 / 0.05);
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.8125rem/1.5 var(--font-ui-sans);
}

.state-banner--conflict {
  border-color: var(--bench-amber);
  background: rgb(226 172 85 / 0.07);
  color: var(--bench-amber);
}

.state-banner--error {
  border-color: var(--bench-red);
  background: rgb(236 113 113 / 0.07);
  color: var(--bench-red);
}

.state-banner div {
  flex: 1;
}

.state-banner strong {
  display: block;
}

.state-banner p {
  margin: 0.15rem 0 0;
}

button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.42rem;
  border: 1px solid var(--bench-line);
  border-radius: 9px;
  background: rgb(12 18 22 / 0.82);
  color: var(--color-text-secondary, #c2c9d8);
  padding: 0.55rem 0.7rem;
  font: 560 0.8125rem/1.2 var(--font-ui-sans);
  cursor: pointer;
  transition:
    border-color 0.2s,
    background 0.2s,
    color 0.2s,
    transform 0.2s;
}

button:hover:not(:disabled) {
  border-color: rgb(79 184 214 / 0.45);
  background: rgb(79 184 214 / 0.055);
  color: var(--color-text-primary, #f7f8f8);
}

button:active:not(:disabled) {
  transform: translateY(1px);
}

button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.mode-tabs {
  position: relative;
  display: flex;
  gap: 0.35rem;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  overflow-x: auto;
  padding: 0.42rem;
  border: 1px solid var(--bench-line);
  border-radius: 14px;
  background:
    linear-gradient(180deg, rgb(255 255 255 / 0.025), transparent),
    rgb(8 12 15 / 0.9);
  box-shadow: inset 0 1px rgb(255 255 255 / 0.025);
}

.mode-tabs button {
  position: relative;
  flex: 0 0 auto;
  min-width: 9rem;
  justify-content: flex-start;
  border-color: transparent;
  padding: 0.7rem 0.85rem;
  background: transparent;
  color: var(--color-text-muted, #8f98a6);
}

.mode-tabs button:not(:last-child)::after {
  position: absolute;
  inset-inline-end: -0.36rem;
  top: 50%;
  width: 0.35rem;
  height: 1px;
  background: rgb(255 255 255 / 0.1);
  content: "";
}

.mode-tabs button.active {
  border-color: rgb(79 184 214 / 0.22);
  background: linear-gradient(
    135deg,
    rgb(79 184 214 / 0.105),
    rgb(79 184 214 / 0.035)
  );
  color: var(--color-text-primary, #f7f8f8);
  box-shadow:
    inset 0 1px rgb(255 255 255 / 0.05),
    0 8px 22px rgb(0 0 0 / 0.22);
}

.mode-tabs button.active svg {
  color: var(--bench-cyan);
}

.mode-step {
  color: var(--color-text-muted, #8f98a6);
  font:
    600 0.61rem/1 "JetBrains Mono",
    ui-monospace,
    monospace;
}

.mode-tabs button.active .mode-step {
  color: var(--bench-cyan);
}

.workspace-grid {
  display: grid;
  grid-template-columns:
    minmax(13.5rem, 15.5rem)
    minmax(36rem, 1fr)
    minmax(15rem, 17.5rem);
  align-items: start;
  gap: 1rem;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  background: transparent;
}

.workspace-main,
.rail {
  min-width: 0;
}

.workspace-main {
  min-height: 38rem;
}

.rail {
  height: 100%;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.052);
  border-radius: 14px;
  background:
    linear-gradient(155deg, rgb(255 255 255 / 0.018), transparent 34%),
    rgb(10 14 17 / 0.72);
  box-shadow: inset 0 1px rgb(255 255 255 / 0.025);
}

.rail > summary {
  display: none;
}

.rail-body {
  min-height: 38rem;
  padding: 0.85rem;
}

.rail-body section + section {
  margin-top: 1rem;
}

.rail h2 {
  color: var(--color-text-primary, #f7f8f8);
  font-size: 0.92rem;
}

.rail label {
  display: grid;
  gap: 0.4rem;
  margin-top: 0.8rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 560 0.72rem/1.25 var(--font-ui-sans);
}

.rail label select,
.rail label input {
  width: 100%;
}

.rail-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.65rem;
  min-height: 7rem;
  padding: 1rem;
  color: var(--color-text-muted, #8f98a6);
  font: 0.8125rem/1.55 var(--font-ui-sans);
  text-align: center;
}

.rail-empty svg {
  flex: 0 0 auto;
  color: var(--bench-cyan);
  opacity: 0.72;
}

.availability-reason,
.action-reason,
.measurement-disclosure {
  margin: 0.55rem 0 0;
  color: var(--bench-amber);
  font: 0.8125rem/1.55 var(--font-ui-sans);
}

.board-select,
.create-block {
  padding: 0.85rem;
  border: 1px solid rgb(255 255 255 / 0.04);
  border-radius: 10px;
  background: rgb(0 0 0 / 0.1);
}

.board-variant-editor {
  display: grid;
  gap: 0.55rem;
  margin-top: 0.75rem;
  padding: 0.7rem;
  border: 1px solid rgb(82 196 224 / 0.2);
  border-radius: 8px;
  background: rgb(82 196 224 / 0.035);
}

.board-variant-editor label {
  margin-top: 0;
}

.variant-authority-note,
.external-device-independence {
  margin: 0;
  color: var(--color-text-muted, #8f98a6);
  font: 0.72rem/1.45 var(--font-ui-sans);
}

.variant-internal-devices {
  display: grid;
  gap: 0.3rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--bench-line);
}

.variant-internal-devices strong {
  color: var(--color-text-secondary, #c2c9d8);
  font: 600 0.72rem/1.3 var(--font-ui-sans);
}

.variant-internal-devices code {
  color: var(--bench-cyan);
  font-size: 0.68rem;
  overflow-wrap: anywhere;
}

.selected-board-disclosure {
  display: grid;
  gap: 0.65rem;
  margin-top: 0.85rem;
  padding-top: 0.8rem;
  border-top: 1px solid var(--bench-line);
}

.selected-board-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.7rem;
}

.selected-board-heading > div {
  display: grid;
  gap: 0.18rem;
  min-width: 0;
}

.selected-board-heading span,
.selected-board-facts dt,
.selected-board-sources > span {
  color: var(--color-text-muted, #8f98a6);
  font: 0.72rem/1.4 var(--font-ui-sans);
}

.selected-board-heading strong {
  overflow: hidden;
  color: var(--color-text-primary, #f7f8f8);
  font: 600 0.82rem/1.35 var(--font-ui-sans);
  text-overflow: ellipsis;
}

.board-runtime-status {
  display: grid;
  flex: 0 0 auto;
  gap: 0.15rem;
  padding: 0.22rem 0.38rem;
  border: 1px solid var(--bench-line);
  border-radius: 5px;
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.65rem/1.2 var(--font-ui-sans);
  text-align: end;
}

.board-runtime-status code {
  color: currentColor;
  font:
    0.58rem/1.15 "JetBrains Mono",
    ui-monospace,
    monospace;
  opacity: 0.74;
  text-transform: uppercase;
}

.board-runtime-status--available {
  border-color: rgb(79 184 214 / 0.4);
  background: rgb(79 184 214 / 0.07);
  color: var(--bench-cyan);
}

.board-runtime-status--unavailable,
.board-runtime-status--disabled {
  border-color: rgb(226 172 85 / 0.4);
  background: rgb(226 172 85 / 0.07);
  color: var(--bench-amber);
}

.selected-board-id {
  overflow: hidden;
  color: var(--bench-cyan);
  font-size: 0.68rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.selected-board-facts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.4rem;
  margin: 0;
}

.selected-board-facts > div {
  min-width: 0;
  padding: 0.42rem 0.48rem;
  border: 1px solid rgb(255 255 255 / 0.045);
  border-radius: 7px;
  background: rgb(0 0 0 / 0.12);
}

.selected-board-facts dt,
.selected-board-facts dd {
  margin: 0;
}

.selected-board-facts dd {
  display: grid;
  gap: 0.12rem;
  margin-top: 0.2rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.72rem/1.4 var(--font-ui-sans);
}

.selected-board-facts dd code {
  overflow: hidden;
  color: var(--color-text-muted, #8f98a6);
  font:
    0.6rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
}

.selected-board-sources {
  display: grid;
  gap: 0.45rem;
  padding-top: 0.1rem;
}

.board-truth-boundary {
  display: grid;
  gap: 0.45rem;
  padding-block: 0.15rem;
}

.truth-band {
  display: grid;
  gap: 0.32rem;
  padding: 0.58rem 0.62rem;
  border: 1px solid rgb(255 255 255 / 0.055);
  border-inline-start: 2px solid var(--bench-cyan);
  background: rgb(79 184 214 / 0.035);
}

.truth-band-kicker,
.truth-band > div > span,
.runtime-truth-row > span,
.hil-attestation span {
  color: var(--color-text-muted, #8f98a6);
  font: 0.68rem/1.4 var(--font-ui-sans);
}

.truth-band-kicker {
  font-size: 0.62rem;
  letter-spacing: 0.07em;
  text-transform: uppercase;
}

.truth-band > strong {
  color: var(--color-text-primary, #f7f8f8);
  font: 600 0.76rem/1.35 var(--font-ui-sans);
}

.truth-band p {
  margin: 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.7rem/1.45 var(--font-ui-sans);
}

.truth-band code,
.truth-band > div > code {
  color: var(--color-text-muted, #8f98a6);
  font:
    0.59rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
  overflow-wrap: anywhere;
}

.runtime-truth-row,
.truth-band--workflow > div {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.12rem 0.5rem;
  align-items: baseline;
}

.runtime-truth-row code,
.truth-band--workflow > div code {
  grid-column: 1 / -1;
}

.runtime-truth-row strong,
.truth-band--workflow strong {
  color: var(--color-text-secondary, #c2c9d8);
  font: 600 0.68rem/1.4 var(--font-ui-sans);
  text-align: end;
}

.hil-attestation {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.48rem;
  margin-top: 0.12rem;
  padding: 0.52rem;
  border: 1px solid rgb(226 172 85 / 0.4);
  background: rgb(226 172 85 / 0.08);
  color: var(--bench-amber);
}

.hil-attestation > div {
  display: grid;
  gap: 0.1rem;
}

.hil-attestation strong {
  color: var(--bench-amber);
  font: 700 0.72rem/1.35 var(--font-ui-sans);
}

.hil-attestation p {
  color: #d8c196;
}

.hil-attestation--verified {
  border-color: rgb(88 201 149 / 0.36);
  background: rgb(88 201 149 / 0.07);
  color: var(--bench-green);
}

.hil-attestation--verified strong {
  color: var(--bench-green);
}

.hil-attestation--verified p {
  color: var(--color-text-secondary, #c2c9d8);
}

.truth-band--workflow {
  border-inline-start-color: var(--bench-line-strong);
  background: rgb(255 255 255 / 0.018);
}

.selected-board-source {
  display: grid;
  gap: 0.18rem;
}

.selected-board-source > span {
  color: var(--color-text-muted, #8f98a6);
  font: 0.64rem/1.35 var(--font-ui-sans);
}

.selected-board-source > div {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 0.28rem;
}

.selected-board-source code {
  min-width: 0;
  color: var(--color-text-secondary, #c2c9d8);
  font:
    0.61rem/1.45 "JetBrains Mono",
    ui-monospace,
    monospace;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.source-copy {
  display: grid;
  width: 1.65rem;
  height: 1.65rem;
  place-items: center;
  border: 1px solid var(--bench-line);
  border-radius: 4px;
  background: rgb(0 0 0 / 0.14);
  color: var(--color-text-muted, #8f98a6);
}

.source-copy:hover,
.source-copy:focus-visible {
  border-color: rgb(79 184 214 / 0.5);
  color: var(--bench-cyan);
  outline: none;
}

.source-copy--copied {
  border-color: rgb(88 201 149 / 0.36);
  color: var(--bench-green);
}

.create-block {
  position: relative;
  overflow: hidden;
  border-color: rgb(190 149 84 / 0.15);
  background:
    linear-gradient(140deg, rgb(190 149 84 / 0.055), transparent 55%),
    rgb(0 0 0 / 0.14);
}

.create-block::before {
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: linear-gradient(
    180deg,
    transparent,
    var(--bench-amber),
    transparent
  );
  content: "";
}

.create-block p,
.migration-report p {
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.8125rem/1.55 var(--font-ui-sans);
}

.create-block ul,
.sign-request ul {
  margin: 0.75rem 0;
  padding-inline-start: 1.1rem;
  color: var(--bench-amber);
  font: 0.8125rem/1.5 var(--font-ui-sans);
}

.primary-action {
  width: 100%;
  border-color: rgb(79 184 214 / 0.38);
  background: linear-gradient(
    135deg,
    rgb(79 184 214 / 0.12),
    rgb(79 184 214 / 0.045)
  );
  color: var(--bench-cyan);
}

.migration-report {
  margin-top: 1rem;
  padding-top: 0.8rem;
  border-top: 1px solid var(--bench-line);
  font-size: 0.8125rem;
}

.migration-report summary {
  cursor: pointer;
  color: var(--color-text-secondary, #c2c9d8);
}

.migration-report ul {
  max-height: 12rem;
  overflow: auto;
  padding-inline-start: 1rem;
}

.gap-row {
  color: var(--bench-amber);
}

.catalog-scope-note {
  margin: 1rem 0 0;
  color: var(--color-text-muted, #8f98a6);
  font: 0.75rem/1.5 var(--font-ui-sans);
}

.catalog-search {
  margin-block: 1rem 0.7rem !important;
}

.category-list {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.4rem;
}

.category-list button {
  display: grid;
  grid-template-columns: 1fr auto;
  justify-content: initial;
  min-height: 2.5rem;
  padding: 0.55rem 0.65rem;
  text-align: start;
}

.category-list button small {
  grid-column: 1 / -1;
  color: var(--bench-amber);
  font-size: 0.7rem;
  line-height: 1.4;
}

.category-list button.active {
  border-color: rgb(79 184 214 / 0.38);
  background: rgb(79 184 214 / 0.075);
  color: var(--bench-cyan);
}

.category-list button.unavailable {
  border-inline-start: 2px solid var(--bench-amber);
}

.catalog-items {
  display: grid;
  gap: 0.45rem;
  margin-top: 0.8rem;
}

.catalog-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.7rem;
  padding: 0.78rem;
  border: 1px solid rgb(255 255 255 / 0.05);
  border-radius: 10px;
  background: rgb(0 0 0 / 0.12);
}

.catalog-item--unavailable {
  border-inline-start: 2px solid rgb(230 184 86 / 0.7);
  background: rgb(230 184 86 / 0.035);
}

.catalog-item div {
  min-width: 0;
}

.catalog-item strong,
.catalog-item code,
.catalog-item span,
.catalog-item small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
}

.catalog-item strong {
  color: var(--color-text-primary, #f7f8f8);
  font: 560 0.82rem/1.35 var(--font-ui-sans);
}

.catalog-item code {
  margin-top: 0.3rem;
  color: var(--bench-cyan);
  font:
    0.66rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
  white-space: nowrap;
}

.catalog-item span {
  margin-top: 0.3rem;
  color: var(--color-text-muted, #8f98a6);
  font: 0.8125rem/1.45 var(--font-ui-sans);
  white-space: normal;
}

.catalog-item small {
  margin-top: 0.3rem;
  color: var(--bench-amber);
  font: 0.75rem/1.4 var(--font-ui-sans);
  white-space: normal;
}

.catalog-item .catalog-item__availability {
  margin-top: 0.55rem;
  padding-top: 0.45rem;
  border-top: 1px solid rgb(230 184 86 / 0.16);
  overflow: visible;
  text-overflow: initial;
}

.power-authoring {
  display: grid;
  gap: 0.7rem;
}

.power-authoring > p {
  margin: 0;
  color: var(--color-text-muted, #8f98a6);
  font: 0.75rem/1.5 var(--font-ui-sans);
}

.power-draft,
.power-rail-row,
.power-known-loads {
  display: grid;
  gap: 0.45rem;
}

.power-draft select,
.power-draft input,
.power-draft button,
.power-rail-row select {
  width: 100%;
}

.power-rail-row {
  padding: 0.65rem;
  border: 1px solid var(--bench-line);
  border-radius: 8px;
  background: rgb(0 0 0 / 0.1);
}

.power-rail-row code {
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.68rem;
  overflow-wrap: anywhere;
}

.power-known-load > small {
  color: var(--color-text-muted, #8f98a6);
  font: 0.68rem/1.4 var(--font-ui-sans);
}

.power-known-loads > summary {
  cursor: pointer;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.72rem/1.4 var(--font-ui-sans);
}

.power-rail-row label {
  margin-top: 0;
}

.projection-actions {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  margin-bottom: 0.85rem;
  padding: 0.9rem 1rem;
  border: 1px solid var(--bench-line);
  border-radius: 14px;
  background:
    linear-gradient(135deg, rgb(255 255 255 / 0.025), transparent),
    var(--bench-panel);
  box-shadow: inset 0 1px rgb(255 255 255 / 0.025);
}
.projection-actions > div {
  flex: 1;
}
.projection-actions strong {
  font-size: 0.86rem;
}
.assemble-live-plan {
  display: grid;
  gap: 0.8rem;
  margin-bottom: 0.85rem;
  padding: 1rem;
  border: 1px solid rgb(88 201 232 / 0.18);
  border-radius: 14px;
  background:
    radial-gradient(circle at 95% 0%, rgb(88 201 232 / 0.08), transparent 16rem),
    rgb(6 14 19 / 0.62);
}
.assemble-live-plan header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
}
.assemble-live-plan h2 {
  font-size: 0.98rem;
}
.assemble-live-plan header code {
  max-width: 11rem;
  overflow: hidden;
  color: var(--bench-cyan);
  font:
    0.72rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.assemble-live-plan__summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
}
.assemble-live-plan__summary > div {
  display: grid;
  gap: 0.25rem;
  padding: 0.72rem 0.8rem;
  border: 1px solid var(--bench-line);
  border-radius: 10px;
  background: rgb(0 0 0 / 0.18);
}
.assemble-live-plan__summary span,
.assemble-probe-list__entry span {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.68rem/1.4 var(--font-ui-sans);
}
.assemble-live-plan__summary strong {
  color: var(--bench-cyan);
  font:
    0.86rem "JetBrains Mono",
    ui-monospace,
    monospace;
}
.assemble-probe-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
  gap: 0.5rem;
}
.assemble-probe-list__entry {
  display: grid;
  gap: 0.24rem;
  min-width: 0;
  padding: 0.72rem 0.8rem;
  border: 1px solid var(--bench-line);
  border-inline-start: 3px solid var(--bench-cyan);
  border-radius: 10px;
  background: rgb(0 0 0 / 0.16);
}
.assemble-probe-list__entry--deferred {
  border-inline-start-color: var(--bench-amber);
}
.assemble-probe-list__entry--prohibited {
  border-inline-start-color: #ff6b6b;
}
.assemble-probe-list__entry strong,
.assemble-probe-list__entry code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.assemble-probe-list__entry code {
  color: var(--color-text-secondary, #c2c9d8);
  font:
    0.68rem "JetBrains Mono",
    ui-monospace,
    monospace;
}
.assemble-live-readings {
  display: grid;
  gap: 0.7rem;
  padding: 0.85rem;
  border: 1px solid rgb(88 201 232 / 0.18);
  border-radius: 12px;
  background: rgb(0 0 0 / 0.14);
}
.assemble-live-readings--pass {
  border-color: rgb(68 208 123 / 0.38);
}
.assemble-live-readings--fail,
.assemble-live-readings--fail {
  border-color: rgb(255 107 107 / 0.42);
}
.assemble-live-readings--mismatch {
  border-color: rgb(230 184 86 / 0.36);
}
.assemble-live-readings header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
}
.assemble-live-readings header h3 {
  margin: 0.1rem 0 0;
  color: var(--color-text-primary, #f7f8f8);
  font: 650 0.92rem/1.2 var(--font-ui-sans);
}
.assemble-live-readings__live-badge {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.34rem 0.55rem;
  border: 1px solid rgb(68 208 123 / 0.35);
  border-radius: 999px;
  color: #7dffac;
  background: rgb(68 208 123 / 0.08);
  font:
    0.68rem "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  white-space: nowrap;
}
.assemble-live-readings__pulse {
  width: 0.52rem;
  height: 0.52rem;
  border-radius: 999px;
  background: #44d07b;
  box-shadow: 0 0 0 0 rgb(68 208 123 / 0.62);
  animation: live-pulse 1.2s ease-out infinite;
}
.assemble-live-readings__mismatch {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin: 0;
  padding: 0.55rem 0.65rem;
  border: 1px solid rgb(230 184 86 / 0.35);
  border-radius: 9px;
  color: var(--bench-amber);
  background: rgb(230 184 86 / 0.07);
  font: 0.75rem/1.45 var(--font-ui-sans);
}

@keyframes live-pulse {
  0% {
    box-shadow: 0 0 0 0 rgb(68 208 123 / 0.62);
  }
  80%,
  100% {
    box-shadow: 0 0 0 0.52rem rgb(68 208 123 / 0);
  }
}
.assemble-live-readings__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  align-items: center;
  color: var(--color-text-muted, #8f98a6);
  font:
    0.68rem "JetBrains Mono",
    ui-monospace,
    monospace;
}
.assemble-live-readings__meta span {
  color: var(--bench-cyan);
  text-transform: uppercase;
  letter-spacing: 0.12em;
}
.assemble-live-readings__devices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: 0.55rem;
}
.assemble-live-device {
  display: grid;
  gap: 0.5rem;
  padding: 0.72rem 0.8rem;
  border: 1px solid var(--bench-line);
  border-radius: 10px;
  background: rgb(2 10 14 / 0.7);
}
.assemble-live-device strong {
  overflow: hidden;
  color: var(--color-text-primary, #f7f8f8);
  font:
    0.76rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.assemble-live-device dl {
  display: grid;
  gap: 0.35rem;
  margin: 0;
}
.assemble-live-device dl > div {
  display: flex;
  justify-content: space-between;
  gap: 0.7rem;
}
.assemble-live-device dt {
  color: var(--color-text-muted, #8f98a6);
  font: 0.68rem/1.35 var(--font-ui-sans);
}
.assemble-live-device dd {
  margin: 0;
  color: var(--bench-cyan);
  font:
    0.68rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-align: end;
}
.instance-ledger {
  overflow: hidden;
  margin-top: 0.9rem;
  border: 1px solid var(--bench-line);
  border-radius: 14px;
  background:
    linear-gradient(155deg, rgb(255 255 255 / 0.02), transparent 30%),
    var(--bench-panel);
  box-shadow:
    0 18px 42px rgb(0 0 0 / 0.2),
    inset 0 1px rgb(255 255 255 / 0.025);
}
.instance-ledger header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 1rem 1.1rem;
  border-bottom: 1px solid var(--bench-line);
}
.instance-ledger h2 {
  font-size: 0.95rem;
}
.instance-ledger header > span {
  color: var(--bench-cyan);
  font:
    0.72rem "JetBrains Mono",
    ui-monospace,
    monospace;
}
.instance-ledger > button {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  width: 100%;
  border-width: 0 0 1px;
  border-radius: 0;
  padding: 0.82rem 1rem;
  background: transparent;
  text-align: start;
}
.instance-ledger > button span {
  display: grid;
  gap: 0.2rem;
}
.instance-ledger > button small {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.7rem;
}
.instance-ledger > button code {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.68rem;
}
.instance-ledger > button.active {
  box-shadow: inset 2px 0 var(--bench-cyan);
  background: rgb(88 201 232 / 0.05);
}
.mode-panel {
  min-height: 36rem;
  border: 1px solid var(--bench-line);
  border-radius: 16px;
  background:
    radial-gradient(
      circle at 90% -10%,
      rgb(79 184 214 / 0.055),
      transparent 24rem
    ),
    linear-gradient(150deg, rgb(255 255 255 / 0.02), transparent 38%),
    var(--bench-panel);
  padding: 1.35rem;
  box-shadow:
    0 24px 58px rgb(0 0 0 / 0.27),
    inset 0 1px rgb(255 255 255 / 0.03);
}
.mode-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding-bottom: 1.1rem;
  border-bottom: 1px solid var(--bench-line);
}
.mode-heading h2 {
  font-size: 1.2rem;
}
.mode-intro {
  max-width: 54rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.83rem/1.65 var(--font-ui-sans);
}
.probe-plan-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.45rem;
  margin-block: 1rem;
  padding: 0.45rem;
  border: 1px solid rgb(88 201 232 / 0.2);
  border-radius: 12px;
  background: rgb(88 201 232 / 0.035);
}
.probe-plan-strip > div {
  display: grid;
  gap: 0.3rem;
  min-width: 0;
  padding: 0.75rem 0.8rem;
  border-radius: 8px;
  background: rgb(0 0 0 / 0.16);
}
.probe-plan-strip span {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.7rem var(--font-ui-sans);
}
.probe-plan-strip strong,
.probe-plan-strip code {
  overflow: hidden;
  color: var(--bench-cyan);
  font:
    0.72rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.probe-plan-unavailable {
  margin-block: 1rem;
  padding: 0.8rem 0.9rem;
  border-inline-start: 2px solid var(--bench-amber);
  border-radius: 8px;
  background: rgb(215 185 125 / 0.045);
  color: var(--bench-amber);
  font: 0.8125rem/1.5 var(--font-ui-sans);
}
.l431-bench-card {
  display: grid;
  gap: 1rem;
  margin-block: 1rem;
  border: 1px solid rgb(88 201 232 / 0.28);
  border-radius: 16px;
  background:
    linear-gradient(135deg, rgb(88 201 232 / 0.075), transparent 36%),
    rgb(4 8 10 / 0.55);
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 0.025);
  padding: 1rem;
}
.l431-bench-card__header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 1rem;
  align-items: start;
}
.l431-bench-card__header h3 {
  margin: 0.12rem 0 0.35rem;
  color: var(--color-text-primary, #f4f8fb);
  font: 700 1rem/1.25 var(--font-ui-sans);
}
.l431-bench-card__header p:not(.section-kicker),
.l431-bench-card__truth,
.l431-bench-checks p {
  margin: 0;
  color: var(--color-text-muted, #a8b2c0);
  font: 0.82rem/1.55 var(--font-ui-sans);
}
.l431-bench-card__status {
  border: 1px solid rgb(215 185 125 / 0.42);
  border-radius: 999px;
  background: rgb(215 185 125 / 0.06);
  padding: 0.42rem 0.62rem;
  color: var(--bench-amber);
  font: 650 0.72rem/1 var(--font-ui-sans);
  white-space: nowrap;
}
.l431-path-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  overflow: hidden;
  border: 1px solid var(--bench-line);
  border-radius: 12px;
  background: rgb(0 0 0 / 0.2);
}
.l431-path-step {
  position: relative;
  display: grid;
  gap: 0.34rem;
  min-height: 4.6rem;
  padding: 0.72rem;
  border-inline-end: 1px solid var(--bench-line);
}
.l431-path-step:last-child {
  border-inline-end: 0;
}
.l431-path-step::before {
  content: "";
  width: 0.48rem;
  height: 0.48rem;
  border-radius: 999px;
  background: var(--bench-amber);
  box-shadow: 0 0 0 4px rgb(215 185 125 / 0.12);
}
.l431-path-step--ready::before {
  background: var(--bench-green);
  box-shadow: 0 0 0 4px rgb(111 200 152 / 0.14);
}
.l431-path-step--blocked::before {
  background: var(--bench-red);
  box-shadow: 0 0 0 4px rgb(236 113 113 / 0.14);
}
.l431-path-step span {
  color: var(--color-text-muted, #9ba7b5);
  font: 650 0.72rem/1.25 var(--font-ui-sans);
}
.l431-path-step strong {
  overflow-wrap: anywhere;
  color: var(--color-text-primary, #eef7fb);
  font:
    0.72rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
}
.l431-bench-card__body {
  display: grid;
  grid-template-columns: minmax(15rem, 0.9fr) minmax(18rem, 1.1fr);
  gap: 1rem;
}
.l431-probe-summary,
.l431-bench-checks {
  border: 1px solid var(--bench-line);
  border-radius: 12px;
  background: rgb(0 0 0 / 0.16);
  padding: 0.9rem;
}
.l431-probe-summary h4,
.l431-bench-checks h4 {
  margin: 0 0 0.75rem;
  color: var(--color-text-primary, #eef7fb);
  font: 700 0.85rem/1.25 var(--font-ui-sans);
}
.l431-probe-summary dl {
  display: grid;
  gap: 0.55rem;
  margin: 0;
}
.l431-probe-summary div {
  display: grid;
  grid-template-columns: minmax(7rem, 0.7fr) minmax(0, 1fr);
  gap: 0.7rem;
}
.l431-probe-summary dt {
  color: var(--color-text-muted, #9ba7b5);
  font: 650 0.72rem var(--font-ui-sans);
}
.l431-probe-summary dd {
  overflow-wrap: anywhere;
  margin: 0;
  color: var(--bench-cyan);
  font:
    0.72rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
}
.l431-bench-checks ol {
  display: grid;
  gap: 0.58rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.l431-check {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.65rem;
  align-items: start;
}
.l431-check__dot {
  width: 0.56rem;
  height: 0.56rem;
  margin-top: 0.26rem;
  border-radius: 999px;
  background: var(--bench-amber);
}
.l431-check--ready .l431-check__dot {
  background: var(--bench-green);
}
.l431-check--blocked .l431-check__dot {
  background: var(--bench-red);
}
.l431-check strong {
  display: block;
  color: var(--color-text-primary, #eef7fb);
  font: 650 0.78rem/1.25 var(--font-ui-sans);
}
.l431-bench-card__truth {
  border-inline-start: 2px solid var(--bench-amber);
  padding-inline-start: 0.8rem;
}
.evidence-list {
  display: grid;
  gap: 0.5rem;
  background: transparent;
}
.evidence-row {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(9rem, 0.7fr) minmax(18rem, 1.4fr) auto;
  align-items: center;
  gap: 0.9rem;
  padding: 0.9rem;
  border: 1px solid var(--bench-line);
  border-radius: 11px;
  background: rgb(4 8 10 / 0.36);
  border-inline-start: 3px solid var(--bench-amber);
}
.evidence-row.pass {
  border-inline-start-color: var(--bench-green);
}
.evidence-row.fail {
  border-inline-start-color: var(--bench-red);
}
.evidence-status {
  display: grid;
  place-items: center;
  width: 1.8rem;
  height: 1.8rem;
  border: 1px solid var(--bench-line-strong);
  border-radius: 8px;
  color: var(--bench-amber);
}
.evidence-row strong,
.evidence-row code {
  display: block;
}
.evidence-row strong {
  font-size: 0.8125rem;
}
.evidence-row code {
  margin-top: 0.2rem;
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.67rem;
}
.evidence-row dl {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 0.4rem;
  margin: 0;
}
.evidence-row dl div {
  min-width: 0;
}
.evidence-row dt {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.7rem var(--font-ui-sans);
}
.evidence-row dd {
  overflow: hidden;
  margin: 0.16rem 0 0;
  font:
    0.69rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.evidence-row .stale-stamp {
  position: absolute;
  inset-block-start: 0.35rem;
  inset-inline-end: 0.35rem;
}
.evidence-capture {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  min-height: 2rem;
  border: 1px solid rgb(215 185 125 / 0.45);
  border-radius: 8px;
  padding-inline: 0.6rem;
  color: var(--bench-amber);
  font: 560 0.8125rem var(--font-ui-sans);
}
.evidence-capture:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}
.build-identity,
.unavailable-capability {
  margin-block: 1rem;
  border: 1px solid var(--bench-line);
  border-radius: 12px;
  background: rgb(4 8 10 / 0.34);
  padding: 1rem;
}
.preflight-disclosure {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.65rem;
  margin-top: 0.85rem;
  border-inline-start: 3px solid var(--bench-cyan);
  border-radius: 9px;
  padding: 0.85rem 0.95rem;
  background: rgb(110 202 214 / 0.045);
  color: var(--bench-cyan);
}
.preflight-disclosure strong {
  display: block;
  color: var(--color-text-primary, #f7f8f8);
  font-size: 0.82rem;
}
.preflight-disclosure p {
  margin: 0.25rem 0 0.4rem;
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.8125rem;
  line-height: 1.6;
}
.preflight-disclosure code {
  color: var(--bench-cyan);
  font-size: 0.68rem;
}
.preflight-safety {
  display: grid;
  gap: 0.6rem;
  margin-block: 1rem;
  border: 1px solid rgb(215 185 125 / 0.35);
  border-radius: 11px;
  padding: 0.9rem;
  background: rgb(215 185 125 / 0.035);
}
.preflight-safety legend {
  padding-inline: 0.35rem;
  color: var(--bench-amber);
  font: 650 0.78rem var(--font-ui-sans);
}
.preflight-safety label {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: 0.55rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.78rem/1.45 var(--font-ui-sans);
}
.preflight-safety input {
  margin-top: 0.18rem;
  accent-color: var(--bench-cyan);
}
.preflight-safety__warning {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  margin: 0 0 0.15rem;
  color: var(--bench-amber);
  font: 0.75rem/1.5 var(--font-ui-sans);
}
.live-preflight {
  display: grid;
  gap: 0.8rem;
  margin-top: 1.15rem;
  padding: 1rem;
  border: 1px solid var(--bench-line-strong);
  border-inline-start: 3px solid var(--color-text-muted, #8f98a6);
  border-radius: 12px;
  background: #090e12;
}
.live-preflight--pass {
  border-inline-start-color: var(--bench-green);
}
.live-preflight--fail {
  border-inline-start-color: var(--bench-red);
}
.live-preflight--stale {
  border-inline-start-color: var(--bench-amber);
}
.live-preflight__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
}
.live-preflight__header h3 {
  font-size: 1rem;
}
.live-preflight__state {
  flex: 0 0 auto;
  padding: 0.35rem 0.5rem;
  border: 1px solid var(--bench-line-strong);
  border-radius: 5px;
  color: var(--color-text-muted, #8f98a6);
  font:
    700 0.64rem/1 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.08em;
}
.live-preflight__state--pass {
  border-color: rgb(111 200 152 / 0.5);
  color: var(--bench-green);
}
.live-preflight__state--fail {
  border-color: rgb(236 113 113 / 0.55);
  color: var(--bench-red);
}
.live-preflight__state--stale {
  border-color: rgb(215 185 125 / 0.5);
  color: var(--bench-amber);
}
.live-preflight__source-disclosure,
.live-preflight__stale {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: 0.55rem;
  margin: 0;
  padding: 0.7rem 0.75rem;
  border: 1px solid rgb(215 185 125 / 0.28);
  background: rgb(215 185 125 / 0.055);
  color: #e1c993;
}
.live-preflight__source-disclosure p,
.live-preflight__empty p,
.live-preflight__capture p {
  margin: 0;
  font: 0.74rem/1.5 var(--font-ui-sans);
}
.live-preflight__empty {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 0.7rem;
  padding: 0.85rem;
  border: 1px dashed var(--bench-line-strong);
  color: var(--color-text-muted, #8f98a6);
}
.live-preflight__empty strong {
  display: block;
  margin-bottom: 0.2rem;
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.82rem;
}
.live-preflight__stale {
  border-color: rgb(215 185 125 / 0.4);
  color: var(--bench-amber);
  font: 0.75rem/1.5 var(--font-ui-sans);
}
.live-preflight__identity {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 1px;
  margin: 0;
  border: 1px solid var(--bench-line);
  background: var(--bench-line);
}
.live-preflight__identity > div {
  min-width: 0;
  padding: 0.62rem;
  background: #0d1317;
}
.live-preflight__identity dt,
.live-preflight-device dt {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.64rem/1.3 var(--font-ui-sans);
}
.live-preflight__identity dd,
.live-preflight-device dd {
  overflow: hidden;
  margin: 0.22rem 0 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.7rem/1.35 var(--font-ui-sans);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.live-preflight__identity code,
.live-preflight-device code {
  color: inherit;
  font:
    0.65rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
}
.live-preflight .technical-identifier {
  direction: ltr;
  unicode-bidi: isolate;
  text-align: start;
}
.live-preflight__devices {
  display: grid;
  gap: 0.45rem;
}
.live-preflight-device {
  display: grid;
  grid-template-columns: minmax(8rem, 0.55fr) minmax(11rem, 0.8fr) minmax(
      18rem,
      1.5fr
    );
  align-items: center;
  gap: 0.75rem;
  min-width: 0;
  padding: 0.75rem;
  border: 1px solid var(--bench-line);
  border-inline-start: 2px solid var(--bench-red);
  background: #0b1115;
}
.live-preflight-device--ready {
  border-inline-start-color: var(--bench-green);
}
.live-preflight-device__status {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  color: var(--bench-red);
}
.live-preflight-device--ready .live-preflight-device__status {
  color: var(--bench-green);
}
.live-preflight-device__status strong {
  font:
    700 0.65rem/1.2 "JetBrains Mono",
    ui-monospace,
    monospace;
}
.live-preflight-device__identity {
  display: grid;
  gap: 0.18rem;
  min-width: 0;
}
.live-preflight-device__identity strong,
.live-preflight-device__identity code,
.live-preflight-device__identity small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.live-preflight-device__identity strong {
  font-size: 0.78rem;
}
.live-preflight-device__identity code,
.live-preflight-device__identity small {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.64rem;
}
.live-preflight-device dl {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.45rem;
  margin: 0;
}
.live-preflight-device__fault {
  display: flex;
  grid-column: 1 / -1;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  margin: 0;
  padding-top: 0.55rem;
  border-top: 1px solid rgb(236 113 113 / 0.22);
  color: var(--bench-red);
  font: 0.7rem/1.4 var(--font-ui-sans);
}
.live-preflight__capture {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  padding-top: 0.1rem;
}
.live-preflight__capture p {
  color: var(--color-text-muted, #8f98a6);
}
.build-identity.stale {
  border-color: rgb(226 172 85 / 0.5);
}
.build-identity dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.7rem;
  margin: 0;
}
.build-identity dt {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.7rem var(--font-ui-sans);
}
.build-identity dd {
  overflow: hidden;
  margin: 0.2rem 0 0;
  color: var(--color-text-primary, #f7f8f8);
  font:
    0.72rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
}
.stale-callout {
  color: var(--bench-amber);
  font-size: 0.75rem;
}
.artifact-link {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  margin-top: 0.75rem;
  color: var(--bench-cyan);
  font:
    600 0.7rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-decoration: none;
  text-transform: uppercase;
}
.artifact-link:hover,
.artifact-link:focus-visible {
  color: var(--color-text-primary, #f7f8f8);
  outline: 1px solid var(--bench-cyan);
  outline-offset: 3px;
}
.unavailable-capability {
  display: flex;
  align-items: center;
  gap: 0.8rem;
  color: var(--color-text-muted, #8f98a6);
}
.unavailable-capability strong {
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.8125rem;
}
.unavailable-capability p {
  margin: 0.25rem 0 0;
  font-size: 0.8125rem;
  line-height: 1.5;
}
.review-matrix {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  margin-block: 1rem;
  border: 1px solid var(--bench-line);
}
.review-matrix div {
  display: grid;
  gap: 0.3rem;
  padding: 0.7rem;
  border-inline-end: 1px solid var(--bench-line);
}
.review-matrix span {
  color: var(--color-text-muted, #8f98a6);
  font:
    0.7rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-transform: uppercase;
}
.review-matrix strong {
  overflow: hidden;
  font:
    0.72rem "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
}
.review-findings {
  margin-block: 1rem;
}
.review-findings h3 {
  margin-bottom: 0.55rem;
  font-size: 0.9rem;
}
.review-findings > p {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.8125rem;
  line-height: 1.5;
}
.review-findings section {
  border-top: 1px solid var(--bench-line);
  padding-block: 0.55rem;
}
.review-findings section > button {
  border: 0;
  background: transparent;
  padding-inline: 0;
  color: var(--bench-cyan);
}
.review-findings ul {
  margin: 0.45rem 0 0;
  padding: 0;
  list-style: none;
}
.review-findings li {
  padding: 0.4rem 0.5rem;
  background: #090e12;
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.8125rem;
  line-height: 1.45;
}
.review-findings li + li {
  border-top: 1px solid var(--bench-line);
}
.review-findings small {
  display: block;
  margin-top: 0.25rem;
  color: var(--color-text-muted, #8f98a6);
}
.review-findings .waiver-reason {
  display: grid;
  gap: 0.3rem;
  margin-top: 0.55rem;
  color: var(--bench-amber);
  font:
    600 0.7rem/1.3 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-transform: uppercase;
}
.review-findings .waiver-reason textarea {
  min-height: 4.5rem;
  resize: vertical;
  border: 1px solid var(--bench-line);
  border-radius: 3px;
  background: #070b0e;
  color: var(--color-text-primary, #f7f8f8);
  padding: 0.5rem;
  font:
    0.8125rem/1.5 system-ui,
    sans-serif;
  text-transform: none;
}
.severity-error {
  color: var(--bench-red) !important;
}
.severity-warning {
  color: var(--bench-amber) !important;
}
.severity-info {
  color: var(--bench-cyan) !important;
}
.sign-request {
  padding: 0.85rem;
  border: 1px solid var(--bench-line);
  background: #090e12;
}
.sign-request p {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.8125rem;
  line-height: 1.5;
}
.inspector-rail h2 {
  margin-top: 0.2rem;
  font-size: 0.95rem;
  word-break: break-word;
}
.catalog-ref {
  display: block;
  margin-block: 0.3rem 0.75rem;
  color: var(--bench-cyan);
  font-size: 0.7rem;
  word-break: break-all;
}
.comparison-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 0.8rem;
  border: 1px solid var(--bench-line);
}
.comparison-grid > * {
  overflow: hidden;
  padding: 0.4rem;
  border-inline-end: 1px solid var(--bench-line);
  font-size: 0.7rem;
  text-overflow: ellipsis;
}
.comparison-grid span {
  color: var(--color-text-muted, #8f98a6);
  text-transform: uppercase;
}
.comparison-grid code {
  border-top: 1px solid var(--bench-line);
}
.inspector-divider {
  height: 1px;
  margin-block: 0.9rem;
  background: var(--bench-line);
}
.inspector-rail h3 {
  margin-bottom: 0.5rem;
  font-size: 0.8125rem;
  text-transform: uppercase;
}
.fact-row {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  margin-top: 0.55rem;
  padding: 0.45rem 0.5rem;
  border: 1px solid var(--bench-line);
}
.fact-row span {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.75rem;
}
.fact-row code {
  overflow: hidden;
  font-size: 0.7rem;
  text-overflow: ellipsis;
}
.inspector-rail button {
  margin-top: 0.6rem;
}
.danger-action {
  border-color: rgb(236 113 113 / 0.4);
  color: var(--bench-red);
}
.validation-rail {
  margin-top: 1rem;
  padding-top: 0.85rem;
  border-top: 1px solid var(--bench-line);
}
.validation-rail header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.5rem;
}
.validation-rail header button {
  margin-top: 0;
}
.validation-ok,
.validation-failed {
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.65rem;
  padding: 0.55rem;
  border: 1px solid rgb(111 200 152 / 0.45);
  color: var(--bench-green);
}
.validation-failed {
  border-color: rgb(236 113 113 / 0.45);
  color: var(--bench-red);
}
.validation-ok code,
.validation-failed code {
  grid-column: 2;
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.7rem;
}
.finding-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  width: 100%;
  margin-top: 2px !important;
  text-align: start;
}
.finding-row span {
  font-size: 0.75rem;
  line-height: 1.4;
}
@media (max-width: 1100px) {
  .provenance-chain {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .identity-fact--hardware {
    grid-column: 1 / -1;
  }
  .workspace-grid {
    grid-template-columns: minmax(13rem, 17rem) minmax(24rem, 1fr);
  }
  .inspector-rail {
    grid-column: 1 / -1;
  }
  .inspector-rail .rail-body {
    min-height: auto;
  }
  .evidence-row {
    grid-template-columns: auto 1fr;
  }
  .evidence-row dl {
    grid-column: 1 / -1;
  }
  .evidence-capture {
    grid-column: 2;
    justify-self: start;
  }
  .l431-path-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .l431-path-step:nth-child(2n) {
    border-inline-end: 0;
  }
  .l431-bench-card__body {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 768px) {
  .identity-title-row {
    align-items: stretch;
    flex-direction: column;
  }
  .identity-actions {
    align-items: stretch;
    flex-direction: column;
  }
  .purpose-control {
    grid-template-columns: 1fr;
    margin-inline: 1rem;
  }
  .purpose-control legend,
  .purpose-disclosure {
    grid-column: auto;
    grid-row: auto;
  }
  .provenance-chain {
    grid-template-columns: 1fr;
    padding-inline: 1rem;
  }
  .identity-fact--hardware {
    grid-column: auto;
  }
  .identity-chip:not(:last-of-type)::after {
    display: none;
  }
  .workspace-grid {
    display: flex;
    flex-direction: column;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    background: var(--bench-bg);
  }
  .workspace-main {
    order: 1;
    width: 100%;
    padding-inline: 0;
  }
  .rail {
    width: 100%;
    height: auto;
  }
  .catalog-rail {
    order: 3;
  }
  .inspector-rail {
    order: 2;
  }
  .rail > summary {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.72rem;
    border-block: 1px solid var(--bench-line);
    cursor: pointer;
    color: var(--color-text-secondary, #c2c9d8);
    font: 600 0.8125rem var(--font-ui-sans);
  }
  .rail > summary svg:last-child {
    margin-inline-start: auto;
  }
  .rail:not([open]) .rail-body {
    display: none;
  }
  .rail-body {
    min-height: 0;
  }
  .mode-tabs button {
    min-width: 7.2rem;
  }
  .review-matrix {
    grid-template-columns: 1fr 1fr;
  }
  .evidence-row dl {
    grid-template-columns: 1fr 1fr;
  }
  .build-identity dl {
    grid-template-columns: 1fr;
  }
  .live-preflight__identity {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .live-preflight-device {
    grid-template-columns: 1fr;
  }
  .live-preflight-device dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .live-preflight__capture {
    align-items: stretch;
    flex-direction: column;
  }
  .selected-board-facts {
    grid-template-columns: 1fr;
  }
  .runtime-truth-row,
  .truth-band--workflow > div {
    grid-template-columns: 1fr;
  }
  .runtime-truth-row code,
  .truth-band--workflow > div code {
    grid-column: auto;
  }
  .runtime-truth-row strong,
  .truth-band--workflow strong {
    text-align: start;
  }
}
@media (max-width: 420px) {
  .live-preflight {
    padding: 0.75rem;
  }
  .live-preflight__header {
    align-items: stretch;
    flex-direction: column;
  }
  .live-preflight__state {
    align-self: flex-start;
  }
  .live-preflight__identity,
  .live-preflight-device dl {
    grid-template-columns: 1fr;
  }
  .purpose-options {
    grid-template-columns: 1fr;
  }
  .hardware-provenance-meta,
  .identity-fact--hardware {
    grid-template-columns: 1fr;
  }
  .provenance-copy {
    width: 100%;
  }
  .identity-chip,
  .identity-fact {
    border-bottom: 1px solid var(--bench-line);
  }
  .mode-tabs button {
    min-width: 6.6rem;
    padding-inline: 0.6rem;
  }
  .projection-actions {
    align-items: stretch;
    flex-wrap: wrap;
  }
  .projection-actions > div {
    flex-basis: 100%;
  }
  .review-matrix,
  .evidence-row dl {
    grid-template-columns: 1fr;
  }
  .selected-board-heading {
    align-items: stretch;
    flex-direction: column;
  }
  .board-runtime-status {
    justify-self: start;
    text-align: start;
  }
  .selected-board-source > div {
    grid-template-columns: minmax(0, 1fr) auto;
  }
}
</style>
