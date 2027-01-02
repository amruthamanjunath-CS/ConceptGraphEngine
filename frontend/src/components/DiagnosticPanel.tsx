"use client";

import { AnimatePresence, motion } from "framer-motion";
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
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Unlock,
  X,
  XCircle,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { SimpleMarkdown } from "@/components/SimpleMarkdown";
import { NotesSkeleton, QuestionSkeleton } from "@/components/Skeleton";
import {
  ALL_QUESTION_TYPES,
  QUESTION_TYPE_LABELS,
  QUESTION_TYPE_SHORT_LABELS,
  getAnswerDraft,
  saveAnswerDraft,
  type ConceptNode,
  type DiagnosticNextResponse,
  type DiagnosticSubmitResponse,
  type QuestionType,
} from "@/lib/api";
import {
  buttonTap,
  cascadeItem,
  checkPop,
  EASE_OUT,
  shakeIncorrect,
  SPRING_ACCORDION,
  SPRING_SNAPPY,
  staggerContainer,
} from "@/lib/motion";

export type DiagnosticViewMode = "graph" | "split" | "focus";

interface DiagnosticPanelProps {
  isOpen: boolean;
  viewMode?: DiagnosticViewMode;
  enableCloudDrafts?: boolean;
  workspaceIngestStatus?: string | null;
  loadingNext: boolean;
  submitting: boolean;
  generatingFormat?: boolean;
  generatingMore?: boolean;
  generatingNotes?: boolean;
  referenceFilename?: string | null;
  referenceStyleSummary?: string | null;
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
  onGenerateMore?: (nodeId: string, qType: QuestionType) => void;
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
const DRAFT_AUTOSAVE_DEBOUNCE_MS = 1000;

type DraftSyncStatus = "idle" | "saving" | "saved" | "error";

function isDraftEligibleQuestionType(qType: QuestionType | undefined): boolean {
  return qType === "short_answer" || qType === "long_answer" || qType === "applied";
}

const REASON_LABELS: Record<string, string> = {
  explicit_target: "Selected Topic",
  topic_locked: "Focused Topic",
  topic_locked_repeat: "Focused Topic · Extra Practice",
  root_gap_drilldown: "Foundation Review",
  topological_frontier: "Next Up",
  earliest_unmastered: "Recommended Next",
  all_concepts_mastered: "All Mastered",
};

export function DiagnosticPanel({
  isOpen,
  viewMode,
  enableCloudDrafts = false,
  workspaceIngestStatus,
  loadingNext,
  submitting,
  generatingFormat = false,
  generatingMore = false,
  generatingNotes = false,
  referenceFilename,
  referenceStyleSummary,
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
  onGenerateMore,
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
  const [draftStatus, setDraftStatus] = useState<DraftSyncStatus>("idle");
  const activeTopicKeyRef = useRef<string>("");
  const draftDebounceRef = useRef<number | null>(null);
  const draftLoadSeqRef = useRef(0);
  const draftSaveSeqRef = useRef(0);
  const activeDraftQuestionIdRef = useRef<string | null>(null);
  const lastSavedDraftRef = useRef<string>("");
  const userDirtyDraftRef = useRef(false);
  const currentTopicKey = `${lockedNodeId ?? ""}|${activeNode?.id ?? ""}|${questionType}`;
  activeTopicKeyRef.current = currentTopicKey;

  const isLocked = Boolean(lockedNodeId);
  const rawQuestionForDraft = nextResponse?.question ?? null;
  const activeQuestionForDraft =
    isLocked && rawQuestionForDraft && rawQuestionForDraft.node_id !== lockedNodeId
      ? null
      : rawQuestionForDraft;
  const activeDraftQuestionId = activeQuestionForDraft?.question_id ?? null;
  const activeDraftQuestionType = activeQuestionForDraft?.question_type;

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
    if (draftDebounceRef.current !== null) {
      window.clearTimeout(draftDebounceRef.current);
      draftDebounceRef.current = null;
    }
    draftSaveSeqRef.current += 1;
    lastSavedDraftRef.current = "";
    userDirtyDraftRef.current = false;
    setDraftStatus("idle");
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

  // Clear local draft state on successful answer submission (backend deletes DB row atomically)
  useEffect(() => {
    if (submitResponse === null) {
      return;
    }
    if (draftDebounceRef.current !== null) {
      window.clearTimeout(draftDebounceRef.current);
      draftDebounceRef.current = null;
    }
    draftSaveSeqRef.current += 1;
    lastSavedDraftRef.current = "";
    userDirtyDraftRef.current = false;
    setDraftStatus("idle");
  }, [submitResponse]);

  // Load cloud-synced draft for authenticated users when a text question is displayed
  useEffect(() => {
    activeDraftQuestionIdRef.current = activeDraftQuestionId;

    if (
      !isOpen ||
      !enableCloudDrafts ||
      !activeDraftQuestionId ||
      !isDraftEligibleQuestionType(activeDraftQuestionType) ||
      submitResponse !== null
    ) {
      return;
    }

    let cancelled = false;
    const expectedQuestionId = activeDraftQuestionId;
    const loadSeq = ++draftLoadSeqRef.current;

    void getAnswerDraft(expectedQuestionId)
      .then((res) => {
        if (
          cancelled ||
          draftLoadSeqRef.current !== loadSeq ||
          activeDraftQuestionIdRef.current !== expectedQuestionId
        ) {
          return;
        }
        lastSavedDraftRef.current = res.draft_text;
        if (!userDirtyDraftRef.current && res.draft_text) {
          setSelectedAnswer(res.draft_text);
          setDraftStatus("saved");
        }
      })
      .catch(() => {
        if (
          cancelled ||
          draftLoadSeqRef.current !== loadSeq ||
          activeDraftQuestionIdRef.current !== expectedQuestionId
        ) {
          return;
        }
        setDraftStatus("error");
      });

    return () => {
      cancelled = true;
    };
  }, [
    isOpen,
    enableCloudDrafts,
    activeDraftQuestionId,
    activeDraftQuestionType,
    submitResponse,
  ]);

  // Clean up any pending auto-save timer on unmount
  useEffect(() => {
    return () => {
      if (draftDebounceRef.current !== null) {
        window.clearTimeout(draftDebounceRef.current);
        draftDebounceRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    setRemediationTimedOut(false);
    setPackPollTimedOut(false);
  }, [lockedNodeId, activeNode?.id, questionType]);

  // Bounded auto-poll while a mistake-triggered remediation question is generating (2s interval, 25s cap)
  useEffect(() => {
    if (
      !isOpen ||
      !onPollRemediation ||
      nextResponse?.status !== "remediation_pending" ||
      remediationTimedOut
    ) {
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

  const question = activeQuestionForDraft;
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

  function handleDraftTextChange(nextValue: string) {
    setSelectedAnswer(nextValue);
    userDirtyDraftRef.current = true;

    if (
      !enableCloudDrafts ||
      !question ||
      submitResponse !== null ||
      !isDraftEligibleQuestionType(question.question_type)
    ) {
      return;
    }

    if (draftDebounceRef.current !== null) {
      window.clearTimeout(draftDebounceRef.current);
      draftDebounceRef.current = null;
    }

    if (nextValue === lastSavedDraftRef.current) {
      setDraftStatus(nextValue.trim() ? "saved" : "idle");
      return;
    }

    const targetQuestionId = question.question_id;
    const saveSeq = ++draftSaveSeqRef.current;
    draftDebounceRef.current = window.setTimeout(() => {
      draftDebounceRef.current = null;
      if (
        activeDraftQuestionIdRef.current !== targetQuestionId ||
        draftSaveSeqRef.current !== saveSeq
      ) {
        return;
      }
      setDraftStatus("saving");
      void saveAnswerDraft(targetQuestionId, nextValue)
        .then((res) => {
          if (
            activeDraftQuestionIdRef.current !== targetQuestionId ||
            draftSaveSeqRef.current !== saveSeq
          ) {
            return;
          }
          lastSavedDraftRef.current = res.draft_text;
          setDraftStatus(res.draft_text.trim() ? "saved" : "idle");
        })
        .catch(() => {
          if (
            activeDraftQuestionIdRef.current !== targetQuestionId ||
            draftSaveSeqRef.current !== saveSeq
          ) {
            return;
          }
          setDraftStatus("error");
        });
    }, DRAFT_AUTOSAVE_DEBOUNCE_MS);
  }

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question || !selectedAnswer.trim() || submitting) {
      return;
    }
    if (draftDebounceRef.current !== null) {
      window.clearTimeout(draftDebounceRef.current);
      draftDebounceRef.current = null;
    }
    draftSaveSeqRef.current += 1;
    setError(null);
    onClearError?.();
    onSubmitAnswer(question.question_id, selectedAnswer.trim());
  }

  const draftStatusIndicator =
    enableCloudDrafts && submitResponse === null && draftStatus !== "idle" ? (
      <span
        aria-live="polite"
        className={`shrink-0 text-[11px] font-medium ${
          draftStatus === "error" ? "text-amber-text" : "text-muted"
        }`}
      >
        {draftStatus === "saving"
          ? "Saving draft..."
          : draftStatus === "saved"
            ? "Draft saved"
            : "Couldn't save draft"}
      </span>
    ) : null;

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
      ? "flex h-full w-full flex-col bg-canvas"
      : viewMode === "split"
        ? "flex h-full w-full flex-col border-t border-border-subtle bg-surface lg:border-l lg:border-t-0"
        : "flex h-full w-full max-w-xl flex-col border-l border-border-subtle bg-surface";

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
    <motion.div
      key={effectiveNodeId ?? "notes-empty"}
      initial={{ opacity: 0.4 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.15, ease: EASE_OUT }}
      className="space-y-4"
    >
      <div
        className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-surface px-4 py-3"
        style={{ boxShadow: "var(--shadow-card)" }}
      >
        <div className="min-w-0">
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted">
            Study Notes
          </div>
          <div className="truncate text-base font-semibold text-primary">
            {displayTopicName}
          </div>
        </div>
        {(activeNode?.source_page_ranges ?? []).length > 0 && (
          <span className="flex shrink-0 items-center gap-1 rounded-md border border-border-subtle bg-subtle px-2 py-1 font-mono text-[10px] text-muted">
            <FileText className="h-3 w-3" />
            {(activeNode?.source_page_ranges ?? []).join(", ")}
          </span>
        )}
      </div>

      {hasNotesContent && activeNode?.notes_markdown ? (
        <div
          className="rounded-xl border border-border-subtle bg-surface p-4 sm:p-5"
          style={{ boxShadow: "var(--shadow-card)" }}
        >
          <SimpleMarkdown content={activeNode.notes_markdown} />
        </div>
      ) : isActivelyBuildingNotes ? (
        <div className="space-y-3">
          <NotesSkeleton />
          <p className="text-center text-xs text-muted">
            {generatingNotes || packStatus === "building"
              ? "Creating simple notes for this topic..."
              : "Queued to create simple notes..."}
          </p>
        </div>
      ) : effectiveNodeId ? (
        <div className="space-y-3 rounded-xl border border-border-subtle bg-surface p-6 text-center">
          <BookOpen className="mx-auto h-7 w-7 text-muted" />
          <div className="space-y-1">
            <p className="text-sm font-medium text-primary">
              {packStatus === "failed"
                ? "Study note generation failed for this concept."
                : "No simplified notes generated yet for this concept."}
            </p>
            <p className="text-xs text-muted">
              {packStatus === "failed"
                ? activeNode?.pack_error?.trim() ||
                  "Retry below to rebuild simplified notes and questions for this concept."
                : packStatus === "queued" && workspaceIngestStatus !== "processing"
                  ? "This workspace predates automatic note building. Generate notes on demand below, or re-upload the PDF for full page-referenced notes."
                  : "Generate concise study notes for this concept right now."}
            </p>
          </div>
          {packStatus === "failed" && onRetryPack ? (
            <motion.button
              type="button"
              whileTap={buttonTap}
              onClick={() => {
                setPackPollTimedOut(false);
                onRetryPack(effectiveNodeId);
              }}
              className="inline-flex items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-rose-500"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Retry Notes
            </motion.button>
          ) : (
            onGenerateNotes && (
              <motion.button
                type="button"
                whileTap={buttonTap}
                onClick={() => {
                  setPackPollTimedOut(false);
                  onGenerateNotes(effectiveNodeId);
                }}
                className="inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-fg transition hover:bg-accent-hover"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Generate Simplified Notes
              </motion.button>
            )
          )}
        </div>
      ) : (
        <div className="space-y-2 rounded-xl border border-border-subtle bg-surface p-6 text-center">
          <BookOpen className="mx-auto h-7 w-7 text-muted" />
          <p className="text-sm font-medium text-primary">No concept selected yet</p>
          <p className="text-xs text-muted">
            Click Back to Concept Graph and select a topic to read its simplified notes.
          </p>
        </div>
      )}
    </motion.div>
  );

  return (
    <aside
      aria-label="Notes & Practice"
      className={asideClasses}
      style={viewMode !== "focus" ? { boxShadow: "var(--shadow-elevated)" } : undefined}
    >
      {/* Header */}
      <div className="shrink-0 border-b border-border-subtle bg-surface/90 backdrop-blur-md">
        <div className={headerInnerClasses}>
          {/* Top bar: Back to Concept Graph (top-left) + Title + Close */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2.5">
              <motion.button
                type="button"
                whileTap={buttonTap}
                onClick={onBackToGraph ?? onClose}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border-subtle bg-subtle px-2.5 py-1.5 text-xs font-medium text-secondary transition hover:border-accent-border hover:bg-hover hover:text-primary"
              >
                <ArrowLeft className="h-3.5 w-3.5 text-accent-text" />
                Back to Concept Graph
              </motion.button>

              <div className="flex min-w-0 items-center gap-2">
                <div className="hidden h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-text sm:flex">
                  <Sparkles className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="truncate text-sm font-semibold text-primary">
                      Notes &amp; Practice
                    </h2>
                    {statusBadgeText && (
                      <span
                        title={packStatus === "failed" ? activeNode?.pack_error ?? undefined : undefined}
                        className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
                          packStatus === "ready"
                            ? "border-slate-200 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400"
                            : packStatus === "building"
                              ? "border-accent-border bg-accent-soft text-accent-text"
                              : packStatus === "failed"
                                ? "border-rose-border bg-rose-soft text-rose-text"
                                : "border-border-subtle bg-subtle text-muted"
                        }`}
                      >
                        {statusBadgeText}
                      </span>
                    )}
                    {(referenceFilename || referenceStyleSummary) && (
                      <span
                        title={referenceStyleSummary ?? undefined}
                        className="hidden max-w-[180px] shrink-0 truncate rounded-md border border-border-subtle bg-subtle px-1.5 py-0.5 text-[10px] font-medium text-muted sm:inline-block"
                      >
                        Exam Style: {referenceFilename || "Custom Focus"}
                      </span>
                    )}
                    {packStatus === "failed" && effectiveNodeId && onRetryPack && (
                      <motion.button
                        type="button"
                        whileTap={buttonTap}
                        onClick={() => {
                          setPackPollTimedOut(false);
                          onRetryPack(effectiveNodeId);
                        }}
                        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-rose-border bg-rose-soft px-2 py-0.5 text-[10px] font-semibold text-rose-text transition hover:opacity-90"
                      >
                        <RotateCcw className="h-2.5 w-2.5" />
                        Retry Notes
                      </motion.button>
                    )}
                  </div>
                  <p className="truncate text-[11px] text-muted">{reasonLabel}</p>
                </div>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-muted transition hover:bg-hover hover:text-primary"
              aria-label="Close study panel"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* Strict Topic Lock Banner */}
          {isLocked && (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-accent-border bg-accent-soft px-3 py-2 text-xs">
              <div className="flex min-w-0 items-center gap-1.5 text-accent-text">
                <Lock className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">
                  Topic Locked: <strong className="text-primary">{displayTopicName}</strong>
                </span>
              </div>
              {onUnlockTopic && (
                <button
                  type="button"
                  onClick={onUnlockTopic}
                  className="flex shrink-0 items-center gap-1 rounded-lg border border-accent-border bg-surface px-2 py-1 text-[11px] font-medium text-accent-text transition hover:bg-hover"
                >
                  <Unlock className="h-3 w-3" />
                  Unlock / Switch Topic
                </button>
              )}
            </div>
          )}

          {/* Primary View Tabs + Multi-Format Question Tabs */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex rounded-lg border border-border-subtle bg-subtle p-0.5 text-xs">
              {isFocusMode && (
                <button
                  type="button"
                  onClick={() => setPanelTab("both")}
                  className={`relative flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
                    panelTab === "both"
                      ? "text-primary"
                      : "text-muted hover:text-primary"
                  }`}
                >
                  {panelTab === "both" && (
                    <motion.span
                      layoutId="panel-tab-pill"
                      transition={SPRING_SNAPPY}
                      aria-hidden="true"
                      className="absolute inset-0 z-0 rounded-md bg-surface shadow-xs"
                    />
                  )}
                  <Columns2 className="relative z-10 h-3.5 w-3.5" />
                  <span className="relative z-10">Notes + Questions</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => setPanelTab("notes")}
                className={`relative flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
                  panelTab === "notes"
                    ? "text-primary"
                    : "text-muted hover:text-primary"
                }`}
              >
                {panelTab === "notes" && (
                  <motion.span
                    layoutId="panel-tab-pill"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 z-0 rounded-md bg-surface shadow-xs"
                  />
                )}
                <BookOpen className="relative z-10 h-3.5 w-3.5" />
                <span className="relative z-10">Simplified Notes</span>
              </button>
              <button
                type="button"
                onClick={() => setPanelTab("practice")}
                className={`relative flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
                  panelTab === "practice" || (!isFocusMode && panelTab === "both")
                    ? "text-primary"
                    : "text-muted hover:text-primary"
                }`}
              >
                {(panelTab === "practice" || (!isFocusMode && panelTab === "both")) && (
                  <motion.span
                    layoutId="panel-tab-pill"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 z-0 rounded-md bg-surface shadow-xs"
                  />
                )}
                <HelpCircle className="relative z-10 h-3.5 w-3.5" />
                <span className="relative z-10">Practice Questions</span>
              </button>
            </div>

            {/* Multi-Format Question Tabs */}
            <div
              className={`flex flex-wrap gap-1 rounded-lg border border-border-subtle bg-subtle p-0.5 text-[11px] ${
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
                    className={`relative flex flex-1 items-center justify-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors sm:flex-initial ${
                      active
                        ? "text-accent-text"
                        : "text-muted hover:text-primary"
                    }`}
                  >
                    {active && (
                      <motion.span
                        layoutId="question-format-pill"
                        transition={SPRING_SNAPPY}
                        aria-hidden="true"
                        className="absolute inset-0 z-0 rounded-md bg-accent-soft ring-1 ring-accent-border"
                      />
                    )}
                    <span className="relative z-10">{QUESTION_TYPE_SHORT_LABELS[fmt]}</span>
                    {activeNode && (
                      <span className="relative z-10 font-mono text-[10px] opacity-75">
                        {count}
                      </span>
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
              className="lg:sticky lg:top-0 lg:col-span-5 lg:max-h-[calc(100vh-14.5rem)] lg:overflow-y-auto lg:pr-1"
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
                  className="rounded-xl border border-rose-border bg-rose-soft p-3.5 text-sm text-rose-text"
                >
                  {errorBanner}
                </div>
              )}

              {/* Keep question container mounted without blank mode="wait" flash */}
              <div className="relative">
                {loadingNext && !generatingFormat && question && (
                  <div className="mb-3 flex items-center gap-2 rounded-lg border border-accent-border bg-accent-soft px-3 py-1.5 text-xs font-medium text-accent-text">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Updating practice question…
                  </div>
                )}

                {(loadingNext && !question) || generatingFormat ? (
                  <motion.div
                    key="loading-question"
                    initial={{ opacity: 0.45 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                  >
                    <QuestionSkeleton
                      label={
                        generatingFormat
                          ? `Creating ${QUESTION_TYPE_LABELS[questionType]} questions from your PDF...`
                          : "Loading practice question..."
                      }
                    />
                  </motion.div>
                ) : isFormatNotGenerated && effectiveNodeId ? (
                  <motion.div
                    key="format-not-generated"
                    initial={{ opacity: 0.4 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                    className="space-y-4 rounded-2xl border border-border-subtle bg-surface p-6 text-center"
                    style={{ boxShadow: "var(--shadow-card)" }}
                  >
                    <Sparkles className="mx-auto h-9 w-9 text-accent-text" />
                    <div className="space-y-1">
                      <h3 className="text-base font-semibold text-primary">
                        No {QUESTION_TYPE_LABELS[questionType]} Questions Yet
                      </h3>
                      <p className="text-xs text-muted">
                        This format wasn&apos;t created during upload. Build it right now from
                        your uploaded PDF — no need to re-upload!
                      </p>
                    </div>
                    {onGenerateFormat && (
                      <motion.button
                        type="button"
                        whileTap={buttonTap}
                        onClick={() => onGenerateFormat(effectiveNodeId, questionType)}
                        className="inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover"
                      >
                        <Sparkles className="h-4 w-4" />
                        Generate {QUESTION_TYPE_LABELS[questionType]} Questions for this Topic
                      </motion.button>
                    )}
                  </motion.div>
                ) : isRemediationPending ? (
                  <motion.div
                    key="remediation-pending"
                    initial={{ opacity: 0.4 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                    className="space-y-3 rounded-2xl border border-accent-border bg-accent-soft p-6 text-center"
                  >
                    <Loader2 className="mx-auto h-7 w-7 animate-spin text-accent-text" />
                    <h3 className="text-base font-semibold text-primary">
                      Preparing a Reinforcement Question...
                    </h3>
                    <p className="text-xs text-secondary">
                      Based on your last mistake, a fresh reframed question is finishing in the
                      background.
                    </p>
                    <motion.button
                      type="button"
                      whileTap={buttonTap}
                      onClick={onNextAdaptive}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-accent-border bg-surface px-3.5 py-2 text-xs font-semibold text-accent-text hover:bg-hover"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      Check Now
                    </motion.button>
                  </motion.div>
                ) : isTopicExhausted ? (
                  <motion.div
                    key="topic-exhausted"
                    initial={{ opacity: 0.4 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                    className="space-y-4 rounded-2xl border border-mastered-border bg-mastered-soft p-6 text-center"
                  >
                    <motion.div animate={checkPop} className="inline-flex">
                      <CheckCircle2 className="h-10 w-10 text-mastered" />
                    </motion.div>
                    <div className="space-y-1.5">
                      <h3 className="text-base font-semibold text-primary">
                        Topic Material Covered
                      </h3>
                      <p className="text-sm text-secondary">
                        {remediationTimedOut
                          ? "A new reinforcement question took longer than expected to finish. You can retry checking, switch to another topic, or repeat the questions."
                          : "Everything from this topic\u0027s material is covered! Would you like to switch to another topic or repeat the questions?"}
                      </p>
                    </div>
                    <div className="flex flex-wrap justify-center gap-2.5">
                      {remediationTimedOut && (
                        <motion.button
                          type="button"
                          whileTap={buttonTap}
                          onClick={() => {
                            setRemediationTimedOut(false);
                            setRetryPollNonce((n) => n + 1);
                            onNextAdaptive();
                          }}
                          className="flex items-center gap-1.5 rounded-xl border border-accent-border bg-accent-soft px-4 py-2 text-sm font-medium text-accent-text transition hover:opacity-90"
                        >
                          <RotateCcw className="h-4 w-4" />
                          Retry
                        </motion.button>
                      )}
                      {onUnlockTopic && (
                        <motion.button
                          type="button"
                          whileTap={buttonTap}
                          onClick={onUnlockTopic}
                          className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-primary transition hover:bg-hover"
                        >
                          Switch Topic
                        </motion.button>
                      )}
                      {onRepeatQuestions && (
                        <motion.button
                          type="button"
                          whileTap={buttonTap}
                          onClick={onRepeatQuestions}
                          className="flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500"
                        >
                          <RefreshCw className="h-4 w-4" />
                          Repeat Questions
                        </motion.button>
                      )}
                    </div>
                  </motion.div>
                ) : nextResponse?.all_mastered ? (
                  <motion.div
                    key="all-mastered"
                    initial={{ opacity: 0.4 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                    className="space-y-4 rounded-2xl border border-mastered-border bg-mastered-soft p-6 text-center"
                  >
                    <motion.div animate={checkPop} className="inline-flex">
                      <CheckCircle2 className="h-10 w-10 text-mastered" />
                    </motion.div>
                    <div className="space-y-1">
                      <h3 className="text-lg font-semibold text-primary">
                        All Concepts Mastered
                      </h3>
                      <p className="text-sm text-secondary">
                        Every concept in this workspace has reached or exceeded the {thresholdPct}%
                        mastery threshold.
                      </p>
                    </div>
                    <p className="text-xs text-muted">
                      Click any concept node on the graph to review notes or lock focused practice.
                    </p>
                  </motion.div>
                ) : question ? (
                  <motion.div
                    key={question.question_id}
                    initial={{ opacity: 0.4 }}
                    animate={{ opacity: loadingNext ? 0.6 : 1 }}
                    transition={{ duration: 0.15, ease: EASE_OUT }}
                    className="space-y-5"
                  >
                    {/* Target Concept Header */}
                    <div
                      className="rounded-xl border border-border-subtle bg-surface px-4 py-3"
                      style={{ boxShadow: "var(--shadow-card)" }}
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px] font-medium uppercase tracking-wider text-muted">
                        <span>
                          {QUESTION_TYPE_LABELS[question.question_type]}
                          {question.origin === "remediation" && (
                            <span className="ml-2 rounded border border-amber-border bg-amber-soft px-1.5 py-0.5 text-[10px] normal-case text-amber-text">
                              Reinforcement
                            </span>
                          )}
                        </span>
                        <div className="flex items-center gap-2 font-mono text-[10px] normal-case">
                          {question.source_page_range && (
                            <span className="text-muted">{question.source_page_range}</span>
                          )}
                          {typeof nextResponse?.available_unseen_count === "number" &&
                            nextResponse.total_question_count !== undefined &&
                            nextResponse.total_question_count > 0 && (
                              <span className="text-accent-text">
                                {nextResponse.available_unseen_count} unseen left
                              </span>
                            )}
                        </div>
                      </div>
                      <div className="mt-0.5 flex items-baseline justify-between gap-2">
                        <span className="text-base font-semibold text-primary">
                          {question.concept_name}
                        </span>
                      </div>
                    </div>

                    {/* Question & Answer Form */}
                    <form onSubmit={handleFormSubmit} className="space-y-4">
                      <p
                        className={`leading-relaxed text-primary ${
                          isFocusMode ? "text-base" : "text-sm"
                        }`}
                      >
                        {question.question_text}
                      </p>

                      {question.question_type === "mcq" ? (
                        <motion.div
                          variants={staggerContainer}
                          initial="hidden"
                          animate="visible"
                          className="space-y-2.5"
                          role="radiogroup"
                          aria-label="Answer options"
                        >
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
                              "border-border-subtle bg-surface text-secondary hover:border-border-strong hover:text-primary";
                            if (isAnswered) {
                              if (isCorrectOption) {
                                cardStyle =
                                  "border-mastered-border bg-mastered-soft text-primary";
                              } else if (isWrongChosen) {
                                cardStyle =
                                  "border-rose-border bg-rose-soft text-primary";
                              } else {
                                cardStyle =
                                  "border-border-subtle bg-subtle/60 text-muted";
                              }
                            } else if (isSelected) {
                              cardStyle =
                                "border-accent bg-accent-soft text-primary ring-1 ring-accent-border";
                            }

                            return (
                              <motion.button
                                key={option}
                                variants={cascadeItem}
                                animate={isWrongChosen ? shakeIncorrect : undefined}
                                whileHover={!isAnswered ? { y: -1 } : undefined}
                                whileTap={!isAnswered ? buttonTap : undefined}
                                type="button"
                                disabled={isAnswered || submitting}
                                onClick={() => setSelectedAnswer(option)}
                                className={`flex w-full items-start gap-3 rounded-xl border px-3.5 py-3 text-left text-sm transition-colors disabled:cursor-default ${cardStyle}`}
                              >
                                <span
                                  className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md border text-xs font-semibold ${
                                    isCorrectOption
                                      ? "border-mastered-border bg-mastered-bar text-white"
                                      : isWrongChosen
                                        ? "border-rose-border bg-rose-bar text-white"
                                        : isSelected
                                          ? "border-accent bg-accent text-accent-fg"
                                          : "border-border-subtle bg-subtle text-muted"
                                  }`}
                                >
                                  {letter}
                                </span>
                                <span className="flex-1 leading-snug">{option}</span>
                              </motion.button>
                            );
                          })}
                        </motion.div>
                      ) : question.question_type === "short_answer" ? (
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor="diagnostic-short-answer"
                              className="block text-xs font-medium text-muted"
                            >
                              Your Answer (graded on core keywords — grammar &amp; wording flexible)
                            </label>
                            {draftStatusIndicator}
                          </div>
                          <input
                            id="diagnostic-short-answer"
                            type="text"
                            value={selectedAnswer}
                            disabled={submitResponse !== null || submitting}
                            onChange={(e) => handleDraftTextChange(e.target.value)}
                            placeholder="Include the key technical terms..."
                            className={`w-full rounded-xl border border-border-strong bg-surface text-primary placeholder:text-muted/70 focus:border-accent focus:outline-none disabled:opacity-70 ${
                              isFocusMode ? "px-4 py-3 text-base" : "px-3.5 py-2.5 text-sm"
                            }`}
                          />
                        </div>
                      ) : (
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor="diagnostic-long-answer"
                              className="block text-xs font-medium text-muted"
                            >
                              {question.question_type === "applied"
                                ? "Your Working / Result (key terms & final result graded flexibly)"
                                : "Your Explanation (graded on core concepts — no grammar penalty)"}
                            </label>
                            {draftStatusIndicator}
                          </div>
                          <textarea
                            id="diagnostic-long-answer"
                            rows={isFocusMode ? 8 : 5}
                            value={selectedAnswer}
                            disabled={submitResponse !== null || submitting}
                            onChange={(e) => handleDraftTextChange(e.target.value)}
                            placeholder={
                              question.question_type === "applied"
                                ? "Show your calculation, trace, or design steps..."
                                : "Explain the concept clearly in your own words..."
                            }
                            className={`w-full resize-y rounded-xl border border-border-strong bg-surface leading-relaxed text-primary placeholder:text-muted/70 focus:border-accent focus:outline-none disabled:opacity-70 ${
                              isFocusMode ? "px-4 py-3 text-base" : "px-3.5 py-2.5 text-sm"
                            }`}
                          />
                        </div>
                      )}

                      {/* Instant <10ms Reveal Model Answer & Key Points Toggle (non-MCQ) */}
                      {question.question_type !== "mcq" && revealableModelAnswer && (
                        <div className="space-y-2">
                          <motion.button
                            type="button"
                            whileTap={buttonTap}
                            onClick={() => setShowModelAnswer((prev) => !prev)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-secondary transition hover:border-border-strong hover:text-primary"
                          >
                            {showModelAnswer ? (
                              <>
                                <EyeOff className="h-3.5 w-3.5 text-accent-text" />
                                Hide Model Answer &amp; Key Points
                              </>
                            ) : (
                              <>
                                <Eye className="h-3.5 w-3.5 text-accent-text" />
                                Reveal Model Answer &amp; Key Points
                              </>
                            )}
                          </motion.button>

                          <AnimatePresence initial={false}>
                            {showModelAnswer && (
                              <motion.div
                                initial={{ opacity: 0, scaleY: 0.92, y: -6 }}
                                animate={{ opacity: 1, scaleY: 1, y: 0 }}
                                exit={{ opacity: 0, scaleY: 0.94, y: -4 }}
                                transition={SPRING_ACCORDION}
                                className="origin-top space-y-2 rounded-xl border border-accent-border bg-accent-soft p-3.5 text-xs"
                              >
                                <div className="font-semibold uppercase tracking-wider text-accent-text">
                                  Model Answer
                                </div>
                                <div className="leading-relaxed text-primary">
                                  <SimpleMarkdown content={revealableModelAnswer} />
                                </div>
                                {revealableKeywords.length > 0 && (
                                  <div className="flex flex-wrap gap-1.5 pt-1">
                                    {revealableKeywords.map((kw) => (
                                      <span
                                        key={kw}
                                        className="rounded-md border border-accent-border bg-surface px-2 py-0.5 text-[11px] font-medium text-accent-text"
                                      >
                                        {kw}
                                      </span>
                                    ))}
                                  </div>
                                )}
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                      )}

                      {submitResponse === null && (
                        <motion.button
                          type="submit"
                          whileTap={buttonTap}
                          disabled={!selectedAnswer.trim() || submitting}
                          className="flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {submitting ? (
                            <>
                              <Loader2 className="h-4 w-4 animate-spin" />
                              Checking your answer...
                            </>
                          ) : (
                            "Submit Answer"
                          )}
                        </motion.button>
                      )}
                    </form>

                    {/* Submission Result, Partial Credit Score, Keyword Highlights & Polite Root-Gap Choice */}
                    <AnimatePresence>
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
                          ? "border-mastered-border bg-mastered-soft"
                          : isPartial
                            ? "border-amber-border bg-amber-soft"
                            : "border-rose-border bg-rose-soft";
                        const titleTone = isCorrectStatus
                          ? "text-mastered-text"
                          : isPartial
                            ? "text-amber-text"
                            : "text-rose-text";
                        const badgeTone = isCorrectStatus
                          ? "border-mastered-border bg-surface text-mastered-text"
                          : isPartial
                            ? "border-amber-border bg-surface text-amber-text"
                            : "border-rose-border bg-surface text-rose-text";
                        const headingLabel = isCorrectStatus
                          ? question.question_type === "mcq"
                            ? "Correct Answer"
                            : "Core Concepts Nailed"
                          : isPartial
                            ? "Partial Credit"
                            : "Needs Review";

                        return (
                          <motion.div
                            key={submitResponse.question_id + "-feedback"}
                            initial={{ opacity: 0, y: 12 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.25, ease: EASE_OUT }}
                            className="space-y-4 border-t border-border-subtle pt-4"
                          >
                            <motion.div
                              animate={
                                !isCorrectStatus && !isPartial ? shakeIncorrect : undefined
                              }
                              className={`relative overflow-hidden rounded-xl border p-4 ${cardTone}`}
                            >
                              {/* Warm amber pulse halo on partial credit answers */}
                              {isPartial && (
                                <motion.div
                                  aria-hidden="true"
                                  initial={{ opacity: 0.5, scale: 0.96 }}
                                  animate={{ opacity: [0.5, 0, 0.35, 0], scale: [0.98, 1.04, 1, 1.05] }}
                                  transition={{ duration: 1.2, ease: EASE_OUT }}
                                  className="pointer-events-none absolute -inset-1 rounded-xl ring-2 ring-amber-bar"
                                />
                              )}

                              <div className="relative flex items-center justify-between gap-2">
                                <div className="flex items-center gap-2">
                                  {isCorrectStatus ? (
                                    <motion.span animate={checkPop} className="inline-flex">
                                      <CheckCircle2 className="h-5 w-5 text-mastered" />
                                    </motion.span>
                                  ) : isPartial ? (
                                    <AlertTriangle className="h-5 w-5 text-amber-sem" />
                                  ) : (
                                    <XCircle className="h-5 w-5 text-rose-sem" />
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

                                <div className="font-mono text-xs text-primary">
                                  {Math.round(submitResponse.previous_p_mastery * 100)}% &rarr;{" "}
                                  <strong>{Math.round(submitResponse.updated_p_mastery * 100)}%</strong>
                                </div>
                              </div>

                              {question.question_type !== "mcq" && submitResponse.feedback_note && (
                                <p className="relative mt-2 text-xs leading-relaxed text-primary">
                                  {submitResponse.feedback_note}
                                </p>
                              )}

                              {!submitResponse.is_correct && (
                                <p className="relative mt-2 text-xs text-secondary">
                                  Expected answer:{" "}
                                  <strong className="text-mastered-text">
                                    {submitResponse.correct_answer}
                                  </strong>
                                </p>
                              )}

                              {/* Keyword-First Grading Highlights */}
                              {((submitResponse.matched_keywords ?? []).length > 0 ||
                                (submitResponse.missing_keywords ?? []).length > 0) && (
                                <div className="relative mt-3 space-y-2 border-t border-border-subtle pt-2.5 text-xs">
                                  {(submitResponse.matched_keywords ?? []).length > 0 && (
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      <span className="font-medium text-mastered-text">Nailed:</span>
                                      {(submitResponse.matched_keywords ?? []).map((kw) => (
                                        <span
                                          key={kw}
                                          className="rounded-md border border-mastered-border bg-surface px-2 py-0.5 text-[11px] font-medium text-mastered-text"
                                        >
                                          ✓ {kw}
                                        </span>
                                      ))}
                                    </div>
                                  )}
                                  {(submitResponse.missing_keywords ?? []).length > 0 && (
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      <span className="font-medium text-amber-text">Missed:</span>
                                      {(submitResponse.missing_keywords ?? []).map((kw) => (
                                        <span
                                          key={kw}
                                          className="rounded-md border border-amber-border bg-surface px-2 py-0.5 text-[11px] font-medium text-amber-text"
                                        >
                                          • {kw}
                                        </span>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              )}

                              {submitResponse.mastered && (
                                <p className="relative mt-2 text-xs font-medium text-mastered-text">
                                  Topic mastered (&ge; {thresholdPct}% pass goal reached).
                                  {isLocked && " Staying focused on this topic as requested."}
                                </p>
                              )}
                            </motion.div>

                            {/* Polite Root-Gap Choice (NEVER force-switches) */}
                            {showPoliteRootGapChoice && submitResponse.root_gap && (
                              <motion.div
                                initial={{ opacity: 0, y: 8 }}
                                animate={{ opacity: 1, y: 0 }}
                                transition={{ delay: 0.08, duration: 0.24, ease: EASE_OUT }}
                                className="space-y-3 rounded-xl border border-amber-border bg-amber-soft p-4"
                              >
                                <div className="flex items-start gap-2.5">
                                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-sem" />
                                  <p className="text-xs leading-relaxed text-primary">
                                    It looks like{" "}
                                    <strong>{submitResponse.root_gap.name}</strong> might be the
                                    foundation behind this mistake. Would you like to review it
                                    first, or stay on this topic?
                                  </p>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                  <motion.button
                                    type="button"
                                    whileTap={buttonTap}
                                    onClick={() =>
                                      onPracticeRootGap(
                                        submitResponse.node_id,
                                        submitResponse.root_gap!.node_id
                                      )
                                    }
                                    className="flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-2 text-xs font-semibold text-slate-950 transition hover:bg-amber-400"
                                  >
                                    Review {submitResponse.root_gap.name}
                                    <ArrowRight className="h-3.5 w-3.5" />
                                  </motion.button>
                                  <motion.button
                                    type="button"
                                    whileTap={buttonTap}
                                    onClick={() => {
                                      setDismissedRootGapPrompt(true);
                                      onStayOnTopic?.();
                                    }}
                                    className="rounded-xl border border-border-subtle bg-surface px-3.5 py-2 text-xs font-medium text-primary transition hover:bg-hover"
                                  >
                                    Stay on This Topic
                                  </motion.button>
                                </div>
                              </motion.div>
                            )}

                            {/* Micro Explanation */}
                            <motion.div
                              initial={{ opacity: 0, scaleY: 0.94 }}
                              animate={{ opacity: 1, scaleY: 1 }}
                              transition={SPRING_ACCORDION}
                              className="origin-top rounded-xl border border-border-subtle bg-surface p-4"
                              style={{ boxShadow: "var(--shadow-card)" }}
                            >
                              <div className="mb-1.5 flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted">
                                <span>Quick Explanation</span>
                                {submitResponse.source_page_range && (
                                  <span className="font-mono text-[10px] font-normal text-muted">
                                    {submitResponse.source_page_range}
                                  </span>
                                )}
                              </div>
                              <div className="text-sm leading-relaxed text-secondary">
                                <SimpleMarkdown content={submitResponse.micro_explanation} />
                              </div>
                            </motion.div>

                            {/* Backward Root-Gap Trace */}
                            {!submitResponse.is_correct &&
                              submitResponse.root_gap_trace.length > 0 && (
                                <div className="space-y-3 rounded-xl border border-rose-border bg-rose-soft p-4">
                                  <div className="flex items-center justify-between gap-2">
                                    <div className="flex items-center gap-2 text-rose-text">
                                      <GitBranch className="h-4 w-4" />
                                      <span className="text-xs font-semibold uppercase tracking-wider">
                                        Suggested Review Path
                                      </span>
                                    </div>
                                    <span className="rounded border border-rose-border bg-surface px-2 py-0.5 text-[10px] font-medium text-rose-text">
                                      Highlighted on Graph
                                    </span>
                                  </div>

                                  <motion.ol
                                    variants={staggerContainer}
                                    initial="hidden"
                                    animate="visible"
                                    className="space-y-2"
                                  >
                                    {submitResponse.root_gap_trace.map((step, index) => {
                                      const isRoot =
                                        submitResponse.root_gap?.node_id === step.node_id;
                                      return (
                                        <motion.li key={step.node_id} variants={cascadeItem}>
                                          <button
                                            type="button"
                                            onClick={() => onFocusNode(step.node_id)}
                                            className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                                              isRoot
                                                ? "border-rose-sem bg-surface text-primary"
                                                : "border-border-subtle bg-surface/80 text-secondary hover:border-border-strong"
                                            }`}
                                          >
                                            <div className="min-w-0">
                                              <div className="flex items-center gap-1.5">
                                                <span className="font-mono text-[10px] text-muted">
                                                  #{index}
                                                </span>
                                                <span className="truncate font-semibold">
                                                  {step.name}
                                                </span>
                                                {isRoot && (
                                                  <span className="rounded bg-rose-bar px-1.5 py-0.5 text-[10px] font-semibold text-white">
                                                    Review First
                                                  </span>
                                                )}
                                              </div>
                                            </div>
                                            <span className="shrink-0 font-mono text-[11px] text-primary">
                                              {Math.round(step.p_mastery * 100)}%
                                            </span>
                                          </button>
                                        </motion.li>
                                      );
                                    })}
                                  </motion.ol>
                                </div>
                              )}

                            <motion.button
                              type="button"
                              whileTap={buttonTap}
                              onClick={onNextAdaptive}
                              className="flex w-full items-center justify-center gap-2 rounded-xl border border-border-strong bg-surface px-4 py-2.5 text-sm font-medium text-primary transition hover:bg-hover"
                            >
                              {isLocked ? "Next Question on This Topic" : "Next Question"}
                              <ArrowRight className="h-4 w-4" />
                            </motion.button>
                          </motion.div>
                        );
                      })()}
                    </AnimatePresence>
                  </motion.div>
                ) : null}

                {/* On-demand "+ Generate 3 More" button at the bottom of the current question format tab */}
                {effectiveNodeId &&
                  onGenerateMore &&
                  !isFormatNotGenerated &&
                  !nextResponse?.all_mastered &&
                  !generatingFormat &&
                  (question || isTopicExhausted) && (
                    <div className="mt-5 flex justify-center border-t border-border-subtle pt-4">
                      <motion.button
                        type="button"
                        whileTap={buttonTap}
                        disabled={generatingMore || loadingNext || submitting}
                        onClick={() => onGenerateMore(effectiveNodeId, questionType)}
                        className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-accent-border bg-accent-soft px-4 py-2.5 text-xs font-semibold text-accent-text transition hover:bg-hover disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto"
                      >
                        {generatingMore ? (
                          <>
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Generating 3 more...
                          </>
                        ) : (
                          <>
                            <Plus className="h-3.5 w-3.5" />
                            Generate 3 More
                          </>
                        )}
                      </motion.button>
                    </div>
                  )}
              </div>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
