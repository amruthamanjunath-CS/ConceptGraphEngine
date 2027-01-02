"""Bayesian Knowledge Tracing (BKT), keyword-first grading, remediation queue, and topic-locked diagnostics."""

import asyncio
from dataclasses import dataclass
from difflib import SequenceMatcher
import logging
import re
import time
from typing import Any
from uuid import UUID

from fastapi import BackgroundTasks
import networkx as nx
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.database import get_session_factory
from app.core.llm import LLMProvider
from app.models.answer_draft import AnswerDraft
from app.models.base import utc_now
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.prerequisite_edge import PrerequisiteEdge
from app.models.user_mastery import UserMastery
from app.models.workspace import Workspace
from app.schemas.diagnostic import (
    AnswerDraftDeleteResponse,
    AnswerDraftResponse,
    DiagnosticNextRequest,
    DiagnosticNextResponse,
    DiagnosticQuestionPublic,
    DiagnosticSubmitRequest,
    DiagnosticSubmitResponse,
    GeneratedQuestionPayload,
    GradingStatus,
    RootGapStep,
    SemanticKeywordCheckPayload,
)
from app.schemas.workspace import WorkspaceBKTSettings
from app.services.graph_builder import WorkspaceNotFoundError, resolve_workspace_bkt_settings
from app.services.study_pack import (
    fetch_workspace_question_stems,
    format_do_not_repeat_stems,
    format_source_chunks_for_prompt,
    is_duplicate_question_stem,
    resolve_scoped_chunks_for_node,
)

GENERATE_QUESTION_PROMPT_NAME = "generate_question"
GENERATE_REMEDIATION_PROMPT_NAME = "generate_remediation_question"
CHECK_SEMANTIC_KEYWORDS_PROMPT_NAME = "check_semantic_keywords"

logger = logging.getLogger(__name__)
_active_prefetch_keys: set[tuple[UUID, UUID, str, str]] = set()
_active_remediation_keys: set[tuple[UUID, UUID, str, str]] = set()

_PUNCT_CLEAN_RE = re.compile(r"[^a-z0-9\s]+")
_DEFAULT_FUZZY_THRESHOLD = 0.82
_DEFAULT_SHORT_PASS_RATIO = 0.6
_DEFAULT_LONG_PASS_RATIO = 0.55
_DEFAULT_APPLIED_PASS_RATIO = 0.55
_DEFAULT_SEMANTIC_CHECK_MIN_RATIO = 0.35
_DEFAULT_PARTIAL_CREDIT_MIN_RATIO = 0.40

# Common CS synonym equivalence groups (normalized lowercase, hyphens turned into spaces)
_PHRASE_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"fifo", "first in first out"}),
    frozenset({"lifo", "last in first out"}),
)
_TOKEN_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"insert", "insertion", "inserting", "inserted", "add", "adding", "added", "enqueue", "enqueuing", "enqueued"}),
    frozenset({"delete", "deletion", "deleting", "deleted", "remove", "removing", "removed", "dequeue", "dequeuing", "dequeued"}),
    frozenset({"fixed", "limit", "limited", "static", "prior", "predefined"}),
)
_GENERIC_STOP_KEYWORDS: frozenset[str] = frozenset(
    {"add", "added", "remove", "removed", "use", "used", "using", "call", "called", "store", "stored", "given", "value", "element"}
)

_TOKEN_TO_SYNONYMS: dict[str, frozenset[str]] = {}
for _group in _TOKEN_SYNONYM_GROUPS:
    for _term in _group:
        _TOKEN_TO_SYNONYMS[_term] = _group


@dataclass(frozen=True)
class GradeResult:
    """Detailed keyword-first + optional semantic grading outcome with partial credit."""

    is_correct: bool
    grading_status: GradingStatus
    score_percent: int
    matched_keywords: list[str]
    missing_keywords: list[str]
    feedback_note: str | None = None


class DiagnosticNodeNotFoundError(Exception):
    """Raised when a target or failed concept node does not exist in the workspace."""


class DiagnosticQuestionNotFoundError(Exception):
    """Raised when a submitted diagnostic question ID does not exist in the workspace."""


class DiagnosticQuestionOwnershipError(Exception):
    """Raised when a user submits an answer to another user's diagnostic question."""


class DiagnosticQuestionAlreadyAnsweredError(Exception):
    """Raised when a learner attempts to submit an already-graded diagnostic question."""


class AnswerDraftTooLongError(Exception):
    """Raised when a draft exceeds Settings.max_answer_draft_chars."""


def is_remediation_pending(
    workspace_id: UUID,
    node_id: UUID,
    user_id: str,
    question_type: str,
) -> bool:
    """Return True if a background remediation question is currently generating."""
    return (workspace_id, node_id, user_id, question_type) in _active_remediation_keys


def update_bkt_mastery(
    prior_p_mastery: float,
    is_correct: bool,
    bkt: WorkspaceBKTSettings,
) -> float:
    """Compute one Bayesian Knowledge Tracing posterior + learning-transition update."""
    p_known = min(1.0, max(0.0, prior_p_mastery))

    if is_correct:
        numerator = p_known * (1.0 - bkt.p_slip)
        denominator = numerator + (1.0 - p_known) * bkt.p_guess
    else:
        numerator = p_known * bkt.p_slip
        denominator = numerator + (1.0 - p_known) * (1.0 - bkt.p_guess)

    posterior = p_known if denominator <= 0.0 else numerator / denominator
    updated = posterior + (1.0 - posterior) * bkt.p_transit
    return min(1.0, max(0.0, updated))


def build_workspace_dag(
    nodes: list[ConceptNode],
    edges: list[PrerequisiteEdge],
) -> tuple[nx.DiGraph, dict[str, ConceptNode], dict[UUID, ConceptNode]]:
    """Build a NetworkX DiGraph of workspace concepts keyed by concept_key."""
    node_by_id = {node.id: node for node in nodes}
    node_by_key = {node.concept_key: node for node in nodes}

    dag = nx.DiGraph()
    for node in nodes:
        dag.add_node(node.concept_key, node_id=node.id, name=node.name)

    for edge in edges:
        src = node_by_id.get(edge.source_node_id)
        tgt = node_by_id.get(edge.target_node_id)
        if src is not None and tgt is not None:
            dag.add_edge(src.concept_key, tgt.concept_key, weight=edge.weight)

    return dag, node_by_key, node_by_id


def find_root_knowledge_gap(
    dag: nx.DiGraph,
    node_by_key: dict[str, ConceptNode],
    failed_node_key: str,
    mastery_by_key: dict[str, float],
    bkt: WorkspaceBKTSettings,
) -> tuple[RootGapStep, list[RootGapStep]]:
    """Walk incoming prerequisites backward to isolate the deepest unmastered root gap."""

    def _step_for(key: str, depth: int, edge_weight: float | None) -> RootGapStep:
        node = node_by_key[key]
        return RootGapStep(
            node_id=node.id,
            concept_key=key,
            name=node.name,
            p_mastery=mastery_by_key.get(key, bkt.p_init),
            mastery_threshold=bkt.mastery_threshold,
            depth=depth,
            edge_weight=edge_weight,
        )

    def _walk(
        current_key: str,
        depth: int,
        incoming_weight: float | None,
        visited: frozenset[str],
    ) -> list[RootGapStep]:
        current_step = _step_for(current_key, depth, incoming_weight)
        best_path: list[RootGapStep] = [current_step]

        unmastered_prereqs: list[tuple[str, float, float]] = []
        for prereq_key, _, edge_data in dag.in_edges(current_key, data=True):
            if prereq_key in visited:
                continue
            prereq_mastery = mastery_by_key.get(prereq_key, bkt.p_init)
            if prereq_mastery < bkt.mastery_threshold:
                unmastered_prereqs.append(
                    (prereq_key, float(edge_data.get("weight", 0.0)), prereq_mastery)
                )

        if not unmastered_prereqs:
            return best_path

        # Deterministic priority: strongest prerequisite edge first, then lowest mastery.
        unmastered_prereqs.sort(key=lambda item: (-item[1], item[2], item[0]))

        best_subpath: list[RootGapStep] | None = None
        for prereq_key, weight, _ in unmastered_prereqs:
            subpath = _walk(
                current_key=prereq_key,
                depth=depth + 1,
                incoming_weight=weight,
                visited=visited | {prereq_key},
            )
            if best_subpath is None or len(subpath) > len(best_subpath):
                best_subpath = subpath

        if best_subpath is None:
            return best_path
        return [current_step, *best_subpath]

    trace = _walk(
        current_key=failed_node_key,
        depth=0,
        incoming_weight=None,
        visited=frozenset({failed_node_key}),
    )
    return trace[-1], trace


def _normalize_text(value: str) -> str:
    """Normalize whitespace and case for deterministic answer grading."""
    return " ".join(value.strip().casefold().split())


def _normalize_for_keywords(value: str) -> str:
    """Strip hyphens/punctuation, normalize case and whitespace (no grammar penalty)."""
    lowered = value.strip().casefold().replace("-", " ").replace("_", " ")
    cleaned = _PUNCT_CLEAN_RE.sub(" ", lowered)
    return " ".join(cleaned.split())


def _canonical_synonym_key(normalized_kw: str) -> str:
    """Map equivalent acronym/expansion pairs to a single dedup key."""
    for group in _PHRASE_SYNONYM_GROUPS:
        if normalized_kw in group:
            return min(group)
    return normalized_kw


def deduplicate_required_keywords(raw_keywords: list[str]) -> list[str]:
    """Remove duplicate acronym/expansion pairs and generic filler verbs from required_keywords."""
    cleaned: list[str] = []
    seen_canonical: set[str] = set()
    for raw in raw_keywords:
        stripped = raw.strip()
        if not stripped:
            continue
        norm = _normalize_for_keywords(stripped)
        if not norm:
            continue
        if len(norm.split()) == 1 and norm in _GENERIC_STOP_KEYWORDS:
            continue
        canon = _canonical_synonym_key(norm)
        if canon in seen_canonical:
            continue
        seen_canonical.add(canon)
        cleaned.append(stripped)
    return cleaned


def _stem_token(token: str) -> str:
    """Apply lightweight plural/suffix normalization for flexible keyword matching."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("es") and token[-3] in {"s", "x", "z", "h"}:
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens_synonym_match(target_token: str, candidate_token: str) -> bool:
    group = _TOKEN_TO_SYNONYMS.get(target_token)
    if group is not None and candidate_token in group:
        return True
    stemmed_target = _stem_token(target_token)
    stemmed_cand = _stem_token(candidate_token)
    stem_group = _TOKEN_TO_SYNONYMS.get(stemmed_target)
    return stem_group is not None and (candidate_token in stem_group or stemmed_cand in stem_group)


def _token_matches(target_token: str, candidate_token: str, fuzzy_threshold: float) -> bool:
    if target_token == candidate_token:
        return True
    if _tokens_synonym_match(target_token, candidate_token):
        return True
    stemmed_target = _stem_token(target_token)
    stemmed_cand = _stem_token(candidate_token)
    if stemmed_target == stemmed_cand:
        return True
    # Only apply fuzzy matching on tokens with length >= 4 to avoid false positives on short terms
    if len(stemmed_target) >= 4 and len(stemmed_cand) >= 4:
        return SequenceMatcher(None, stemmed_target, stemmed_cand).ratio() >= fuzzy_threshold
    return False


def _keyword_present(keyword: str, normalized_answer: str, answer_tokens: list[str], fuzzy_threshold: float) -> bool:
    norm_kw = _normalize_for_keywords(keyword)
    if not norm_kw:
        return False

    # Phrase-level synonym equivalence (e.g., FIFO <-> First-In First-Out)
    variants = {norm_kw}
    for group in _PHRASE_SYNONYM_GROUPS:
        if norm_kw in group:
            variants.update(group)
        else:
            # Handle keywords containing the acronym/expansion, e.g. "FIFO order"
            for term in group:
                if term in norm_kw.split() or (len(term.split()) > 1 and term in norm_kw):
                    for alt in group:
                        variants.add(norm_kw.replace(term, alt))

    for variant in variants:
        if variant in normalized_answer:
            return True
        kw_tokens = variant.split()
        if not kw_tokens or not answer_tokens:
            continue
        if len(kw_tokens) == 1:
            target = kw_tokens[0]
            if any(_token_matches(target, tok, fuzzy_threshold) for tok in answer_tokens):
                return True
            continue
        window_size = len(kw_tokens)
        if len(answer_tokens) >= window_size:
            for i in range(len(answer_tokens) - window_size + 1):
                window = " ".join(answer_tokens[i : i + window_size])
                if SequenceMatcher(None, variant, window).ratio() >= fuzzy_threshold:
                    return True
        if all(
            any(_token_matches(kw_tok, ans_tok, fuzzy_threshold) for ans_tok in answer_tokens)
            for kw_tok in kw_tokens
        ):
            return True
    return False


def _format_keyword_list(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} & {items[1]}"
    return ", ".join(items[:-1]) + f" & {items[-1]}"


def _build_grade_outcome(
    score_percent: int,
    ratio: float,
    pass_ratio: float,
    partial_min_ratio: float,
    matched: list[str],
    missing: list[str],
    semantic_note: str | None = None,
) -> GradeResult:
    score_clamped = max(0, min(100, int(score_percent)))
    if ratio >= pass_ratio:
        status: GradingStatus = "correct"
        is_correct = True
    elif ratio >= partial_min_ratio:
        status = "partial"
        is_correct = False
    else:
        status = "incorrect"
        is_correct = False

    parts: list[str] = []
    if matched:
        parts.append(f"Nailed {_format_keyword_list(matched)}")
    if missing:
        parts.append(f"missed {_format_keyword_list(missing)}")
    if parts:
        feedback = f"{score_clamped}% — " + "; ".join(parts)
    else:
        feedback = f"{score_clamped}%"
    if semantic_note:
        feedback = f"{feedback} ({semantic_note})"

    return GradeResult(
        is_correct=is_correct,
        grading_status=status,
        score_percent=score_clamped,
        matched_keywords=matched,
        missing_keywords=missing,
        feedback_note=feedback,
    )


def _pass_ratio_for_type(question_type: str, settings: Settings | None) -> float:
    if question_type == "short_answer":
        return settings.short_answer_keyword_pass_ratio if settings else _DEFAULT_SHORT_PASS_RATIO
    if question_type == "long_answer":
        return settings.long_answer_keyword_pass_ratio if settings else _DEFAULT_LONG_PASS_RATIO
    if question_type == "applied":
        return settings.applied_keyword_pass_ratio if settings else _DEFAULT_APPLIED_PASS_RATIO
    return _DEFAULT_SHORT_PASS_RATIO


def grade_answer_detailed(
    question: DiagnosticQuestion,
    user_answer: str,
    settings: Settings | None = None,
) -> GradeResult:
    """Grade answers with synonym + keyword flexibility and return partial-credit score_percent."""
    normalized_user = _normalize_text(user_answer)
    raw_keywords = [kw.strip() for kw in (question.required_keywords or []) if kw.strip()]
    keywords = deduplicate_required_keywords(raw_keywords) or raw_keywords

    if not normalized_user:
        return GradeResult(
            is_correct=False,
            grading_status="incorrect",
            score_percent=0,
            matched_keywords=[],
            missing_keywords=list(keywords),
            feedback_note="0% — No answer provided.",
        )

    normalized_correct = _normalize_text(question.correct_answer)
    if question.question_type == "mcq":
        is_match = normalized_user == normalized_correct
        if not is_match and len(normalized_user) == 1 and "a" <= normalized_user <= "z":
            idx = ord(normalized_user) - ord("a")
            if 0 <= idx < len(question.options):
                is_match = _normalize_text(question.options[idx]) == normalized_correct
        return GradeResult(
            is_correct=is_match,
            grading_status="correct" if is_match else "incorrect",
            score_percent=100 if is_match else 0,
            matched_keywords=[],
            missing_keywords=[],
            feedback_note=None,
        )

    accepted_norm = {
        _normalize_for_keywords(ans) for ans in (question.accepted_answers or []) if ans.strip()
    }
    accepted_norm.add(_normalize_for_keywords(question.correct_answer))
    norm_kw_answer = _normalize_for_keywords(user_answer)
    if norm_kw_answer and norm_kw_answer in accepted_norm:
        return GradeResult(
            is_correct=True,
            grading_status="correct",
            score_percent=100,
            matched_keywords=list(keywords),
            missing_keywords=[],
            feedback_note=(
                f"100% — Nailed {_format_keyword_list(keywords)}" if keywords else "100% — Exact match"
            ),
        )

    if keywords:
        fuzzy_threshold = (
            settings.keyword_fuzzy_match_threshold if settings else _DEFAULT_FUZZY_THRESHOLD
        )
        partial_min_ratio = (
            settings.partial_credit_min_ratio if settings else _DEFAULT_PARTIAL_CREDIT_MIN_RATIO
        )
        answer_tokens = norm_kw_answer.split()
        matched: list[str] = []
        missing: list[str] = []
        for kw in keywords:
            if _keyword_present(kw, norm_kw_answer, answer_tokens, fuzzy_threshold):
                matched.append(kw)
            else:
                missing.append(kw)

        ratio = len(matched) / len(keywords)
        pass_ratio = _pass_ratio_for_type(question.question_type, settings)
        score_pct = round(ratio * 100)
        return _build_grade_outcome(
            score_percent=score_pct,
            ratio=ratio,
            pass_ratio=pass_ratio,
            partial_min_ratio=partial_min_ratio,
            matched=matched,
            missing=missing,
        )

    # Fallback when no required_keywords exist on legacy questions
    exact_accepted = [_normalize_text(ans) for ans in (question.accepted_answers or [])]
    if normalized_correct not in exact_accepted:
        exact_accepted.append(normalized_correct)
    is_match = normalized_user in exact_accepted
    return GradeResult(
        is_correct=is_match,
        grading_status="correct" if is_match else "incorrect",
        score_percent=100 if is_match else 0,
        matched_keywords=[],
        missing_keywords=[],
        feedback_note="100% — Exact match" if is_match else "0% — Did not match expected answer",
    )


async def grade_answer_with_semantic_check(
    question: DiagnosticQuestion,
    user_answer: str,
    settings: Settings | None = None,
    llm_provider: LLMProvider | None = None,
) -> GradeResult:
    """Run deterministic synonym/keyword grading, plus a fast semantic check on borderline missing keywords."""
    base = grade_answer_detailed(question, user_answer, settings=settings)
    if question.question_type == "mcq" or llm_provider is None or not base.missing_keywords:
        return base

    total_keywords = len(base.matched_keywords) + len(base.missing_keywords)
    if total_keywords == 0:
        return base

    pass_ratio = _pass_ratio_for_type(question.question_type, settings)
    min_ratio = (
        settings.semantic_check_min_ratio if settings else _DEFAULT_SEMANTIC_CHECK_MIN_RATIO
    )
    partial_min_ratio = (
        settings.partial_credit_min_ratio if settings else _DEFAULT_PARTIAL_CREDIT_MIN_RATIO
    )
    base_ratio = len(base.matched_keywords) / total_keywords
    if not (min_ratio <= base_ratio < pass_ratio):
        return base

    try:
        semantic = await llm_provider.generate_structured(
            prompt_name=CHECK_SEMANTIC_KEYWORDS_PROMPT_NAME,
            context={
                "question_text": question.question_text,
                "model_answer": question.model_answer or question.correct_answer,
                "user_answer": user_answer.strip(),
                "missing_keywords": "\n".join(f"- {kw}" for kw in base.missing_keywords),
            },
            response_model=SemanticKeywordCheckPayload,
            thinking_budget=settings.gemini_diagnostic_thinking_budget if settings else 0,
        )
    except Exception as exc:
        logger.warning("Borderline semantic keyword check skipped due to error: %s", exc)
        return base

    if not semantic.matched_missing_keywords:
        return base

    missing_lookup = {kw.casefold(): kw for kw in base.missing_keywords}
    newly_matched: list[str] = []
    seen_new: set[str] = set()
    for candidate in semantic.matched_missing_keywords:
        canonical = missing_lookup.get(candidate.strip().casefold())
        if canonical and canonical.casefold() not in seen_new:
            seen_new.add(canonical.casefold())
            newly_matched.append(canonical)

    if not newly_matched:
        return base

    updated_matched = [*base.matched_keywords, *newly_matched]
    updated_missing = [kw for kw in base.missing_keywords if kw.casefold() not in seen_new]
    updated_ratio = len(updated_matched) / total_keywords
    return _build_grade_outcome(
        score_percent=round(updated_ratio * 100),
        ratio=updated_ratio,
        pass_ratio=pass_ratio,
        partial_min_ratio=partial_min_ratio,
        matched=updated_matched,
        missing=updated_missing,
        semantic_note=semantic.note,
    )


def grade_answer(
    question: DiagnosticQuestion,
    user_answer: str,
    settings: Settings | None = None,
) -> bool:
    """Boolean wrapper around grade_answer_detailed."""
    return grade_answer_detailed(question, user_answer, settings=settings).is_correct


async def _load_workspace_with_graph(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID | None = None,
) -> Workspace:
    """Load a Workspace with its settings, concept nodes (and chunks), and prerequisite edges."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
            selectinload(Workspace.source_chunks),
        )
    )
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    result = await session.execute(stmt)
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    return workspace


async def _load_user_mastery_map(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: str,
    nodes: list[ConceptNode],
    bkt: WorkspaceBKTSettings,
) -> tuple[dict[str, float], dict[UUID, UserMastery]]:
    """Return concept_key -> p_mastery map and node_id -> UserMastery ORM records."""
    stmt = select(UserMastery).where(
        UserMastery.workspace_id == workspace_id,
        UserMastery.user_id == user_id,
    )
    result = await session.execute(stmt)
    records = list(result.scalars().all())
    record_by_node_id = {record.node_id: record for record in records}

    mastery_by_key: dict[str, float] = {}
    for node in nodes:
        record = record_by_node_id.get(node.id)
        mastery_by_key[node.concept_key] = record.p_mastery if record is not None else bkt.p_init

    return mastery_by_key, record_by_node_id


def _select_target_node(
    dag: nx.DiGraph,
    node_by_id: dict[UUID, ConceptNode],
    node_by_key: dict[str, ConceptNode],
    mastery_by_key: dict[str, float],
    bkt: WorkspaceBKTSettings,
    request: DiagnosticNextRequest,
) -> tuple[ConceptNode | None, str, str]:
    """Select the next target ConceptNode and return (node, selection_reason, root_gap_context)."""
    # Strict topic lock takes absolute precedence over mastery thresholds or root-gap redirects
    if request.locked_node_id is not None:
        locked = node_by_id.get(request.locked_node_id)
        if locked is None:
            raise DiagnosticNodeNotFoundError(
                f"Locked node {request.locked_node_id} not found in workspace."
            )
        return locked, "topic_locked", "Focused practice locked on this concept."

    if request.target_node_id is not None:
        explicit = node_by_id.get(request.target_node_id)
        if explicit is None:
            raise DiagnosticNodeNotFoundError(
                f"Target node {request.target_node_id} not found in workspace."
            )
        return explicit, "explicit_target", "Direct diagnostic check requested for this concept."

    if request.failed_node_id is not None:
        failed = node_by_id.get(request.failed_node_id)
        if failed is None:
            raise DiagnosticNodeNotFoundError(
                f"Failed node {request.failed_node_id} not found in workspace."
            )
        root_gap, _ = find_root_knowledge_gap(
            dag=dag,
            node_by_key=node_by_key,
            failed_node_key=failed.concept_key,
            mastery_by_key=mastery_by_key,
            bkt=bkt,
        )
        root_node = node_by_id[root_gap.node_id]
        if root_node.id == failed.id:
            context = (
                f"Learner answered '{failed.name}' ({failed.concept_key}) incorrectly; "
                "all prerequisites are already mastered, so reinforce this concept directly."
            )
        else:
            context = (
                f"Learner answered dependent concept '{failed.name}' ({failed.concept_key}) "
                f"incorrectly; '{root_node.name}' was isolated as the deepest unmastered "
                "prerequisite root gap."
            )
        return root_node, "root_gap_drilldown", context

    topo_keys = list(nx.topological_sort(dag))
    unmastered = [
        key for key in topo_keys if mastery_by_key.get(key, bkt.p_init) < bkt.mastery_threshold
    ]
    if not unmastered:
        return None, "all_concepts_mastered", ""

    # Prefer the earliest unmastered concept whose direct prerequisites are all mastered.
    for key in unmastered:
        prereq_keys = list(dag.predecessors(key))
        if all(mastery_by_key.get(pk, bkt.p_init) >= bkt.mastery_threshold for pk in prereq_keys):
            return (
                node_by_key[key],
                "topological_frontier",
                "Check mastery of the next ready concept in prerequisite order.",
            )

    first_key = unmastered[0]
    return (
        node_by_key[first_key],
        "earliest_unmastered",
        "Check mastery of the earliest unmastered concept in the prerequisite DAG.",
    )


def _build_question_prompt_context(
    dag: nx.DiGraph,
    node_by_key: dict[str, ConceptNode],
    target_node: ConceptNode,
    target_q_type: str,
    root_gap_context: str,
    settings: Settings,
    fallback_chunks: list | None = None,
    difficulty_level: str | None = None,
    reference_style_summary: str | None = None,
    do_not_repeat_stems: list[str] | None = None,
) -> dict[str, Any]:
    """Build the prompt template context for generating a concept diagnostic question."""
    prereq_keys = sorted(dag.predecessors(target_node.concept_key))
    if prereq_keys:
        prereq_lines = [
            f"- {node_by_key[pk].name} ({pk}): {node_by_key[pk].description or 'No description'}"
            for pk in prereq_keys
        ]
        prerequisite_context = "\n".join(prereq_lines)
    else:
        prerequisite_context = "None (foundational root concept)."

    chunks = resolve_scoped_chunks_for_node(target_node, list(fallback_chunks or []))
    resolved_level = (difficulty_level or settings.default_difficulty_level or "auto").strip().lower()
    return {
        "concept_key": target_node.concept_key,
        "concept_name": target_node.name,
        "concept_description": target_node.description or "No additional description.",
        "prerequisite_context": prerequisite_context,
        "target_question_type": target_q_type,
        "mcq_option_count": settings.default_mcq_options_count,
        "difficulty_level": resolved_level,
        "reference_style_summary": (reference_style_summary or "").strip() or "None provided.",
        "do_not_repeat": format_do_not_repeat_stems(
            do_not_repeat_stems or [],
            settings.max_existing_questions_for_dedup,
        ),
        "root_gap_context": root_gap_context,
        "source_chunks_text": format_source_chunks_for_prompt(chunks),
    }


async def _fetch_unanswered_questions(
    session: AsyncSession,
    workspace_id: UUID,
    node_id: UUID,
    user_id: str,
    question_type: str,
    limit: int,
) -> list[DiagnosticQuestion]:
    """Return up to `limit` oldest unanswered DiagnosticQuestion rows for a target node."""
    stmt = (
        select(DiagnosticQuestion)
        .where(
            DiagnosticQuestion.workspace_id == workspace_id,
            DiagnosticQuestion.node_id == node_id,
            DiagnosticQuestion.user_id == user_id,
            DiagnosticQuestion.question_type == question_type,
            DiagnosticQuestion.is_answered.is_(False),
        )
        .order_by(DiagnosticQuestion.created_at.asc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def _count_questions_for_node_format(
    session: AsyncSession,
    workspace_id: UUID,
    node_id: UUID,
    user_id: str,
    question_type: str,
) -> tuple[int, int]:
    """Return (unseen_count, total_count) for (workspace, node, user, question_type)."""
    total = int(
        (
            await session.execute(
                select(func.count(DiagnosticQuestion.id)).where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id,
                    DiagnosticQuestion.question_type == question_type,
                )
            )
        ).scalar_one()
    )
    unseen = int(
        (
            await session.execute(
                select(func.count(DiagnosticQuestion.id)).where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id,
                    DiagnosticQuestion.question_type == question_type,
                    DiagnosticQuestion.is_answered.is_(False),
                )
            )
        ).scalar_one()
    )
    return unseen, total


async def _clone_questions_for_repeat(
    session: AsyncSession,
    workspace_id: UUID,
    node_id: UUID,
    user_id: str,
    question_type: str,
) -> list[DiagnosticQuestion]:
    """Clone distinct answered questions into fresh unseen rows (origin='repeat') to avoid 409."""
    existing = list(
        (
            await session.execute(
                select(DiagnosticQuestion)
                .where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id,
                    DiagnosticQuestion.question_type == question_type,
                    DiagnosticQuestion.origin != "repeat",
                )
                .order_by(DiagnosticQuestion.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    if not existing:
        existing = list(
            (
                await session.execute(
                    select(DiagnosticQuestion)
                    .where(
                        DiagnosticQuestion.workspace_id == workspace_id,
                        DiagnosticQuestion.node_id == node_id,
                        DiagnosticQuestion.user_id == user_id,
                        DiagnosticQuestion.question_type == question_type,
                    )
                    .order_by(DiagnosticQuestion.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

    cloned: list[DiagnosticQuestion] = []
    seen_texts: set[str] = set()
    for q in existing:
        norm = _normalize_text(q.question_text)
        if norm in seen_texts:
            continue
        seen_texts.add(norm)
        copy_row = DiagnosticQuestion(
            workspace_id=q.workspace_id,
            node_id=q.node_id,
            user_id=q.user_id,
            question_type=q.question_type,
            question_text=q.question_text,
            options=list(q.options or []),
            correct_answer=q.correct_answer,
            accepted_answers=list(q.accepted_answers or []),
            required_keywords=list(q.required_keywords or []),
            model_answer=q.model_answer,
            source_page_range=q.source_page_range,
            origin="repeat",
            micro_explanation=q.micro_explanation,
        )
        session.add(copy_row)
        cloned.append(copy_row)

    await session.commit()
    for row in cloned:
        await session.refresh(row)
    return cloned


async def _create_and_persist_question(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    target_node: ConceptNode,
    user_id: str,
    prompt_context: dict[str, Any],
) -> DiagnosticQuestion:
    """Call LLMProvider to generate one diagnostic question and persist it."""
    generated = await llm_provider.generate_structured(
        prompt_name=GENERATE_QUESTION_PROMPT_NAME,
        context=prompt_context,
        response_model=GeneratedQuestionPayload,
        thinking_budget=settings.gemini_diagnostic_thinking_budget,
    )
    question_row = DiagnosticQuestion(
        workspace_id=workspace_id,
        node_id=target_node.id,
        user_id=user_id,
        question_type=generated.question_type,
        question_text=generated.question_text,
        options=generated.options,
        correct_answer=generated.correct_answer,
        accepted_answers=generated.accepted_answers,
        required_keywords=generated.required_keywords,
        model_answer=generated.model_answer,
        source_page_range=generated.source_page_range,
        origin="on_demand",
        micro_explanation=generated.micro_explanation,
    )
    session.add(question_row)
    await session.commit()
    await session.refresh(question_row)
    return question_row


def _to_public_question(
    question_row: DiagnosticQuestion,
    target_node: ConceptNode,
) -> DiagnosticQuestionPublic:
    """Convert a persisted DiagnosticQuestion ORM row into its public API schema."""
    is_mcq = question_row.question_type == "mcq"
    return DiagnosticQuestionPublic(
        question_id=question_row.id,
        node_id=target_node.id,
        concept_key=target_node.concept_key,
        concept_name=target_node.name,
        question_type=question_row.question_type,  # type: ignore[arg-type]
        question_text=question_row.question_text,
        options=list(question_row.options or []),
        required_keywords=[] if is_mcq else list(question_row.required_keywords or []),
        model_answer=None if is_mcq else (question_row.model_answer or question_row.correct_answer),
        source_page_range=question_row.source_page_range,
        origin=question_row.origin,
    )


async def generate_remediation_question_task(
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    node_id: UUID,
    user_id: str,
    question_type: str,
    missed_question_text: str,
    user_answer: str,
    missing_keywords: list[str],
) -> None:
    """Mistake-triggered background task generating a reframed reinforcement question."""
    dedup_key = (workspace_id, node_id, user_id, question_type)
    if dedup_key in _active_remediation_keys:
        return
    _active_remediation_keys.add(dedup_key)
    try:
        async with session_factory() as bg_session:
            ws_stmt = (
                select(Workspace)
                .where(Workspace.id == workspace_id)
                .options(
                    selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
                    selectinload(Workspace.source_chunks),
                )
            )
            workspace = (await bg_session.execute(ws_stmt)).scalar_one_or_none()
            if workspace is None:
                return
            target_node = next((n for n in workspace.concept_nodes if n.id == node_id), None)
            if target_node is None:
                return

            workspace_stems = await fetch_workspace_question_stems(
                session=bg_session,
                workspace_id=workspace_id,
                prioritize_node_id=node_id,
            )
            previous_questions = format_do_not_repeat_stems(
                workspace_stems,
                settings.remediation_max_previous_questions,
            )
            do_not_repeat_text = format_do_not_repeat_stems(
                workspace_stems,
                settings.max_existing_questions_for_dedup,
            )
            chunks = resolve_scoped_chunks_for_node(target_node, list(workspace.source_chunks or []))
            resolved_level = (
                workspace.difficulty_level or settings.default_difficulty_level or "auto"
            ).strip().lower()

            context = {
                "concept_key": target_node.concept_key,
                "concept_name": target_node.name,
                "concept_description": target_node.description or "No additional description.",
                "target_question_type": question_type,
                "mcq_option_count": settings.default_mcq_options_count,
                "difficulty_level": resolved_level,
                "missed_question_text": missed_question_text,
                "user_answer": user_answer,
                "missing_keywords": ", ".join(missing_keywords) if missing_keywords else "Core concept reasoning",
                "previous_questions": previous_questions,
                "do_not_repeat": do_not_repeat_text,
                "reference_style_summary": (workspace.reference_style_summary or "").strip() or "None provided.",
                "source_chunks_text": format_source_chunks_for_prompt(chunks),
            }

            generated = await llm_provider.generate_structured(
                prompt_name=GENERATE_REMEDIATION_PROMPT_NAME,
                context=context,
                response_model=GeneratedQuestionPayload,
                thinking_budget=settings.gemini_diagnostic_thinking_budget,
            )

            latest_stems = await fetch_workspace_question_stems(
                session=bg_session,
                workspace_id=workspace_id,
            )
            if is_duplicate_question_stem(
                generated.question_text,
                latest_stems,
                threshold=settings.question_dedup_threshold,
            ):
                logger.info(
                    "Skipped duplicate remediation question workspace=%s node=%s",
                    workspace_id,
                    node_id,
                )
                return

            bg_session.add(
                DiagnosticQuestion(
                    workspace_id=workspace_id,
                    node_id=node_id,
                    user_id=user_id,
                    question_type=generated.question_type,
                    question_text=generated.question_text,
                    options=generated.options,
                    correct_answer=generated.correct_answer,
                    accepted_answers=generated.accepted_answers,
                    required_keywords=generated.required_keywords,
                    model_answer=generated.model_answer,
                    source_page_range=(
                        None
                        if (workspace.source_mode or "notes") == "syllabus"
                        else generated.source_page_range
                    ),
                    origin="remediation",
                    micro_explanation=generated.micro_explanation,
                )
            )
            await bg_session.commit()
    except Exception as exc:
        logger.warning(
            "Background remediation question generation failed workspace=%s node=%s: %s",
            workspace_id,
            node_id,
            exc,
        )
    finally:
        _active_remediation_keys.discard(dedup_key)


async def prefetch_diagnostic_questions(
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    target_node_id: UUID,
    user_id: str,
    question_type: str,
    root_gap_context: str,
    target_unanswered_count: int | None = None,
) -> None:
    """Background task that pre-generates extra unanswered questions per target node."""
    if settings.diagnostic_prefetch_count <= 0:
        return
    prefetch_target = (
        target_unanswered_count
        if target_unanswered_count is not None
        else 1 + settings.diagnostic_prefetch_count
    )

    dedup_key = (workspace_id, target_node_id, user_id, question_type)
    if dedup_key in _active_prefetch_keys:
        return

    _active_prefetch_keys.add(dedup_key)
    try:
        async with session_factory() as bg_session:
            try:
                workspace = await _load_workspace_with_graph(bg_session, workspace_id)
            except WorkspaceNotFoundError:
                return

            dag, node_by_key, node_by_id = build_workspace_dag(
                workspace.concept_nodes,
                workspace.prerequisite_edges,
            )
            target_node = node_by_id.get(target_node_id)
            if target_node is None:
                return

            existing_rows = await _fetch_unanswered_questions(
                session=bg_session,
                workspace_id=workspace_id,
                node_id=target_node.id,
                user_id=user_id,
                question_type=question_type,
                limit=prefetch_target,
            )
            needed = max(0, prefetch_target - len(existing_rows))
            if needed <= 0:
                return

            workspace_stems = await fetch_workspace_question_stems(
                session=bg_session,
                workspace_id=workspace_id,
                prioritize_node_id=target_node.id,
            )
            prompt_context = _build_question_prompt_context(
                dag=dag,
                node_by_key=node_by_key,
                target_node=target_node,
                target_q_type=question_type,
                root_gap_context=root_gap_context,
                settings=settings,
                fallback_chunks=workspace.source_chunks,
                difficulty_level=workspace.difficulty_level,
                reference_style_summary=workspace.reference_style_summary,
                do_not_repeat_stems=workspace_stems,
            )

            generated_batch = await asyncio.gather(
                *[
                    llm_provider.generate_structured(
                        prompt_name=GENERATE_QUESTION_PROMPT_NAME,
                        context=prompt_context,
                        response_model=GeneratedQuestionPayload,
                        thinking_budget=settings.gemini_diagnostic_thinking_budget,
                    )
                    for _ in range(needed)
                ]
            )
            accepted_stems = list(workspace_stems)
            for generated in generated_batch:
                if is_duplicate_question_stem(
                    generated.question_text,
                    accepted_stems,
                    threshold=settings.question_dedup_threshold,
                ):
                    logger.info(
                        "Skipped duplicate prefetched question workspace=%s node=%s",
                        workspace.id,
                        target_node.id,
                    )
                    continue
                accepted_stems.append(generated.question_text)
                bg_session.add(
                    DiagnosticQuestion(
                        workspace_id=workspace.id,
                        node_id=target_node.id,
                        user_id=user_id,
                        question_type=generated.question_type,
                        question_text=generated.question_text,
                        options=generated.options,
                        correct_answer=generated.correct_answer,
                        accepted_answers=generated.accepted_answers,
                        required_keywords=generated.required_keywords,
                        model_answer=generated.model_answer,
                        source_page_range=generated.source_page_range,
                        origin="study_pack",
                        micro_explanation=generated.micro_explanation,
                    )
                )
            await bg_session.commit()
    except Exception as exc:
        logger.warning(
            "Background diagnostic prefetch skipped for workspace=%s node=%s: %s",
            workspace_id,
            target_node_id,
            exc,
        )
    finally:
        _active_prefetch_keys.discard(dedup_key)


async def generate_next_diagnostic(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    user_id: str,
    request: DiagnosticNextRequest,
    owner_id: UUID | None = None,
    background_tasks: BackgroundTasks | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> DiagnosticNextResponse:
    """Return an unseen question with strict topic lock, exhaustion notices, or adaptive fallback."""
    t_total_start = time.perf_counter()
    t_db_start = time.perf_counter()

    workspace = await _load_workspace_with_graph(session, workspace_id, owner_id=owner_id)
    bkt = resolve_workspace_bkt_settings(workspace)
    dag, node_by_key, node_by_id = build_workspace_dag(
        workspace.concept_nodes,
        workspace.prerequisite_edges,
    )
    mastery_by_key, _ = await _load_user_mastery_map(
        session=session,
        workspace_id=workspace_id,
        user_id=user_id,
        nodes=workspace.concept_nodes,
        bkt=bkt,
    )

    target_node, selection_reason, root_gap_context = _select_target_node(
        dag=dag,
        node_by_id=node_by_id,
        node_by_key=node_by_key,
        mastery_by_key=mastery_by_key,
        bkt=bkt,
        request=request,
    )
    if target_node is None:
        return DiagnosticNextResponse(
            workspace_id=workspace.id,
            user_id=user_id,
            status="all_mastered",
            all_mastered=True,
            selection_reason=selection_reason,
            question=None,
        )

    target_q_type = request.question_type or settings.default_question_type
    unseen_count, total_count = await _count_questions_for_node_format(
        session=session,
        workspace_id=workspace.id,
        node_id=target_node.id,
        user_id=user_id,
        question_type=target_q_type,
    )

    # Strict Topic Lock mode: zero repeats, never auto-switch, no surprise LLM blocking calls
    if request.locked_node_id is not None:
        unanswered_rows = await _fetch_unanswered_questions(
            session=session,
            workspace_id=workspace.id,
            node_id=target_node.id,
            user_id=user_id,
            question_type=target_q_type,
            limit=1,
        )
        if unanswered_rows:
            q_row = unanswered_rows[0]
            if q_row.node_id != request.locked_node_id:
                raise RuntimeError(
                    f"Topic isolation violation: question {q_row.id} belongs to node "
                    f"{q_row.node_id}, expected locked_node_id {request.locked_node_id}."
                )
            return DiagnosticNextResponse(
                workspace_id=workspace.id,
                user_id=user_id,
                status="ok",
                all_mastered=False,
                selection_reason=selection_reason,
                locked_node_id=target_node.id,
                available_unseen_count=unseen_count,
                total_question_count=total_count,
                remediation_pending=is_remediation_pending(
                    workspace.id, target_node.id, user_id, target_q_type
                ),
                pack_status=target_node.pack_status,
                question=_to_public_question(q_row, target_node),
            )

        # No unseen questions left for (user, locked_node, format)
        if total_count == 0:
            return DiagnosticNextResponse(
                workspace_id=workspace.id,
                user_id=user_id,
                status="format_not_generated",
                all_mastered=False,
                selection_reason=selection_reason,
                locked_node_id=target_node.id,
                available_unseen_count=0,
                total_question_count=0,
                remediation_pending=False,
                pack_status=target_node.pack_status,
                question=None,
            )

        if request.allow_repeat:
            cloned_rows = await _clone_questions_for_repeat(
                session=session,
                workspace_id=workspace.id,
                node_id=target_node.id,
                user_id=user_id,
                question_type=target_q_type,
            )
            if cloned_rows:
                return DiagnosticNextResponse(
                    workspace_id=workspace.id,
                    user_id=user_id,
                    status="ok",
                    all_mastered=False,
                    selection_reason="topic_locked_repeat",
                    locked_node_id=target_node.id,
                    available_unseen_count=len(cloned_rows),
                    total_question_count=total_count + len(cloned_rows),
                    remediation_pending=False,
                    pack_status=target_node.pack_status,
                    question=_to_public_question(cloned_rows[0], target_node),
                )

        rem_pending = is_remediation_pending(workspace.id, target_node.id, user_id, target_q_type)
        return DiagnosticNextResponse(
            workspace_id=workspace.id,
            user_id=user_id,
            status="remediation_pending" if rem_pending else "topic_exhausted",
            all_mastered=False,
            selection_reason=selection_reason,
            locked_node_id=target_node.id,
            available_unseen_count=0,
            total_question_count=total_count,
            remediation_pending=rem_pending,
            pack_status=target_node.pack_status,
            question=None,
        )

    # Unlocked adaptive mode (existing behavior with DB-first reuse & background prefetch)
    desired_total_unanswered = 1 + settings.diagnostic_prefetch_count
    unanswered_rows = await _fetch_unanswered_questions(
        session=session,
        workspace_id=workspace.id,
        node_id=target_node.id,
        user_id=user_id,
        question_type=target_q_type,
        limit=desired_total_unanswered,
    )
    existing_question = unanswered_rows[0] if unanswered_rows else None
    resolved_factory = session_factory or get_session_factory()

    if existing_question is not None:
        db_ms = (time.perf_counter() - t_db_start) * 1000.0
        remaining_after_serve = max(0, len(unanswered_rows) - 1)
        if (
            background_tasks is not None
            and settings.diagnostic_prefetch_count > 0
            and remaining_after_serve < settings.diagnostic_prefetch_count
        ):
            background_tasks.add_task(
                prefetch_diagnostic_questions,
                session_factory=resolved_factory,
                llm_provider=llm_provider,
                settings=settings,
                workspace_id=workspace.id,
                target_node_id=target_node.id,
                user_id=user_id,
                question_type=target_q_type,
                root_gap_context=root_gap_context,
                target_unanswered_count=desired_total_unanswered,
            )

        total_ms = (time.perf_counter() - t_total_start) * 1000.0
        logger.info(
            "diagnostic/next workspace=%s node=%s cache_hit=True db_ms=%.2f llm_ms=0.00 total_ms=%.2f",
            workspace_id,
            target_node.concept_key,
            db_ms,
            total_ms,
        )
        return DiagnosticNextResponse(
            workspace_id=workspace.id,
            user_id=user_id,
            status="ok",
            all_mastered=False,
            selection_reason=selection_reason,
            available_unseen_count=unseen_count,
            total_question_count=total_count,
            pack_status=target_node.pack_status,
            question=_to_public_question(existing_question, target_node),
        )

    db_ms = (time.perf_counter() - t_db_start) * 1000.0
    workspace_stems = await fetch_workspace_question_stems(
        session=session,
        workspace_id=workspace.id,
        prioritize_node_id=target_node.id,
    )
    prompt_context = _build_question_prompt_context(
        dag=dag,
        node_by_key=node_by_key,
        target_node=target_node,
        target_q_type=target_q_type,
        root_gap_context=root_gap_context,
        settings=settings,
        fallback_chunks=workspace.source_chunks,
        difficulty_level=workspace.difficulty_level,
        reference_style_summary=workspace.reference_style_summary,
        do_not_repeat_stems=workspace_stems,
    )
    t_llm_start = time.perf_counter()
    question_row = await _create_and_persist_question(
        session=session,
        llm_provider=llm_provider,
        settings=settings,
        workspace_id=workspace.id,
        target_node=target_node,
        user_id=user_id,
        prompt_context=prompt_context,
    )
    llm_ms = (time.perf_counter() - t_llm_start) * 1000.0

    if background_tasks is not None and settings.diagnostic_prefetch_count > 0:
        background_tasks.add_task(
            prefetch_diagnostic_questions,
            session_factory=resolved_factory,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace.id,
            target_node_id=target_node.id,
            user_id=user_id,
            question_type=target_q_type,
            root_gap_context=root_gap_context,
            target_unanswered_count=desired_total_unanswered,
        )

    total_ms = (time.perf_counter() - t_total_start) * 1000.0
    logger.info(
        "diagnostic/next workspace=%s node=%s cache_hit=False db_ms=%.2f llm_ms=%.2f total_ms=%.2f",
        workspace_id,
        target_node.concept_key,
        db_ms,
        llm_ms,
        total_ms,
    )
    return DiagnosticNextResponse(
        workspace_id=workspace.id,
        user_id=user_id,
        status="ok",
        all_mastered=False,
        selection_reason=selection_reason,
        available_unseen_count=1,
        total_question_count=total_count + 1,
        pack_status=target_node.pack_status,
        question=_to_public_question(question_row, target_node),
    )


async def submit_diagnostic_answer(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: str,
    request: DiagnosticSubmitRequest,
    owner_id: UUID | None = None,
    settings: Settings | None = None,
    background_tasks: BackgroundTasks | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    llm_provider: LLMProvider | None = None,
) -> DiagnosticSubmitResponse:
    """Grade immediately (<30ms DB+BKT), return matched/missing keywords, and enqueue remediation on mistakes."""
    workspace = await _load_workspace_with_graph(session, workspace_id, owner_id=owner_id)

    q_stmt = select(DiagnosticQuestion).where(
        DiagnosticQuestion.id == request.question_id,
        DiagnosticQuestion.workspace_id == workspace_id,
    )
    q_result = await session.execute(q_stmt)
    question = q_result.scalar_one_or_none()
    if question is None:
        raise DiagnosticQuestionNotFoundError(
            f"Diagnostic question {request.question_id} not found in workspace {workspace_id}."
        )
    if question.user_id != user_id:
        raise DiagnosticQuestionOwnershipError(
            "Diagnostic question belongs to a different user_id."
        )
    if question.is_answered:
        raise DiagnosticQuestionAlreadyAnsweredError(
            f"Diagnostic question {request.question_id} has already been answered."
        )

    bkt = resolve_workspace_bkt_settings(workspace)
    dag, node_by_key, node_by_id = build_workspace_dag(
        workspace.concept_nodes,
        workspace.prerequisite_edges,
    )
    target_node = node_by_id.get(question.node_id)
    if target_node is None:
        raise DiagnosticNodeNotFoundError(f"Concept node {question.node_id} not found.")

    mastery_by_key, record_by_node_id = await _load_user_mastery_map(
        session=session,
        workspace_id=workspace_id,
        user_id=user_id,
        nodes=workspace.concept_nodes,
        bkt=bkt,
    )

    grade = await grade_answer_with_semantic_check(
        question,
        request.user_answer,
        settings=settings,
        llm_provider=llm_provider,
    )
    is_correct = grade.is_correct
    now = utc_now()
    question.is_answered = True
    question.answered_correctly = is_correct
    question.submitted_answer = request.user_answer.strip()
    question.answered_at = now

    mastery_record = record_by_node_id.get(target_node.id)
    if mastery_record is None:
        previous_p = bkt.p_init
        updated_p = update_bkt_mastery(previous_p, is_correct, bkt)
        mastery_record = UserMastery(
            workspace_id=workspace.id,
            node_id=target_node.id,
            user_id=user_id,
            p_mastery=updated_p,
            attempts=1,
            correct_attempts=1 if is_correct else 0,
            last_practiced_at=now,
        )
        session.add(mastery_record)
    else:
        previous_p = mastery_record.p_mastery
        updated_p = update_bkt_mastery(previous_p, is_correct, bkt)
        mastery_record.p_mastery = updated_p
        mastery_record.attempts += 1
        if is_correct:
            mastery_record.correct_attempts += 1
        mastery_record.last_practiced_at = now

    mastery_by_key[target_node.concept_key] = updated_p

    root_gap: RootGapStep | None = None
    root_gap_trace: list[RootGapStep] = []
    recommended_next_node_id: UUID | None = None

    if not is_correct:
        root_gap, root_gap_trace = find_root_knowledge_gap(
            dag=dag,
            node_by_key=node_by_key,
            failed_node_key=target_node.concept_key,
            mastery_by_key=mastery_by_key,
            bkt=bkt,
        )
        recommended_next_node_id = root_gap.node_id

    draft_user_uuid: UUID | None = owner_id
    if draft_user_uuid is None:
        try:
            draft_user_uuid = UUID(user_id)
        except ValueError:
            draft_user_uuid = None
    if draft_user_uuid is not None:
        await session.execute(
            delete(AnswerDraft).where(
                AnswerDraft.user_id == draft_user_uuid,
                AnswerDraft.question_id == question.id,
            )
        )

    await session.commit()

    # Silently enqueue mistake-triggered background remediation (zero UI buffering)
    if (
        not is_correct
        and background_tasks is not None
        and llm_provider is not None
        and settings is not None
    ):
        resolved_factory = session_factory or get_session_factory()
        background_tasks.add_task(
            generate_remediation_question_task,
            session_factory=resolved_factory,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace.id,
            node_id=target_node.id,
            user_id=user_id,
            question_type=question.question_type,
            missed_question_text=question.question_text,
            user_answer=request.user_answer.strip(),
            missing_keywords=grade.missing_keywords,
        )

    return DiagnosticSubmitResponse(
        workspace_id=workspace.id,
        user_id=user_id,
        question_id=question.id,
        node_id=target_node.id,
        concept_key=target_node.concept_key,
        is_correct=is_correct,
        grading_status=grade.grading_status,
        score_percent=grade.score_percent,
        feedback_note=grade.feedback_note,
        correct_answer=question.correct_answer,
        model_answer=question.model_answer or question.correct_answer,
        required_keywords=list(question.required_keywords or []),
        matched_keywords=grade.matched_keywords,
        missing_keywords=grade.missing_keywords,
        source_page_range=question.source_page_range,
        micro_explanation=question.micro_explanation,
        previous_p_mastery=previous_p,
        updated_p_mastery=updated_p,
        attempts=mastery_record.attempts,
        correct_attempts=mastery_record.correct_attempts,
        mastered=updated_p >= bkt.mastery_threshold,
        root_gap=root_gap,
        root_gap_trace=root_gap_trace,
        recommended_next_node_id=recommended_next_node_id,
    )


async def _load_owned_question_for_draft(
    session: AsyncSession,
    question_id: UUID,
    user_id: UUID,
) -> DiagnosticQuestion:
    """Load a DiagnosticQuestion and verify the caller owns both the workspace and question."""
    result = await session.execute(
        select(DiagnosticQuestion)
        .where(DiagnosticQuestion.id == question_id)
        .options(selectinload(DiagnosticQuestion.workspace))
    )
    question = result.scalar_one_or_none()
    if question is None:
        raise DiagnosticQuestionNotFoundError(f"Diagnostic question {question_id} not found.")
    workspace = question.workspace
    if workspace is None or workspace.owner_id != user_id:
        raise DiagnosticQuestionOwnershipError(
            "You do not have access to this workspace or question."
        )
    if question.user_id != str(user_id):
        raise DiagnosticQuestionOwnershipError(
            "Diagnostic question belongs to a different user."
        )
    return question


async def get_answer_draft(
    session: AsyncSession,
    question_id: UUID,
    user_id: UUID,
) -> AnswerDraftResponse:
    """Fetch the authenticated user's saved draft for a question (empty string if none)."""
    question = await _load_owned_question_for_draft(session, question_id, user_id)
    result = await session.execute(
        select(AnswerDraft).where(
            AnswerDraft.user_id == user_id,
            AnswerDraft.workspace_id == question.workspace_id,
            AnswerDraft.question_id == question.id,
        )
    )
    draft = result.scalar_one_or_none()
    if draft is None:
        return AnswerDraftResponse(question_id=question.id, draft_text="", updated_at=None)
    return AnswerDraftResponse(
        question_id=draft.question_id,
        draft_text=draft.draft_text,
        updated_at=draft.updated_at,
    )


async def upsert_answer_draft(
    session: AsyncSession,
    question_id: UUID,
    user_id: UUID,
    draft_text: str,
    settings: Settings,
) -> AnswerDraftResponse:
    """Upsert a user's cloud-synced draft, or delete it when trimmed text is empty."""
    if len(draft_text) > settings.max_answer_draft_chars:
        raise AnswerDraftTooLongError(
            f"Draft exceeds maximum length of {settings.max_answer_draft_chars} characters."
        )

    question = await _load_owned_question_for_draft(session, question_id, user_id)

    if not draft_text.strip():
        await session.execute(
            delete(AnswerDraft).where(
                AnswerDraft.user_id == user_id,
                AnswerDraft.question_id == question.id,
            )
        )
        await session.commit()
        return AnswerDraftResponse(question_id=question.id, draft_text="", updated_at=None)

    now = utc_now()
    result = await session.execute(
        select(AnswerDraft).where(
            AnswerDraft.user_id == user_id,
            AnswerDraft.question_id == question.id,
        )
    )
    draft = result.scalar_one_or_none()
    if draft is None:
        draft = AnswerDraft(
            user_id=user_id,
            workspace_id=question.workspace_id,
            question_id=question.id,
            draft_text=draft_text,
            updated_at=now,
        )
        session.add(draft)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            retry_res = await session.execute(
                select(AnswerDraft).where(
                    AnswerDraft.user_id == user_id,
                    AnswerDraft.question_id == question.id,
                )
            )
            draft = retry_res.scalar_one()
            draft.workspace_id = question.workspace_id
            draft.draft_text = draft_text
            draft.updated_at = now
            await session.commit()
    else:
        draft.workspace_id = question.workspace_id
        draft.draft_text = draft_text
        draft.updated_at = now
        await session.commit()

    await session.refresh(draft)
    return AnswerDraftResponse(
        question_id=draft.question_id,
        draft_text=draft.draft_text,
        updated_at=draft.updated_at,
    )


async def delete_answer_draft(
    session: AsyncSession,
    question_id: UUID,
    user_id: UUID,
) -> AnswerDraftDeleteResponse:
    """Delete the user's cloud-synced draft for a question if present."""
    question = await _load_owned_question_for_draft(session, question_id, user_id)
    result = await session.execute(
        delete(AnswerDraft).where(
            AnswerDraft.user_id == user_id,
            AnswerDraft.question_id == question.id,
        )
    )
    await session.commit()
    return AnswerDraftDeleteResponse(
        question_id=question.id,
        deleted=bool(result.rowcount),
    )
