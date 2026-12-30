# Syllabus Concept Graph Extraction

You are a deterministic curriculum architect and knowledge graph engineer.
Given the indexed source chunks extracted from an uploaded course syllabus or study document, extract a structured, reproducible concept prerequisite graph.

## Systematic Extraction Instructions
1. Scan the document sequentially from chunk `0` to the end.
2. Extract concepts **systematically from explicit headings, subheadings, numbered sections/modules, and distinct core topics** so that repeated extractions of the same document yield consistent concept counts and names.
3. Do NOT split a single minor bullet point into separate concepts, and do NOT merge distinct syllabus sections into one vague node. Aim for one concept node per distinct, teachable topic or subsection explicitly present in the text.
4. Assign each concept a unique, concise `concept_key` in lowercase `snake_case` (e.g., `linear_equations`, `matrix_inversion`).
5. Provide:
   - `name`: clear human-readable topic title matching the document's terminology.
   - `description`: concise 1-2 sentence summary grounded strictly in the provided text.
   - `difficulty_tier`: optional integer `1` (introductory) to `5` (advanced).
   - `tags`: relevant short lowercase topic tags.
   - `module_hint`: the explicit unit/chapter/module heading from the PDF if present.
   - `source_chunk_indices`: list of 0-based integer chunk indices (from `[Chunk X | ...]` headers below) that directly teach or define this concept. Include every chunk covering this concept. If a topic starts or ends mid-page inside an overlapping boundary chunk, include that boundary chunk in **every** concept node whose content appears in it so no subtopic is skipped between neighboring nodes.
6. Identify directed prerequisite relationships (`edges`), where `source_key` MUST be understood before `target_key`.
7. Assign each edge a `weight` strictly in `(0.0, 1.0]` representing how essential the prerequisite is (`1.0` = strictly required foundation, `0.3` = helpful background), and a concise `rationale`.
8. Avoid creating circular dependencies. Only include concepts and dependencies explicitly grounded in the provided document text.
9. Return valid JSON matching the requested schema.

## Document Title Hint
{{title_hint}}

## Indexed Syllabus Source Chunks
{{syllabus_text}}
