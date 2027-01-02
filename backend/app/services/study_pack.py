"""Parallel Study Pack Builder with topological ordering and priority bump support."""

import asyncio
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import logging
import random
import re
from typing import Any
from uuid import UUID

import networkx as nx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.llm import LLMRateLimitError, LLMProvider, LLMTimeoutError
from app.models.base import utc_now
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.source_chunk import SourceChunk
from app.models.workspace import Workspace
from app.schemas.diagnostic import (
    FormatQuestionsPayload,
    NodeGenerateFormatResponse,
    NodeGenerateMoreResponse,
    NodePrioritizeResponse,
    NodeRetryPackResponse,
    QuestionType,
    StudyPackPayload,
)

GENERATE_STUDY_PACK_PROMPT_NAME = "generate_study_pack"
GENERATE_STUDY_PACK_SYLLABUS_PROMPT_NAME = "generate_study_pack_syllabus"
GENERATE_MORE_QUESTIONS_PROMPT_NAME = "generate_more_questions"
_MAX_PACK_ERROR_LENGTH = 240
_STEM_CLEAN_RE = re.compile(r"[^a-z0-9\s]+")
_DUPLICATE_CHAR_FLOOR = 0.92
_MAX_SCOPED_CHUNKS_PER_NODE = 3
_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_STEM_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "did",
        "do",
        "does",
        "following",
        "for",
        "from",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "these",
        "this",
        "those",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
    }
)
_GENERIC_MODULE_WORDS: frozenset[str] = frozenset(
    {"chapter", "module", "unit", "section", "part", "week", "lesson", "topic"}
)

logger = logging.getLogger(__name__)


def _format_pack_error(exc: Exception) -> str:
    """Convert a study-pack generation exception into a concise user-facing error string."""
    raw = " ".join(str(exc).strip().split())
    if isinstance(exc, LLMRateLimitError) or "429" in raw or "rate limit" in raw.lower():
        msg = "Rate limit reached (429) while generating this study pack. Please retry shortly."
    elif isinstance(exc, LLMTimeoutError) or "timeout" in raw.lower() or "timed out" in raw.lower():
        msg = "The model timed out while building this study pack. Please retry."
    elif "validation" in type(exc).__name__.lower() or "json" in raw.lower():
        msg = "The model returned malformed JSON while building this study pack. Please retry."
    elif raw:
        msg = f"Study pack generation failed: {raw}"
    else:
        msg = f"Study pack generation failed ({type(exc).__name__})."
    if len(msg) > _MAX_PACK_ERROR_LENGTH:
        return msg[: _MAX_PACK_ERROR_LENGTH - 3].rstrip() + "..."
    return msg


def _set_node_pack_error(node: ConceptNode, message: str | None) -> None:
    """Persist or clear pack_error inside metadata_json without requiring a schema migration."""
    meta = dict(node.metadata_json or {})
    if message:
        meta["pack_error"] = message
    else:
        meta.pop("pack_error", None)
    node.metadata_json = meta


class EmptyGenerationError(Exception):
    """Raised when on-demand question generation cannot produce any usable questions."""


class GenerateMoreLimitError(Exception):
    """Raised when requested generate-more count exceeds MAX_GENERATE_MORE_COUNT."""


@dataclass
class _WorkspacePackQueue:
    queued_ids: list[UUID] = field(default_factory=list)
    in_flight_ids: set[UUID] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active: bool = False


_workspace_queues: dict[UUID, _WorkspacePackQueue] = {}
_workspace_save_locks: dict[UUID, asyncio.Lock] = {}


def _get_workspace_save_lock(workspace_id: UUID) -> asyncio.Lock:
    lock = _workspace_save_locks.get(workspace_id)
    if lock is None:
        lock = asyncio.Lock()
        _workspace_save_locks[workspace_id] = lock
    return lock


def is_workspace_pack_pool_active(workspace_id: UUID) -> bool:
    """Return True if a background study pack pool is currently running for workspace_id."""
    state = _workspace_queues.get(workspace_id)
    return bool(state and state.active)


def cancel_workspace_pack_queue(workspace_id: UUID) -> None:
    """Clear any queued in-memory study pack tasks for a deleted workspace."""
    state = _workspace_queues.pop(workspace_id, None)
    _workspace_save_locks.pop(workspace_id, None)
    if state is not None:
        state.queued_ids.clear()
        state.active = False


def _stem_token_light(token: str) -> str:
    """Lightweight plural/suffix normalization for token-overlap deduplication."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("es") and token[-3] in {"s", "x", "z", "h"}:
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _normalize_stem_for_dedup(text: str) -> str:
    """Normalize a question stem for deterministic duplicate comparison."""
    cleaned = _STEM_CLEAN_RE.sub(" ", text.strip().casefold())
    return " ".join(cleaned.split())


def _tokenize_stem_for_dedup(norm_text: str) -> frozenset[str]:
    """Return stemmed content tokens from an already-normalized question stem."""
    raw_tokens = norm_text.split()
    if not raw_tokens:
        return frozenset()
    content = [_stem_token_light(tok) for tok in raw_tokens if tok not in _STEM_STOPWORDS]
    if not content:
        content = [_stem_token_light(tok) for tok in raw_tokens]
    return frozenset(content)


def _is_duplicate_stem(
    candidate_norm: str,
    existing_norms: list[str],
    threshold: float = 0.72,
    existing_token_sets: list[frozenset[str]] | None = None,
) -> bool:
    """Return True if candidate matches or exceeds token-overlap / near-exact similarity."""
    if not candidate_norm:
        return True
    cand_tokens = _tokenize_stem_for_dedup(candidate_norm)
    char_threshold = min(1.0, max(threshold, _DUPLICATE_CHAR_FLOOR))
    token_sets = existing_token_sets
    if token_sets is None:
        token_sets = [_tokenize_stem_for_dedup(ex) for ex in existing_norms]

    for existing, ex_tokens in zip(existing_norms, token_sets, strict=False):
        if not existing:
            continue
        if candidate_norm == existing:
            return True
        if cand_tokens and ex_tokens:
            union_size = len(cand_tokens | ex_tokens)
            if union_size > 0 and (len(cand_tokens & ex_tokens) / union_size) >= threshold:
                return True
        if SequenceMatcher(None, candidate_norm, existing).ratio() >= char_threshold:
            return True
    return False


def is_duplicate_question_stem(
    candidate_text: str,
    existing_stems: list[str],
    threshold: float,
) -> bool:
    """Public helper checking a raw candidate stem against existing workspace stems."""
    cand_norm = _normalize_stem_for_dedup(candidate_text)
    existing_norms = [_normalize_stem_for_dedup(s) for s in existing_stems]
    return _is_duplicate_stem(cand_norm, existing_norms, threshold=threshold)


async def fetch_workspace_question_stems(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    prioritize_node_id: UUID | None = None,
    exclude_repeat: bool = True,
) -> list[str]:
    """Query distinct existing question stems across the entire workspace_id.

    When prioritize_node_id is provided, that node's stems appear first so compact
    prompt lists always retain local context before listing other nodes' stems.
    """
    stmt = (
        select(DiagnosticQuestion.node_id, DiagnosticQuestion.question_text)
        .where(DiagnosticQuestion.workspace_id == workspace_id)
        .order_by(DiagnosticQuestion.created_at.desc())
    )
    if exclude_repeat:
        stmt = stmt.where(DiagnosticQuestion.origin != "repeat")
    rows = (await session.execute(stmt)).all()

    seen_norms: set[str] = set()
    prioritized: list[str] = []
    others: list[str] = []
    for row_node_id, raw_text in rows:
        cleaned = " ".join((raw_text or "").strip().split())
        if not cleaned:
            continue
        norm = _normalize_stem_for_dedup(cleaned)
        if not norm or norm in seen_norms:
            continue
        seen_norms.add(norm)
        if prioritize_node_id is not None and row_node_id == prioritize_node_id:
            prioritized.append(cleaned)
        else:
            others.append(cleaned)
    return [*prioritized, *others]


def format_do_not_repeat_stems(stems: list[str], max_items: int) -> str:
    """Format a compact bulleted list of existing workspace stems for LLM prompts."""
    selected = [s.strip() for s in stems if s and s.strip()][: max(0, max_items)]
    if not selected:
        return "None yet."
    return "\n".join(f"- {s}" for s in selected)


def resolve_scoped_chunks_for_node(
    target_node: ConceptNode,
    all_workspace_chunks: list[SourceChunk] | None = None,
    max_chunks: int = _MAX_SCOPED_CHUNKS_PER_NODE,
) -> list[SourceChunk]:
    """Return the most topic-relevant distinct chunks for target_node (never blind intro dump)."""
    linked = sorted(list(target_node.source_chunks or []), key=lambda c: c.chunk_index)
    pool = linked if linked else sorted(list(all_workspace_chunks or []), key=lambda c: c.chunk_index)
    if not pool:
        return []
    if linked and len(linked) <= max_chunks:
        total_ws = len(all_workspace_chunks or [])
        if total_ws <= 2 or len(linked) < total_ws:
            return linked

    meta = target_node.metadata_json or {}
    raw_tags = meta.get("tags")
    tags_text = " ".join(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ""
    module_text = str(meta.get("module") or "").strip().casefold()
    name_terms = set(
        _WORD_RE.findall(
            f"{target_node.name} {target_node.concept_key.replace('_', ' ')}".casefold()
        )
    ) - _STEM_STOPWORDS
    detail_terms = (
        set(_WORD_RE.findall(f"{target_node.description or ''} {tags_text}".casefold()))
        - _STEM_STOPWORDS
    )

    scored: list[tuple[float, int, SourceChunk]] = []
    for chunk in pool:
        chunk_hint = (chunk.module_hint or "").strip().casefold()
        chunk_terms = set(_WORD_RE.findall(f"{chunk_hint} {chunk.content_text}".casefold())) - _STEM_STOPWORDS
        name_overlap = len(name_terms & chunk_terms)
        detail_overlap = len(detail_terms & chunk_terms)
        module_bonus = 0.0
        if module_text and chunk_hint:
            if module_text == chunk_hint or module_text in chunk_hint or chunk_hint in module_text:
                module_bonus = 4.0
            else:
                mod_terms = set(_WORD_RE.findall(module_text)) - _STEM_STOPWORDS - _GENERIC_MODULE_WORDS
                hint_terms = set(_WORD_RE.findall(chunk_hint)) - _STEM_STOPWORDS - _GENERIC_MODULE_WORDS
                if mod_terms and hint_terms:
                    module_bonus = 2.0 * len(mod_terms & hint_terms) / len(mod_terms | hint_terms)
        score = (name_overlap * 3.0) + detail_overlap + module_bonus
        scored.append((score, chunk.chunk_index, chunk))

    has_positive = any(item[0] > 0 for item in scored)
    if not has_positive:
        return pool[:max_chunks]

    # Prefer strictly higher-scoring chunks; break ties by later chunk_index to avoid intro piling
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best_score = scored[0][0]
    positive_chunks = [item[2] for item in scored if item[0] >= best_score * 0.5 and item[0] > 0][
        :max_chunks
    ]
    return sorted(positive_chunks, key=lambda c: c.chunk_index)


def format_source_chunks_for_prompt(chunks: list[SourceChunk]) -> str:
    """Format persisted PDF SourceChunk rows into indexed sections for LLM prompts."""
    if not chunks:
        return "No source chunks linked."
    ordered = sorted(chunks, key=lambda c: c.chunk_index)
    parts: list[str] = []
    for chunk in ordered:
        hint = f" | {chunk.module_hint}" if chunk.module_hint else ""
        parts.append(
            f"[Chunk {chunk.chunk_index} | {chunk.page_range}{hint}]\n{chunk.content_text.strip()}"
        )
    return "\n\n".join(parts)


def _build_prerequisite_context(
    target_node: ConceptNode,
    dag: nx.DiGraph,
    node_by_key: dict[str, ConceptNode],
) -> str:
    prereq_keys = sorted(dag.predecessors(target_node.concept_key)) if target_node.concept_key in dag else []
    if not prereq_keys:
        return "None (foundational root concept)."
    return "\n".join(
        f"- {node_by_key[pk].name} ({pk}): {node_by_key[pk].description or 'No description'}"
        for pk in prereq_keys
    )


def _build_study_pack_context(
    target_node: ConceptNode,
    chunks: list[SourceChunk],
    dag: nx.DiGraph,
    node_by_key: dict[str, ConceptNode],
    requested_formats: list[str],
    settings: Settings,
    reference_style_summary: str | None = None,
    difficulty_level: str | None = None,
    do_not_repeat_stems: list[str] | None = None,
) -> dict[str, Any]:
    module_hint = str((target_node.metadata_json or {}).get("module") or "").strip()
    resolved_level = (difficulty_level or settings.default_difficulty_level or "auto").strip().lower()
    return {
        "concept_key": target_node.concept_key,
        "concept_name": target_node.name,
        "concept_description": target_node.description or "No additional description.",
        "module_hint": module_hint or "Course Syllabus",
        "prerequisite_context": _build_prerequisite_context(target_node, dag, node_by_key),
        "requested_formats": ", ".join(requested_formats),
        "difficulty_level": resolved_level,
        "reference_style_summary": (reference_style_summary or "").strip() or "None provided.",
        "do_not_repeat": format_do_not_repeat_stems(
            do_not_repeat_stems or [],
            settings.max_existing_questions_for_dedup,
        ),
        "max_questions_safety_cap": settings.max_questions_per_concept_safety_cap,
        "mcq_option_count": settings.default_mcq_options_count,
        "source_chunks_text": format_source_chunks_for_prompt(chunks),
    }


def _load_dag_from_workspace(workspace: Workspace) -> tuple[nx.DiGraph, dict[str, ConceptNode]]:
    node_by_id = {n.id: n for n in workspace.concept_nodes}
    node_by_key = {n.concept_key: n for n in workspace.concept_nodes}
    dag = nx.DiGraph()
    for node in workspace.concept_nodes:
        dag.add_node(node.concept_key)
    for edge in workspace.prerequisite_edges:
        src = node_by_id.get(edge.source_node_id)
        tgt = node_by_id.get(edge.target_node_id)
        if src is not None and tgt is not None:
            dag.add_edge(src.concept_key, tgt.concept_key, weight=edge.weight)
    return dag, node_by_key


def _fallback_page_range(chunks: list[SourceChunk]) -> str | None:
    if not chunks:
        return None
    ordered = sorted(chunks, key=lambda c: c.chunk_index)
    if len(ordered) == 1:
        return ordered[0].page_range
    return f"{ordered[0].page_range}–{ordered[-1].page_range}"


async def build_single_concept_study_pack(
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    node_id: UUID,
    requested_formats: list[str] | None = None,
    origin: str = "study_pack",
    overwrite_notes: bool = True,
) -> int:
    """Build and persist simplified notes + PDF-grounded questions for one concept node."""
    async with session_factory() as session:
        ws_stmt = (
            select(Workspace)
            .where(Workspace.id == workspace_id)
            .options(
                selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
                selectinload(Workspace.prerequisite_edges),
                selectinload(Workspace.source_chunks),
            )
        )
        workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
        if workspace is None:
            return 0

        target_node = next((n for n in workspace.concept_nodes if n.id == node_id), None)
        if target_node is None:
            return 0

        formats = [
            f for f in (requested_formats or workspace.enabled_question_types or settings.default_enabled_question_types)
        ]
        if not formats:
            formats = list(settings.default_enabled_question_types)
        format_set = set(formats)

        linked_chunks = resolve_scoped_chunks_for_node(target_node, list(workspace.source_chunks))
        workspace_stems = await fetch_workspace_question_stems(
            session=session,
            workspace_id=workspace.id,
            prioritize_node_id=target_node.id,
        )
        dag, node_by_key = _load_dag_from_workspace(workspace)
        prompt_context = _build_study_pack_context(
            target_node=target_node,
            chunks=linked_chunks,
            dag=dag,
            node_by_key=node_by_key,
            requested_formats=formats,
            settings=settings,
            reference_style_summary=workspace.reference_style_summary,
            difficulty_level=workspace.difficulty_level,
            do_not_repeat_stems=workspace_stems,
        )

        # Mark node as building & clear any stale pack_error before calling LLM
        if origin == "study_pack":
            target_node.pack_status = "building"
            _set_node_pack_error(target_node, None)
            await session.commit()

        user_id_str = str(workspace.owner_id) if workspace.owner_id is not None else "canonical"
        is_syllabus_mode = (workspace.source_mode or "notes") == "syllabus"
        prompt_name = (
            GENERATE_STUDY_PACK_SYLLABUS_PROMPT_NAME
            if is_syllabus_mode
            else GENERATE_STUDY_PACK_PROMPT_NAME
        )
        default_page_range = None if is_syllabus_mode else _fallback_page_range(linked_chunks)

        max_retries = settings.study_pack_max_retries
        total_attempts = 1 + max_retries
        pack: StudyPackPayload | None = None
        last_exc: Exception | None = None

        for attempt in range(1, total_attempts + 1):
            try:
                pack = await llm_provider.generate_structured(
                    prompt_name=prompt_name,
                    context=prompt_context,
                    response_model=StudyPackPayload,
                    thinking_budget=settings.gemini_diagnostic_thinking_budget,
                )
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt < total_attempts:
                    delay = settings.study_pack_retry_backoff_seconds * attempt
                    logger.warning(
                        "Study pack attempt %d/%d failed for workspace=%s node=%s (%s); retrying in %.2fs",
                        attempt,
                        total_attempts,
                        workspace_id,
                        node_id,
                        exc,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                logger.warning(
                    "Study pack generation failed after %d attempt(s) for workspace=%s node=%s: %s",
                    total_attempts,
                    workspace_id,
                    node_id,
                    exc,
                )

        if pack is None:
            assert last_exc is not None
            if origin == "study_pack":
                target_node.pack_status = "failed"
                _set_node_pack_error(target_node, _format_pack_error(last_exc))
                workspace.updated_at = utc_now()
                await session.commit()
                return 0
            raise last_exc

        # Re-check cap & strictly filter to requested formats
        filtered_questions = [
            q for q in pack.questions if q.question_type in format_set
        ][: settings.max_questions_per_concept_safety_cap]

        if overwrite_notes or not (target_node.notes_markdown and target_node.notes_markdown.strip()):
            target_node.notes_markdown = pack.notes_markdown.strip()

        from app.services.diagnostic import deduplicate_required_keywords

        save_lock = _get_workspace_save_lock(workspace.id)
        async with save_lock:
            latest_workspace_stems = await fetch_workspace_question_stems(
                session=session,
                workspace_id=workspace.id,
            )
            accepted_norms = [_normalize_stem_for_dedup(s) for s in latest_workspace_stems]
            accepted_tokens = [_tokenize_stem_for_dedup(n) for n in accepted_norms]

            inserted_count = 0
            skipped_duplicates = 0
            for q in filtered_questions:
                cand_norm = _normalize_stem_for_dedup(q.question_text)
                if _is_duplicate_stem(
                    cand_norm,
                    accepted_norms,
                    threshold=settings.question_dedup_threshold,
                    existing_token_sets=accepted_tokens,
                ):
                    skipped_duplicates += 1
                    continue
                accepted_norms.append(cand_norm)
                accepted_tokens.append(_tokenize_stem_for_dedup(cand_norm))

                clean_keywords = (
                    []
                    if q.question_type == "mcq"
                    else deduplicate_required_keywords(q.required_keywords)
                )
                session.add(
                    DiagnosticQuestion(
                        workspace_id=workspace.id,
                        node_id=target_node.id,
                        user_id=user_id_str,
                        question_type=q.question_type,
                        question_text=q.question_text,
                        options=q.options,
                        correct_answer=q.correct_answer,
                        accepted_answers=q.accepted_answers,
                        required_keywords=clean_keywords,
                        model_answer=q.model_answer,
                        source_page_range=(
                            None if is_syllabus_mode else (q.source_page_range or default_page_range)
                        ),
                        origin=origin,
                        micro_explanation=q.micro_explanation,
                    )
                )
                inserted_count += 1

            if skipped_duplicates > 0:
                logger.info(
                    "Study pack dedup skipped %d duplicate question(s) workspace=%s node=%s",
                    skipped_duplicates,
                    workspace.id,
                    target_node.id,
                )

            target_node.pack_status = "ready"
            _set_node_pack_error(target_node, None)
            workspace.updated_at = utc_now()
            await session.commit()
        return inserted_count


async def _refresh_workspace_pack_progress(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    base_progress: int = 30,
) -> None:
    """Recompute workspace.ingest_progress & stage from node pack_status counts."""
    async with session_factory() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            return

        status_rows = (
            await session.execute(
                select(ConceptNode.pack_status, func.count(ConceptNode.id))
                .where(ConceptNode.workspace_id == workspace_id)
                .group_by(ConceptNode.pack_status)
            )
        ).all()
        counts = {row[0]: int(row[1]) for row in status_rows}
        total = sum(counts.values())
        ready = counts.get("ready", 0)
        failed = counts.get("failed", 0)
        done = ready + failed

        if total == 0:
            workspace.ingest_progress = 100
            workspace.ingest_status = "completed"
            workspace.ingest_stage = "Completed"
        else:
            progress = base_progress + int(((100 - base_progress) * done) / total)
            workspace.ingest_progress = min(100, max(base_progress, progress))
            if done >= total:
                workspace.ingest_status = "completed"
                workspace.ingest_stage = (
                    f"Completed ({ready}/{total} study packs ready)"
                    if failed == 0
                    else f"Completed ({ready} ready, {failed} failed)"
                )
                workspace.ingest_progress = 100
            else:
                workspace.ingest_status = "processing"
                workspace.ingest_stage = f"Building study packs ({done}/{total})"
        workspace.updated_at = utc_now()
        await session.commit()


async def run_workspace_study_pack_pool(
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    ordered_node_ids: list[UUID],
    requested_formats: list[str] | None = None,
) -> None:
    """Run STUDY_PACK_CONCURRENCY parallel workers in topological order (priority-aware)."""
    if not ordered_node_ids:
        await _refresh_workspace_pack_progress(session_factory, workspace_id)
        return

    queue_state = _WorkspacePackQueue(
        queued_ids=list(ordered_node_ids),
        in_flight_ids=set(),
        active=True,
    )
    _workspace_queues[workspace_id] = queue_state

    async def _worker() -> None:
        while True:
            async with queue_state.lock:
                if not queue_state.queued_ids:
                    return
                next_node_id = queue_state.queued_ids.pop(0)
                queue_state.in_flight_ids.add(next_node_id)

            try:
                await build_single_concept_study_pack(
                    session_factory=session_factory,
                    llm_provider=llm_provider,
                    settings=settings,
                    workspace_id=workspace_id,
                    node_id=next_node_id,
                    requested_formats=requested_formats,
                    origin="study_pack",
                    overwrite_notes=True,
                )
                await _refresh_workspace_pack_progress(session_factory, workspace_id)
            finally:
                async with queue_state.lock:
                    queue_state.in_flight_ids.discard(next_node_id)

    worker_count = min(max(1, settings.study_pack_concurrency), len(ordered_node_ids))
    try:
        await asyncio.gather(*[_worker() for _ in range(worker_count)])
    finally:
        queue_state.active = False
        _workspace_queues.pop(workspace_id, None)
        await _refresh_workspace_pack_progress(session_factory, workspace_id)


async def bump_node_priority(
    workspace_id: UUID,
    node_id: UUID,
) -> bool:
    """Move a queued node to the front of its active workspace study pack queue."""
    state = _workspace_queues.get(workspace_id)
    if state is None or not state.active:
        return False
    async with state.lock:
        if node_id in state.queued_ids:
            state.queued_ids.remove(node_id)
            state.queued_ids.insert(0, node_id)
            return True
    return False


async def prioritize_node_study_pack(
    session: AsyncSession,
    workspace_id: UUID,
    node_id: UUID,
    owner_id: UUID | None = None,
) -> tuple[NodePrioritizeResponse, bool]:
    """Bump a queued node to the front of the queue, or flag that an immediate build is needed."""
    ws_stmt = select(Workspace).where(Workspace.id == workspace_id)
    if owner_id is not None:
        ws_stmt = ws_stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        from app.services.graph_builder import WorkspaceNotFoundError

        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    node = (
        await session.execute(
            select(ConceptNode).where(
                ConceptNode.id == node_id,
                ConceptNode.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if node is None:
        from app.services.diagnostic import DiagnosticNodeNotFoundError

        raise DiagnosticNodeNotFoundError(f"Concept node {node_id} not found in workspace.")

    has_notes = bool(node.notes_markdown and node.notes_markdown.strip())
    if node.pack_status == "ready" and has_notes:
        return (
            NodePrioritizeResponse(
                workspace_id=workspace_id,
                node_id=node_id,
                pack_status=node.pack_status,
                prioritized=False,
                message="Study pack is already ready.",
            ),
            False,
        )
    if node.pack_status == "building":
        return (
            NodePrioritizeResponse(
                workspace_id=workspace_id,
                node_id=node_id,
                pack_status=node.pack_status,
                prioritized=False,
                message="Study pack is currently building.",
            ),
            False,
        )

    bumped = await bump_node_priority(workspace_id, node_id)
    if bumped:
        return (
            NodePrioritizeResponse(
                workspace_id=workspace_id,
                node_id=node_id,
                pack_status=node.pack_status,
                prioritized=True,
                message="Moved to the front of the background queue.",
            ),
            False,
        )

    # Pool is not active and node is queued/failed -> trigger single-node background build
    node.pack_status = "queued"
    _set_node_pack_error(node, None)
    await session.commit()
    return (
        NodePrioritizeResponse(
            workspace_id=workspace_id,
            node_id=node_id,
            pack_status="queued",
            prioritized=True,
            message="Scheduled immediate background study pack build.",
        ),
        True,
    )


async def retry_node_study_pack(
    session: AsyncSession,
    workspace_id: UUID,
    node_id: UUID,
    owner_id: UUID | None = None,
) -> tuple[NodeRetryPackResponse, bool]:
    """Retry building a failed (or empty queued) concept study pack for an owned workspace."""
    ws_stmt = select(Workspace).where(Workspace.id == workspace_id)
    if owner_id is not None:
        ws_stmt = ws_stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        from app.services.graph_builder import WorkspaceNotFoundError

        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    node = (
        await session.execute(
            select(ConceptNode).where(
                ConceptNode.id == node_id,
                ConceptNode.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if node is None:
        from app.services.diagnostic import DiagnosticNodeNotFoundError

        raise DiagnosticNodeNotFoundError(f"Concept node {node_id} not found in workspace.")

    if node.pack_status == "building":
        return (
            NodeRetryPackResponse(
                workspace_id=workspace_id,
                node_id=node_id,
                pack_status=node.pack_status,
                pack_error=None,
                scheduled=False,
                message="Study pack is already building.",
            ),
            False,
        )

    bumped = await bump_node_priority(workspace_id, node_id)
    if bumped:
        _set_node_pack_error(node, None)
        await session.commit()
        return (
            NodeRetryPackResponse(
                workspace_id=workspace_id,
                node_id=node_id,
                pack_status=node.pack_status,
                pack_error=None,
                scheduled=True,
                message="Retry queued at the front of the background builder.",
            ),
            False,
        )

    node.pack_status = "queued"
    _set_node_pack_error(node, None)
    await session.commit()
    return (
        NodeRetryPackResponse(
            workspace_id=workspace_id,
            node_id=node_id,
            pack_status="queued",
            pack_error=None,
            scheduled=True,
            message="Retrying study pack generation in the background.",
        ),
        True,
    )


async def generate_format_questions_for_node(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    node_id: UUID,
    question_type: QuestionType,
    owner_id: UUID | None = None,
) -> NodeGenerateFormatResponse:
    """On-demand generation of a single question format from saved source_chunks."""
    ws_stmt = select(Workspace).where(Workspace.id == workspace_id)
    if owner_id is not None:
        ws_stmt = ws_stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        from app.services.graph_builder import WorkspaceNotFoundError

        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    node = (
        await session.execute(
            select(ConceptNode).where(
                ConceptNode.id == node_id,
                ConceptNode.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if node is None:
        from app.services.diagnostic import DiagnosticNodeNotFoundError

        raise DiagnosticNodeNotFoundError(f"Concept node {node_id} not found in workspace.")

    chunk_count = int(
        (
            await session.execute(
                select(func.count(SourceChunk.id)).where(
                    SourceChunk.workspace_id == workspace_id
                )
            )
        ).scalar_one()
    )
    if chunk_count == 0:
        raise EmptyGenerationError(
            "No saved PDF source chunks found for this workspace (legacy upload). "
            "Please re-upload the syllabus PDF to generate new question formats."
        )

    generated_count = await build_single_concept_study_pack(
        session_factory=session_factory,
        llm_provider=llm_provider,
        settings=settings,
        workspace_id=workspace_id,
        node_id=node_id,
        requested_formats=[question_type],
        origin="on_demand",
        overwrite_notes=False,
    )
    if generated_count <= 0:
        readable_fmt = question_type.replace("_", " ")
        raise EmptyGenerationError(
            f"No {readable_fmt} questions could be generated from this topic's saved material "
            "(the model returned 0 usable questions). Please try again or pick another format."
        )

    # Ensure workspace.enabled_question_types records the newly generated format
    current_formats = list(workspace.enabled_question_types or [])
    if question_type not in current_formats:
        current_formats.append(question_type)
        workspace.enabled_question_types = current_formats
        workspace.updated_at = utc_now()
        await session.commit()

    user_id_str = str(owner_id) if owner_id is not None else (
        str(workspace.owner_id) if workspace.owner_id is not None else "canonical"
    )
    total_count = int(
        (
            await session.execute(
                select(func.count(DiagnosticQuestion.id)).where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id_str,
                    DiagnosticQuestion.question_type == question_type,
                )
            )
        ).scalar_one()
    )

    return NodeGenerateFormatResponse(
        workspace_id=workspace_id,
        node_id=node_id,
        question_type=question_type,
        generated_count=generated_count,
        total_count_for_format=total_count,
    )


def _shuffle_mcq_options(
    options: list[str],
    correct_answer: str,
    rng: random.Random | None = None,
) -> tuple[list[str], str]:
    """Shuffle MCQ options uniformly while keeping correct_answer pointing to the exact matching text."""
    shuffled = list(options)
    if len(shuffled) >= 2:
        (rng or random).shuffle(shuffled)
    return shuffled, correct_answer


async def generate_more_questions_for_node(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    node_id: UUID,
    question_type: QuestionType,
    count: int,
    focus_hint: str | None = None,
    owner_id: UUID | None = None,
    rng: random.Random | None = None,
) -> NodeGenerateMoreResponse:
    """Generate non-duplicate on-demand questions for one (node, question_type) tab."""
    if count < 1 or count > settings.max_generate_more_count:
        raise GenerateMoreLimitError(
            f"count must be between 1 and {settings.max_generate_more_count}."
        )

    ws_stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
            selectinload(Workspace.source_chunks),
        )
    )
    if owner_id is not None:
        ws_stmt = ws_stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        from app.services.graph_builder import WorkspaceNotFoundError

        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    target_node = next((n for n in workspace.concept_nodes if n.id == node_id), None)
    if target_node is None:
        from app.services.diagnostic import DiagnosticNodeNotFoundError

        raise DiagnosticNodeNotFoundError(f"Concept node {node_id} not found in workspace.")

    source_mode = workspace.source_mode or "notes"
    is_syllabus_mode = source_mode == "syllabus"
    linked_chunks = resolve_scoped_chunks_for_node(target_node, list(workspace.source_chunks))
    if not is_syllabus_mode and not linked_chunks:
        raise EmptyGenerationError(
            "No saved PDF source chunks found for this workspace (legacy upload). "
            "Please re-upload the syllabus PDF to generate more questions."
        )

    user_id_str = (
        str(owner_id)
        if owner_id is not None
        else (str(workspace.owner_id) if workspace.owner_id is not None else "canonical")
    )

    existing_rows = await fetch_workspace_question_stems(
        session=session,
        workspace_id=workspace_id,
        prioritize_node_id=node_id,
    )

    existing_norms = [_normalize_stem_for_dedup(text) for text in existing_rows]
    existing_tokens = [_tokenize_stem_for_dedup(norm) for norm in existing_norms]
    existing_questions_text = format_do_not_repeat_stems(
        existing_rows,
        settings.max_existing_questions_for_dedup,
    )

    clean_focus = (focus_hint or "").strip()
    if len(clean_focus) > settings.max_focus_hint_chars:
        clean_focus = clean_focus[: settings.max_focus_hint_chars].rstrip()

    dag, node_by_key = _load_dag_from_workspace(workspace)
    module_hint = str((target_node.metadata_json or {}).get("module") or "").strip()
    resolved_level = (
        workspace.difficulty_level or settings.default_difficulty_level or "auto"
    ).strip().lower()

    prompt_context: dict[str, Any] = {
        "module_hint": module_hint or "Course Syllabus",
        "concept_key": target_node.concept_key,
        "concept_name": target_node.name,
        "concept_description": target_node.description or "No additional description.",
        "prerequisite_context": _build_prerequisite_context(target_node, dag, node_by_key),
        "target_question_type": question_type,
        "requested_count": count,
        "mcq_option_count": settings.default_mcq_options_count,
        "source_mode": source_mode,
        "difficulty_level": resolved_level,
        "reference_style_summary": (workspace.reference_style_summary or "").strip()
        or "None provided.",
        "focus_hint": clean_focus or "None provided.",
        "existing_questions": existing_questions_text,
        "do_not_repeat": existing_questions_text,
        "source_chunks_text": format_source_chunks_for_prompt(linked_chunks),
    }

    batch = await llm_provider.generate_structured(
        prompt_name=GENERATE_MORE_QUESTIONS_PROMPT_NAME,
        context=prompt_context,
        response_model=FormatQuestionsPayload,
        thinking_budget=settings.gemini_diagnostic_thinking_budget,
    )

    from app.services.diagnostic import _to_public_question, deduplicate_required_keywords

    default_page_range = None if is_syllabus_mode else _fallback_page_range(linked_chunks)
    accepted_norms = list(existing_norms)
    accepted_tokens = list(existing_tokens)
    inserted_rows: list[DiagnosticQuestion] = []
    skipped_duplicates = 0

    for q in batch.questions:
        if q.question_type != question_type:
            continue
        if len(inserted_rows) >= count:
            break
        norm_stem = _normalize_stem_for_dedup(q.question_text)
        if _is_duplicate_stem(
            norm_stem,
            accepted_norms,
            threshold=settings.question_dedup_threshold,
            existing_token_sets=accepted_tokens,
        ):
            skipped_duplicates += 1
            continue
        accepted_norms.append(norm_stem)
        accepted_tokens.append(_tokenize_stem_for_dedup(norm_stem))

        options = list(q.options or [])
        correct_answer = q.correct_answer
        if question_type == "mcq":
            options, correct_answer = _shuffle_mcq_options(options, correct_answer, rng=rng)
            clean_keywords: list[str] = []
        else:
            clean_keywords = deduplicate_required_keywords(q.required_keywords)

        row = DiagnosticQuestion(
            workspace_id=workspace.id,
            node_id=target_node.id,
            user_id=user_id_str,
            question_type=question_type,
            question_text=q.question_text.strip(),
            options=options,
            correct_answer=correct_answer,
            accepted_answers=list(q.accepted_answers or []),
            required_keywords=clean_keywords,
            model_answer=q.model_answer,
            source_page_range=(
                None if is_syllabus_mode else (q.source_page_range or default_page_range)
            ),
            origin="on_demand",
            micro_explanation=q.micro_explanation.strip(),
        )
        session.add(row)
        inserted_rows.append(row)

    if not inserted_rows:
        readable_fmt = question_type.replace("_", " ")
        raise EmptyGenerationError(
            f"No new non-duplicate {readable_fmt} questions could be generated right now. "
            "Try adding a short focus hint or switching formats."
        )

    current_formats = list(workspace.enabled_question_types or [])
    if question_type not in current_formats:
        current_formats.append(question_type)
        workspace.enabled_question_types = current_formats
    workspace.updated_at = utc_now()

    await session.commit()
    for row in inserted_rows:
        await session.refresh(row)

    total_for_format = int(
        (
            await session.execute(
                select(func.count(DiagnosticQuestion.id)).where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id_str,
                    DiagnosticQuestion.question_type == question_type,
                )
            )
        ).scalar_one()
    )
    total_node_questions = int(
        (
            await session.execute(
                select(func.count(DiagnosticQuestion.id)).where(
                    DiagnosticQuestion.workspace_id == workspace_id,
                    DiagnosticQuestion.node_id == node_id,
                    DiagnosticQuestion.user_id == user_id_str,
                )
            )
        ).scalar_one()
    )

    return NodeGenerateMoreResponse(
        workspace_id=workspace_id,
        node_id=node_id,
        question_type=question_type,
        generated_count=len(inserted_rows),
        total_count_for_format=total_for_format,
        total_node_questions=total_node_questions,
        skipped_duplicates=skipped_duplicates,
        questions=[_to_public_question(row, target_node) for row in inserted_rows],
    )
