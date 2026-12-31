"use client";

import { ArrowRight, BookOpen, Lock, Play, RotateCcw, Sparkles, X } from "lucide-react";
import { SimpleMarkdown } from "@/components/SimpleMarkdown";
import type {
  ConceptNode,
  NodeMasteryRead,
  WorkspaceGraphResponse,
} from "@/lib/api";
import {
  extractModuleLabel,
  getMasteryStatus,
  getNodeTags,
} from "@/lib/graphLayout";
import { useBackToClose } from "@/lib/useBackToClose";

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
  useBackToClose(Boolean(node), onClose, "nodeDetailDrawer");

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
      ? "border-mastered-border bg-mastered-soft text-mastered-text"
      : status === "in_progress"
        ? "border-amber-border bg-amber-soft text-amber-text"
        : "border-slate-200 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300";

  const statusText =
    status === "mastered"
      ? "Mastered"
      : status === "in_progress"
        ? "In Progress"
        : "Not Started";

  const barScale = Math.max(0.03, Math.min(1, pMastery));

  return (
    <>
      {/* Subtle tap-outside backdrop for tablet overlay drawer (hidden on desktop) */}
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 z-40 bg-slate-950/35 backdrop-blur-[1px] lg:hidden"
      />
      <aside
        aria-label="Concept details"
        className="fixed inset-0 z-50 flex h-[100dvh] max-h-[100dvh] w-full flex-col overflow-hidden border-l border-slate-200 bg-white opacity-100 dark:border-slate-800 dark:bg-[#0F172A] md:left-auto md:max-w-md lg:relative lg:inset-auto lg:z-30 lg:h-full lg:max-h-none lg:shrink-0"
        style={{ boxShadow: "var(--shadow-elevated)" }}
      >
      {/* Solid opaque header shell — stays mounted across node switches with immediate visibility */}
      <div className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-200 bg-white px-5 py-4 dark:border-slate-800 dark:bg-[#0F172A]">
        <div className="min-w-0 flex-1">
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            <span className="rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wider text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
              {moduleLabel}
            </span>
            <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold ${statusBadge}`}>
              {statusText}
            </span>
            <span
              className={`rounded border px-2 py-0.5 text-[10px] font-medium ${
                packStatus === "ready"
                  ? "border-slate-200 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                  : packStatus === "building"
                    ? "border-accent-border bg-accent-soft text-accent-text"
                    : packStatus === "failed"
                      ? "border-rose-border bg-rose-soft text-rose-text"
                      : "border-slate-200 bg-slate-100 text-slate-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400"
              }`}
            >
              {packStatus === "ready"
                ? `Ready · ${totalQuestions} Qs`
                : packStatus === "building"
                  ? "Creating notes…"
                  : packStatus === "failed"
                    ? "Failed"
                    : "Queued"}
            </span>
            {(graph.reference_filename || graph.reference_style_summary) && (
              <span
                title={graph.reference_style_summary ?? undefined}
                className="max-w-[200px] truncate rounded border border-border-subtle bg-subtle px-2 py-0.5 text-[10px] font-medium text-muted"
              >
                Exam Style: {graph.reference_filename || "Custom Focus"}
              </span>
            )}
          </div>
          <h2 className="truncate text-lg font-semibold text-slate-900 dark:text-slate-100">
            {node.name}
          </h2>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="shrink-0 rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100"
          aria-label="Close concept drawer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Scrollable body — solid opaque surface, immediately visible content */}
      <div
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain bg-white px-5 pt-5 pb-[calc(6rem+env(safe-area-inset-bottom,0px))] dark:bg-[#0F172A] md:pb-6"
        style={{ WebkitOverflowScrolling: "touch" }}
      >
        <div className="space-y-6">
          {/* Mastery Progress Card */}
          <section className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-[#111827]">
            <div className="mb-2 flex items-baseline justify-between">
              <span className="text-xs font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Your Mastery
              </span>
              <span className="font-mono text-xl font-semibold text-slate-900 dark:text-slate-100">
                {masteryPct}%
              </span>
            </div>

            <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
              <div
                style={{ transform: `scaleX(${barScale})` }}
                className={`h-full w-full origin-left rounded-full transition-transform duration-200 ${
                  status === "mastered"
                    ? "bg-mastered-bar"
                    : status === "in_progress"
                      ? "bg-amber-bar"
                      : "bg-accent"
                }`}
              />
              <div
                className="absolute bottom-0 top-0 w-0.5 bg-slate-900/70 dark:bg-white/70"
                style={{ left: `${Math.min(99, thresholdPct)}%` }}
                title={`Pass threshold: ${thresholdPct}%`}
              />
            </div>

            <div className="mt-2.5 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
              <span>
                Attempts:{" "}
                <strong className="text-slate-900 dark:text-slate-100">
                  {mastery?.correct_attempts ?? 0}/{mastery?.attempts ?? 0}
                </strong>
              </span>
              <span>
                Pass goal:{" "}
                <strong className="text-slate-900 dark:text-slate-100">
                  {thresholdPct}%
                </strong>
              </span>
            </div>
          </section>

          {/* Summary */}
          <section className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Summary
            </h3>
            <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">
              {node.description && node.description.trim()
                ? node.description
                : "No summary available for this topic."}
            </p>
            {tags.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600 dark:border-slate-800 dark:bg-[#111827] dark:text-slate-400"
                  >
                    #{tag}
                  </span>
                ))}
              </div>
            )}
          </section>

          {/* Study Notes (single deduplicated block) */}
          {node.notes_markdown && node.notes_markdown.trim() && (
            <section className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-[#111827]">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-accent-text">
                  <BookOpen className="h-3.5 w-3.5" />
                  Study Notes
                </span>
                {graph.source_mode === "syllabus" ? (
                  <span className="rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    From Syllabus · AI Study Guide
                  </span>
                ) : (node.source_page_ranges ?? []).length > 0 ? (
                  <span className="font-mono text-[10px] text-slate-500 dark:text-slate-400">
                    {(node.source_page_ranges ?? []).join(", ")}
                  </span>
                ) : null}
              </div>
              <SimpleMarkdown content={node.notes_markdown} />
            </section>
          )}

          {/* Prerequisites */}
          <section className="space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Learn First ({prerequisites.length})
            </h3>
            {prerequisites.length === 0 ? (
              <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-500 dark:border-slate-800 dark:bg-[#111827] dark:text-slate-400">
                Foundational topic — great place to start.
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
                      className="w-full rounded-xl border border-slate-200 bg-slate-50 p-3 text-left transition-colors hover:border-slate-300 hover:bg-slate-100 dark:border-slate-800 dark:bg-[#111827] dark:hover:border-slate-700 dark:hover:bg-slate-800"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm font-medium text-slate-900 dark:text-slate-100">
                          {src?.name ?? edge.source_key}
                        </span>
                        <span
                          className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[11px] ${
                            srcMastered
                              ? "bg-mastered-soft text-mastered-text"
                              : "border border-slate-200 bg-white text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
                          }`}
                        >
                          {srcPct}%
                        </span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                        <span>Weight: {edge.weight.toFixed(2)}</span>
                        <span className="flex items-center gap-1 text-accent-text">
                          Inspect <ArrowRight className="h-3 w-3" />
                        </span>
                      </div>
                      {edge.rationale && (
                        <p className="mt-1.5 text-xs leading-snug text-slate-600 dark:text-slate-300">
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
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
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
                      className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900 dark:border-slate-800 dark:bg-[#111827] dark:text-slate-300 dark:hover:border-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-100"
                    >
                      {tgt?.name ?? edge.target_key}
                    </button>
                  );
                })}
              </div>
            </section>
          )}
        </div>
      </div>

      {/* Solid opaque footer with Study & Practice action */}
      <div className="shrink-0 space-y-2 border-t border-slate-200 bg-white p-4 pb-[calc(1rem+env(safe-area-inset-bottom,0px))] dark:border-slate-800 dark:bg-[#0F172A] md:pb-4">
        {packStatus === "failed" && (
          <div className="space-y-2 rounded-xl border border-rose-border bg-rose-soft p-3 text-xs text-rose-text">
            <p className="leading-snug">
              {node.pack_error?.trim() || "Couldn't create notes & questions for this topic."}
            </p>
            {onRetryPack && (
              <button
                type="button"
                onClick={() => onRetryPack(node.id)}
                className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-rose-500"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Retry Notes
              </button>
            )}
          </div>
        )}
        {packStatus === "queued" && onPrioritizeNode && (
          <button
            type="button"
            onClick={() => onPrioritizeNode(node.id)}
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-accent-border bg-accent-soft px-4 py-2 text-xs font-semibold text-accent-text transition-opacity hover:opacity-90"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Create Notes First
          </button>
        )}
        <button
          type="button"
          onClick={() => onStartDiagnostic(node.id)}
          title="Focuses your quiz session on this topic until you switch"
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-fg transition-colors hover:bg-accent-hover"
        >
          <Lock className="h-3.5 w-3.5" aria-hidden="true" />
          <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          Study This Topic
        </button>
      </div>
    </aside>
    </>
  );
}
