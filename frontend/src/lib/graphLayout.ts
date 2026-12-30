import dagre from "@dagrejs/dagre";
import { MarkerType, type Edge, type Node } from "@xyflow/react";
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
  onRetryPack?: (nodeId: string) => void;
}

export type ConceptFlowNode = Node<ConceptFlowNodeData, "conceptNode">;

const NODE_WIDTH = 264;
const NODE_HEIGHT = 118;
const NODE_HEIGHT_FAILED = 154;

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
    return `Tier ${tier}`;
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

export function buildLayoutedGraph(params: {
  graph: WorkspaceGraphResponse;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  direction: LayoutDirection;
  onRetryPack?: (nodeId: string) => void;
}): { nodes: ConceptFlowNode[]; edges: Edge[] } {
  const { graph, masteryByNodeId, rootGapTrace, selectedNodeId, direction, onRetryPack } =
    params;

  const traceByNodeId = new Map<string, RootGapStep>();
  for (const step of rootGapTrace) {
    traceByNodeId.set(step.node_id, step);
  }
  const rootGapNodeId =
    rootGapTrace.length > 0 ? rootGapTrace[rootGapTrace.length - 1].node_id : null;

  // Consecutive steps in root_gap_trace walk backward: trace[i] (dependent) <- trace[i+1] (prereq)
  const traceEdgePairs = new Set<string>();
  for (let i = 0; i < rootGapTrace.length - 1; i += 1) {
    const dependent = rootGapTrace[i];
    const prereq = rootGapTrace[i + 1];
    traceEdgePairs.add(`${prereq.node_id}->${dependent.node_id}`);
  }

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

  const flowNodes: ConceptFlowNode[] = graph.nodes.map((concept) => {
    const positioned = dagreGraph.node(concept.id) as { x: number; y: number } | undefined;
    const nodeHeight = concept.pack_status === "failed" ? NODE_HEIGHT_FAILED : NODE_HEIGHT;
    const x = (positioned?.x ?? 0) - NODE_WIDTH / 2;
    const y = (positioned?.y ?? 0) - nodeHeight / 2;
    const mastery = masteryByNodeId.get(concept.id);
    const pMastery = mastery?.p_mastery ?? graph.settings.p_init;
    const traceStep = traceByNodeId.get(concept.id);

    return {
      id: concept.id,
      type: "conceptNode",
      position: { x, y },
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
        onRetryPack,
      },
    };
  });

  const flowEdges: Edge[] = graph.edges.map((edge) => {
    const isTraceEdge = traceEdgePairs.has(`${edge.source_node_id}->${edge.target_node_id}`);
    const strokeColor = isTraceEdge ? "#f43f5e" : "#52525b";

    return {
      id: edge.id,
      source: edge.source_node_id,
      target: edge.target_node_id,
      animated: isTraceEdge,
      label: isTraceEdge ? `gap path (${edge.weight.toFixed(2)})` : undefined,
      labelStyle: isTraceEdge
        ? { fill: "#fda4af", fontSize: 11, fontWeight: 600 }
        : undefined,
      labelBgStyle: isTraceEdge
        ? { fill: "#18181b", fillOpacity: 0.9 }
        : undefined,
      style: {
        stroke: strokeColor,
        strokeWidth: isTraceEdge ? 3 : 1.5,
      },
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color: strokeColor,
        width: isTraceEdge ? 20 : 16,
        height: isTraceEdge ? 20 : 16,
      },
    };
  });

  return { nodes: flowNodes, edges: flowEdges };
}
