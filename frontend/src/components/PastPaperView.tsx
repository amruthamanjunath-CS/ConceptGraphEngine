"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  FileText,
  Loader2,
  RotateCcw,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConstellationBackground } from "@/components/ConstellationBackground";
import { SimpleMarkdown } from "@/components/SimpleMarkdown";
import {
  ApiError,
  listReferenceQuestions,
  solveReferenceQuestion,
  type ReferenceQuestion,
} from "@/lib/api";
import { buttonTap, EASE_OUT, SPRING_ACCORDION } from "@/lib/motion";

interface PastPaperViewProps {
  workspaceId: string;
  referenceFilename: string;
  onBackToGraph: () => void;
  onUnauthorized: () => void;
}

const SOLVE_NEXT_BATCH_SIZE = 3;

export function PastPaperView({
  workspaceId,
  referenceFilename,
  onBackToGraph,
  onUnauthorized,
}: PastPaperViewProps) {
  const [questions, setQuestions] = useState<ReferenceQuestion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [solvingIds, setSolvingIds] = useState<Set<string>>(() => new Set());
  const [batchProgress, setBatchProgress] = useState<{ done: number; total: number } | null>(
    null
  );
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const activeWsRef = useRef(workspaceId);
  activeWsRef.current = workspaceId;

  const loadQuestions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listReferenceQuestions(workspaceId);
      if (activeWsRef.current !== workspaceId) return;
      setQuestions(res.questions);
      // Expand already-solved questions subtly only if user just opened a small set? Keep compact & scannable.
      setExpandedIds((prev) => {
        if (prev.size > 0) return prev;
        const firstSolved = res.questions.find(
          (q) => q.status === "solved" && q.solution_markdown
        );
        return firstSolved ? new Set([firstSolved.id]) : new Set();
      });
    } catch (err) {
      if (activeWsRef.current !== workspaceId) return;
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(
        err instanceof Error ? err.message : "Could not load past paper questions."
      );
    } finally {
      if (activeWsRef.current === workspaceId) {
        setLoading(false);
      }
    }
  }, [workspaceId, onUnauthorized]);

  useEffect(() => {
    setQuestions([]);
    setRowErrors({});
    setSolvingIds(new Set());
    setBatchProgress(null);
    setExpandedIds(new Set());
    void loadQuestions();
  }, [loadQuestions]);

  const counts = useMemo(() => {
    const total = questions.length;
    const solved = questions.filter((q) => q.status === "solved").length;
    const failed = questions.filter((q) => q.status === "failed").length;
    const pending = total - solved - failed;
    return { total, solved, failed, pending };
  }, [questions]);

  const unsolvedQueue = useMemo(
    () => questions.filter((q) => q.status !== "solved"),
    [questions]
  );

  const solveOne = useCallback(
    async (questionId: string): Promise<boolean> => {
      setRowErrors((prev) => {
        if (!(questionId in prev)) return prev;
        const copy = { ...prev };
        delete copy[questionId];
        return copy;
      });
      setSolvingIds((prev) => {
        const next = new Set(prev);
        next.add(questionId);
        return next;
      });
      try {
        const res = await solveReferenceQuestion(workspaceId, questionId);
        if (activeWsRef.current !== workspaceId) return false;
        setQuestions((prev) =>
          prev.map((q) => (q.id === questionId ? res.question : q))
        );
        if (res.question.status === "solved" && res.question.solution_markdown) {
          setExpandedIds((prev) => {
            const next = new Set(prev);
            next.add(questionId);
            return next;
          });
        }
        return true;
      } catch (err) {
        if (activeWsRef.current !== workspaceId) return false;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return false;
        }
        const msg =
          err instanceof Error ? err.message : "Could not generate a solution right now.";
        setQuestions((prev) =>
          prev.map((q) => (q.id === questionId ? { ...q, status: "failed" } : q))
        );
        setRowErrors((prev) => ({ ...prev, [questionId]: msg }));
        return false;
      } finally {
        if (activeWsRef.current === workspaceId) {
          setSolvingIds((prev) => {
            const next = new Set(prev);
            next.delete(questionId);
            return next;
          });
        }
      }
    },
    [workspaceId, onUnauthorized]
  );

  const handleSolveNextBatch = useCallback(async () => {
    if (batchProgress !== null || unsolvedQueue.length === 0) {
      return;
    }
    const batch = unsolvedQueue.slice(0, SOLVE_NEXT_BATCH_SIZE);
    setBatchProgress({ done: 0, total: batch.length });
    try {
      for (let i = 0; i < batch.length; i += 1) {
        if (activeWsRef.current !== workspaceId) break;
        const ok = await solveOne(batch[i].id);
        setBatchProgress({ done: i + 1, total: batch.length });
        if (!ok) {
          // Stop gracefully on failure/rate limit so we don't spam API requests
          break;
        }
      }
    } finally {
      if (activeWsRef.current === workspaceId) {
        setBatchProgress(null);
      }
    }
  }, [batchProgress, unsolvedQueue, solveOne, workspaceId]);

  function toggleExpanded(questionId: string) {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(questionId)) {
        next.delete(questionId);
      } else {
        next.add(questionId);
      }
      return next;
    });
  }

  const solvedRatio = counts.total > 0 ? Math.max(0, Math.min(1, counts.solved / counts.total)) : 0;
  const nextBatchCount = Math.min(SOLVE_NEXT_BATCH_SIZE, unsolvedQueue.length);

  return (
    <section
      aria-label="Past Paper Solutions"
      className="relative flex min-h-0 flex-1 flex-col overflow-hidden bg-canvas"
    >
      <ConstellationBackground dimmed />

      <div className="relative z-10 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
        <div className="mx-auto w-full max-w-4xl space-y-5">
          {/* Header Summary Card */}
          <div
            className="space-y-4 rounded-2xl border border-border-subtle bg-surface/95 p-5 backdrop-blur-md"
            style={{ boxShadow: "var(--shadow-card)" }}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 items-start gap-3">
                <motion.button
                  type="button"
                  whileTap={buttonTap}
                  onClick={onBackToGraph}
                  className="mt-0.5 inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border-subtle bg-subtle px-2.5 py-1.5 text-xs font-medium text-secondary transition hover:border-accent-border hover:bg-hover hover:text-primary"
                >
                  <ArrowLeft className="h-3.5 w-3.5 text-accent-text" />
                  Back
                </motion.button>
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-text">
                      <FileText className="h-4 w-4" />
                    </div>
                    <h2 className="text-base font-semibold text-primary sm:text-lg">
                      Past Paper Solutions
                    </h2>
                    <span className="rounded-full border border-border-subtle bg-subtle px-2.5 py-0.5 text-[11px] font-medium text-muted">
                      {counts.total} question{counts.total === 1 ? "" : "s"} · {counts.solved} solved
                    </span>
                  </div>
                  <p className="truncate text-xs text-muted" title={referenceFilename}>
                    {referenceFilename}
                  </p>
                </div>
              </div>

              {counts.total > 0 && unsolvedQueue.length > 0 && (
                <motion.button
                  type="button"
                  whileTap={buttonTap}
                  disabled={batchProgress !== null || solvingIds.size > 0}
                  onClick={() => void handleSolveNextBatch()}
                  className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-fg transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {batchProgress !== null ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Solving {batchProgress.done}/{batchProgress.total}...
                    </>
                  ) : (
                    <>
                      <Sparkles className="h-3.5 w-3.5" />
                      Solve Next {nextBatchCount}
                    </>
                  )}
                </motion.button>
              )}
            </div>

            {counts.total > 0 && (
              <div className="space-y-1">
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-subtle">
                  <motion.div
                    initial={false}
                    animate={{ scaleX: Math.max(solvedRatio > 0 ? 0.03 : 0, solvedRatio) }}
                    transition={{ duration: 0.35, ease: EASE_OUT }}
                    className="h-full w-full origin-left rounded-full bg-mastered-bar"
                  />
                </div>
                <div className="flex items-center justify-between text-[11px] text-muted">
                  <span>
                    Solutions are saved automatically so you can revisit them anytime.
                  </span>
                  <span className="font-mono font-medium text-secondary">
                    {Math.round(solvedRatio * 100)}%
                  </span>
                </div>
              </div>
            )}
          </div>

          {/* Error Banner */}
          {error && (
            <div
              role="alert"
              className="flex items-center justify-between gap-3 rounded-xl border border-rose-border bg-rose-soft px-4 py-3 text-sm text-rose-text"
            >
              <span>{error}</span>
              <button
                type="button"
                onClick={() => void loadQuestions()}
                className="shrink-0 text-xs font-semibold underline hover:opacity-80"
              >
                Retry
              </button>
            </div>
          )}

          {/* Loading State */}
          {loading ? (
            <div className="space-y-3">
              {[0, 1, 2].map((i) => (
                <div
                  key={i}
                  className="animate-pulse rounded-2xl border border-border-subtle bg-surface/90 p-5"
                >
                  <div className="flex items-center justify-between">
                    <div className="h-4 w-24 rounded bg-subtle" />
                    <div className="h-7 w-16 rounded-lg bg-subtle" />
                  </div>
                  <div className="mt-3 h-3.5 w-11/12 rounded bg-subtle" />
                  <div className="mt-2 h-3.5 w-2/3 rounded bg-subtle" />
                </div>
              ))}
            </div>
          ) : counts.total === 0 ? (
            <div
              className="space-y-2.5 rounded-2xl border border-border-subtle bg-surface/95 p-8 text-center backdrop-blur-md"
              style={{ boxShadow: "var(--shadow-card)" }}
            >
              <FileText className="mx-auto h-8 w-8 text-muted" />
              <h3 className="text-sm font-semibold text-primary">
                No Individual Questions Extracted Yet
              </h3>
              <p className="mx-auto max-w-md text-xs leading-relaxed text-muted">
                We couldn&apos;t split out individual questions from{" "}
                <strong className="text-secondary">{referenceFilename}</strong>. Your exam style
                summary is still active for practice questions — re-upload a clearer question
                paper PDF anytime to unlock step-by-step solutions.
              </p>
            </div>
          ) : (
            <div className="space-y-3.5 pb-6">
              {questions.map((q) => {
                const isSolved = q.status === "solved" && Boolean(q.solution_markdown);
                const isFailed = q.status === "failed";
                const isSolving = solvingIds.has(q.id);
                const isExpanded = expandedIds.has(q.id);
                const rowError = rowErrors[q.id];

                return (
                  <article
                    key={q.id}
                    className="overflow-hidden rounded-2xl border border-border-subtle bg-surface/95 backdrop-blur-md transition-colors"
                    style={{ boxShadow: "var(--shadow-card)" }}
                  >
                    <div className="space-y-3 p-5">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded-md border border-accent-border bg-accent-soft px-2 py-0.5 font-mono text-xs font-semibold text-accent-text">
                            {q.question_label}
                          </span>
                          {q.marks && (
                            <span className="rounded-md border border-border-subtle bg-subtle px-2 py-0.5 font-mono text-[11px] font-medium text-secondary">
                              {q.marks}
                            </span>
                          )}
                          {isSolved ? (
                            <span className="inline-flex items-center gap-1 rounded-md border border-mastered-border bg-mastered-soft px-2 py-0.5 text-[10px] font-semibold text-mastered-text">
                              <CheckCircle2 className="h-3 w-3" />
                              Solved
                            </span>
                          ) : isFailed ? (
                            <span className="inline-flex items-center gap-1 rounded-md border border-rose-border bg-rose-soft px-2 py-0.5 text-[10px] font-semibold text-rose-text">
                              <AlertCircle className="h-3 w-3" />
                              Needs Retry
                            </span>
                          ) : (
                            <span className="rounded-md border border-border-subtle bg-subtle px-2 py-0.5 text-[10px] font-medium text-muted">
                              Pending
                            </span>
                          )}
                        </div>

                        {isSolved ? (
                          <button
                            type="button"
                            onClick={() => toggleExpanded(q.id)}
                            aria-expanded={isExpanded}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border-subtle bg-subtle px-3 py-1.5 text-xs font-medium text-secondary transition hover:border-accent-border hover:bg-hover hover:text-primary"
                          >
                            <span>{isExpanded ? "Hide Solution" : "View Solution"}</span>
                            <ChevronDown
                              className={`h-3.5 w-3.5 transition-transform duration-200 ${
                                isExpanded ? "rotate-180" : ""
                              }`}
                            />
                          </button>
                        ) : (
                          <motion.button
                            type="button"
                            whileTap={buttonTap}
                            disabled={isSolving || batchProgress !== null}
                            onClick={() => void solveOne(q.id)}
                            className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-60 ${
                              isFailed
                                ? "border border-rose-border bg-rose-soft text-rose-text hover:opacity-90"
                                : "bg-accent text-accent-fg hover:bg-accent-hover"
                            }`}
                          >
                            {isSolving ? (
                              <>
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                Solving...
                              </>
                            ) : isFailed ? (
                              <>
                                <RotateCcw className="h-3.5 w-3.5" />
                                Retry Solve
                              </>
                            ) : (
                              <>
                                <Sparkles className="h-3.5 w-3.5" />
                                Solve
                              </>
                            )}
                          </motion.button>
                        )}
                      </div>

                      <p className="whitespace-pre-wrap text-sm leading-relaxed text-primary">
                        {q.question_text}
                      </p>

                      {rowError && (
                        <p
                          role="alert"
                          className="rounded-lg border border-rose-border bg-rose-soft px-3 py-2 text-xs text-rose-text"
                        >
                          {rowError}
                        </p>
                      )}
                    </div>

                    <AnimatePresence initial={false}>
                      {isSolved && isExpanded && q.solution_markdown && (
                        <motion.div
                          key={`${q.id}-solution`}
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          transition={SPRING_ACCORDION}
                          className="overflow-hidden border-t border-border-subtle bg-subtle/60"
                        >
                          <div className="space-y-2 p-5">
                            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-accent-text">
                              <Sparkles className="h-3.5 w-3.5" />
                              Exam-Ready Solution
                            </div>
                            <SimpleMarkdown content={q.solution_markdown} />
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
