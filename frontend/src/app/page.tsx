"use client";

import {
  BookOpenText,
  Columns2,
  FileUp,
  Loader2,
  Lock,
  LogOut,
  Network,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  User as UserIcon,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConceptGraphCanvas } from "@/components/ConceptGraphCanvas";
import { ConfirmDeleteWorkspaceModal } from "@/components/ConfirmDeleteWorkspaceModal";
import {
  DiagnosticPanel,
  type DiagnosticViewMode,
} from "@/components/DiagnosticPanel";
import { NodeDetailDrawer } from "@/components/NodeDetailDrawer";
import { SettingsModal } from "@/components/SettingsModal";
import { UploadSyllabusModal } from "@/components/UploadSyllabusModal";
import {
  ApiError,
  deleteWorkspace,
  generateNodeFormatQuestions,
  getCurrentUser,
  getNextDiagnosticQuestion,
  getWorkspaceGraph,
  getWorkspaceIngestStatus,
  getWorkspaceMastery,
  listWorkspaces,
  prioritizeNodeStudyPack,
  retryNodeStudyPack,
  submitDiagnosticAnswer,
  type AuthUser,
  type DiagnosticNextResponse,
  type DiagnosticSubmitResponse,
  type NodeMasteryRead,
  type QuestionType,
  type RootGapStep,
  type WorkspaceBKTSettings,
  type WorkspaceGraphResponse,
  type WorkspaceIngestResponse,
  type WorkspaceSummary,
} from "@/lib/api";
import {
  clearSession,
  getAuthToken,
  getSavedWorkspaceId,
  saveActiveWorkspaceId,
} from "@/lib/auth";
import type { LayoutDirection } from "@/lib/graphLayout";

function isWrittenQuestionType(fmt: QuestionType): boolean {
  return fmt === "short_answer" || fmt === "long_answer" || fmt === "applied";
}

export default function HomePage() {
  const router = useRouter();
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(null);
  const [graph, setGraph] = useState<WorkspaceGraphResponse | null>(null);
  const [masteryNodes, setMasteryNodes] = useState<NodeMasteryRead[]>([]);

  const [loadingWorkspaces, setLoadingWorkspaces] = useState(true);
  const [loadingGraph, setLoadingGraph] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);

  const [direction, setDirection] = useState<LayoutDirection>("TB");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [rootGapTrace, setRootGapTrace] = useState<RootGapStep[]>([]);

  // Modals
  const [uploadOpen, setUploadOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deletingWorkspace, setDeletingWorkspace] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // Diagnostic, View Mode & Topic Lock state
  const [viewMode, setViewMode] = useState<DiagnosticViewMode>("graph");
  const [fitViewTick, setFitViewTick] = useState(0);
  const [diagnosticOpen, setDiagnosticOpen] = useState(false);
  const [questionType, setQuestionType] = useState<QuestionType>("mcq");
  const [lockedNodeId, setLockedNodeId] = useState<string | null>(null);
  const [loadingNextQuestion, setLoadingNextQuestion] = useState(false);
  const [generatingFormat, setGeneratingFormat] = useState(false);
  const [prioritizingNodeIds, setPrioritizingNodeIds] = useState<string[]>([]);
  const [submittingAnswer, setSubmittingAnswer] = useState(false);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);
  const [nextResponse, setNextResponse] = useState<DiagnosticNextResponse | null>(null);
  const [submitResponse, setSubmitResponse] = useState<DiagnosticSubmitResponse | null>(null);
  const topicSessionTokenRef = useRef(0);

  const masteryByNodeId = useMemo(() => {
    const map = new Map<string, NodeMasteryRead>();
    for (const item of masteryNodes) {
      map.set(item.node_id, item);
    }
    return map;
  }, [masteryNodes]);

  const selectedNode = useMemo(() => {
    if (!graph || !selectedNodeId) {
      return null;
    }
    return graph.nodes.find((n) => n.id === selectedNodeId) ?? null;
  }, [graph, selectedNodeId]);

  const lockedNode = useMemo(() => {
    if (!graph || !lockedNodeId) {
      return null;
    }
    return graph.nodes.find((n) => n.id === lockedNodeId) ?? null;
  }, [graph, lockedNodeId]);

  const activeDiagnosticNode = useMemo(() => {
    if (!graph) {
      return null;
    }
    const id = lockedNodeId ?? nextResponse?.question?.node_id ?? selectedNodeId;
    if (id) {
      return graph.nodes.find((n) => n.id === id) ?? null;
    }
    for (const key of graph.topological_order ?? []) {
      const candidate = graph.nodes.find((n) => n.concept_key === key);
      if (!candidate) continue;
      const p = masteryByNodeId.get(candidate.id)?.p_mastery ?? graph.settings.p_init;
      if (p < graph.settings.mastery_threshold) {
        return candidate;
      }
    }
    return graph.nodes[0] ?? null;
  }, [graph, lockedNodeId, nextResponse?.question?.node_id, selectedNodeId, masteryByNodeId]);

  const masteryStats = useMemo(() => {
    if (!graph || graph.nodes.length === 0) {
      return { masteredCount: 0, total: 0, pct: 0 };
    }
    const masteredCount = graph.nodes.filter((node) => {
      const m = masteryByNodeId.get(node.id);
      const p = m?.p_mastery ?? graph.settings.p_init;
      return p >= graph.settings.mastery_threshold;
    }).length;
    const total = graph.nodes.length;
    return {
      masteredCount,
      total,
      pct: Math.round((masteredCount / total) * 100),
    };
  }, [graph, masteryByNodeId]);

  const handleUnauthorized = useCallback(() => {
    clearSession();
    setCurrentUser(null);
    router.replace("/login");
  }, [router]);

  const loadWorkspaceDetail = useCallback(
    async (workspaceId: string) => {
      setLoadingGraph(true);
      setGlobalError(null);
      try {
        const [graphData, masteryData] = await Promise.all([
          getWorkspaceGraph(workspaceId),
          getWorkspaceMastery(workspaceId),
        ]);
        setGraph(graphData);
        setMasteryNodes(masteryData.nodes);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setGlobalError(
          err instanceof Error ? err.message : "Failed to load workspace graph."
        );
      } finally {
        setLoadingGraph(false);
      }
    },
    [handleUnauthorized]
  );

  const refreshWorkspaces = useCallback(
    async (preferredWorkspaceId?: string | null) => {
      setLoadingWorkspaces(true);
      setGlobalError(null);
      try {
        const res = await listWorkspaces();
        setWorkspaces(res.workspaces);

        const savedId = preferredWorkspaceId ?? getSavedWorkspaceId();
        const match =
          res.workspaces.find((ws) => ws.workspace_id === savedId) ??
          res.workspaces[0] ??
          null;

        const nextId = match ? match.workspace_id : null;
        setActiveWorkspaceId(nextId);
        saveActiveWorkspaceId(nextId);
        if (!nextId) {
          setGraph(null);
          setMasteryNodes([]);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setGlobalError(
          err instanceof Error ? err.message : "Failed to fetch workspaces from API."
        );
      } finally {
        setLoadingWorkspaces(false);
      }
    },
    [handleUnauthorized]
  );

  useEffect(() => {
    const token = getAuthToken();
    if (!token) {
      setCheckingAuth(false);
      router.replace("/login");
      return;
    }

    let cancelled = false;
    getCurrentUser()
      .then((user) => {
        if (cancelled) {
          return;
        }
        setCurrentUser(user);
        setCheckingAuth(false);
        void refreshWorkspaces();
      })
      .catch(() => {
        if (cancelled) {
          return;
        }
        setCheckingAuth(false);
        handleUnauthorized();
      });

    return () => {
      cancelled = true;
    };
  }, [router, refreshWorkspaces, handleUnauthorized]);

  useEffect(() => {
    if (!activeWorkspaceId || !currentUser) {
      return;
    }
    setSelectedNodeId(null);
    setLockedNodeId(null);
    setRootGapTrace([]);
    setViewMode("graph");
    setDiagnosticOpen(false);
    setPrioritizingNodeIds([]);
    setDiagnosticError(null);
    setNextResponse(null);
    setSubmitResponse(null);
    void loadWorkspaceDetail(activeWorkspaceId);
  }, [activeWorkspaceId, currentUser, loadWorkspaceDetail]);

  // Live background study-pack polling while workspace is processing, any node is building, or user requested note generation
  useEffect(() => {
    if (!activeWorkspaceId || !currentUser || !graph) {
      return;
    }
    const hasBuildingNodes = graph.nodes.some((n) => n.pack_status === "building");
    const shouldPoll =
      graph.ingest_status === "processing" ||
      hasBuildingNodes ||
      prioritizingNodeIds.length > 0;
    if (!shouldPoll) {
      return;
    }

    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const status = await getWorkspaceIngestStatus(activeWorkspaceId);
        if (cancelled) return;
        const statusByNode = new Map(status.nodes.map((n) => [n.node_id, n]));
        let becameReady = false;
        const finishedIds = new Set<string>();
        setGraph((prev) => {
          if (!prev || prev.workspace_id !== activeWorkspaceId) return prev;
          const updatedNodes = prev.nodes.map((node) => {
            const st = statusByNode.get(node.id);
            if (!st) return node;
            const wasPending =
              node.pack_status !== "ready" || prioritizingNodeIds.includes(node.id);
            if (wasPending && st.pack_status === "ready") {
              becameReady = true;
              finishedIds.add(node.id);
            } else if (st.pack_status === "failed" && prioritizingNodeIds.includes(node.id)) {
              finishedIds.add(node.id);
            }
            return {
              ...node,
              pack_status: st.pack_status,
              pack_error: st.pack_error ?? null,
              question_counts_by_type: st.question_counts_by_type,
            };
          });
          return {
            ...prev,
            ingest_status: status.ingest_status,
            ingest_progress: status.ingest_progress,
            ingest_stage: status.ingest_stage,
            enabled_question_types: status.enabled_question_types,
            nodes: updatedNodes,
          };
        });
        if (becameReady || (graph.ingest_status === "processing" && status.ingest_status === "completed")) {
          const freshGraph = await getWorkspaceGraph(activeWorkspaceId);
          if (!cancelled) {
            setGraph(freshGraph);
            if (finishedIds.size > 0) {
              setPrioritizingNodeIds((prev) =>
                prev.filter((id) => !finishedIds.has(id))
              );
            }
          }
        } else if (finishedIds.size > 0) {
          setPrioritizingNodeIds((prev) =>
            prev.filter((id) => !finishedIds.has(id))
          );
        }
      } catch {
        // Silent retry on next poll interval
      }
    }, 2000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [
    activeWorkspaceId,
    currentUser,
    graph?.ingest_status,
    graph?.nodes,
    prioritizingNodeIds,
  ]);

  const refreshMasteryOnly = useCallback(async () => {
    if (!activeWorkspaceId || !currentUser) {
      return;
    }
    try {
      const masteryData = await getWorkspaceMastery(activeWorkspaceId);
      setMasteryNodes(masteryData.nodes);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        handleUnauthorized();
        return;
      }
      throw err;
    }
  }, [activeWorkspaceId, currentUser, handleUnauthorized]);

  const switchViewMode = useCallback(
    (nextMode: DiagnosticViewMode) => {
      setViewMode(nextMode);
      if (nextMode === "graph" || nextMode === "split") {
        setFitViewTick((prev) => prev + 1);
      }
      if (nextMode === "split" || nextMode === "focus") {
        setDiagnosticOpen(true);
      }
    },
    []
  );

  const clearDiagnosticState = useCallback(() => {
    topicSessionTokenRef.current += 1;
    setNextResponse(null);
    setSubmitResponse(null);
    setRootGapTrace([]);
    setDiagnosticError(null);
  }, []);

  const silentPollRemediation = useCallback(async (): Promise<DiagnosticNextResponse | null> => {
    if (!activeWorkspaceId || !currentUser) {
      return null;
    }
    const tokenAtStart = topicSessionTokenRef.current;
    const expectedLocked = lockedNodeId;
    const expectedType = questionType;
    const res = await getNextDiagnosticQuestion(activeWorkspaceId, {
      target_node_id: null,
      locked_node_id: expectedLocked ?? null,
      failed_node_id: null,
      question_type: expectedType,
      allow_repeat: false,
    });
    if (tokenAtStart !== topicSessionTokenRef.current) {
      return null;
    }
    if (expectedLocked && res.question && res.question.node_id !== expectedLocked) {
      return null;
    }
    if (res.status !== "remediation_pending") {
      setNextResponse(res);
    }
    return res;
  }, [activeWorkspaceId, currentUser, lockedNodeId, questionType]);

  const silentPollNodePack = useCallback(
    async (nodeId: string): Promise<void> => {
      if (!activeWorkspaceId || !currentUser) {
        return;
      }
      const expectedWsId = activeWorkspaceId;
      const status = await getWorkspaceIngestStatus(expectedWsId);
      if (expectedWsId !== activeWorkspaceId) {
        return;
      }
      const st = status.nodes.find((n) => n.node_id === nodeId);
      if (!st) {
        return;
      }
      if (st.pack_status === "ready") {
        const freshGraph = await getWorkspaceGraph(expectedWsId);
        if (expectedWsId === activeWorkspaceId) {
          setGraph(freshGraph);
          setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
        }
        return;
      }
      setGraph((prev) => {
        if (!prev || prev.workspace_id !== expectedWsId) return prev;
        return {
          ...prev,
          ingest_status: status.ingest_status,
          ingest_progress: status.ingest_progress,
          ingest_stage: status.ingest_stage,
          nodes: prev.nodes.map((node) =>
            node.id === nodeId
              ? {
                  ...node,
                  pack_status: st.pack_status,
                  pack_error: st.pack_error ?? null,
                  question_counts_by_type: st.question_counts_by_type,
                }
              : node
          ),
        };
      });
      if (st.pack_status === "failed") {
        setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
      }
    },
    [activeWorkspaceId, currentUser]
  );

  const handleRetryNodePack = useCallback(
    async (nodeId: string) => {
      if (!activeWorkspaceId || !currentUser) {
        return;
      }
      setPrioritizingNodeIds((prev) =>
        prev.includes(nodeId) ? prev : [...prev, nodeId]
      );
      setGraph((prev) => {
        if (!prev || prev.workspace_id !== activeWorkspaceId) return prev;
        return {
          ...prev,
          nodes: prev.nodes.map((n) =>
            n.id === nodeId
              ? { ...n, pack_status: "building", pack_error: null }
              : n
          ),
        };
      });
      try {
        const res = await retryNodeStudyPack(activeWorkspaceId, nodeId);
        setStatusNotice(res.message || "Retrying study pack generation.");
        if (!res.scheduled && res.pack_status === "ready") {
          const freshGraph = await getWorkspaceGraph(activeWorkspaceId);
          setGraph(freshGraph);
          setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
        }
      } catch (err) {
        setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        const msg =
          err instanceof Error ? err.message : "Failed to retry study pack.";
        setGraph((prev) => {
          if (!prev || prev.workspace_id !== activeWorkspaceId) return prev;
          return {
            ...prev,
            nodes: prev.nodes.map((n) =>
              n.id === nodeId
                ? { ...n, pack_status: "failed", pack_error: msg }
                : n
            ),
          };
        });
        setGlobalError(msg);
      }
    },
    [activeWorkspaceId, currentUser, handleUnauthorized]
  );

  const requestDiagnosticQuestion = useCallback(
    async (opts?: {
      targetNodeId?: string;
      lockedNodeId?: string | null;
      failedNodeId?: string;
      overrideType?: QuestionType;
      allowRepeat?: boolean;
      targetViewMode?: DiagnosticViewMode;
    }) => {
      if (!activeWorkspaceId || !currentUser) {
        return;
      }
      const effectiveLocked =
        opts?.lockedNodeId !== undefined ? opts.lockedNodeId : lockedNodeId;
      const isSwitchingTopic =
        (opts?.lockedNodeId !== undefined && opts.lockedNodeId !== lockedNodeId) ||
        Boolean(opts?.targetNodeId && opts.targetNodeId !== nextResponse?.question?.node_id);

      const requestToken = isSwitchingTopic
        ? ++topicSessionTokenRef.current
        : topicSessionTokenRef.current;

      setDiagnosticOpen(true);
      if (opts?.targetViewMode) {
        setViewMode(opts.targetViewMode);
      }
      setLoadingNextQuestion(true);
      setDiagnosticError(null);
      setSubmitResponse(null);
      if (isSwitchingTopic || effectiveLocked !== null) {
        setRootGapTrace([]);
      }
      if (isSwitchingTopic) {
        setNextResponse(null);
      }

      try {
        const res = await getNextDiagnosticQuestion(activeWorkspaceId, {
          target_node_id: effectiveLocked ? null : (opts?.targetNodeId ?? null),
          locked_node_id: effectiveLocked ?? null,
          failed_node_id: effectiveLocked ? null : (opts?.failedNodeId ?? null),
          question_type: opts?.overrideType ?? questionType,
          allow_repeat: opts?.allowRepeat ?? false,
        });
        if (requestToken !== topicSessionTokenRef.current) {
          return;
        }
        // Guard against stale/mismatched response if user locked a specific topic
        if (effectiveLocked && res.question && res.question.node_id !== effectiveLocked) {
          setNextResponse({
            ...res,
            status: "topic_exhausted",
            question: null,
          });
          setSelectedNodeId(effectiveLocked);
          return;
        }
        setNextResponse(res);
        if (res.question) {
          setSelectedNodeId(res.question.node_id);
        } else if (effectiveLocked) {
          setSelectedNodeId(effectiveLocked);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setDiagnosticError(
          err instanceof Error ? err.message : "Failed to load diagnostic question."
        );
      } finally {
        setLoadingNextQuestion(false);
      }
    },
    [
      activeWorkspaceId,
      currentUser,
      questionType,
      lockedNodeId,
      nextResponse?.question?.node_id,
      handleUnauthorized,
    ]
  );

  const handlePrioritizeNode = useCallback(
    async (nodeId: string, surfaceErrors = false) => {
      if (!activeWorkspaceId || !currentUser) {
        return;
      }
      if (surfaceErrors) {
        setPrioritizingNodeIds((prev) =>
          prev.includes(nodeId) ? prev : [...prev, nodeId]
        );
      }
      try {
        const res = await prioritizeNodeStudyPack(activeWorkspaceId, nodeId);
        if (res.prioritized) {
          setGraph((prev) => {
            if (!prev || prev.workspace_id !== activeWorkspaceId) return prev;
            return {
              ...prev,
              nodes: prev.nodes.map((n) =>
                n.id === nodeId ? { ...n, pack_status: "building" } : n
              ),
            };
          });
          setPrioritizingNodeIds((prev) =>
            prev.includes(nodeId) ? prev : [...prev, nodeId]
          );
          setStatusNotice(res.message || "Building simplified notes in the background.");
        } else if (res.pack_status === "ready") {
          const freshGraph = await getWorkspaceGraph(activeWorkspaceId);
          setGraph(freshGraph);
          setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
        } else if (res.pack_status === "building") {
          setPrioritizingNodeIds((prev) =>
            prev.includes(nodeId) ? prev : [...prev, nodeId]
          );
        }
      } catch (err) {
        setPrioritizingNodeIds((prev) => prev.filter((id) => id !== nodeId));
        if (surfaceErrors) {
          if (err instanceof ApiError && err.status === 401) {
            handleUnauthorized();
            return;
          }
          setDiagnosticError(
            err instanceof Error
              ? err.message
              : "Failed to start simplified notes generation."
          );
        }
      }
    },
    [activeWorkspaceId, currentUser, handleUnauthorized]
  );

  const handleGenerateFormat = useCallback(
    async (nodeId: string, fmt: QuestionType) => {
      if (!activeWorkspaceId || !currentUser) {
        return;
      }
      setGeneratingFormat(true);
      setDiagnosticError(null);
      try {
        const res = await generateNodeFormatQuestions(activeWorkspaceId, nodeId, fmt);
        if (res.generated_count <= 0) {
          setDiagnosticError(
            `No ${fmt.replace("_", " ")} questions could be generated from this topic's saved material. Please try again or pick another format.`
          );
          return;
        }
        const freshGraph = await getWorkspaceGraph(activeWorkspaceId);
        setGraph(freshGraph);
        setStatusNotice(
          `Generated ${res.generated_count} ${fmt.replace("_", " ")} question${
            res.generated_count === 1 ? "" : "s"
          } from saved PDF chunks.`
        );
        await requestDiagnosticQuestion({
          lockedNodeId: lockedNodeId ?? nodeId,
          overrideType: fmt,
        });
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setDiagnosticError(
          err instanceof Error ? err.message : "Failed to generate questions for this format."
        );
      } finally {
        setGeneratingFormat(false);
      }
    },
    [activeWorkspaceId, currentUser, lockedNodeId, handleUnauthorized, requestDiagnosticQuestion]
  );

  async function handleSubmitDiagnostic(questionId: string, userAnswer: string) {
    if (!activeWorkspaceId || !currentUser) {
      return;
    }
    setSubmittingAnswer(true);
    setDiagnosticError(null);
    try {
      const res = await submitDiagnosticAnswer(activeWorkspaceId, {
        question_id: questionId,
        user_answer: userAnswer,
      });
      setSubmitResponse(res);

      if (!res.is_correct && res.root_gap_trace.length > 0) {
        setRootGapTrace(res.root_gap_trace);
      } else {
        setRootGapTrace([]);
      }

      await refreshMasteryOnly();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        handleUnauthorized();
        return;
      }
      setDiagnosticError(
        err instanceof Error ? err.message : "Failed to submit diagnostic answer."
      );
    } finally {
      setSubmittingAnswer(false);
    }
  }

  async function handleUploadSuccess(created: WorkspaceIngestResponse) {
    if (created.reused_existing) {
      setStatusNotice(
        `Reused existing canonical roadmap for "${created.title}" (${created.node_count} concepts, 0 LLM calls).`
      );
    } else if (created.ingest_status === "processing") {
      setStatusNotice(
        `Building study packs for "${created.title}" in the background (${created.ingest_stage ?? "processing"}).`
      );
    } else {
      setStatusNotice(
        created.dropped_edges.length > 0
          ? `Ingested "${created.title}" (${created.node_count} concepts, ${created.dropped_edges.length} cyclic edges pruned).`
          : `Ingested "${created.title}" (${created.node_count} concepts, ${created.edge_count} edges).`
      );
    }
    await refreshWorkspaces(created.workspace_id);
  }

  async function handleSettingsSaved(
    updated: WorkspaceBKTSettings,
    isPublic: boolean
  ) {
    if (!activeWorkspaceId || !currentUser) {
      return;
    }
    setGraph((prev) =>
      prev ? { ...prev, settings: updated, is_public: isPublic } : prev
    );
    setWorkspaces((prev) =>
      prev.map((ws) =>
        ws.workspace_id === activeWorkspaceId
          ? { ...ws, settings: updated, is_public: isPublic }
          : ws
      )
    );
    await refreshMasteryOnly();
    setStatusNotice(
      isPublic
        ? "Workspace settings updated (Public Guest Preview enabled)."
        : "Workspace settings updated."
    );
  }

  async function handleConfirmDeleteWorkspace() {
    const targetWorkspace =
      workspaces.find((ws) => ws.workspace_id === activeWorkspaceId) ?? null;
    if (!targetWorkspace || deletingWorkspace) {
      return;
    }
    setDeletingWorkspace(true);
    setDeleteError(null);
    try {
      await deleteWorkspace(targetWorkspace.workspace_id);
      const remaining = workspaces.filter(
        (ws) => ws.workspace_id !== targetWorkspace.workspace_id
      );
      setWorkspaces(remaining);
      setDeleteConfirmOpen(false);
      setSettingsOpen(false);

      const savedId = getSavedWorkspaceId();
      if (savedId === targetWorkspace.workspace_id) {
        saveActiveWorkspaceId(null);
      }

      setSelectedNodeId(null);
      setLockedNodeId(null);
      setViewMode("graph");
      setDiagnosticOpen(false);
      setPrioritizingNodeIds([]);
      clearDiagnosticState();

      const nextWs = remaining[0] ?? null;
      if (nextWs) {
        setActiveWorkspaceId(nextWs.workspace_id);
        saveActiveWorkspaceId(nextWs.workspace_id);
      } else {
        setActiveWorkspaceId(null);
        saveActiveWorkspaceId(null);
        setGraph(null);
        setMasteryNodes([]);
      }
      setStatusNotice(`Deleted workspace "${targetWorkspace.title}".`);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        handleUnauthorized();
        return;
      }
      setDeleteError(
        err instanceof Error ? err.message : "Failed to delete workspace."
      );
    } finally {
      setDeletingWorkspace(false);
    }
  }

  function handleSignOut() {
    clearSession();
    setCurrentUser(null);
    router.replace("/login");
  }

  if (checkingAuth || !currentUser) {
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-3 bg-zinc-950 text-zinc-400">
        <Loader2 className="h-7 w-7 animate-spin text-sky-400" />
        <p className="text-sm">Verifying session...</p>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-zinc-950 text-zinc-100">
      {/* Top Navigation Bar */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-zinc-800 bg-zinc-900/80 px-5 py-3 backdrop-blur">
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
              <Network className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-semibold tracking-tight text-zinc-100">
                Adaptive Concept-Graph Engine
              </h1>
              <p className="text-[11px] text-zinc-400">
                Prerequisite DAG &amp; BKT Root-Gap Diagnostics
              </p>
            </div>
          </div>

          {workspaces.length > 0 && (
            <div className="flex items-center gap-2">
              <label htmlFor="workspace-select" className="sr-only">
                Active Workspace
              </label>
              <select
                id="workspace-select"
                value={activeWorkspaceId ?? ""}
                onChange={(e) => {
                  const nextId = e.target.value || null;
                  clearDiagnosticState();
                  setActiveWorkspaceId(nextId);
                  saveActiveWorkspaceId(nextId);
                }}
                className="max-w-[260px] rounded-xl border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-sm font-medium text-zinc-100 focus:border-sky-500 focus:outline-none"
              >
                {workspaces.map((ws) => (
                  <option key={ws.workspace_id} value={ws.workspace_id}>
                    {ws.title} ({ws.node_count} concepts)
                  </option>
                ))}
              </select>
              {activeWorkspaceId && (
                <button
                  type="button"
                  onClick={() => {
                    setDeleteError(null);
                    setDeleteConfirmOpen(true);
                  }}
                  title="Delete active workspace"
                  aria-label="Delete active workspace"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-zinc-700 bg-zinc-950 text-zinc-400 transition hover:border-rose-600/60 hover:bg-rose-950/50 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          )}

          {graph && (
            <div className="hidden items-center gap-2 rounded-xl border border-zinc-800 bg-zinc-950/70 px-3 py-1.5 text-xs md:flex">
              <span className="text-zinc-400">Mastery:</span>
              <span className="font-mono font-semibold text-emerald-300">
                {masteryStats.masteredCount}/{masteryStats.total}
              </span>
              <span className="text-zinc-500">({masteryStats.pct}%)</span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            title={currentUser.email}
            className="flex items-center gap-1.5 rounded-xl border border-zinc-800 bg-zinc-950/80 px-3 py-1.5 text-xs text-zinc-200"
          >
            <UserIcon className="h-3.5 w-3.5 text-sky-400" />
            <span className="max-w-[140px] truncate">{currentUser.full_name}</span>
          </div>

          <button
            type="button"
            onClick={handleSignOut}
            className="flex items-center gap-1.5 rounded-xl border border-zinc-800 bg-zinc-950/80 px-3 py-1.5 text-xs text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-100"
          >
            <LogOut className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Sign Out</span>
          </button>

          {graph && (
            <>
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                className="flex items-center gap-1.5 rounded-xl border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:bg-zinc-800"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                BKT Settings
              </button>

              <button
                type="button"
                onClick={() => {
                  if (nextResponse !== null || loadingNextQuestion) {
                    switchViewMode("focus");
                  } else {
                    void requestDiagnosticQuestion({ targetViewMode: "focus" });
                  }
                }}
                className="flex items-center gap-1.5 rounded-xl bg-sky-500 px-3.5 py-1.5 text-xs font-semibold text-zinc-950 transition hover:bg-sky-400"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Adaptive Diagnostic
              </button>
            </>
          )}

          <button
            type="button"
            onClick={() => setUploadOpen(true)}
            className="flex items-center gap-1.5 rounded-xl border border-zinc-700 bg-zinc-100 px-3.5 py-1.5 text-xs font-semibold text-zinc-950 transition hover:bg-white"
          >
            <FileUp className="h-3.5 w-3.5" />
            Upload Syllabus
          </button>
        </div>
      </header>

      {/* Notification / Error Strip */}
      {(globalError || statusNotice) && (
        <div className="shrink-0 border-b border-zinc-800 px-5 py-2 text-xs">
          {globalError ? (
            <div
              role="alert"
              className="flex items-center justify-between text-rose-300"
            >
              <span>{globalError}</span>
              <button
                type="button"
                onClick={() => setGlobalError(null)}
                className="underline hover:text-rose-200"
              >
                Dismiss
              </button>
            </div>
          ) : (
            <div className="flex items-center justify-between text-sky-300">
              <span>{statusNotice}</span>
              <button
                type="button"
                onClick={() => setStatusNotice(null)}
                className="underline hover:text-sky-200"
              >
                Dismiss
              </button>
            </div>
          )}
        </div>
      )}

      {/* View Mode Switcher Bar */}
      {graph && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-zinc-800/90 bg-zinc-900/60 px-5 py-2">
          <div
            role="tablist"
            aria-label="Workspace view mode"
            className="flex items-center gap-1 rounded-xl border border-zinc-800 bg-zinc-950 p-1 text-xs"
          >
            {(
              [
                { id: "graph", label: "Graph View", Icon: Network },
                { id: "split", label: "Split View", Icon: Columns2 },
                { id: "focus", label: "Focus Study", Icon: BookOpenText },
              ] as const
            ).map(({ id, label, Icon }) => {
              const active = viewMode === id;
              return (
                <button
                  key={id}
                  role="tab"
                  type="button"
                  aria-selected={active}
                  onClick={() => {
                    if (
                      (id === "split" || id === "focus") &&
                      !nextResponse &&
                      !loadingNextQuestion
                    ) {
                      void requestDiagnosticQuestion({ targetViewMode: id });
                    } else {
                      switchViewMode(id);
                    }
                  }}
                  className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                    active
                      ? "bg-sky-500/20 text-sky-200 ring-1 ring-sky-500/40"
                      : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {label}
                </button>
              );
            })}
          </div>

          <div className="flex min-w-0 items-center gap-2 text-xs text-zinc-400">
            {lockedNode ? (
              <button
                type="button"
                onClick={() => {
                  if (viewMode === "graph") {
                    switchViewMode("focus");
                  }
                }}
                className="flex min-w-0 items-center gap-1.5 rounded-lg border border-sky-500/35 bg-sky-950/35 px-2.5 py-1 text-sky-200 transition hover:bg-sky-950/55"
                title={
                  viewMode === "graph"
                    ? "Resume locked topic in Focus Study"
                    : "Current locked topic"
                }
              >
                <Lock className="h-3 w-3 shrink-0 text-sky-400" />
                <span className="max-w-[220px] truncate font-medium">
                  {lockedNode.name}
                </span>
                {viewMode === "graph" && nextResponse && (
                  <span className="shrink-0 text-[11px] text-sky-300/80">
                    · Resume
                  </span>
                )}
              </button>
            ) : nextResponse?.question && viewMode === "graph" ? (
              <button
                type="button"
                onClick={() => switchViewMode("focus")}
                className="flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-zinc-200 transition hover:border-sky-500/40 hover:text-sky-100"
              >
                <Sparkles className="h-3 w-3 text-sky-400" />
                <span className="max-w-[220px] truncate">
                  Active: {nextResponse.question.concept_name}
                </span>
                <span className="shrink-0 text-[11px] text-sky-300">· Resume</span>
              </button>
            ) : (
              <span className="hidden sm:inline">
                {viewMode === "focus"
                  ? "Full-width Notes + Practice for distraction-free study"
                  : viewMode === "split"
                    ? "Concept graph & practice side by side"
                    : "Click any concept node to inspect or practice"}
              </span>
            )}
          </div>
        </div>
      )}

      {/* Main Workspace */}
      <main className="relative flex min-h-0 flex-1 flex-col overflow-hidden lg:flex-row">
        {/* Concept Graph Area — unmounted in Focus Study so React Flow never collapses to 0x0 */}
        {(viewMode !== "focus" || !graph || loadingWorkspaces || loadingGraph) && (
          <div
            className={
              viewMode === "split" && graph && !loadingWorkspaces && !loadingGraph
                ? "relative h-[42%] min-h-[220px] min-w-0 shrink-0 overflow-hidden lg:h-full lg:flex-1"
                : "relative min-h-0 min-w-0 flex-1 overflow-hidden"
            }
          >
            {loadingWorkspaces || loadingGraph ? (
              <div className="flex h-full flex-col items-center justify-center gap-3 text-zinc-400">
                <Loader2 className="h-7 w-7 animate-spin text-sky-400" />
                <p className="text-sm">Loading concept graph from PostgreSQL...</p>
              </div>
            ) : graph ? (
              <ConceptGraphCanvas
                graph={graph}
                masteryByNodeId={masteryByNodeId}
                rootGapTrace={rootGapTrace}
                selectedNodeId={selectedNodeId}
                direction={direction}
                fitViewTrigger={`${viewMode}-${fitViewTick}`}
                onDirectionChange={setDirection}
                onSelectNode={(nodeId) => {
                  setSelectedNodeId(nodeId);
                  const clicked = graph.nodes.find((n) => n.id === nodeId);
                  if (clicked?.pack_status === "queued") {
                    void handlePrioritizeNode(nodeId);
                  }
                }}
                onRetryNodePack={(nodeId) => void handleRetryNodePack(nodeId)}
                onClearRootGapTrace={() => setRootGapTrace([])}
              />
            ) : (
              <div className="flex h-full flex-col items-center justify-center gap-5 px-6 text-center">
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-zinc-800 bg-zinc-900 text-sky-400">
                  <Network className="h-7 w-7" />
                </div>
                <div className="max-w-md space-y-2">
                  <h2 className="text-xl font-semibold text-zinc-100">
                    No Concept Workspaces Yet
                  </h2>
                  <p className="text-sm text-zinc-400">
                    Upload any course syllabus PDF to extract a prerequisite concept DAG,
                    track Bayesian Knowledge Tracing mastery, and diagnose root knowledge
                    gaps.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setUploadOpen(true)}
                  className="flex items-center gap-2 rounded-xl bg-sky-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400"
                >
                  <FileUp className="h-4 w-4" />
                  Upload Syllabus PDF
                </button>
              </div>
            )}
          </div>
        )}

        {/* Diagnostic Panel — kept mounted while diagnosticOpen so draft answers, locked_node_id, and current question stay preserved across view switches */}
        {graph && diagnosticOpen && (
          <div
            className={
              viewMode === "graph"
                ? "hidden"
                : viewMode === "focus"
                  ? "flex min-h-0 min-w-0 flex-1 overflow-hidden"
                  : "flex min-h-0 min-w-0 flex-1 overflow-hidden lg:h-full lg:w-[46%] lg:min-w-[380px] lg:max-w-[580px] lg:flex-none"
            }
          >
            <DiagnosticPanel
              isOpen={diagnosticOpen}
              viewMode={viewMode}
              workspaceIngestStatus={graph.ingest_status}
              loadingNext={loadingNextQuestion}
              submitting={submittingAnswer}
              generatingFormat={generatingFormat}
              generatingNotes={Boolean(
                activeDiagnosticNode &&
                  prioritizingNodeIds.includes(activeDiagnosticNode.id)
              )}
              error={diagnosticError}
              questionType={questionType}
              activeNode={activeDiagnosticNode}
              lockedNodeId={lockedNodeId}
              lockedNodeName={lockedNode?.name ?? null}
              nextResponse={nextResponse}
              submitResponse={submitResponse}
              masteryThreshold={graph.settings.mastery_threshold}
              onQuestionTypeChange={(nextType) => {
                setDiagnosticError(null);
                const shouldFocus =
                  viewMode === "graph" ||
                  (!isWrittenQuestionType(questionType) &&
                    isWrittenQuestionType(nextType));
                const nextLockedId = lockedNodeId ?? activeDiagnosticNode?.id ?? null;
                if (!lockedNodeId && nextLockedId) {
                  setLockedNodeId(nextLockedId);
                }
                setQuestionType(nextType);
                void requestDiagnosticQuestion({
                  lockedNodeId: nextLockedId,
                  overrideType: nextType,
                  targetViewMode: shouldFocus ? "focus" : undefined,
                });
              }}
              onSubmitAnswer={(qId, ans) => void handleSubmitDiagnostic(qId, ans)}
              onPracticeRootGap={(_failedNodeId, rootGapNodeId) => {
                clearDiagnosticState();
                if (rootGapNodeId) {
                  setLockedNodeId(rootGapNodeId);
                  void requestDiagnosticQuestion({ lockedNodeId: rootGapNodeId });
                } else {
                  setLockedNodeId(null);
                  void requestDiagnosticQuestion({
                    failedNodeId: _failedNodeId,
                    lockedNodeId: null,
                  });
                }
              }}
              onStayOnTopic={() => {
                setRootGapTrace([]);
              }}
              onUnlockTopic={() => {
                setLockedNodeId(null);
                clearDiagnosticState();
                setDiagnosticOpen(false);
                switchViewMode("graph");
                setStatusNotice(
                  "Topic unlocked — click any concept on the graph to switch."
                );
              }}
              onRepeatQuestions={() =>
                void requestDiagnosticQuestion({
                  lockedNodeId,
                  allowRepeat: true,
                })
              }
              onGenerateFormat={(nodeId, fmt) => void handleGenerateFormat(nodeId, fmt)}
              onGenerateNotes={(nodeId) => void handlePrioritizeNode(nodeId, true)}
              onRetryPack={(nodeId) => void handleRetryNodePack(nodeId)}
              onPollRemediation={silentPollRemediation}
              onPollNodePack={silentPollNodePack}
              onNextAdaptive={() => void requestDiagnosticQuestion()}
              onFocusNode={(nodeId) => {
                setSelectedNodeId(nodeId);
                if (viewMode === "focus") {
                  switchViewMode("split");
                }
              }}
              onClearError={() => setDiagnosticError(null)}
              onBackToGraph={() => switchViewMode("graph")}
              onClose={() => {
                setDiagnosticOpen(false);
                switchViewMode("graph");
              }}
            />
          </div>
        )}

        {/* Node Detail Drawer — shown in Graph View when a node is selected */}
        {graph && viewMode === "graph" && selectedNode && (
          <NodeDetailDrawer
            node={selectedNode}
            graph={graph}
            masteryByNodeId={masteryByNodeId}
            onClose={() => setSelectedNodeId(null)}
            onSelectNode={(nodeId) => setSelectedNodeId(nodeId)}
            onPrioritizeNode={(nodeId) => void handlePrioritizeNode(nodeId)}
            onRetryPack={(nodeId) => void handleRetryNodePack(nodeId)}
            onStartDiagnostic={(nodeId) => {
              clearDiagnosticState();
              setLockedNodeId(nodeId);
              const preferredFormat =
                graph.enabled_question_types?.[0] ?? questionType;
              if (!graph.enabled_question_types?.includes(questionType)) {
                setQuestionType(preferredFormat);
                void requestDiagnosticQuestion({
                  lockedNodeId: nodeId,
                  overrideType: preferredFormat,
                  targetViewMode: "focus",
                });
              } else {
                void requestDiagnosticQuestion({
                  lockedNodeId: nodeId,
                  targetViewMode: "focus",
                });
              }
            }}
          />
        )}
      </main>

      {/* Modals */}
      <UploadSyllabusModal
        isOpen={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onSuccess={handleUploadSuccess}
      />

      {graph && (
        <SettingsModal
          isOpen={settingsOpen}
          workspaceId={graph.workspace_id}
          workspaceTitle={graph.title}
          settings={graph.settings}
          isPublic={Boolean(graph.is_public)}
          onClose={() => setSettingsOpen(false)}
          onSaved={handleSettingsSaved}
          onRequestDelete={() => {
            setDeleteError(null);
            setDeleteConfirmOpen(true);
          }}
        />
      )}

      {activeWorkspaceId && (
        <ConfirmDeleteWorkspaceModal
          isOpen={deleteConfirmOpen}
          workspaceTitle={
            workspaces.find((ws) => ws.workspace_id === activeWorkspaceId)?.title ??
            graph?.title ??
            "this workspace"
          }
          deleting={deletingWorkspace}
          error={deleteError}
          onCancel={() => {
            if (!deletingWorkspace) {
              setDeleteConfirmOpen(false);
              setDeleteError(null);
            }
          }}
          onConfirm={() => void handleConfirmDeleteWorkspace()}
        />
      )}
    </div>
  );
}
