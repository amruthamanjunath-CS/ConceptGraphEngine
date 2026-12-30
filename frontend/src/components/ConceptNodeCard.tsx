"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { RotateCcw } from "lucide-react";
import { memo } from "react";
import type { ConceptFlowNode } from "@/lib/graphLayout";

const STATUS_STYLES = {
  mastered: {
    container: "border-emerald-500/70 bg-emerald-950/35 hover:border-emerald-400",
    badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
    bar: "bg-emerald-400",
    label: "Mastered",
  },
  in_progress: {
    container: "border-amber-500/70 bg-amber-950/30 hover:border-amber-400",
    badge: "bg-amber-500/20 text-amber-300 border-amber-500/40",
    bar: "bg-amber-400",
    label: "In Progress",
  },
  unmastered: {
    container: "border-zinc-700 bg-zinc-900/90 hover:border-zinc-500",
    badge: "bg-zinc-800 text-zinc-300 border-zinc-700",
    bar: "bg-sky-400",
    label: "Unmastered",
  },
} as const;

function ConceptNodeCardComponent({ data }: NodeProps<ConceptFlowNode>) {
  const {
    concept,
    moduleLabel,
    difficultyTier,
    pMastery,
    status,
    isSelected,
    isOnRootGapTrace,
    isRootGap,
    traceDepth,
    direction,
    onRetryPack,
  } = data;

  const palette = STATUS_STYLES[status];
  const pct = Math.round(pMastery * 100);
  const targetPos = direction === "LR" ? Position.Left : Position.Top;
  const sourcePos = direction === "LR" ? Position.Right : Position.Bottom;

  const packStatus = concept.pack_status;
  const totalQs = Object.values(concept.question_counts_by_type ?? {}).reduce(
    (sum, n) => sum + (typeof n === "number" ? n : 0),
    0
  );
  const packBadge =
    packStatus === "ready"
      ? { label: `Ready · ${totalQs} Qs`, cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" }
      : packStatus === "building"
        ? { label: "Building…", cls: "bg-sky-500/15 text-sky-300 border-sky-500/30" }
        : packStatus === "failed"
          ? { label: "Pack Failed", cls: "bg-rose-500/15 text-rose-300 border-rose-500/30" }
          : packStatus === "queued"
            ? { label: "Queued", cls: "bg-zinc-800 text-zinc-400 border-zinc-700" }
            : null;

  let ringClass = "";
  if (isRootGap) {
    ringClass =
      "ring-2 ring-rose-500 border-rose-500 bg-rose-950/45 shadow-lg shadow-rose-950/60";
  } else if (isOnRootGapTrace) {
    ringClass = "ring-2 ring-rose-400/75 border-rose-400/80 bg-rose-950/25";
  } else if (isSelected) {
    ringClass = "ring-2 ring-sky-400 border-sky-400";
  }

  return (
    <div
      className={`w-[264px] rounded-xl border p-3.5 text-left shadow-md backdrop-blur transition ${palette.container} ${ringClass}`}
    >
      <Handle
        type="target"
        position={targetPos}
        className="!h-2.5 !w-2.5 !border-zinc-950 !bg-zinc-400"
      />

      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="truncate rounded-md border border-zinc-700/80 bg-zinc-950/70 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wider text-zinc-300">
          {moduleLabel}
        </span>

        <div className="flex shrink-0 items-center gap-1">
          {difficultyTier !== null && (
            <span className="rounded bg-zinc-800/90 px-1.5 py-0.5 text-[10px] font-medium text-zinc-300">
              T{difficultyTier}
            </span>
          )}
          {isRootGap ? (
            <span className="rounded bg-rose-500 px-1.5 py-0.5 text-[10px] font-semibold text-white">
              Root Gap
            </span>
          ) : isOnRootGapTrace && traceDepth !== null ? (
            <span className="rounded bg-rose-500/25 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
              Trace #{traceDepth}
            </span>
          ) : null}
        </div>
      </div>

      <div className="mb-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="truncate text-sm font-semibold text-zinc-100">{concept.name}</div>
          {packBadge && (
            <span
              className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-medium ${packBadge.cls}`}
            >
              {packBadge.label}
            </span>
          )}
        </div>
        <div className="truncate font-mono text-[11px] text-zinc-400">
          {concept.concept_key}
        </div>
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-[11px]">
          <span className={`rounded border px-1.5 py-0.5 font-medium ${palette.badge}`}>
            {palette.label}
          </span>
          <span className="font-mono font-semibold text-zinc-200">{pct}%</span>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
          <div
            className={`h-full rounded-full transition-all duration-300 ${
              isRootGap ? "bg-rose-500" : palette.bar
            }`}
            style={{ width: `${Math.max(4, Math.min(100, pct))}%` }}
          />
        </div>
      </div>

      {packStatus === "failed" && onRetryPack && (
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onRetryPack(concept.id);
          }}
          title={concept.pack_error ?? "Retry building this study pack"}
          className="nodrag nopan mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-lg border border-rose-500/50 bg-rose-950/60 px-2.5 py-1.5 text-[11px] font-semibold text-rose-100 transition hover:bg-rose-900/70"
        >
          <RotateCcw className="h-3 w-3" />
          Retry Study Pack
        </button>
      )}

      <Handle
        type="source"
        position={sourcePos}
        className="!h-2.5 !w-2.5 !border-zinc-950 !bg-zinc-400"
      />
    </div>
  );
}

export const ConceptNodeCard = memo(ConceptNodeCardComponent);
