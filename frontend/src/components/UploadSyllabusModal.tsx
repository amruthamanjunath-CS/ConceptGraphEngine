"use client";

import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileUp,
  Loader2,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import {
  ALL_QUESTION_TYPES,
  QUESTION_TYPE_LABELS,
  getWorkspaceIngestStatus,
  ingestSyllabus,
  type QuestionType,
  type WorkspaceBKTSettingsOverride,
  type WorkspaceIngestResponse,
  type WorkspaceIngestStatusResponse,
} from "@/lib/api";

interface UploadSyllabusModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (created: WorkspaceIngestResponse) => Promise<void>;
}

const POLL_INTERVAL_MS = 1200;

export function UploadSyllabusModal({
  isOpen,
  onClose,
  onSuccess,
}: UploadSyllabusModalProps) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [selectedFormats, setSelectedFormats] = useState<QuestionType[]>([
    "mcq",
    "short_answer",
    "long_answer",
    "applied",
  ]);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [pInit, setPInit] = useState("");
  const [pTransit, setPTransit] = useState("");
  const [pSlip, setPSlip] = useState("");
  const [pGuess, setPGuess] = useState("");
  const [masteryThreshold, setMasteryThreshold] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeIngest, setActiveIngest] = useState<WorkspaceIngestResponse | null>(null);
  const [liveStatus, setLiveStatus] = useState<WorkspaceIngestStatusResponse | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const notifiedGraphReadyRef = useRef(false);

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
    if (!activeIngest || activeIngest.reused_existing) {
      return;
    }

    const wsId = activeIngest.workspace_id;
    let cancelled = false;

    async function poll() {
      try {
        const status = await getWorkspaceIngestStatus(wsId);
        if (cancelled) return;
        setLiveStatus(status);

        // Once Stage 1 produces concept nodes, surface the DAG immediately in the background
        if (status.node_count > 0 && !notifiedGraphReadyRef.current) {
          notifiedGraphReadyRef.current = true;
          void onSuccess({
            ...activeIngest!,
            title: status.title,
            ingest_status: status.ingest_status,
            ingest_progress: status.ingest_progress,
            ingest_stage: status.ingest_stage,
            node_count: status.node_count,
            edge_count: status.edge_count,
          });
        }

        if (status.ingest_status === "completed" || status.ingest_status === "failed") {
          if (pollTimerRef.current !== null) {
            window.clearInterval(pollTimerRef.current);
            pollTimerRef.current = null;
          }
          if (status.ingest_status === "failed") {
            setError(status.ingest_error || "Background syllabus ingestion failed.");
          } else {
            await onSuccess({
              ...activeIngest!,
              title: status.title,
              ingest_status: status.ingest_status,
              ingest_progress: status.ingest_progress,
              ingest_stage: status.ingest_stage,
              node_count: status.node_count,
              edge_count: status.edge_count,
            });
          }
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to poll ingestion status.");
        }
      }
    }

    void poll();
    pollTimerRef.current = window.setInterval(() => {
      void poll();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, [activeIngest, onSuccess]);

  if (!isOpen) {
    return null;
  }

  function resetAndClose() {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setFile(null);
    setTitle("");
    setPInit("");
    setPTransit("");
    setPSlip("");
    setPGuess("");
    setMasteryThreshold("");
    setShowAdvanced(false);
    setError(null);
    setActiveIngest(null);
    setLiveStatus(null);
    notifiedGraphReadyRef.current = false;
    onClose();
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

  function parseOptionalNumber(raw: string, label: string): number | undefined {
    const trimmed = raw.trim();
    if (!trimmed) {
      return undefined;
    }
    const num = Number(trimmed);
    if (!Number.isFinite(num)) {
      throw new Error(`${label} must be a valid number.`);
    }
    return num;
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
    try {
      const override: WorkspaceBKTSettingsOverride = {};
      const parsedInit = parseOptionalNumber(pInit, "p_init");
      const parsedTransit = parseOptionalNumber(pTransit, "p_transit");
      const parsedSlip = parseOptionalNumber(pSlip, "p_slip");
      const parsedGuess = parseOptionalNumber(pGuess, "p_guess");
      const parsedThreshold = parseOptionalNumber(masteryThreshold, "mastery_threshold");

      if (parsedInit !== undefined) override.p_init = parsedInit;
      if (parsedTransit !== undefined) override.p_transit = parsedTransit;
      if (parsedSlip !== undefined) override.p_slip = parsedSlip;
      if (parsedGuess !== undefined) override.p_guess = parsedGuess;
      if (parsedThreshold !== undefined) override.mastery_threshold = parsedThreshold;

      const created = await ingestSyllabus({
        file,
        title: title.trim() || undefined,
        settingsOverride: Object.keys(override).length > 0 ? override : undefined,
        questionTypes: selectedFormats,
      });

      if (created.reused_existing || created.ingest_status === "completed") {
        await onSuccess(created);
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
  const isCompleted = liveStatus?.ingest_status === "completed";
  const isFailed = liveStatus?.ingest_status === "failed";
  const progressPct = liveStatus?.ingest_progress ?? 10;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-syllabus-title"
    >
      <div className="w-full max-w-lg rounded-2xl border border-zinc-800 bg-zinc-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
              <FileUp className="h-4 w-4" />
            </div>
            <div>
              <h2 id="upload-syllabus-title" className="text-base font-semibold text-zinc-100">
                Upload Syllabus PDF
              </h2>
              <p className="text-xs text-zinc-400">
                Extract a deterministic DAG, simplified notes &amp; PDF-grounded questions.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={resetAndClose}
            disabled={submitting}
            className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
            aria-label="Close upload modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {isPolling ? (
          <div className="space-y-5 p-5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                {isCompleted ? (
                  <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                ) : isFailed ? (
                  <X className="h-5 w-5 text-rose-400" />
                ) : (
                  <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
                )}
                <div>
                  <div className="text-sm font-semibold text-zinc-100">
                    {liveStatus.title}
                  </div>
                  <div className="text-xs text-zinc-400">
                    {liveStatus.ingest_stage || "Processing..."}
                  </div>
                </div>
              </div>
              <span className="font-mono text-sm font-semibold text-sky-300">
                {progressPct}%
              </span>
            </div>

            <div className="h-2.5 w-full overflow-hidden rounded-full bg-zinc-800">
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  isCompleted
                    ? "bg-emerald-400"
                    : isFailed
                      ? "bg-rose-500"
                      : "bg-sky-400"
                }`}
                style={{ width: `${Math.max(5, Math.min(100, progressPct))}%` }}
              />
            </div>

            <div className="grid grid-cols-3 gap-2 text-center text-xs">
              <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="font-mono text-base font-semibold text-zinc-100">
                  {liveStatus.node_count}
                </div>
                <div className="text-zinc-400">Concepts</div>
              </div>
              <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="font-mono text-base font-semibold text-emerald-300">
                  {liveStatus.ready_node_count}/{liveStatus.node_count || 0}
                </div>
                <div className="text-zinc-400">Packs Ready</div>
              </div>
              <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="font-mono text-base font-semibold text-sky-300">
                  {liveStatus.total_question_count}
                </div>
                <div className="text-zinc-400">Questions</div>
              </div>
            </div>

            {error && (
              <p
                role="alert"
                className="rounded-xl border border-rose-800/70 bg-rose-950/50 px-3.5 py-2.5 text-sm text-rose-200"
              >
                {error}
              </p>
            )}

            <div className="flex justify-end gap-2.5">
              <button
                type="button"
                onClick={resetAndClose}
                className="flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400"
              >
                {isCompleted
                  ? "Open Workspace"
                  : liveStatus.node_count > 0
                    ? "Explore Graph While Building"
                    : "Close & Continue in Background"}
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4 p-5">
            <div className="space-y-1.5">
              <label
                htmlFor="upload-workspace-title"
                className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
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
                className="w-full rounded-xl border border-zinc-700 bg-zinc-950 px-3.5 py-2 text-sm text-zinc-100 placeholder-zinc-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            {/* Question Formats Multi-Select */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-zinc-400">
                  <Sparkles className="h-3.5 w-3.5 text-sky-400" />
                  Question Formats to Pre-Generate
                </span>
                <span className="text-[11px] text-zinc-500">Pick 1 or more</span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                {ALL_QUESTION_TYPES.map((fmt) => {
                  const checked = selectedFormats.includes(fmt);
                  return (
                    <button
                      key={fmt}
                      type="button"
                      disabled={submitting}
                      onClick={() => toggleFormat(fmt)}
                      aria-pressed={checked}
                      className={`flex items-center justify-between rounded-xl border px-3 py-2 text-left text-xs font-medium transition ${
                        checked
                          ? "border-sky-500/80 bg-sky-500/15 text-sky-100"
                          : "border-zinc-800 bg-zinc-950/60 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                      }`}
                    >
                      <span>{QUESTION_TYPE_LABELS[fmt]}</span>
                      <span
                        className={`flex h-4 w-4 items-center justify-center rounded border text-[10px] ${
                          checked
                            ? "border-sky-400 bg-sky-500 text-zinc-950"
                            : "border-zinc-600 bg-zinc-900 text-transparent"
                        }`}
                      >
                        ✓
                      </span>
                    </button>
                  );
                })}
              </div>
              <p className="text-[11px] text-zinc-500">
                Unchecked formats can still be generated later with 1 click from saved PDF chunks.
              </p>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="upload-syllabus-pdf"
                className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
              >
                Syllabus PDF File
              </label>
              <label
                htmlFor="upload-syllabus-pdf"
                className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-zinc-700 bg-zinc-950/70 px-4 py-6 text-center transition hover:border-sky-500/70 hover:bg-zinc-950"
              >
                <Upload className="h-6 w-6 text-zinc-400" />
                <div className="text-sm text-zinc-200">
                  {file ? file.name : "Choose a PDF syllabus file"}
                </div>
                <div className="text-xs text-zinc-500">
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

            <div>
              <button
                type="button"
                onClick={() => setShowAdvanced((prev) => !prev)}
                className="flex items-center gap-1.5 text-xs font-medium text-zinc-400 transition hover:text-zinc-200"
              >
                {showAdvanced ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
                Initial BKT Overrides (optional — uses server defaults if blank)
              </button>

              {showAdvanced && (
                <div className="mt-3 grid grid-cols-2 gap-3 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3.5">
                  {[
                    { id: "init", label: "p_init [0..1]", val: pInit, set: setPInit },
                    { id: "transit", label: "p_transit [0..1]", val: pTransit, set: setPTransit },
                    { id: "slip", label: "p_slip [0..1)", val: pSlip, set: setPSlip },
                    { id: "guess", label: "p_guess [0..1)", val: pGuess, set: setPGuess },
                    {
                      id: "threshold",
                      label: "mastery_threshold (0..1]",
                      val: masteryThreshold,
                      set: setMasteryThreshold,
                    },
                  ].map((field) => (
                    <div key={field.id} className="space-y-1">
                      <label
                        htmlFor={`upload-${field.id}`}
                        className="block font-mono text-[11px] text-zinc-400"
                      >
                        {field.label}
                      </label>
                      <input
                        id={`upload-${field.id}`}
                        type="number"
                        step="0.01"
                        value={field.val}
                        onChange={(e) => field.set(e.target.value)}
                        placeholder="Server default"
                        className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 font-mono text-xs text-zinc-100 placeholder-zinc-500 focus:border-sky-500 focus:outline-none"
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>

            {error && (
              <p
                role="alert"
                className="rounded-xl border border-rose-800/70 bg-rose-950/50 px-3.5 py-2.5 text-sm text-rose-200"
              >
                {error}
              </p>
            )}

            <div className="flex justify-end gap-2.5 pt-1">
              <button
                type="button"
                onClick={resetAndClose}
                disabled={submitting}
                className="rounded-xl border border-zinc-700 px-4 py-2 text-sm font-medium text-zinc-300 transition hover:bg-zinc-800"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Uploading PDF...
                  </>
                ) : (
                  "Ingest Syllabus"
                )}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
