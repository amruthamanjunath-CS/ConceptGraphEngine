"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  BookOpenText,
  Columns2,
  FileText,
  FileUp,
  Lock,
  LogOut,
  Moon,
  MoreVertical,
  Network,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Trash2,
  User as UserIcon,
  UserCog,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AccountSettingsModal } from "@/components/AccountSettingsModal";
import { ConceptGraphCanvas } from "@/components/ConceptGraphCanvas";
import { ConfirmDeleteWorkspaceModal } from "@/components/ConfirmDeleteWorkspaceModal";
import {
  DiagnosticPanel,
  type DiagnosticViewMode,
} from "@/components/DiagnosticPanel";
import { NodeDetailDrawer } from "@/components/NodeDetailDrawer";
import { OrbitalCore } from "@/components/OrbitalCore";
import { OrbitalLoader } from "@/components/OrbitalLoader";
import { PastPaperView } from "@/components/PastPaperView";
import { SettingsModal } from "@/components/SettingsModal";
import { ThemeToggle } from "@/components/ThemeToggle";
import { useTheme } from "@/components/ThemeProvider";
import { UploadSyllabusModal } from "@/components/UploadSyllabusModal";
import { buttonTap, EASE_OUT, SPRING_SNAPPY } from "@/lib/motion";
import {
  ApiError,
  deleteWorkspace,
  generateMoreNodeQuestions,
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
import { useBackToClose } from "@/lib/useBackToClose";

function isWrittenQuestionType(fmt: QuestionType): boolean {
  return fmt === "short_answer" || fmt === "long_answer" || fmt === "applied";
}

type WorkspaceViewMode = DiagnosticViewMode | "past_paper";

export default function HomePage() {
  const router = useRouter();
  const { isDark, toggleTheme } = useTheme();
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
  const [accountOpen, setAccountOpen] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deletingWorkspace, setDeletingWorkspace] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const mobileMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!mobileMenuOpen) {
      return;
    }
    const handlePointerDown = (event: MouseEvent | TouchEvent) => {
      if (
        mobileMenuRef.current &&
        !mobileMenuRef.current.contains(event.target as Node)
      ) {
        setMobileMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("touchstart", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("touchstart", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [mobileMenuOpen]);

  // Diagnostic, View Mode & Topic Lock state
  const [viewMode, setViewMode] = useState<WorkspaceViewMode>("graph");
  const [diagnosticOpen, setDiagnosticOpen] = useState(false);
  const [questionType, setQuestionType] = useState<QuestionType>("mcq");
  const [lockedNodeId, setLockedNodeId] = useState<string | null>(null);
  const [loadingNextQuestion, setLoadingNextQuestion] = useState(false);
  const [generatingFormat, setGeneratingFormat] = useState(false);
  const [generatingMore, setGeneratingMore] = useState(false);
  const [prioritizingNodeIds, setPrioritizingNodeIds] = useState<string[]>([]);
  const [submittingAnswer, setSubmittingAnswer] = useState(false);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);
  const [nextResponse, setNextResponse] = useState<DiagnosticNextResponse | null>(null);
  const [submitResponse, setSubmitResponse] = useState<DiagnosticSubmitResponse | null>(null);
  const topicSessionTokenRef = useRef(0);
  const skipNextAutoLoadRef = useRef<string | null>(null);
  const [canvasMountVersion, setCanvasMountVersion] = useState(0);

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
    const id = lockedNodeId ?? selectedNodeId ?? nextResponse?.question?.node_id;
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
    async (workspaceId: string, options?: { silent?: boolean }) => {
      if (!options?.silent) {
        setLoadingGraph(true);
      }
      setGlobalError(null);
      try {
        const [graphData, masteryData] = await Promise.all([
          getWorkspaceGraph(workspaceId),
          getWorkspaceMastery(workspaceId),
        ]);
        setGraph(graphData);
        setMasteryNodes(masteryData.nodes);
        return graphData;
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return null;
        }
        setGlobalError(
          err instanceof Error ? err.message : "Failed to load workspace graph."
        );
        return null;
      } finally {
        if (!options?.silent) {
          setLoadingGraph(false);
        }
      }
    },
    [handleUnauthorized]
  );

  const refreshWorkspaces = useCallback(
    async (preferredWorkspaceId?: string | null, options?: { silent?: boolean }) => {
      if (!options?.silent) {
        setLoadingWorkspaces(true);
      }
      setGlobalError(null);
      try {
        const res = await listWorkspaces();
        setWorkspaces(res.workspaces);

        const savedId = preferredWorkspaceId ?? getSavedWorkspaceId();
        const preferredMatch = preferredWorkspaceId
          ? res.workspaces.find((ws) => ws.workspace_id === preferredWorkspaceId) ?? null
          : null;
        const match =
          preferredMatch ??
          res.workspaces.find((ws) => ws.workspace_id === savedId) ??
          res.workspaces[0] ??
          null;

        const nextId = preferredWorkspaceId
          ? preferredMatch?.workspace_id ?? preferredWorkspaceId
          : match
            ? match.workspace_id
            : null;
        setActiveWorkspaceId(nextId);
        saveActiveWorkspaceId(nextId);
        if (!nextId) {
          setGraph(null);
          setMasteryNodes([]);
        }
        return nextId;
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return null;
        }
        setGlobalError(
          err instanceof Error ? err.message : "Failed to fetch workspaces from API."
        );
        return preferredWorkspaceId ?? null;
      } finally {
        if (!options?.silent) {
          setLoadingWorkspaces(false);
        }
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
    const skipFetch = skipNextAutoLoadRef.current === activeWorkspaceId;
    if (skipFetch) {
      skipNextAutoLoadRef.current = null;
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
    if (!skipFetch) {
      void loadWorkspaceDetail(activeWorkspaceId);
    }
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
    (nextMode: WorkspaceViewMode) => {
      setViewMode(nextMode);
      if (nextMode === "split" || nextMode === "focus") {
        setDiagnosticOpen(true);
      }
    },
    []
  );

  useBackToClose(
    viewMode === "focus" || viewMode === "past_paper",
    () => switchViewMode("graph"),
    "workspaceSubView"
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
        setStatusNotice(res.message || "Retrying notes & questions...");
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
          err instanceof Error ? err.message : "Failed to retry notes & questions.";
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
          err instanceof Error ? err.message : "Failed to load practice question."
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

  const handleGenerateMore = useCallback(
    async (nodeId: string, fmt: QuestionType) => {
      if (!activeWorkspaceId || !currentUser || generatingMore) {
        return;
      }
      setGeneratingMore(true);
      setDiagnosticError(null);
      try {
        const res = await generateMoreNodeQuestions(activeWorkspaceId, nodeId, {
          question_type: fmt,
          count: 3,
        });
        // Update node's Ready · X Qs badge and format tab counts immediately (no page refresh)
        setGraph((prev) => {
          if (!prev || prev.workspace_id !== activeWorkspaceId) return prev;
          return {
            ...prev,
            enabled_question_types: prev.enabled_question_types?.includes(fmt)
              ? prev.enabled_question_types
              : [...(prev.enabled_question_types ?? []), fmt],
            nodes: prev.nodes.map((n) =>
              n.id === nodeId
                ? {
                    ...n,
                    pack_status: n.pack_status === "ready" ? n.pack_status : "ready",
                    question_counts_by_type: {
                      ...(n.question_counts_by_type ?? {}),
                      [fmt]: res.total_count_for_format,
                    },
                  }
                : n
            ),
          };
        });

        setNextResponse((prev) => {
          if (!prev) {
            const firstNew = res.questions[0] ?? null;
            if (!firstNew) return prev;
            return {
              workspace_id: activeWorkspaceId,
              user_id: currentUser.id,
              status: "ok",
              all_mastered: false,
              selection_reason: "topic_locked",
              locked_node_id: lockedNodeId ?? nodeId,
              available_unseen_count: res.generated_count,
              total_question_count: res.total_count_for_format,
              question: firstNew,
            };
          }
          const wasExhausted =
            prev.status === "topic_exhausted" ||
            prev.status === "format_not_generated" ||
            prev.question === null;
          if (wasExhausted && res.questions[0]) {
            return {
              ...prev,
              status: "ok",
              question: res.questions[0],
              available_unseen_count: res.generated_count,
              total_question_count: res.total_count_for_format,
            };
          }
          return {
            ...prev,
            available_unseen_count:
              (prev.available_unseen_count ?? 0) + res.generated_count,
            total_question_count: res.total_count_for_format,
          };
        });

        setStatusNotice(
          `Added ${res.generated_count} new ${fmt.replace("_", " ")} question${
            res.generated_count === 1 ? "" : "s"
          }.`
        );
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setDiagnosticError(
          err instanceof Error
            ? err.message
            : "Could not generate more questions right now."
        );
      } finally {
        setGeneratingMore(false);
      }
    },
    [activeWorkspaceId, currentUser, generatingMore, lockedNodeId, handleUnauthorized]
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
        err instanceof Error ? err.message : "Failed to submit your answer."
      );
    } finally {
      setSubmittingAnswer(false);
    }
  }

  const handleUploadSuccess = useCallback(
    async (created: WorkspaceIngestResponse) => {
      if (created.reused_existing) {
        setStatusNotice(
          `Loaded saved topic map for "${created.title}" (${created.node_count} topics).`
        );
      } else if (created.ingest_status === "processing") {
        setStatusNotice(
          `Creating notes & questions for "${created.title}" in the background...`
        );
      } else {
        setStatusNotice(
          `Added "${created.title}" (${created.node_count} topics, ${created.edge_count} connections).`
        );
      }
      await refreshWorkspaces(created.workspace_id, { silent: true });
    },
    [refreshWorkspaces]
  );

  const handleOpenUploadedWorkspace = useCallback(
    async (workspaceId: string) => {
      skipNextAutoLoadRef.current = workspaceId;
      setSelectedNodeId(null);
      setLockedNodeId(null);
      setRootGapTrace([]);
      setViewMode("graph");
      setDiagnosticOpen(false);
      setPrioritizingNodeIds([]);
      setDiagnosticError(null);
      setNextResponse(null);
      setSubmitResponse(null);

      // Await workspace list AND graph/mastery before the modal closes
      const [resolvedId, loadedGraph] = await Promise.all([
        refreshWorkspaces(workspaceId, { silent: true }),
        loadWorkspaceDetail(workspaceId, { silent: true }),
      ]);

      const targetId = resolvedId ?? workspaceId;
      setActiveWorkspaceId(targetId);
      saveActiveWorkspaceId(targetId);

      if (!loadedGraph) {
        skipNextAutoLoadRef.current = null;
      }

      // Ensure ConceptGraphCanvas mounts fresh inside its visible non-zero container
      setCanvasMountVersion((prev) => prev + 1);
    },
    [loadWorkspaceDetail, refreshWorkspaces]
  );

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

  function handleAccountDeleted() {
    setAccountOpen(false);
    clearSession();
    setCurrentUser(null);
    setWorkspaces([]);
    setActiveWorkspaceId(null);
    setGraph(null);
    setMasteryNodes([]);
    router.replace("/signup");
  }

  const isWorkspaceSyncing =
    Boolean(activeWorkspaceId) &&
    (!graph || graph.workspace_id !== activeWorkspaceId);

  if (checkingAuth || !currentUser) {
    return (
      <OrbitalLoader variant="page" message="Loading your workspace..." />
    );
  }

  return (
    <div className="flex h-[100dvh] max-h-[100dvh] flex-col overflow-hidden bg-canvas text-primary md:h-screen md:max-h-none">
      {/* Top Navigation Bar */}
      <header className="relative z-40 shrink-0 border-b border-header-border bg-header px-3 py-2 md:px-5 md:py-3">
        {/* Mobile (< md): single tight primary row + popover menu */}
        <div className="flex items-center gap-2 md:hidden">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-accent-border bg-accent-soft text-accent-text">
            <Network className="h-4 w-4" />
          </div>

          {workspaces.length > 0 ? (
            <div className="min-w-0 flex-1">
              <label htmlFor="workspace-select-mobile" className="sr-only">
                Active Workspace
              </label>
              <select
                id="workspace-select-mobile"
                value={activeWorkspaceId ?? ""}
                onChange={(e) => {
                  const nextId = e.target.value || null;
                  clearDiagnosticState();
                  setActiveWorkspaceId(nextId);
                  saveActiveWorkspaceId(nextId);
                }}
                className="w-full min-w-0 truncate rounded-lg border border-border-strong bg-subtle px-2.5 py-1.5 text-xs font-medium text-primary focus:border-accent focus:outline-none"
              >
                {workspaces.map((ws) => (
                  <option key={ws.workspace_id} value={ws.workspace_id}>
                    {ws.title} ({ws.node_count})
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <span className="min-w-0 flex-1 truncate text-sm font-semibold tracking-tight text-primary">
              Concept-Graph
            </span>
          )}

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => setUploadOpen(true)}
            title="Upload Syllabus"
            aria-label="Upload Syllabus"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-fg transition hover:bg-accent-hover"
          >
            <FileUp className="h-4 w-4" />
          </motion.button>

          <div ref={mobileMenuRef} className="relative shrink-0">
            <motion.button
              type="button"
              whileTap={buttonTap}
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-label="More actions"
              aria-haspopup="menu"
              aria-expanded={mobileMenuOpen}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-border-subtle bg-surface text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary"
            >
              <MoreVertical className="h-4 w-4" />
            </motion.button>

            <AnimatePresence>
              {mobileMenuOpen && (
                <motion.div
                  role="menu"
                  initial={{ opacity: 0, y: -4, scale: 0.97 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -4, scale: 0.97 }}
                  transition={{ duration: 0.14, ease: EASE_OUT }}
                  className="absolute right-0 top-full z-50 mt-1.5 w-56 origin-top-right rounded-xl border border-border-strong bg-surface p-1.5"
                  style={{ boxShadow: "var(--shadow-elevated)" }}
                >
                  <div className="mb-1 flex items-center gap-2 border-b border-border-subtle px-2.5 py-2">
                    <UserIcon className="h-3.5 w-3.5 shrink-0 text-accent-text" />
                    <div className="min-w-0">
                      <p className="truncate text-xs font-medium text-primary">
                        {currentUser.full_name}
                      </p>
                      <p className="truncate text-[10px] text-muted">
                        {currentUser.email}
                      </p>
                    </div>
                  </div>

                  {graph && (
                    <>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setMobileMenuOpen(false);
                          if (nextResponse !== null || loadingNextQuestion) {
                            switchViewMode("focus");
                          } else {
                            void requestDiagnosticQuestion({ targetViewMode: "focus" });
                          }
                        }}
                        className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-accent-text transition hover:bg-accent-soft"
                      >
                        <Sparkles className="h-3.5 w-3.5 shrink-0" />
                        Start Quiz
                      </button>

                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setMobileMenuOpen(false);
                          setSettingsOpen(true);
                        }}
                        className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-secondary transition hover:bg-hover hover:text-primary"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" />
                        Settings
                      </button>
                    </>
                  )}

                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMobileMenuOpen(false);
                      setAccountOpen(true);
                    }}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-secondary transition hover:bg-hover hover:text-primary"
                  >
                    <UserCog className="h-3.5 w-3.5 shrink-0" />
                    Account
                  </button>

                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      toggleTheme();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-secondary transition hover:bg-hover hover:text-primary"
                  >
                    {isDark ? (
                      <>
                        <Sun className="h-3.5 w-3.5 shrink-0 text-amber-sem" />
                        Light Mode
                      </>
                    ) : (
                      <>
                        <Moon className="h-3.5 w-3.5 shrink-0 text-accent-text" />
                        Dark Mode
                      </>
                    )}
                  </button>

                  <div className="my-1 border-t border-border-subtle" />

                  {activeWorkspaceId && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMobileMenuOpen(false);
                        setDeleteError(null);
                        setDeleteConfirmOpen(true);
                      }}
                      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-rose-text transition hover:bg-rose-soft"
                    >
                      <Trash2 className="h-3.5 w-3.5 shrink-0" />
                      Delete Workspace
                    </button>
                  )}

                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMobileMenuOpen(false);
                      handleSignOut();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-muted transition hover:bg-hover hover:text-primary"
                  >
                    <LogOut className="h-3.5 w-3.5 shrink-0" />
                    Sign Out
                  </button>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>

        {/* Desktop (md+): preserved unchanged layout */}
        <div className="hidden flex-wrap items-center justify-between gap-3 md:flex">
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
                Your interactive topic map &amp; adaptive study guide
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
                className="max-w-[260px] rounded-xl border border-border-strong bg-subtle px-3 py-1.5 text-sm font-medium text-primary focus:border-accent focus:outline-none"
              >
                {workspaces.map((ws) => (
                  <option key={ws.workspace_id} value={ws.workspace_id}>
                    {ws.title} ({ws.node_count} concepts)
                  </option>
                ))}
              </select>
              {activeWorkspaceId && (
                <motion.button
                  type="button"
                  whileTap={buttonTap}
                  onClick={() => {
                    setDeleteError(null);
                    setDeleteConfirmOpen(true);
                  }}
                  title="Delete active workspace"
                  aria-label="Delete active workspace"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-border-subtle bg-subtle text-muted transition hover:border-rose-border hover:bg-rose-soft hover:text-rose-text"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </motion.button>
              )}
            </div>
          )}

          {graph && graph.source_mode === "syllabus" && (
            <span className="hidden rounded-full border border-border-subtle bg-subtle px-2.5 py-1 text-[11px] font-medium text-secondary xl:inline-flex">
              From Syllabus · AI Study Guide
            </span>
          )}

          {graph && (graph.reference_filename || graph.reference_style_summary) && (
            <span
              title={graph.reference_style_summary ?? undefined}
              className="hidden max-w-[220px] truncate rounded-full border border-border-subtle bg-subtle px-2.5 py-1 text-[11px] font-medium text-muted xl:inline-flex"
            >
              Exam Style: {graph.reference_filename || "Custom Focus"}
            </span>
          )}

          {graph && (
            <div className="hidden items-center gap-2 rounded-xl border border-border-subtle bg-subtle px-3 py-1.5 text-xs md:flex">
              <span className="text-muted">Mastery:</span>
              <span className="font-mono font-semibold text-mastered-text">
                {masteryStats.masteredCount}/{masteryStats.total}
              </span>
              <span className="text-muted">({masteryStats.pct}%)</span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            title={currentUser.email}
            className="flex items-center gap-1.5 rounded-xl border border-border-subtle bg-subtle px-3 py-1.5 text-xs text-secondary"
          >
            <UserIcon className="h-3.5 w-3.5 text-accent-text" />
            <span className="max-w-[140px] truncate">{currentUser.full_name}</span>
          </div>

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => setAccountOpen(true)}
            aria-label="Account settings"
            className="flex items-center gap-1.5 rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary"
          >
            <UserCog className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Account</span>
          </motion.button>

          <ThemeToggle />

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={handleSignOut}
            className="flex items-center gap-1.5 rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs text-muted transition hover:border-border-strong hover:bg-hover hover:text-primary"
          >
            <LogOut className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Sign Out</span>
          </motion.button>

          {graph && (
            <>
              <motion.button
                type="button"
                whileTap={buttonTap}
                onClick={() => setSettingsOpen(true)}
                className="flex items-center gap-1.5 rounded-xl border border-border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                Settings
              </motion.button>

              <motion.button
                type="button"
                whileTap={buttonTap}
                onClick={() => {
                  if (nextResponse !== null || loadingNextQuestion) {
                    switchViewMode("focus");
                  } else {
                    void requestDiagnosticQuestion({ targetViewMode: "focus" });
                  }
                }}
                className="flex items-center gap-1.5 rounded-xl bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-fg transition hover:bg-accent-hover"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Start Quiz
              </motion.button>
            </>
          )}

          <motion.button
            type="button"
            whileTap={buttonTap}
            onClick={() => setUploadOpen(true)}
            className="flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3.5 py-1.5 text-xs font-medium text-primary transition hover:bg-hover"
          >
            <FileUp className="h-3.5 w-3.5 text-accent-text" />
            Upload Syllabus
          </motion.button>
        </div>
        </div>
      </header>

      {/* Notification / Error Strip */}
      <AnimatePresence>
        {(globalError || statusNotice) && (
          <motion.div
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.18, ease: EASE_OUT }}
            className={`shrink-0 border-b border-border-subtle px-5 py-2 text-xs ${
              globalError ? "bg-rose-soft" : "bg-accent-soft"
            }`}
          >
            {globalError ? (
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
            ) : (
              <div className="flex items-center justify-between text-accent-text">
                <span>{statusNotice}</span>
                <button
                  type="button"
                  onClick={() => setStatusNotice(null)}
                  className="font-medium underline hover:opacity-80"
                >
                  Dismiss
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {/* View Mode Switcher Bar */}
      {graph && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border-subtle bg-surface/75 px-3 py-1.5 backdrop-blur-sm md:flex-wrap md:px-5 md:py-2">
          <div
            role="tablist"
            aria-label="Workspace view mode"
            className="flex max-w-full flex-nowrap items-center gap-1 overflow-x-auto rounded-xl border border-border-subtle bg-subtle p-0.5 text-xs [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:flex-wrap md:p-1"
          >
            {(
              [
                { id: "graph", label: "Graph View", shortLabel: "Graph", Icon: Network },
                { id: "split", label: "Split View", shortLabel: "Split", Icon: Columns2 },
                { id: "focus", label: "Focus Study", shortLabel: "Focus", Icon: BookOpenText },
                ...(graph.reference_filename
                  ? ([{ id: "past_paper", label: "Past Paper", shortLabel: "Past Paper", Icon: FileText }] as const)
                  : []),
              ] as ReadonlyArray<{
                id: WorkspaceViewMode;
                label: string;
                shortLabel: string;
                Icon: typeof Network;
              }>
            ).map(({ id, label, shortLabel, Icon }) => {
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
                  className={`relative flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors md:px-3 md:py-1.5 md:text-xs ${
                    active
                      ? "text-accent-text"
                      : "text-muted hover:text-primary"
                  }`}
                >
                  {active && (
                    <motion.span
                      layoutId="workspace-view-pill"
                      transition={SPRING_SNAPPY}
                      aria-hidden="true"
                      className="absolute inset-0 z-0 rounded-lg bg-surface ring-1 ring-accent-border shadow-xs"
                    />
                  )}
                  <Icon className="relative z-10 h-3.5 w-3.5 shrink-0" />
                  <span className="relative z-10 md:hidden">{shortLabel}</span>
                  <span className="relative z-10 hidden md:inline">{label}</span>
                </button>
              );
            })}
          </div>

          <div className="hidden min-w-0 items-center gap-2 text-xs text-muted md:flex">
            {lockedNode ? (
              <button
                type="button"
                onClick={() => {
                  if (viewMode === "graph") {
                    switchViewMode("focus");
                  }
                }}
                className="flex min-w-0 items-center gap-1.5 rounded-lg border border-accent-border bg-accent-soft px-2.5 py-1 text-accent-text transition hover:opacity-90"
                title={
                  viewMode === "graph"
                    ? "Resume locked topic in Focus Study"
                    : "Current locked topic"
                }
              >
                <Lock className="h-3 w-3 shrink-0" />
                <span className="max-w-[220px] truncate font-medium">
                  {lockedNode.name}
                </span>
                {viewMode === "graph" && nextResponse && (
                  <span className="shrink-0 text-[11px] opacity-80">· Resume</span>
                )}
              </button>
            ) : nextResponse?.question && viewMode === "graph" ? (
              <button
                type="button"
                onClick={() => switchViewMode("focus")}
                className="flex items-center gap-1.5 rounded-lg border border-border-subtle bg-subtle px-2.5 py-1 text-secondary transition hover:border-accent-border hover:text-primary"
              >
                <Sparkles className="h-3 w-3 text-accent-text" />
                <span className="max-w-[220px] truncate">
                  Active: {nextResponse.question.concept_name}
                </span>
                <span className="shrink-0 text-[11px] text-accent-text">· Resume</span>
              </button>
            ) : (
              <span className="hidden sm:inline">
                {viewMode === "past_paper"
                  ? "Exact questions & step-by-step solutions from your reference paper"
                  : viewMode === "focus"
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
      <main
        className={`relative isolate flex min-h-0 flex-1 flex-col overflow-hidden bg-canvas lg:flex-row ${
          graph && viewMode === "graph" && selectedNode ? "z-50 lg:z-auto" : ""
        }`}
      >
        {/* Focus-mode dimmed/paused ambient OrbitalCore watermark when graph or study view is active */}
        {graph && !loadingWorkspaces && !loadingGraph && !isWorkspaceSyncing && (
          <div className="pointer-events-none absolute bottom-5 right-5 z-0 hidden lg:block">
            <OrbitalCore size="sm" paused />
          </div>
        )}

        {/* Concept Graph Area — unmounted in Focus Study & Past Paper so React Flow never collapses to 0x0 */}
        {((viewMode !== "focus" && viewMode !== "past_paper") ||
          !graph ||
          isWorkspaceSyncing ||
          loadingWorkspaces ||
          loadingGraph) && (
          <div
            className={
              viewMode === "split" &&
              graph &&
              !loadingWorkspaces &&
              !loadingGraph &&
              !isWorkspaceSyncing
                ? "relative z-10 h-[42%] min-h-[220px] min-w-0 shrink-0 overflow-hidden lg:h-full lg:flex-1"
                : "relative z-10 h-full min-h-[320px] w-full min-w-0 flex-1 overflow-hidden"
            }
          >
            {loadingWorkspaces || loadingGraph ? (
              <OrbitalLoader
                variant="area"
                message="Mapping your topics..."
              />
            ) : isWorkspaceSyncing ? (
              <OrbitalLoader
                variant="area"
                message="Loading your topic map..."
              />
            ) : graph ? (
              <ConceptGraphCanvas
                key={`${graph.workspace_id}:${graph.nodes.length > 0 ? "ready" : "empty"}:${canvasMountVersion}`}
                graph={graph}
                masteryByNodeId={masteryByNodeId}
                rootGapTrace={rootGapTrace}
                selectedNodeId={selectedNodeId}
                direction={direction}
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
                    No Courses Yet
                  </h2>
                  <p className="text-sm text-muted">
                    Upload your syllabus or notes PDF to get a visual topic map,
                    simplified notes, and practice questions.
                  </p>
                </div>
                <motion.button
                  type="button"
                  whileTap={buttonTap}
                  whileHover={{ y: -1 }}
                  onClick={() => setUploadOpen(true)}
                  className="flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 text-sm font-semibold text-accent-fg shadow-sm transition hover:bg-accent-hover"
                >
                  <FileUp className="h-4 w-4" />
                  Upload Syllabus PDF
                </motion.button>
              </motion.div>
            )}
          </div>
        )}

        {/* Past Paper Solutions View */}
        {graph && viewMode === "past_paper" && graph.reference_filename && (
          <PastPaperView
            workspaceId={graph.workspace_id}
            referenceFilename={graph.reference_filename}
            onBackToGraph={() => switchViewMode("graph")}
            onUnauthorized={handleUnauthorized}
          />
        )}

        {/* Diagnostic Panel — kept mounted while diagnosticOpen so draft answers, locked_node_id, and current question stay preserved across view switches */}
        {graph && diagnosticOpen && (
          <div
            className={
              viewMode === "graph" || viewMode === "past_paper"
                ? "hidden"
                : viewMode === "focus"
                  ? "relative z-10 flex min-h-0 min-w-0 flex-1 overflow-hidden"
                  : "relative z-10 flex min-h-0 min-w-0 flex-1 overflow-hidden lg:h-full lg:w-[46%] lg:min-w-[380px] lg:max-w-[580px] lg:flex-none"
            }
          >
            <DiagnosticPanel
              isOpen={diagnosticOpen}
              viewMode={viewMode === "past_paper" ? "graph" : viewMode}
              enableCloudDrafts={Boolean(currentUser)}
              workspaceIngestStatus={graph.ingest_status}
              loadingNext={loadingNextQuestion}
              submitting={submittingAnswer}
              generatingFormat={generatingFormat}
              generatingMore={generatingMore}
              generatingNotes={Boolean(
                activeDiagnosticNode &&
                  prioritizingNodeIds.includes(activeDiagnosticNode.id)
              )}
              referenceFilename={graph.reference_filename}
              referenceStyleSummary={graph.reference_style_summary}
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
              onGenerateMore={(nodeId, fmt) => void handleGenerateMore(nodeId, fmt)}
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

        {/* Node Detail Drawer — solid opaque shell stays mounted across node switches with zero opacity animation */}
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
      <AccountSettingsModal
        isOpen={accountOpen}
        user={currentUser}
        workspaceCount={workspaces.length}
        onClose={() => setAccountOpen(false)}
        onDeleted={handleAccountDeleted}
        onUnauthorized={handleUnauthorized}
      />

      <UploadSyllabusModal
        isOpen={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onSuccess={handleUploadSuccess}
        onOpenWorkspace={handleOpenUploadedWorkspace}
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
