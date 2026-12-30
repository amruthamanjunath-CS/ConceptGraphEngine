"""Tests for PyMuPDF extraction, NetworkX cycle breaking, and Postgres/SQLite persistence."""

from typing import Any
from uuid import uuid4

import networkx as nx
import pytest

from app.core.llm import LLMProvider
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.schemas.workspace import WorkspaceBKTSettingsOverride
from app.services.graph_builder import (
    SyllabusExtractionError,
    WorkspaceNotFoundError,
    enforce_dag,
    extract_text_from_pdf,
    get_workspace_graph,
    ingest_syllabus,
)
from tests.conftest import build_pdf_bytes


class _FakeLLMProvider(LLMProvider):
    """Deterministic fake LLMProvider returning a supplied SyllabusGraphPayload."""

    def __init__(self, settings, payload: SyllabusGraphPayload) -> None:
        super().__init__(settings)
        self._payload = payload
        self.received_context: dict[str, Any] | None = None

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ):
        self.received_context = context
        return response_model.model_validate(self._payload.model_dump())


def test_extract_text_from_pdf_valid_and_error_cases(test_settings) -> None:
    """extract_text_from_pdf should parse multi-page PDFs and reject invalid inputs."""
    pdf_bytes = build_pdf_bytes(["Unit 1: Foundations", "Unit 2: Applications"])
    text = extract_text_from_pdf(pdf_bytes, max_bytes=test_settings.max_pdf_upload_bytes)
    assert "Unit 1: Foundations" in text
    assert "Unit 2: Applications" in text

    with pytest.raises(SyllabusExtractionError, match="empty"):
        extract_text_from_pdf(b"", max_bytes=test_settings.max_pdf_upload_bytes)

    with pytest.raises(SyllabusExtractionError, match="maximum"):
        extract_text_from_pdf(pdf_bytes, max_bytes=10)

    with pytest.raises(SyllabusExtractionError, match="Invalid"):
        extract_text_from_pdf(b"not-a-pdf", max_bytes=test_settings.max_pdf_upload_bytes)

    blank_pdf = build_pdf_bytes([""])
    with pytest.raises(SyllabusExtractionError, match="no extractable text"):
        extract_text_from_pdf(blank_pdf, max_bytes=test_settings.max_pdf_upload_bytes)


def test_enforce_dag_breaks_cycles_by_dropping_lowest_weight_edge() -> None:
    """enforce_dag should drop the lowest-weight edge in each cycle and preserve a strict DAG."""
    nodes = [
        ConceptNodePayload(concept_key="alpha", name="Alpha"),
        ConceptNodePayload(concept_key="beta", name="Beta"),
        ConceptNodePayload(concept_key="gamma", name="Gamma"),
    ]
    edges = [
        PrerequisiteEdgePayload(source_key="alpha", target_key="beta", weight=0.9, rationale="core"),
        PrerequisiteEdgePayload(source_key="beta", target_key="gamma", weight=0.25, rationale="weak"),
        PrerequisiteEdgePayload(source_key="gamma", target_key="alpha", weight=0.85, rationale="strong"),
        # Extra 2-cycle between alpha and beta where beta->alpha is weaker
        PrerequisiteEdgePayload(source_key="beta", target_key="alpha", weight=0.15, rationale="noise"),
        # Self-loop and unknown target should also be dropped
        PrerequisiteEdgePayload(source_key="alpha", target_key="alpha", weight=0.5, rationale="loop"),
        PrerequisiteEdgePayload(source_key="alpha", target_key="missing", weight=0.5, rationale="dangling"),
    ]
    payload = SyllabusGraphPayload(title="Cycle Test", nodes=nodes, edges=edges)

    clean_payload, dropped = enforce_dag(payload)

    nx_graph = nx.DiGraph()
    for node in clean_payload.nodes:
        nx_graph.add_node(node.concept_key)
    for edge in clean_payload.edges:
        nx_graph.add_edge(edge.source_key, edge.target_key, weight=edge.weight)

    assert nx.is_directed_acyclic_graph(nx_graph)
    remaining_pairs = {(e.source_key, e.target_key) for e in clean_payload.edges}
    assert ("alpha", "beta") in remaining_pairs
    assert ("gamma", "alpha") in remaining_pairs
    assert ("beta", "alpha") not in remaining_pairs
    assert ("beta", "gamma") not in remaining_pairs

    dropped_pairs = {(d.source_key, d.target_key) for d in dropped}
    assert ("beta", "alpha") in dropped_pairs
    assert ("beta", "gamma") in dropped_pairs
    assert ("alpha", "alpha") in dropped_pairs
    assert ("alpha", "missing") in dropped_pairs


async def test_ingest_and_get_workspace_graph_roundtrip(db_session, test_settings) -> None:
    """ingest_syllabus should extract PDF, resolve cycles, persist DAG, and read it back."""
    cyclic_payload = SyllabusGraphPayload(
        title="Synthetic Syllabus",
        nodes=[
            ConceptNodePayload(concept_key="c1", name="Concept 1", difficulty_tier=1, tags=["core"]),
            ConceptNodePayload(concept_key="c2", name="Concept 2", difficulty_tier=2),
        ],
        edges=[
            PrerequisiteEdgePayload(source_key="c1", target_key="c2", weight=0.95, rationale="required"),
            PrerequisiteEdgePayload(source_key="c2", target_key="c1", weight=0.10, rationale="spurious"),
        ],
    )
    fake_llm = _FakeLLMProvider(test_settings, cyclic_payload)
    pdf_bytes = build_pdf_bytes(["Module 1 covers Concept 1 before Concept 2."])

    ingest_res = await ingest_syllabus(
        session=db_session,
        llm_provider=fake_llm,
        settings=test_settings,
        pdf_bytes=pdf_bytes,
        filename="module1.pdf",
        title_override="Custom Title",
        bkt_overrides=WorkspaceBKTSettingsOverride(p_init=0.35),
    )

    assert ingest_res.title == "Custom Title"
    assert ingest_res.node_count == 2
    assert ingest_res.edge_count == 1
    assert len(ingest_res.dropped_edges) == 1
    assert ingest_res.dropped_edges[0].source_key == "c2"
    assert ingest_res.settings.p_init == 0.35
    assert fake_llm.received_context is not None
    assert "Module 1 covers Concept 1" in fake_llm.received_context["syllabus_text"]

    graph_res = await get_workspace_graph(db_session, ingest_res.workspace_id)
    assert graph_res.workspace_id == ingest_res.workspace_id
    assert graph_res.topological_order == ["c1", "c2"]
    assert len(graph_res.nodes) == 2
    assert len(graph_res.edges) == 1
    assert graph_res.edges[0].source_key == "c1"
    assert graph_res.edges[0].target_key == "c2"


async def test_get_workspace_graph_missing_raises(db_session) -> None:
    """Requesting a nonexistent workspace ID should raise WorkspaceNotFoundError."""
    with pytest.raises(WorkspaceNotFoundError):
        await get_workspace_graph(db_session, uuid4())


async def test_zero_unmapped_source_chunks_on_boundary_omission(
    db_session, test_settings, caplog
) -> None:
    """Unmapped boundary source_chunks are logged and attached to the nearest relevant node."""
    import logging

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.concept_node import ConceptNode
    from app.models.source_chunk import SourceChunk

    # 3 distinct pages forced into 3 chunks via tight source_chunk_max_chars
    tight_settings = test_settings.model_copy(update={"source_chunk_max_chars": 80})
    page_0 = "Module 1: Linear Algebra\nVectors and matrices define linear vector spaces."
    page_1 = "Module 2: Eigenvalues Bridge\nCharacteristic polynomial eigenvalue trace."
    page_2 = "Module 3: Optimization\nGradient descent minimizes convex loss functions."
    pdf_bytes = build_pdf_bytes([page_0, page_1, page_2])

    # Fake LLM deliberately maps only chunk 0 and chunk 2, skipping middle boundary chunk 1
    payload = SyllabusGraphPayload(
        title="Math Course",
        nodes=[
            ConceptNodePayload(
                concept_key="linear_algebra",
                name="Linear Algebra",
                description="Vectors, matrices, eigenvalues, and characteristic polynomial.",
                source_chunk_indices=[0],
            ),
            ConceptNodePayload(
                concept_key="optimization",
                name="Optimization",
                description="Gradient descent and loss minimization.",
                source_chunk_indices=[2],
            ),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="linear_algebra",
                target_key="optimization",
                weight=0.8,
                rationale="Linear algebra supports optimization.",
            )
        ],
    )
    fake_llm = _FakeLLMProvider(tight_settings, payload)

    with caplog.at_level(logging.WARNING, logger="app.services.graph_builder"):
        ingest_res = await ingest_syllabus(
            session=db_session,
            llm_provider=fake_llm,
            settings=tight_settings,
            pdf_bytes=pdf_bytes,
            filename="math.pdf",
        )

    assert ingest_res.chunk_count >= 3
    assert any("Unmapped source_chunk detected" in rec.message for rec in caplog.records)

    chunks = (
        await db_session.execute(
            select(SourceChunk).where(SourceChunk.workspace_id == ingest_res.workspace_id)
        )
    ).scalars().all()
    nodes = (
        await db_session.execute(
            select(ConceptNode)
            .where(ConceptNode.workspace_id == ingest_res.workspace_id)
            .options(selectinload(ConceptNode.source_chunks))
        )
    ).scalars().all()

    mapped_chunk_ids = {c.id for node in nodes for c in node.source_chunks}
    all_chunk_ids = {c.id for c in chunks}
    assert all_chunk_ids == mapped_chunk_ids

    # Boundary chunk mentioning eigenvalue/characteristic polynomial should attach to linear_algebra
    la_node = next(n for n in nodes if n.concept_key == "linear_algebra")
    assert any("eigenvalue" in c.content_text.casefold() for c in la_node.source_chunks)
