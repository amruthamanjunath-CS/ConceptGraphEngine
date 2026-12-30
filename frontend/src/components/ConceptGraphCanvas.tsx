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
import { ArrowDownUp, ArrowLeftRight, Maximize2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef } from "react";
import type {
  NodeMasteryRead,
  RootGapStep,
  WorkspaceGraphResponse,
} from "@/lib/api";
import {
  buildLayoutedGraph,
  type ConceptFlowNode,
  type LayoutDirection,
} from "@/lib/graphLayout";
import { ConceptNodeCard } from "./ConceptNodeCard";

const nodeTypes: NodeTypes = {
  conceptNode: ConceptNodeCard,
};

interface ConceptGraphCanvasProps {
  graph: WorkspaceGraphResponse;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  rootGapTrace: RootGapStep[];
  selectedNodeId: string | null;
  direction: LayoutDirection;
  fitViewTrigger?: string | number;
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
  fitViewTrigger,
  onDirectionChange,
  onSelectNode,
  onRetryNodePack,
  onClearRootGapTrace,
}: ConceptGraphCanvasProps) {
  const { fitView } = useReactFlow();
  const containerRef = useRef<HTMLDivElement>(null);
  const rafOuterRef = useRef<number | null>(null);
  const rafInnerRef = useRef<number | null>(null);
  const prevSizeRef = useRef<{ width: number; height: number }>({ width: 0, height: 0 });

  const { nodes, edges } = useMemo(
    () =>
      buildLayoutedGraph({
        graph,
        masteryByNodeId,
        rootGapTrace,
        selectedNodeId,
        direction,
        onRetryPack: onRetryNodePack,
      }),
    [graph, masteryByNodeId, rootGapTrace, selectedNodeId, direction, onRetryNodePack]
  );

  const cancelPendingFit = useCallback(() => {
    if (rafOuterRef.current !== null) {
      window.cancelAnimationFrame(rafOuterRef.current);
      rafOuterRef.current = null;
    }
    if (rafInnerRef.current !== null) {
      window.cancelAnimationFrame(rafInnerRef.current);
      rafInnerRef.current = null;
    }
  }, []);

  const scheduleFitView = useCallback(
    (duration = 280) => {
      cancelPendingFit();
      rafOuterRef.current = window.requestAnimationFrame(() => {
        rafOuterRef.current = null;
        rafInnerRef.current = window.requestAnimationFrame(() => {
          rafInnerRef.current = null;
          const el = containerRef.current;
          if (!el) return;
          const rect = el.getBoundingClientRect();
          if (rect.width < 16 || rect.height < 16) return;
          void fitView({ padding: 0.18, duration });
        });
      });
    },
    [cancelPendingFit, fitView]
  );

  useEffect(() => {
    scheduleFitView(280);
    return cancelPendingFit;
  }, [graph.workspace_id, direction, fitViewTrigger, scheduleFitView, cancelPendingFit]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") {
      return;
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const { width, height } = entry.contentRect;
      if (width < 16 || height < 16) {
        prevSizeRef.current = { width: 0, height: 0 };
        return;
      }

      const prev = prevSizeRef.current;
      const wasHidden = prev.width < 16 || prev.height < 16;
      const resizedMeaningfully =
        Math.abs(width - prev.width) > 8 || Math.abs(height - prev.height) > 8;

      prevSizeRef.current = { width, height };

      if (wasHidden || resizedMeaningfully) {
        scheduleFitView(wasHidden ? 240 : 280);
      }
    });

    observer.observe(el);
    return () => {
      observer.disconnect();
      cancelPendingFit();
    };
  }, [scheduleFitView, cancelPendingFit]);

  const thresholdPct = Math.round(graph.settings.mastery_threshold * 100);

  return (
    <div ref={containerRef} className="relative h-full w-full bg-zinc-950">
      <ReactFlow<ConceptFlowNode>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_event, node) => onSelectNode(node.id)}
        fitView
        fitViewOptions={{ padding: 0.18 }}
        minZoom={0.25}
        maxZoom={1.75}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        className="bg-zinc-950"
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#27272a" />
        <Controls
          showInteractive={false}
          className="!border-zinc-800 !bg-zinc-900/90 !text-zinc-200 [&>button]:!border-zinc-800 [&>button]:!bg-zinc-900 [&>button]:!fill-zinc-200 hover:[&>button]:!bg-zinc-800"
        />
        <MiniMap
          pannable
          zoomable
          nodeColor={(node) => {
            const data = node.data as ConceptFlowNode["data"] | undefined;
            if (!data) return "#3f3f46";
            if (data.isRootGap) return "#f43f5e";
            if (data.status === "mastered") return "#10b981";
            if (data.status === "in_progress") return "#f59e0b";
            return "#52525b";
          }}
          maskColor="rgba(9, 9, 11, 0.78)"
          className="!rounded-lg !border !border-zinc-800 !bg-zinc-900/90"
        />
      </ReactFlow>

      {/* Top-left Legend & Layout Controls */}
      <div className="pointer-events-none absolute left-4 top-4 flex flex-wrap items-center gap-2">
        <div className="pointer-events-auto flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800/90 bg-zinc-900/90 px-3.5 py-2 text-xs text-zinc-300 shadow-lg backdrop-blur">
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
            Mastered (&ge; {thresholdPct}%)
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-400" />
            In Progress
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-zinc-500" />
            Unmastered
          </span>
          {rootGapTrace.length > 0 && (
            <span className="flex items-center gap-1.5 text-rose-300">
              <span className="h-2.5 w-2.5 rounded-full bg-rose-500" />
              Root-Gap Trace
            </span>
          )}
        </div>

        <div className="pointer-events-auto flex items-center gap-1 rounded-xl border border-zinc-800/90 bg-zinc-900/90 p-1 shadow-lg backdrop-blur">
          <button
            type="button"
            onClick={() => onDirectionChange(direction === "TB" ? "LR" : "TB")}
            className="flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition hover:bg-zinc-800"
            title="Toggle DAG layout direction"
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
          </button>
          <button
            type="button"
            onClick={() => void fitView({ padding: 0.18, duration: 280 })}
            className="flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-zinc-300 transition hover:bg-zinc-800"
            title="Fit graph to screen"
          >
            <Maximize2 className="h-3.5 w-3.5" />
            Fit
          </button>
        </div>

        {rootGapTrace.length > 0 && (
          <button
            type="button"
            onClick={onClearRootGapTrace}
            className="pointer-events-auto flex items-center gap-1.5 rounded-xl border border-rose-500/50 bg-rose-950/85 px-3 py-2 text-xs font-medium text-rose-200 shadow-lg backdrop-blur transition hover:bg-rose-900/80"
          >
            <X className="h-3.5 w-3.5" />
            Clear Root-Gap Trace
          </button>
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
