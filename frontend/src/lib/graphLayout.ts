import dagre from "@dagrejs/dagre";
import { MarkerType, type Edge, type EdgeMarkerType, type Node } from "@xyflow/react";
import type {
  ConceptNode,
  NodeMasteryRead,
  RootGapStep,
  WorkspaceGraphResponse,
} from "./api";

export type LayoutDirection = "TB" | "LR";
export type MasteryStatus = "mastered" | "in_progress" | "unmastered";

export interface ConceptFlowNodeData extends Record<string, unknown> {
  concept: ConceptNode;
  moduleLabel: string;
  difficultyTier: number | null;
  tags: string[];
  pMastery: number;
  masteryThreshold: number;
  attempts: number;
  correctAttempts: number;
  status: MasteryStatus;
  isSelected: boolean;
  isOnRootGapTrace: boolean;
  isRootGap: boolean;
  traceDepth: number | null;
  direction: LayoutDirection;
  entranceIndex: number;
  workspaceId: string;
  onRetryPack?: (nodeId: string) => void;
}

export type ConceptFlowNode = Node<ConceptFlowNodeData, "conceptNode">;

export interface EdgeMarkerSet {
  base: EdgeMarkerType;
  active: EdgeMarkerType;
  trace: EdgeMarkerType;
}

export interface NodePosition {
  x: number;
  y: number;
}

const NODE_WIDTH = 264;
const NODE_HEIGHT = 112;
const NODE_HEIGHT_FAILED = 148;

export function getDifficultyTier(node: ConceptNode): number | null {
  const raw = node.metadata_json?.difficulty_tier;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

export function getNodeTags(node: ConceptNode): string[] {
  const raw = node.metadata_json?.tags;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw
    .map((item) => (typeof item === "string" ? item.trim() : ""))
    .filter((item) => item.length > 0);
}

/**
 * Derive a module/topic grouping label dynamically from ConceptNode metadata_json.
 */
export function extractModuleLabel(node: ConceptNode): string {
  const rawModule = node.metadata_json?.module;
  if (typeof rawModule === "string" && rawModule.trim()) {
    return rawModule.trim();
  }
  const tags = getNodeTags(node);
  if (tags.length > 0) {
    return tags[0]
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (ch) => ch.toUpperCase());
  }
  const tier = getDifficultyTier(node);
  if (tier !== null) {
    return "Topic";
  }
  return "Core";
}

export function getMasteryStatus(
  mastery: NodeMasteryRead | undefined,
  threshold: number,
  pInit: number
): MasteryStatus {
  const pMastery = mastery?.p_mastery ?? pInit;
  if (pMastery >= threshold) {
    return "mastered";
  }
  if ((mastery?.attempts ?? 0) > 0) {
    return "in_progress";
  }
  return "unmastered";
}

/**
 * Compute deterministic dagre positions ONLY when graph structure or layout direction changes.
 */
export function computeGraphPositions(
  graph: WorkspaceGraphResponse,
  direction: LayoutDirection
): Map<string, NodePosition> {
  const dagreGraph = new dagre.graphlib.Graph();
  dagreGraph.setDefaultEdgeLabel(() => ({}));
  dagreGraph.setGraph({
    rankdir: direction,
    nodesep: 48,
    ranksep: 84,
    marginx: 32,
    marginy: 32,
  });

  for (const node of graph.nodes) {
    dagreGraph.setNode(node.id, {
      width: NODE_WIDTH,
      height: node.pack_status === "failed" ? NODE_HEIGHT_FAILED : NODE_HEIGHT,
    });
  }
  for (const edge of graph.edges) {
    dagreGraph.setEdge(edge.source_node_id, edge.target_node_id);
  }

  dagre.layout(dagreGraph);

  const positions = new Map<string, NodePosition>();
  for (const concept of graph.nodes) {
    const positioned = dagreGraph.node(concept.id) as { x: number; y: number } | undefined;
    const nodeHeight = concept.pack_status === "failed" ? NODE_HEIGHT_FAILED : NODE_HEIGHT;
    positions.set(concept.id, {
      x: (positioned?.x ?? 0) - NODE_WIDTH / 2,
      y: (positioned?.y ?? 0) - nodeHeight / 2,
    });
  }
  return positions;
}

/**
 * Build React Flow nodes from precomputed positions (decoupled from hoveredNodeId so hover never recreates nodes).
 */
export function buildFlowNodes(params: {
  graph: WorkspaceGraphResponse;
  positions: Map<string, NodePosition>;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  direction: LayoutDirection;
  onRetryPack?: (nodeId: string) => void;
}): ConceptFlowNode[] {
  const {
    graph,
    positions,
    masteryByNodeId,
    rootGapTrace,
    selectedNodeId,
    direction,
    onRetryPack,
  } = params;

  const traceByNodeId = new Map<string, RootGapStep>();
  for (const step of rootGapTrace) {
    traceByNodeId.set(step.node_id, step);
  }
  const rootGapNodeId =
    rootGapTrace.length > 0 ? rootGapTrace[rootGapTrace.length - 1].node_id : null;

  return graph.nodes.map((concept, index) => {
    const position = positions.get(concept.id) ?? { x: 0, y: 0 };
    const mastery = masteryByNodeId.get(concept.id);
    const pMastery = mastery?.p_mastery ?? graph.settings.p_init;
    const traceStep = traceByNodeId.get(concept.id);

    return {
      id: concept.id,
      type: "conceptNode",
      position,
      data: {
        concept,
        moduleLabel: extractModuleLabel(concept),
        difficultyTier: getDifficultyTier(concept),
        tags: getNodeTags(concept),
        pMastery,
        masteryThreshold: graph.settings.mastery_threshold,
        attempts: mastery?.attempts ?? 0,
        correctAttempts: mastery?.correct_attempts ?? 0,
        status: getMasteryStatus(
          mastery,
          graph.settings.mastery_threshold,
          graph.settings.p_init
        ),
        isSelected: concept.id === selectedNodeId,
        isOnRootGapTrace: traceStep !== undefined,
        isRootGap: concept.id === rootGapNodeId,
        traceDepth: traceStep?.depth ?? null,
        direction,
        entranceIndex: index,
        workspaceId: graph.workspace_id,
        onRetryPack,
      },
    };
  });
}

/**
 * Build strictly non-interactive React Flow edges driven ONLY by selectedNodeId (single source of truth).
 */
export function buildFlowEdges(params: {
  graph: WorkspaceGraphResponse;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  hoveredNodeId?: string | null;
  isDark: boolean;
  isMobile?: boolean;
  markerDefs?: EdgeMarkerSet;
}): Edge[] {
  const { graph, rootGapTrace, selectedNodeId, isDark, isMobile = false, markerDefs } = params;

  const traceEdgePairs = new Set<string>();
  for (let i = 0; i < rootGapTrace.length - 1; i += 1) {
    const dependent = rootGapTrace[i];
    const prereq = rootGapTrace[i + 1];
    traceEdgePairs.add(`${prereq.node_id}->${dependent.node_id}`);
  }

  const baseEdgeColor = isMobile
    ? isDark
      ? "#818CF8"
      : "#6366F1"
    : isDark
      ? "#334155"
      : "#94A3B8";
  const activeEdgeColor = isMobile
    ? isDark
      ? "#A5B4FC"
      : "#4F46E5"
    : isDark
      ? "#6366F1"
      : "#4F46E5";
  const traceEdgeColor = isDark ? "#F43F5E" : "#E11D48";
  const traceLabelFill = isDark ? "#FDA4AF" : "#BE123C";
  const traceLabelBg = isDark ? "#0F172A" : "#FFFFFF";

  const resolvedMarkers: EdgeMarkerSet = markerDefs ?? {
    base: {
      type: MarkerType.ArrowClosed,
      color: baseEdgeColor,
      width: isMobile ? 15 : 13,
      height: isMobile ? 15 : 13,
    },
    active: {
      type: MarkerType.ArrowClosed,
      color: activeEdgeColor,
      width: isMobile ? 18 : 16,
      height: isMobile ? 18 : 16,
    },
    trace: { type: MarkerType.ArrowClosed, color: traceEdgeColor, width: 18, height: 18 },
  };

  const hasSelection = selectedNodeId !== null;

  return graph.edges.map((edge) => {
    const isTraceEdge = traceEdgePairs.has(`${edge.source_node_id}->${edge.target_node_id}`);
    const isConnected = Boolean(
      selectedNodeId &&
        (edge.source_node_id === selectedNodeId || edge.target_node_id === selectedNodeId)
    );

    let strokeColor = baseEdgeColor;
    let strokeWidth = isMobile ? 2 : 1.5;
    let edgeClassName = isMobile ? "cge-edge-mobile-idle" : "cge-edge-idle";
    let markerEnd: EdgeMarkerType = resolvedMarkers.base;

    if (isTraceEdge) {
      strokeColor = traceEdgeColor;
      strokeWidth = 2.5;
      edgeClassName = "root-gap-edge-pulse cge-edge-active";
      markerEnd = resolvedMarkers.trace;
    } else if (isConnected) {
      strokeColor = activeEdgeColor;
      strokeWidth = isMobile ? 2.5 : 2;
      edgeClassName = "cge-edge-active";
      markerEnd = resolvedMarkers.active;
    } else if (hasSelection && !isMobile) {
      edgeClassName = "cge-edge-dimmed";
    }

    return {
      id: edge.id,
      source: edge.source_node_id,
      target: edge.target_node_id,
      animated: false,
      selectable: false,
      focusable: false,
      interactionWidth: 0,
      className: edgeClassName,
      zIndex: isTraceEdge ? 20 : isConnected ? 15 : 1,
      label: isTraceEdge ? `gap path (${edge.weight.toFixed(2)})` : undefined,
      labelStyle: isTraceEdge
        ? { fill: traceLabelFill, fontSize: 11, fontWeight: 600 }
        : undefined,
      labelBgStyle: isTraceEdge
        ? { fill: traceLabelBg, fillOpacity: 0.94, stroke: traceEdgeColor, strokeWidth: 0.75 }
        : undefined,
      labelBgPadding: isTraceEdge ? [6, 3] : undefined,
      labelBgBorderRadius: isTraceEdge ? 6 : undefined,
      style: {
        stroke: strokeColor,
        strokeWidth,
      },
      markerEnd,
    };
  });
}

export function buildLayoutedGraph(params: {
  graph: WorkspaceGraphResponse;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  hoveredNodeId?: string | null;
  direction: LayoutDirection;
  isDark?: boolean;
  onRetryPack?: (nodeId: string) => void;
}): { nodes: ConceptFlowNode[]; edges: Edge[] } {
  const positions = computeGraphPositions(params.graph, params.direction);
  return {
    nodes: buildFlowNodes({
      graph: params.graph,
      positions,
      masteryByNodeId: params.masteryByNodeId,
      rootGapTrace: params.rootGapTrace,
      selectedNodeId: params.selectedNodeId,
      direction: params.direction,
      onRetryPack: params.onRetryPack,
    }),
    edges: buildFlowEdges({
      graph: params.graph,
      rootGapTrace: params.rootGapTrace,
      selectedNodeId: params.selectedNodeId,
      hoveredNodeId: params.hoveredNodeId ?? null,
      isDark: params.isDark ?? true,
    }),
  };
}
