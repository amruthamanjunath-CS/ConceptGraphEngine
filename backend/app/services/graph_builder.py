"""Syllabus PDF parsing, NetworkX DAG cycle resolution, and Postgres persistence."""

from uuid import UUID

import networkx as nx
import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.llm import LLMProvider
from app.models.concept_node import ConceptNode
from app.models.prerequisite_edge import PrerequisiteEdge
from app.models.workspace import Workspace
from app.models.workspace_settings import WorkspaceSettings
from app.schemas.graph import (
    ConceptNodePayload,
    ConceptNodeRead,
    GraphResponse,
    PrerequisiteEdgePayload,
    PrerequisiteEdgeRead,
    SyllabusGraphPayload,
)
from app.schemas.workspace import (
    RemovedEdgeInfo,
    WorkspaceBKTSettings,
    WorkspaceBKTSettingsOverride,
    WorkspaceIngestResponse,
)

EXTRACT_GRAPH_PROMPT_NAME = "extract_graph"


class SyllabusExtractionError(Exception):
    """Raised when an uploaded PDF cannot be parsed or contains no extractable text."""


class WorkspaceNotFoundError(Exception):
    """Raised when a requested workspace ID does not exist."""


def extract_text_from_pdf(pdf_bytes: bytes, max_bytes: int) -> str:
    """Extract normalized text from a PDF byte stream using PyMuPDF."""
    if not pdf_bytes:
        raise SyllabusExtractionError("Uploaded PDF file is empty.")
    if len(pdf_bytes) > max_bytes:
        raise SyllabusExtractionError(
            f"Uploaded PDF exceeds maximum allowed size of {max_bytes} bytes."
        )

    try:
        document = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise SyllabusExtractionError("Invalid or corrupted PDF file.") from exc

    try:
        pages: list[str] = []
        for page in document:
            page_text = page.get_text("text").strip()
            if page_text:
                pages.append(page_text)
    finally:
        document.close()

    extracted = "\n\n".join(pages).strip()
    if not extracted:
        raise SyllabusExtractionError("Uploaded PDF contains no extractable text.")
    return extracted


def enforce_dag(
    payload: SyllabusGraphPayload,
) -> tuple[SyllabusGraphPayload, list[RemovedEdgeInfo]]:
    """Remove invalid/cyclic edges using NetworkX, dropping the lowest-weight edge per cycle."""
    unique_nodes: dict[str, ConceptNodePayload] = {}
    for node in payload.nodes:
        if node.concept_key not in unique_nodes:
            unique_nodes[node.concept_key] = node

    graph = nx.DiGraph()
    for key in unique_nodes:
        graph.add_node(key)

    dropped_edges: list[RemovedEdgeInfo] = []

    for edge in payload.edges:
        if edge.source_key not in unique_nodes or edge.target_key not in unique_nodes:
            dropped_edges.append(
                RemovedEdgeInfo(
                    source_key=edge.source_key,
                    target_key=edge.target_key,
                    weight=edge.weight,
                    reason="Endpoint concept_key not present in extracted nodes.",
                )
            )
            continue

        if edge.source_key == edge.target_key:
            dropped_edges.append(
                RemovedEdgeInfo(
                    source_key=edge.source_key,
                    target_key=edge.target_key,
                    weight=edge.weight,
                    reason="Self-loop dependency removed.",
                )
            )
            continue

        if graph.has_edge(edge.source_key, edge.target_key):
            existing = graph[edge.source_key][edge.target_key]
            if edge.weight > existing["weight"]:
                dropped_edges.append(
                    RemovedEdgeInfo(
                        source_key=edge.source_key,
                        target_key=edge.target_key,
                        weight=existing["weight"],
                        reason="Duplicate edge replaced by higher-weight edge.",
                    )
                )
                graph[edge.source_key][edge.target_key]["weight"] = edge.weight
                graph[edge.source_key][edge.target_key]["rationale"] = edge.rationale
            else:
                dropped_edges.append(
                    RemovedEdgeInfo(
                        source_key=edge.source_key,
                        target_key=edge.target_key,
                        weight=edge.weight,
                        reason="Duplicate lower-or-equal weight edge ignored.",
                    )
                )
            continue

        graph.add_edge(
            edge.source_key,
            edge.target_key,
            weight=edge.weight,
            rationale=edge.rationale,
        )

    while not nx.is_directed_acyclic_graph(graph):
        cycle = nx.find_cycle(graph, orientation="original")
        weakest_u, weakest_v, _ = min(
            cycle,
            key=lambda item: (graph[item[0]][item[1]]["weight"], item[0], item[1]),
        )
        weakest_weight = graph[weakest_u][weakest_v]["weight"]
        graph.remove_edge(weakest_u, weakest_v)
        dropped_edges.append(
            RemovedEdgeInfo(
                source_key=weakest_u,
                target_key=weakest_v,
                weight=weakest_weight,
                reason="Removed lowest-weight edge to break dependency cycle.",
            )
        )

    clean_edges = [
        PrerequisiteEdgePayload(
            source_key=u,
            target_key=v,
            weight=data["weight"],
            rationale=data["rationale"],
        )
        for u, v, data in sorted(graph.edges(data=True), key=lambda edge: (edge[0], edge[1]))
    ]

    clean_payload = SyllabusGraphPayload(
        title=payload.title,
        nodes=list(unique_nodes.values()),
        edges=clean_edges,
    )
    return clean_payload, dropped_edges


async def ingest_syllabus(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    pdf_bytes: bytes,
    filename: str,
    title_override: str | None = None,
    bkt_overrides: WorkspaceBKTSettingsOverride | None = None,
) -> WorkspaceIngestResponse:
    """Parse PDF syllabus, extract concept graph via LLM, enforce DAG, and persist to DB."""
    syllabus_text = extract_text_from_pdf(pdf_bytes, max_bytes=settings.max_pdf_upload_bytes)
    title_hint = title_override.strip() if title_override and title_override.strip() else filename

    raw_payload = await llm_provider.generate_structured(
        prompt_name=EXTRACT_GRAPH_PROMPT_NAME,
        context={"syllabus_text": syllabus_text, "title_hint": title_hint},
        response_model=SyllabusGraphPayload,
    )

    dag_payload, dropped_edges = enforce_dag(raw_payload)
    resolved_title = title_override.strip() if title_override and title_override.strip() else dag_payload.title
    bkt_settings = (
        bkt_overrides.resolve(settings)
        if bkt_overrides is not None
        else WorkspaceBKTSettings.from_app_settings(settings)
    )

    workspace = Workspace(
        title=resolved_title,
        source_filename=filename,
        settings=bkt_settings.model_dump(),
    )
    session.add(workspace)
    await session.flush()

    session.add(
        WorkspaceSettings(
            workspace_id=workspace.id,
            p_init=bkt_settings.p_init,
            p_transit=bkt_settings.p_transit,
            p_slip=bkt_settings.p_slip,
            p_guess=bkt_settings.p_guess,
            mastery_threshold=bkt_settings.mastery_threshold,
        )
    )

    key_to_node: dict[str, ConceptNode] = {}
    for node_payload in dag_payload.nodes:
        metadata: dict[str, object] = {}
        if node_payload.difficulty_tier is not None:
            metadata["difficulty_tier"] = node_payload.difficulty_tier
        if node_payload.tags:
            metadata["tags"] = node_payload.tags

        node = ConceptNode(
            workspace_id=workspace.id,
            concept_key=node_payload.concept_key,
            name=node_payload.name,
            description=node_payload.description,
            metadata_json=metadata,
        )
        session.add(node)
        key_to_node[node_payload.concept_key] = node

    await session.flush()

    for edge_payload in dag_payload.edges:
        edge = PrerequisiteEdge(
            workspace_id=workspace.id,
            source_node_id=key_to_node[edge_payload.source_key].id,
            target_node_id=key_to_node[edge_payload.target_key].id,
            weight=edge_payload.weight,
            rationale=edge_payload.rationale,
        )
        session.add(edge)

    await session.commit()
    await session.refresh(workspace)

    return WorkspaceIngestResponse(
        workspace_id=workspace.id,
        title=workspace.title,
        source_filename=workspace.source_filename,
        node_count=len(dag_payload.nodes),
        edge_count=len(dag_payload.edges),
        dropped_edges=dropped_edges,
        settings=bkt_settings,
        created_at=workspace.created_at,
    )


async def get_workspace_graph(session: AsyncSession, workspace_id: UUID) -> GraphResponse:
    """Load a persisted workspace concept DAG and compute its topological ordering."""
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

    node_id_to_key = {node.id: node.concept_key for node in workspace.concept_nodes}
    ordered_nodes = sorted(workspace.concept_nodes, key=lambda n: n.concept_key)
    ordered_edges = sorted(
        workspace.prerequisite_edges,
        key=lambda e: (node_id_to_key[e.source_node_id], node_id_to_key[e.target_node_id]),
    )

    dag = nx.DiGraph()
    for node in ordered_nodes:
        dag.add_node(node.concept_key)
    for edge in ordered_edges:
        dag.add_edge(node_id_to_key[edge.source_node_id], node_id_to_key[edge.target_node_id])

    topological_order = list(nx.topological_sort(dag))

    resolved_settings = (
        WorkspaceBKTSettings(
            p_init=workspace.bkt_settings_row.p_init,
            p_transit=workspace.bkt_settings_row.p_transit,
            p_slip=workspace.bkt_settings_row.p_slip,
            p_guess=workspace.bkt_settings_row.p_guess,
            mastery_threshold=workspace.bkt_settings_row.mastery_threshold,
        )
        if workspace.bkt_settings_row is not None
        else WorkspaceBKTSettings.model_validate(workspace.settings)
    )

    return GraphResponse(
        workspace_id=workspace.id,
        title=workspace.title,
        source_filename=workspace.source_filename,
        settings=resolved_settings,
        nodes=[ConceptNodeRead.model_validate(node) for node in ordered_nodes],
        edges=[
            PrerequisiteEdgeRead(
                id=edge.id,
                source_node_id=edge.source_node_id,
                target_node_id=edge.target_node_id,
                source_key=node_id_to_key[edge.source_node_id],
                target_key=node_id_to_key[edge.target_node_id],
                weight=edge.weight,
                rationale=edge.rationale,
            )
            for edge in ordered_edges
        ],
        topological_order=topological_order,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )
