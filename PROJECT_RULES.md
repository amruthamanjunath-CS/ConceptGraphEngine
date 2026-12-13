# Project Rules — Adaptive Concept-Graph Engine

All contributors and automated agents working in this repository MUST strictly enforce the following rules across all phases. Pull requests or changes violating any rule below must be rejected.

## 1. Zero Hardcoded Configuration, Secrets, URLs, Ports, CORS Origins, or Model Names
- Never hardcode API keys, database credentials, hostnames, URLs, port numbers, CORS origins, or LLM model identifiers in Python, TypeScript, SQL, or Docker files.
- All backend configuration MUST be loaded from environment variables via Pydantic `BaseSettings` in `backend/app/core/config.py`.
- All frontend environment variables MUST be read via `process.env.NEXT_PUBLIC_*` (validated in `frontend/src/lib/env.ts`) with no fallback URL literals.
- Every environment variable required or supported by the application MUST be documented in `.env.example`.

## 2. Zero Hardcoded Curricula, Subjects, Nodes, or Mock Data
- Never embed sample syllabi, predefined subject trees, static concept nodes, hardcoded prerequisite edges, or mock quiz questions anywhere in production or frontend source code.
- All curricula, concept graphs, mastery records, and assessments MUST originate dynamically from user uploads (e.g., syllabus PDFs) and PostgreSQL persistence.
- Automated tests may construct synthetic, ephemeral fixtures in-memory within `backend/tests/` only.

## 3. Zero Magic Numbers — Configurable Knowledge Tracing & Thresholds
- Never embed raw numeric literals for Bayesian Knowledge Tracing parameters (`p_init`, `p_transit`, `p_slip`, `p_guess`), mastery thresholds, retry counts, backoff timings, or upload limits inside business logic or routes.
- All Knowledge Tracing parameters and mastery thresholds MUST be stored in the configurable workspace settings schema (`WorkspaceBKTSettings`) persisted per workspace in PostgreSQL, with centralized defaults defined in `backend/app/core/config.py`.

## 4. Prompt Isolation & Strict Pydantic v2 Validation
- All LLM prompts MUST live exclusively as Markdown files under `backend/app/prompts/*.md`. Inline prompt strings or prompt templates in `.py` files are strictly forbidden.
- Every LLM call MUST request structured JSON output matching a Pydantic v2 schema and MUST validate the response through `model_validate_json` / `model_validate` before downstream use.

## 5. Mandatory `pytest` Coverage
- Every backend service, core module (configuration, LLM client/retry logic), and FastAPI route MUST have corresponding `pytest` unit/integration tests under `backend/tests/`.
- Backend tests MUST run deterministically offline without calling external LLM APIs (use mocked providers/transports) and MUST pass before any change is considered complete.
