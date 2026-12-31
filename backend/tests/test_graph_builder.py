"""Tests for PyMuPDF extraction, NetworkX cycle breaking, and Postgres/SQLite persistence."""

from typing import Any
from uuid import uuid4

import networkx as nx
import pytest

from app.core.llm import LLMProvider, LLMTimeoutError
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.schemas.workspace import WorkspaceBKTSettingsOverride
from app.services.graph_builder import (
    ExtractedChunk,
    SyllabusExtractionError,
    WorkspaceNotFoundError,
    enforce_dag,
    extract_text_from_pdf,
    format_chunks_for_extraction,
    get_workspace_graph,
    ingest_syllabus,
    run_async_ingest_pipeline,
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


def test_format_chunks_for_extraction_passthrough_and_compression() -> None:
    """Small docs pass verbatim; oversized docs compress under max_chars keeping headings & indices."""
    small = [
        ExtractedChunk(chunk_index=0, page_range="p. 1", content_text="Intro text.", module_hint="Module 1"),
        ExtractedChunk(chunk_index=1, page_range="p. 2", content_text="Next text.", module_hint="Module 2"),
    ]
    assert format_chunks_for_extraction(small, max_chars=2000) == format_chunks_for_extraction(small)

    filler = "Detailed explanatory paragraph covering implementation subtleties. " * 45
    large = [
        ExtractedChunk(
            chunk_index=idx,
            page_range=f"p. {idx + 1}",
            content_text=(
                f"Module {idx + 1}: Core Topic {idx + 1}\n"
                f"{filler}\n"
                f"{idx + 1}.2 Synchronization Boundary\n"
                f"Closing topic transition for unit {idx + 1}."
            ),
            module_hint=f"Module {idx + 1}",
        )
        for idx in range(8)
    ]
    raw_len = len(format_chunks_for_extraction(large))
    assert raw_len > 20000

    compressed = format_chunks_for_extraction(large, max_chars=3000)
    assert len(compressed) <= 3000
    for idx in range(8):
        assert f"[Chunk {idx} | p. {idx + 1} | Module {idx + 1}]" in compressed
        assert f"Module {idx + 1}: Core Topic {idx + 1}" in compressed
        assert f"{idx + 1}.2 Synchronization Boundary" in compressed
    assert "condensed for graph extraction" in compressed

    # Extreme header-heavy doc stride-samples while keeping first and last chunk within cap
    many_chunks = [
        ExtractedChunk(
            chunk_index=idx,
            page_range=f"p. {idx + 1}",
            content_text=f"Section {idx}: Topic content " + ("word " * 120),
            module_hint=f"Unit {idx} Extended Heading Title For Stride Sampling Check",
        )
        for idx in range(60)
    ]
    sampled = format_chunks_for_extraction(many_chunks, max_chars=2200)
    assert len(sampled) <= 2200
    assert "[Chunk 0 | p. 1" in sampled
    assert "[Chunk 59 | p. 60" in sampled
    assert "Sampled " in sampled


async def test_run_async_ingest_pipeline_retries_once_on_timeout_and_preserves_full_chunks(
    monkeypatch, test_settings
) -> None:
    """Timeout retry succeeds on attempt 2, persists full source_chunks, and sends capped text."""
    from unittest.mock import AsyncMock

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.models import Base
    from app.models.source_chunk import SourceChunk
    from app.models.workspace import Workspace
    from app.services import study_pack

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        full_body = "Module 1: Concurrency\n" + ("Threads coordinate via monitors. " * 220)
        async with session_factory() as session:
            ws = Workspace(
                title="Large Java Module",
                source_filename="large_java.pdf",
                content_hash="abc123",
                ingest_status="processing",
                ingest_progress=10,
                ingest_stage="Extracting concept graph",
                enabled_question_types=["mcq"],
                settings={},
            )
            session.add(ws)
            await session.flush()
            session.add(
                SourceChunk(
                    workspace_id=ws.id,
                    chunk_index=0,
                    page_range="pp. 1-4",
                    content_text=full_body,
                    module_hint="Module 1: Concurrency",
                )
            )
            await session.commit()
            ws_id = ws.id

        tight_settings = test_settings.model_copy(
            update={
                "max_graph_extract_chars": 2000,
                "graph_extract_timeout_retries": 1,
                "graph_extract_retry_backoff_seconds": 0.01,
            }
        )
        ok_payload = SyllabusGraphPayload(
            title="Large Java Module",
            nodes=[
                ConceptNodePayload(
                    concept_key="concurrency",
                    name="Concurrency",
                    description="Threads and monitors.",
                    source_chunk_indices=[0],
                )
            ],
            edges=[],
        )

        class _FlakyTimeoutLLM(LLMProvider):
            def __init__(self) -> None:
                super().__init__(tight_settings)
                self.calls = 0
                self.seen_lens: list[int] = []

            async def generate_structured(
                self,
                prompt_name: str,
                context: dict[str, Any],
                response_model,
                thinking_budget: int | None = None,
                temperature: float | None = None,
            ):
                self.calls += 1
                self.seen_lens.append(len(context["syllabus_text"]))
                if self.calls == 1:
                    raise LLMTimeoutError("Gemini API request timed out after 120s.")
                return response_model.model_validate(ok_payload.model_dump())

        flaky_llm = _FlakyTimeoutLLM()
        pool_mock = AsyncMock()
        monkeypatch.setattr(study_pack, "run_workspace_study_pack_pool", pool_mock)

        await run_async_ingest_pipeline(
            session_factory=session_factory,
            llm_provider=flaky_llm,
            settings=tight_settings,
            workspace_id=ws_id,
        )

        assert flaky_llm.calls == 2
        assert all(length <= 2000 for length in flaky_llm.seen_lens)
        assert pool_mock.await_count == 1

        async with session_factory() as verify_session:
            saved_ws = await verify_session.get(Workspace, ws_id)
            assert saved_ws is not None
            assert saved_ws.ingest_status == "processing"
            assert saved_ws.ingest_progress == 30
            assert saved_ws.ingest_error is None
            saved_chunk = (
                await verify_session.execute(
                    select(SourceChunk).where(SourceChunk.workspace_id == ws_id)
                )
            ).scalar_one()
            # Full PDF chunk remains untouched in DB for notes & questions.
            assert saved_chunk.content_text == full_body
    finally:
        await engine.dispose()


async def test_run_async_ingest_pipeline_fails_after_timeout_retry_exhausted(
    test_settings,
) -> None:
    """When extract_graph times out on initial try and retry, workspace is marked failed."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.models import Base
    from app.models.source_chunk import SourceChunk
    from app.models.workspace import Workspace

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with session_factory() as session:
            ws = Workspace(
                title="Timeout PDF",
                source_filename="timeout.pdf",
                content_hash="def456",
                ingest_status="processing",
                ingest_progress=10,
                ingest_stage="Extracting concept graph",
                enabled_question_types=["mcq"],
                settings={},
            )
            session.add(ws)
            await session.flush()
            session.add(
                SourceChunk(
                    workspace_id=ws.id,
                    chunk_index=0,
                    page_range="p. 1",
                    content_text="Unit 1: Basics",
                    module_hint="Unit 1",
                )
            )
            await session.commit()
            ws_id = ws.id

        tight_settings = test_settings.model_copy(
            update={
                "graph_extract_timeout_retries": 1,
                "graph_extract_retry_backoff_seconds": 0.01,
            }
        )

        class _AlwaysTimeoutLLM(LLMProvider):
            def __init__(self) -> None:
                super().__init__(tight_settings)
                self.calls = 0

            async def generate_structured(
                self,
                prompt_name: str,
                context: dict[str, Any],
                response_model,
                thinking_budget: int | None = None,
                temperature: float | None = None,
            ):
                self.calls += 1
                raise LLMTimeoutError("Gemini API request timed out after 120s.")

        always_timeout = _AlwaysTimeoutLLM()
        await run_async_ingest_pipeline(
            session_factory=session_factory,
            llm_provider=always_timeout,
            settings=tight_settings,
            workspace_id=ws_id,
        )

        assert always_timeout.calls == 2
        async with session_factory() as verify_session:
            saved_ws = await verify_session.get(Workspace, ws_id)
            assert saved_ws is not None
            assert saved_ws.ingest_status == "failed"
            assert saved_ws.ingest_error is not None
            assert "timed out after 120s" in saved_ws.ingest_error
    finally:
        await engine.dispose()
