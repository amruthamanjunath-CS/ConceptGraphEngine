"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  FileUp,
  Lock,
  Network,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ConceptGraphCanvas } from "@/components/ConceptGraphCanvas";
import { DiagnosticPanel } from "@/components/DiagnosticPanel";
import { NodeDetailDrawer } from "@/components/NodeDetailDrawer";
import { OrbitalCore } from "@/components/OrbitalCore";
import { OrbitalLoader } from "@/components/OrbitalLoader";
import { ThemeToggle } from "@/components/ThemeToggle";
import { buttonTap, EASE_OUT, modalBackdrop, modalPanel } from "@/lib/motion";
import {
  getPublicDemoQuestion,
  getPublicWorkspaceGraph,
  listPublicWorkspaces,
  type DemoQuestionItem,
  type DiagnosticNextResponse,
  type DiagnosticSubmitResponse,
  type NodeMasteryRead,
  type PublicWorkspaceSummary,
  type QuestionType,
  type RootGapStep,
  type WorkspaceGraphResponse,
} from "@/lib/api";
import type { LayoutDirection } from "@/lib/graphLayout";
import {
  computeGuestBktUpdate,
  computeGuestRootGapTrace,
  gradeGuestAnswerDetailed,
} from "@/lib/guestSession";

function buildInitialMasteryMap(
  graph: WorkspaceGraphResponse
): Map<string, NodeMasteryRead> {
  const map = new Map<string, NodeMasteryRead>();
  for (const node of graph.nodes) {
    map.set(node.id, {
      node_id: node.id,
      concept_key: node.concept_key,
      name: node.name,
      p_mastery: graph.settings.p_init,
      attempts: 0,
      correct_attempts: 0,
      mastered: graph.settings.p_init >= graph.settings.mastery_threshold,
      last_practiced_at: null,
    });
  }
  return map;
}

export default function ExplorePage() {
  const [workspaces, setWorkspaces] = useState<PublicWorkspaceSummary[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(null);
  const [graph, setGraph] = useState<WorkspaceGraphResponse | null>(null);
  const [sessionMastery, setSessionMastery] = useState<Map<string, NodeMasteryRead>>(
    () => new Map()
  );

  const [loadingWorkspaces, setLoadingWorkspaces] = useState(true);
  const [loadingGraph, setLoadingGraph] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);

  const [direction, setDirection] = useState<LayoutDirection>("TB");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [rootGapTrace, setRootGapTrace] = useState<RootGapStep[]>([]);

  // Auth prompt modal for restricted actions (Upload Syllabus / Settings)
  const [authPromptAction, setAuthPromptAction] = useState<string | null>(null);

  // Guest in-memory sample question state
  const [diagnosticOpen, setDiagnosticOpen] = useState(false);
  const [questionType, setQuestionType] = useState<QuestionType>("mcq");
  const [loadingQuestion, setLoadingQuestion] = useState(false);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);
  const [activeDemoQuestion, setActiveDemoQuestion] = useState<DemoQuestionItem | null>(
    null
  );
  const [seenQuestionIds, setSeenQuestionIds] = useState<string[]>([]);
  const [nextResponse, setNextResponse] = useState<DiagnosticNextResponse | null>(null);
  const [submitResponse, setSubmitResponse] = useState<DiagnosticSubmitResponse | null>(
    null
  );

  const selectedNode = useMemo(() => {
    if (!graph || !selectedNodeId) {
      return null;
    }
    return graph.nodes.find((n) => n.id === selectedNodeId) ?? null;
  }, [graph, selectedNodeId]);

  const loadPublicGraph = useCallback(async (workspaceId: string) => {
    setLoadingGraph(true);
    setGlobalError(null);
    try {
      const graphData = await getPublicWorkspaceGraph(workspaceId);
      setGraph(graphData);
      setSessionMastery(buildInitialMasteryMap(graphData));
    } catch (err) {
      setGlobalError(
        err instanceof Error ? err.message : "Failed to load public concept graph."
      );
      setGraph(null);
    } finally {
      setLoadingGraph(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoadingWorkspaces(true);
    listPublicWorkspaces()
      .then((res) => {
        if (cancelled) {
          return;
        }
        setWorkspaces(res.workspaces);
        const first = res.workspaces[0] ?? null;
        setActiveWorkspaceId(first ? first.workspace_id : null);
      })
      .catch((err) => {
        if (cancelled) {
          return;
        }
        setGlobalError(
          err instanceof Error
            ? err.message
            : "Failed to load public workspaces from API."
        );
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingWorkspaces(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeWorkspaceId) {
      return;
    }
    setSelectedNodeId(null);
    setRootGapTrace([]);
    setDiagnosticOpen(false);
    setDiagnosticError(null);
    setActiveDemoQuestion(null);
    setSeenQuestionIds([]);
    setNextResponse(null);
    setSubmitResponse(null);
    void loadPublicGraph(activeWorkspaceId);
  }, [activeWorkspaceId, loadPublicGraph]);

  const requestSampleQuestion = useCallback(
    async (opts?: { targetNodeId?: string; overrideType?: QuestionType }) => {
      if (!activeWorkspaceId) {
        return;
      }
      setDiagnosticOpen(true);
      setLoadingQuestion(true);
      setDiagnosticError(null);
      setSubmitResponse(null);
      setActiveDemoQuestion(null);
      setNextResponse(null);

      try {
        const res = await getPublicDemoQuestion(activeWorkspaceId, {
          target_node_id: opts?.targetNodeId ?? null,
          question_type: opts?.overrideType ?? questionType,
          exclude_question_ids: seenQuestionIds,
        });

        if (!res.has_question || !res.question) {
          setDiagnosticError(
            "No cached sample questions are available yet for this public workspace."
          );
          return;
        }

        const q = res.question;
        setActiveDemoQuestion(q);
        setSeenQuestionIds((prev) =>
          prev.includes(q.question_id) ? prev : [...prev, q.question_id]
        );
        setSelectedNodeId(q.node_id);
        setNextResponse({
          workspace_id: activeWorkspaceId,
          user_id: "guest-preview",
          all_mastered: false,
          selection_reason: opts?.targetNodeId ? "explicit_target" : "Sample Question",
          question: {
            question_id: q.question_id,
            node_id: q.node_id,
            concept_key: q.concept_key,
            concept_name: q.concept_name,
            question_type: q.question_type,
            question_text: q.question_text,
            options: q.options,
            required_keywords: q.question_type === "mcq" ? [] : (q.required_keywords ?? []),
            model_answer: q.question_type === "mcq" ? null : (q.model_answer ?? q.correct_answer),
            source_page_range: q.source_page_range ?? null,
            origin: q.origin ?? "study_pack",
          },
        });
      } catch (err) {
        setDiagnosticError(
          err instanceof Error
            ? err.message
            : "Failed to load cached sample question."
        );
      } finally {
        setLoadingQuestion(false);
      }
    },
    [activeWorkspaceId, questionType, seenQuestionIds]
  );

  function handleSubmitGuestAnswer(_questionId: string, userAnswer: string) {
    if (!graph || !activeDemoQuestion) {
      return;
    }

    const q = activeDemoQuestion;
    const grade = gradeGuestAnswerDetailed(q, userAnswer);
    const isCorrect = grade.isCorrect;
    const existing = sessionMastery.get(q.node_id);
    const prior = existing?.p_mastery ?? graph.settings.p_init;
    const updated = computeGuestBktUpdate(prior, isCorrect, graph.settings);
    const attempts = (existing?.attempts ?? 0) + 1;
    const correctAttempts = (existing?.correct_attempts ?? 0) + (isCorrect ? 1 : 0);
    const mastered = updated >= graph.settings.mastery_threshold;

    const nextMasteryMap = new Map(sessionMastery);
    nextMasteryMap.set(q.node_id, {
      node_id: q.node_id,
      concept_key: q.concept_key,
      name: q.concept_name,
      p_mastery: updated,
      attempts,
      correct_attempts: correctAttempts,
      mastered,
      last_practiced_at: new Date().toISOString(),
    });
    setSessionMastery(nextMasteryMap);

    let rootGap: RootGapStep | null = null;
    let trace: RootGapStep[] = [];
    if (!isCorrect) {
      const gap = computeGuestRootGapTrace(graph, q.node_id, nextMasteryMap);
      rootGap = gap.rootGap;
      trace = gap.trace;
      setRootGapTrace(trace);
    } else {
      setRootGapTrace([]);
    }

    setSubmitResponse({
      workspace_id: graph.workspace_id,
      user_id: "guest-preview",
      question_id: q.question_id,
      node_id: q.node_id,
      concept_key: q.concept_key,
      is_correct: isCorrect,
      grading_status: grade.gradingStatus,
      score_percent: grade.scorePercent,
      feedback_note: grade.feedbackNote,
      correct_answer: q.correct_answer,
      model_answer: q.model_answer ?? q.correct_answer,
      required_keywords: q.required_keywords ?? [],
      matched_keywords: grade.matchedKeywords,
      missing_keywords: grade.missingKeywords,
      source_page_range: q.source_page_range ?? null,
      micro_explanation: q.micro_explanation,
      previous_p_mastery: prior,
      updated_p_mastery: updated,
      attempts,
      correct_attempts: correctAttempts,
      mastered,
      root_gap: rootGap,
      root_gap_trace: trace,
      recommended_next_node_id: rootGap?.node_id ?? null,
    });
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-canvas text-primary">
      {/* Guest Preview Banner */}
      <div className="shrink-0 border-b border-amber-border bg-amber-soft px-5 py-2 text-center text-xs text-amber-text">
        Guest Preview — progress isn&apos;t saved.{" "}
        <Link
          href="/signup"
          className="font-semibold text-primary underline decoration-amber-sem/70 underline-offset-2 hover:opacity-80"
        >
          Sign up free
        </Link>{" "}
        to upload your own syllabus and track mastery.
      </div>

      {/* Top Navigation Bar */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-header-border bg-header px-5 py-3">
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-accent-border bg-accent-soft text-accent-text">
              <Network className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-semibold tracking-tight text-primary">
                Adaptive Concept-Graph Engine
              </h1>
              <p className="text-[11px] text-muted">
                Public Courses (Preview)
              </p>
            </div>
          </div>

          {workspaces.length > 0 && (
            <div className="flex items-center gap-2">
              <label htmlFor="public-workspace-select" className="sr-only">
                Public Workspace
              </label>
              <select
                id="public-workspace-select"
                value={activeWorkspaceId ?? ""}
                onChange={(e) => setActiveWorkspaceId(e.target.value || null)}
                className="max-w-[280px] rounded-xl border border-border-strong bg-subtle px-3 py-1.5 text-sm font-medium text-primary focus:border-accent focus:outline-none"
              >
                {workspaces.map((ws) => (
                  <option key={ws.workspace_id} value={ws.workspace_id}>
                    {ws.title} ({ws.node_count} concepts)
                  </option>
                ))}
              </select>
              {graph && graph.source_mode === "syllabus" && (
                <span className="hidden rounded-full border border-border-subtle bg-subtle px-2.5 py-1 text-[11px] font-medium text-secondary xl:inline-flex">
                  From Syllabus · AI Study Guide
                </span>
              )}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <ThemeToggle />

          <Link
            href="/login"
            className="rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary"
          >
            Log In
          </Link>

          <Link
            href="/signup"
            className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg transition hover:bg-accent-hover"
          >
            Sign Up Free
          </Link>

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => setAuthPromptAction("workspace settings")}
            className="flex items-center gap-1.5 rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            Settings
          </motion.button>

          {graph && (
            <motion.button
              type="button"
              whileTap={buttonTap}
              onClick={() => void requestSampleQuestion()}
              className="flex items-center gap-1.5 rounded-xl border border-accent-border bg-accent-soft px-3 py-1.5 text-xs font-semibold text-accent-text transition hover:opacity-90"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Try Sample Question
            </motion.button>
          )}

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => setAuthPromptAction("upload your own syllabus")}
            className="flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3.5 py-1.5 text-xs font-medium text-primary transition hover:bg-hover"
          >
            <FileUp className="h-3.5 w-3.5 text-accent-text" />
            Upload Syllabus
          </motion.button>
        </div>
      </header>

      {/* Error Strip */}
      {globalError && (
        <div className="shrink-0 border-b border-border-subtle bg-rose-soft px-5 py-2 text-xs">
          <div
            role="alert"
            className="flex items-center justify-between text-rose-text"
          >
            <span>{globalError}</span>
            <button
              type="button"
              onClick={() => setGlobalError(null)}
              className="font-medium underline hover:opacity-80"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {/* Main Content */}
      <main className="relative isolate flex min-h-0 flex-1 overflow-hidden bg-canvas">
        {graph && !loadingWorkspaces && !loadingGraph && (
          <div className="pointer-events-none absolute bottom-5 right-5 z-0 hidden lg:block">
            <OrbitalCore size="sm" paused />
          </div>
        )}

        <div className="relative z-10 h-full min-w-0 flex-1 overflow-hidden">
          {loadingWorkspaces || loadingGraph ? (
            <OrbitalLoader
              variant="area"
              message="Loading public courses..."
            />
          ) : graph ? (
            <ConceptGraphCanvas
              graph={graph}
              masteryByNodeId={sessionMastery}
              rootGapTrace={rootGapTrace}
              selectedNodeId={selectedNodeId}
              direction={direction}
              onDirectionChange={setDirection}
              onSelectNode={(nodeId) => {
                setSelectedNodeId(nodeId);
                setDiagnosticOpen(false);
              }}
              onClearRootGapTrace={() => setRootGapTrace([])}
            />
          ) : (
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.32, ease: EASE_OUT }}
              className="flex h-full flex-col items-center justify-center gap-6 px-6 text-center"
              style={{
                backgroundImage: "radial-gradient(var(--canvas-dot) 1px, transparent 1px)",
                backgroundSize: "24px 24px",
              }}
            >
              <OrbitalCore size="lg" />
              <div className="max-w-md space-y-2">
                <h2 className="text-xl font-semibold text-primary">
                  No Public Courses Yet
                </h2>
                <p className="text-sm text-muted">
                  Course owners can enable Public Guest Preview in their settings. Sign up
                  free to upload your syllabus or notes PDF and build your own topic map.
                </p>
              </div>
              <Link
                href="/signup"
                className="flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 text-sm font-semibold text-accent-fg shadow-sm transition hover:bg-accent-hover"
              >
                Sign Up Free
              </Link>
            </motion.div>
          )}
        </div>

        {/* Right Panel: Sample Question Diagnostic or Solid Opaque Node Detail */}
        {graph && diagnosticOpen ? (
          <DiagnosticPanel
            isOpen={diagnosticOpen}
            loadingNext={loadingQuestion}
            submitting={false}
            error={diagnosticError}
            questionType={questionType}
            activeNode={selectedNode}
            nextResponse={nextResponse}
            submitResponse={submitResponse}
            masteryThreshold={graph.settings.mastery_threshold}
            onQuestionTypeChange={(nextType) => {
              setDiagnosticError(null);
              setQuestionType(nextType);
              void requestSampleQuestion({
                targetNodeId: selectedNodeId ?? undefined,
                overrideType: nextType,
              });
            }}
            onSubmitAnswer={handleSubmitGuestAnswer}
            onPracticeRootGap={(failedNodeId, rootGapNodeId) =>
              void requestSampleQuestion({ targetNodeId: rootGapNodeId ?? failedNodeId })
            }
            onNextAdaptive={() => void requestSampleQuestion()}
            onFocusNode={(nodeId) => setSelectedNodeId(nodeId)}
            onClearError={() => setDiagnosticError(null)}
            onClose={() => setDiagnosticOpen(false)}
          />
        ) : graph && selectedNode ? (
          <NodeDetailDrawer
            node={selectedNode}
            graph={graph}
            masteryByNodeId={sessionMastery}
            onClose={() => setSelectedNodeId(null)}
            onSelectNode={(nodeId) => setSelectedNodeId(nodeId)}
            onStartDiagnostic={(nodeId) =>
              void requestSampleQuestion({ targetNodeId: nodeId })
            }
          />
        ) : null}
      </main>

      {/* Sign Up / Log In Prompt Modal */}
      <AnimatePresence>
        {authPromptAction && (
          <motion.div
            key="guest-auth-backdrop"
            variants={modalBackdrop}
            initial="hidden"
            animate="visible"
            exit="exit"
            className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-sm"
            style={{ backgroundColor: "var(--backdrop-overlay)" }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="guest-auth-prompt-title"
          >
            <motion.div
              key="guest-auth-panel"
              variants={modalPanel}
              initial="hidden"
              animate="visible"
              exit="exit"
              className="w-full max-w-md rounded-2xl border border-border-subtle bg-surface p-6"
              style={{ boxShadow: "var(--shadow-elevated)" }}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-accent-soft text-accent-text">
                    <Lock className="h-4 w-4" />
                  </div>
                  <div>
                    <h2
                      id="guest-auth-prompt-title"
                      className="text-base font-semibold text-primary"
                    >
                      Create a Free Account
                    </h2>
                    <p className="text-xs text-muted">
                      Sign up or log in to {authPromptAction}.
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setAuthPromptAction(null)}
                  className="rounded-lg p-1 text-muted hover:bg-hover hover:text-primary"
                  aria-label="Close prompt"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <p className="mt-4 text-sm text-secondary">
                Guest Preview is read-only so you can explore public topic maps and
                sample questions without saving progress. Create a free account to
                upload your own PDF, customize quiz settings, and save your progress.
              </p>

              <div className="mt-6 flex justify-end gap-2.5">
                <Link
                  href="/login"
                  className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary"
                >
                  Log In
                </Link>
                <Link
                  href="/signup"
                  className="rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover"
                >
                  Sign Up Free
                </Link>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
