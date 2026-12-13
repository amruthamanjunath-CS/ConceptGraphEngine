"""Unit tests for BKT probability math, multi-hop root-gap traversal, and prompt/schema validation."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.llm import load_prompt
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.prerequisite_edge import PrerequisiteEdge
from app.schemas.diagnostic import GeneratedQuestionPayload
from app.schemas.workspace import WorkspaceBKTSettings
from app.services.diagnostic import (
    build_workspace_dag,
    find_root_knowledge_gap,
    grade_answer,
    update_bkt_mastery,
)


def _make_bkt(**overrides: float) -> WorkspaceBKTSettings:
    params = {
        "p_init": 0.25,
        "p_transit": 0.15,
        "p_slip": 0.10,
        "p_guess": 0.20,
        "mastery_threshold": 0.85,
    }
    params.update(overrides)
    return WorkspaceBKTSettings(**params)


def test_bkt_correct_and_incorrect_math() -> None:
    """Verify exact Bayesian Knowledge Tracing posterior + transition updates."""
    bkt = _make_bkt(p_init=0.25, p_transit=0.15, p_slip=0.10, p_guess=0.20)

    # Correct: posterior = (0.25 * 0.9) / (0.25 * 0.9 + 0.75 * 0.2) = 0.225 / 0.375 = 0.6
    # Next = 0.6 + (1 - 0.6) * 0.15 = 0.66
    updated_correct = update_bkt_mastery(0.25, is_correct=True, bkt=bkt)
    assert updated_correct == pytest.approx(0.66, rel=1e-6)

    # Incorrect: posterior = (0.25 * 0.1) / (0.25 * 0.1 + 0.75 * 0.8) = 0.025 / 0.625 = 0.04
    # Next = 0.04 + (1 - 0.04) * 0.15 = 0.184
    updated_incorrect = update_bkt_mastery(0.25, is_correct=False, bkt=bkt)
    assert updated_incorrect == pytest.approx(0.184, rel=1e-6)


def test_bkt_boundary_guards_and_convergence() -> None:
    """BKT should handle zero-denominator edge cases and converge above threshold."""
    zero_bkt = _make_bkt(p_slip=0.0, p_guess=0.0, p_transit=0.1)
    # prior=1.0, is_correct=False => denominator is 0; fallback posterior=1.0 -> 1.0
    assert update_bkt_mastery(1.0, is_correct=False, bkt=zero_bkt) == pytest.approx(1.0)
    # prior=0.0, is_correct=True => denominator is 0; fallback posterior=0.0 -> 0.1
    assert update_bkt_mastery(0.0, is_correct=True, bkt=zero_bkt) == pytest.approx(0.1)

    bkt = _make_bkt()
    p = bkt.p_init
    for _ in range(4):
        p = update_bkt_mastery(p, is_correct=True, bkt=bkt)
    assert p >= bkt.mastery_threshold


def _make_synthetic_dag():
    ws_id = uuid4()
    nodes = [
        ConceptNode(id=uuid4(), workspace_id=ws_id, concept_key=k, name=f"Name {k}", description="")
        for k in ("k1", "k2", "k3", "k4", "k5")
    ]
    by_key = {n.concept_key: n for n in nodes}
    # Chain k1 -> k2 -> k3 -> k4, plus side branch k5 -> k3 (weight 0.95 vs k2->k3 weight 0.6)
    edges = [
        PrerequisiteEdge(
            id=uuid4(),
            workspace_id=ws_id,
            source_node_id=by_key["k1"].id,
            target_node_id=by_key["k2"].id,
            weight=0.9,
            rationale="",
        ),
        PrerequisiteEdge(
            id=uuid4(),
            workspace_id=ws_id,
            source_node_id=by_key["k2"].id,
            target_node_id=by_key["k3"].id,
            weight=0.6,
            rationale="",
        ),
        PrerequisiteEdge(
            id=uuid4(),
            workspace_id=ws_id,
            source_node_id=by_key["k3"].id,
            target_node_id=by_key["k4"].id,
            weight=0.8,
            rationale="",
        ),
        PrerequisiteEdge(
            id=uuid4(),
            workspace_id=ws_id,
            source_node_id=by_key["k5"].id,
            target_node_id=by_key["k3"].id,
            weight=0.95,
            rationale="",
        ),
    ]
    return build_workspace_dag(nodes, edges)


def test_find_root_knowledge_gap_multihop_and_partial_mastery() -> None:
    """Backward traversal should isolate deepest unmastered prerequisite and stop at mastered ones."""
    dag, node_by_key, _ = _make_synthetic_dag()
    bkt = _make_bkt(p_init=0.25, mastery_threshold=0.85)

    # All unmastered: deepest path from k4 goes k4 -> k3 -> k2 -> k1 (depth 3)
    mastery_all_low = {k: 0.25 for k in node_by_key}
    root_gap, trace = find_root_knowledge_gap(dag, node_by_key, "k4", mastery_all_low, bkt)
    assert root_gap.concept_key == "k1"
    assert root_gap.depth == 3
    assert [step.concept_key for step in trace] == ["k4", "k3", "k2", "k1"]

    # When k1 is mastered, k2 and k5 are both at depth 2; tie-break picks k5 (weight 0.95 > 0.6)
    mastery_k1_done = {k: 0.25 for k in node_by_key}
    mastery_k1_done["k1"] = 0.90
    root_gap_2, trace_2 = find_root_knowledge_gap(dag, node_by_key, "k4", mastery_k1_done, bkt)
    assert root_gap_2.concept_key == "k5"
    assert root_gap_2.depth == 2
    assert [step.concept_key for step in trace_2] == ["k4", "k3", "k5"]

    # When both k1 and k5 are mastered, deepest unmastered branch from k4 stops at k2 (depth 2)
    mastery_k1_k5_done = dict(mastery_k1_done)
    mastery_k1_k5_done["k5"] = 0.90
    root_gap_2b, trace_2b = find_root_knowledge_gap(dag, node_by_key, "k4", mastery_k1_k5_done, bkt)
    assert root_gap_2b.concept_key == "k2"
    assert root_gap_2b.depth == 2
    assert [step.concept_key for step in trace_2b] == ["k4", "k3", "k2"]

    # When k1, k2, and k5 are mastered, failing k4 isolates k3 (depth 1)
    mastery_k3_gap = {k: 0.90 for k in node_by_key}
    mastery_k3_gap["k3"] = 0.30
    mastery_k3_gap["k4"] = 0.20
    root_gap_3, trace_3 = find_root_knowledge_gap(dag, node_by_key, "k4", mastery_k3_gap, bkt)
    assert root_gap_3.concept_key == "k3"
    assert root_gap_3.depth == 1
    assert [step.concept_key for step in trace_3] == ["k4", "k3"]

    # When all prerequisites are mastered, failed node itself is the gap (depth 0)
    mastery_only_k4 = {k: 0.92 for k in node_by_key}
    mastery_only_k4["k4"] = 0.20
    root_gap_0, trace_0 = find_root_knowledge_gap(dag, node_by_key, "k4", mastery_only_k4, bkt)
    assert root_gap_0.concept_key == "k4"
    assert root_gap_0.depth == 0
    assert [step.concept_key for step in trace_0] == ["k4"]


def test_generate_question_prompt_and_payload_validation(test_settings) -> None:
    """Prompt file should render cleanly and GeneratedQuestionPayload should validate options."""
    rendered = load_prompt(
        test_settings.prompts_dir,
        "generate_question",
        {
            "concept_key": "k1",
            "concept_name": "Concept K1",
            "concept_description": "Foundational topic",
            "prerequisite_context": "None",
            "target_question_type": "mcq",
            "mcq_option_count": test_settings.default_mcq_options_count,
            "root_gap_context": "Check foundation.",
        },
    )
    assert "Concept K1" in rendered
    assert str(test_settings.default_mcq_options_count) in rendered

    valid_mcq = GeneratedQuestionPayload(
        question_type="mcq",
        question_text="Which statement holds?",
        options=["Option One", "Option Two", "Option Three", "Option Four"],
        correct_answer="option two",
        micro_explanation="Option Two captures the core invariant.",
    )
    assert valid_mcq.correct_answer == "Option Two"

    with pytest.raises(ValidationError):
        GeneratedQuestionPayload(
            question_type="mcq",
            question_text="Invalid MCQ?",
            options=["Alpha", "Beta"],
            correct_answer="Gamma",
            micro_explanation="Mismatch",
        )

    short_ans = GeneratedQuestionPayload(
        question_type="short_answer",
        question_text="Name the principle.",
        options=["ignored"],
        correct_answer="Conservation",
        accepted_answers=["energy conservation"],
        micro_explanation="Energy remains constant.",
    )
    assert short_ans.options == []
    assert "Conservation" in short_ans.accepted_answers


def test_grade_answer_mcq_letters_and_short_answer() -> None:
    """grade_answer should match exact text, MCQ option letters, and accepted short answers."""
    mcq = DiagnosticQuestion(
        id=uuid4(),
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="mcq",
        question_text="Q?",
        options=["First", "Second", "Third", "Fourth"],
        correct_answer="Second",
        accepted_answers=[],
        micro_explanation="Because Second.",
        created_at=datetime.now(timezone.utc),
    )
    assert grade_answer(mcq, "Second") is True
    assert grade_answer(mcq, "b") is True
    assert grade_answer(mcq, "A") is False
    assert grade_answer(mcq, "Third") is False

    short_q = DiagnosticQuestion(
        id=uuid4(),
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="short_answer",
        question_text="Q?",
        options=[],
        correct_answer="Bayes Theorem",
        accepted_answers=["Bayes Theorem", "Bayes' Rule"],
        micro_explanation="Updates posteriors.",
        created_at=datetime.now(timezone.utc),
    )
    assert grade_answer(short_q, "  bayes'   rule ") is True
    assert grade_answer(short_q, "other") is False
