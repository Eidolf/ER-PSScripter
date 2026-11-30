# Consolidation review

## Scope and evidence

- Target: `main`, `43be71a05d6e4dbd9ff75e879958abe4c9a312e1`.
- Source: `origin/feat/knowledge-crawler-and-graph`,
  `1354fba9fbc607457076809ff5ec59704184f895`.
- Common ancestor: `ff60fa27dd65ba33ca7e34054f08d4782929d8af`.
- [PR #1](https://github.com/Eidolf/ER-PSScripter/pull/1) targeted `main`;
  its head matched the inspected remote branch. The PR description, commit
  history, file changes and inline review comments were examined. It was
  subsequently closed without merging after selective consolidation.
- Despite its additional features, the source branch's head is dated
  2026-11-13; the target head is dated 2026-11-29. No branch was merged.

## Inventory and decisions

Categories: **A** target only; **B** source only; **C** both; **D** conflicting
or overlapping implementations; **E** obsolete; **F** regression. Category
assignments describe the compared revisions, not the consolidated result.

| Area | Category | Inventory and decision |
| --- | --- | --- |
| Entities and relations | C | Both inherit the shared entity, source and relation models and graph API. Retain the existing model and extend graph edges with descriptions. |
| Knowledge Explorer and graph | B/C | Both have the explorer and graph data; the source adds an interactive canvas with filtering, physics, exploded, cluster and hierarchy layouts, pan, zoom, dragging, pins and relationship inspection. Integrate the canvas, dynamic category filters and entity-detail navigation. The existing global graph is limited to 100 relations. |
| Sources and API | B/D | Integrate source editing and removal controls and `PUT /knowledge/sources/{id}`. Implement `DELETE /knowledge/sources/{id}` as deactivation, not physical deletion; allow reactivation via `PUT`. Preserve source identity, URL, entity references and derived knowledge. Reject deactivation while this process's crawler is running. |
| Entity deletion | B/D | The PR separately adds a global entity-delete endpoint and button. Do not adopt them: the clarified request concerns source removal, and deleting an entity would cascade to private facts. Existing fact deletion remains owner-scoped. |
| Crawl lifecycle and telemetry | B/C | Retain shared single-source and continuous crawling; integrate async API execution, busy checks, cancellation, six-hour minimum TTL, activity and created/updated/unchanged counters. Fix cancellation handoff and immediate-stop busy-state races. Partial or failed crawls are reported explicitly and do not mark a source fresh. |
| GitHub ingestion | B/C | Retain Markdown/blob ingestion and integrate repository/tree crawling. Resolve the default branch and branch names containing slashes, pin tree content to the resolved commit, and report truncated trees and lookup failures rather than silently treating them as complete. |
| Structured knowledge ingestion | B | Integrate REST/Graph, .NET and Defender XDR schema extraction and module, related-item and shared-key relation discovery. Shared-key joins are suggestions with reduced confidence, not verified joins. |
| Entity upsert | B/F | Integrate outcome telemetry without the PR's early-return regression: equal-trust description and other metadata changes must still update. Calculate the stored hash from merged details. |
| Retrieval | A/B/D | Merge technical-identifier, prefix and broader German/English keyword matching with the target's hybrid vector retrieval and private reviewed-fact retrieval. Preserve owner/project/product/version/module scope and conflicting-fact exclusion. |
| Generator context | A/B/D | Combine schema/KQL guidance and relationship descriptions with the target's reviewed facts, corrections and project experiences. Treat inferred joins as possible relationships and retrieved text as data; do not claim a complete schema when none is available. |
| Typed facts and review | A | Retain private candidate/reviewed/rejected facts, typed values, evidence, owner-only review and deletion APIs. |
| Learning | A | Retain correction candidates, prior decisions, test references and project/snippet-version-scoped experiences. Source deactivation preserves these records and their review data. |
| Semantic validation | A | Retain PowerShell argument parsing, type and mapping findings and generator/editor notices. Validation is limited and is not proof of correctness. |
| Benchmarks | A/D | Retain offline validation, learning and paired-capture tooling. Reconstruct the pre-consolidation lexical path explicitly; report consolidated entity retrieval separately from reviewed-fact retrieval, avoiding a mislabeled baseline after the retrieval change. |
| Tests | A/B | Preserve target facts, retrieval, validation, benchmark and release-version tests. The source branch adds no test files relative to the ancestor. Add focused consolidation regressions described below. |
| Migration and data model | A/B | Target adds `b12a507c91de` and `c57e94680fa1`; source adds no model or migration changes relative to the ancestor. Reuse `is_active` and the existing source foreign key; no new migration or data rewrite is required. |
| Deployment and release | A/B/E | Keep the target's release/version and rollback logic; integrate the source's entry-point cache control. Discard its older nightly `VERSION` bumps. |
| Documentation | A/B | Preserve the target's implementation, phase, benchmark and release documents; update the README and benchmark methodology. The PR adds no repository documentation files relative to the ancestor. |

## Resolved conflicts and rejected changes

- The user clarified that removal concerns documentation/crawling sources, not
  knowledge entities. A source is now inactive rather than deleted, so its
  provenance and attached entities, facts, candidates, reviews and relations
  remain intact. Reactivation is supported. A running crawler must be stopped
  before deactivation; crawler state is process-local, not a distributed lock.
- The PR's separate entity-delete behavior is not adopted because it would
  delete attached facts through the existing foreign-key cascade. This is not
  needed for source removal.
- Do not adopt the PR's upsert shortcut, old nightly versions, unconditional
  high-confidence shared-key joins, or partial GitHub tree as a complete crawl.
  Their intended features are retained using the safer behavior above.
- The PR's early return could miss equal-trust metadata updates; tests now
  exercise this regression. Cancellation could also leave or clear the wrong
  busy state; immediate stop and daemon-to-single-crawl handoff are covered.
  The handoff waits for daemon cleanup without a timeout, including when a stop
  is requested before the new task starts.
- No migration conflict or additional Alembic head was found.

## New tests and verification

- `backend/tests/test_knowledge_consolidation.py`: source deactivation with
  SQLite foreign keys enabled and preservation of two owners' candidate and
  reviewed facts, review data, entity provenance and relations; inactive-source
  crawl rejection and reactivation; running-crawler guard; upsert metadata;
  technical retrieval and tentative join context; graph edge details; crawler
  handoff and immediate-stop race; GitHub default/slash-branch resolution; and
  partial-crawl and truncated-tree failure reporting. Delayed daemon cleanup
  and stopping during handoff have dedicated regression tests. The benchmark
  test also checks consolidated entity retrieval separately from the
  reconstructed baseline.
- Full backend suite: **39 passed**, including the PostgreSQL/pgvector test.
  Root release-version suite: **7 passed**. Tests used a disposable PostgreSQL
  database and a disposable backend image with PowerShell; no production data.
- Frontend `npm run build` and `npm run lint`: passed. Vite reported the
  existing large-bundle and stale Browserslist-data warnings.
- Backend Ruff on changed Python files and mypy on the five consolidated
  knowledge modules: passed. Pytest reported dependency deprecation warnings.
- Alembic upgraded a fresh disposable PostgreSQL database through the sole
  head `c57e94680fa1`. No existing database was migrated.
- Browser verification used synthetic local API responses to exercise graph
  layout, node selection, relationship details and entity-detail navigation.
  It did not validate live GitHub fetching or a real user's database.
- Offline benchmark: reconstructed baseline detected **0/3** labelled errors;
  the consolidated validator detected **3/3**, with **0/2** false positives
  and one unknown case. With embeddings disabled, the reconstructed lexical
  baseline missed the technical identifier while the consolidated entity and
  reviewed-fact paths found it. These small reconstructed fixtures are regression
  checks, not representative production-quality estimates.

## Release and remaining limits

- Stable [v2026.11.1](https://github.com/Eidolf/ER-PSScripter/releases/tag/v2026.11.1)
  was published from the consolidated code. The release workflow successfully
  pushed backend and frontend images; deployment to a running instance was not
  verified. The subsequent crawler handoff fix is newer than this stable tag.
- The private knowledge-base project profile and affected views are maintained
  separately, with the owner's explicit approval.
- Retain complete database backups before any deployment or migration. The
  application backup does not include all knowledge and snippet-version data.
