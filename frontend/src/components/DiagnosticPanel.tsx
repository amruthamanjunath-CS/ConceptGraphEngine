"use client";

import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Columns2,
  Eye,
  EyeOff,
  FileText,
  GitBranch,
  HelpCircle,
  Loader2,
  Lock,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Unlock,
  X,
  XCircle,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { SimpleMarkdown } from "@/components/SimpleMarkdown";
import {
  ALL_QUESTION_TYPES,
  QUESTION_TYPE_LABELS,
  QUESTION_TYPE_SHORT_LABELS,
  type ConceptNode,
  type DiagnosticNextResponse,
  type DiagnosticSubmitResponse,
  type QuestionType,
} from "@/lib/api";

export type DiagnosticViewMode = "graph" | "split" | "focus";

interface DiagnosticPanelProps {
  isOpen: boolean;
  viewMode?: DiagnosticViewMode;
  workspaceIngestStatus?: string | null;
  loadingNext: boolean;
  submitting: boolean;
  generatingFormat?: boolean;
  generatingNotes?: boolean;
  error: string | null;
  questionType: QuestionType;
  activeNode?: ConceptNode | null;
  lockedNodeId?: string | null;
  lockedNodeName?: string | null;
  nextResponse: DiagnosticNextResponse | null;
  submitResponse: DiagnosticSubmitResponse | null;
  masteryThreshold: number;
  onQuestionTypeChange: (qType: QuestionType) => void;
  onSubmitAnswer: (questionId: string, userAnswer: string) => void;
  onPracticeRootGap: (failedNodeId: string, rootGapNodeId?: string) => void;
  onStayOnTopic?: () => void;
  onUnlockTopic?: () => void;
  onRepeatQuestions?: () => void;
  onGenerateFormat?: (nodeId: string, qType: QuestionType) => void;
  onGenerateNotes?: (nodeId: string) => void;
  onRetryPack?: (nodeId: string) => void;
  onPollRemediation?: () => Promise<DiagnosticNextResponse | null>;
  onPollNodePack?: (nodeId: string) => Promise<void>;
  onNextAdaptive: () => void;
  onFocusNode: (nodeId: string) => void;
  onClearError?: () => void;
  onBackToGraph?: () => void;
  onClose: () => void;
}

const FRIENDLY_TIMEOUT_MESSAGE =
  "Taking a little longer than usual\u2014please try again";

function formatDiagnosticError(rawError: string): string {
  if (/timed?\s*out|timeout|gateway timeout|504|aborted/i.test(rawError)) {
    return FRIENDLY_TIMEOUT_MESSAGE;
  }
  return rawError;
}

const REMEDIATION_POLL_INTERVAL_MS = 2000;
const REMEDIATION_POLL_MAX_MS = 25000;
const PACK_POLL_INTERVAL_MS = 2000;
const PACK_POLL_MAX_MS = 25000;

const REASON_LABELS: Record<string, string> = {
  explicit_target: "Targeted Concept",
  topic_locked: "Topic Locked",
  topic_locked_repeat: "Topic Locked · Repeat",
  root_gap_drilldown: "Root-Gap Review",
  topological_frontier: "Topological Frontier",
  earliest_unmastered: "Earliest Unmastered",
  all_concepts_mastered: "All Mastered",
};

export function DiagnosticPanel({
  isOpen,
  viewMode,
  workspaceIngestStatus,
  loadingNext,
  submitting,
  generatingFormat = false,
  generatingNotes = false,
  error,
  questionType,
  activeNode,
  lockedNodeId,
  lockedNodeName,
  nextResponse,
  submitResponse,
  masteryThreshold,
  onQuestionTypeChange,
  onSubmitAnswer,
  onPracticeRootGap,
  onStayOnTopic,
  onUnlockTopic,
  onRepeatQuestions,
  onGenerateFormat,
  onGenerateNotes,
  onRetryPack,
  onPollRemediation,
  onPollNodePack,
  onNextAdaptive,
  onFocusNode,
  onClearError,
  onBackToGraph,
  onClose,
}: DiagnosticPanelProps) {
  const isFocusMode = viewMode === "focus";
  const [panelTab, setPanelTab] = useState<"both" | "practice" | "notes">(
    isFocusMode ? "both" : "practice"
  );
  const [selectedAnswer, setSelectedAnswer] = useState("");
  const [showModelAnswer, setShowModelAnswer] = useState(false);
  const [dismissedRootGapPrompt, setDismissedRootGapPrompt] = useState(false);
  const [errorBanner, setError] = useState<string | null>(null);
  const [remediationTimedOut, setRemediationTimedOut] = useState(false);
  const [packPollTimedOut, setPackPollTimedOut] = useState(false);
  const [retryPollNonce, setRetryPollNonce] = useState(0);
  const activeTopicKeyRef = useRef<string>("");
  const currentTopicKey = `${lockedNodeId ?? ""}|${activeNode?.id ?? ""}|${questionType}`;
  activeTopicKeyRef.current = currentTopicKey;

  useEffect(() => {
    if (!isFocusMode) {
      setPanelTab((prev) => (prev === "both" ? "practice" : prev));
    }
  }, [isFocusMode]);

  useEffect(() => {
    setError(error ? formatDiagnosticError(error) : null);
  }, [error]);

  useEffect(() => {
    if (loadingNext || submitting || generatingFormat) {
      setError(null);
    }
  }, [loadingNext, submitting, generatingFormat]);

  useEffect(() => {
    setSelectedAnswer("");
    setShowModelAnswer(false);
    setDismissedRootGapPrompt(false);
    setError(null);
    if (nextResponse?.status !== "remediation_pending") {
      setRemediationTimedOut(false);
    }
  }, [
    lockedNodeId,
    activeNode?.id,
    nextResponse?.question?.question_id,
    nextResponse?.all_mastered,
    nextResponse?.status,
  ]);

  useEffect(() => {
    setRemediationTimedOut(false);
    setPackPollTimedOut(false);
  }, [lockedNodeId, activeNode?.id, questionType]);

  // Bounded auto-poll while a mistake-triggered remediation question is generating (2s interval, 25s cap)
  useEffect(() => {
    if (!isOpen || !onPollRemediation || nextResponse?.status !== "remediation_pending" || remediationTimedOut) {
      return;
    }

    let cancelled = false;
    let inFlight = false;
    const expectedTopicKey = activeTopicKeyRef.current;
    const startedAt = Date.now();

    const timer = window.setInterval(() => {
      if (cancelled || activeTopicKeyRef.current !== expectedTopicKey) {
        window.clearInterval(timer);
        return;
      }
      if (Date.now() - startedAt >= REMEDIATION_POLL_MAX_MS) {
        window.clearInterval(timer);
        setRemediationTimedOut(true);
        return;
      }
      if (inFlight) {
        return;
      }
      inFlight = true;
      void onPollRemediation()
        .then((res) => {
          if (cancelled || activeTopicKeyRef.current !== expectedTopicKey) {
            return;
          }
          if (res && res.status !== "remediation_pending") {
            window.clearInterval(timer);
            setRemediationTimedOut(false);
          }
        })
        .catch(() => {
          // Silently retry until cap expires
        })
        .finally(() => {
          inFlight = false;
        });
    }, REMEDIATION_POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [isOpen, onPollRemediation, nextResponse?.status, remediationTimedOut, currentTopicKey, retryPollNonce]);

  const currentPackStatus = nextResponse?.pack_status ?? activeNode?.pack_status;
  const pollTargetNodeId = lockedNodeId ?? activeNode?.id ?? null;

  // Bounded auto-poll while the active node's study pack is queued or building (2s interval, 25s cap)
  useEffect(() => {
    if (
      !isOpen ||
      !onPollNodePack ||
      !pollTargetNodeId ||
      (currentPackStatus !== "queued" && currentPackStatus !== "building")
    ) {
      return;
    }

    let cancelled = false;
    let inFlight = false;
    const expectedNodeId = pollTargetNodeId;
    const startedAt = Date.now();

    const timer = window.setInterval(() => {
      if (cancelled || expectedNodeId !== (lockedNodeId ?? activeNode?.id ?? null)) {
        window.clearInterval(timer);
        return;
      }
      if (Date.now() - startedAt >= PACK_POLL_MAX_MS) {
        window.clearInterval(timer);
        setPackPollTimedOut(true);
        return;
      }
      if (inFlight) {
        return;
      }
      inFlight = true;
      void onPollNodePack(expectedNodeId)
        .catch(() => {
          // Silently retry until cap expires
        })
        .finally(() => {
          inFlight = false;
        });
    }, PACK_POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [isOpen, onPollNodePack, pollTargetNodeId, currentPackStatus, lockedNodeId, activeNode?.id]);

  if (!isOpen) {
    return null;
  }

  const isLocked = Boolean(lockedNodeId);
  const rawQuestion = nextResponse?.question ?? null;
  const question =
    isLocked && rawQuestion && rawQuestion.node_id !== lockedNodeId
      ? null
      : rawQuestion;
  const thresholdPct = Math.round(masteryThreshold * 100);
  const reasonLabel =
    (nextResponse?.selection_reason && REASON_LABELS[nextResponse.selection_reason]) ||
    nextResponse?.selection_reason ||
    "Study & Practice";

  const nodeCounts = activeNode?.question_counts_by_type ?? {};
  const totalNodeQs = Object.values(nodeCounts).reduce(
    (sum, n) => sum + (typeof n === "number" ? n : 0),
    0
  );
  const packStatus = nextResponse?.pack_status ?? activeNode?.pack_status;
  const statusBadgeText =
    packStatus === "ready"
      ? `Ready · ${totalNodeQs} Qs`
      : packStatus === "building"
        ? "Building…"
        : packStatus === "failed"
          ? "Pack Failed"
          : packStatus === "queued"
            ? "Queued"
            : null;

  const effectiveNodeId = lockedNodeId ?? activeNode?.id ?? question?.node_id ?? null;
  const displayTopicName = lockedNodeName ?? activeNode?.name ?? question?.concept_name ?? "Concept";

  const isTopicExhausted =
    nextResponse?.status === "topic_exhausted" ||
    (nextResponse?.status === "remediation_pending" && remediationTimedOut);
  const isFormatNotGenerated = nextResponse?.status === "format_not_generated";
  const isRemediationPending =
    nextResponse?.status === "remediation_pending" && !remediationTimedOut;

  const showPoliteRootGapChoice = Boolean(
    submitResponse &&
      !submitResponse.is_correct &&
      submitResponse.root_gap &&
      !dismissedRootGapPrompt &&
      submitResponse.root_gap.node_id !== (lockedNodeId ?? submitResponse.node_id)
  );

  function handleQuestionTypeSwitch(nextType: QuestionType) {
    setError(null);
    if (!isFocusMode || panelTab === "notes") {
      setPanelTab(isFocusMode ? "both" : "practice");
    }
    onClearError?.();
    onQuestionTypeChange(nextType);
  }

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question || !selectedAnswer.trim() || submitting) {
      return;
    }
    setError(null);
    onClearError?.();
    onSubmitAnswer(question.question_id, selectedAnswer.trim());
  }

  const revealableModelAnswer =
    submitResponse?.model_answer ?? question?.model_answer ?? null;
  const revealableKeywords =
    (submitResponse?.required_keywords && submitResponse.required_keywords.length > 0
      ? submitResponse.required_keywords
      : question?.required_keywords) ?? [];

  const hasNotesContent = Boolean(activeNode?.notes_markdown && activeNode.notes_markdown.trim());
  const isActivelyBuildingNotes =
    generatingNotes ||
    (!packPollTimedOut &&
      (packStatus === "building" ||
        (packStatus === "queued" && workspaceIngestStatus === "processing")));
  const showSideBySideFocus = isFocusMode && panelTab === "both";
  const activeSingleTab: "notes" | "practice" =
    panelTab === "notes" ? "notes" : "practice";

  const asideClasses =
    viewMode === "focus"
      ? "flex h-full w-full flex-col bg-zinc-950"
      : viewMode === "split"
        ? "flex h-full w-full flex-col border-t border-zinc-800 bg-zinc-900/95 shadow-2xl backdrop-blur-xl lg:border-l lg:border-t-0"
        : "flex h-full w-full max-w-xl flex-col border-l border-zinc-800 bg-zinc-900/95 shadow-2xl backdrop-blur-xl";

  const headerInnerClasses = isFocusMode
    ? showSideBySideFocus
      ? "mx-auto w-full max-w-6xl space-y-2.5 px-5 py-3.5 sm:px-8"
      : "mx-auto w-full max-w-3xl space-y-2.5 px-5 py-3.5 sm:px-8"
    : "space-y-2.5 px-5 py-3.5";

  const bodyOuterClasses = isFocusMode
    ? "flex-1 overflow-y-auto px-5 py-6 sm:px-8"
    : "flex-1 space-y-5 overflow-y-auto px-5 py-5";

  const bodyInnerClasses = isFocusMode
    ? showSideBySideFocus
      ? "mx-auto grid w-full max-w-6xl grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start"
      : "mx-auto w-full max-w-3xl space-y-5"
    : "space-y-5";

  const notesContent = (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2 rounded-xl border border-zinc-800 bg-zinc-950/70 px-4 py-3">
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
            Study Notes
          </div>
          <div className="text-base font-semibold text-zinc-100">{displayTopicName}</div>
        </div>
        {(activeNode?.source_page_ranges ?? []).length > 0 && (
          <span className="flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 font-mono text-[10px] text-zinc-400">
            <FileText className="h-3 w-3" />
            {(activeNode?.source_page_ranges ?? []).join(", ")}
          </span>
        )}
      </div>

      {hasNotesContent && activeNode?.notes_markdown ? (
        <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-4 sm:p-5">
          <SimpleMarkdown content={activeNode.notes_markdown} />
        </div>
      ) : isActivelyBuildingNotes ? (
        <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-zinc-800 bg-zinc-950/50 py-12 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-sky-400" />
          <p className="text-sm text-zinc-200">
            {generatingNotes || packStatus === "building"
              ? "Building simplified notes for this concept..."
              : "Queued in background study pack builder."}
          </p>
        </div>
      ) : effectiveNodeId ? (
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-950/50 p-6 text-center">
          <BookOpen className="mx-auto h-7 w-7 text-zinc-500" />
          <div className="space-y-1">
            <p className="text-sm font-medium text-zinc-200">
              {packStatus === "failed"
                ? "Study note generation failed for this concept."
                : "No simplified notes generated yet for this concept."}
            </p>
            <p className="text-xs text-zinc-400">
              {packStatus === "failed"
                ? activeNode?.pack_error?.trim() ||
                  "Retry below to rebuild simplified notes and questions for this concept."
                : packStatus === "queued" && workspaceIngestStatus !== "processing"
                  ? "This workspace predates automatic note building. Generate notes on demand below, or re-upload the PDF for full page-referenced notes."
                  : "Generate concise study notes for this concept right now."}
            </p>
          </div>
          {packStatus === "failed" && onRetryPack ? (
            <button
              type="button"
              onClick={() => {
                setPackPollTimedOut(false);
                onRetryPack(effectiveNodeId);
              }}
              className="inline-flex items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-rose-500"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Retry Study Pack
            </button>
          ) : (
            onGenerateNotes && (
              <button
                type="button"
                onClick={() => {
                  setPackPollTimedOut(false);
                  onGenerateNotes(effectiveNodeId);
                }}
                className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-sky-400"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Generate Simplified Notes
              </button>
            )
          )}
        </div>
      ) : (
        <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/50 p-6 text-center">
          <BookOpen className="mx-auto h-7 w-7 text-zinc-500" />
          <p className="text-sm font-medium text-zinc-200">No concept selected yet</p>
          <p className="text-xs text-zinc-400">
            Click Back to Concept Graph and select a topic to read its simplified notes.
          </p>
        </div>
      )}
    </div>
  );

  return (
    <aside
      aria-label="Study Pack & Adaptive Diagnostic"
      className={asideClasses}
    >
      {/* Header */}
      <div className="shrink-0 border-b border-zinc-800 bg-zinc-900/80 backdrop-blur">
        <div className={headerInnerClasses}>
          {/* Top bar: Back to Concept Graph (top-left) + Title + Close */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={onBackToGraph ?? onClose}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-zinc-700/80 bg-zinc-950/90 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-sky-500/50 hover:bg-zinc-800 hover:text-white"
              >
                <ArrowLeft className="h-3.5 w-3.5 text-sky-400" />
                Back to Concept Graph
              </button>

              <div className="flex min-w-0 items-center gap-2">
                <div className="hidden h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 sm:flex">
                  <Sparkles className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="truncate text-sm font-semibold text-zinc-100">
                      Study Pack &amp; Practice
                    </h2>
                    {statusBadgeText && (
                      <span
                        title={packStatus === "failed" ? activeNode?.pack_error ?? undefined : undefined}
                        className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
                          packStatus === "ready"
                            ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                            : packStatus === "building"
                              ? "border-sky-500/40 bg-sky-500/10 text-sky-300"
                              : packStatus === "failed"
                                ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                                : "border-zinc-700 bg-zinc-800 text-zinc-400"
                        }`}
                      >
                        {statusBadgeText}
                      </span>
                    )}
                    {packStatus === "failed" && effectiveNodeId && onRetryPack && (
                      <button
                        type="button"
                        onClick={() => {
                          setPackPollTimedOut(false);
                          onRetryPack(effectiveNodeId);
                        }}
                        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-rose-500/50 bg-rose-950/60 px-2 py-0.5 text-[10px] font-semibold text-rose-100 transition hover:bg-rose-900/70"
                      >
                        <RotateCcw className="h-2.5 w-2.5" />
                        Retry Study Pack
                      </button>
                    )}
                  </div>
                  <p className="truncate text-[11px] text-zinc-400">{reasonLabel}</p>
                </div>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
              aria-label="Close diagnostic panel"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* Strict Topic Lock Banner */}
          {isLocked && (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-sky-500/40 bg-sky-950/35 px-3 py-2 text-xs">
              <div className="flex min-w-0 items-center gap-1.5 text-sky-200">
                <Lock className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                <span className="truncate">
                  Topic Locked: <strong className="text-sky-100">{displayTopicName}</strong>
                </span>
              </div>
              {onUnlockTopic && (
                <button
                  type="button"
                  onClick={onUnlockTopic}
                  className="flex shrink-0 items-center gap-1 rounded-lg border border-sky-400/40 bg-sky-500/15 px-2 py-1 text-[11px] font-medium text-sky-100 transition hover:bg-sky-500/25"
                >
                  <Unlock className="h-3 w-3" />
                  Unlock / Switch Topic
                </button>
              )}
            </div>
          )}

          {/* Primary View Tabs + Multi-Format Question Tabs */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-xs">
              {isFocusMode && (
                <button
                  type="button"
                  onClick={() => setPanelTab("both")}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition ${
                    panelTab === "both"
                      ? "bg-zinc-800 text-zinc-100"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  <Columns2 className="h-3.5 w-3.5" />
                  Notes + Questions
                </button>
              )}
              <button
                type="button"
                onClick={() => setPanelTab("notes")}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition ${
                  panelTab === "notes"
                    ? "bg-zinc-800 text-zinc-100"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                <BookOpen className="h-3.5 w-3.5" />
                Simplified Notes
              </button>
              <button
                type="button"
                onClick={() => setPanelTab("practice")}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition ${
                  panelTab === "practice" || (!isFocusMode && panelTab === "both")
                    ? "bg-zinc-800 text-zinc-100"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                <HelpCircle className="h-3.5 w-3.5" />
                Practice Questions
              </button>
            </div>

            {/* Multi-Format Question Tabs */}
            <div
              className={`flex flex-wrap gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-[11px] ${
                isFocusMode ? "w-full sm:w-auto" : "w-full"
              }`}
            >
              {ALL_QUESTION_TYPES.map((fmt) => {
                const count = nodeCounts[fmt] ?? 0;
                const active = questionType === fmt;
                return (
                  <button
                    key={fmt}
                    type="button"
                    onClick={() => handleQuestionTypeSwitch(fmt)}
                    className={`flex flex-1 items-center justify-center gap-1 rounded-md px-2.5 py-1 font-medium transition sm:flex-initial ${
                      active
                        ? "bg-sky-500/20 text-sky-200 ring-1 ring-sky-500/40"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    <span>{QUESTION_TYPE_SHORT_LABELS[fmt]}</span>
                    {activeNode && (
                      <span className="font-mono text-[10px] opacity-75">{count}</span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {/* Body */}
      <div className={bodyOuterClasses}>
        <div className={bodyInnerClasses}>
          {showSideBySideFocus && (
            <section
              aria-label="Simplified Notes"
              className="lg:col-span-5 lg:sticky lg:top-0 lg:max-h-[calc(100vh-14.5rem)] lg:overflow-y-auto lg:pr-1"
            >
              {notesContent}
            </section>
          )}

          {!showSideBySideFocus && activeSingleTab === "notes" ? (
            notesContent
          ) : (
            <div className={showSideBySideFocus ? "space-y-5 lg:col-span-7" : "space-y-5"}>
            {errorBanner && (
              <div
                role="alert"
                className="rounded-xl border border-rose-800/70 bg-rose-950/50 p-3.5 text-sm text-rose-200"
              >
                {errorBanner}
              </div>
            )}

            {loadingNext || generatingFormat ? (
              <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
                <Loader2 className="h-7 w-7 animate-spin text-sky-400" />
                <p className="text-sm font-medium text-zinc-200">
                  {generatingFormat
                    ? `Generating ${QUESTION_TYPE_LABELS[questionType]} questions from saved PDF chunks...`
                    : "Loading practice question..."}
                </p>
                <p className="text-xs text-zinc-400">
                  Strictly grounded in this topic&apos;s uploaded material.
                </p>
              </div>
            ) : isFormatNotGenerated && effectiveNodeId ? (
              <div className="space-y-4 rounded-2xl border border-zinc-700 bg-zinc-950/70 p-6 text-center">
                <Sparkles className="mx-auto h-9 w-9 text-sky-400" />
                <div className="space-y-1">
                  <h3 className="text-base font-semibold text-zinc-100">
                    No {QUESTION_TYPE_LABELS[questionType]} Questions Yet
                  </h3>
                  <p className="text-xs text-zinc-400">
                    This format wasn&apos;t pre-generated during upload. Build it right now from
                    the saved PDF chunks — no need to re-upload!
                  </p>
                </div>
                {onGenerateFormat && (
                  <button
                    type="button"
                    onClick={() => onGenerateFormat(effectiveNodeId, questionType)}
                    className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400"
                  >
                    <Sparkles className="h-4 w-4" />
                    Generate {QUESTION_TYPE_LABELS[questionType]} Questions for this Topic
                  </button>
                )}
              </div>
            ) : isRemediationPending ? (
              <div className="space-y-3 rounded-2xl border border-sky-500/40 bg-sky-950/25 p-6 text-center">
                <Loader2 className="mx-auto h-8 w-8 animate-spin text-sky-400" />
                <h3 className="text-base font-semibold text-sky-100">
                  Preparing a Reinforcement Question...
                </h3>
                <p className="text-xs text-sky-200/80">
                  Based on your last mistake, a fresh reframed question is finishing in the
                  background.
                </p>
                <button
                  type="button"
                  onClick={onNextAdaptive}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-sky-400/50 bg-sky-500/15 px-3.5 py-2 text-xs font-semibold text-sky-100 hover:bg-sky-500/25"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Check Now
                </button>
              </div>
            ) : isTopicExhausted ? (
              <div className="space-y-4 rounded-2xl border border-emerald-500/40 bg-emerald-950/25 p-6 text-center">
                <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-400" />
                <div className="space-y-1.5">
                  <h3 className="text-base font-semibold text-emerald-100">
                    Topic Material Covered
                  </h3>
                  <p className="text-sm text-emerald-200/85">
                    {remediationTimedOut
                      ? "A new reinforcement question took longer than expected to finish. You can retry checking, switch to another topic, or repeat the questions."
                      : "Everything from this topic\u0027s material is covered! Would you like to switch to another topic or repeat the questions?"}
                  </p>
                </div>
                <div className="flex flex-wrap justify-center gap-2.5">
                  {remediationTimedOut && (
                    <button
                      type="button"
                      onClick={() => {
                        setRemediationTimedOut(false);
                        setRetryPollNonce((n) => n + 1);
                        onNextAdaptive();
                      }}
                      className="flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-500/15 px-4 py-2 text-sm font-medium text-sky-100 transition hover:bg-sky-500/25"
                    >
                      <RotateCcw className="h-4 w-4" />
                      Retry
                    </button>
                  )}
                  {onUnlockTopic && (
                    <button
                      type="button"
                      onClick={onUnlockTopic}
                      className="rounded-xl border border-zinc-700 bg-zinc-800 px-4 py-2 text-sm font-medium text-zinc-100 transition hover:bg-zinc-700"
                    >
                      Switch Topic
                    </button>
                  )}
                  {onRepeatQuestions && (
                    <button
                      type="button"
                      onClick={onRepeatQuestions}
                      className="flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400"
                    >
                      <RefreshCw className="h-4 w-4" />
                      Repeat Questions
                    </button>
                  )}
                </div>
              </div>
            ) : nextResponse?.all_mastered ? (
              <div className="space-y-4 rounded-2xl border border-emerald-500/40 bg-emerald-950/30 p-6 text-center">
                <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-400" />
                <div className="space-y-1">
                  <h3 className="text-lg font-semibold text-emerald-100">
                    All Concepts Mastered
                  </h3>
                  <p className="text-sm text-emerald-200/80">
                    Every concept in this workspace has reached or exceeded the {thresholdPct}%
                    mastery threshold.
                  </p>
                </div>
                <p className="text-xs text-zinc-400">
                  Click any concept node on the graph to review notes or lock focused practice.
                </p>
              </div>
            ) : question ? (
              <div className="space-y-5">
                {/* Target Concept Header */}
                <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 px-4 py-3">
                  <div className="flex items-center justify-between gap-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                    <span>
                      {QUESTION_TYPE_LABELS[question.question_type]}
                      {question.origin === "remediation" && (
                        <span className="ml-2 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] text-amber-300 normal-case">
                          Reinforcement
                        </span>
                      )}
                    </span>
                    <div className="flex items-center gap-2 font-mono text-[10px] normal-case">
                      {question.source_page_range && (
                        <span className="text-zinc-400">{question.source_page_range}</span>
                      )}
                      {typeof nextResponse?.available_unseen_count === "number" &&
                        nextResponse.total_question_count !== undefined &&
                        nextResponse.total_question_count > 0 && (
                          <span className="text-sky-300">
                            {nextResponse.available_unseen_count} unseen left
                          </span>
                        )}
                    </div>
                  </div>
                  <div className="mt-0.5 flex items-baseline justify-between gap-2">
                    <span className="text-base font-semibold text-zinc-100">
                      {question.concept_name}
                    </span>
                    <code className="text-xs text-zinc-400">{question.concept_key}</code>
                  </div>
                </div>

                {/* Question & Answer Form */}
                <form onSubmit={handleFormSubmit} className="space-y-4">
                  <p
                    className={`leading-relaxed text-zinc-100 ${
                      isFocusMode ? "text-base" : "text-sm"
                    }`}
                  >
                    {question.question_text}
                  </p>

                  {question.question_type === "mcq" ? (
                    <div className="space-y-2.5" role="radiogroup" aria-label="Answer options">
                      {question.options.map((option, idx) => {
                        const letter = String.fromCharCode(65 + idx);
                        const isSelected = selectedAnswer === option;
                        const isAnswered = submitResponse !== null;
                        const isCorrectOption =
                          isAnswered &&
                          option.trim().toLowerCase() ===
                            submitResponse.correct_answer.trim().toLowerCase();
                        const isWrongChosen =
                          isAnswered && isSelected && !submitResponse.is_correct;

                        let cardStyle =
                          "border-zinc-800 bg-zinc-950/60 text-zinc-200 hover:border-zinc-600";
                        if (isAnswered) {
                          if (isCorrectOption) {
                            cardStyle =
                              "border-emerald-500/70 bg-emerald-950/40 text-emerald-100";
                          } else if (isWrongChosen) {
                            cardStyle = "border-rose-500/70 bg-rose-950/40 text-rose-100";
                          } else {
                            cardStyle = "border-zinc-800/60 bg-zinc-950/30 text-zinc-400";
                          }
                        } else if (isSelected) {
                          cardStyle = "border-sky-400 bg-sky-950/40 text-sky-100";
                        }

                        return (
                          <button
                            key={option}
                            type="button"
                            disabled={isAnswered || submitting}
                            onClick={() => setSelectedAnswer(option)}
                            className={`flex w-full items-start gap-3 rounded-xl border px-3.5 py-3 text-left text-sm transition disabled:cursor-default ${cardStyle}`}
                          >
                            <span
                              className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md border text-xs font-semibold ${
                                isSelected
                                  ? "border-sky-400 bg-sky-500/20 text-sky-200"
                                  : "border-zinc-700 bg-zinc-900 text-zinc-400"
                              }`}
                            >
                              {letter}
                            </span>
                            <span className="flex-1 leading-snug">{option}</span>
                          </button>
                        );
                      })}
                    </div>
                  ) : question.question_type === "short_answer" ? (
                    <div className="space-y-1.5">
                      <label
                        htmlFor="diagnostic-short-answer"
                        className="block text-xs font-medium text-zinc-400"
                      >
                        Your Answer (graded on core keywords — grammar &amp; wording flexible)
                      </label>
                      <input
                        id="diagnostic-short-answer"
                        type="text"
                        value={selectedAnswer}
                        disabled={submitResponse !== null || submitting}
                        onChange={(e) => setSelectedAnswer(e.target.value)}
                        placeholder="Include the key technical terms..."
                        className={`w-full rounded-xl border border-zinc-700 bg-zinc-950 text-zinc-100 placeholder-zinc-500 focus:border-sky-500 focus:outline-none disabled:opacity-70 ${
                          isFocusMode ? "px-4 py-3 text-base" : "px-3.5 py-2.5 text-sm"
                        }`}
                      />
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      <label
                        htmlFor="diagnostic-long-answer"
                        className="block text-xs font-medium text-zinc-400"
                      >
                        {question.question_type === "applied"
                          ? "Your Working / Result (key terms & final result graded flexibly)"
                          : "Your Explanation (graded on core concepts — no grammar penalty)"}
                      </label>
                      <textarea
                        id="diagnostic-long-answer"
                        rows={isFocusMode ? 8 : 5}
                        value={selectedAnswer}
                        disabled={submitResponse !== null || submitting}
                        onChange={(e) => setSelectedAnswer(e.target.value)}
                        placeholder={
                          question.question_type === "applied"
                            ? "Show your calculation, trace, or design steps..."
                            : "Explain the concept clearly in your own words..."
                        }
                        className={`w-full resize-y rounded-xl border border-zinc-700 bg-zinc-950 leading-relaxed text-zinc-100 placeholder-zinc-500 focus:border-sky-500 focus:outline-none disabled:opacity-70 ${
                          isFocusMode ? "px-4 py-3 text-base" : "px-3.5 py-2.5 text-sm"
                        }`}
                      />
                    </div>
                  )}

                  {/* Instant <10ms Reveal Model Answer & Key Points Toggle (non-MCQ) */}
                  {question.question_type !== "mcq" && revealableModelAnswer && (
                    <div className="space-y-2">
                      <button
                        type="button"
                        onClick={() => setShowModelAnswer((prev) => !prev)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-zinc-600 hover:text-zinc-100"
                      >
                        {showModelAnswer ? (
                          <>
                            <EyeOff className="h-3.5 w-3.5 text-sky-400" />
                            Hide Model Answer &amp; Key Points
                          </>
                        ) : (
                          <>
                            <Eye className="h-3.5 w-3.5 text-sky-400" />
                            Reveal Model Answer &amp; Key Points
                          </>
                        )}
                      </button>

                      {showModelAnswer && (
                        <div className="space-y-2 rounded-xl border border-sky-500/30 bg-sky-950/20 p-3.5 text-xs">
                          <div className="font-semibold uppercase tracking-wider text-sky-300">
                            Model Answer
                          </div>
                          <div className="leading-relaxed text-zinc-200">
                            <SimpleMarkdown content={revealableModelAnswer} />
                          </div>
                          {revealableKeywords.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                              {revealableKeywords.map((kw) => (
                                <span
                                  key={kw}
                                  className="rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-200"
                                >
                                  {kw}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {submitResponse === null && (
                    <button
                      type="submit"
                      disabled={!selectedAnswer.trim() || submitting}
                      className="flex w-full items-center justify-center gap-2 rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {submitting ? (
                        <>
                          <Loader2 className="h-4 w-4 animate-spin" />
                          Grading &amp; Updating BKT...
                        </>
                      ) : (
                        "Submit Answer"
                      )}
                    </button>
                  )}
                </form>

                {/* Submission Result, Partial Credit Score, Keyword Highlights & Polite Root-Gap Choice */}
                {submitResponse && (() => {
                  const status =
                    submitResponse.grading_status ??
                    (submitResponse.is_correct ? "correct" : "incorrect");
                  const isPartial = status === "partial";
                  const isCorrectStatus = status === "correct";
                  const scorePct =
                    typeof submitResponse.score_percent === "number"
                      ? submitResponse.score_percent
                      : submitResponse.is_correct
                        ? 100
                        : 0;
                  const cardTone = isCorrectStatus
                    ? "border-emerald-500/50 bg-emerald-950/30"
                    : isPartial
                      ? "border-amber-500/50 bg-amber-950/25"
                      : "border-rose-500/50 bg-rose-950/30";
                  const titleTone = isCorrectStatus
                    ? "text-emerald-200"
                    : isPartial
                      ? "text-amber-200"
                      : "text-rose-200";
                  const badgeTone = isCorrectStatus
                    ? "border-emerald-500/40 bg-emerald-500/20 text-emerald-200"
                    : isPartial
                      ? "border-amber-500/40 bg-amber-500/20 text-amber-200"
                      : "border-rose-500/40 bg-rose-500/20 text-rose-200";
                  const headingLabel = isCorrectStatus
                    ? question.question_type === "mcq"
                      ? "Correct Answer"
                      : "Core Concepts Nailed"
                    : isPartial
                      ? "Partial Credit"
                      : "Needs Review";

                  return (
                  <div className="space-y-4 border-t border-zinc-800 pt-4">
                    <div className={`rounded-xl border p-4 ${cardTone}`}>
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {isCorrectStatus ? (
                            <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                          ) : isPartial ? (
                            <AlertTriangle className="h-5 w-5 text-amber-400" />
                          ) : (
                            <XCircle className="h-5 w-5 text-rose-400" />
                          )}
                          <span className={`text-sm font-semibold ${titleTone}`}>
                            {headingLabel}
                          </span>
                          {question.question_type !== "mcq" && (
                            <span
                              className={`rounded-md border px-2 py-0.5 font-mono text-xs font-semibold ${badgeTone}`}
                            >
                              {scorePct}%
                            </span>
                          )}
                        </div>

                        <div className="font-mono text-xs text-zinc-200">
                          {Math.round(submitResponse.previous_p_mastery * 100)}% &rarr;{" "}
                          <strong>{Math.round(submitResponse.updated_p_mastery * 100)}%</strong>
                        </div>
                      </div>

                      {question.question_type !== "mcq" && submitResponse.feedback_note && (
                        <p className="mt-2 text-xs leading-relaxed text-zinc-200">
                          {submitResponse.feedback_note}
                        </p>
                      )}

                      {!submitResponse.is_correct && (
                        <p className="mt-2 text-xs text-zinc-200">
                          Expected answer:{" "}
                          <strong className="text-emerald-300">
                            {submitResponse.correct_answer}
                          </strong>
                        </p>
                      )}

                      {/* Keyword-First Grading Highlights */}
                      {((submitResponse.matched_keywords ?? []).length > 0 ||
                        (submitResponse.missing_keywords ?? []).length > 0) && (
                        <div className="mt-3 space-y-2 border-t border-zinc-700/50 pt-2.5 text-xs">
                          {(submitResponse.matched_keywords ?? []).length > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-emerald-300">Nailed:</span>
                              {(submitResponse.matched_keywords ?? []).map((kw) => (
                                <span
                                  key={kw}
                                  className="rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-200"
                                >
                                  ✓ {kw}
                                </span>
                              ))}
                            </div>
                          )}
                          {(submitResponse.missing_keywords ?? []).length > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-amber-300">Missed:</span>
                              {(submitResponse.missing_keywords ?? []).map((kw) => (
                                <span
                                  key={kw}
                                  className="rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-200"
                                >
                                  • {kw}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}

                      {submitResponse.mastered && (
                        <p className="mt-2 text-xs font-medium text-emerald-300">
                          Concept mastered (&ge; {thresholdPct}% threshold reached).
                          {isLocked && " Staying locked on this topic as requested."}
                        </p>
                      )}
                    </div>

                    {/* Polite Root-Gap Choice (NEVER force-switches) */}
                    {showPoliteRootGapChoice && submitResponse.root_gap && (
                      <div className="space-y-3 rounded-xl border border-amber-500/45 bg-amber-950/25 p-4">
                        <div className="flex items-start gap-2.5">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                          <p className="text-xs leading-relaxed text-amber-100">
                            It looks like{" "}
                            <strong className="text-amber-50">
                              {submitResponse.root_gap.name}
                            </strong>{" "}
                            might be the foundation behind this mistake. Would you like to
                            review it first, or stay on this topic?
                          </p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              onPracticeRootGap(
                                submitResponse.node_id,
                                submitResponse.root_gap!.node_id
                              )
                            }
                            className="flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400"
                          >
                            Review {submitResponse.root_gap.name}
                            <ArrowRight className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setDismissedRootGapPrompt(true);
                              onStayOnTopic?.();
                            }}
                            className="rounded-xl border border-zinc-700 bg-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-100 transition hover:bg-zinc-700"
                          >
                            Stay on This Topic
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Micro Explanation */}
                    <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-4">
                      <div className="mb-1.5 flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-zinc-400">
                        <span>Micro-Explanation</span>
                        {submitResponse.source_page_range && (
                          <span className="font-mono text-[10px] font-normal text-zinc-500">
                            {submitResponse.source_page_range}
                          </span>
                        )}
                      </div>
                      <div className="text-sm leading-relaxed text-zinc-200">
                        <SimpleMarkdown content={submitResponse.micro_explanation} />
                      </div>
                    </div>

                    {/* Backward Root-Gap Trace */}
                    {!submitResponse.is_correct &&
                      submitResponse.root_gap_trace.length > 0 && (
                        <div className="space-y-3 rounded-xl border border-rose-500/40 bg-rose-950/20 p-4">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2 text-rose-200">
                              <GitBranch className="h-4 w-4 text-rose-400" />
                              <span className="text-xs font-semibold uppercase tracking-wider">
                                Backward Root-Gap Trace
                              </span>
                            </div>
                            <span className="rounded bg-rose-500/20 px-2 py-0.5 text-[10px] font-medium text-rose-200">
                              Highlighted on Graph
                            </span>
                          </div>

                          <ol className="space-y-2">
                            {submitResponse.root_gap_trace.map((step, index) => {
                              const isRoot =
                                submitResponse.root_gap?.node_id === step.node_id;
                              return (
                                <li key={step.node_id}>
                                  <button
                                    type="button"
                                    onClick={() => onFocusNode(step.node_id)}
                                    className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                                      isRoot
                                        ? "border-rose-500/70 bg-rose-950/50 text-rose-100"
                                        : "border-zinc-800 bg-zinc-950/60 text-zinc-300 hover:border-zinc-700"
                                    }`}
                                  >
                                    <div className="min-w-0">
                                      <div className="flex items-center gap-1.5">
                                        <span className="font-mono text-[10px] text-zinc-400">
                                          #{index}
                                        </span>
                                        <span className="truncate font-semibold">
                                          {step.name}
                                        </span>
                                        {isRoot && (
                                          <span className="rounded bg-rose-500 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                                            Root Gap
                                          </span>
                                        )}
                                      </div>
                                    </div>
                                    <span className="shrink-0 font-mono text-[11px]">
                                      {Math.round(step.p_mastery * 100)}%
                                    </span>
                                  </button>
                                </li>
                              );
                            })}
                          </ol>
                        </div>
                      )}

                    <button
                      type="button"
                      onClick={onNextAdaptive}
                      className="flex w-full items-center justify-center gap-2 rounded-xl border border-zinc-700 bg-zinc-800 px-4 py-2.5 text-sm font-medium text-zinc-100 transition hover:bg-zinc-700"
                    >
                      {isLocked ? "Next Question on This Topic" : "Next Adaptive Question"}
                      <ArrowRight className="h-4 w-4" />
                    </button>
                  </div>
                  );
                })()}
              </div>
            ) : null}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
