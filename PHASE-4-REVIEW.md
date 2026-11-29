# Phase 4 Review

## Changes

- Generator requests may specify an owned project, product, exact product version,
  and module. Selected snippets must belong to a selected project.
- Retrieval selects the caller's reviewed facts with evidence and matching scope;
  experiences additionally require an existing snippet-version reference. Matching
  uses a simple name/token heuristic. Conflicting typed parameter groups are
  omitted and their count is reported to the generator UI.
- At most six matched facts are supplied as bounded JSON alongside existing
  knowledge and snippets. The prompt distinguishes scoped experiences from
  product-semantic evidence. A failed fact database query fails the request.
- Automatic snippet retrieval applies the selected project filter. Explicitly
  selected snippets are retained. The existing top-three distance ordering remains
  unchanged; no uncalibrated distance threshold is imposed.

## Evidence and limits

- Synthetic pgvector case: with two vectors belonging to different projects, the
  selected-project filter retains the matching project's vector and excludes the
  other project's vector. This is a scope check, not a relevance benchmark.
- The final targeted suite passed 24 backend tests. Synthetic tests cover matching
  scope, ownership, candidate exclusion, exact
  versions, contradictions, a bounded context, mocked generator integration,
  and the database-failure path. No real GPT-4o mini evaluation was performed.
- Per-fact limits bound selected JSON fields, not total prompt tokens. No before/after
  token or cost comparison or production relevance measurement was performed.
- Type/cardinality conflicts are detected only among matching applicable parameter
  facts. Other semantic disagreements are not detected. The legacy knowledge and
  snippet retrieval paths remain independently scoped and are not made private by
  this change when no project is selected.
- The deterministic validator still reads legacy `structured_details`, not the
  new facts. Reviewed facts guide the model but do not guarantee compliance; the
  prompt's precedence instruction is not an enforcement mechanism.
- Scope matching is exact and the implementation scans applicable private facts
  before token filtering; large collections need profiling. Embedding model
  provenance is not recorded, so mixed embedding spaces remain a risk.
- No automatic extraction or provider migration was added without measured
  justification. Existing crawler output and owner assertions are not independent
  validation. User review and test references do not prove a test has run.

## Files and migration

Changed `backend/app/services/knowledge_retrieval.py`,
`backend/app/services/ai_service.py`, `backend/app/api/v1/endpoints/generator.py`,
`backend/app/schemas/generator.py`, `backend/tests/test_knowledge_retrieval.py`,
`frontend/src/api/generator.ts`, `frontend/src/api/projects.ts`,
`frontend/src/api/snippets.ts`, `frontend/src/api/users.ts`, and
`frontend/src/pages/Generator.tsx`. No phase-4 migration.

## Follow-up

Build a labeled, versioned retrieval and generation benchmark before introducing a
distance threshold or claiming lower costs. Evaluate precision and recall,
conflicts, semantic errors, prompt tokens, and latency with representative data.
Define embedding provenance and a safe scoped validator interface before integrating
typed facts into deterministic checks.
