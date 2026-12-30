import type {
  DemoQuestionItem,
  NodeMasteryRead,
  RootGapStep,
  WorkspaceBKTSettings,
  WorkspaceGraphResponse,
} from "./api";

function normalizeText(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, " ");
}

function normalizeForKeywords(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[-_]+/g, " ")
    .replace(/[^a-z0-9\s]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const PHRASE_SYNONYMS: string[][] = [
  ["fifo", "first in first out"],
  ["lifo", "last in first out"],
];

const TOKEN_SYNONYMS: string[][] = [
  ["insert", "insertion", "inserting", "inserted", "add", "adding", "added", "enqueue", "enqueuing", "enqueued"],
  ["delete", "deletion", "deleting", "deleted", "remove", "removing", "removed", "dequeue", "dequeuing", "dequeued"],
  ["fixed", "limit", "limited", "static", "prior", "predefined"],
];

function tokensSynMatch(a: string, b: string): boolean {
  if (a === b) return true;
  const sa = stemToken(a);
  const sb = stemToken(b);
  if (sa === sb) return true;
  return TOKEN_SYNONYMS.some(
    (grp) => (grp.includes(a) || grp.includes(sa)) && (grp.includes(b) || grp.includes(sb))
  );
}

function formatList(items: string[]): string {
  if (items.length <= 1) return items[0] ?? "";
  if (items.length === 2) return `${items[0]} & ${items[1]}`;
  return `${items.slice(0, -1).join(", ")} & ${items[items.length - 1]}`;
}

function stemToken(token: string): string {
  if (token.length > 4 && token.endsWith("ies")) {
    return `${token.slice(0, -3)}y`;
  }
  if (
    token.length > 4 &&
    token.endsWith("es") &&
    ["s", "x", "z", "h"].includes(token[token.length - 3] ?? "")
  ) {
    return token.slice(0, -2);
  }
  if (token.length > 3 && token.endsWith("s") && !token.endsWith("ss")) {
    return token.slice(0, -1);
  }
  return token;
}

export interface GuestGradeResult {
  isCorrect: boolean;
  gradingStatus: "correct" | "partial" | "incorrect";
  scorePercent: number;
  feedbackNote: string | null;
  matchedKeywords: string[];
  missingKeywords: string[];
}

/** Grade a guest preview response purely in memory with synonym & keyword flexibility. */
export function gradeGuestAnswerDetailed(
  question: DemoQuestionItem,
  userAnswer: string
): GuestGradeResult {
  const normalizedUser = normalizeText(userAnswer);
  const keywords = (question.required_keywords ?? [])
    .map((k) => k.trim())
    .filter(Boolean);

  if (!normalizedUser) {
    return {
      isCorrect: false,
      gradingStatus: "incorrect",
      scorePercent: 0,
      feedbackNote: "0% — No answer provided.",
      matchedKeywords: [],
      missingKeywords: keywords,
    };
  }

  const normalizedCorrect = normalizeText(question.correct_answer);
  if (question.question_type === "mcq") {
    let ok = normalizedUser === normalizedCorrect;
    if (!ok && normalizedUser.length === 1 && normalizedUser >= "a" && normalizedUser <= "z") {
      const idx = normalizedUser.charCodeAt(0) - "a".charCodeAt(0);
      if (idx >= 0 && idx < question.options.length) {
        ok = normalizeText(question.options[idx]) === normalizedCorrect;
      }
    }
    return {
      isCorrect: ok,
      gradingStatus: ok ? "correct" : "incorrect",
      scorePercent: ok ? 100 : 0,
      feedbackNote: null,
      matchedKeywords: [],
      missingKeywords: [],
    };
  }

  const normAnswer = normalizeForKeywords(userAnswer);
  const accepted = (question.accepted_answers ?? []).map(normalizeForKeywords);
  accepted.push(normalizeForKeywords(question.correct_answer));
  if (normAnswer && accepted.includes(normAnswer)) {
    return {
      isCorrect: true,
      gradingStatus: "correct",
      scorePercent: 100,
      feedbackNote: keywords.length > 0 ? `100% — Nailed ${formatList(keywords)}` : "100% — Exact match",
      matchedKeywords: keywords,
      missingKeywords: [],
    };
  }

  if (keywords.length > 0) {
    const answerTokens = normAnswer.split(" ").filter(Boolean);
    const matched: string[] = [];
    const missing: string[] = [];

    for (const kw of keywords) {
      const normKw = normalizeForKeywords(kw);
      const variants = new Set<string>([normKw]);
      for (const grp of PHRASE_SYNONYMS) {
        if (grp.includes(normKw)) {
          grp.forEach((alt) => variants.add(alt));
        }
      }
      let found = false;
      for (const variant of variants) {
        if (variant && normAnswer.includes(variant)) {
          found = true;
          break;
        }
        const kwTokens = variant.split(" ").filter(Boolean);
        if (
          kwTokens.length > 0 &&
          kwTokens.every((kt) => answerTokens.some((at) => tokensSynMatch(kt, at)))
        ) {
          found = true;
          break;
        }
      }
      if (found) {
        matched.push(kw);
      } else {
        missing.push(kw);
      }
    }
    const ratio = matched.length / keywords.length;
    const passRatio = question.question_type === "short_answer" ? 0.6 : 0.55;
    const scorePercent = Math.round(ratio * 100);
    const gradingStatus =
      ratio >= passRatio ? "correct" : ratio >= 0.4 ? "partial" : "incorrect";
    const parts: string[] = [];
    if (matched.length > 0) parts.push(`Nailed ${formatList(matched)}`);
    if (missing.length > 0) parts.push(`missed ${formatList(missing)}`);
    return {
      isCorrect: ratio >= passRatio,
      gradingStatus,
      scorePercent,
      feedbackNote: `${scorePercent}%${parts.length > 0 ? ` — ${parts.join("; ")}` : ""}`,
      matchedKeywords: matched,
      missingKeywords: missing,
    };
  }

  const exactAccepted = (question.accepted_answers ?? []).map(normalizeText);
  if (!exactAccepted.includes(normalizedCorrect)) {
    exactAccepted.push(normalizedCorrect);
  }
  const ok = exactAccepted.includes(normalizedUser);
  return {
    isCorrect: ok,
    gradingStatus: ok ? "correct" : "incorrect",
    scorePercent: ok ? 100 : 0,
    feedbackNote: ok ? "100% — Exact match" : "0% — Did not match expected answer",
    matchedKeywords: [],
    missingKeywords: [],
  };
}

/** Boolean wrapper for guest preview grading. */
export function gradeGuestAnswer(
  question: DemoQuestionItem,
  userAnswer: string
): boolean {
  return gradeGuestAnswerDetailed(question, userAnswer).isCorrect;
}

/** Compute one BKT posterior + learning-transition update using workspace settings. */
export function computeGuestBktUpdate(
  priorPMastery: number,
  isCorrect: boolean,
  settings: WorkspaceBKTSettings
): number {
  const pKnown = Math.min(1, Math.max(0, priorPMastery));
  const numerator = isCorrect
    ? pKnown * (1 - settings.p_slip)
    : pKnown * settings.p_slip;
  const denominator = isCorrect
    ? numerator + (1 - pKnown) * settings.p_guess
    : numerator + (1 - pKnown) * (1 - settings.p_guess);

  const posterior = denominator <= 0 ? pKnown : numerator / denominator;
  const updated = posterior + (1 - posterior) * settings.p_transit;
  return Math.min(1, Math.max(0, updated));
}

/**
 * Walk incoming prerequisite edges backward from failedNodeId to isolate the
 * deepest unmastered root gap using the workspace's configured mastery_threshold.
 */
export function computeGuestRootGapTrace(
  graph: WorkspaceGraphResponse,
  failedNodeId: string,
  masteryByNodeId: Map<string, NodeMasteryRead>
): { rootGap: RootGapStep | null; trace: RootGapStep[] } {
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const startNode = nodeById.get(failedNodeId);
  if (!startNode) {
    return { rootGap: null, trace: [] };
  }

  const incomingByTarget = new Map<
    string,
    Array<{ sourceNodeId: string; weight: number }>
  >();
  for (const edge of graph.edges) {
    const existing = incomingByTarget.get(edge.target_node_id) ?? [];
    existing.push({ sourceNodeId: edge.source_node_id, weight: edge.weight });
    incomingByTarget.set(edge.target_node_id, existing);
  }

  const masteryOf = (nodeId: string): number =>
    masteryByNodeId.get(nodeId)?.p_mastery ?? graph.settings.p_init;

  const walk = (
    currentId: string,
    depth: number,
    edgeWeight: number | null,
    visited: Set<string>
  ): RootGapStep[] => {
    const node = nodeById.get(currentId);
    if (!node) {
      return [];
    }
    const step: RootGapStep = {
      node_id: node.id,
      concept_key: node.concept_key,
      name: node.name,
      p_mastery: masteryOf(node.id),
      mastery_threshold: graph.settings.mastery_threshold,
      depth,
      edge_weight: edgeWeight,
    };

    const incoming = (incomingByTarget.get(currentId) ?? [])
      .filter((item) => !visited.has(item.sourceNodeId) && nodeById.has(item.sourceNodeId))
      .map((item) => ({
        ...item,
        pMastery: masteryOf(item.sourceNodeId),
        conceptKey: nodeById.get(item.sourceNodeId)!.concept_key,
      }))
      .filter((item) => item.pMastery < graph.settings.mastery_threshold)
      .sort((a, b) => {
        if (b.weight !== a.weight) {
          return b.weight - a.weight;
        }
        if (a.pMastery !== b.pMastery) {
          return a.pMastery - b.pMastery;
        }
        return a.conceptKey.localeCompare(b.conceptKey);
      });

    if (incoming.length === 0) {
      return [step];
    }

    let bestSubpath: RootGapStep[] = [];
    for (const prereq of incoming) {
      const nextVisited = new Set(visited);
      nextVisited.add(prereq.sourceNodeId);
      const subpath = walk(prereq.sourceNodeId, depth + 1, prereq.weight, nextVisited);
      if (subpath.length > bestSubpath.length) {
        bestSubpath = subpath;
      }
    }

    return [step, ...bestSubpath];
  };

  const trace = walk(failedNodeId, 0, null, new Set([failedNodeId]));
  return {
    rootGap: trace.length > 0 ? trace[trace.length - 1] : null,
    trace,
  };
}
