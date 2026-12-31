"use client";

import { Handle, Position, useViewportStore, type NodeProps } from "@xyflow/react";
import { AnimatePresence, motion } from "framer-motion";
import { RotateCcw } from "lucide-react";
import { memo, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { ConceptFlowNode } from "@/lib/graphLayout";
import { buttonTap, EASE_OUT } from "@/lib/motion";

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

const STATUS_META = {
  mastered: {
    label: "Mastered",
    dot: "bg-[#10B981]",
    text: "text-[#059669] dark:text-[#34D399]",
    bar: "bg-[#10B981]",
    accentBar: "bg-[#10B981]",
  },
  in_progress: {
    label: "In Progress",
    dot: "bg-[#D97706] dark:bg-[#F59E0B]",
    text: "text-[#D97706] dark:text-[#F59E0B]",
    bar: "bg-[#D97706] dark:bg-[#F59E0B]",
    accentBar: "bg-[#D97706] dark:bg-[#F59E0B]",
  },
  unmastered: {
    label: "Not Started",
    dot: "bg-slate-400 dark:bg-slate-500",
    text: "text-slate-500 dark:text-slate-400",
    bar: "bg-[#4F46E5] dark:bg-[#6366F1]",
    accentBar: null,
  },
} as const;

function ConceptNodeCardComponent({ data }: NodeProps<ConceptFlowNode>) {
  const {
    concept,
    moduleLabel,
    difficultyTier,
    pMastery,
    masteryThreshold,
    status,
    isSelected,
    isOnRootGapTrace,
    isRootGap,
    traceDepth,
    direction,
    entranceIndex,
    workspaceId,
    onRetryPack,
  } = data;

  const isMobile = useSyncExternalStore(
    subscribeIsMobile,
    getIsMobileSnapshot,
    getIsMobileServerSnapshot
  );
  const isZoomedOut = useViewportStore((state) => state.transform[2] < 0.72);
  const isCompact = isMobile && isZoomedOut;
  const prevMasteryRef = useRef<number>(pMastery);
  const enteredWorkspaceRef = useRef<string | null>(null);
  const [pulseNonce, setPulseNonce] = useState(0);

  // Track entrance strictly once per workspaceId mount (never re-runs on hover or selection)
  const shouldAnimateEntrance = enteredWorkspaceRef.current !== workspaceId;
  useEffect(() => {
    enteredWorkspaceRef.current = workspaceId;
  }, [workspaceId]);

  // Pulse a soft emerald ring whenever a node newly crosses mastery_threshold
  useEffect(() => {
    const prev = prevMasteryRef.current;
    prevMasteryRef.current = pMastery;
    if (prev < masteryThreshold && pMastery >= masteryThreshold) {
      setPulseNonce((n) => n + 1);
    }
  }, [pMastery, masteryThreshold]);

  const meta = STATUS_META[status];
  const pct = Math.round(pMastery * 100);
  const barScale = Math.max(0.04, Math.min(1, pMastery));
  const targetPos = direction === "LR" ? Position.Left : Position.Top;
  const sourcePos = direction === "LR" ? Position.Right : Position.Bottom;

  const packStatus = concept.pack_status;
  const totalQs = Object.values(concept.question_counts_by_type ?? {}).reduce(
    (sum, n) => sum + (typeof n === "number" ? n : 0),
    0
  );

  // Reserve emerald strictly for Mastered; Ready pill stays a quiet neutral slate pill.
  const packBadge =
    packStatus === "ready"
      ? {
          label: `Ready · ${totalQs} Qs`,
          cls: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400",
        }
      : packStatus === "building"
        ? {
            label: "Building…",
            cls: "bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
          }
        : packStatus === "failed"
          ? {
              label: "Failed",
              cls: "bg-rose-50 text-rose-700 dark:bg-rose-500/15 dark:text-rose-400",
            }
          : packStatus === "queued"
            ? {
                label: "Queued",
                cls: "bg-slate-100 text-slate-500 dark:bg-slate-800/70 dark:text-slate-500",
              }
            : null;

  const stateRingClass = isRootGap
    ? "cge-node-card--root-gap"
    : isOnRootGapTrace
      ? "cge-node-card--trace"
      : isSelected
        ? "cge-node-card--selected"
        : status === "mastered"
          ? "cge-node-card--mastered"
          : "";

  const leftAccentColor =
    isRootGap || isOnRootGapTrace || packStatus === "failed"
      ? "bg-[#F43F5E]"
      : meta.accentBar;

  const isInProgressBeacon =
    status === "in_progress" &&
    packStatus !== "failed" &&
    !isRootGap &&
    !isOnRootGapTrace;

  const zoomedOutBorderClass =
    isRootGap || isOnRootGapTrace || isSelected || status === "mastered"
      ? ""
      : packStatus === "failed"
        ? "!border-rose-500/65 dark:!border-rose-500/65"
        : status === "in_progress"
          ? "!border-amber-500/65 dark:!border-amber-400/60"
          : "!border-slate-300 dark:!border-slate-600";

  const minHeightClass = packStatus === "failed" ? "min-h-[148px]" : "min-h-[112px]";

  const staggerDelay = Math.min(entranceIndex * 0.03, 0.36);

  return (
    <motion.div
      initial={shouldAnimateEntrance ? { opacity: 0 } : false}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.24, delay: shouldAnimateEntrance ? staggerDelay : 0, ease: EASE_OUT }}
      className="relative"
    >
      {/* Expanding emerald pulse ring on newly mastered node */}
      <AnimatePresence>
        {pulseNonce > 0 && (
          <motion.div
            key={pulseNonce}
            initial={{ opacity: 0.72, scale: 0.98 }}
            animate={{ opacity: 0, scale: 1.09 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.85, ease: EASE_OUT }}
            aria-hidden="true"
            className="pointer-events-none absolute -inset-1 rounded-xl ring-2 ring-[#10B981]"
          />
        )}
      </AnimatePresence>

      {/* Handles stay outside overflow-hidden card so connectors never clip */}
      <Handle
        type="target"
        position={targetPos}
        className="cge-star-handle !z-20 !h-[7px] !w-[7px]"
      />

      {/* Crisp flat-elevated Linear/Vercel card (physically stationary on hover) */}
      <div
        className={`cge-node-card flex w-[264px] flex-col justify-center ${minHeightClass} ${stateRingClass} ${
          isCompact ? zoomedOutBorderClass : ""
        }`}
      >
        {leftAccentColor && (
          <span
            aria-hidden="true"
            className={`absolute bottom-0 left-0 top-0 ${
              isCompact ? "w-[4px]" : "w-[3px]"
            } ${leftAccentColor}`}
          />
        )}

        {isCompact ? (
          <div className="flex flex-1 items-center justify-center gap-2.5 px-4 py-3 pl-5">
            <span
              aria-hidden="true"
              className={`h-3 w-3 shrink-0 rounded-full ${
                packStatus === "failed" ? "bg-[#F43F5E]" : meta.dot
              } ${isInProgressBeacon ? "cge-beacon-dot" : ""}`}
            />
            <h3 className="line-clamp-2 text-center text-[15.5px] font-bold leading-snug tracking-tight text-slate-900 dark:text-slate-50">
              {concept.name}
            </h3>
          </div>
        ) : (
        <div className="px-3.5 py-3 pl-4">
          {/* Top micro-metadata row */}
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="truncate text-[10px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {moduleLabel}
            </span>

            <div className="flex shrink-0 items-center gap-1">
              {isRootGap ? (
                <span className="rounded bg-[#F43F5E] px-1.5 py-0.5 text-[10px] font-semibold text-white">
                  Review First
                </span>
              ) : isOnRootGapTrace && traceDepth !== null ? (
                <span className="rounded bg-rose-50 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700 dark:bg-rose-500/15 dark:text-rose-300">
                  Step #{traceDepth}
                </span>
              ) : packBadge ? (
                <span
                  className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ${packBadge.cls}`}
                >
                  {packBadge.label}
                </span>
              ) : null}
            </div>
          </div>

          {/* Concept title — allows clean wrapping up to 2 lines, no raw snake_case slug */}
          <h3 className="mb-2.5 line-clamp-2 text-[13.5px] font-semibold leading-snug text-slate-900 dark:text-slate-100">
            {concept.name}
          </h3>

          {/* Compact status row + thin 3px progress bar */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className={`flex items-center gap-1.5 font-medium ${packStatus === "failed" ? "text-[#E11D48] dark:text-[#FB7185]" : meta.text}`}>
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    packStatus === "failed" ? "bg-[#F43F5E]" : meta.dot
                  } ${isInProgressBeacon ? "cge-beacon-dot" : ""}`}
                />
                {packStatus === "failed" ? "Pack failed" : meta.label}
              </span>
              <span className="font-mono text-[11px] font-semibold tabular-nums text-slate-700 dark:text-slate-200">
                {pct}%
              </span>
            </div>

            <div className="h-[3px] w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-slate-800">
              <motion.div
                className={`h-full w-full origin-left rounded-full ${
                  isRootGap ? "bg-[#F43F5E]" : meta.bar
                }`}
                initial={false}
                animate={{ scaleX: barScale }}
                transition={{ type: "spring", stiffness: 260, damping: 28 }}
              />
            </div>
          </div>

          {packStatus === "failed" && onRetryPack && (
            <motion.button
              type="button"
              whileTap={buttonTap}
              onClick={(event) => {
                event.stopPropagation();
                onRetryPack(concept.id);
              }}
              title={concept.pack_error ?? "Retry creating notes & questions"}
              className="nodrag nopan mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] font-semibold text-rose-700 transition hover:bg-rose-100 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300 dark:hover:bg-rose-500/20"
            >
              <RotateCcw className="h-3 w-3" />
              Retry Notes
            </motion.button>
          )}
        </div>
        )}
      </div>

      <Handle
        type="source"
        position={sourcePos}
        className="cge-star-handle !z-20 !h-[7px] !w-[7px]"
      />
    </motion.div>
  );
}

function areNodePropsEqual(
  prev: NodeProps<ConceptFlowNode>,
  next: NodeProps<ConceptFlowNode>
): boolean {
  const a = prev.data;
  const b = next.data;
  return (
    a.workspaceId === b.workspaceId &&
    a.concept.id === b.concept.id &&
    a.concept.name === b.concept.name &&
    a.concept.pack_status === b.concept.pack_status &&
    a.concept.pack_error === b.concept.pack_error &&
    a.concept.question_counts_by_type === b.concept.question_counts_by_type &&
    a.pMastery === b.pMastery &&
    a.masteryThreshold === b.masteryThreshold &&
    a.status === b.status &&
    a.isSelected === b.isSelected &&
    a.isOnRootGapTrace === b.isOnRootGapTrace &&
    a.isRootGap === b.isRootGap &&
    a.traceDepth === b.traceDepth &&
    a.direction === b.direction &&
    a.moduleLabel === b.moduleLabel &&
    a.difficultyTier === b.difficultyTier
  );
}

export const ConceptNodeCard = memo(ConceptNodeCardComponent, areNodePropsEqual);
