"""Syllabus PDF parsing, source chunking, SHA-256 dedup, DAG enforcement, and Postgres persistence."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import logging
import re
from uuid import UUID

import networkx as nx
import pymupdf
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.llm import LLMError, LLMProvider, LLMTimeoutError
from app.models.base import utc_now
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.prerequisite_edge import PrerequisiteEdge
from app.models.source_chunk import SourceChunk
from app.models.user_mastery import UserMastery
from app.models.workspace import Workspace
from app.models.workspace_settings import WorkspaceSettings
from app.schemas.diagnostic import (
    DemoQuestionItem,
    DemoQuestionRequest,
    DemoQuestionResponse,
    SUPPORTED_QUESTION_TYPES,
)
from app.schemas.graph import (
    ConceptNodePayload,
    ConceptNodeRead,
    ExtractedPdfDocumentPayload,
    GraphResponse,
    PrerequisiteEdgePayload,
    PrerequisiteEdgeRead,
    SyllabusGraphPayload,
)
from app.schemas.workspace import (
    NodeMasteryRead,
    NodePackStatusRead,
    PublicWorkspaceListResponse,
    PublicWorkspaceSummary,
    ReferencePaperStylePayload,
    RemovedEdgeInfo,
    SUPPORTED_DIFFICULTY_LEVELS,
    WorkspaceBKTSettings,
    WorkspaceBKTSettingsOverride,
    WorkspaceDeleteResponse,
    WorkspaceDifficultyLevel,
    WorkspaceIngestResponse,
    WorkspaceIngestStatusResponse,
    WorkspaceListResponse,
    WorkspaceMasteryResponse,
    WorkspaceSettingsUpdateRequest,
    WorkspaceSettingsUpdateResponse,
    WorkspaceSourceMode,
    WorkspaceSummary,
)

EXTRACT_GRAPH_PROMPT_NAME = "extract_graph"
EXTRACT_GRAPH_SYLLABUS_PROMPT_NAME = "extract_graph_syllabus"
EXTRACT_PDF_TEXT_PROMPT_NAME = "extract_pdf_text"
ANALYZE_REFERENCE_PAPER_PROMPT_NAME = "analyze_reference_paper"
_BYTES_PER_MB = 1_048_576

logger = logging.getLogger(__name__)

_HEADING_PATTERN = re.compile(
    r"^(?:(?:module|unit|chapter|section|week|part)\s+[\dIVXivx]+[:.\-–\s]*.*|\d+(?:\.\d+)*\s+[A-Z].{2,80})$",
    re.IGNORECASE,
)
_SYLLABUS_LINE_HEADING_PATTERN = re.compile(
    r"^(?:syllabus|course\s+outcomes?|course\s+objectives?|learning\s+outcomes?|module\s+[\dIVXivx]+|unit\s+[\dIVXivx]+|week\s+[\dIVXivx]+|chapter\s+[\dIVXivx]+|part\s+[\dIVXivx]+|section\s+[\dIVXivx]+)\b",
    re.IGNORECASE,
)
_LIST_LINE_PATTERN = re.compile(
    r"^(?:[-*•◦▪‣]\s+|\d+[.)]\s+|[a-zA-Z][.)]\s+|[ivxlcdmIVXLCDM]+[.)]\s+)"
)
_WORD_PATTERN = re.compile(r"[a-z0-9]{3,}")
_SCORING_STOPWORDS: frozenset[str] = frozenset(
    {
        "and",
        "are",
        "but",
        "for",
        "from",
        "into",
        "not",
        "that",
        "the",
        "their",
        "this",
        "with",
    }
)
_GENERIC_MODULE_WORDS: frozenset[str] = frozenset(
    {"chapter", "module", "unit", "section", "part", "week", "lesson", "topic"}
)
_USABLE_WORD_PATTERN = re.compile(r"[A-Za-z0-9]{2,}")


@dataclass(frozen=True)
class ExtractedChunk:
    """In-memory representation of a page-range chunk extracted from a PDF."""

    chunk_index: int
    page_range: str
    content_text: str
    module_hint: str | None


class SyllabusExtractionError(Exception):
    """Raised when an uploaded PDF cannot be parsed or contains no extractable text."""


class WorkspaceNotFoundError(Exception):
    """Raised when a requested workspace ID does not exist."""


def compute_content_hash(pdf_bytes: bytes) -> str:
    """Compute the SHA-256 hex digest of raw uploaded PDF bytes."""
    return hashlib.sha256(pdf_bytes).hexdigest()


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


def _format_page_range(start_page: int, end_page: int) -> str:
    if start_page == end_page:
        return f"p. {start_page}"
    return f"pp. {start_page}-{end_page}"


def _detect_module_hint(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if 3 <= len(stripped) <= 120 and _HEADING_PATTERN.match(stripped):
            return stripped[:255]
    return None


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


def _open_and_extract_pdf_pages(
    pdf_bytes: bytes,
    max_bytes: int,
) -> tuple[list[tuple[int, str]], int]:
    """Validate raw PDF bytes and extract non-empty (page_number, text) pairs + total page count."""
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

    page_entries: list[tuple[int, str]] = []
    try:
        page_count = len(document)
        for idx, page in enumerate(document, start=1):
            page_text = page.get_text("text").strip()
            if page_text:
                page_entries.append((idx, page_text))
    finally:
        document.close()

    return page_entries, page_count


def _extract_chunks_from_page_entries(
    page_entries: list[tuple[int, str]],
    max_chunk_chars: int = 4000,
) -> list[ExtractedChunk]:
    """Group (page_number, text) tuples into page-range tagged ExtractedChunk instances."""
    chunks: list[ExtractedChunk] = []
    buffer_texts: list[str] = []
    buffer_len = 0
    start_page = page_entries[0][0]
    end_page = start_page
    last_hint: str | None = None

    def _flush() -> None:
        nonlocal buffer_texts, buffer_len, last_hint
        if not buffer_texts:
            return
        combined = "\n\n".join(buffer_texts).strip()
        detected = _detect_module_hint(combined) or last_hint
        if detected:
            last_hint = detected
        chunks.append(
            ExtractedChunk(
                chunk_index=len(chunks),
                page_range=_format_page_range(start_page, end_page),
                content_text=combined,
                module_hint=detected,
            )
        )
        buffer_texts = []
        buffer_len = 0

    for page_num, page_text in page_entries:
        if len(page_text) > max_chunk_chars:
            if buffer_texts:
                _flush()
            offset = 0
            while offset < len(page_text):
                slice_end = min(len(page_text), offset + max_chunk_chars)
                segment = page_text[offset:slice_end].strip()
                if segment:
                    detected = _detect_module_hint(segment) or last_hint
                    if detected:
                        last_hint = detected
                    chunks.append(
                        ExtractedChunk(
                            chunk_index=len(chunks),
                            page_range=_format_page_range(page_num, page_num),
                            content_text=segment,
                            module_hint=detected,
                        )
                    )
                offset = slice_end
            start_page = page_num
            end_page = page_num
            continue

        if buffer_texts and buffer_len + len(page_text) + 2 > max_chunk_chars:
            _flush()
            start_page = page_num

        if not buffer_texts:
            start_page = page_num
        end_page = page_num
        buffer_texts.append(page_text)
        buffer_len += len(page_text) + 2

    _flush()
    return chunks


def extract_source_chunks_from_pdf(
    pdf_bytes: bytes,
    max_bytes: int,
    max_chunk_chars: int = 4000,
) -> list[ExtractedChunk]:
    """Extract indexed, page-range tagged chunks from a PDF using PyMuPDF."""
    page_entries, _page_count = _open_and_extract_pdf_pages(pdf_bytes, max_bytes=max_bytes)
    if not page_entries:
        raise SyllabusExtractionError("Uploaded PDF contains no extractable text.")
    return _extract_chunks_from_page_entries(page_entries, max_chunk_chars=max_chunk_chars)


async def extract_source_chunks_with_fallback(
    pdf_bytes: bytes,
    filename: str,
    settings: Settings,
    llm_provider: LLMProvider | None = None,
) -> tuple[list[ExtractedChunk], int, bool]:
    """Extract PDF chunks via PyMuPDF, falling back to Gemini multimodal PDF reading when sparse.

    Returns (chunks, page_count, used_vision_fallback).
    """
    page_entries, page_count = _open_and_extract_pdf_pages(
        pdf_bytes,
        max_bytes=settings.max_pdf_upload_bytes,
    )
    pymupdf_combined = "\n\n".join(text for _, text in page_entries).strip()
    pymupdf_chars = len(pymupdf_combined)
    pymupdf_words = len(_USABLE_WORD_PATTERN.findall(pymupdf_combined))

    if pymupdf_chars >= settings.min_text_extract_chars and pymupdf_words > 0:
        return (
            _extract_chunks_from_page_entries(
                page_entries,
                max_chunk_chars=settings.source_chunk_max_chars,
            ),
            page_count,
            False,
        )

    if llm_provider is not None:
        max_vision_bytes = settings.max_vision_pdf_mb * _BYTES_PER_MB
        if len(pdf_bytes) > max_vision_bytes:
            if pymupdf_words > 0:
                logger.warning(
                    "Sparse PDF text (%d chars) for %s exceeds MAX_VISION_PDF_MB=%d; keeping PyMuPDF text.",
                    pymupdf_chars,
                    filename,
                    settings.max_vision_pdf_mb,
                )
                return (
                    _extract_chunks_from_page_entries(
                        page_entries,
                        max_chunk_chars=settings.source_chunk_max_chars,
                    ),
                    page_count,
                    False,
                )
            raise SyllabusExtractionError(
                f"Scanned PDF exceeds the {settings.max_vision_pdf_mb} MB limit for visual reading."
            )

        if page_count > settings.max_vision_pdf_pages:
            if pymupdf_words > 0:
                logger.warning(
                    "Sparse PDF text (%d chars) for %s has %d pages (> MAX_VISION_PDF_PAGES=%d); keeping PyMuPDF text.",
                    pymupdf_chars,
                    filename,
                    page_count,
                    settings.max_vision_pdf_pages,
                )
                return (
                    _extract_chunks_from_page_entries(
                        page_entries,
                        max_chunk_chars=settings.source_chunk_max_chars,
                    ),
                    page_count,
                    False,
                )
            raise SyllabusExtractionError(
                f"Scanned PDF has {page_count} pages, exceeding the {settings.max_vision_pdf_pages}-page limit for visual reading."
            )

        logger.info(
            "PyMuPDF extracted only %d chars from %s (threshold=%d); falling back to Gemini PDF reading (%d pages, %d bytes).",
            pymupdf_chars,
            filename,
            settings.min_text_extract_chars,
            page_count,
            len(pdf_bytes),
        )
        try:
            doc_payload = await llm_provider.extract_text_from_pdf_bytes(
                pdf_bytes=pdf_bytes,
                prompt_name=EXTRACT_PDF_TEXT_PROMPT_NAME,
                context={"filename": filename, "page_count": page_count},
                response_model=ExtractedPdfDocumentPayload,
            )
            vision_entries = sorted(
                [
                    (p.page_number, p.text.strip())
                    for p in doc_payload.pages
                    if p.text and p.text.strip()
                ],
                key=lambda item: item[0],
            )
            vision_combined = "\n\n".join(text for _, text in vision_entries).strip()
            if _USABLE_WORD_PATTERN.search(vision_combined):
                return (
                    _extract_chunks_from_page_entries(
                        vision_entries,
                        max_chunk_chars=settings.source_chunk_max_chars,
                    ),
                    page_count,
                    True,
                )
        except LLMError as exc:
            if pymupdf_words > 0:
                logger.warning(
                    "Gemini PDF fallback failed for %s (%s); keeping PyMuPDF text (%d words).",
                    filename,
                    exc,
                    pymupdf_words,
                )
                return (
                    _extract_chunks_from_page_entries(
                        page_entries,
                        max_chunk_chars=settings.source_chunk_max_chars,
                    ),
                    page_count,
                    False,
                )
            raise SyllabusExtractionError(
                f"Uploaded PDF has no extractable text and visual PDF reading failed: {exc}"
            ) from exc

    if pymupdf_words > 0:
        return (
            _extract_chunks_from_page_entries(
                page_entries,
                max_chunk_chars=settings.source_chunk_max_chars,
            ),
            page_count,
            False,
        )

    raise SyllabusExtractionError(
        "Uploaded PDF contains no extractable words or topics."
    )


async def analyze_reference_paper_style(
    settings: Settings,
    llm_provider: LLMProvider | None,
    reference_pdf_bytes: bytes | None = None,
    reference_filename: str | None = None,
    question_focus_hint: str | None = None,
    raw_reference_text: str | None = None,
) -> tuple[str | None, str | None]:
    """Extract and distill a compact exam-style summary from an optional PYQ PDF and/or focus hint.

    Uses PyMuPDF first and reuses Gemini multimodal PDF extraction when scanned/image-only.
    Returns (reference_filename, reference_style_summary).
    """
    clean_hint = (question_focus_hint or "").strip()
    if len(clean_hint) > settings.max_focus_hint_chars:
        clean_hint = clean_hint[: settings.max_focus_hint_chars].rstrip()

    has_pdf = bool(reference_pdf_bytes)
    if not has_pdf and not clean_hint:
        return None, None

    if not has_pdf:
        return None, f"Student focus preference: {clean_hint}"[: settings.max_reference_summary_chars]

    assert reference_pdf_bytes is not None
    clean_ref_name = ((reference_filename or "reference_paper.pdf").strip() or "reference_paper.pdf")[:255]

    if raw_reference_text is None:
        chunks, _page_count, used_vision = await extract_source_chunks_with_fallback(
            pdf_bytes=reference_pdf_bytes,
            filename=clean_ref_name,
            settings=settings,
            llm_provider=llm_provider,
        )
        extracted_text = "\n\n".join(ch.content_text for ch in chunks).strip()
    else:
        used_vision = False
        extracted_text = raw_reference_text.strip()

    if len(extracted_text) > settings.max_reference_paper_chars:
        extracted_text = extracted_text[: settings.max_reference_paper_chars].rstrip()
    raw_reference_text = extracted_text

    if llm_provider is None:
        fallback = f"Student focus preference: {clean_hint}" if clean_hint else None
        return clean_ref_name, fallback

    try:
        style_payload = await llm_provider.generate_structured(
            prompt_name=ANALYZE_REFERENCE_PAPER_PROMPT_NAME,
            context={
                "reference_filename": clean_ref_name,
                "focus_hint": clean_hint or "None provided.",
                "reference_text": raw_reference_text,
            },
            response_model=ReferencePaperStylePayload,
            temperature=settings.gemini_extraction_temperature,
        )
    except LLMError as exc:
        logger.warning(
            "Reference paper style analysis failed for %s (%s); continuing without distilled PYQ summary.",
            clean_ref_name,
            exc,
        )
        fallback = f"Student focus preference: {clean_hint}" if clean_hint else None
        return clean_ref_name, fallback

    sections: list[str] = [style_payload.distilled_summary.strip()]
    if style_payload.phrasing_patterns:
        verbs = ", ".join(v.strip() for v in style_payload.phrasing_patterns if v.strip())
        if verbs and verbs.casefold() not in sections[0].casefold():
            sections.append(f"Phrasing verbs: {verbs}")
    if style_payload.mark_distribution.strip() and (
        style_payload.mark_distribution.strip().casefold() not in sections[0].casefold()
    ):
        sections.append(f"Mark pattern: {style_payload.mark_distribution.strip()}")
    if style_payload.question_balance.strip() and (
        style_payload.question_balance.strip().casefold() not in sections[0].casefold()
    ):
        sections.append(f"Question balance: {style_payload.question_balance.strip()}")
    if style_payload.difficulty_level.strip() and (
        style_payload.difficulty_level.strip().casefold() not in sections[0].casefold()
    ):
        sections.append(f"Difficulty: {style_payload.difficulty_level.strip()}")
    if style_payload.emphasized_topics:
        topics = ", ".join(t.strip() for t in style_payload.emphasized_topics if t.strip())
        if topics and topics.casefold() not in sections[0].casefold():
            sections.append(f"Emphasized topics: {topics}")
    if clean_hint and clean_hint.casefold() not in "\n".join(sections).casefold():
        sections.append(f"Student focus preference: {clean_hint}")

    compact_summary = "\n".join(s for s in sections if s).strip()
    if len(compact_summary) > settings.max_reference_summary_chars:
        compact_summary = compact_summary[: settings.max_reference_summary_chars].rstrip()

    logger.info(
        "Analyzed reference paper filename=%s used_vision=%s raw_chars=%d summary_chars=%d",
        clean_ref_name,
        used_vision,
        len(raw_reference_text),
        len(compact_summary),
    )
    return clean_ref_name, compact_summary or None


def classify_source_mode(
    chunks: list[ExtractedChunk] | list[SourceChunk],
    settings: Settings,
    page_count: int | None = None,
) -> WorkspaceSourceMode:
    """Classify extracted PDF content as 'syllabus' (compact outline/list) or 'notes' (prose)."""
    if not chunks:
        return "notes"

    full_text = "\n".join(chunk.content_text for chunk in chunks).strip()
    lines = [line.strip() for line in full_text.splitlines() if line.strip()]
    if not lines:
        return "notes"

    total_words = len(_USABLE_WORD_PATTERN.findall(full_text))
    if total_words == 0 or total_words > settings.syllabus_max_words:
        return "notes"

    heading_count = sum(
        1
        for line in lines
        if _is_structural_heading_line(line) or _SYLLABUS_LINE_HEADING_PATTERN.match(line)
    )
    list_like_count = sum(
        1
        for line in lines
        if _LIST_LINE_PATTERN.match(line) or (line.count(",") + line.count(";")) >= 2
    )
    prose_line_count = sum(
        1
        for line in lines
        if len(_USABLE_WORD_PATTERN.findall(line)) >= 10
        and (line.endswith(".") or line.count(". ") >= 1)
    )

    effective_pages = max(
        1,
        page_count if page_count is not None else len({chunk.page_range for chunk in chunks}),
    )
    avg_words_per_page = total_words / effective_pages
    avg_words_per_line = total_words / len(lines)
    list_ratio = list_like_count / len(lines)
    prose_ratio = prose_line_count / len(lines)

    if (
        heading_count >= settings.syllabus_min_headings
        and list_ratio >= settings.syllabus_min_list_line_ratio
        and avg_words_per_line <= settings.syllabus_max_avg_words_per_line
        and avg_words_per_page < settings.syllabus_min_words_per_page_for_notes
    ):
        return "syllabus"

    if (
        len(lines) >= settings.syllabus_min_outline_lines
        and list_ratio >= settings.syllabus_min_list_line_ratio
        and avg_words_per_line <= settings.syllabus_max_avg_words_per_line
        and prose_ratio <= settings.syllabus_max_prose_line_ratio
    ):
        return "syllabus"

    if (
        heading_count >= settings.syllabus_min_headings + 1
        and len(lines) >= settings.syllabus_min_outline_lines
        and prose_line_count == 0
        and avg_words_per_line <= settings.syllabus_max_avg_words_per_line
        and avg_words_per_page < settings.syllabus_min_words_per_page_for_notes
    ):
        return "syllabus"

    return "notes"


_SUBHEADING_COLON_PATTERN = re.compile(r"^[A-Z][A-Za-z0-9 &/,()'+\-]{2,78}:$")
_MAX_MODULE_HINT_COMPACT_CHARS = 60
_CONDENSED_MARKER = "\n[... condensed for graph extraction ...]"
_MIN_CHUNK_BODY_BUDGET = 60


def _is_structural_heading_line(line: str) -> bool:
    """Return True if a line looks like a syllabus module, section, or topic heading."""
    stripped = line.strip()
    if not (3 <= len(stripped) <= 120):
        return False
    if _HEADING_PATTERN.match(stripped):
        return True
    if _SUBHEADING_COLON_PATTERN.match(stripped):
        return True
    alpha_chars = [ch for ch in stripped if ch.isalpha()]
    if len(alpha_chars) >= 4 and len(stripped) <= 80:
        upper_ratio = sum(1 for ch in alpha_chars if ch.isupper()) / len(alpha_chars)
        if upper_ratio >= 0.85:
            return True
    return False


def _compress_chunk_text_for_extraction(text: str, budget: int) -> str:
    """Condense a single chunk's text to <= budget chars while preserving headings and boundaries."""
    normalized = text.strip()
    if budget <= 0 or not normalized:
        return ""
    if len(normalized) <= budget:
        return normalized

    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    if not lines:
        return ""

    marker = _CONDENSED_MARKER if budget >= len(_CONDENSED_MARKER) + 24 else "\n[...]"
    usable_budget = max(1, budget - len(marker))

    if len(lines) == 1:
        single = lines[0]
        if usable_budget <= 4:
            return single[:budget]
        head_len = max(1, int(usable_budget * 0.72))
        tail_len = max(0, usable_budget - head_len - 5)
        if tail_len >= 12 and len(single) > head_len + tail_len + 5:
            snippet = f"{single[:head_len].rstrip()} ... {single[-tail_len:].lstrip()}"
        else:
            snippet = single[:usable_budget].rstrip()
        return f"{snippet}{marker}"[:budget]

    # Collect heading indices first so section/topic boundaries across the whole chunk survive.
    heading_budget = int(usable_budget * 0.5)
    selected_indices: set[int] = set()
    used_chars = 0

    for idx, line in enumerate(lines):
        if _is_structural_heading_line(line):
            line_cost = len(line) + (1 if selected_indices else 0)
            if used_chars + line_cost <= heading_budget:
                selected_indices.add(idx)
                used_chars += line_cost

    # Always keep the leading topic lines when budget allows.
    for idx, line in enumerate(lines):
        if idx in selected_indices:
            continue
        remaining = usable_budget - used_chars
        if remaining <= 0:
            break
        sep = 1 if selected_indices else 0
        if len(line) + sep <= remaining:
            selected_indices.add(idx)
            used_chars += len(line) + sep
        else:
            if not selected_indices and remaining > 8:
                return f"{line[:remaining].rstrip()}{marker}"[:budget]
            break

    # Preserve the final boundary line if enough space remains for mid-page topic transitions.
    last_idx = len(lines) - 1
    if last_idx not in selected_indices:
        sep = 1 if selected_indices else 0
        remaining = usable_budget - used_chars
        if len(lines[last_idx]) + sep <= remaining:
            selected_indices.add(last_idx)
            used_chars += len(lines[last_idx]) + sep

    ordered_lines: list[str] = []
    prev_idx: int | None = None
    for idx in sorted(selected_indices):
        if prev_idx is not None and idx > prev_idx + 1:
            ordered_lines.append("...")
        ordered_lines.append(lines[idx])
        prev_idx = idx

    assembled = "\n".join(ordered_lines)
    if len(assembled) > usable_budget:
        assembled = assembled[:usable_budget].rstrip()
    return f"{assembled}{marker}"[:budget]


def _format_chunk_header(chunk: SourceChunk | ExtractedChunk, compact: bool = False) -> str:
    hint_raw = (chunk.module_hint or "").strip()
    if compact and len(hint_raw) > _MAX_MODULE_HINT_COMPACT_CHARS:
        hint_raw = hint_raw[:_MAX_MODULE_HINT_COMPACT_CHARS].rstrip() + "..."
    hint = f" | {hint_raw}" if hint_raw else ""
    return f"[Chunk {chunk.chunk_index} | {chunk.page_range}{hint}]"


def _select_stride_indices(total: int, target_count: int) -> list[int]:
    """Select evenly spaced indices always including first and last chunk."""
    if target_count >= total:
        return list(range(total))
    if target_count <= 1:
        return [0]
    chosen: list[int] = []
    for slot in range(target_count):
        idx = round(slot * (total - 1) / (target_count - 1))
        if not chosen or chosen[-1] != idx:
            chosen.append(idx)
    if chosen[-1] != total - 1:
        chosen[-1] = total - 1
    return chosen


def format_chunks_for_extraction(
    chunks: list[SourceChunk] | list[ExtractedChunk],
    max_chars: int | None = None,
) -> str:
    """Render indexed chunks for extract_graph, safely compressing if over max_chars.

    Full PDF text remains persisted verbatim in PostgreSQL source_chunks for study notes
    and question generation.
    """
    if not chunks:
        return ""

    full_blocks = [f"{_format_chunk_header(chunk)}\n{chunk.content_text}" for chunk in chunks]
    full_text = "\n\n".join(full_blocks)
    if max_chars is None or len(full_text) <= max_chars:
        return full_text

    # Keep every chunk header when possible; compact headers or stride-sample only for huge docs.
    selected_chunks: list[SourceChunk | ExtractedChunk] = list(chunks)
    headers = [_format_chunk_header(chunk, compact=False) for chunk in selected_chunks]
    overhead = sum(len(h) + 1 for h in headers) + max(0, len(headers) - 1) * 2
    if overhead + len(selected_chunks) * _MIN_CHUNK_BODY_BUDGET > max_chars:
        headers = [_format_chunk_header(chunk, compact=True) for chunk in selected_chunks]
        overhead = sum(len(h) + 1 for h in headers) + max(0, len(headers) - 1) * 2

    omitted_notice = ""
    if overhead + len(selected_chunks) * _MIN_CHUNK_BODY_BUDGET > max_chars:
        avg_header = max(24, overhead // max(1, len(selected_chunks)))
        per_slot_est = avg_header + _MIN_CHUNK_BODY_BUDGET + 2
        reserved_notice = 140
        target_count = max(2, (max_chars - reserved_notice) // per_slot_est)
        sampled_indices = _select_stride_indices(len(chunks), target_count)
        selected_chunks = [chunks[i] for i in sampled_indices]
        headers = [_format_chunk_header(chunk, compact=True) for chunk in selected_chunks]
        overhead = sum(len(h) + 1 for h in headers) + max(0, len(headers) - 1) * 2
        omitted_count = len(chunks) - len(selected_chunks)
        if omitted_count > 0:
            omitted_notice = (
                f"\n\n[Note: Sampled {len(selected_chunks)} of {len(chunks)} source chunks "
                f"({omitted_count} intermediate chunks omitted to stay within extraction cap).]"
            )

    available_body_budget = max(0, max_chars - overhead - len(omitted_notice))
    # Allocate budget proportionally: shorter chunks keep full text, oversized chunks donate surplus.
    chunk_lengths = [len(chunk.content_text.strip()) for chunk in selected_chunks]
    allocations = [0] * len(selected_chunks)
    remaining_indices = list(range(len(selected_chunks)))
    remaining_budget = available_body_budget

    while remaining_indices and remaining_budget > 0:
        fair_share = max(1, remaining_budget // len(remaining_indices))
        satisfied: list[int] = []
        for idx in remaining_indices:
            if chunk_lengths[idx] <= fair_share:
                allocations[idx] = chunk_lengths[idx]
                remaining_budget -= chunk_lengths[idx]
                satisfied.append(idx)
        if not satisfied:
            base_share = remaining_budget // len(remaining_indices)
            extra = remaining_budget % len(remaining_indices)
            for pos, idx in enumerate(remaining_indices):
                allocations[idx] = base_share + (1 if pos < extra else 0)
            remaining_budget = 0
            break
        satisfied_set = set(satisfied)
        remaining_indices = [idx for idx in remaining_indices if idx not in satisfied_set]

    blocks: list[str] = []
    for header, chunk, body_budget in zip(headers, selected_chunks, allocations, strict=True):
        body = _compress_chunk_text_for_extraction(chunk.content_text, body_budget)
        blocks.append(f"{header}\n{body}" if body else header)

    result = "\n\n".join(blocks) + omitted_notice
    if len(result) > max_chars:
        result = result[:max_chars].rstrip()

    logger.info(
        "Compressed syllabus text for extract_graph chunks=%d sampled=%d original_chars=%d sent_chars=%d max_chars=%d",
        len(chunks),
        len(selected_chunks),
        len(full_text),
        len(result),
        max_chars,
    )
    return result


async def _extract_graph_with_timeout_retry(
    llm_provider: LLMProvider,
    settings: Settings,
    syllabus_text: str,
    title_hint: str,
    source_mode: str = "notes",
    workspace_id: UUID | None = None,
    on_retry: Callable[[int, float], Awaitable[None]] | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> SyllabusGraphPayload:
    """Invoke extract_graph (or syllabus variant) with bounded retry strictly on LLMTimeoutError."""
    max_retries = settings.graph_extract_timeout_retries
    base_backoff = settings.graph_extract_retry_backoff_seconds
    prompt_name = (
        EXTRACT_GRAPH_SYLLABUS_PROMPT_NAME
        if source_mode == "syllabus"
        else EXTRACT_GRAPH_PROMPT_NAME
    )

    for attempt in range(max_retries + 1):
        try:
            return await llm_provider.generate_structured(
                prompt_name=prompt_name,
                context={"syllabus_text": syllabus_text, "title_hint": title_hint},
                response_model=SyllabusGraphPayload,
                temperature=settings.gemini_extraction_temperature,
            )
        except LLMTimeoutError as exc:
            if attempt >= max_retries:
                raise
            delay = base_backoff * (2**attempt)
            logger.warning(
                "%s timed out workspace=%s attempt=%d/%d chars=%d; retrying in %.2fs: %s",
                prompt_name,
                workspace_id,
                attempt + 1,
                max_retries + 1,
                len(syllabus_text),
                delay,
                exc,
            )
            if on_retry is not None:
                await on_retry(attempt + 1, delay)
            await sleep_fn(delay)

    raise AssertionError("Unreachable: loop always returns or raises.")


def _normalize_difficulty_level(
    difficulty_level: str | None,
    settings: Settings,
) -> WorkspaceDifficultyLevel:
    raw = (difficulty_level or settings.default_difficulty_level or "auto").strip().lower()
    if raw in SUPPORTED_DIFFICULTY_LEVELS:
        return raw  # type: ignore[return-value]
    return settings.default_difficulty_level


def _score_chunk_for_node_terms(
    chunk: SourceChunk,
    name_terms: set[str],
    detail_terms: set[str],
    module_text: str,
) -> tuple[float, int]:
    """Return (weighted_relevance_score, name_term_overlap) for a chunk against a concept node."""
    chunk_hint = (chunk.module_hint or "").strip().casefold()
    chunk_terms = (
        set(_WORD_PATTERN.findall(f"{chunk_hint} {chunk.content_text}".casefold()))
        - _SCORING_STOPWORDS
    )
    name_overlap = len(name_terms & chunk_terms)
    detail_overlap = len(detail_terms & chunk_terms)
    module_bonus = 0.0
    if module_text and chunk_hint:
        if module_text == chunk_hint or module_text in chunk_hint or chunk_hint in module_text:
            module_bonus = 4.0
        else:
            mod_terms = (
                set(_WORD_PATTERN.findall(module_text)) - _SCORING_STOPWORDS - _GENERIC_MODULE_WORDS
            )
            hint_terms = (
                set(_WORD_PATTERN.findall(chunk_hint)) - _SCORING_STOPWORDS - _GENERIC_MODULE_WORDS
            )
            if mod_terms and hint_terms:
                module_bonus = 2.0 * len(mod_terms & hint_terms) / len(mod_terms | hint_terms)
    return (name_overlap * 3.0) + detail_overlap + module_bonus, name_overlap


def _node_scoring_terms(node_payload: ConceptNodePayload) -> tuple[set[str], set[str], str]:
    name_terms = (
        set(
            _WORD_PATTERN.findall(
                f"{node_payload.name} {node_payload.concept_key.replace('_', ' ')}".casefold()
            )
        )
        - _SCORING_STOPWORDS
    )
    detail_terms = (
        set(
            _WORD_PATTERN.findall(
                f"{node_payload.description} {' '.join(node_payload.tags)}".casefold()
            )
        )
        - _SCORING_STOPWORDS
    )
    module_text = (node_payload.module_hint or "").strip().casefold()
    return name_terms, detail_terms, module_text


def _select_chunks_for_node(
    node_payload: ConceptNodePayload,
    chunk_by_index: dict[int, SourceChunk],
    all_chunks: list[SourceChunk],
) -> list[SourceChunk]:
    """Resolve LLM chunk indices to distinct topic-scoped SourceChunk rows."""
    chosen: list[SourceChunk] = []
    seen_ids: set[UUID] = set()
    for idx in node_payload.source_chunk_indices:
        chunk = chunk_by_index.get(idx)
        if chunk is not None and chunk.id not in seen_ids:
            seen_ids.add(chunk.id)
            chosen.append(chunk)

    name_terms, detail_terms, module_text = _node_scoring_terms(node_payload)

    if chosen:
        if len(chosen) > 1 and (name_terms or detail_terms or module_text):
            scored_chosen = [
                (
                    _score_chunk_for_node_terms(ch, name_terms, detail_terms, module_text)[0],
                    ch,
                )
                for ch in chosen
            ]
            relevant = [ch for score, ch in scored_chosen if score > 0]
            if relevant:
                chosen = relevant
        return sorted(chosen, key=lambda c: c.chunk_index)

    if not all_chunks:
        return []
    if len(all_chunks) <= 2:
        return list(all_chunks)

    if not (name_terms or detail_terms or module_text):
        return [all_chunks[0]]

    scored: list[tuple[float, int, SourceChunk]] = []
    for chunk in all_chunks:
        score, _ = _score_chunk_for_node_terms(chunk, name_terms, detail_terms, module_text)
        # On exact tie, prefer later chunk over chunk 0 so unrelated topics don't pile on intro
        scored.append((score, chunk.chunk_index, chunk))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_matches = [item[2] for item in scored if item[0] > 0][:3]
    if not top_matches:
        return [all_chunks[0]]
    return sorted(top_matches, key=lambda c: c.chunk_index)


def _rescope_overused_intro_chunks(
    dag_payload: SyllabusGraphPayload,
    key_to_node: dict[str, ConceptNode],
    all_chunks: list[SourceChunk],
) -> None:
    """Prevent multiple nodes from lazily collapsing onto intro chunk 0 when better chunks exist."""
    if len(all_chunks) < 3 or len(key_to_node) < 2:
        return

    chunk_zero = min(all_chunks, key=lambda c: c.chunk_index)
    nodes_with_zero = [
        node
        for node in key_to_node.values()
        if any(ch.id == chunk_zero.id for ch in node.source_chunks)
    ]
    if len(nodes_with_zero) < 2:
        return

    payload_by_key = {np.concept_key: np for np in dag_payload.nodes}
    non_zero_chunks = [ch for ch in all_chunks if ch.id != chunk_zero.id]

    for node in nodes_with_zero:
        payload = payload_by_key.get(node.concept_key)
        if payload is None:
            continue
        name_terms, detail_terms, module_text = _node_scoring_terms(payload)
        if not (name_terms or detail_terms or module_text):
            continue

        zero_score, zero_name_ov = _score_chunk_for_node_terms(
            chunk_zero, name_terms, detail_terms, module_text
        )
        ranked_others = sorted(
            [
                (
                    _score_chunk_for_node_terms(ch, name_terms, detail_terms, module_text),
                    ch.chunk_index,
                    ch,
                )
                for ch in non_zero_chunks
            ],
            key=lambda item: (item[0][0], item[0][1], item[1]),
            reverse=True,
        )
        if not ranked_others:
            continue
        best_score, best_name_ov = ranked_others[0][0]
        if len(node.source_chunks) == 1 and best_score > zero_score:
            min_keep_score = best_score * 0.5
            node.source_chunks = sorted(
                [item[2] for item in ranked_others if item[0][0] >= min_keep_score and item[0][0] > 0][:2],
                key=lambda c: c.chunk_index,
            )
            logger.info(
                "Re-scoped node=%s away from intro chunk_index=%d to %s",
                node.concept_key,
                chunk_zero.chunk_index,
                [c.chunk_index for c in node.source_chunks],
            )
        elif (
            len(node.source_chunks) > 1
            and zero_name_ov == 0
            and best_name_ov > 0
            and any(ch.id != chunk_zero.id for ch in node.source_chunks)
        ):
            node.source_chunks = [ch for ch in node.source_chunks if ch.id != chunk_zero.id]
            logger.info(
                "Pruned weak intro chunk_index=%d from node=%s",
                chunk_zero.chunk_index,
                node.concept_key,
            )


def ensure_all_chunks_mapped(
    workspace_id: UUID,
    chunks: list[SourceChunk],
    nodes: list[ConceptNode],
) -> list[int]:
    """Guarantee every PDF SourceChunk is assigned to at least one ConceptNode.

    Logs a warning for each unmapped chunk and attaches it deterministically to the
    best-matching node (lexical overlap, tie-broken by nearest mapped chunk index).
    Returns the list of chunk_index values that were recovered.
    """
    if not chunks or not nodes:
        if chunks and not nodes:
            logger.warning(
                "Workspace %s has %d source chunk(s) but 0 concept nodes to map them to.",
                workspace_id,
                len(chunks),
            )
        return []

    mapped_chunk_ids: set[UUID] = set()
    for node in nodes:
        for chunk in node.source_chunks:
            mapped_chunk_ids.add(chunk.id)

    unmapped = [
        chunk
        for chunk in sorted(chunks, key=lambda c: c.chunk_index)
        if chunk.id not in mapped_chunk_ids
    ]
    if not unmapped:
        logger.info(
            "Chunk mapping sanity check passed workspace=%s total_chunks=%d unmapped=0",
            workspace_id,
            len(chunks),
        )
        return []

    # Precompute node lexical terms once for deterministic scoring
    node_terms: dict[UUID, set[str]] = {}
    for node in nodes:
        meta = node.metadata_json or {}
        raw_tags = meta.get("tags")
        tags_text = " ".join(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ""
        module_text = str(meta.get("module") or "")
        text = (
            f"{node.name} {node.concept_key.replace('_', ' ')} "
            f"{node.description or ''} {tags_text} {module_text}"
        ).casefold()
        node_terms[node.id] = set(_WORD_PATTERN.findall(text))

    fallback_distance = len(chunks) + 1
    recovered_indices: list[int] = []
    for chunk in unmapped:
        logger.warning(
            "Unmapped source_chunk detected workspace=%s chunk_index=%d page_range=%s module_hint=%r; attaching to nearest relevant node.",
            workspace_id,
            chunk.chunk_index,
            chunk.page_range,
            chunk.module_hint,
        )
        chunk_text = f"{chunk.module_hint or ''} {chunk.content_text}".casefold()
        chunk_terms = set(_WORD_PATTERN.findall(chunk_text))

        best_node: ConceptNode | None = None
        best_score: tuple[int, int, int] | None = None
        for order_idx, node in enumerate(nodes):
            overlap = len(chunk_terms & node_terms[node.id])
            if node.source_chunks:
                min_dist = min(
                    abs(chunk.chunk_index - existing.chunk_index)
                    for existing in node.source_chunks
                )
            else:
                min_dist = fallback_distance
            score = (overlap, -min_dist, -order_idx)
            if best_score is None or score > best_score:
                best_score = score
                best_node = node

        if best_node is not None:
            if all(existing.id != chunk.id for existing in best_node.source_chunks):
                best_node.source_chunks.append(chunk)
            mapped_chunk_ids.add(chunk.id)
            recovered_indices.append(chunk.chunk_index)
            logger.info(
                "Attached unmapped chunk_index=%d (%s) to node=%s (%s) in workspace=%s",
                chunk.chunk_index,
                chunk.page_range,
                best_node.concept_key,
                best_node.name,
                workspace_id,
            )

    remaining = sum(1 for chunk in chunks if chunk.id not in mapped_chunk_ids)
    logger.info(
        "Chunk mapping sanity check complete workspace=%s total_chunks=%d recovered=%d remaining_unmapped=%d",
        workspace_id,
        len(chunks),
        len(recovered_indices),
        remaining,
    )
    return recovered_indices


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


def _normalize_enabled_formats(
    enabled_question_types: list[str] | None,
    settings: Settings,
) -> list[str]:
    if not enabled_question_types:
        return list(settings.default_enabled_question_types)
    valid_set = set(SUPPORTED_QUESTION_TYPES)
    deduped: list[str] = []
    for fmt in enabled_question_types:
        norm = fmt.strip().lower()
        if norm in valid_set and norm not in deduped:
            deduped.append(norm)
    return deduped if deduped else list(settings.default_enabled_question_types)


async def _find_completed_workspace_by_hash(
    session: AsyncSession,
    content_hash: str,
    owner_id: UUID | None,
) -> tuple[Workspace | None, bool]:
    """Return (workspace, is_same_owner) for a completed workspace matching content_hash."""
    load_opts = (
        selectinload(Workspace.bkt_settings_row),
        selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
        selectinload(Workspace.prerequisite_edges),
        selectinload(Workspace.source_chunks),
    )
    if owner_id is not None:
        own_stmt = (
            select(Workspace)
            .where(
                Workspace.content_hash == content_hash,
                Workspace.owner_id == owner_id,
                Workspace.ingest_status == "completed",
            )
            .options(*load_opts)
            .order_by(Workspace.created_at.desc())
        )
        own_match = (await session.execute(own_stmt)).scalars().first()
        if own_match is not None:
            return own_match, True

    public_stmt = (
        select(Workspace)
        .where(
            Workspace.content_hash == content_hash,
            Workspace.is_public.is_(True),
            Workspace.ingest_status == "completed",
        )
        .options(*load_opts)
        .order_by(Workspace.created_at.desc())
    )
    public_match = (await session.execute(public_stmt)).scalars().first()
    if public_match is not None:
        return public_match, False
    return None, False


async def _clone_canonical_workspace(
    session: AsyncSession,
    source: Workspace,
    new_owner_id: UUID | None,
    filename: str,
    title_override: str | None,
    bkt_settings: WorkspaceBKTSettings,
    enabled_formats: list[str],
    difficulty_level: WorkspaceDifficultyLevel = "auto",
    reference_filename: str | None = None,
    reference_style_summary: str | None = None,
) -> WorkspaceIngestResponse:
    """Clone a completed canonical public workspace into an owned workspace (0 LLM calls)."""
    resolved_title = (
        title_override.strip() if title_override and title_override.strip() else source.title
    )
    new_ws = Workspace(
        owner_id=new_owner_id,
        title=resolved_title,
        source_filename=filename,
        content_hash=source.content_hash,
        ingest_status="completed",
        ingest_progress=100,
        ingest_stage="Reused canonical roadmap",
        source_mode=source.source_mode or "notes",
        difficulty_level=difficulty_level or source.difficulty_level or "auto",
        reference_filename=reference_filename,
        reference_style_summary=reference_style_summary,
        enabled_question_types=list(source.enabled_question_types or enabled_formats),
        is_public=False,
        settings=bkt_settings.model_dump(),
    )
    session.add(new_ws)
    await session.flush()

    session.add(
        WorkspaceSettings(
            workspace_id=new_ws.id,
            p_init=bkt_settings.p_init,
            p_transit=bkt_settings.p_transit,
            p_slip=bkt_settings.p_slip,
            p_guess=bkt_settings.p_guess,
            mastery_threshold=bkt_settings.mastery_threshold,
        )
    )

    old_chunk_to_new: dict[UUID, SourceChunk] = {}
    for src_chunk in sorted(source.source_chunks, key=lambda c: c.chunk_index):
        cloned_chunk = SourceChunk(
            workspace_id=new_ws.id,
            chunk_index=src_chunk.chunk_index,
            page_range=src_chunk.page_range,
            content_text=src_chunk.content_text,
            module_hint=src_chunk.module_hint,
        )
        session.add(cloned_chunk)
        old_chunk_to_new[src_chunk.id] = cloned_chunk
    await session.flush()

    old_node_to_new: dict[UUID, ConceptNode] = {}
    for src_node in source.concept_nodes:
        cloned_node = ConceptNode(
            workspace_id=new_ws.id,
            concept_key=src_node.concept_key,
            name=src_node.name,
            description=src_node.description,
            notes_markdown=src_node.notes_markdown,
            pack_status=src_node.pack_status,
            metadata_json=dict(src_node.metadata_json or {}),
        )
        cloned_node.source_chunks = [
            old_chunk_to_new[c.id]
            for c in src_node.source_chunks
            if c.id in old_chunk_to_new
        ]
        session.add(cloned_node)
        old_node_to_new[src_node.id] = cloned_node
    await session.flush()

    for src_edge in source.prerequisite_edges:
        if src_edge.source_node_id in old_node_to_new and src_edge.target_node_id in old_node_to_new:
            session.add(
                PrerequisiteEdge(
                    workspace_id=new_ws.id,
                    source_node_id=old_node_to_new[src_edge.source_node_id].id,
                    target_node_id=old_node_to_new[src_edge.target_node_id].id,
                    weight=src_edge.weight,
                    rationale=src_edge.rationale,
                )
            )

    # Clone study_pack / on_demand template questions for the new owner
    template_q_rows = (
        await session.execute(
            select(DiagnosticQuestion).where(
                DiagnosticQuestion.workspace_id == source.id,
                DiagnosticQuestion.origin.in_(["study_pack", "on_demand"]),
            )
        )
    ).scalars().all()
    new_user_str = str(new_owner_id) if new_owner_id is not None else "canonical"
    for q in template_q_rows:
        target_new_node = old_node_to_new.get(q.node_id)
        if target_new_node is None:
            continue
        session.add(
            DiagnosticQuestion(
                workspace_id=new_ws.id,
                node_id=target_new_node.id,
                user_id=new_user_str,
                question_type=q.question_type,
                question_text=q.question_text,
                options=list(q.options or []),
                correct_answer=q.correct_answer,
                accepted_answers=list(q.accepted_answers or []),
                required_keywords=list(q.required_keywords or []),
                model_answer=q.model_answer,
                source_page_range=q.source_page_range,
                origin="study_pack",
                micro_explanation=q.micro_explanation,
            )
        )

    await session.commit()
    await session.refresh(new_ws)

    return WorkspaceIngestResponse(
        workspace_id=new_ws.id,
        title=new_ws.title,
        source_filename=new_ws.source_filename,
        is_public=new_ws.is_public,
        content_hash=new_ws.content_hash,
        reused_existing=True,
        ingest_status=new_ws.ingest_status,
        ingest_progress=new_ws.ingest_progress,
        ingest_stage=new_ws.ingest_stage,
        source_mode=new_ws.source_mode or "notes",  # type: ignore[arg-type]
        difficulty_level=new_ws.difficulty_level or "auto",  # type: ignore[arg-type]
        reference_filename=new_ws.reference_filename,
        reference_style_summary=new_ws.reference_style_summary,
        enabled_question_types=list(new_ws.enabled_question_types or []),
        node_count=len(old_node_to_new),
        edge_count=len(source.prerequisite_edges),
        chunk_count=len(old_chunk_to_new),
        dropped_edges=[],
        settings=bkt_settings,
        created_at=new_ws.created_at,
    )


async def prepare_async_ingest(
    session: AsyncSession,
    settings: Settings,
    pdf_bytes: bytes,
    filename: str,
    title_override: str | None = None,
    bkt_overrides: WorkspaceBKTSettingsOverride | None = None,
    enabled_question_types: list[str] | None = None,
    owner_id: UUID | None = None,
    llm_provider: LLMProvider | None = None,
    reference_pdf_bytes: bytes | None = None,
    reference_filename: str | None = None,
    question_focus_hint: str | None = None,
    difficulty_level: str | None = None,
) -> tuple[WorkspaceIngestResponse, bool]:
    """Check SHA-256 dedup or create a processing workspace with source_chunks.

    Returns (response, needs_background_worker).
    """
    # Validate PDF structure & size before dedup or any LLM fallback
    _open_and_extract_pdf_pages(pdf_bytes, max_bytes=settings.max_pdf_upload_bytes)
    content_hash = compute_content_hash(pdf_bytes)
    bkt_settings = (
        bkt_overrides.resolve(settings)
        if bkt_overrides is not None
        else WorkspaceBKTSettings.from_app_settings(settings)
    )
    formats = _normalize_enabled_formats(enabled_question_types, settings)
    resolved_difficulty = _normalize_difficulty_level(difficulty_level, settings)

    # Only extract/analyze optional reference PYQ or focus hint when provided.
    ref_filename_resolved: str | None = None
    ref_summary_resolved: str | None = None
    ref_extracted_text: str | None = None
    has_reference_input = bool(reference_pdf_bytes) or bool(
        question_focus_hint and question_focus_hint.strip()
    )
    if has_reference_input:
        if reference_pdf_bytes:
            ref_name_for_extract = (
                (reference_filename or "reference_paper.pdf").strip() or "reference_paper.pdf"
            )[:255]
            ref_chunks, _ref_pages, _ref_vision = await extract_source_chunks_with_fallback(
                pdf_bytes=reference_pdf_bytes,
                filename=ref_name_for_extract,
                settings=settings,
                llm_provider=llm_provider,
            )
            ref_extracted_text = "\n\n".join(ch.content_text for ch in ref_chunks).strip()
        ref_filename_resolved, ref_summary_resolved = await analyze_reference_paper_style(
            settings=settings,
            llm_provider=llm_provider,
            reference_pdf_bytes=reference_pdf_bytes,
            reference_filename=reference_filename,
            question_focus_hint=question_focus_hint,
            raw_reference_text=ref_extracted_text,
        )

    existing_ws, is_same_owner = await _find_completed_workspace_by_hash(
        session=session,
        content_hash=content_hash,
        owner_id=owner_id,
    )
    if existing_ws is not None:
        if is_same_owner:
            dirty_existing = False
            if has_reference_input:
                if ref_filename_resolved is not None:
                    existing_ws.reference_filename = ref_filename_resolved
                    dirty_existing = True
                if ref_summary_resolved is not None:
                    existing_ws.reference_style_summary = ref_summary_resolved
                    dirty_existing = True
            if difficulty_level is not None and resolved_difficulty != (existing_ws.difficulty_level or "auto"):
                existing_ws.difficulty_level = resolved_difficulty
                dirty_existing = True
            if dirty_existing:
                existing_ws.updated_at = utc_now()
                await session.commit()
                await session.refresh(existing_ws)
            if has_reference_input and reference_pdf_bytes and ref_filename_resolved:
                from app.services.reference_paper import extract_and_store_reference_questions

                await extract_and_store_reference_questions(
                    session=session,
                    settings=settings,
                    llm_provider=llm_provider,
                    workspace_id=existing_ws.id,
                    reference_pdf_bytes=reference_pdf_bytes,
                    reference_filename=ref_filename_resolved,
                    raw_reference_text=ref_extracted_text,
                    replace_existing=True,
                )
            return (
                WorkspaceIngestResponse(
                    workspace_id=existing_ws.id,
                    title=existing_ws.title,
                    source_filename=existing_ws.source_filename,
                    is_public=existing_ws.is_public,
                    content_hash=existing_ws.content_hash,
                    reused_existing=True,
                    ingest_status=existing_ws.ingest_status,
                    ingest_progress=existing_ws.ingest_progress,
                    ingest_stage=existing_ws.ingest_stage or "Reused existing workspace",
                    source_mode=existing_ws.source_mode or "notes",  # type: ignore[arg-type]
                    difficulty_level=existing_ws.difficulty_level or "auto",  # type: ignore[arg-type]
                    reference_filename=existing_ws.reference_filename,
                    reference_style_summary=existing_ws.reference_style_summary,
                    enabled_question_types=list(existing_ws.enabled_question_types or formats),
                    node_count=len(existing_ws.concept_nodes),
                    edge_count=len(existing_ws.prerequisite_edges),
                    chunk_count=len(existing_ws.source_chunks),
                    dropped_edges=[],
                    settings=resolve_workspace_bkt_settings(existing_ws),
                    created_at=existing_ws.created_at,
                ),
                False,
            )
        cloned_resp = await _clone_canonical_workspace(
            session=session,
            source=existing_ws,
            new_owner_id=owner_id,
            filename=filename,
            title_override=title_override,
            bkt_settings=bkt_settings,
            enabled_formats=formats,
            difficulty_level=resolved_difficulty,
            reference_filename=ref_filename_resolved,
            reference_style_summary=ref_summary_resolved,
        )
        return cloned_resp, False

    extracted_chunks, page_count, used_vision = await extract_source_chunks_with_fallback(
        pdf_bytes=pdf_bytes,
        filename=filename,
        settings=settings,
        llm_provider=llm_provider,
    )
    source_mode = classify_source_mode(
        extracted_chunks,
        settings=settings,
        page_count=page_count,
    )
    logger.info(
        "Prepared ingest filename=%s pages=%d chunks=%d used_vision=%s source_mode=%s",
        filename,
        page_count,
        len(extracted_chunks),
        used_vision,
        source_mode,
    )

    resolved_title = (
        title_override.strip()
        if title_override and title_override.strip()
        else filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip() or filename
    )

    workspace = Workspace(
        owner_id=owner_id,
        title=resolved_title[:255],
        source_filename=filename,
        content_hash=content_hash,
        ingest_status="processing",
        ingest_progress=10,
        ingest_stage="Extracting concept graph",
        ingest_error=None,
        source_mode=source_mode,
        difficulty_level=resolved_difficulty,
        reference_filename=ref_filename_resolved,
        reference_style_summary=ref_summary_resolved,
        enabled_question_types=formats,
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

    for chunk in extracted_chunks:
        session.add(
            SourceChunk(
                workspace_id=workspace.id,
                chunk_index=chunk.chunk_index,
                page_range=chunk.page_range,
                content_text=chunk.content_text,
                module_hint=chunk.module_hint,
            )
        )

    await session.commit()
    await session.refresh(workspace)

    if reference_pdf_bytes and ref_filename_resolved:
        from app.services.reference_paper import extract_and_store_reference_questions

        await extract_and_store_reference_questions(
            session=session,
            settings=settings,
            llm_provider=llm_provider,
            workspace_id=workspace.id,
            reference_pdf_bytes=reference_pdf_bytes,
            reference_filename=ref_filename_resolved,
            raw_reference_text=ref_extracted_text,
        )

    return (
        WorkspaceIngestResponse(
            workspace_id=workspace.id,
            title=workspace.title,
            source_filename=workspace.source_filename,
            is_public=workspace.is_public,
            content_hash=workspace.content_hash,
            reused_existing=False,
            ingest_status="processing",
            ingest_progress=10,
            ingest_stage="Extracting concept graph",
            source_mode=source_mode,
            difficulty_level=resolved_difficulty,
            reference_filename=workspace.reference_filename,
            reference_style_summary=workspace.reference_style_summary,
            enabled_question_types=formats,
            node_count=0,
            edge_count=0,
            chunk_count=len(extracted_chunks),
            dropped_edges=[],
            settings=bkt_settings,
            created_at=workspace.created_at,
        ),
        True,
    )


async def run_async_ingest_pipeline(
    session_factory: async_sessionmaker[AsyncSession],
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    title_override: str | None = None,
) -> None:
    """Background worker: Stage 1 deterministic DAG extraction -> Stage 2 parallel study packs."""
    from app.services.study_pack import run_workspace_study_pack_pool

    ordered_node_ids: list[UUID] = []
    enabled_formats: list[str] = list(settings.default_enabled_question_types)

    try:
        async with session_factory() as session:
            ws_stmt = (
                select(Workspace)
                .where(Workspace.id == workspace_id)
                .options(selectinload(Workspace.source_chunks))
            )
            workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
            if workspace is None:
                return

            chunks = sorted(workspace.source_chunks, key=lambda c: c.chunk_index)
            chunk_by_index = {c.chunk_index: c for c in chunks}
            enabled_formats = list(
                workspace.enabled_question_types or settings.default_enabled_question_types
            )
            title_hint = (
                title_override.strip()
                if title_override and title_override.strip()
                else workspace.title
            )
            syllabus_text = format_chunks_for_extraction(
                chunks,
                max_chars=settings.max_graph_extract_chars,
            )

            workspace.ingest_status = "processing"
            workspace.ingest_progress = 15
            workspace.ingest_stage = "Extracting concept graph"
            await session.commit()

            async def _mark_retrying(_retry_num: int, _delay: float) -> None:
                workspace.ingest_stage = "Retrying concept graph extraction"
                workspace.updated_at = utc_now()
                await session.commit()

            raw_payload = await _extract_graph_with_timeout_retry(
                llm_provider=llm_provider,
                settings=settings,
                syllabus_text=syllabus_text,
                title_hint=title_hint,
                source_mode=workspace.source_mode or "notes",
                workspace_id=workspace.id,
                on_retry=_mark_retrying,
            )

            dag_payload, _dropped_edges = enforce_dag(raw_payload)
            if not (title_override and title_override.strip()):
                workspace.title = dag_payload.title[:255]

            key_to_node: dict[str, ConceptNode] = {}
            for node_payload in dag_payload.nodes:
                metadata: dict[str, object] = {}
                if node_payload.difficulty_tier is not None:
                    metadata["difficulty_tier"] = node_payload.difficulty_tier
                if node_payload.tags:
                    metadata["tags"] = node_payload.tags
                if node_payload.module_hint:
                    metadata["module"] = node_payload.module_hint

                node = ConceptNode(
                    workspace_id=workspace.id,
                    concept_key=node_payload.concept_key,
                    name=node_payload.name,
                    description=node_payload.description,
                    pack_status="queued",
                    metadata_json=metadata,
                )
                node.source_chunks = _select_chunks_for_node(
                    node_payload=node_payload,
                    chunk_by_index=chunk_by_index,
                    all_chunks=chunks,
                )
                session.add(node)
                key_to_node[node_payload.concept_key] = node

            _rescope_overused_intro_chunks(
                dag_payload=dag_payload,
                key_to_node=key_to_node,
                all_chunks=chunks,
            )
            ensure_all_chunks_mapped(
                workspace_id=workspace.id,
                chunks=chunks,
                nodes=list(key_to_node.values()),
            )
            await session.flush()

            dag = nx.DiGraph()
            for key in key_to_node:
                dag.add_node(key)
            for edge_payload in dag_payload.edges:
                session.add(
                    PrerequisiteEdge(
                        workspace_id=workspace.id,
                        source_node_id=key_to_node[edge_payload.source_key].id,
                        target_node_id=key_to_node[edge_payload.target_key].id,
                        weight=edge_payload.weight,
                        rationale=edge_payload.rationale,
                    )
                )
                dag.add_edge(edge_payload.source_key, edge_payload.target_key)

            topo_keys = list(nx.topological_sort(dag))
            ordered_node_ids = [key_to_node[k].id for k in topo_keys]

            workspace.ingest_progress = 30
            workspace.ingest_stage = f"Building study packs (0/{len(ordered_node_ids)})"
            workspace.updated_at = utc_now()
            await session.commit()
    except Exception as exc:
        logger.exception("Stage 1 ingestion failed for workspace=%s", workspace_id)
        async with session_factory() as fail_session:
            ws = await fail_session.get(Workspace, workspace_id)
            if ws is not None:
                ws.ingest_status = "failed"
                ws.ingest_stage = "Failed"
                ws.ingest_error = str(exc)
                ws.updated_at = utc_now()
                await fail_session.commit()
        return

    # Stage 2: Parallel study pack pool (topological order, foundations first)
    await run_workspace_study_pack_pool(
        session_factory=session_factory,
        llm_provider=llm_provider,
        settings=settings,
        workspace_id=workspace_id,
        ordered_node_ids=ordered_node_ids,
        requested_formats=enabled_formats,
    )


async def ingest_syllabus(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    pdf_bytes: bytes,
    filename: str,
    title_override: str | None = None,
    bkt_overrides: WorkspaceBKTSettingsOverride | None = None,
    owner_id: UUID | None = None,
    enabled_question_types: list[str] | None = None,
    reference_pdf_bytes: bytes | None = None,
    reference_filename: str | None = None,
    question_focus_hint: str | None = None,
    difficulty_level: str | None = None,
) -> WorkspaceIngestResponse:
    """Synchronous syllabus ingest helper (extract chunks, DAG with temp=0.0, persist)."""
    extracted_chunks, page_count, _used_vision = await extract_source_chunks_with_fallback(
        pdf_bytes=pdf_bytes,
        filename=filename,
        settings=settings,
        llm_provider=llm_provider,
    )
    ref_filename_resolved, ref_summary_resolved = await analyze_reference_paper_style(
        settings=settings,
        llm_provider=llm_provider,
        reference_pdf_bytes=reference_pdf_bytes,
        reference_filename=reference_filename,
        question_focus_hint=question_focus_hint,
    )
    source_mode = classify_source_mode(
        extracted_chunks,
        settings=settings,
        page_count=page_count,
    )
    content_hash = compute_content_hash(pdf_bytes)
    title_hint = title_override.strip() if title_override and title_override.strip() else filename
    syllabus_text = format_chunks_for_extraction(
        extracted_chunks,
        max_chars=settings.max_graph_extract_chars,
    )

    raw_payload = await _extract_graph_with_timeout_retry(
        llm_provider=llm_provider,
        settings=settings,
        syllabus_text=syllabus_text,
        title_hint=title_hint,
        source_mode=source_mode,
    )

    dag_payload, dropped_edges = enforce_dag(raw_payload)
    resolved_title = (
        title_override.strip() if title_override and title_override.strip() else dag_payload.title
    )
    bkt_settings = (
        bkt_overrides.resolve(settings)
        if bkt_overrides is not None
        else WorkspaceBKTSettings.from_app_settings(settings)
    )
    formats = _normalize_enabled_formats(enabled_question_types, settings)
    resolved_difficulty = _normalize_difficulty_level(difficulty_level, settings)

    workspace = Workspace(
        owner_id=owner_id,
        title=resolved_title,
        source_filename=filename,
        content_hash=content_hash,
        ingest_status="completed",
        ingest_progress=100,
        ingest_stage="Completed",
        source_mode=source_mode,
        difficulty_level=resolved_difficulty,
        reference_filename=ref_filename_resolved,
        reference_style_summary=ref_summary_resolved,
        enabled_question_types=formats,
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

    chunk_rows: list[SourceChunk] = []
    chunk_by_index: dict[int, SourceChunk] = {}
    for ch in extracted_chunks:
        row = SourceChunk(
            workspace_id=workspace.id,
            chunk_index=ch.chunk_index,
            page_range=ch.page_range,
            content_text=ch.content_text,
            module_hint=ch.module_hint,
        )
        session.add(row)
        chunk_rows.append(row)
        chunk_by_index[ch.chunk_index] = row
    await session.flush()

    key_to_node: dict[str, ConceptNode] = {}
    for node_payload in dag_payload.nodes:
        metadata: dict[str, object] = {}
        if node_payload.difficulty_tier is not None:
            metadata["difficulty_tier"] = node_payload.difficulty_tier
        if node_payload.tags:
            metadata["tags"] = node_payload.tags
        if node_payload.module_hint:
            metadata["module"] = node_payload.module_hint

        node = ConceptNode(
            workspace_id=workspace.id,
            concept_key=node_payload.concept_key,
            name=node_payload.name,
            description=node_payload.description,
            pack_status="queued",
            metadata_json=metadata,
        )
        node.source_chunks = _select_chunks_for_node(
            node_payload=node_payload,
            chunk_by_index=chunk_by_index,
            all_chunks=chunk_rows,
        )
        session.add(node)
        key_to_node[node_payload.concept_key] = node

    _rescope_overused_intro_chunks(
        dag_payload=dag_payload,
        key_to_node=key_to_node,
        all_chunks=chunk_rows,
    )
    ensure_all_chunks_mapped(
        workspace_id=workspace.id,
        chunks=chunk_rows,
        nodes=list(key_to_node.values()),
    )
    await session.flush()

    for edge_payload in dag_payload.edges:
        session.add(
            PrerequisiteEdge(
                workspace_id=workspace.id,
                source_node_id=key_to_node[edge_payload.source_key].id,
                target_node_id=key_to_node[edge_payload.target_key].id,
                weight=edge_payload.weight,
                rationale=edge_payload.rationale,
            )
        )

    await session.commit()
    await session.refresh(workspace)

    return WorkspaceIngestResponse(
        workspace_id=workspace.id,
        title=workspace.title,
        source_filename=workspace.source_filename,
        is_public=workspace.is_public,
        content_hash=workspace.content_hash,
        reused_existing=False,
        ingest_status=workspace.ingest_status,
        ingest_progress=workspace.ingest_progress,
        ingest_stage=workspace.ingest_stage,
        source_mode=workspace.source_mode or "notes",  # type: ignore[arg-type]
        difficulty_level=workspace.difficulty_level or "auto",  # type: ignore[arg-type]
        reference_filename=workspace.reference_filename,
        reference_style_summary=workspace.reference_style_summary,
        enabled_question_types=formats,
        node_count=len(dag_payload.nodes),
        edge_count=len(dag_payload.edges),
        chunk_count=len(chunk_rows),
        dropped_edges=dropped_edges,
        settings=bkt_settings,
        created_at=workspace.created_at,
    )


async def _load_question_counts_by_node(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: str | None = None,
) -> dict[UUID, dict[str, int]]:
    stmt = (
        select(
            DiagnosticQuestion.node_id,
            DiagnosticQuestion.question_type,
            func.count(DiagnosticQuestion.id),
        )
        .where(DiagnosticQuestion.workspace_id == workspace_id)
        .group_by(DiagnosticQuestion.node_id, DiagnosticQuestion.question_type)
    )
    if user_id is not None:
        stmt = stmt.where(DiagnosticQuestion.user_id == user_id)
    rows = (await session.execute(stmt)).all()
    counts: dict[UUID, dict[str, int]] = {}
    for node_id, q_type, cnt in rows:
        counts.setdefault(node_id, {})[str(q_type)] = int(cnt)
    return counts


async def get_workspace_ingest_status(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID | None = None,
) -> WorkspaceIngestStatusResponse:
    """Return live ingestion progress and per-node study pack status."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.concept_nodes),
            selectinload(Workspace.prerequisite_edges),
        )
    )
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(stmt)).scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    user_filter = str(owner_id) if owner_id is not None else None
    q_counts = await _load_question_counts_by_node(session, workspace_id, user_id=user_filter)

    ready = building = queued = failed = total_q = 0
    node_statuses: list[NodePackStatusRead] = []
    for node in sorted(workspace.concept_nodes, key=lambda n: n.concept_key):
        if node.pack_status == "ready":
            ready += 1
        elif node.pack_status == "building":
            building += 1
        elif node.pack_status == "failed":
            failed += 1
        else:
            queued += 1
        counts_map = q_counts.get(node.id, {})
        node_total = sum(counts_map.values())
        total_q += node_total
        node_statuses.append(
            NodePackStatusRead(
                node_id=node.id,
                concept_key=node.concept_key,
                pack_status=node.pack_status,
                pack_error=(node.metadata_json or {}).get("pack_error"),
                question_counts_by_type=counts_map,
                total_questions=node_total,
            )
        )

    return WorkspaceIngestStatusResponse(
        workspace_id=workspace.id,
        title=workspace.title,
        ingest_status=workspace.ingest_status,
        ingest_progress=workspace.ingest_progress,
        ingest_stage=workspace.ingest_stage,
        ingest_error=workspace.ingest_error,
        source_mode=workspace.source_mode or "notes",  # type: ignore[arg-type]
        difficulty_level=workspace.difficulty_level or "auto",  # type: ignore[arg-type]
        reference_filename=workspace.reference_filename,
        reference_style_summary=workspace.reference_style_summary,
        enabled_question_types=list(workspace.enabled_question_types or []),
        node_count=len(workspace.concept_nodes),
        edge_count=len(workspace.prerequisite_edges),
        ready_node_count=ready,
        building_node_count=building,
        queued_node_count=queued,
        failed_node_count=failed,
        total_question_count=total_q,
        nodes=node_statuses,
    )


def _serialize_graph_response(
    workspace: Workspace,
    q_counts_by_node: dict[UUID, dict[str, int]],
    hide_filename: bool = False,
) -> GraphResponse:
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
    resolved_settings = resolve_workspace_bkt_settings(workspace)

    is_syllabus_mode = (workspace.source_mode or "notes") == "syllabus"
    serialized_nodes = [
        ConceptNodeRead(
            id=node.id,
            concept_key=node.concept_key,
            name=node.name,
            description=node.description,
            notes_markdown=node.notes_markdown,
            pack_status=node.pack_status,
            pack_error=(node.metadata_json or {}).get("pack_error"),
            source_page_ranges=(
                []
                if is_syllabus_mode
                else [
                    c.page_range
                    for c in sorted(node.source_chunks, key=lambda ch: ch.chunk_index)
                ]
            ),
            question_counts_by_type=q_counts_by_node.get(node.id, {}),
            metadata_json=dict(node.metadata_json or {}),
            created_at=node.created_at,
        )
        for node in ordered_nodes
    ]

    return GraphResponse(
        workspace_id=workspace.id,
        title=workspace.title,
        source_filename="" if hide_filename else workspace.source_filename,
        is_public=workspace.is_public,
        ingest_status=workspace.ingest_status,
        ingest_progress=workspace.ingest_progress,
        ingest_stage=workspace.ingest_stage,
        source_mode=workspace.source_mode or "notes",  # type: ignore[arg-type]
        difficulty_level=workspace.difficulty_level or "auto",  # type: ignore[arg-type]
        reference_filename=None if hide_filename else workspace.reference_filename,
        reference_style_summary=None if hide_filename else workspace.reference_style_summary,
        enabled_question_types=list(workspace.enabled_question_types or []),
        settings=resolved_settings,
        nodes=serialized_nodes,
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


async def get_workspace_graph(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID | None = None,
) -> GraphResponse:
    """Load a persisted workspace concept DAG and compute its topological ordering."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
        )
    )
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    result = await session.execute(stmt)
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    user_filter = str(owner_id) if owner_id is not None else None
    q_counts = await _load_question_counts_by_node(session, workspace_id, user_id=user_filter)
    return _serialize_graph_response(workspace, q_counts, hide_filename=False)


async def list_workspaces(
    session: AsyncSession,
    owner_id: UUID | None = None,
) -> WorkspaceListResponse:
    """List persisted workspaces scoped to owner_id when provided."""
    stmt = (
        select(Workspace)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes),
            selectinload(Workspace.prerequisite_edges),
        )
        .order_by(Workspace.created_at.desc())
    )
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    result = await session.execute(stmt)
    workspaces = list(result.scalars().all())
    return WorkspaceListResponse(
        workspaces=[
            WorkspaceSummary(
                workspace_id=ws.id,
                title=ws.title,
                source_filename=ws.source_filename,
                is_public=ws.is_public,
                ingest_status=ws.ingest_status,
                ingest_progress=ws.ingest_progress,
                source_mode=ws.source_mode or "notes",  # type: ignore[arg-type]
                difficulty_level=ws.difficulty_level or "auto",  # type: ignore[arg-type]
                reference_filename=ws.reference_filename,
                reference_style_summary=ws.reference_style_summary,
                enabled_question_types=list(ws.enabled_question_types or []),
                node_count=len(ws.concept_nodes),
                edge_count=len(ws.prerequisite_edges),
                settings=resolve_workspace_bkt_settings(ws),
                created_at=ws.created_at,
                updated_at=ws.updated_at,
            )
            for ws in workspaces
        ]
    )


async def list_public_workspaces(
    session: AsyncSession,
) -> PublicWorkspaceListResponse:
    """List showcase workspaces explicitly marked is_public=True with cached question counts."""
    stmt = (
        select(Workspace)
        .where(Workspace.is_public.is_(True))
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes),
            selectinload(Workspace.prerequisite_edges),
        )
        .order_by(Workspace.updated_at.desc(), Workspace.created_at.desc())
    )
    result = await session.execute(stmt)
    workspaces = list(result.scalars().all())

    counts_by_ws: dict[UUID, int] = {}
    if workspaces:
        ws_ids = [ws.id for ws in workspaces]
        count_stmt = (
            select(DiagnosticQuestion.workspace_id, func.count(DiagnosticQuestion.id))
            .where(DiagnosticQuestion.workspace_id.in_(ws_ids))
            .group_by(DiagnosticQuestion.workspace_id)
        )
        count_result = await session.execute(count_stmt)
        counts_by_ws = {ws_id: int(count) for ws_id, count in count_result.all()}

    return PublicWorkspaceListResponse(
        workspaces=[
            PublicWorkspaceSummary(
                workspace_id=ws.id,
                title=ws.title,
                source_mode=ws.source_mode or "notes",  # type: ignore[arg-type]
                difficulty_level=ws.difficulty_level or "auto",  # type: ignore[arg-type]
                node_count=len(ws.concept_nodes),
                edge_count=len(ws.prerequisite_edges),
                cached_question_count=counts_by_ws.get(ws.id, 0),
                settings=resolve_workspace_bkt_settings(ws),
                created_at=ws.created_at,
                updated_at=ws.updated_at,
            )
            for ws in workspaces
        ]
    )


async def get_public_workspace_graph(
    session: AsyncSession,
    workspace_id: UUID,
) -> GraphResponse:
    """Load a concept DAG strictly when the workspace is marked is_public=True."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id, Workspace.is_public.is_(True))
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
        )
    )
    result = await session.execute(stmt)
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Public workspace {workspace_id} not found.")

    q_counts = await _load_question_counts_by_node(session, workspace_id, user_id=None)
    return _serialize_graph_response(workspace, q_counts, hide_filename=True)


async def get_public_demo_question(
    session: AsyncSession,
    workspace_id: UUID,
    request: DemoQuestionRequest,
) -> DemoQuestionResponse:
    """Return an already-cached diagnostic question for a public workspace (read-only)."""
    ws_stmt = select(Workspace.id).where(
        Workspace.id == workspace_id,
        Workspace.is_public.is_(True),
    )
    ws_result = await session.execute(ws_stmt)
    if ws_result.scalar_one_or_none() is None:
        raise WorkspaceNotFoundError(f"Public workspace {workspace_id} not found.")

    q_stmt = (
        select(DiagnosticQuestion, ConceptNode)
        .join(ConceptNode, DiagnosticQuestion.node_id == ConceptNode.id)
        .where(DiagnosticQuestion.workspace_id == workspace_id)
        .order_by(DiagnosticQuestion.created_at.desc(), DiagnosticQuestion.id.asc())
    )
    rows = list((await session.execute(q_stmt)).all())
    if not rows:
        return DemoQuestionResponse(
            workspace_id=workspace_id,
            has_question=False,
            question=None,
            available_count=0,
        )

    candidates = rows
    if request.target_node_id is not None:
        node_matches = [row for row in candidates if row[0].node_id == request.target_node_id]
        if node_matches:
            candidates = node_matches

    if request.question_type is not None:
        type_matches = [row for row in candidates if row[0].question_type == request.question_type]
        if type_matches:
            candidates = type_matches

    excluded = set(request.exclude_question_ids)
    if excluded:
        unseen = [row for row in candidates if row[0].id not in excluded]
        if unseen:
            candidates = unseen

    question, node = candidates[0]
    return DemoQuestionResponse(
        workspace_id=workspace_id,
        has_question=True,
        question=DemoQuestionItem(
            question_id=question.id,
            node_id=question.node_id,
            concept_key=node.concept_key,
            concept_name=node.name,
            question_type=question.question_type,  # type: ignore[arg-type]
            question_text=question.question_text,
            options=list(question.options or []),
            correct_answer=question.correct_answer,
            accepted_answers=list(question.accepted_answers or []),
            required_keywords=list(question.required_keywords or []),
            model_answer=question.model_answer,
            source_page_range=question.source_page_range,
            origin=question.origin,
            micro_explanation=question.micro_explanation,
        ),
        available_count=len(rows),
    )


async def get_workspace_mastery(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: str,
    owner_id: UUID | None = None,
) -> WorkspaceMasteryResponse:
    """Return per-concept mastery probabilities for a user within a workspace."""
    ws_stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes),
        )
    )
    if owner_id is not None:
        ws_stmt = ws_stmt.where(Workspace.owner_id == owner_id)
    ws_result = await session.execute(ws_stmt)
    workspace = ws_result.scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    bkt = resolve_workspace_bkt_settings(workspace)

    mastery_stmt = select(UserMastery).where(
        UserMastery.workspace_id == workspace_id,
        UserMastery.user_id == user_id,
    )
    mastery_result = await session.execute(mastery_stmt)
    records_by_node = {rec.node_id: rec for rec in mastery_result.scalars().all()}

    ordered_nodes = sorted(workspace.concept_nodes, key=lambda n: n.concept_key)
    node_mastery: list[NodeMasteryRead] = []
    for node in ordered_nodes:
        rec = records_by_node.get(node.id)
        p_mastery = rec.p_mastery if rec is not None else bkt.p_init
        node_mastery.append(
            NodeMasteryRead(
                node_id=node.id,
                concept_key=node.concept_key,
                name=node.name,
                p_mastery=p_mastery,
                attempts=rec.attempts if rec is not None else 0,
                correct_attempts=rec.correct_attempts if rec is not None else 0,
                mastered=p_mastery >= bkt.mastery_threshold,
                last_practiced_at=rec.last_practiced_at if rec is not None else None,
            )
        )

    return WorkspaceMasteryResponse(
        workspace_id=workspace.id,
        user_id=user_id,
        settings=bkt,
        nodes=node_mastery,
    )


async def update_workspace_settings(
    session: AsyncSession,
    workspace_id: UUID,
    overrides: WorkspaceSettingsUpdateRequest,
    owner_id: UUID | None = None,
) -> WorkspaceSettingsUpdateResponse:
    """Update per-workspace BKT parameters and visibility in PostgreSQL."""
    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .options(selectinload(Workspace.bkt_settings_row))
    )
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    result = await session.execute(stmt)
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    current = resolve_workspace_bkt_settings(workspace)
    updates = overrides.model_dump(exclude_none=True)
    is_public_update = updates.pop("is_public", None)
    difficulty_level_update = updates.pop("difficulty_level", None)
    updated = current.model_copy(update=updates)

    if workspace.bkt_settings_row is None:
        workspace.bkt_settings_row = WorkspaceSettings(
            workspace_id=workspace.id,
            p_init=updated.p_init,
            p_transit=updated.p_transit,
            p_slip=updated.p_slip,
            p_guess=updated.p_guess,
            mastery_threshold=updated.mastery_threshold,
        )
    else:
        workspace.bkt_settings_row.p_init = updated.p_init
        workspace.bkt_settings_row.p_transit = updated.p_transit
        workspace.bkt_settings_row.p_slip = updated.p_slip
        workspace.bkt_settings_row.p_guess = updated.p_guess
        workspace.bkt_settings_row.mastery_threshold = updated.mastery_threshold

    if is_public_update is not None:
        workspace.is_public = bool(is_public_update)
    if difficulty_level_update is not None:
        workspace.difficulty_level = str(difficulty_level_update)

    workspace.settings = updated.model_dump()
    workspace.updated_at = utc_now()

    await session.commit()
    await session.refresh(workspace)

    return WorkspaceSettingsUpdateResponse(
        workspace_id=workspace.id,
        is_public=workspace.is_public,
        difficulty_level=workspace.difficulty_level or "auto",  # type: ignore[arg-type]
        settings=updated,
        updated_at=workspace.updated_at,
    )


async def delete_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID,
) -> WorkspaceDeleteResponse:
    """Permanently delete a workspace owned by owner_id and cascade to all child rows."""
    from app.services.study_pack import cancel_workspace_pack_queue

    stmt = (
        select(Workspace)
        .where(Workspace.id == workspace_id, Workspace.owner_id == owner_id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
            selectinload(Workspace.mastery_records),
            selectinload(Workspace.diagnostic_questions),
            selectinload(Workspace.source_chunks),
            selectinload(Workspace.reference_paper_questions),
        )
    )
    workspace = (await session.execute(stmt)).scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")

    cancel_workspace_pack_queue(workspace_id)
    for node in workspace.concept_nodes:
        node.source_chunks.clear()
    await session.delete(workspace)
    await session.commit()

    return WorkspaceDeleteResponse(workspace_id=workspace_id, deleted=True)
