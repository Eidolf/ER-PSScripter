# Nightly Release Candidate Review

## Candidate

- Release commit: `cf4f97e7378b0ab2f67e854fa15316ce92c3f831`
- Version: `2026.11.1-nightly.20261129.2342.46324733146`
- Tag: `v2026.11.1-nightly.20261129.2342.46324733146`
- Release workflow: [run 46324733146](https://github.com/Eidolf/ER-PSScripter/actions/runs/46324733146)
- CI: [run 46323974883](https://github.com/Eidolf/ER-PSScripter/actions/runs/46323974883)

This review is recorded after publication and is not included in the release tag.

## Included functionality

- Limited PowerShell semantic validation and generator/editor notices.
- Private typed facts, correction and experience candidates, owner review,
  scope-aware retrieval and conflict reporting.
- Regression tests and an offline knowledge benchmark.

## Verification

- Local backend suite: 30 passed, one PostgreSQL-dependent test skipped.
  The skipped pgvector project-scope test subsequently passed separately
  against disposable PostgreSQL 15.
- Backend Ruff, frontend build and frontend lint passed.
- CI passed backend tests and lint, frontend lint and both container builds.
- On disposable PostgreSQL 15/pgvector, upgrade to head, downgrade to
  `7c89a01e23f4` and re-upgrade succeeded.
- Locally built backend and frontend images started with a disposable database.
  Backend health, migration head, frontend, API proxy, generator and knowledge
  OpenAPI paths were verified. No production data was used.
- The published tag resolves to the candidate commit. The nightly backend and
  frontend registry manifests are available.

## Migrations and limitations

- `b12a507c91de` adds private knowledge facts; `c57e94680fa1` adds learning
  metadata. Backend startup applies migrations.
- Take and verify a full PostgreSQL backup before upgrading. The application
  backup omits knowledge and snippet versions; downgrade discards new facts
  or learning metadata.
- Semantic checks are partial, do not consume reviewed facts, and cannot prove
  generated code or UI mappings correct. Evidence and test references are user
  assertions, not automatically verified.
- The historical gold corpus and live GPT-4o mini quality and token comparisons
  are unavailable. The benchmark includes reconstructions, not recorded failures.
- Local `npm ci` reported 16 high-severity dependency advisories; applicability
  to the runtime was not assessed.
