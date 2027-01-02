"use client";

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  CheckCircle2,
  ChevronDown,
  FileText,
  FileUp,
  Loader2,
  RotateCcw,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import {
  ALL_DIFFICULTY_LEVELS,
  ALL_QUESTION_TYPES,
  DIFFICULTY_LEVEL_HINTS,
  DIFFICULTY_LEVEL_LABELS,
  QUESTION_TYPE_LABELS,
  getWorkspaceIngestStatus,
  ingestSyllabus,
  type QuestionType,
  type WorkspaceBKTSettingsOverride,
  type WorkspaceDifficultyLevel,
  type WorkspaceIngestResponse,
  type WorkspaceIngestStatusResponse,
} from "@/lib/api";
import {
  buttonTap,
  EASE_OUT,
  SPRING_ACCORDION,
  SPRING_GENTLE,
} from "@/lib/motion";
import { useBackToClose } from "@/lib/useBackToClose";

interface UploadSyllabusModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (created: WorkspaceIngestResponse) => Promise<void>;
  onOpenWorkspace?: (workspaceId: string) => Promise<void>;
}

const POLL_INTERVAL_MS = 1200;
const LOTUS_PETALS = [0, 45, 90, 135, 180, 225, 270, 315];

type AdvancedFieldKey = "mastery_threshold" | "p_init" | "p_transit" | "p_slip" | "p_guess";

// Mirrors centralized backend defaults (backend/app/core/config.py) as whole-number percentages.
const DEFAULT_ADVANCED_PCT: Record<AdvancedFieldKey, number> = {
  mastery_threshold: 85,
  p_init: 25,
  p_transit: 15,
  p_slip: 10,
  p_guess: 20,
};

const ADVANCED_FIELDS: ReadonlyArray<{
  key: AdvancedFieldKey;
  label: string;
  description: string;
  min: number;
  max: number;
}> = [
  {
    key: "mastery_threshold",
    label: "Pass Threshold",
    description: "Score needed before a topic turns green (Mastered).",
    min: 50,
    max: 100,
  },
  {
    key: "p_init",
    label: "Starting Confidence",
    description: "Starting score on a brand-new topic before your first question.",
    min: 1,
    max: 99,
  },
  {
    key: "p_transit",
    label: "Learning Speed",
    description: "How fast your mastery rises after a right answer.",
    min: 1,
    max: 99,
  },
  {
    key: "p_slip",
    label: "Careless Mistake Rate",
    description: "Chance of slipping up even when you know the topic.",
    min: 1,
    max: 99,
  },
  {
    key: "p_guess",
    label: "Lucky Guess Rate",
    description: "Chance of guessing right without knowing the topic.",
    min: 1,
    max: 99,
  },
];

type AdvancedPctForm = Record<AdvancedFieldKey, string>;

function createDefaultAdvancedForm(): AdvancedPctForm {
  return {
    mastery_threshold: String(DEFAULT_ADVANCED_PCT.mastery_threshold),
    p_init: String(DEFAULT_ADVANCED_PCT.p_init),
    p_transit: String(DEFAULT_ADVANCED_PCT.p_transit),
    p_slip: String(DEFAULT_ADVANCED_PCT.p_slip),
    p_guess: String(DEFAULT_ADVANCED_PCT.p_guess),
  };
}

function clampInt(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) {
    return min;
  }
  return Math.min(max, Math.max(min, Math.round(value)));
}

function normalizePercentInput(raw: string, max: number): string | null {
  const trimmed = raw.trim();
  if (trimmed === "") {
    return "";
  }
  // Reject negative signs immediately so negative values like -0.01 can never be entered.
  if (trimmed.includes("-")) {
    return null;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return null;
  }
  if (num > max) {
    return String(max);
  }
  return String(Math.trunc(num));
}

function getSliderValue(raw: string, min: number, max: number): number {
  const num = Number(raw);
  if (raw.trim() === "" || !Number.isFinite(num)) {
    return min;
  }
  return clampInt(num, min, max);
}

function percentToDecimal(pct: number, min: number, max: number): number {
  const clamped = clampInt(pct, min, max);
  return Number((clamped / 100).toFixed(2));
}

function formatFriendlyStage(rawStage: string | null | undefined): string {
  if (!rawStage) {
    return "Reading your PDF...";
  }
  const lower = rawStage.toLowerCase();
  if (lower.includes("retrying concept graph")) {
    return "Mapping your topics (retrying)...";
  }
  if (lower.includes("extracting concept graph")) {
    return "Mapping your topics...";
  }
  const packMatch = rawStage.match(/(\d+\s*\/\s*\d+)/);
  if (lower.includes("study pack") || lower.includes("building")) {
    return packMatch
      ? `Creating notes & questions (${packMatch[1]})...`
      : "Creating notes & questions...";
  }
  if (lower.includes("completed")) {
    return "All set!";
  }
  if (lower.includes("failed")) {
    return "Something went wrong";
  }
  if (lower.includes("reused")) {
    return "Ready from saved copy";
  }
  return "Reading your PDF...";
}

function IngestionLotusVisual({
  progressPct,
  fileName,
  fileSizeKb,
  isCompleted,
  isFailed,
}: {
  progressPct: number;
  fileName: string;
  fileSizeKb: string | null;
  isCompleted: boolean;
  isFailed: boolean;
}) {
  const prefersReducedMotion = useReducedMotion();
  const ratio = Math.max(0.08, Math.min(1, progressPct / 100));
  const scanningActive = !isCompleted && !isFailed && !prefersReducedMotion;

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {/* Dropped PDF Card with Vertical Indigo-to-Cyan Laser Scanning Beam */}
      <div className="relative overflow-hidden rounded-xl border border-accent-border bg-subtle p-4">
        <div className="relative z-10 flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-accent-border bg-accent-soft text-accent-text">
            <FileText className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="truncate text-xs font-semibold text-primary">
              {fileName}
            </div>
            <div className="text-[11px] text-muted">
              {fileSizeKb ? `${fileSizeKb} KB · PDF` : "Uploaded syllabus PDF"}
            </div>
            {/* Abstract page line silhouettes */}
            <div className="space-y-1.5 pt-2" aria-hidden="true">
              <div className="h-1.5 w-11/12 rounded-full bg-border-strong/70" />
              <div className="h-1.5 w-4/5 rounded-full bg-border-strong/55" />
              <div className="h-1.5 w-9/12 rounded-full bg-border-strong/45" />
            </div>
          </div>
        </div>

        {/* Vertical glowing Indigo-to-Cyan laser scanning beam sweeping horizontally */}
        {scanningActive && (
          <div className="scan-beam-track" aria-hidden="true">
            <div
              className="h-full w-16"
              style={{
                background:
                  "linear-gradient(90deg, transparent 0%, rgba(99, 102, 241, 0.12) 45%, rgba(6, 182, 212, 0.28) 92%, rgba(6, 182, 212, 0.9) 100%)",
              }}
            />
            <div
              className="absolute bottom-0 left-16 top-0 w-[2px]"
              style={{
                background: "linear-gradient(180deg, #4F46E5 0%, #06B6D4 50%, #4F46E5 100%)",
                boxShadow: "0 0 12px 2px rgba(6, 182, 212, 0.65)",
              }}
            />
          </div>
        )}
      </div>

      {/* Geometric Frosted-Glass Unfolding Lotus synced to ingest_progress */}
      <div className="relative flex min-h-[120px] items-center justify-center overflow-hidden rounded-xl border border-border-subtle bg-subtle p-3">
        <div
          className="pointer-events-none absolute inset-0"
          style={{
            background:
              "radial-gradient(circle at center, var(--orbital-glow) 0%, transparent 72%)",
          }}
        />
        <div className="relative flex h-24 w-24 items-center justify-center">
          {LOTUS_PETALS.map((angle, index) => {
            const threshold = index / LOTUS_PETALS.length;
            const petalOpen = Math.max(0, Math.min(1, (ratio - threshold * 0.45) / 0.55));
            const petalColor = isFailed
              ? "rgba(244, 63, 94, 0.22)"
              : isCompleted
                ? "rgba(16, 185, 129, 0.22)"
                : "var(--lotus-petal-bg)";
            const petalBorder = isFailed
              ? "rgba(244, 63, 94, 0.52)"
              : isCompleted
                ? "rgba(16, 185, 129, 0.52)"
                : "var(--lotus-petal-border)";

            return (
              <motion.div
                key={angle}
                aria-hidden="true"
                initial={false}
                animate={{
                  rotate: angle + (1 - petalOpen) * -14,
                  scale: 0.45 + petalOpen * 0.55,
                  opacity: 0.25 + petalOpen * 0.75,
                }}
                transition={SPRING_GENTLE}
                style={{
                  transformOrigin: "50% 92%",
                  backgroundColor: petalColor,
                  borderColor: petalBorder,
                }}
                className="absolute bottom-1/2 left-1/2 -ml-3 h-10 w-6 rounded-t-full rounded-b-[4px] border backdrop-blur-sm"
              />
            );
          })}

          {/* Lotus Center Core */}
          <motion.div
            animate={{
              scale: isCompleted ? 1.12 : 0.85 + ratio * 0.2,
            }}
            transition={SPRING_GENTLE}
            className={`relative z-10 flex h-8 w-8 items-center justify-center rounded-full border shadow-sm backdrop-blur-md ${
              isCompleted
                ? "border-mastered-border bg-mastered-soft text-mastered"
                : isFailed
                  ? "border-rose-border bg-rose-soft text-rose-sem"
                  : "border-accent-border bg-surface text-accent-text"
            }`}
          >
            {isCompleted ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : isFailed ? (
              <X className="h-4 w-4" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
          </motion.div>
        </div>
      </div>
    </div>
  );
}

export function UploadSyllabusModal({
  isOpen,
  onClose,
  onSuccess,
  onOpenWorkspace,
}: UploadSyllabusModalProps) {
  const [file, setFile] = useState<File | null>(null);
  const [referenceFile, setReferenceFile] = useState<File | null>(null);
  const [questionFocusHint, setQuestionFocusHint] = useState("");
  const [title, setTitle] = useState("");
  const [difficultyLevel, setDifficultyLevel] = useState<WorkspaceDifficultyLevel>("auto");
  const [selectedFormats, setSelectedFormats] = useState<QuestionType[]>([
    "mcq",
    "short_answer",
    "long_answer",
    "applied",
  ]);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [advancedForm, setAdvancedForm] = useState<AdvancedPctForm>(createDefaultAdvancedForm);
  const [touchedAdvanced, setTouchedAdvanced] = useState<Set<AdvancedFieldKey>>(() => new Set());

  const [submitting, setSubmitting] = useState(false);
  const [openingWorkspace, setOpeningWorkspace] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeIngest, setActiveIngest] = useState<WorkspaceIngestResponse | null>(null);
  const [liveStatus, setLiveStatus] = useState<WorkspaceIngestStatusResponse | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const notifiedGraphReadyRef = useRef(false);
  const notifiedCompleteRef = useRef(false);
  const completedRef = useRef(false);
  const onSuccessRef = useRef(onSuccess);
  const onOpenWorkspaceRef = useRef(onOpenWorkspace);

  useEffect(() => {
    onSuccessRef.current = onSuccess;
  }, [onSuccess]);

  useEffect(() => {
    onOpenWorkspaceRef.current = onOpenWorkspace;
  }, [onOpenWorkspace]);

  useEffect(() => {
    if (!isOpen) {
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      return;
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || !activeIngest || activeIngest.reused_existing || completedRef.current) {
      return;
    }

    const currentIngest = activeIngest;
    const wsId = currentIngest.workspace_id;
    let cancelled = false;
    let inFlight = false;

    const clearPollTimer = () => {
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };

    async function poll() {
      if (cancelled || inFlight || completedRef.current) {
        return;
      }
      inFlight = true;
      try {
        const status = await getWorkspaceIngestStatus(wsId);
        if (cancelled || completedRef.current) return;

        const isDone =
          status.ingest_status === "completed" ||
          status.ingest_status === "failed" ||
          status.ingest_progress >= 100;

        if (isDone) {
          completedRef.current = true;
          clearPollTimer();
        }

        const normalizedStatus: WorkspaceIngestStatusResponse =
          isDone && status.ingest_status !== "failed"
            ? { ...status, ingest_status: "completed", ingest_progress: 100 }
            : status;

        setLiveStatus(normalizedStatus);

        if (isDone) {
          if (status.ingest_status === "failed") {
            setError(status.ingest_error || "Background syllabus ingestion failed.");
            return;
          }
          if (!notifiedCompleteRef.current) {
            notifiedCompleteRef.current = true;
            notifiedGraphReadyRef.current = true;
            await onSuccessRef.current({
              ...currentIngest,
              title: normalizedStatus.title,
              ingest_status: "completed",
              ingest_progress: 100,
              ingest_stage: normalizedStatus.ingest_stage,
              node_count: normalizedStatus.node_count,
              edge_count: normalizedStatus.edge_count,
            });
          }
          return;
        }

        // Once Stage 1 produces concept nodes, surface the DAG immediately in the background
        if (status.node_count > 0 && !notifiedGraphReadyRef.current) {
          notifiedGraphReadyRef.current = true;
          void onSuccessRef.current({
            ...currentIngest,
            title: status.title,
            ingest_status: status.ingest_status,
            ingest_progress: status.ingest_progress,
            ingest_stage: status.ingest_stage,
            node_count: status.node_count,
            edge_count: status.edge_count,
          });
        }
      } catch (err) {
        if (!cancelled && !completedRef.current) {
          setError(err instanceof Error ? err.message : "Failed to poll ingestion status.");
        }
      } finally {
        inFlight = false;
      }
    }

    void poll();
    if (!completedRef.current) {
      pollTimerRef.current = window.setInterval(() => {
        void poll();
      }, POLL_INTERVAL_MS);
    }

    return () => {
      cancelled = true;
      clearPollTimer();
    };
  }, [activeIngest, isOpen]);

  function resetAndClose() {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setFile(null);
    setReferenceFile(null);
    setQuestionFocusHint("");
    setTitle("");
    setDifficultyLevel("auto");
    setAdvancedForm(createDefaultAdvancedForm());
    setTouchedAdvanced(new Set());
    setShowAdvanced(false);
    setError(null);
    setActiveIngest(null);
    setLiveStatus(null);
    setOpeningWorkspace(false);
    notifiedGraphReadyRef.current = false;
    notifiedCompleteRef.current = false;
    completedRef.current = false;
    onClose();
  }

  useBackToClose(isOpen, resetAndClose, "uploadSyllabusModal");

  async function handleOpenTopicMap() {
    if (openingWorkspace) {
      return;
    }
    const wsId = activeIngest?.workspace_id ?? liveStatus?.workspace_id;
    if (!wsId) {
      resetAndClose();
      return;
    }
    setOpeningWorkspace(true);
    setError(null);
    try {
      if (onOpenWorkspaceRef.current) {
        await onOpenWorkspaceRef.current(wsId);
      } else if (activeIngest) {
        await onSuccessRef.current({
          ...activeIngest,
          title: liveStatus?.title ?? activeIngest.title,
          ingest_status: "completed",
          ingest_progress: 100,
          ingest_stage: liveStatus?.ingest_stage ?? "Completed",
          enabled_question_types:
            liveStatus?.enabled_question_types ?? activeIngest.enabled_question_types,
          node_count: liveStatus?.node_count ?? activeIngest.node_count,
          edge_count: liveStatus?.edge_count ?? activeIngest.edge_count,
        });
      }
      resetAndClose();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to open your topic map. Please try again."
      );
    } finally {
      setOpeningWorkspace(false);
    }
  }

  function toggleFormat(fmt: QuestionType) {
    setSelectedFormats((prev) => {
      if (prev.includes(fmt)) {
        if (prev.length === 1) {
          return prev; // require at least one format selected
        }
        return prev.filter((item) => item !== fmt);
      }
      return [...prev, fmt];
    });
  }

  function handleAdvancedNumberChange(key: AdvancedFieldKey, raw: string, max: number) {
    setError(null);
    const next = normalizePercentInput(raw, max);
    if (next === null) {
      return;
    }
    setAdvancedForm((prev) => ({ ...prev, [key]: next }));
    setTouchedAdvanced((prev) => {
      const updated = new Set(prev);
      updated.add(key);
      return updated;
    });
  }

  function handleAdvancedBlur(key: AdvancedFieldKey, min: number, max: number) {
    setAdvancedForm((prev) => {
      const raw = prev[key].trim();
      const clamped =
        raw === "" ? DEFAULT_ADVANCED_PCT[key] : clampInt(Number(raw), min, max);
      return { ...prev, [key]: String(clamped) };
    });
  }

  function handleAdvancedSliderChange(key: AdvancedFieldKey, raw: string, min: number, max: number) {
    setError(null);
    const clamped = clampInt(Number(raw), min, max);
    setAdvancedForm((prev) => ({ ...prev, [key]: String(clamped) }));
    setTouchedAdvanced((prev) => {
      const updated = new Set(prev);
      updated.add(key);
      return updated;
    });
  }

  function handleResetAdvancedDefaults() {
    setError(null);
    setAdvancedForm(createDefaultAdvancedForm());
    setTouchedAdvanced(new Set());
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) {
      setError("Please select a syllabus PDF file to upload.");
      return;
    }
    if (selectedFormats.length === 0) {
      setError("Select at least one question format.");
      return;
    }

    setSubmitting(true);
    setError(null);
    notifiedGraphReadyRef.current = false;
    notifiedCompleteRef.current = false;
    completedRef.current = false;
    try {
      const override: WorkspaceBKTSettingsOverride = {};
      const clampedForm: AdvancedPctForm = { ...advancedForm };

      for (const field of ADVANCED_FIELDS) {
        const raw = advancedForm[field.key].trim();
        const parsed = raw === "" ? DEFAULT_ADVANCED_PCT[field.key] : Number(raw);
        if (!Number.isFinite(parsed)) {
          throw new Error(
            `${field.label} must be a whole number between ${field.min}% and ${field.max}%.`
          );
        }
        const clamped = clampInt(parsed, field.min, field.max);
        clampedForm[field.key] = String(clamped);

        // Omit untouched or default-valued fields so the backend applies its smart defaults.
        if (touchedAdvanced.has(field.key) && clamped !== DEFAULT_ADVANCED_PCT[field.key]) {
          const decimal = percentToDecimal(clamped, field.min, field.max);
          if (!Number.isFinite(decimal) || decimal <= 0 || decimal > 1) {
            throw new Error(`${field.label} is out of range.`);
          }
          if ((field.key === "p_slip" || field.key === "p_guess") && decimal >= 1) {
            throw new Error(`${field.label} must be between 1% and 99%.`);
          }
          override[field.key] = decimal;
        }
      }

      setAdvancedForm(clampedForm);

      const created = await ingestSyllabus({
        file,
        referenceFile: referenceFile ?? undefined,
        questionFocusHint: questionFocusHint.trim() || undefined,
        difficultyLevel,
        title: title.trim() || undefined,
        settingsOverride: Object.keys(override).length > 0 ? override : undefined,
        questionTypes: selectedFormats,
      });

      if (created.reused_existing || created.ingest_status === "completed") {
        await onSuccessRef.current(created);
        if (onOpenWorkspaceRef.current) {
          await onOpenWorkspaceRef.current(created.workspace_id);
        }
        resetAndClose();
        return;
      }

      setActiveIngest(created);
      setLiveStatus({
        workspace_id: created.workspace_id,
        title: created.title,
        ingest_status: created.ingest_status,
        ingest_progress: created.ingest_progress,
        ingest_stage: created.ingest_stage ?? "Extracting concept graph",
        ingest_error: null,
        difficulty_level: created.difficulty_level ?? difficultyLevel,
        enabled_question_types: created.enabled_question_types,
        node_count: created.node_count,
        edge_count: created.edge_count,
        ready_node_count: 0,
        building_node_count: 0,
        queued_node_count: 0,
        failed_node_count: 0,
        total_question_count: 0,
        nodes: [],
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to ingest syllabus PDF.");
    } finally {
      setSubmitting(false);
    }
  }

  const isPolling = activeIngest !== null && liveStatus !== null;
  const isFailed = liveStatus?.ingest_status === "failed";
  const isCompleted =
    liveStatus?.ingest_status === "completed" ||
    (!isFailed && (liveStatus?.ingest_progress ?? 0) >= 100);
  const progressPct = isCompleted ? 100 : (liveStatus?.ingest_progress ?? 10);

  if (!isOpen) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-syllabus-title"
    >
      <div
        className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-border-subtle bg-surface"
        style={{ boxShadow: "var(--shadow-elevated)" }}
      >
            {/* Fixed Header */}
            <div className="flex shrink-0 items-center justify-between border-b border-border-subtle bg-surface px-5 py-4">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-soft text-accent-text">
                  <FileUp className="h-4 w-4" />
                </div>
                <div>
                  <h2 id="upload-syllabus-title" className="text-base font-semibold text-primary">
                    Upload Syllabus PDF
                  </h2>
                  <p className="text-xs text-muted">
                    Turn your PDF into a topic map, simple notes, and practice questions.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={resetAndClose}
                disabled={submitting || openingWorkspace}
                className="rounded-lg p-1.5 text-muted transition hover:bg-hover hover:text-primary disabled:opacity-50"
                aria-label="Close upload modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {isPolling && liveStatus ? (
              isCompleted ? (
                <div className="flex min-h-0 flex-1 flex-col">
                  <div className="flex-1 space-y-5 overflow-y-auto p-6">
                    <div className="flex flex-col items-center gap-3 text-center">
                      <div className="flex h-12 w-12 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400">
                        <CheckCircle2 className="h-6 w-6" />
                      </div>
                      <div className="space-y-1">
                        <h3 className="text-base font-semibold text-primary">
                          Your topic map is ready!
                        </h3>
                        <p className="truncate text-xs text-muted">
                          {liveStatus.title}
                        </p>
                      </div>
                    </div>

                    <div className="h-2 w-full overflow-hidden rounded-full bg-subtle">
                      <div className="h-full w-full rounded-full bg-mastered-bar" />
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-center text-xs">
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-primary">
                          {liveStatus.node_count}
                        </div>
                        <div className="text-muted">Topics</div>
                      </div>
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-mastered-text">
                          {liveStatus.ready_node_count}/{liveStatus.node_count || 0}
                        </div>
                        <div className="text-muted">Notes Ready</div>
                      </div>
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-accent-text">
                          {liveStatus.total_question_count}
                        </div>
                        <div className="text-muted">Questions</div>
                      </div>
                    </div>

                    {error && (
                      <p
                        role="alert"
                        className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
                      >
                        {error}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 justify-end border-t border-border-subtle bg-surface px-5 py-3.5">
                    <button
                      type="button"
                      disabled={openingWorkspace}
                      onClick={() => void handleOpenTopicMap()}
                      className="inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {openingWorkspace ? (
                        <>
                          <Loader2 className="h-4 w-4 animate-spin" />
                          Loading your topic map...
                        </>
                      ) : (
                        "Open Topic Map"
                      )}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="flex min-h-0 flex-1 flex-col">
                  <div className="flex-1 space-y-4 overflow-y-auto p-5">
                    <IngestionLotusVisual
                      progressPct={progressPct}
                      fileName={file?.name ?? liveStatus.title}
                      fileSizeKb={file ? (file.size / 1024).toFixed(1) : null}
                      isCompleted={false}
                      isFailed={isFailed}
                    />

                    <div className="flex items-center justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-2">
                        {isFailed ? (
                          <X className="h-5 w-5 shrink-0 text-rose-sem" />
                        ) : (
                          <Loader2 className="h-5 w-5 shrink-0 animate-spin text-accent-text" />
                        )}
                        <div className="min-w-0">
                          <div className="truncate text-sm font-semibold text-primary">
                            {liveStatus.title}
                          </div>
                          <div className="truncate text-xs text-muted">
                            {formatFriendlyStage(liveStatus.ingest_stage)}
                          </div>
                        </div>
                      </div>
                      <span className="shrink-0 font-mono text-sm font-semibold text-accent-text">
                        {progressPct}%
                      </span>
                    </div>

                    <div className="h-2.5 w-full overflow-hidden rounded-full bg-subtle">
                      <motion.div
                        initial={false}
                        animate={{ scaleX: Math.max(0.05, Math.min(1, progressPct / 100)) }}
                        transition={{ duration: 0.35, ease: EASE_OUT }}
                        className={`h-full w-full origin-left rounded-full ${
                          isFailed
                            ? "bg-rose-bar"
                            : "bg-gradient-to-r from-indigo-600 via-indigo-500 to-cyan-500"
                        }`}
                      />
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-center text-xs">
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-primary">
                          {liveStatus.node_count}
                        </div>
                        <div className="text-muted">Topics</div>
                      </div>
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-mastered-text">
                          {liveStatus.ready_node_count}/{liveStatus.node_count || 0}
                        </div>
                        <div className="text-muted">Notes Ready</div>
                      </div>
                      <div className="rounded-xl border border-border-subtle bg-subtle p-2.5">
                        <div className="font-mono text-base font-semibold text-accent-text">
                          {liveStatus.total_question_count}
                        </div>
                        <div className="text-muted">Questions</div>
                      </div>
                    </div>

                    {error && (
                      <p
                        role="alert"
                        className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
                      >
                        {error}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 justify-end gap-2.5 border-t border-border-subtle bg-surface px-5 py-3.5">
                    <motion.button
                      type="button"
                      whileTap={buttonTap}
                      onClick={resetAndClose}
                      className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover"
                    >
                      {liveStatus.node_count > 0
                        ? "Explore Topics While Building"
                        : "Close & Continue in Background"}
                    </motion.button>
                  </div>
                </div>
              )
            ) : (
              <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
                {/* Scrollable Body */}
                <div className="flex-1 space-y-4 overflow-y-auto p-5">
                <div className="space-y-1.5">
                  <label
                    htmlFor="upload-workspace-title"
                    className="block text-xs font-medium uppercase tracking-wider text-muted"
                  >
                    Workspace Title (Optional)
                  </label>
                  <input
                    id="upload-workspace-title"
                    type="text"
                    value={title}
                    disabled={submitting}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Derived automatically from syllabus if left blank"
                    className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2 text-sm text-primary placeholder:text-muted/70 focus:border-accent focus:outline-none"
                  />
                </div>

                {/* Question Formats Multi-Select */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-muted">
                      <Sparkles className="h-3.5 w-3.5 text-accent-text" />
                      Question Formats to Pre-Generate
                    </span>
                    <span className="text-[11px] text-muted">Pick 1 or more</span>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    {ALL_QUESTION_TYPES.map((fmt) => {
                      const checked = selectedFormats.includes(fmt);
                      return (
                        <motion.button
                          key={fmt}
                          type="button"
                          whileTap={buttonTap}
                          disabled={submitting}
                          onClick={() => toggleFormat(fmt)}
                          aria-pressed={checked}
                          className={`flex items-center justify-between rounded-xl border px-3 py-2 text-left text-xs font-medium transition ${
                            checked
                              ? "border-accent-border bg-accent-soft text-accent-text"
                              : "border-border-subtle bg-subtle text-secondary hover:border-border-strong hover:text-primary"
                          }`}
                        >
                          <span>{QUESTION_TYPE_LABELS[fmt]}</span>
                          <span
                            className={`flex h-4 w-4 items-center justify-center rounded border text-[10px] ${
                              checked
                                ? "border-accent bg-accent text-accent-fg"
                                : "border-border-strong bg-surface text-transparent"
                            }`}
                          >
                            ✓
                          </span>
                        </motion.button>
                      );
                    })}
                  </div>
                  <p className="text-[11px] text-muted">
                    Unchecked formats can still be created anytime from your uploaded PDF.
                  </p>
                </div>

                {/* Difficulty Level Pill Selector */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium uppercase tracking-wider text-muted">
                      Level
                    </span>
                    <span className="text-[11px] text-muted">
                      Matches your source PDF depth
                    </span>
                  </div>
                  <div
                    className="grid grid-cols-4 gap-1.5 rounded-xl border border-border-subtle bg-subtle p-1"
                    role="group"
                    aria-label="Difficulty level"
                  >
                    {ALL_DIFFICULTY_LEVELS.map((level) => {
                      const active = difficultyLevel === level;
                      return (
                        <motion.button
                          key={level}
                          type="button"
                          whileTap={buttonTap}
                          disabled={submitting}
                          onClick={() => setDifficultyLevel(level)}
                          aria-pressed={active}
                          className={`rounded-lg px-2 py-1.5 text-center text-xs font-medium transition ${
                            active
                              ? "border border-accent-border bg-accent-soft text-accent-text shadow-xs"
                              : "border border-transparent text-secondary hover:bg-hover hover:text-primary"
                          }`}
                        >
                          {DIFFICULTY_LEVEL_LABELS[level]}
                        </motion.button>
                      );
                    })}
                  </div>
                  <p className="text-[11px] text-muted">
                    {DIFFICULTY_LEVEL_HINTS[difficultyLevel]}
                  </p>
                </div>

                <div className="space-y-1.5">
                  <label
                    htmlFor="upload-syllabus-pdf"
                    className="block text-xs font-medium uppercase tracking-wider text-muted"
                  >
                    Syllabus PDF File
                  </label>
                  <label
                    htmlFor="upload-syllabus-pdf"
                    className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border-strong bg-subtle px-4 py-6 text-center transition hover:border-accent hover:bg-accent-soft/50"
                  >
                    <Upload className="h-6 w-6 text-accent-text" />
                    <div className="text-sm font-medium text-primary">
                      {file ? file.name : "Choose a PDF syllabus file"}
                    </div>
                    <div className="text-xs text-muted">
                      {file ? `${(file.size / 1024).toFixed(1)} KB` : "Supports .pdf documents"}
                    </div>
                    <input
                      id="upload-syllabus-pdf"
                      type="file"
                      accept="application/pdf,.pdf"
                      disabled={submitting}
                      onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                      className="sr-only"
                    />
                  </label>
                </div>

                {/* Optional Reference / PYQ Question Paper */}
                <div className="space-y-2 rounded-xl border border-border-subtle bg-subtle p-3.5">
                  <div className="space-y-0.5">
                    <label
                      htmlFor="upload-reference-pdf"
                      className="block text-xs font-medium uppercase tracking-wider text-muted"
                    >
                      Reference Question Paper (Optional)
                    </label>
                    <p className="text-[11px] text-muted">
                      Upload a previous year paper or sample questions so we match your exam style and focus.
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <label
                      htmlFor="upload-reference-pdf"
                      className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 rounded-xl border border-dashed border-border-strong bg-surface px-3 py-2 text-xs transition hover:border-accent hover:bg-accent-soft/40"
                    >
                      <FileText className="h-4 w-4 shrink-0 text-accent-text" />
                      <span className="min-w-0 flex-1 truncate font-medium text-primary">
                        {referenceFile ? referenceFile.name : "Choose a reference PDF (optional)"}
                      </span>
                      {referenceFile && (
                        <span className="shrink-0 text-[11px] text-muted">
                          {(referenceFile.size / 1024).toFixed(1)} KB
                        </span>
                      )}
                      <input
                        id="upload-reference-pdf"
                        type="file"
                        accept="application/pdf,.pdf"
                        disabled={submitting}
                        onChange={(e) => setReferenceFile(e.target.files?.[0] ?? null)}
                        className="sr-only"
                      />
                    </label>
                    {referenceFile && (
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={() => setReferenceFile(null)}
                        aria-label="Remove reference question paper"
                        className="shrink-0 rounded-lg border border-border-subtle bg-surface p-2 text-muted transition hover:border-rose-border hover:bg-rose-soft hover:text-rose-text disabled:opacity-50"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>

                  <div className="space-y-1 pt-0.5">
                    <label
                      htmlFor="upload-focus-hint"
                      className="sr-only"
                    >
                      Question focus hint
                    </label>
                    <input
                      id="upload-focus-hint"
                      type="text"
                      value={questionFocusHint}
                      disabled={submitting}
                      maxLength={400}
                      onChange={(e) => setQuestionFocusHint(e.target.value)}
                      placeholder='Focus hint (optional, e.g. "10-mark numericals & code")'
                      className="w-full rounded-lg border border-border-strong bg-surface px-3 py-1.5 text-xs text-primary placeholder:text-muted/70 focus:border-accent focus:outline-none"
                    />
                  </div>
                </div>

                  {/* Collapsed-by-default Accordion: Advanced Quiz Settings */}
                  <div className="overflow-hidden rounded-xl border border-border-subtle bg-subtle">
                    <button
                      type="button"
                      aria-expanded={showAdvanced}
                      onClick={() => setShowAdvanced((prev) => !prev)}
                      className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-secondary transition hover:bg-hover/60 hover:text-primary"
                    >
                      <span>Advanced Quiz Settings (optional)</span>
                      <ChevronDown
                        className={`h-4 w-4 text-muted transition-transform duration-200 ${
                          showAdvanced ? "rotate-180" : ""
                        }`}
                      />
                    </button>

                    <AnimatePresence initial={false}>
                      {showAdvanced && (
                        <motion.div
                          key="upload-advanced-settings"
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          transition={SPRING_ACCORDION}
                          className="overflow-hidden border-t border-border-subtle"
                        >
                          <div className="space-y-3 p-4">
                            {ADVANCED_FIELDS.map((field) => {
                              const sliderVal = getSliderValue(
                                advancedForm[field.key],
                                field.min,
                                field.max
                              );
                              return (
                                <div
                                  key={field.key}
                                  className="rounded-lg border border-border-subtle bg-surface p-3"
                                >
                                  <div className="flex items-center justify-between gap-3">
                                    <label
                                      htmlFor={`upload-${field.key}`}
                                      className="text-xs font-semibold text-primary"
                                    >
                                      {field.label}
                                    </label>
                                    <div className="flex items-center gap-1">
                                      <input
                                        id={`upload-${field.key}`}
                                        type="number"
                                        inputMode="numeric"
                                        step={1}
                                        min={field.min}
                                        max={field.max}
                                        value={advancedForm[field.key]}
                                        disabled={submitting}
                                        onChange={(e) =>
                                          handleAdvancedNumberChange(
                                            field.key,
                                            e.target.value,
                                            field.max
                                          )
                                        }
                                        onBlur={() =>
                                          handleAdvancedBlur(field.key, field.min, field.max)
                                        }
                                        className="w-16 rounded-md border border-border-strong bg-subtle px-2 py-1 text-right font-mono text-xs font-semibold tabular-nums text-primary focus:border-accent focus:outline-none"
                                      />
                                      <span className="text-[11px] font-medium text-muted">%</span>
                                    </div>
                                  </div>

                                  <input
                                    type="range"
                                    aria-label={`${field.label} percentage`}
                                    min={field.min}
                                    max={field.max}
                                    step={1}
                                    value={sliderVal}
                                    disabled={submitting}
                                    onChange={(e) =>
                                      handleAdvancedSliderChange(
                                        field.key,
                                        e.target.value,
                                        field.min,
                                        field.max
                                      )
                                    }
                                    className="mt-2.5 h-1.5 w-full cursor-pointer appearance-none rounded-full bg-border-strong accent-indigo-600 disabled:cursor-not-allowed disabled:opacity-50 dark:accent-indigo-500"
                                  />
                                  <p className="mt-1.5 text-[11px] text-muted">
                                    {field.description}
                                  </p>
                                </div>
                              );
                            })}

                            <div className="flex items-center justify-between gap-2 pt-1">
                              <span className="text-[11px] text-muted">
                                Default values are applied automatically unless changed.
                              </span>
                              <button
                                type="button"
                                disabled={submitting}
                                onClick={handleResetAdvancedDefaults}
                                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border-subtle bg-surface px-2.5 py-1.5 text-[11px] font-medium text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary disabled:opacity-50"
                              >
                                <RotateCcw className="h-3 w-3" />
                                Reset to Defaults
                              </button>
                            </div>
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </div>

                  {error && (
                    <p
                      role="alert"
                      className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
                    >
                      {error}
                    </p>
                  )}
                </div>

                {/* Fixed Footer */}
                <div className="flex shrink-0 justify-end gap-2.5 border-t border-border-subtle bg-surface px-5 py-3.5">
                  <button
                    type="button"
                    onClick={resetAndClose}
                    disabled={submitting}
                    className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <motion.button
                    type="submit"
                    whileTap={buttonTap}
                    disabled={submitting}
                    className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" />
                        Reading your PDF...
                      </>
                    ) : (
                      "Create Topic Map"
                    )}
                  </motion.button>
                </div>
              </form>
            )}
          </div>
        </div>
      );
}
