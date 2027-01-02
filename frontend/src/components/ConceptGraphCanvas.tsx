"use client";

import "@xyflow/react/dist/style.css";

import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type NodeTypes,
} from "@xyflow/react";
import { motion } from "framer-motion";
import { ArrowDownUp, ArrowLeftRight, Maximize2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import type {
  NodeMasteryRead,
  RootGapStep,
  WorkspaceGraphResponse,
} from "@/lib/api";
import {
  buildFlowEdges,
  buildFlowNodes,
  computeGraphPositions,
  type ConceptFlowNode,
  type EdgeMarkerSet,
  type LayoutDirection,
} from "@/lib/graphLayout";
import { buttonTap } from "@/lib/motion";
import { ConceptNodeCard } from "./ConceptNodeCard";
import { ConstellationBackground } from "./ConstellationBackground";
import { useTheme } from "./ThemeProvider";

const MOBILE_MEDIA_QUERY = "(max-width: 767px)";

function subscribeIsMobile(onStoreChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mediaQuery = window.matchMedia(MOBILE_MEDIA_QUERY);
  mediaQuery.addEventListener("change", onStoreChange);
  return () => mediaQuery.removeEventListener("change", onStoreChange);
}

function getIsMobileSnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(MOBILE_MEDIA_QUERY).matches;
}

function getIsMobileServerSnapshot(): boolean {
  return false;
}

const nodeTypes: NodeTypes = {
  conceptNode: ConceptNodeCard,
};

interface ConceptGraphCanvasProps {
  graph: WorkspaceGraphResponse;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  direction: LayoutDirection;
  onDirectionChange: (dir: LayoutDirection) => void;
  onSelectNode: (nodeId: string) => void;
  onRetryNodePack?: (nodeId: string) => void;
  onClearRootGapTrace: () => void;
}

function GraphCanvasInner({
  graph,
  masteryByNodeId,
  rootGapTrace,
  selectedNodeId,
  direction,
  onDirectionChange,
  onSelectNode,
  onRetryNodePack,
  onClearRootGapTrace,
}: ConceptGraphCanvasProps) {
  const { isDark } = useTheme();
  const isMobile = useSyncExternalStore(
    subscribeIsMobile,
    getIsMobileSnapshot,
    getIsMobileServerSnapshot
  );
  const { fitView } = useReactFlow();
  const containerRef = useRef<HTMLDivElement>(null);
  const lastFittedWorkspaceIdRef = useRef<string | null>(null);
  const prevDirectionRef = useRef<LayoutDirection>(direction);

  // 1. Run dagre layout ONLY when graph structure or layout direction changes.
  const positions = useMemo(
    () => computeGraphPositions(graph, direction),
    [graph, direction]
  );

  // 2. Build nodes driven strictly by graph data, mastery, and selectedNodeId.
  const nodes = useMemo(
    () =>
      buildFlowNodes({
        graph,
        positions,
        masteryByNodeId,
        rootGapTrace,
        selectedNodeId,
        direction,
        onRetryPack: onRetryNodePack,
      }),
    [graph, positions, masteryByNodeId, rootGapTrace, selectedNodeId, direction, onRetryNodePack]
  );

  // Unique permanent marker IDs per state, theme & viewport — never mutated, never recreated on selection changes.
  const markerDefs = useMemo<EdgeMarkerSet>(() => {
    if (isMobile) {
      return isDark
        ? {
            base: "cge-arrow-mobile-inactive-dark",
            active: "cge-arrow-mobile-active-dark",
            trace: "cge-arrow-trace-dark",
          }
        : {
            base: "cge-arrow-mobile-inactive-light",
            active: "cge-arrow-mobile-active-light",
            trace: "cge-arrow-trace-light",
          };
    }
    return isDark
      ? {
          base: "cge-arrow-inactive-dark",
          active: "cge-arrow-active-dark",
          trace: "cge-arrow-trace-dark",
        }
      : {
          base: "cge-arrow-inactive-light",
          active: "cge-arrow-active-light",
          trace: "cge-arrow-trace-light",
        };
  }, [isDark, isMobile]);

  // 3. Single source of truth for arrow highlighting: selectedNodeId ONLY (non-interactive edges).
  const edges = useMemo(
    () =>
      buildFlowEdges({
        graph,
        rootGapTrace,
        selectedNodeId,
        isDark,
        isMobile,
        markerDefs,
      }),
    [graph, rootGapTrace, selectedNodeId, isDark, isMobile, markerDefs]
  );

  const runManualFitView = useCallback(
    (duration = 280) => {
      window.requestAnimationFrame(() => {
        const el = containerRef.current;
        if (!el) return;
        const rect = el.getBoundingClientRect();
        if (rect.width < 16 || rect.height < 16) return;
        void fitView({ padding: 0.18, duration });
      });
    },
    [fitView]
  );

  // Only auto-fit on (a) initial load of a different workspaceId
  useEffect(() => {
    if (lastFittedWorkspaceIdRef.current === graph.workspace_id) {
      return;
    }
    lastFittedWorkspaceIdRef.current = graph.workspace_id;
    runManualFitView(0);
  }, [graph.workspace_id, runManualFitView]);

  // Only auto-fit on (b) clicking the Vertical / Horizontal layout toggle
  useEffect(() => {
    if (prevDirectionRef.current === direction) {
      return;
    }
    prevDirectionRef.current = direction;
    runManualFitView(300);
  }, [direction, runManualFitView]);

  const handleNodeClick = useCallback(
    (_event: React.MouseEvent, node: ConceptFlowNode) => {
      onSelectNode(node.id);
    },
    [onSelectNode]
  );

  const thresholdPct = Math.round(graph.settings.mastery_threshold * 100);
  const dotColor = isDark ? "rgba(148, 163, 184, 0.14)" : "rgba(100, 116, 139, 0.18)";
  const maskColor = isDark ? "rgba(6, 10, 20, 0.78)" : "rgba(230, 238, 248, 0.78)";

  return (
    <div
      ref={containerRef}
      className="cge-react-flow relative isolate h-full w-full overflow-hidden"
    >
      {/* Constellation backdrop strictly scoped inside the Concept Graph panel behind React Flow */}
      <ConstellationBackground />

      {/* Permanent immutable SVG arrow marker definitions (unique IDs per state & theme) */}
      <svg
        aria-hidden="true"
        width="0"
        height="0"
        className="pointer-events-none absolute"
      >
        <defs>
          <marker
            id="cge-arrow-inactive-dark"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="28"
            markerHeight="28"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#334155"
              stroke="#334155"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-inactive-light"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="28"
            markerHeight="28"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#94A3B8"
              stroke="#94A3B8"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-active-dark"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="32"
            markerHeight="32"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#6366F1"
              stroke="#6366F1"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-active-light"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="32"
            markerHeight="32"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#4F46E5"
              stroke="#4F46E5"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-mobile-inactive-dark"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="32"
            markerHeight="32"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#818CF8"
              stroke="#818CF8"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-mobile-inactive-light"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="32"
            markerHeight="32"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#6366F1"
              stroke="#6366F1"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-mobile-active-dark"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="36"
            markerHeight="36"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#A5B4FC"
              stroke="#A5B4FC"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-mobile-active-light"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="36"
            markerHeight="36"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#4F46E5"
              stroke="#4F46E5"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-trace-dark"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="36"
            markerHeight="36"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#F43F5E"
              stroke="#F43F5E"
              strokeWidth="1"
            />
          </marker>
          <marker
            id="cge-arrow-trace-light"
            viewBox="-10 -10 20 20"
            refX="0"
            refY="0"
            markerWidth="36"
            markerHeight="36"
            orient="auto-start-reverse"
            markerUnits="userSpaceOnUse"
          >
            <polyline
              points="-5,-4 0,0 -5,4 -5,-4"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="#E11D48"
              stroke="#E11D48"
              strokeWidth="1"
            />
          </marker>
        </defs>
      </svg>

      <ReactFlow<ConceptFlowNode>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={handleNodeClick}
        fitViewOptions={{ padding: 0.18 }}
        minZoom={0.25}
        maxZoom={1.75}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        style={{ background: "transparent" }}
        className="relative z-10 bg-transparent"
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={22}
          size={1.1}
          color={dotColor}
          bgColor="transparent"
        />
        <Controls showInteractive={false} />
        <MiniMap
          pannable
          zoomable
          className="hidden md:block"
          nodeColor={(node) => {
            const data = node.data as ConceptFlowNode["data"] | undefined;
            if (!data) return isDark ? "#334155" : "#94A3B8";
            if (data.isRootGap) return isDark ? "#F43F5E" : "#E11D48";
            if (data.status === "mastered") return "#10B981";
            if (data.status === "in_progress") return isDark ? "#F59E0B" : "#D97706";
            return isDark ? "#334155" : "#CBD5E1";
          }}
          maskColor={maskColor}
        />
      </ReactFlow>

      {/* Top-left Legend & Layout Controls */}
      <div className="pointer-events-none absolute left-4 top-4 z-20 flex flex-wrap items-center gap-2">
        <div
          className="pointer-events-auto flex flex-wrap items-center gap-3 rounded-xl border border-border-subtle bg-surface/90 px-3.5 py-2 text-xs text-secondary"
          style={{ boxShadow: "var(--shadow-card)" }}
        >
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-mastered-bar" />
            Mastered (&ge; {thresholdPct}%)
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-bar" />
            In Progress
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-border-strong" />
            Not Started
          </span>
          {rootGapTrace.length > 0 && (
            <span className="flex items-center gap-1.5 font-medium text-rose-text">
              <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-rose-bar" />
              Review Path
            </span>
          )}
        </div>

        <div
          className="pointer-events-auto flex items-center gap-1 rounded-xl border border-border-subtle bg-surface/90 p-1"
          style={{ boxShadow: "var(--shadow-card)" }}
        >
          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => onDirectionChange(direction === "TB" ? "LR" : "TB")}
            className="flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-secondary transition hover:bg-hover hover:text-primary"
            title="Toggle layout direction"
          >
            {direction === "TB" ? (
              <>
                <ArrowDownUp className="h-3.5 w-3.5" />
                Vertical
              </>
            ) : (
              <>
                <ArrowLeftRight className="h-3.5 w-3.5" />
                Horizontal
              </>
            )}
          </motion.button>
          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => runManualFitView(280)}
            className="flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-secondary transition hover:bg-hover hover:text-primary"
            title="Fit graph to screen"
          >
            <Maximize2 className="h-3.5 w-3.5" />
            Fit
          </motion.button>
        </div>

        {rootGapTrace.length > 0 && (
          <motion.button
            type="button"
            initial={{ opacity: 0, scale: 0.94 }}
            animate={{ opacity: 1, scale: 1 }}
            whileTap={buttonTap}
            onClick={onClearRootGapTrace}
            className="pointer-events-auto flex items-center gap-1.5 rounded-xl border border-rose-border bg-rose-soft px-3 py-2 text-xs font-medium text-rose-text transition hover:opacity-90"
            style={{ boxShadow: "var(--shadow-card)" }}
          >
            <X className="h-3.5 w-3.5" />
            Clear Review Path
          </motion.button>
        )}
      </div>
    </div>
  );
}

export function ConceptGraphCanvas(props: ConceptGraphCanvasProps) {
  return (
    <ReactFlowProvider>
      <GraphCanvasInner {...props} />
    </ReactFlowProvider>
  );
}
