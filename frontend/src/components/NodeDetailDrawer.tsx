"use client";

import { ArrowRight, BookOpen, Lock, Play, RotateCcw, Sparkles, X } from "lucide-react";
import type {
  ConceptNode,
  NodeMasteryRead,
  WorkspaceGraphResponse,
} from "@/lib/api";
import { SimpleMarkdown } from "@/components/SimpleMarkdown";
import {
  extractModuleLabel,
  getDifficultyTier,
  getMasteryStatus,
  getNodeTags,
} from "@/lib/graphLayout";

interface NodeDetailDrawerProps {
  node: ConceptNode | null;
  graph: WorkspaceGraphResponse;
  masteryByNodeId: Map<string, NodeMasteryRead>;
  onClose: () => void;
  onSelectNode: (nodeId: string) => void;
  onStartDiagnostic: (nodeId: string) => void;
  onPrioritizeNode?: (nodeId: string) => void;
  onRetryPack?: (nodeId: string) => void;
}

export function NodeDetailDrawer({
  node,
  graph,
  masteryByNodeId,
  onClose,
  onSelectNode,
  onStartDiagnostic,
  onPrioritizeNode,
  onRetryPack,
}: NodeDetailDrawerProps) {
  if (!node) {
    return null;
  }

  const nodeById = new Map(graph.nodes.map((n) => [n.id, n]));
  const mastery = masteryByNodeId.get(node.id);
  const pMastery = mastery?.p_mastery ?? graph.settings.p_init;
  const masteryPct = Math.round(pMastery * 100);
  const thresholdPct = Math.round(graph.settings.mastery_threshold * 100);
  const status = getMasteryStatus(
    mastery,
    graph.settings.mastery_threshold,
    graph.settings.p_init
  );
  const moduleLabel = extractModuleLabel(node);
  const difficultyTier = getDifficultyTier(node);
  const tags = getNodeTags(node);

  const prerequisites = graph.edges.filter((e) => e.target_node_id === node.id);
  const dependents = graph.edges.filter((e) => e.source_node_id === node.id);
  const totalQuestions = Object.values(node.question_counts_by_type ?? {}).reduce(
    (sum, n) => sum + (typeof n === "number" ? n : 0),
    0
  );
  const packStatus = node.pack_status ?? "queued";

  const statusBadge =
    status === "mastered"
      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
      : status === "in_progress"
        ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
        : "border-zinc-700 bg-zinc-800 text-zinc-300";

  const statusText =
    status === "mastered"
      ? "Mastered"
      : status === "in_progress"
        ? "In Progress"
        : "Unmastered";

  return (
    <aside
      aria-label="Concept details"
      className="flex h-full w-full max-w-md flex-col border-l border-zinc-800 bg-zinc-900/95 backdrop-blur-xl"
    >
      <div className="flex items-start justify-between gap-3 border-b border-zinc-800 px-5 py-4">
        <div className="min-w-0">
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            <span className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wider text-zinc-300">
              {moduleLabel}
            </span>
            {difficultyTier !== null && (
              <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-medium text-zinc-300">
                Tier {difficultyTier}
              </span>
            )}
            <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold ${statusBadge}`}>
              {statusText}
            </span>
            <span
              className={`rounded border px-2 py-0.5 text-[10px] font-medium ${
                packStatus === "ready"
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : packStatus === "building"
                    ? "border-sky-500/40 bg-sky-500/10 text-sky-300"
                    : packStatus === "failed"
                      ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                      : "border-zinc-700 bg-zinc-800 text-zinc-400"
              }`}
            >
              {packStatus === "ready"
                ? `Ready · ${totalQuestions} Qs`
                : packStatus === "building"
                  ? "Building Pack…"
                  : packStatus === "failed"
                    ? "Pack Failed"
                    : "Queued"}
            </span>
          </div>
          <h2 className="truncate text-lg font-semibold text-zinc-100">{node.name}</h2>
          <p className="truncate font-mono text-xs text-zinc-400">{node.concept_key}</p>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
          aria-label="Close concept drawer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-6 overflow-y-auto px-5 py-5">
        {/* Mastery Progress Card */}
        <section className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-4">
          <div className="mb-2 flex items-baseline justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-zinc-400">
              Current Mastery (p_mastery)
            </span>
            <span className="font-mono text-xl font-semibold text-zinc-100">
              {masteryPct}%
            </span>
          </div>

          <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-zinc-800">
            <div
              className={`h-full rounded-full transition-all duration-300 ${
                status === "mastered"
                  ? "bg-emerald-400"
                  : status === "in_progress"
                    ? "bg-amber-400"
                    : "bg-sky-400"
              }`}
              style={{ width: `${Math.max(3, Math.min(100, masteryPct))}%` }}
            />
            <div
              className="absolute top-0 bottom-0 w-0.5 bg-white/80"
              style={{ left: `${Math.min(99, thresholdPct)}%` }}
              title={`Mastery threshold: ${thresholdPct}%`}
            />
          </div>

          <div className="mt-2.5 flex items-center justify-between text-xs text-zinc-400">
            <span>
              Attempts:{" "}
              <strong className="text-zinc-200">
                {mastery?.correct_attempts ?? 0}/{mastery?.attempts ?? 0}
              </strong>
            </span>
            <span>
              Threshold: <strong className="text-zinc-200">{thresholdPct}%</strong>
            </span>
          </div>
        </section>

        {/* Summary */}
        <section className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Concept Summary
          </h3>
          <p className="text-sm leading-relaxed text-zinc-300">
            {node.description && node.description.trim()
              ? node.description
              : "No description provided for this concept."}
          </p>
          {tags.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded-md border border-zinc-800 bg-zinc-950 px-2 py-0.5 text-[11px] text-zinc-400"
                >
                  #{tag}
                </span>
              ))}
            </div>
          )}
        </section>

        {/* Simplified Notes (single deduplicated block) */}
        {node.notes_markdown && node.notes_markdown.trim() && (
          <section className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-sky-300">
                <BookOpen className="h-3.5 w-3.5" />
                Study Notes
              </span>
              {(node.source_page_ranges ?? []).length > 0 && (
                <span className="font-mono text-[10px] text-zinc-500">
                  {(node.source_page_ranges ?? []).join(", ")}
                </span>
              )}
            </div>
            <SimpleMarkdown content={node.notes_markdown} />
          </section>
        )}

        {/* Prerequisites */}
        <section className="space-y-2.5">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Prerequisites ({prerequisites.length})
          </h3>
          {prerequisites.length === 0 ? (
            <p className="rounded-lg border border-zinc-800/80 bg-zinc-950/50 px-3 py-2.5 text-xs text-zinc-400">
              Foundational concept with no prior prerequisites.
            </p>
          ) : (
            <div className="space-y-2">
              {prerequisites.map((edge) => {
                const src = nodeById.get(edge.source_node_id);
                const srcMastery = masteryByNodeId.get(edge.source_node_id);
                const srcPct = Math.round(
                  (srcMastery?.p_mastery ?? graph.settings.p_init) * 100
                );
                const srcMastered =
                  (srcMastery?.p_mastery ?? graph.settings.p_init) >=
                  graph.settings.mastery_threshold;

                return (
                  <button
                    key={edge.id}
                    type="button"
                    onClick={() => onSelectNode(edge.source_node_id)}
                    className="w-full rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-left transition hover:border-zinc-700 hover:bg-zinc-900"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium text-zinc-100">
                        {src?.name ?? edge.source_key}
                      </span>
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[11px] ${
                          srcMastered
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-zinc-800 text-zinc-300"
                        }`}
                      >
                        {srcPct}%
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-zinc-400">
                      <span>Weight: {edge.weight.toFixed(2)}</span>
                      <span className="flex items-center gap-1 text-sky-400">
                        Inspect <ArrowRight className="h-3 w-3" />
                      </span>
                    </div>
                    {edge.rationale && (
                      <p className="mt-1.5 text-xs leading-snug text-zinc-400">
                        {edge.rationale}
                      </p>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </section>

        {/* Dependents */}
        {dependents.length > 0 && (
          <section className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Unlocks ({dependents.length})
            </h3>
            <div className="flex flex-wrap gap-2">
              {dependents.map((edge) => {
                const tgt = nodeById.get(edge.target_node_id);
                return (
                  <button
                    key={edge.id}
                    type="button"
                    onClick={() => onSelectNode(edge.target_node_id)}
                    className="rounded-lg border border-zinc-800 bg-zinc-950/60 px-2.5 py-1.5 text-xs text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100"
                  >
                    {tgt?.name ?? edge.target_key}
                  </button>
                );
              })}
            </div>
        </section>
        )}
      </div>

      <div className="space-y-2 border-t border-zinc-800 p-4">
        {packStatus === "failed" && (
          <div className="space-y-2 rounded-xl border border-rose-800/70 bg-rose-950/35 p-3 text-xs text-rose-200">
            <p className="leading-snug">
              {node.pack_error?.trim() || "Study pack generation failed for this concept."}
            </p>
            {onRetryPack && (
              <button
                type="button"
                onClick={() => onRetryPack(node.id)}
                className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-500"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Retry Study Pack
              </button>
            )}
          </div>
        )}
        {packStatus === "queued" && onPrioritizeNode && (
          <button
            type="button"
            onClick={() => onPrioritizeNode(node.id)}
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-sky-500/40 bg-sky-500/10 px-4 py-2 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/20"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Prioritize Study Pack Build
          </button>
        )}
        <button
          type="button"
          onClick={() => onStartDiagnostic(node.id)}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400"
        >
          <Lock className="h-3.5 w-3.5" />
          <Play className="h-3.5 w-3.5 fill-current" />
          Study &amp; Practice (Locked)
        </button>
      </div>
    </aside>
  );
}
