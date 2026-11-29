# Phase 1 Review

## Implemented

- Added PowerShell AST parsing without executing the generated script.
- Reported potential boolean/collection parameter mismatches against explicit
  parameter types already stored in `structured_details.parameters`.
- Checked explicitly supplied `structured_details.mappings` entries, with
  `parameter` and `value_type` fields, against those parameter types.
- Added distinct `type_mismatch`, `mapping_mismatch`, `syntax_error`, and
  `parser_unavailable` findings. Dynamic values, ambiguous cmdlets, missing types,
  and unsupported types are counted as unresolved.
- Added per-generation counts of checked and unresolved cases and mismatches.
  Findings and limitations are displayed in both Generator and Editor.
- Retained the existing cmdlet-only `is_valid` and `confidence_score` fields for
  compatibility. They are not semantic correctness metrics.

## Files

- `backend/app/services/knowledge_validator.py`
- `backend/app/scripts/analyze_command_arguments.ps1`
- `backend/tests/test_knowledge_validator.py`
- `frontend/src/api/generator.ts`
- `frontend/src/components/SemanticValidationNotice.tsx`
- `frontend/src/pages/Generator.tsx`
- `frontend/src/pages/Editor.tsx`
- `IMPLEMENTATION_PLAN.md`

## Migration

- No database migration or backfill. The semantic report is additive in the existing
  `rag_info.validation` response.

## Measurements

- Targeted backend tests: 14 passed, including 10 knowledge-validator tests and
  4 existing analyzer tests. Tests use synthetic metadata, not production data.
- Backend Ruff checks on changed Python files: passed.
- Frontend production build and ESLint: passed. Vite reported existing bundle-size
  and outdated Browserslist data warnings.
- No production baseline, aggregate quality metric, model evaluation, or token-cost
  measurement was performed; no production improvement is claimed.

## Limitations and open issues

- The implemented mapping check compares explicit mapping metadata with parameter
  metadata. The current generator produces PowerShell, not a structured UI model,
  and the repository does not currently populate this mapping format. It cannot
  validate arbitrary UI/API mappings or detect semantic errors not present in the
  metadata.
- Only limited literal boolean/collection comparisons are supported. PowerShell
  coercions, element types, variables, expression results, positional arguments,
  parameter aliases, and full semantic meaning are not validated. A finding is a
  warning, not proof that PowerShell cannot bind the argument.
- The legacy `is_valid` and confidence values remain cmdlet-name checks; a semantic
  finding may coexist with `is_valid: true`. Consumers must examine `semantics`.
- Metadata is not yet scoped, versioned, or reviewed; matches with more than one
  cmdlet entity are unresolved. The checks do not establish that the source
  metadata is correct.
- Parsing starts a synchronous PowerShell process per generation. PowerShell is
  included in the backend image; if unavailable or parsing fails, the result
  explicitly reports an unavailable semantic check.
- Tests exercised a local PowerShell 7.4.1 binary, mocked database queries, and
  an isolated in-memory SQLite database, not PostgreSQL or a real model request.

## Phase 2 recommendation

- Add versioned semantic facts and per-fact evidence without overwriting legacy
  `structured_details` or treating legacy data as reviewed.
- Resolve project visibility and legacy ownerless projects before exposing
  project-scoped facts or learning. Current project endpoints authenticate users
  but do not filter by owner; changing that behavior is a product decision.
- Replace the provisional mapping format with a reviewed typed representation,
  and build real UI/API mapping validation only when those artifacts are available.
