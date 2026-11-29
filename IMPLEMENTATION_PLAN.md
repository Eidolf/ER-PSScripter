# Knowledge and Learning Evolution Plan

## Target

Extend the existing knowledge and snippet infrastructure with measurable validation,
typed, scoped and evidenced knowledge, reviewed learning, and selective retrieval.
Keep existing APIs compatible where feasible and do not depend on a larger model.
GPT-4o mini remains a target, not a prerequisite for deterministic checks.

## Repository inventory

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| Snippets, project association, versions | Present | `backend/app/models/snippet.py` and `snippet_version.py`; versioning does not prove correctness. |
| Sources, entities, relations, JSON details | Present | `backend/app/models/knowledge.py`; detailed semantics are not schema-enforced. |
| Crawler and hybrid retrieval | Partial | `knowledge_crawler.py` extracts names and syntax; `knowledge_retrieval.py` has a vector query, but no entity embedding write path was found. |
| Validation | Partial | `knowledge_validator.py` checks cmdlet-like names, not parameter or mapping semantics. |
| Regression tests and quality metrics | Partial | Analyzer tests exist; knowledge semantic tests and outcome-based metrics are absent. Existing health metrics are inventory proxies. |
| Project isolation | Partial | Snippets have `project_id`, but generator requests lack it; project endpoints authenticate without owner filtering. |
| Evidence, version and review | Partial | Sources and URLs exist; per-assertion provenance, review lifecycle and product version scope are absent. |
| Corrections and verified successes | Missing | No persisted, reviewed learning process or test-evidence linkage was found. |
| Knowledge backup | Missing | Application backup exports projects and snippets, not knowledge tables or snippet versions. |

## Phases and task inventory

Effort estimates are indicative person-days, include focused tests, and assume access
to a disposable PostgreSQL instance and timely domain review. They are not delivery
commitments. File lists are initial targets and may change based on implementation.

| ID / priority / effort | Task and anticipated files | Data model | Test strategy and acceptance |
| --- | --- | --- | --- |
| 1.1 / P0 / 2-4d | Extend `backend/app/services/knowledge_validator.py` with explicit finding classes, type/cardinality and mapping checks on structured evidence. | No migration; legacy entries remain unknown rather than asserted correct. | Unit regressions for collection vs boolean, invalid mapping, unknown and matching values; no silent success. |
| 1.2 / P0 / 1-3d | Wire validation and measured outcome counts through `ai_service.py`, `schemas/generator.py` and existing UI as appropriate. | Backward-compatible response fields only. | Test report shape, visibility, warning behavior and unchanged legacy response fields. |
| 1.3 / P0 / 1-2d | Add knowledge regression fixtures/tests and `PHASE-1-REVIEW.md`. | None. | Report actual test counts and known limitations; no fabricated live metrics. |
| 2.1 / P0 / 3-6d | Define typed knowledge schema in `schemas/knowledge.py`; evolve `models/knowledge.py` and `knowledge_service.py` as needed. | Additive nullable fields or versioned structured details; retain legacy records and APIs. | Validate type, cardinality, evidence, status, unknown values and legacy compatibility. |
| 2.2 / P0 / 3-5d | Add product/project/version scope, source evidence and conflict-aware persistence; update `knowledge_retrieval.py` and relevant endpoints. | Additive migration if required; no destructive backfill. | Test scope separation, multiple versions, conflicts, old data and migration upgrade/downgrade on disposable DB. |
| 2.3 / P1 / 1-2d | Record migration and risks in `PHASE-2-REVIEW.md`; extend backup if new persisted knowledge requires it. | Versioned backup format if applicable. | Backup round-trip and migration verification. |
| 3.1 / P0 / 3-5d | Capture corrections and successful examples through existing knowledge APIs/services; record candidate, provenance, scope, review state and regression reference. | Additive storage only; no automatic promotion. | Test candidate creation, review transitions, invalid evidence and traceability. |
| 3.2 / P0 / 2-4d | Enforce privacy and authorization for project-scoped learning and retrieval, with review workflow and `PHASE-3-REVIEW.md`. | Associate candidate with project and actor where required. | Test cross-project and cross-user access, deletion/export and rejection of unreviewed facts. |
| 4.1 / P1 / 2-4d | Measure and improve `knowledge_retrieval.py` and `ai_service.py`: exact matches, verified scope/evidence, relevance threshold and token budget. | None unless embedding model provenance needs additive storage. | Compare fixed retrieval cases before/after; verify no provider-vector mixing and preserve explicitly selected snippets. |
| 4.2 / P1 / 1-2d | Add selective extraction only where a measured gap justifies it; document results in `PHASE-4-REVIEW.md`. | No speculative schema. | Test extraction against focused fixtures and measure retrieval/context change. |
| F / P0 / 1-2d | Run targeted tests and migration checks; create `IMPLEMENTATION_SUMMARY.md`. | None. | Summarize observed results, incomplete work, debt and risks; no unsupported quality claims. |

## Dependencies and decisions

1. Phase 1 establishes observable findings and regression baselines.
2. Phase 2 defines persisted semantics and evidence without reclassifying legacy data.
3. Phase 3 depends on phase 2 and a defensible project authorization policy.
4. Phase 4 uses scoped, reviewed knowledge and baseline measurements.
5. Final review depends on completed phases and verified migration/rollback.

The current project endpoints do not enforce owner filtering and existing projects can
have no owner. New facts are private to their creator; project-scoped facts can only
be created for a project owned by that creator. This conservative policy does not
change existing project access. Ownerless projects are excluded from new scoped
learning until a sharing/ownership policy is explicitly defined.

## Migration and rollback

- Prefer additive nullable columns/tables and schema-compatible defaults. Preserve
  old API fields and unverified legacy data. Never silently mark old records verified.
- Before applying a migration, back up database and validate an upgrade, downgrade,
  restore and old/new API compatibility on a disposable database. Do not run
  migrations against a shared or production database during development.
- Roll back application code and disable new behavior first. Preserve/export newly
  collected data before any downgrade that drops new fields or tables. A database
  restore is the recovery path if downgrade cannot preserve new data.
- Application backup currently omits knowledge data; address this before claiming
  that application-level backup protects the evolved learning system.

## Success criteria

- Tests demonstrate that known boolean/list and mapping mismatches are reported
  correctly and that unknown information is not presented as verified.
- Typed knowledge is scoped, versioned, evidenced and reviewable; legacy records
  remain readable without receiving unearned trust.
- Corrections and successful examples become traceable candidates, not automatic
  facts; access respects the agreed project privacy policy.
- Retrieval changes are backed by repeatable comparisons; preserve explicit user
  selection and report actual tokens/quality rather than inventing improvements.
- No shared database is mutated for tests; all four phase reviews and final summary
  report actual evidence and remaining limitations.
