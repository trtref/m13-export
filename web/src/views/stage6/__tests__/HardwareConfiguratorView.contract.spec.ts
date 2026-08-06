import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __dirname = dirname(fileURLToPath(import.meta.url));
const viewSource = readFileSync(
  resolve(__dirname, "../HardwareConfiguratorView.vue"),
  "utf-8",
);

describe("HardwareConfiguratorView authority boundaries", () => {
  it("renders the server probe plan without constructing probe channels locally", () => {
    expect(viewSource).toContain("currentProbePlan");
    expect(viewSource).toContain('data-testid="hardware-probe-plan"');
    expect(viewSource).toContain("currentProbePlan.channel_ids.length");
    expect(viewSource).not.toMatch(/channels\s*:\s*\[/);
  });

  it("keeps connector and BSP pin facts read-only", () => {
    expect(viewSource).not.toContain('v-model="assignmentDraft.connector_id"');
    expect(viewSource).not.toContain('v-model="assignmentDraft.pin_aliases"');
    expect(viewSource).toContain("connector_id: null");
    expect(viewSource).toContain("pin_aliases: [...endpoint.pin_aliases]");
    expect(viewSource).toContain(
      "selectedAssignmentEndpoint?.pin_aliases.join",
    );
  });

  it("shows a sourced endpoint power envelope beside the assignment", () => {
    expect(viewSource).toContain(
      'data-testid="hardware-endpoint-power-envelope"',
    );
    expect(viewSource).toContain(
      "selectedAssignmentEndpoint.power_supply_voltage_v",
    );
    expect(viewSource).toContain(
      "selectedAssignmentEndpoint.power_current_limit_a",
    );
    expect(viewSource).toContain(
      "selectedAssignmentEndpoint.power_limit_source",
    );
  });

  it("uses the unified Pinia store for all Stage-6 authoring", () => {
    expect(viewSource).toContain("const store = useHardwareStore()");
    expect(viewSource).not.toContain("useHwConfiguratorStore");
  });

  it("keeps the server topology canvas present in Bench and exposes only authored power values", () => {
    expect(viewSource).toMatch(
      /mode === 'bench'[\s\S]*<HardwareTopologyCanvas/,
    );
    expect(viewSource).toContain('data-testid="hardware-power-authoring"');
    expect(viewSource).toContain("powerSourceInstances");
    expect(viewSource).toContain("knownLoadDraft");
    expect(viewSource).not.toMatch(/current_limit_a:\s*[0-9]/);
  });

  it("filters component, endpoint, and protocol choices through one exact runtime tuple", () => {
    expect(viewSource).toContain("componentCanBeAdded");
    expect(viewSource).toContain("endpointHasRuntimePath");
    expect(viewSource).toContain(
      "endpoint.compatible_item_ids.includes(componentId)",
    );
    expect(viewSource).toContain("driver.endpoint_ids.includes(endpoint.id)");
    expect(viewSource).toContain("driver.component_ids.includes(componentId)");
    expect(viewSource).toContain("protocol.driver_ids.includes(driver.id)");
    expect(viewSource).toContain("driver.protocol_ids.includes(protocol.id)");
    expect(viewSource).toContain(
      "endpoint.compatible_protocol_ids.includes(protocol.id)",
    );
    expect(viewSource).toContain("protocol.implementation_path !== null");
    expect(viewSource).toMatch(
      /:disabled="[\s\S]*?!endpointHasRuntimePath\([\s\S]*?endpoint\.id/,
    );
  });

  it("keeps internal board identity fixed while exposing compatible external drivers", () => {
    expect(viewSource).toContain('data-testid="board-variant-selection"');
    expect(viewSource).toContain('data-testid="variant-internal-devices"');
    expect(viewSource).toContain(
      't("hardwareWorkspace.catalog.externalDeviceIndependence")',
    );
    expect(viewSource).toContain("endpoint.compatible_driver_ids");
    expect(viewSource).toContain("runtimeDriversForEndpoint");
    expect(viewSource).toContain("variantBoundDriverIdForEndpoint");
    expect(viewSource).toContain("physicallyBoundDriverIdForEndpoint");
    expect(viewSource).toContain("endpointIsBoardIdentityBound");
    expect(viewSource).toContain('endpoint.binding_domain === "onboard"');
    expect(viewSource).toContain('endpoint.binding_domain === "variant"');
    expect(viewSource).toContain("selectedAssignmentIsFixedOnboard");
    expect(viewSource).toContain("authorableCategoryCount");
    expect(viewSource).toContain('t("hardwareWorkspace.catalog.externalOnly")');
    expect(viewSource).toContain('endpoint.board_id !== "board/pixhawk-6x"');
    expect(viewSource).toContain("electricalContractsMatch");
    expect(viewSource).toContain('data-testid="hardware-assignment-driver"');
    expect(viewSource).toContain('@change="onDriverChange"');
  });

  it("requires explicit rebind before live upstream drift can regain authority", () => {
    expect(viewSource).toContain("liveUpstreamMatchesActive");
    expect(viewSource).toContain("liveCatalogMatchesActive");
    expect(viewSource).toContain('data-testid="rebind-hardware-configuration"');
    expect(viewSource).toContain("store.rebindConfiguration()");
  });

  it("counts the purpose-specific unique current hardware evidence kinds before signing", () => {
    expect(viewSource).toContain("currentPassingEvidenceKinds");
    expect(viewSource).toContain('item.source === "hardware"');
    expect(viewSource).toContain("requiredEvidenceKinds");
    expect(viewSource).toContain('kind !== "hardware_preflight"');
    expect(viewSource).toContain(
      "currentEvidenceCount.value === requiredEvidenceKinds.value.length",
    );
    expect(viewSource).toContain("!canRequestHardwareSign.value");
  });

  it("routes finding focus through edge IDs and assignment field paths", () => {
    expect(viewSource).toContain("finding.edge_id");
    expect(viewSource).toContain("assignments\\[(\\d+)\\]");
    expect(viewSource).toContain(
      "item.endpoint_id === assignment.board_endpoint_id",
    );
  });

  it("focuses board, global, power, and component findings on their editors", () => {
    expect(viewSource).toContain('await changeMode("configure")');
    expect(viewSource).toContain('finding.field_path?.startsWith("board.")');
    expect(viewSource).toContain(
      'focusEditor("hardware-board-editor", "select")',
    );
    expect(viewSource).toContain('finding.field_path?.startsWith("power.")');
    expect(viewSource).toContain('focusEditor("hardware-power-authoring"');
    expect(viewSource).toContain('focusEditor("hardware-global-editor"');
    expect(viewSource).toContain("components\\[(\\d+)\\]");
    expect(viewSource).toContain("await nextTick()");
  });

  it("authors reasons only for warnings and sends no client actor/timestamp", () => {
    expect(viewSource).toContain("finding.severity === 'warning'");
    expect(viewSource).toContain("findingCode: finding.code");
    expect(viewSource).toContain("reason: waiverReasons.value");
    expect(viewSource).not.toMatch(
      /waivers[\s\S]{0,500}(?:actor|timestamp)\s*:/,
    );
    expect(viewSource).toContain("waiverServerAttribution");
  });

  it("hands ApprovalGate the canonical server-signed hash", () => {
    expect(viewSource).toContain(':server-sign="signHardwareOnServer"');
    expect(viewSource).toMatch(
      /const sealedHash = activeConfiguration\.value\?\.signed_hash;[\s\S]*return \{ ok: true, hash: sealedHash \}/,
    );
    expect(viewSource).toMatch(
      /const signedHash = await store\.signConfiguration\(\);[\s\S]*return \{ ok: true, hash: signedHash \}/,
    );
  });

  it("places the selected-component inspector before the long catalog on mobile", () => {
    expect(viewSource).toMatch(
      /@media \(max-width: 768px\)[\s\S]*?\.catalog-rail\s*\{\s*order:\s*3;[\s\S]*?\.inspector-rail\s*\{\s*order:\s*2;/,
    );
  });

  it("collapses provenance without horizontal overflow on phone widths", () => {
    expect(viewSource).toMatch(
      /@media \(max-width: 768px\)[\s\S]*?\.provenance-chain\s*\{[\s\S]*?grid-template-columns:\s*1fr;/,
    );
    expect(viewSource).toMatch(
      /@media \(max-width: 420px\)[\s\S]*?\.identity-fact--hardware\s*\{[\s\S]*?grid-template-columns:\s*1fr;/,
    );
  });
});
