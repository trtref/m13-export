import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { deepClone } from "@/lib/deepClone";
import { projectHardwareCalibrationEvidence } from "@/lib/hardwareCalibrationEvidence";
import * as configurationApi from "@/api/hardwareConfigurations";
import type {
  HardwareAssignment,
  HardwareBuildBinding,
  HardwareCatalogV2,
  HardwareComponentInstance,
  HardwareConfigurationPurpose,
  HardwareConfigurationPatch,
  HardwareConfigurationRecord,
  HardwareEvidenceKind,
  HardwareEvidenceRecord,
  HardwareEndpointV2,
  HardwareIdentityBinding,
  HardwareLiveBoardSnapshot,
  HardwareProbePlan,
  HardwarePreflightSafetyAcknowledgements,
  HardwareTopologyProjection,
  HardwareValidationResult,
} from "@/types/hardwareConfiguration";
import { useVehicleStore } from "./useVehicleStore";

export type HardwareWorkspaceOperation =
  | "catalog"
  | "list"
  | "load"
  | "create"
  | "rebind"
  | "revision"
  | "archive"
  | "save"
  | "validate"
  | "materialize"
  | "build"
  | "preflight"
  | "topology"
  | "evidence"
  | "sign";

export interface HardwareWorkspaceError {
  operation: HardwareWorkspaceOperation;
  status: number | null;
  reason: string;
  message: string;
  detail: unknown;
}

export interface HardwareOccConflict {
  operation: HardwareWorkspaceOperation;
  reason: string;
  expectedVersion: number | null;
  storedVersion: number | null;
}

function endpointIsBoardIdentityBound(
  endpoint: HardwareEndpointV2 | undefined,
): boolean {
  return (
    endpoint?.binding_domain === "onboard" ||
    endpoint?.binding_domain === "variant"
  );
}

function errorEnvelope(
  operation: HardwareWorkspaceOperation,
  error: unknown,
): HardwareWorkspaceError {
  const response = (
    error as {
      response?: { status?: number; data?: { detail?: unknown } };
      message?: string;
    } | null
  )?.response;
  const detail = response?.data?.detail;
  let reason = "request_failed";
  let message =
    (error as { message?: string } | null)?.message ?? String(error);
  if (typeof detail === "string") {
    reason = detail;
    message = detail;
  } else if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const body = detail as {
      reason?: unknown;
      message?: unknown;
      missing?: unknown;
      failed?: unknown;
      invalid_source?: unknown;
    };
    if (typeof body.reason === "string") reason = body.reason;
    if (typeof body.message === "string") message = body.message;
    else if (typeof body.reason === "string") message = body.reason;
    const requirementGroups = [
      ["missing", body.missing],
      ["failed", body.failed],
      ["invalid_source", body.invalid_source],
    ] as const;
    const requirementSummary = requirementGroups
      .flatMap(([label, values]) =>
        Array.isArray(values) && values.length > 0
          ? [`${label}: ${values.map(String).join(", ")}`]
          : [],
      )
      .join("; ");
    if (requirementSummary) message = `${message}; ${requirementSummary}`;
  } else if (Array.isArray(detail)) {
    reason = "backend_validation_rejected";
    message = detail
      .map((item) => {
        if (!item || typeof item !== "object") return String(item);
        const row = item as { loc?: unknown[]; msg?: unknown };
        const loc = Array.isArray(row.loc)
          ? row.loc.join(".")
          : "configuration";
        return `${loc}: ${String(row.msg ?? "invalid")}`;
      })
      .join("; ");
  }
  return {
    operation,
    status: typeof response?.status === "number" ? response.status : null,
    reason,
    message,
    detail,
  };
}

export const useHardwareStore = defineStore("hardware", () => {
  // ── Durable HardwareConfigurationV2 workspace ───────────────────────────
  // The server record below is the only Stage-6 configuration truth.
  const catalog = ref<HardwareCatalogV2 | null>(null);
  const catalogLoading = ref(false);
  const configurations = ref<HardwareConfigurationRecord[]>([]);
  const configurationsLoading = ref(false);
  const activeConfiguration = ref<HardwareConfigurationRecord | null>(null);
  const activeEtag = ref<string | null>(null);
  const topology = ref<HardwareTopologyProjection | null>(null);
  const probePlan = ref<HardwareProbePlan | null>(null);
  const evidence = ref<HardwareEvidenceRecord[]>([]);
  const pendingBoardId = ref<string | null>(null);
  const pendingBoardVariantId = ref<string | null>(null);
  const pendingConfigurationPurpose =
    ref<HardwareConfigurationPurpose>("flight");
  const operation = ref<HardwareWorkspaceOperation | null>(null);
  const workspaceError = ref<HardwareWorkspaceError | null>(null);
  const occConflict = ref<HardwareOccConflict | null>(null);
  let loadGeneration = 0;
  let crossTabCleanup: (() => void) | null = null;
  const crossTabChannelName = "jihad.hardware-configuration.v2";

  function announceConfigurationMutation(configurationId: string): void {
    const message = { type: "configuration-mutated", configurationId };
    if (typeof BroadcastChannel !== "undefined") {
      const channel = new BroadcastChannel(crossTabChannelName);
      channel.postMessage(message);
      channel.close();
    }
    if (typeof window !== "undefined") {
      window.localStorage.setItem(
        crossTabChannelName,
        JSON.stringify({ ...message, nonce: crypto.randomUUID() }),
      );
    }
  }

  function startCrossTabSync(): () => void {
    crossTabCleanup?.();
    const refreshIfActive = (configurationId: unknown): void => {
      if (
        typeof configurationId === "string" &&
        activeConfiguration.value?.configuration_id === configurationId &&
        operation.value === null
      )
        void selectConfiguration(configurationId);
    };
    const channel =
      typeof BroadcastChannel !== "undefined"
        ? new BroadcastChannel(crossTabChannelName)
        : null;
    channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      const data = event.data as { type?: unknown; configurationId?: unknown };
      if (data.type === "configuration-mutated")
        refreshIfActive(data.configurationId);
    });
    const onStorage = (event: StorageEvent): void => {
      if (event.key !== crossTabChannelName || !event.newValue) return;
      try {
        const data = JSON.parse(event.newValue) as {
          configurationId?: unknown;
        };
        refreshIfActive(data.configurationId);
      } catch {
        /* malformed external storage is not a configuration event */
      }
    };
    if (typeof window !== "undefined")
      window.addEventListener("storage", onStorage);
    crossTabCleanup = () => {
      channel?.close();
      if (typeof window !== "undefined")
        window.removeEventListener("storage", onStorage);
      crossTabCleanup = null;
    };
    return crossTabCleanup;
  }

  const vehicleStore = useVehicleStore();

  const selectedBoard = computed(() => {
    const boardId =
      activeConfiguration.value?.configuration.board.component_id ??
      pendingBoardId.value;
    if (!boardId) return null;
    return catalog.value?.boards.find((board) => board.id === boardId) ?? null;
  });

  const selectedBoardVariantId = computed<string | null>(
    () =>
      activeConfiguration.value?.configuration.board.variant_id ??
      pendingBoardVariantId.value,
  );

  const selectedBoardVariant = computed(() => {
    const variantId = selectedBoardVariantId.value;
    if (!variantId) return null;
    return (
      selectedBoard.value?.variants.find(
        (variant) => variant.id === variantId,
      ) ?? null
    );
  });

  /** Physical calibration endpoints consume the BSP id carried by the
   * canonical `board/<bsp-id>` namespace; no alias table is consulted. */
  const selectedBoardRuntimeId = computed<string | null>(() => {
    const canonicalId =
      activeConfiguration.value?.configuration.board.component_id ??
      pendingBoardId.value;
    return canonicalId?.startsWith("board/")
      ? canonicalId.slice("board/".length)
      : null;
  });

  const upstreamIdentity = computed<HardwareIdentityBinding | null>(() => {
    if (!vehicleStore.serverId || !vehicleStore.signedHash) return null;
    return {
      vehicle_id: vehicleStore.serverId,
      vehicle_signed_hash: vehicleStore.signedHash,
    };
  });

  const upstreamIdentityGaps = computed<string[]>(() => {
    const gaps: string[] = [];
    if (!vehicleStore.serverId) gaps.push("vehicle_id_missing");
    else if (!vehicleStore.signedHash) gaps.push("vehicle_unsigned");
    return gaps;
  });

  /** A current record must be explicitly rebound rather than silently
   * borrowing a newer signed vehicle hash for validation or materialization. */
  const liveUpstreamMatchesActive = computed(() => {
    const live = upstreamIdentity.value;
    const bound = activeConfiguration.value?.configuration.identity;
    if (!live || !bound) return true;
    return (
      live.vehicle_id === bound.vehicle_id &&
      live.vehicle_signed_hash === bound.vehicle_signed_hash
    );
  });

  /** A durable configuration stays pinned to its authored catalog snapshot.
   * When generated hardware authority changes, expose an explicit rebind
   * instead of keeping stale validation/build evidence or silently mutating
   * the record. */
  const liveCatalogMatchesActive = computed(() => {
    const record = activeConfiguration.value;
    const liveCatalog = catalog.value;
    if (!record || !liveCatalog) return true;
    return record.catalog_snapshot_sha256 === liveCatalog.snapshot_sha256;
  });

  const creationBlockers = computed<string[]>(() => {
    const blockers = [...upstreamIdentityGaps.value];
    const board = selectedBoard.value;
    if (!board) blockers.push("board_missing");
    else {
      if (board.profile === "unknown") blockers.push("board_profile_unknown");
      if (board.variants.length > 0 && !selectedBoardVariant.value) {
        blockers.push("board_variant_missing");
      }
    }
    if (!vehicleStore.draft.family) blockers.push("vehicle_family_missing");
    if (!vehicleStore.draft.aerodynamics?.stabilizationMode) {
      blockers.push("stabilization_mode_missing");
    }
    return blockers;
  });

  const isSigned = computed(() => activeConfiguration.value?.signed_at != null);
  const currentValidation = computed<HardwareValidationResult | null>(() => {
    const record = activeConfiguration.value;
    const validation = record?.validation_result;
    if (
      !record ||
      !validation ||
      operation.value === "save" ||
      operation.value === "validate"
    ) {
      return null;
    }
    return validation.version === record.version &&
      validation.configuration_hash === record.configuration_hash &&
      validation.topology_fingerprint === record.topology_fingerprint &&
      liveUpstreamMatchesActive.value &&
      liveCatalogMatchesActive.value
      ? validation
      : null;
  });
  const currentBuild = computed(() => {
    const record = activeConfiguration.value;
    const build = record?.build_result;
    if (!record || !build) return null;
    return build.version === record.version &&
      build.configuration_hash === record.configuration_hash &&
      build.topology_fingerprint === record.topology_fingerprint &&
      liveUpstreamMatchesActive.value &&
      liveCatalogMatchesActive.value
      ? build
      : null;
  });
  const currentProbePlan = computed(() => {
    const record = activeConfiguration.value;
    const plan = probePlan.value;
    if (!record || !plan) return null;
    return plan.configuration_id === record.configuration_id &&
      plan.version === record.version &&
      plan.configuration_hash === record.configuration_hash &&
      plan.catalog_snapshot_sha256 === record.catalog_snapshot_sha256 &&
      plan.topology_fingerprint === record.topology_fingerprint &&
      liveCatalogMatchesActive.value
      ? plan
      : null;
  });
  const liveBoardSnapshot = ref<HardwareLiveBoardSnapshot | null>(null);
  const liveBoardLoading = ref(false);
  const liveBoardError = ref<HardwareWorkspaceError | null>(null);
  const calibrationProjection = computed(() =>
    projectHardwareCalibrationEvidence(
      activeConfiguration.value,
      evidence.value,
    ),
  );

  function clearWorkspaceError(): void {
    workspaceError.value = null;
  }

  function setWorkspaceError(
    nextOperation: HardwareWorkspaceOperation,
    error: unknown,
  ): void {
    const parsed = errorEnvelope(nextOperation, error);
    workspaceError.value = parsed;
    if (parsed.status === 409) {
      const detail =
        parsed.detail && typeof parsed.detail === "object"
          ? (parsed.detail as {
              expected_version?: unknown;
              stored_version?: unknown;
            })
          : null;
      occConflict.value = {
        operation: nextOperation,
        reason: parsed.reason,
        expectedVersion:
          typeof detail?.expected_version === "number"
            ? detail.expected_version
            : (activeConfiguration.value?.version ?? null),
        storedVersion:
          typeof detail?.stored_version === "number"
            ? detail.stored_version
            : null,
      };
    }
  }

  function replaceActive(response: {
    data: HardwareConfigurationRecord;
    etag: string;
  }): void {
    activeConfiguration.value = response.data;
    activeEtag.value = response.etag;
    const index = configurations.value.findIndex(
      (item) => item.configuration_id === response.data.configuration_id,
    );
    if (index >= 0) {
      configurations.value = configurations.value.map((item, itemIndex) =>
        itemIndex === index ? response.data : item,
      );
    } else {
      configurations.value = [response.data, ...configurations.value];
    }
  }

  async function loadCatalog(): Promise<void> {
    if (catalogLoading.value) return;
    catalogLoading.value = true;
    workspaceError.value = null;
    try {
      catalog.value = await configurationApi.fetchHardwareCatalogV2();
    } catch (error) {
      catalog.value = null;
      setWorkspaceError("catalog", error);
    } finally {
      catalogLoading.value = false;
    }
  }

  async function loadConfigurations(): Promise<void> {
    configurationsLoading.value = true;
    workspaceError.value = null;
    try {
      configurations.value = await configurationApi.listHardwareConfigurations(
        vehicleStore.serverId ? { vehicle_id: vehicleStore.serverId } : {},
      );
    } catch (error) {
      configurations.value = [];
      setWorkspaceError("list", error);
    } finally {
      configurationsLoading.value = false;
    }
  }

  async function loadRelated(
    configurationId: string,
    generation: number,
  ): Promise<void> {
    topology.value = null;
    probePlan.value = null;
    evidence.value = [];
    liveBoardSnapshot.value = null;
    liveBoardError.value = null;
    const [nextTopology, nextProbePlan, nextEvidence] = await Promise.all([
      configurationApi.getHardwareTopology(configurationId),
      configurationApi.getHardwareProbePlan(configurationId),
      configurationApi.listHardwareEvidence(configurationId),
    ]);
    if (generation !== loadGeneration) return;
    topology.value = nextTopology;
    probePlan.value = nextProbePlan;
    evidence.value = nextEvidence;
  }

  async function refreshLiveBoardSnapshot(
    resetFirst = true,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) return false;
    if (liveBoardLoading.value) return false;
    liveBoardLoading.value = true;
    liveBoardError.value = null;
    try {
      const snapshot = await configurationApi.getHardwareLiveBoardSnapshot(
        record.configuration_id,
        resetFirst,
      );
      const active = activeConfiguration.value;
      if (!active || active.configuration_id !== record.configuration_id) {
        return false;
      }
      liveBoardSnapshot.value = snapshot;
      return true;
    } catch (error) {
      liveBoardSnapshot.value = null;
      liveBoardError.value = errorEnvelope("evidence", error);
      return false;
    } finally {
      liveBoardLoading.value = false;
    }
  }

  async function selectConfiguration(
    configurationId: string,
  ): Promise<boolean> {
    const generation = ++loadGeneration;
    operation.value = "load";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response =
        await configurationApi.getHardwareConfiguration(configurationId);
      if (generation !== loadGeneration) return false;
      replaceActive(response);
      announceConfigurationMutation(response.data.configuration_id);
      await loadRelated(configurationId, generation);
      return generation === loadGeneration;
    } catch (error) {
      if (generation === loadGeneration) {
        activeConfiguration.value = null;
        activeEtag.value = null;
        topology.value = null;
        probePlan.value = null;
        evidence.value = [];
        setWorkspaceError("load", error);
      }
      return false;
    } finally {
      if (generation === loadGeneration) operation.value = null;
    }
  }

  async function initialiseWorkspace(
    preferredConfigurationId?: string | null,
  ): Promise<void> {
    await Promise.all([loadCatalog(), loadConfigurations()]);
    if (preferredConfigurationId) {
      await selectConfiguration(preferredConfigurationId);
    }
  }

  function clearConfigurationSelection(): void {
    ++loadGeneration;
    activeConfiguration.value = null;
    activeEtag.value = null;
    pendingConfigurationPurpose.value = "flight";
    pendingBoardVariantId.value = null;
    topology.value = null;
    probePlan.value = null;
    evidence.value = [];
    occConflict.value = null;
    workspaceError.value = null;
  }

  async function createConfiguration(): Promise<boolean> {
    const identity = upstreamIdentity.value;
    const board = selectedBoard.value;
    const vehicleFamily = vehicleStore.draft.family;
    const stabilizationMode =
      vehicleStore.draft.aerodynamics?.stabilizationMode;
    if (
      creationBlockers.value.length > 0 ||
      !identity ||
      !board ||
      board.profile === "unknown" ||
      !vehicleFamily ||
      !stabilizationMode
    )
      return false;

    operation.value = "create";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.createHardwareConfiguration({
        configuration: {
          schema_version: 2,
          configuration_purpose: pendingConfigurationPurpose.value,
          identity,
          board: {
            component_id: board.id,
            board_profile: board.profile,
            variant_id: selectedBoardVariantId.value,
          },
          components: [],
          assignments: [],
          power: { battery_instance_id: null, rails: [], known_loads: [] },
          applicability: {
            vehicle_family: vehicleFamily,
            stabilization_mode: stabilizationMode,
            target_profile: board.profile,
          },
          validation: null,
        },
      });
      replaceActive(response);
      // A future configuration starts from the conservative flight purpose;
      // the selected record continues to display the server-returned purpose.
      pendingConfigurationPurpose.value = "flight";
      announceConfigurationMutation(response.data.configuration_id);
      const generation = ++loadGeneration;
      await loadRelated(response.data.configuration_id, generation);
      return true;
    } catch (error) {
      setWorkspaceError("create", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function patchConfiguration(
    patch: HardwareConfigurationPatch,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    if (!record || !etag || record.signed_at) return false;
    operation.value = "save";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.patchHardwareConfiguration(
        record.configuration_id,
        deepClone(patch),
        etag,
      );
      replaceActive(response);
      announceConfigurationMutation(response.data.configuration_id);
      const generation = ++loadGeneration;
      await loadRelated(response.data.configuration_id, generation);
      return true;
    } catch (error) {
      setWorkspaceError("save", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  /**
   * Change the operator-authored execution boundary. Existing records always
   * travel through the OCC-protected server PATCH; only the not-yet-created
   * draft uses local pending state.
   */
  async function setConfigurationPurpose(
    purpose: HardwareConfigurationPurpose,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) {
      pendingConfigurationPurpose.value = purpose;
      return true;
    }
    if (record.signed_at) return false;
    return patchConfiguration({ configuration_purpose: purpose });
  }

  async function createConfigurationRevision(): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record?.signed_at) return false;
    operation.value = "revision";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response =
        await configurationApi.createHardwareConfigurationRevision(
          record.configuration_id,
          { identity: upstreamIdentity.value },
        );
      replaceActive(response);
      await loadConfigurations();
      const generation = ++loadGeneration;
      await loadRelated(response.data.configuration_id, generation);
      return true;
    } catch (error) {
      setWorkspaceError("revision", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function rebindConfiguration(): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    const identity = upstreamIdentity.value;
    if (!record || !etag || !identity || record.signed_at) return false;
    operation.value = "rebind";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.rebindHardwareConfiguration(
        record.configuration_id,
        identity,
        etag,
      );
      replaceActive(response);
      const generation = ++loadGeneration;
      await loadRelated(response.data.configuration_id, generation);
      return true;
    } catch (error) {
      setWorkspaceError("rebind", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function archiveConfiguration(): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    if (!record || !etag) return false;
    operation.value = "archive";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      await configurationApi.archiveHardwareConfiguration(
        record.configuration_id,
        etag,
      );
      clearConfigurationSelection();
      await loadConfigurations();
      return true;
    } catch (error) {
      setWorkspaceError("archive", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function selectBoardForConfiguration(
    boardId: string,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    const board = catalog.value?.boards.find((item) => item.id === boardId);
    if (!board || board.profile === "unknown") return false;
    const existingVariantId =
      record?.configuration.board.component_id === board.id
        ? record.configuration.board.variant_id
        : null;
    const retainedVariantId = board.variants.some(
      (variant) => variant.id === existingVariantId,
    )
      ? (existingVariantId ?? null)
      : null;
    if (!record) {
      pendingBoardId.value = boardId;
      pendingBoardVariantId.value = retainedVariantId;
      return true;
    }
    const saved = await patchConfiguration({
      board: {
        component_id: board.id,
        board_profile: board.profile,
        variant_id: retainedVariantId,
      },
      applicability: {
        ...record.configuration.applicability,
        target_profile: board.profile,
      },
    });
    if (saved) {
      pendingBoardId.value = boardId;
      pendingBoardVariantId.value = retainedVariantId;
    }
    return saved;
  }

  async function selectBoardVariant(
    variantId: string | null,
  ): Promise<boolean> {
    const board = selectedBoard.value;
    if (!board || board.profile === "unknown") return false;
    if (
      variantId !== null &&
      !board.variants.some((variant) => variant.id === variantId)
    ) {
      return false;
    }
    const record = activeConfiguration.value;
    if (!record) {
      pendingBoardVariantId.value = variantId;
      return true;
    }
    const saved = await patchConfiguration({
      board: {
        component_id: board.id,
        board_profile: board.profile,
        variant_id: variantId,
      },
    });
    if (saved) pendingBoardVariantId.value = variantId;
    return saved;
  }

  function stableInstanceId(role: string): string {
    const normalized = role.toLowerCase().replace(/[^a-z0-9._:-]+/g, "-");
    const used = new Set(
      activeConfiguration.value?.configuration.components.map(
        (item) => item.instance_id,
      ) ?? [],
    );
    let index = 1;
    while (used.has(`${normalized}-${index}`)) index += 1;
    return `${normalized}-${index}`;
  }

  async function addComponent(catalogId: string): Promise<string | null> {
    const record = activeConfiguration.value;
    const component = catalog.value?.components.find(
      (item) => item.id === catalogId,
    );
    if (!record || !component || component.runtime_status !== "available")
      return null;
    const instance: HardwareComponentInstance = {
      instance_id: stableInstanceId(component.category),
      catalog_id: component.id,
      role: component.category,
      redundancy_group: null,
    };
    const patch: HardwareConfigurationPatch = {
      components: [...record.configuration.components, instance],
    };
    const hasBatterySource = record.configuration.components.some(
      (item) => item.role === "battery",
    );
    if (component.category === "battery" && !hasBatterySource) {
      patch.power = {
        ...record.configuration.power,
        battery_instance_id: instance.instance_id,
        rails: record.configuration.power.rails.map((rail) => ({
          ...rail,
          source_instance_id: instance.instance_id,
        })),
      };
    }
    const saved = await patchConfiguration(patch);
    return saved ? instance.instance_id : null;
  }

  async function updateComponentInstance(
    instanceId: string,
    patch: Pick<HardwareComponentInstance, "redundancy_group">,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) return false;
    return patchConfiguration({
      components: record.configuration.components.map((item) =>
        item.instance_id === instanceId ? { ...item, ...patch } : item,
      ),
    });
  }

  async function removeComponent(instanceId: string): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) return false;
    const existingAssignment = record.configuration.assignments.find(
      (item) => item.component_instance_id === instanceId,
    );
    const existingEndpoint = catalog.value?.endpoints.find(
      (item) => item.id === existingAssignment?.board_endpoint_id,
    );
    if (
      record.configuration.configuration_purpose === "flight" &&
      endpointIsBoardIdentityBound(existingEndpoint)
    ) {
      return false;
    }
    const power = record.configuration.power;
    const remainingBattery = record.configuration.components.find(
      (item) => item.role === "battery" && item.instance_id !== instanceId,
    );
    const replacementBatteryInstanceId =
      power.battery_instance_id === instanceId
        ? (remainingBattery?.instance_id ?? null)
        : power.battery_instance_id;
    return patchConfiguration({
      components: record.configuration.components.filter(
        (item) => item.instance_id !== instanceId,
      ),
      assignments: record.configuration.assignments.filter(
        (item) => item.component_instance_id !== instanceId,
      ),
      power: {
        ...power,
        battery_instance_id: replacementBatteryInstanceId,
        rails: power.rails.map((rail) =>
          rail.source_instance_id === instanceId
            ? {
                ...rail,
                source_instance_id: replacementBatteryInstanceId,
              }
            : rail,
        ),
        known_loads: power.known_loads.filter(
          (item) => item.component_instance_id !== instanceId,
        ),
      },
    });
  }

  async function saveAssignment(
    assignment: HardwareAssignment,
    previousEndpointId: string = assignment.board_endpoint_id,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) return false;
    const existingAssignment = record.configuration.assignments.find(
      (item) =>
        item.component_instance_id === assignment.component_instance_id &&
        item.board_endpoint_id === previousEndpointId,
    );
    const existingEndpoint = catalog.value?.endpoints.find(
      (item) => item.id === existingAssignment?.board_endpoint_id,
    );
    if (
      record.configuration.configuration_purpose === "flight" &&
      existingAssignment &&
      endpointIsBoardIdentityBound(existingEndpoint) &&
      (assignment.board_endpoint_id !== existingAssignment.board_endpoint_id ||
        assignment.transport !== existingAssignment.transport ||
        assignment.bus_instance !== existingAssignment.bus_instance ||
        assignment.address_or_node !== existingAssignment.address_or_node ||
        assignment.application_protocol_id !==
          existingAssignment.application_protocol_id ||
        assignment.driver_id !== existingAssignment.driver_id ||
        assignment.connector_id !== existingAssignment.connector_id ||
        assignment.pin_aliases.length !==
          existingAssignment.pin_aliases.length ||
        assignment.pin_aliases.some(
          (pin, index) => pin !== existingAssignment.pin_aliases[index],
        ))
    ) {
      return false;
    }
    const withoutTarget = record.configuration.assignments.filter(
      (item) =>
        item.component_instance_id !== assignment.component_instance_id ||
        item.board_endpoint_id !== previousEndpointId,
    );
    return patchConfiguration({
      assignments: [...withoutTarget, assignment],
    });
  }

  async function removeAssignment(instanceId: string): Promise<boolean> {
    const record = activeConfiguration.value;
    if (!record) return false;
    const existingAssignment = record.configuration.assignments.find(
      (item) => item.component_instance_id === instanceId,
    );
    const existingEndpoint = catalog.value?.endpoints.find(
      (item) => item.id === existingAssignment?.board_endpoint_id,
    );
    if (
      record.configuration.configuration_purpose === "flight" &&
      endpointIsBoardIdentityBound(existingEndpoint)
    ) {
      return false;
    }
    return patchConfiguration({
      assignments: record.configuration.assignments.filter(
        (item) => item.component_instance_id !== instanceId,
      ),
    });
  }

  async function captureEvidence(kind: HardwareEvidenceKind): Promise<boolean> {
    const record = activeConfiguration.value;
    const plan = currentProbePlan.value;
    if (!record || !plan || record.signed_at) return false;
    if (
      kind === "hardware_preflight" &&
      (record.configuration.configuration_purpose !== "hardware_preflight" ||
        currentBuild.value === null)
    ) {
      return false;
    }
    operation.value = "evidence";
    workspaceError.value = null;
    try {
      const captured = await configurationApi.recordHardwareEvidence(
        record.configuration_id,
        {
          kind,
          configuration_version: record.version,
          topology_fingerprint: record.topology_fingerprint,
        },
      );
      const active = activeConfiguration.value;
      if (
        !active ||
        active.configuration_id !== record.configuration_id ||
        active.version !== record.version ||
        active.topology_fingerprint !== record.topology_fingerprint
      ) {
        return false;
      }
      evidence.value = [
        ...evidence.value.filter((item) => item.kind !== captured.kind),
        captured,
      ];
      return true;
    } catch (error) {
      setWorkspaceError("evidence", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function validateConfiguration(): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    if (!record || !etag) return false;
    operation.value = "validate";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.validateHardwareConfiguration(
        record.configuration_id,
        etag,
      );
      if (
        activeConfiguration.value?.configuration_id !== record.configuration_id
      )
        return false;
      activeConfiguration.value = {
        ...activeConfiguration.value,
        validation_result: response.data,
      };
      activeEtag.value = response.etag;
      announceConfigurationMutation(record.configuration_id);
      return response.data.ok;
    } catch (error) {
      setWorkspaceError("validate", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function refreshActiveConfiguration(): Promise<boolean> {
    const id = activeConfiguration.value?.configuration_id;
    occConflict.value = null;
    return id ? selectConfiguration(id) : false;
  }

  async function buildConfiguration(): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    if (
      !record ||
      !etag ||
      record.signed_at ||
      currentValidation.value?.ok !== true ||
      !liveUpstreamMatchesActive.value ||
      currentBuild.value
    ) {
      return false;
    }
    operation.value = "build";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.buildHardwareConfiguration(
        record.configuration_id,
        etag,
      );
      const active = activeConfiguration.value;
      if (
        active?.configuration_id !== record.configuration_id ||
        active.version !== record.version ||
        active.configuration_hash !== record.configuration_hash ||
        active.topology_fingerprint !== record.topology_fingerprint
      ) {
        return false;
      }
      const next: HardwareConfigurationRecord = {
        ...active,
        build_result: response.data as HardwareBuildBinding,
      };
      activeConfiguration.value = next;
      activeEtag.value = response.etag;
      configurations.value = configurations.value.map((item) =>
        item.configuration_id === next.configuration_id ? next : item,
      );
      announceConfigurationMutation(record.configuration_id);
      return true;
    } catch (error) {
      setWorkspaceError("build", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function flashHardwarePreflight(
    safety: HardwarePreflightSafetyAcknowledgements,
  ): Promise<boolean> {
    const record = activeConfiguration.value;
    const etag = activeEtag.value;
    const build = currentBuild.value;
    if (
      !record ||
      !etag ||
      !build ||
      record.signed_at ||
      record.configuration.configuration_purpose !== "hardware_preflight" ||
      currentValidation.value?.ok !== true ||
      currentProbePlan.value === null ||
      !liveUpstreamMatchesActive.value
    ) {
      return false;
    }
    operation.value = "preflight";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.flashHardwarePreflight(
        record.configuration_id,
        {
          expected_build_audit_id: build.audit_id,
          safety,
        },
        etag,
      );
      const active = activeConfiguration.value;
      if (
        !active ||
        active.configuration_id !== response.data.configuration_id ||
        active.version !== response.data.version ||
        active.configuration_hash !== response.data.configuration_hash ||
        active.topology_fingerprint !== response.data.topology_fingerprint ||
        active.catalog_snapshot_sha256 !==
          response.data.catalog_snapshot_sha256 ||
        build.audit_id !== response.data.build_audit_id ||
        response.data.artifact_sha256 !== response.data.readback_sha256
      ) {
        return false;
      }
      evidence.value = [
        ...evidence.value.filter((item) => item.kind !== "hardware_preflight"),
        response.data.evidence,
      ];
      activeEtag.value = response.etag;
      announceConfigurationMutation(record.configuration_id);
      return true;
    } catch (error) {
      setWorkspaceError("preflight", error);
      return false;
    } finally {
      operation.value = null;
    }
  }

  async function signConfiguration(): Promise<string | null> {
    const record = activeConfiguration.value;
    if (!record) return null;
    if (record.signed_at) return record.signed_hash;
    operation.value = "sign";
    workspaceError.value = null;
    occConflict.value = null;
    try {
      const response = await configurationApi.signHardwareConfiguration(
        record.configuration_id,
        {
          expected_version: record.version,
          expected_configuration_hash: record.configuration_hash,
          expected_topology_fingerprint: record.topology_fingerprint,
        },
      );
      if (
        activeConfiguration.value?.configuration_id !== record.configuration_id
      )
        return null;
      activeConfiguration.value = {
        ...activeConfiguration.value,
        signed_at: response.manifest.signed_at,
        signed_by: response.manifest.signed_by,
        signed_hash: response.signed_hash,
        signature_b64: response.signature_b64,
      };
      announceConfigurationMutation(record.configuration_id);
      return response.signed_hash;
    } catch (error) {
      setWorkspaceError("sign", error);
      return null;
    } finally {
      operation.value = null;
    }
  }

  return {
    // Durable V2 workspace (the only Stage-6 configuration authoring state).
    catalog,
    catalogLoading,
    configurations,
    configurationsLoading,
    activeConfiguration,
    activeEtag,
    topology,
    probePlan,
    evidence,
    liveBoardSnapshot,
    liveBoardLoading,
    liveBoardError,
    pendingBoardId,
    pendingBoardVariantId,
    pendingConfigurationPurpose,
    selectedBoard,
    selectedBoardVariantId,
    selectedBoardVariant,
    selectedBoardRuntimeId,
    upstreamIdentity,
    upstreamIdentityGaps,
    liveUpstreamMatchesActive,
    liveCatalogMatchesActive,
    creationBlockers,
    operation,
    workspaceError,
    occConflict,
    isSigned,
    currentValidation,
    currentBuild,
    currentProbePlan,
    calibrationProjection,
    initialiseWorkspace,
    loadCatalog,
    loadConfigurations,
    selectConfiguration,
    clearConfigurationSelection,
    createConfiguration,
    createConfigurationRevision,
    rebindConfiguration,
    archiveConfiguration,
    patchConfiguration,
    setConfigurationPurpose,
    selectBoardForConfiguration,
    selectBoardVariant,
    addComponent,
    updateComponentInstance,
    removeComponent,
    saveAssignment,
    removeAssignment,
    captureEvidence,
    refreshLiveBoardSnapshot,
    validateConfiguration,
    buildConfiguration,
    flashHardwarePreflight,
    refreshActiveConfiguration,
    signConfiguration,
    startCrossTabSync,
    clearWorkspaceError,
  };
});
