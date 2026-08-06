<script setup lang="ts">
import { computed, ref } from "vue";
import { Cpu, Link2, Network, Plus, Unplug } from "lucide-vue-next";

import { useI18n } from "@/i18n/useI18n";
import type {
  HardwareEvidenceRecord,
  HardwareTopologyEdge,
  HardwareTopologyEdgeKind,
  HardwareTopologyNode,
  HardwareTopologyProjection,
} from "@/types/hardwareConfiguration";

const props = defineProps<{
  topology: HardwareTopologyProjection | null;
  selectedEdgeId?: string | null;
  selectedNodeId?: string | null;
  loading?: boolean;
  evidence?: HardwareEvidenceRecord[];
  evidenceOverlay?: boolean;
}>();

const emit = defineEmits<{
  selectEdge: [edge: HardwareTopologyEdge];
  selectNode: [node: HardwareTopologyNode];
}>();

const { t } = useI18n();

type Layer = "all" | HardwareTopologyEdgeKind;
type LayoutZone = "board" | "data" | "control" | "pyro" | "power" | "unlinked";
type EvidenceState = "passed" | "failed" | "stale" | "unmeasured";

interface Point {
  x: number;
  y: number;
}

interface LayoutNode extends Point {
  node: HardwareTopologyNode;
  order: number;
  zone: LayoutZone;
  railRow?: number;
}

interface DiagramLayout {
  height: number;
  mainBottom: number;
  nodes: Map<string, LayoutNode>;
  powerTop: number;
}

interface EdgeRoute {
  marker: Point;
  path: string;
}

interface DetailRow {
  key: string;
  label: string;
  value: string;
}

const CANVAS_WIDTH = 1180;
const MAIN_TOP = 76;
const NODE_WIDTH = 224;
const NODE_HEIGHT = 68;
const NODE_GAP = 18;
const BOARD_WIDTH = 324;
const BOARD_HEADER_HEIGHT = 62;
const PORT_ROW_HEIGHT = 24;
const RAIL_LEFT = 342;
const RAIL_WIDTH = 776;
const RAIL_HEIGHT = 42;

const layerOptions: Layer[] = ["all", "data", "power", "control", "pyro"];
const activeLayer = ref<Layer>("all");
const hoveredEdgeId = ref<string | null>(null);
const hoveredNodeId = ref<string | null>(null);

const edgeKindRank: Record<HardwareTopologyEdgeKind, number> = {
  data: 0,
  control: 1,
  pyro: 2,
  power: 3,
};

function compareText(left: string, right: string): number {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

function normalizedBusIdentity(edge: HardwareTopologyEdge): string {
  return (
    edge.bus_instance?.trim() ||
    edge.endpoint_id?.trim() ||
    edge.edge_id
  ).toLowerCase();
}

function compareEdges(
  left: HardwareTopologyEdge,
  right: HardwareTopologyEdge,
): number {
  return (
    edgeKindRank[left.kind] - edgeKindRank[right.kind] ||
    compareText(normalizedBusIdentity(left), normalizedBusIdentity(right)) ||
    compareText(left.edge_id, right.edge_id)
  );
}

const orderedEdges = computed(() =>
  [...(props.topology?.edges ?? [])].sort(compareEdges),
);

function incidentEdges(nodeId: string): HardwareTopologyEdge[] {
  return orderedEdges.value.filter(
    (edge) => edge.source_node_id === nodeId || edge.target_node_id === nodeId,
  );
}

function nodeZone(node: HardwareTopologyNode): LayoutZone {
  if (node.kind === "board") return "board";
  if (node.kind === "rail") return "power";

  const edges = incidentEdges(node.node_id);
  if (edges.length === 0) return "unlinked";
  if (edges.every((edge) => edge.kind === "power")) return "power";
  return edges[0]?.kind ?? "unlinked";
}

function nodeSortKey(node: HardwareTopologyNode): [number, string, string] {
  const first = incidentEdges(node.node_id)[0];
  return [
    first ? edgeKindRank[first.kind] : 4,
    first ? normalizedBusIdentity(first) : "",
    node.node_id,
  ];
}

function compareNodesByTopology(
  left: HardwareTopologyNode,
  right: HardwareTopologyNode,
): number {
  const leftKey = nodeSortKey(left);
  const rightKey = nodeSortKey(right);
  return (
    leftKey[0] - rightKey[0] ||
    compareText(leftKey[1], rightKey[1]) ||
    compareText(leftKey[2], rightKey[2])
  );
}

function boardPortEdges(nodeId: string): HardwareTopologyEdge[] {
  return incidentEdges(nodeId);
}

function boardHeight(nodeId: string): number {
  return Math.max(
    132,
    BOARD_HEADER_HEIGHT + boardPortEdges(nodeId).length * PORT_ROW_HEIGHT + 18,
  );
}

const layout = computed<DiagramLayout>(() => {
  const nodes = props.topology?.nodes ?? [];
  const boards = nodes
    .filter((node) => node.kind === "board")
    .sort((left, right) => compareText(left.node_id, right.node_id));
  const components = nodes
    .filter((node) => node.kind === "component")
    .sort(compareNodesByTopology);
  const rails = nodes
    .filter((node) => node.kind === "rail")
    .sort(compareNodesByTopology);

  const dataNodes = components.filter((node) => nodeZone(node) === "data");
  const unlinkedNodes = components.filter(
    (node) => nodeZone(node) === "unlinked",
  );
  const controlNodes = components.filter(
    (node) => nodeZone(node) === "control",
  );
  const pyroNodes = components.filter((node) => nodeZone(node) === "pyro");
  const powerNodes = components.filter((node) => nodeZone(node) === "power");

  const leftRows = dataNodes.length + unlinkedNodes.length;
  const rightRows = controlNodes.length + pyroNodes.length;
  const sideRows = Math.max(leftRows, rightRows, 1);
  const sideHeight = sideRows * (NODE_HEIGHT + NODE_GAP) + 34;
  const boardStackHeight = Math.max(
    1,
    boards.reduce((sum, board, index) => {
      return sum + boardHeight(board.node_id) + (index > 0 ? 28 : 0);
    }, 0),
  );
  const mainHeight = Math.max(sideHeight, boardStackHeight);
  const mainBottom = MAIN_TOP + mainHeight;
  const powerTop = mainBottom + 34;
  const hasPowerPlane =
    rails.length > 0 ||
    powerNodes.length > 0 ||
    orderedEdges.value.some((edge) => edge.kind === "power");
  const powerRows = Math.max(rails.length, powerNodes.length, 1);
  const height = hasPowerPlane
    ? powerTop + 86 + powerRows * 58 + 34
    : mainBottom + 44;

  const points = new Map<string, LayoutNode>();
  let order = 0;

  const placeColumn = (
    columnNodes: HardwareTopologyNode[],
    x: number,
    zone: LayoutZone,
    startY: number,
  ): number => {
    columnNodes.forEach((node, index) => {
      points.set(node.node_id, {
        node,
        x,
        y: startY + index * (NODE_HEIGHT + NODE_GAP),
        zone,
        order: order++,
      });
    });
    return startY + columnNodes.length * (NODE_HEIGHT + NODE_GAP);
  };

  let leftY = MAIN_TOP + 44;
  leftY = placeColumn(dataNodes, 158, "data", leftY);
  if (unlinkedNodes.length > 0 && dataNodes.length > 0) leftY += 20;
  placeColumn(unlinkedNodes, 158, "unlinked", leftY);

  let rightY = MAIN_TOP + 44;
  rightY = placeColumn(controlNodes, CANVAS_WIDTH - 158, "control", rightY);
  if (pyroNodes.length > 0 && controlNodes.length > 0) rightY += 28;
  placeColumn(pyroNodes, CANVAS_WIDTH - 158, "pyro", rightY);

  let boardY = MAIN_TOP;
  boards.forEach((node, index) => {
    if (index > 0) boardY += 28;
    const nodeHeight = boardHeight(node.node_id);
    points.set(node.node_id, {
      node,
      x: CANVAS_WIDTH / 2,
      y: boardY + nodeHeight / 2,
      zone: "board",
      order: order++,
    });
    boardY += nodeHeight;
  });

  powerNodes.forEach((node, index) => {
    points.set(node.node_id, {
      node,
      x: 158,
      y: powerTop + 82 + index * 58,
      zone: "power",
      order: order++,
    });
  });

  rails.forEach((node, index) => {
    points.set(node.node_id, {
      node,
      x: RAIL_LEFT + RAIL_WIDTH / 2,
      y: powerTop + 82 + index * 58,
      zone: "power",
      railRow: index,
      order: order++,
    });
  });

  return { height, mainBottom, nodes: points, powerTop };
});

const width = CANVAS_WIDTH;
const height = computed(() => layout.value.height);

function point(nodeId: string): Point {
  const positioned = layout.value.nodes.get(nodeId);
  return positioned
    ? { x: positioned.x, y: positioned.y }
    : { x: CANVAS_WIDTH / 2, y: MAIN_TOP };
}

function layerLabel(layer: Layer): string {
  return t(`hardwareWorkspace.topology.lanes.${layer}`);
}

function setLayer(layer: Layer): void {
  activeLayer.value = layer;
  hoveredEdgeId.value = null;
  hoveredNodeId.value = null;
}

const visibleEdges = computed(() =>
  orderedEdges.value.filter(
    (edge) => activeLayer.value === "all" || edge.kind === activeLayer.value,
  ),
);

const visibleEdgeIds = computed(
  () => new Set(visibleEdges.value.map((edge) => edge.edge_id)),
);

const visibleNodeIds = computed(() => {
  if (activeLayer.value === "all") {
    return new Set(props.topology?.nodes.map((node) => node.node_id) ?? []);
  }
  const ids = new Set<string>();
  for (const edge of visibleEdges.value) {
    ids.add(edge.source_node_id);
    ids.add(edge.target_node_id);
  }
  for (const node of props.topology?.nodes ?? []) {
    if (node.kind === "board") ids.add(node.node_id);
  }
  return ids;
});

const visibleLayoutNodes = computed(() =>
  [...layout.value.nodes.values()]
    .filter((entry) => visibleNodeIds.value.has(entry.node.node_id))
    .sort((left, right) => left.order - right.order),
);

const pyroZoneBounds = computed(() => {
  const pyroEntries = [...layout.value.nodes.values()].filter(
    (entry) => entry.zone === "pyro",
  );
  if (pyroEntries.length === 0) return null;
  const centers = pyroEntries.map((entry) => entry.y);
  const top = Math.min(...centers) - NODE_HEIGHT / 2 - 14;
  const bottom = Math.max(...centers) + NODE_HEIGHT / 2 + 14;
  return { y: top, height: bottom - top };
});

function routeSide(edge: HardwareTopologyEdge): "left" | "right" {
  const source = layout.value.nodes.get(edge.source_node_id);
  const target = layout.value.nodes.get(edge.target_node_id);
  const external = [source, target].find(
    (entry) => entry && entry.zone !== "board" && entry.node.kind !== "rail",
  );
  if (external) return external.x < CANVAS_WIDTH / 2 ? "left" : "right";
  return (source?.x ?? 0) + (target?.x ?? 0) < CANVAS_WIDTH ? "left" : "right";
}

const trunkIndex = computed(() => {
  const keys = [...orderedEdges.value]
    .map(
      (edge) =>
        `${edge.kind}:${routeSide(edge)}:${normalizedBusIdentity(edge)}`,
    )
    .filter((key, index, values) => values.indexOf(key) === index)
    .sort(compareText);
  return new Map(keys.map((key, index) => [key, index]));
});

function boardAnchor(
  nodeId: string,
  edge: HardwareTopologyEdge,
  toward: Point,
): Point {
  const entry = layout.value.nodes.get(nodeId);
  if (!entry) return point(nodeId);
  const row = boardPortEdges(nodeId).findIndex(
    (candidate) => candidate.edge_id === edge.edge_id,
  );
  return {
    x:
      toward.x < entry.x
        ? entry.x - BOARD_WIDTH / 2
        : entry.x + BOARD_WIDTH / 2,
    y:
      entry.y -
      boardHeight(nodeId) / 2 +
      BOARD_HEADER_HEIGHT +
      Math.max(row, 0) * PORT_ROW_HEIGHT +
      PORT_ROW_HEIGHT / 2,
  };
}

function railAnchor(
  nodeId: string,
  edge: HardwareTopologyEdge,
  toward: Point,
): Point {
  const entry = layout.value.nodes.get(nodeId);
  if (!entry) return point(nodeId);
  const edges = incidentEdges(nodeId);
  const row = edges.findIndex(
    (candidate) => candidate.edge_id === edge.edge_id,
  );
  const spacing = (RAIL_WIDTH - 184) / Math.max(edges.length + 1, 2);
  return {
    x: RAIL_LEFT + 150 + spacing * (Math.max(row, 0) + 1),
    y:
      toward.y < entry.y
        ? entry.y - RAIL_HEIGHT / 2
        : entry.y + RAIL_HEIGHT / 2,
  };
}

function componentAnchor(nodeId: string, toward: Point): Point {
  const entry = layout.value.nodes.get(nodeId);
  if (!entry) return point(nodeId);
  const deltaX = toward.x - entry.x;
  const deltaY = toward.y - entry.y;
  if (Math.abs(deltaY) > Math.abs(deltaX) * 1.15) {
    return {
      x: entry.x,
      y: entry.y + Math.sign(deltaY || 1) * (NODE_HEIGHT / 2),
    };
  }
  return {
    x: entry.x + Math.sign(deltaX || 1) * (NODE_WIDTH / 2),
    y: entry.y,
  };
}

function nodeAnchor(
  nodeId: string,
  edge: HardwareTopologyEdge,
  toward: Point,
): Point {
  const node = layout.value.nodes.get(nodeId)?.node;
  if (node?.kind === "board") return boardAnchor(nodeId, edge, toward);
  if (node?.kind === "rail") return railAnchor(nodeId, edge, toward);
  return componentAnchor(nodeId, toward);
}

function compactPoints(points: Point[]): Point[] {
  const unique = points.filter((candidate, index) => {
    const previous = points[index - 1];
    return (
      !previous || previous.x !== candidate.x || previous.y !== candidate.y
    );
  });
  return unique.filter((candidate, index) => {
    if (index === 0 || index === unique.length - 1) return true;
    const previous = unique[index - 1];
    const next = unique[index + 1];
    return !(
      (previous?.x === candidate.x && next?.x === candidate.x) ||
      (previous?.y === candidate.y && next?.y === candidate.y)
    );
  });
}

function midpointAlong(points: Point[]): Point {
  if (points.length === 0) return { x: 0, y: 0 };
  if (points.length === 1) return points[0] ?? { x: 0, y: 0 };
  const segments = points.slice(1).map((point, index) => {
    const previous = points[index] ?? point;
    return {
      from: previous,
      to: point,
      length: Math.abs(point.x - previous.x) + Math.abs(point.y - previous.y),
    };
  });
  const total = segments.reduce((sum, segment) => sum + segment.length, 0);
  let remaining = total / 2;
  for (const segment of segments) {
    if (remaining <= segment.length) {
      const ratio = segment.length === 0 ? 0 : remaining / segment.length;
      return {
        x: segment.from.x + (segment.to.x - segment.from.x) * ratio,
        y: segment.from.y + (segment.to.y - segment.from.y) * ratio,
      };
    }
    remaining -= segment.length;
  }
  return points.at(-1) ?? { x: 0, y: 0 };
}

function edgeRoute(edge: HardwareTopologyEdge): EdgeRoute {
  const sourcePoint = point(edge.source_node_id);
  const targetPoint = point(edge.target_node_id);
  const start = nodeAnchor(edge.source_node_id, edge, targetPoint);
  const end = nodeAnchor(edge.target_node_id, edge, sourcePoint);
  const side = routeSide(edge);
  const key = `${edge.kind}:${side}:${normalizedBusIdentity(edge)}`;
  const index = trunkIndex.value.get(key) ?? 0;
  const laneOffset = (index % 8) * 8;
  const trunkX = side === "left" ? 326 + laneOffset : 854 - laneOffset;
  const points = compactPoints([
    start,
    { x: trunkX, y: start.y },
    { x: trunkX, y: end.y },
    end,
  ]);
  return {
    path: points
      .map(
        (position, pointIndex) =>
          `${pointIndex === 0 ? "M" : "L"} ${position.x} ${position.y}`,
      )
      .join(" "),
    marker: midpointAlong(points),
  };
}

function edgePath(edge: HardwareTopologyEdge): string {
  return edgeRoute(edge).path;
}

function edgeMidpoint(edge: HardwareTopologyEdge): Point {
  return edgeRoute(edge).marker;
}

function edgeLabel(edge: HardwareTopologyEdge): string {
  const values = [
    edge.transport,
    edge.bus_instance,
    edge.address_or_node,
    edge.endpoint_id,
    edge.connector_id,
    ...edge.pin_aliases,
  ].filter((value): value is string => Boolean(value));
  return values.length > 0 ? values.join(" · ") : edge.kind;
}

function boardPortLabel(edge: HardwareTopologyEdge): string {
  return (
    edge.bus_instance || edge.endpoint_id || edge.transport || edge.edge_id
  );
}

function boardPortMeta(edge: HardwareTopologyEdge): string {
  return edge.connector_id || edge.address_or_node || edge.kind;
}

function evidenceState(edge: HardwareTopologyEdge): EvidenceState {
  if (!props.evidenceOverlay) return "unmeasured";
  const matching = (props.evidence ?? []).filter((record) =>
    record.probe_channel_ids.includes(edge.edge_id),
  );
  const current = matching.filter(
    (record) =>
      record.configuration_version === props.topology?.version &&
      record.topology_fingerprint === props.topology?.topology_fingerprint,
  );
  if (current.some((record) => !record.passed || record.source !== "hardware"))
    return "failed";
  if (current.some((record) => record.passed && record.source === "hardware"))
    return "passed";
  return matching.length > 0 ? "stale" : "unmeasured";
}

function evidenceStateLabel(edge: HardwareTopologyEdge): string {
  return t(`hardwareWorkspace.topology.evidence.${evidenceState(edge)}`);
}

function evidenceSymbol(edge: HardwareTopologyEdge): string {
  const state = evidenceState(edge);
  if (state === "passed") return "✓";
  if (state === "failed") return "!";
  if (state === "stale") return "~";
  return "·";
}

const focusedEdge = computed(() => {
  const id = hoveredEdgeId.value || props.selectedEdgeId;
  return visibleEdges.value.find((edge) => edge.edge_id === id) ?? null;
});

const focusContext = computed(() => {
  const edgeIds = new Set<string>();
  const nodeIds = new Set<string>();
  const edgeId = hoveredEdgeId.value || props.selectedEdgeId;
  const nodeId = hoveredNodeId.value || props.selectedNodeId;

  if (edgeId) {
    const edge = visibleEdges.value.find(
      (candidate) => candidate.edge_id === edgeId,
    );
    if (edge) {
      edgeIds.add(edge.edge_id);
      nodeIds.add(edge.source_node_id);
      nodeIds.add(edge.target_node_id);
    }
  } else if (nodeId && visibleNodeIds.value.has(nodeId)) {
    nodeIds.add(nodeId);
    for (const edge of visibleEdges.value) {
      if (edge.source_node_id !== nodeId && edge.target_node_id !== nodeId)
        continue;
      edgeIds.add(edge.edge_id);
      nodeIds.add(edge.source_node_id);
      nodeIds.add(edge.target_node_id);
    }
  }

  return { active: edgeIds.size > 0 || nodeIds.size > 0, edgeIds, nodeIds };
});

function isEdgeDimmed(edge: HardwareTopologyEdge): boolean {
  return (
    focusContext.value.active && !focusContext.value.edgeIds.has(edge.edge_id)
  );
}

function isNodeDimmed(node: HardwareTopologyNode): boolean {
  return (
    focusContext.value.active && !focusContext.value.nodeIds.has(node.node_id)
  );
}

const connectionDetails = computed<DetailRow[]>(() => {
  const edge = focusedEdge.value;
  if (!edge) return [];
  const candidates: Array<[string, string, string | null | undefined]> = [
    [
      "route",
      t("hardwareWorkspace.topology.details.route"),
      `${edge.source_node_id} → ${edge.target_node_id}`,
    ],
    [
      "transport",
      t("hardwareWorkspace.topology.details.transport"),
      edge.transport,
    ],
    ["bus", t("hardwareWorkspace.topology.details.bus"), edge.bus_instance],
    [
      "address",
      t("hardwareWorkspace.topology.details.address"),
      edge.address_or_node,
    ],
    [
      "endpoint",
      t("hardwareWorkspace.topology.details.endpoint"),
      edge.endpoint_id,
    ],
    [
      "connector",
      t("hardwareWorkspace.topology.details.connector"),
      edge.connector_id,
    ],
    [
      "pins",
      t("hardwareWorkspace.topology.details.pins"),
      edge.pin_aliases.length > 0 ? edge.pin_aliases.join(", ") : null,
    ],
  ];
  return candidates
    .filter((candidate): candidate is [string, string, string] =>
      Boolean(candidate[2]),
    )
    .map(([key, label, value]) => ({ key, label, value }));
});

function activateEdge(edge: HardwareTopologyEdge, event: KeyboardEvent): void {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  emit("selectEdge", edge);
}

function activateNode(node: HardwareTopologyNode, event: KeyboardEvent): void {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  emit("selectNode", node);
}
</script>

<template>
  <section
    class="topology-shell"
    aria-labelledby="v2-topology-title"
    data-testid="hardware-topology-canvas"
  >
    <header class="topology-header">
      <div class="topology-title-block">
        <p class="eyebrow">
          {{ t("hardwareWorkspace.topology.dossier") }}
        </p>
        <h2 id="v2-topology-title">
          {{ t("hardwareWorkspace.topology.title") }}
        </h2>
      </div>

      <div v-if="topology" class="topology-header-tools">
        <div class="topology-counters" aria-label="Topology totals">
          <span
            ><strong>{{ topology.nodes.length }}</strong>
            {{ t("hardwareWorkspace.topology.nodes") }}</span
          >
          <span
            ><strong>{{ topology.edges.length }}</strong>
            {{ t("hardwareWorkspace.topology.edges") }}</span
          >
        </div>
        <nav
          class="layer-toolbar"
          :aria-label="t('hardwareWorkspace.topology.layerToolbar')"
        >
          <button
            v-for="layer in layerOptions"
            :key="layer"
            type="button"
            :class="[`layer-${layer}`, { active: activeLayer === layer }]"
            :aria-pressed="activeLayer === layer"
            :data-layer-filter="layer"
            @click="setLayer(layer)"
          >
            <span class="layer-swatch" aria-hidden="true" />
            {{ layerLabel(layer) }}
          </button>
        </nav>
      </div>
    </header>

    <div v-if="loading" class="topology-empty" role="status" aria-live="polite">
      <span class="pulse" />
      {{ t("hardwareWorkspace.topology.loading") }}
    </div>

    <div
      v-else-if="!topology"
      class="topology-empty topology-empty--off"
      role="status"
      data-testid="topology-unenergized"
    >
      <div class="unenergized-constellation" aria-hidden="true">
        <span class="constellation-orbit constellation-orbit--outer" />
        <span class="constellation-orbit constellation-orbit--inner" />
        <span class="constellation-node constellation-node--one" />
        <span class="constellation-node constellation-node--two" />
        <span class="constellation-node constellation-node--three" />
        <span class="constellation-core">
          <Cpu :size="28" :stroke-width="1.35" />
        </span>
      </div>

      <div class="unenergized-copy">
        <div class="unenergized-state">
          <Unplug :size="14" aria-hidden="true" />
          {{ t("hardwareWorkspace.topology.unenergized") }}
        </div>
        <h3>{{ t("hardwareWorkspace.topology.title") }}</h3>
        <p>{{ t("hardwareWorkspace.topology.unenergizedHint") }}</p>
      </div>

      <ol class="setup-sequence" aria-label="Hardware topology setup sequence">
        <li class="onboarding-step">
          <span class="setup-index">01</span>
          <Cpu :size="17" aria-hidden="true" />
          <span>
            <strong>{{ t("hardwareWorkspace.catalog.flightComputer") }}</strong>
            <small>{{ t("hardwareWorkspace.catalog.boardSelection") }}</small>
          </span>
        </li>
        <li class="onboarding-step">
          <span class="setup-index">02</span>
          <Link2 :size="17" aria-hidden="true" />
          <span>
            <strong>
              {{ t("hardwareWorkspace.identity.vehicle") }}
            </strong>
            <small>{{ t("hardwareWorkspace.identity.serverStamped") }}</small>
          </span>
        </li>
        <li class="onboarding-step">
          <span class="setup-index">03</span>
          <Plus :size="17" aria-hidden="true" />
          <span>
            <strong>{{ t("hardwareWorkspace.create.title") }}</strong>
            <small>{{ t("hardwareWorkspace.configuration") }}</small>
          </span>
        </li>
        <li class="onboarding-step">
          <span class="setup-index">04</span>
          <Network :size="17" aria-hidden="true" />
          <span>
            <strong>{{ t("hardwareWorkspace.topology.title") }}</strong>
            <small>{{ t("hardwareWorkspace.identity.serverStamped") }}</small>
          </span>
        </li>
      </ol>

      <div class="unenergized-footnote">
        <span class="footnote-rule" aria-hidden="true" />
        <span>{{ t("hardwareWorkspace.topology.dossier") }}</span>
        <span class="footnote-rule" aria-hidden="true" />
      </div>
    </div>

    <template v-else>
      <aside
        v-if="focusedEdge"
        class="connection-inspector"
        data-testid="topology-connection-details"
        aria-live="polite"
      >
        <div class="connection-identity">
          <span :class="`connection-kind kind-${focusedEdge.kind}`">
            {{ layerLabel(focusedEdge.kind) }}
          </span>
          <div>
            <span>{{ t("hardwareWorkspace.topology.connectionDetails") }}</span>
            <code dir="ltr">{{ focusedEdge.edge_id }}</code>
          </div>
        </div>
        <dl>
          <div
            v-for="detail in connectionDetails"
            :key="detail.key"
            :data-detail-field="detail.key"
          >
            <dt>{{ detail.label }}</dt>
            <dd>
              <code dir="ltr">{{ detail.value }}</code>
            </dd>
          </div>
          <div v-if="evidenceOverlay" data-detail-field="evidence">
            <dt>{{ t("hardwareWorkspace.topology.details.evidence") }}</dt>
            <dd>{{ evidenceStateLabel(focusedEdge) }}</dd>
          </div>
        </dl>
      </aside>

      <div
        class="topology-scroll"
        tabindex="0"
        :aria-label="t('hardwareWorkspace.topology.scrollLabel')"
      >
        <svg
          class="topology-map"
          :viewBox="`0 0 ${width} ${height}`"
          :style="{ minHeight: `${Math.min(height, 720)}px` }"
          role="img"
          :aria-label="t('hardwareWorkspace.topology.graphLabel')"
        >
          <defs>
            <pattern
              id="bench-grid"
              width="24"
              height="24"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M 24 0 L 0 0 0 24"
                fill="none"
                stroke="currentColor"
                stroke-opacity="0.055"
                stroke-width="1"
              />
            </pattern>
            <marker
              v-for="kind in ['data', 'power', 'control', 'pyro']"
              :id="`arrow-${kind}`"
              :key="kind"
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="5"
              markerHeight="5"
              orient="auto-start-reverse"
              :class="`arrow-${kind}`"
            >
              <path d="M 0 0 L 8 4 L 0 8 z" />
            </marker>
          </defs>

          <rect
            width="100%"
            height="100%"
            class="grid-plane"
            fill="url(#bench-grid)"
          />

          <g class="zone zone-data" aria-hidden="true">
            <rect x="26" y="58" width="270" :height="layout.mainBottom - 70" />
            <text x="44" y="84">
              {{ t("hardwareWorkspace.topology.zones.data") }}
            </text>
          </g>
          <g class="zone zone-board" aria-hidden="true">
            <rect x="410" y="58" width="360" :height="layout.mainBottom - 70" />
            <text x="430" y="84">
              {{ t("hardwareWorkspace.topology.zones.board") }}
            </text>
          </g>
          <g class="zone zone-control" aria-hidden="true">
            <rect x="884" y="58" width="270" :height="layout.mainBottom - 70" />
            <text x="904" y="84">
              {{ t("hardwareWorkspace.topology.zones.control") }}
            </text>
          </g>
          <g
            v-if="pyroZoneBounds"
            class="zone zone-pyro-isolation"
            aria-hidden="true"
          >
            <rect
              x="892"
              :y="pyroZoneBounds.y"
              width="254"
              :height="pyroZoneBounds.height"
            />
            <text x="910" :y="pyroZoneBounds.y + 20">
              {{ t("hardwareWorkspace.topology.lanes.pyro") }}
            </text>
          </g>
          <g
            v-if="topology.edges.some((edge) => edge.kind === 'power')"
            class="zone zone-power"
            aria-hidden="true"
          >
            <rect
              x="26"
              :y="layout.powerTop"
              width="1128"
              :height="height - layout.powerTop - 20"
            />
            <text x="44" :y="layout.powerTop + 28">
              {{ t("hardwareWorkspace.topology.zones.power") }}
            </text>
            <text
              x="1118"
              :y="layout.powerTop + 28"
              text-anchor="end"
              class="zone-note"
            >
              {{ t("hardwareWorkspace.topology.powerPlaneHint") }}
            </text>
          </g>

          <g
            v-for="edge in visibleEdges"
            :key="edge.edge_id"
            class="edge-target"
            :class="[
              `edge-${edge.kind}`,
              evidenceOverlay ? `evidence-${evidenceState(edge)}` : null,
              {
                selected: selectedEdgeId === edge.edge_id,
                dimmed: isEdgeDimmed(edge),
              },
            ]"
            role="button"
            tabindex="0"
            :aria-pressed="selectedEdgeId === edge.edge_id"
            :aria-label="
              t('hardwareWorkspace.topology.edgeAria', {
                kind: edge.kind,
                label: `${edgeLabel(edge)} · ${evidenceStateLabel(edge)}`,
              })
            "
            :data-edge-id="edge.edge_id"
            :data-layer="edge.kind"
            :data-bus-key="normalizedBusIdentity(edge)"
            :data-route="edgePath(edge)"
            @click="emit('selectEdge', edge)"
            @keydown="activateEdge(edge, $event)"
            @mouseenter="hoveredEdgeId = edge.edge_id"
            @mouseleave="
              hoveredEdgeId === edge.edge_id && (hoveredEdgeId = null)
            "
            @focus="hoveredEdgeId = edge.edge_id"
            @blur="hoveredEdgeId === edge.edge_id && (hoveredEdgeId = null)"
          >
            <path :d="edgePath(edge)" class="edge-hit" />
            <path
              :d="edgePath(edge)"
              class="edge-line"
              :marker-end="`url(#arrow-${edge.kind})`"
            />
            <g
              v-if="evidenceOverlay"
              :transform="`translate(${edgeMidpoint(edge).x}, ${edgeMidpoint(edge).y})`"
              class="evidence-marker"
              :class="`marker-${evidenceState(edge)}`"
              role="img"
              :aria-label="evidenceStateLabel(edge)"
            >
              <circle v-if="evidenceState(edge) === 'passed'" r="8" />
              <path
                v-else-if="evidenceState(edge) === 'failed'"
                d="M 0 -9 L 9 0 L 0 9 L -9 0 z"
              />
              <rect
                v-else-if="evidenceState(edge) === 'stale'"
                x="-8"
                y="-8"
                width="16"
                height="16"
                rx="2"
              />
              <circle v-else r="8" />
              <text y="3" text-anchor="middle">{{ evidenceSymbol(edge) }}</text>
            </g>
          </g>

          <g
            v-for="entry in visibleLayoutNodes"
            :key="entry.node.node_id"
            class="node-target"
            :class="[
              `node-${entry.node.kind}`,
              `zone-${entry.zone}`,
              {
                selected: selectedNodeId === entry.node.node_id,
                dimmed: isNodeDimmed(entry.node),
              },
            ]"
            role="button"
            tabindex="0"
            :aria-pressed="selectedNodeId === entry.node.node_id"
            :aria-label="
              t('hardwareWorkspace.topology.nodeAria', {
                kind: entry.node.kind,
                label: entry.node.label,
              })
            "
            :data-node-id="entry.node.node_id"
            :data-layout-zone="entry.zone"
            :data-layout-order="entry.order"
            :data-position="`${entry.x},${entry.y}`"
            :data-rail-row="entry.railRow"
            :transform="`translate(${entry.x}, ${entry.y})`"
            @click="emit('selectNode', entry.node)"
            @keydown="activateNode(entry.node, $event)"
            @mouseenter="hoveredNodeId = entry.node.node_id"
            @mouseleave="
              hoveredNodeId === entry.node.node_id && (hoveredNodeId = null)
            "
            @focus="hoveredNodeId = entry.node.node_id"
            @blur="
              hoveredNodeId === entry.node.node_id && (hoveredNodeId = null)
            "
          >
            <template v-if="entry.node.kind === 'board'">
              <rect
                :x="-BOARD_WIDTH / 2"
                :y="-boardHeight(entry.node.node_id) / 2"
                :width="BOARD_WIDTH"
                :height="boardHeight(entry.node.node_id)"
                rx="8"
                class="node-plate board-rack"
              />
              <line
                :x1="-BOARD_WIDTH / 2"
                :x2="BOARD_WIDTH / 2"
                :y1="-boardHeight(entry.node.node_id) / 2 + BOARD_HEADER_HEIGHT"
                :y2="-boardHeight(entry.node.node_id) / 2 + BOARD_HEADER_HEIGHT"
                class="board-divider"
              />
              <foreignObject
                :x="-BOARD_WIDTH / 2 + 18"
                :y="-boardHeight(entry.node.node_id) / 2 + 12"
                :width="BOARD_WIDTH - 36"
                height="42"
              >
                <div class="board-heading" :title="entry.node.label">
                  <Cpu :size="19" :stroke-width="1.6" aria-hidden="true" />
                  <span>
                    <strong>{{ entry.node.label }}</strong>
                    <small>{{
                      t("hardwareWorkspace.topology.boardPorts")
                    }}</small>
                  </span>
                </div>
              </foreignObject>
              <g
                v-for="(edge, portIndex) in boardPortEdges(entry.node.node_id)"
                :key="edge.edge_id"
                class="board-port-row"
                :class="[
                  `port-${edge.kind}`,
                  { 'port-filtered': !visibleEdgeIds.has(edge.edge_id) },
                ]"
                :aria-hidden="!visibleEdgeIds.has(edge.edge_id)"
                :data-port-edge-id="edge.edge_id"
                :transform="`translate(0, ${-boardHeight(entry.node.node_id) / 2 + BOARD_HEADER_HEIGHT + portIndex * PORT_ROW_HEIGHT})`"
              >
                <rect
                  :x="-BOARD_WIDTH / 2 + 10"
                  y="2"
                  :width="BOARD_WIDTH - 20"
                  :height="PORT_ROW_HEIGHT - 4"
                  rx="3"
                />
                <circle
                  :cx="-BOARD_WIDTH / 2 + 21"
                  :cy="PORT_ROW_HEIGHT / 2"
                  r="3"
                />
                <text
                  :x="-BOARD_WIDTH / 2 + 32"
                  :y="PORT_ROW_HEIGHT / 2 + 3"
                  class="port-label"
                >
                  {{ boardPortLabel(edge) }}
                </text>
                <text
                  :x="BOARD_WIDTH / 2 - 20"
                  :y="PORT_ROW_HEIGHT / 2 + 3"
                  text-anchor="end"
                  class="port-meta"
                >
                  {{ boardPortMeta(edge) }}
                </text>
              </g>
            </template>

            <template v-else-if="entry.node.kind === 'rail'">
              <rect
                :x="-RAIL_WIDTH / 2"
                :y="-RAIL_HEIGHT / 2"
                :width="RAIL_WIDTH"
                :height="RAIL_HEIGHT"
                rx="5"
                class="node-plate rail-bar"
              />
              <line
                :x1="-RAIL_WIDTH / 2 + 150"
                :x2="RAIL_WIDTH / 2 - 18"
                y1="0"
                y2="0"
                class="rail-conductor"
              />
              <foreignObject
                :x="-RAIL_WIDTH / 2 + 14"
                y="-15"
                width="126"
                height="30"
              >
                <div class="rail-identity" :title="entry.node.label">
                  <strong>{{ entry.node.label }}</strong>
                  <small
                    >{{ t("hardwareWorkspace.topology.rail") }}
                    {{ (entry.railRow ?? 0) + 1 }}</small
                  >
                </div>
              </foreignObject>
            </template>

            <template v-else>
              <rect
                :x="-NODE_WIDTH / 2"
                :y="-NODE_HEIGHT / 2"
                :width="NODE_WIDTH"
                :height="NODE_HEIGHT"
                rx="7"
                class="node-plate component-plate"
              />
              <rect
                :x="-NODE_WIDTH / 2"
                :y="-NODE_HEIGHT / 2"
                width="5"
                :height="NODE_HEIGHT"
                rx="2"
                class="node-zone-key"
              />
              <foreignObject
                :x="-NODE_WIDTH / 2 + 16"
                :y="-NODE_HEIGHT / 2 + 10"
                :width="NODE_WIDTH - 30"
                :height="NODE_HEIGHT - 18"
              >
                <div class="component-copy" :title="entry.node.label">
                  <strong>{{ entry.node.label }}</strong>
                  <code dir="ltr">{{ entry.node.node_id }}</code>
                </div>
              </foreignObject>
            </template>
          </g>
        </svg>
      </div>
    </template>

    <footer v-if="topology" class="topology-footer">
      <span>{{ t("hardwareWorkspace.topology.fingerprint") }}</span>
      <code dir="ltr" :title="topology.topology_fingerprint">{{
        topology.topology_fingerprint
      }}</code>
    </footer>
  </section>
</template>

<style scoped>
.topology-shell {
  position: relative;
  min-width: 0;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.09);
  border-radius: 14px;
  background: #080d10;
  box-shadow: 0 22px 58px rgb(0 0 0 / 0.34);
}

.topology-shell::before {
  position: absolute;
  z-index: 1;
  inset: 0 auto auto 0;
  width: 100%;
  height: 2px;
  background: #3299b7;
  content: "";
  opacity: 0.5;
  pointer-events: none;
}

.topology-header {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.2rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.075);
  background: #0c1216;
}

.topology-title-block {
  min-width: 12rem;
}

.eyebrow {
  margin: 0 0 0.25rem;
  color: #64c6e1;
  font: 600 0.67rem/1.2 var(--font-ui-sans);
  letter-spacing: 0.045em;
}

h2 {
  margin: 0;
  color: var(--color-text-primary, #f7f8f8);
  font: 560 1.08rem/1.25 var(--font-display-sans);
  letter-spacing: -0.015em;
}

.topology-header-tools,
.topology-counters,
.layer-toolbar {
  display: flex;
  align-items: center;
}

.topology-header-tools {
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0.55rem 0.85rem;
}

.topology-counters {
  gap: 0.35rem;
  color: #a9b4be;
  font: 0.68rem/1 var(--font-ui-sans);
}

.topology-counters span {
  padding: 0.34rem 0.48rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 5px;
  background: #10171b;
  white-space: nowrap;
}

.topology-counters strong {
  margin-inline-end: 0.18rem;
  color: #edf3f5;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-weight: 600;
}

.layer-toolbar {
  gap: 2px;
  padding: 3px;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 7px;
  background: #070b0e;
}

.layer-toolbar button {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  min-height: 30px;
  padding: 0.32rem 0.48rem;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: #94a0aa;
  font: 540 0.68rem/1 var(--font-ui-sans);
  cursor: pointer;
  transition:
    color 140ms ease,
    background 140ms ease,
    border-color 140ms ease;
}

.layer-toolbar button:hover {
  color: #e6edef;
  background: #11191d;
}

.layer-toolbar button.active {
  border-color: rgb(255 255 255 / 0.12);
  background: #182126;
  color: #f5f8f9;
}

.layer-swatch {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #78848e;
}

.layer-data .layer-swatch {
  background: #53c8e8;
}

.layer-power .layer-swatch {
  background: #d7b97d;
}

.layer-control .layer-swatch {
  background: #aaa4cc;
}

.layer-pyro .layer-swatch {
  width: 7px;
  height: 7px;
  border-radius: 1px;
  background: #df7979;
  transform: rotate(45deg);
}

.connection-inspector {
  display: grid;
  grid-template-columns: minmax(12rem, 0.8fr) minmax(0, 2.2fr);
  gap: 1rem;
  padding: 0.72rem 1.2rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.075);
  background: #0a1013;
}

.connection-identity {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  min-width: 0;
}

.connection-identity > div {
  min-width: 0;
}

.connection-identity > div > span,
.connection-identity code {
  display: block;
}

.connection-identity > div > span {
  margin-bottom: 0.2rem;
  color: #8f9ca6;
  font: 0.68rem/1.2 var(--font-ui-sans);
}

.connection-identity code {
  overflow: hidden;
  color: #edf3f5;
  font-size: 0.72rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.connection-kind {
  display: grid;
  place-items: center;
  min-width: 3.65rem;
  height: 2rem;
  border: 1px solid currentColor;
  border-radius: 4px;
  color: #91a0aa;
  font: 600 0.65rem/1 var(--font-ui-sans);
}

.connection-kind.kind-data {
  color: #61cce9;
}

.connection-kind.kind-power {
  color: #d7b97d;
}

.connection-kind.kind-control {
  color: #b4aed5;
}

.connection-kind.kind-pyro {
  color: #e98989;
}

.connection-inspector dl {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem 1rem;
  margin: 0;
}

.connection-inspector dl > div {
  min-width: 5.5rem;
}

.connection-inspector dt {
  margin-bottom: 0.17rem;
  color: #73818c;
  font: 0.61rem/1.1 var(--font-ui-sans);
}

.connection-inspector dd {
  margin: 0;
  color: #d7dfe3;
  font: 0.68rem/1.25 var(--font-ui-sans);
}

.connection-inspector dd code {
  color: inherit;
  font-size: inherit;
  white-space: normal;
  overflow-wrap: anywhere;
}

.topology-empty {
  min-height: 34rem;
  color: var(--color-text-secondary, #c2c9d8);
}

.topology-empty:not(.topology-empty--off) {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.8rem;
  padding: 2rem;
}

.topology-empty--off {
  position: relative;
  display: grid;
  grid-template-rows: auto auto auto auto;
  place-items: center;
  gap: 1.25rem;
  overflow: hidden;
  padding: 2.4rem clamp(1rem, 4vw, 3rem) 1.6rem;
  background-color: #090e11;
  background-image:
    linear-gradient(rgb(255 255 255 / 0.018) 1px, transparent 1px),
    linear-gradient(90deg, rgb(255 255 255 / 0.018) 1px, transparent 1px);
  background-size: 32px 32px;
}

.unenergized-constellation {
  position: relative;
  z-index: 1;
  width: 9rem;
  height: 9rem;
}

.constellation-orbit,
.constellation-core,
.constellation-node {
  position: absolute;
  border-radius: 50%;
}

.constellation-orbit {
  inset: 0;
  border: 1px solid rgb(190 149 84 / 0.22);
}

.constellation-orbit--inner {
  inset: 1.45rem;
  border-color: rgb(79 184 214 / 0.19);
}

.constellation-core {
  inset: 2.9rem;
  display: grid;
  place-items: center;
  border: 1px solid rgb(190 149 84 / 0.48);
  background: #0d1519;
  color: #d7b97d;
  box-shadow: 0 18px 38px rgb(0 0 0 / 0.42);
}

.constellation-node {
  width: 0.48rem;
  height: 0.48rem;
  border: 1px solid rgb(79 184 214 / 0.55);
  background: #0c171c;
}

.constellation-node--one {
  inset: 0.7rem auto auto 1.4rem;
}

.constellation-node--two {
  inset: 2.3rem 0.15rem auto auto;
}

.constellation-node--three {
  inset: auto auto 0.25rem 3.4rem;
}

.unenergized-copy {
  position: relative;
  z-index: 1;
  max-width: 34rem;
  text-align: center;
}

.unenergized-state {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  margin-bottom: 0.65rem;
  color: #d7b97d;
  font: 600 0.7rem/1 var(--font-display-sans);
}

.unenergized-copy h3 {
  margin: 0;
  color: var(--color-text-primary, #f7f8f8);
  font: 520 clamp(1.2rem, 2vw, 1.55rem)/1.2 var(--font-display-sans);
  letter-spacing: -0.02em;
}

.unenergized-copy p {
  max-width: 32rem;
  margin: 0.55rem auto 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.85rem/1.65 var(--font-ui-sans);
}

.setup-sequence {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  width: min(100%, 54rem);
  margin: 0;
  padding: 0;
  list-style: none;
}

.setup-sequence::before {
  position: absolute;
  z-index: -1;
  inset: 1.3rem 8% auto;
  height: 1px;
  background: #46616b;
  content: "";
}

.onboarding-step {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
  padding: 0.75rem 0.8rem;
  color: var(--color-text-muted, #8f98a6);
}

.setup-index {
  grid-column: 1 / -1;
  width: fit-content;
  margin-bottom: 0.25rem;
  padding: 0.25rem 0.38rem;
  border: 1px solid rgb(190 149 84 / 0.25);
  border-radius: 4px;
  background: #0a0e11;
  color: #d7b97d;
  font:
    600 0.61rem/1 "JetBrains Mono",
    ui-monospace,
    monospace;
}

.onboarding-step > svg {
  color: var(--color-accent, #4fb8d6);
}

.onboarding-step span:last-child {
  min-width: 0;
}

.onboarding-step strong,
.onboarding-step small {
  display: block;
}

.onboarding-step strong {
  color: var(--color-text-primary, #f7f8f8);
  font: 520 0.8125rem/1.35 var(--font-display-sans);
}

.onboarding-step small {
  margin-top: 0.18rem;
  overflow: hidden;
  color: var(--color-text-muted, #8f98a6);
  font: 0.75rem/1.4 var(--font-ui-sans);
  text-overflow: ellipsis;
}

.unenergized-footnote {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: min(100%, 30rem);
  color: var(--color-text-muted, #8f98a6);
  font:
    0.62rem/1 "JetBrains Mono",
    ui-monospace,
    monospace;
}

.footnote-rule {
  flex: 1;
  height: 1px;
  background: rgb(255 255 255 / 0.08);
}

.pulse {
  width: 0.48rem;
  height: 0.48rem;
  border-radius: 50%;
  background: var(--color-accent, #4fb8d6);
  animation: pulse 1.4s ease-in-out infinite;
}

.topology-scroll {
  overflow: auto;
  direction: ltr;
  outline: none;
  scrollbar-gutter: stable;
}

.topology-scroll:focus-visible {
  box-shadow: inset 0 0 0 2px var(--color-accent, #4fb8d6);
}

.topology-map {
  display: block;
  width: 100%;
  min-width: 980px;
  color: var(--color-text-muted, #8f98a6);
}

.grid-plane {
  color: var(--color-text-muted, #8f98a6);
}

.zone > rect {
  fill: rgb(255 255 255 / 0.012);
  stroke: rgb(255 255 255 / 0.075);
  stroke-dasharray: 3 5;
}

.zone > text {
  fill: #81909a;
  font: 600 10px/1 var(--font-ui-sans);
}

.zone-data > text {
  fill: #68bdd3;
}

.zone-control > text {
  fill: #aaa4cc;
}

.zone-pyro-isolation > rect {
  fill: rgb(117 37 37 / 0.045);
  stroke: rgb(223 121 121 / 0.28);
}

.zone-pyro-isolation > text {
  fill: #df8585;
}

.zone-board > rect {
  fill: rgb(44 111 129 / 0.025);
  stroke: rgb(83 200 232 / 0.12);
}

.zone-power > rect {
  fill: rgb(190 149 84 / 0.025);
  stroke: rgb(215 185 125 / 0.13);
}

.zone-power > text {
  fill: #c6aa74;
}

.zone .zone-note {
  fill: #7f7666;
  font-size: 9px;
  font-weight: 500;
}

.edge-target {
  outline: none;
  transition: opacity 140ms ease;
}

.edge-target.dimmed,
.node-target.dimmed {
  opacity: 0.16;
}

.edge-hit {
  fill: none;
  stroke: transparent;
  stroke-width: 16;
  cursor: pointer;
}

.edge-line {
  fill: none;
  stroke-linecap: square;
  stroke-linejoin: round;
  stroke-width: 1.7;
  opacity: 0.74;
  transition:
    opacity 140ms ease,
    stroke-width 140ms ease;
}

.edge-data .edge-line {
  stroke: #53c8e8;
}

.edge-power .edge-line {
  stroke: #d7b97d;
  stroke-width: 2;
}

.edge-control .edge-line {
  stroke: #aaa4cc;
  stroke-dasharray: 7 3;
}

.edge-pyro .edge-line {
  stroke: #df7979;
  stroke-dasharray: 3 3;
}

.arrow-data path {
  fill: #53c8e8;
}

.arrow-power path {
  fill: #d7b97d;
}

.arrow-control path {
  fill: #aaa4cc;
}

.arrow-pyro path {
  fill: #df7979;
}

.edge-target:hover .edge-line,
.edge-target:focus-visible .edge-line,
.edge-target.selected .edge-line {
  opacity: 1;
  stroke-width: 3.4;
}

.edge-target.selected .edge-line {
  stroke-dasharray: none;
}

.edge-target.selected .edge-hit {
  stroke: rgb(255 255 255 / 0.08);
  stroke-width: 18;
}

.evidence-marker > *:first-child {
  fill: #65717c;
  stroke: #06090b;
  stroke-width: 2;
}

.evidence-marker text {
  fill: #07100c;
  font: 700 9px/1 var(--font-ui-sans);
  pointer-events: none;
}

.marker-passed > *:first-child {
  fill: #57d798;
}

.marker-failed > *:first-child {
  fill: #f07a7a;
}

.marker-stale > *:first-child {
  fill: #d5a94f;
}

.marker-unmeasured > *:first-child {
  fill: #687580;
}

.evidence-passed .edge-line {
  stroke: #57d798;
}

.evidence-failed .edge-line {
  stroke: #f07a7a;
  stroke-dasharray: 4 4;
}

.evidence-stale .edge-line {
  stroke: #d5a94f;
  stroke-dasharray: 2 5;
}

.evidence-unmeasured .edge-line {
  opacity: 0.34;
}

.node-target {
  cursor: pointer;
  outline: none;
  transition: opacity 140ms ease;
}

.node-plate {
  fill: #11191e;
  stroke: #34414b;
  stroke-width: 1;
  transition:
    stroke 140ms ease,
    fill 140ms ease,
    stroke-width 140ms ease;
}

.component-plate {
  fill: #10171b;
}

.node-zone-key {
  fill: #77848d;
}

.zone-data .node-zone-key {
  fill: #53c8e8;
}

.zone-control .node-zone-key {
  fill: #aaa4cc;
}

.zone-pyro .node-zone-key {
  fill: #df7979;
}

.zone-power .node-zone-key {
  fill: #d7b97d;
}

.board-rack {
  fill: #0d171b;
  stroke: #4fb8d6;
  stroke-width: 1.5;
}

.board-divider {
  stroke: rgb(83 200 232 / 0.26);
  stroke-width: 1;
}

.board-heading {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  height: 100%;
  color: #61cce9;
  font-family: var(--font-ui-sans);
}

.board-heading span,
.board-heading strong,
.board-heading small {
  display: block;
  min-width: 0;
}

.board-heading strong {
  overflow: hidden;
  color: #f3f7f8;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.board-heading small {
  margin-top: 0.16rem;
  color: #80909a;
  font-size: 9px;
  line-height: 1.1;
}

.board-port-row rect {
  fill: #101d22;
  stroke: rgb(255 255 255 / 0.055);
}

.board-port-row circle {
  fill: #80909a;
}

.board-port-row.port-data circle {
  fill: #53c8e8;
}

.board-port-row.port-power circle {
  fill: #d7b97d;
}

.board-port-row.port-control circle {
  fill: #aaa4cc;
}

.board-port-row.port-pyro circle {
  fill: #df7979;
}

.board-port-row.port-filtered {
  opacity: 0.14;
}

.port-label,
.port-meta {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 8px;
}

.port-label {
  fill: #d5dfe3;
}

.port-meta {
  fill: #78868f;
}

.rail-bar {
  fill: #17140e;
  stroke: #8d713b;
}

.rail-conductor {
  stroke: #d7b97d;
  stroke-width: 3;
  opacity: 0.68;
}

.rail-identity {
  display: flex;
  flex-direction: column;
  justify-content: center;
  height: 100%;
  font-family: var(--font-ui-sans);
}

.rail-identity strong,
.rail-identity small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rail-identity strong {
  color: #eee2c7;
  font-size: 10px;
  font-weight: 600;
}

.rail-identity small {
  margin-top: 0.1rem;
  color: #927d56;
  font-size: 8px;
}

.component-copy {
  display: flex;
  flex-direction: column;
  justify-content: center;
  height: 100%;
  font-family: var(--font-ui-sans);
}

.component-copy strong {
  display: -webkit-box;
  overflow: hidden;
  color: #eef3f5;
  font-size: 11.5px;
  font-weight: 570;
  line-height: 1.28;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.component-copy code {
  display: block;
  overflow: hidden;
  margin-top: 0.22rem;
  color: #74828c;
  font-size: 8px;
  line-height: 1.15;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-target:hover .node-plate,
.node-target:focus-visible .node-plate,
.node-target.selected .node-plate {
  fill: #17242a;
  stroke: #f1f6f7;
  stroke-width: 2.2;
}

.node-target.selected .node-plate {
  stroke-dasharray: 6 2;
}

.node-target.selected .node-zone-key {
  fill: #f1f6f7;
}

.topology-footer {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 0.65rem;
  padding: 0.68rem 1.2rem;
  border-top: 1px solid rgb(255 255 255 / 0.07);
  background: #0a0f12;
  color: var(--color-text-muted, #8f98a6);
  font: 0.69rem/1.2 var(--font-ui-sans);
}

.topology-footer code {
  overflow: hidden;
  color: var(--color-text-secondary, #c2c9d8);
  font-size: 0.64rem;
  text-overflow: ellipsis;
  user-select: text;
  white-space: nowrap;
}

@keyframes pulse {
  50% {
    opacity: 0.35;
    transform: scale(0.75);
  }
}

@media (max-width: 900px) {
  .topology-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .topology-header-tools {
    justify-content: flex-start;
    width: 100%;
  }

  .connection-inspector {
    grid-template-columns: 1fr;
  }

  .topology-map {
    min-width: 980px;
  }
}

@media (max-width: 700px) {
  .topology-header {
    padding: 0.9rem;
  }

  .layer-toolbar {
    max-width: 100%;
    overflow-x: auto;
  }

  .layer-toolbar button {
    flex: 0 0 auto;
  }

  .connection-inspector {
    padding-inline: 0.9rem;
  }

  .topology-empty--off {
    min-height: 36rem;
    padding-inline: 1rem;
  }

  .setup-sequence {
    grid-template-columns: 1fr 1fr;
    gap: 0.35rem;
  }

  .setup-sequence::before {
    display: none;
  }

  .onboarding-step {
    border: 1px solid rgb(255 255 255 / 0.06);
    border-radius: 7px;
    background: rgb(255 255 255 / 0.018);
  }
}

@media (max-width: 420px) {
  .topology-shell {
    border-radius: 11px;
  }

  .topology-empty--off {
    min-height: 43rem;
  }

  .unenergized-constellation {
    width: 7.5rem;
    height: 7.5rem;
  }

  .constellation-core {
    inset: 2.35rem;
  }

  .setup-sequence {
    grid-template-columns: 1fr;
  }

  .onboarding-step {
    grid-template-columns: auto auto minmax(0, 1fr);
  }

  .setup-index {
    grid-column: auto;
    margin: 0;
  }

  .topology-footer {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .pulse {
    animation: none;
  }

  .edge-target,
  .edge-line,
  .node-target,
  .node-plate,
  .layer-toolbar button {
    transition: none;
  }
}
</style>
