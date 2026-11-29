# Phase 2 Review

## Architecture and data model

- Extended the existing knowledge model with `KnowledgeFact`, linked to an existing
  entity rather than replacing or reinterpreting legacy `structured_details`.
- Facts store a typed value, cardinality, meaning, optional product/module/version
  and project scope, multiple evidence references, owner, timestamps, and review
  status. Version requires a product; new facts are candidates.
- Added authenticated create/list endpoints. New facts are visible only to their
  creator; project-scoped facts require an owned project. Existing project access
  is unchanged, and ownerless projects cannot receive new scoped facts.
- Facts are not yet injected into generation; review and scoped retrieval are
  subsequent phases. Their values are assertions, not automatically verified truth.

## Migration result

- Revision `b12a507c91de` adds a table and indexes; it does not rewrite legacy rows.
- On a disposable PostgreSQL 15/pgvector instance: full upgrade, downgrade to the
  previous revision, and re-upgrade succeeded; a synthetic legacy entity and its
  JSON details survived the round trip.
- Downgrading drops the new table and its facts. Export a full database backup
  before downgrade. The existing application backup does not include knowledge
  data and is not sufficient for this purpose.
- Targeted tests: 17 passed across facts, semantic validation and existing analyzer.
  Changed Python files passed Ruff.

## Risks and benefit

- Typed fields and explicit evidence make factual claims inspectable without
  interpreting prose. Legacy data remains readable and unreviewed.
- The creator-private policy avoids exposing new learning data but does not support
  sharing and intentionally excludes ownerless projects. A broader policy requires
  a separately agreed authorization model.
- Exact version strings are stored, not version ranges; applicability and conflict
  handling must be enforced during retrieval. Per-fact evidence is user supplied.
- PostgreSQL migration testing used synthetic data; no production database was
  touched. The application backup still requires a separate complete database backup.
