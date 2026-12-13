"""Bayesian Knowledge Tracing (BKT), recursive root-gap diagnostic, and dynamic questioning."""

from uuid import UUID

import networkx as nx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.llm import LLMProvider
from app.models.base import utc_now
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.prerequisite_edge import PrerequisiteEdge
from app.models.user_mastery import UserMastery
from app.models.workspace import Workspace
from app.schemas.diagnostic import (
    DiagnosticNextRequest,
    DiagnosticNextResponse,
    DiagnosticQuestionPublic,
    DiagnosticSubmitRequest,
    DiagnosticSubmitResponse,
    GeneratedQuestionPayload,
    RootGapStep,
)
from app.schemas.workspace import WorkspaceBKTSettings
from app.services.graph_builder import WorkspaceNotFoundError

GENERATE_QUESTION_PROMPT_NAME = "generate_question"


class DiagnosticNodeNotFoundError(Exception):
    """Raised when a target or failed concept node does not exist in the workspace."""


class DiagnosticQuestionNotFoundError(Exception):
    """Raised when a submitted diagnostic question ID does not exist in the workspace."""


class DiagnosticQuestionOwnershipError(Exception):
    """Raised when a user submits an answer to another user's diagnostic question."""


class DiagnosticQuestionAlreadyAnsweredError(Exception):
    """Raised when a learner attempts to submit an already-graded diagnostic question."""


def resolve_workspace_bkt_settings(workspace: Workspace) -> WorkspaceBKTSettings:
    """Resolve WorkspaceBKTSettings from workspace_settings row with JSONB fallback."""
    if workspace.bkt_settings_row is not None:
        row = workspace.bkt_settings_row
        return WorkspaceBKTSettings(
            p_init=row.p_init,
            p_transit=row.p_transit,
            p_slip=row.p_slip,
            p_guess=row.p_guess,
            mastery_threshold=row.mastery_threshold,
        )
    return WorkspaceBKTSettings.model_validate(workspace.settings)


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


def grade_answer(question: DiagnosticQuestion, user_answer: str) -> bool:
    """Grade a learner's response against persisted ground-truth answer metadata."""
    normalized_user = _normalize_text(user_answer)
    if not normalized_user:
        return False

    normalized_correct = _normalize_text(question.correct_answer)
    if question.question_type == "mcq":
        if normalized_user == normalized_correct:
            return True
        if len(normalized_user) == 1 and "a" <= normalized_user <= "z":
            idx = ord(normalized_user) - ord("a")
            if 0 <= idx < len(question.options):
                return _normalize_text(question.options[idx]) == normalized_correct
        return False

    accepted = [_normalize_text(ans) for ans in question.accepted_answers]
    if normalized_correct not in accepted:
        accepted.append(normalized_correct)
    return normalized_user in accepted


async def _load_workspace_with_graph(
    session: AsyncSession,
    workspace_id: UUID,
) -> Workspace:
    """Load a Workspace with its settings, concept nodes, and prerequisite edges."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes),
            selectinload(Workspace.prerequisite_edges),
        )
    )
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


async def generate_next_diagnostic(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    request: DiagnosticNextRequest,
) -> DiagnosticNextResponse:
    """Select the next concept node, generate a diagnostic question via LLM, and persist it."""
    workspace = await _load_workspace_with_graph(session, workspace_id)
    bkt = resolve_workspace_bkt_settings(workspace)
    dag, node_by_key, node_by_id = build_workspace_dag(
        workspace.concept_nodes,
        workspace.prerequisite_edges,
    )
    mastery_by_key, _ = await _load_user_mastery_map(
        session=session,
        workspace_id=workspace_id,
        user_id=request.user_id,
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
            user_id=request.user_id,
            all_mastered=True,
            selection_reason=selection_reason,
            question=None,
        )

    prereq_keys = sorted(dag.predecessors(target_node.concept_key))
    if prereq_keys:
        prereq_lines = [
            f"- {node_by_key[pk].name} ({pk}): {node_by_key[pk].description or 'No description'}"
            for pk in prereq_keys
        ]
        prerequisite_context = "\n".join(prereq_lines)
    else:
        prerequisite_context = "None (foundational root concept)."

    target_q_type = request.question_type or settings.default_question_type
    generated = await llm_provider.generate_structured(
        prompt_name=GENERATE_QUESTION_PROMPT_NAME,
        context={
            "concept_key": target_node.concept_key,
            "concept_name": target_node.name,
            "concept_description": target_node.description or "No additional description.",
            "prerequisite_context": prerequisite_context,
            "target_question_type": target_q_type,
            "mcq_option_count": settings.default_mcq_options_count,
            "root_gap_context": root_gap_context,
        },
        response_model=GeneratedQuestionPayload,
    )

    question_row = DiagnosticQuestion(
        workspace_id=workspace.id,
        node_id=target_node.id,
        user_id=request.user_id,
        question_type=generated.question_type,
        question_text=generated.question_text,
        options=generated.options,
        correct_answer=generated.correct_answer,
        accepted_answers=generated.accepted_answers,
        micro_explanation=generated.micro_explanation,
    )
    session.add(question_row)
    await session.commit()
    await session.refresh(question_row)

    return DiagnosticNextResponse(
        workspace_id=workspace.id,
        user_id=request.user_id,
        all_mastered=False,
        selection_reason=selection_reason,
        question=DiagnosticQuestionPublic(
            question_id=question_row.id,
            node_id=target_node.id,
            concept_key=target_node.concept_key,
            concept_name=target_node.name,
            question_type=generated.question_type,
            question_text=question_row.question_text,
            options=question_row.options,
        ),
    )


async def submit_diagnostic_answer(
    session: AsyncSession,
    workspace_id: UUID,
    request: DiagnosticSubmitRequest,
) -> DiagnosticSubmitResponse:
    """Grade an answer, apply BKT mastery update, and return root-gap trace if incorrect."""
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
    if question.user_id != request.user_id:
        raise DiagnosticQuestionOwnershipError(
            "Diagnostic question belongs to a different user_id."
        )
    if question.is_answered:
        raise DiagnosticQuestionAlreadyAnsweredError(
            f"Diagnostic question {request.question_id} has already been answered."
        )

    workspace = await _load_workspace_with_graph(session, workspace_id)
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
        user_id=request.user_id,
        nodes=workspace.concept_nodes,
        bkt=bkt,
    )

    is_correct = grade_answer(question, request.user_answer)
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
            user_id=request.user_id,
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

    await session.commit()

    return DiagnosticSubmitResponse(
        workspace_id=workspace.id,
        user_id=request.user_id,
        question_id=question.id,
        node_id=target_node.id,
        concept_key=target_node.concept_key,
        is_correct=is_correct,
        correct_answer=question.correct_answer,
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
