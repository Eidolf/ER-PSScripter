# Nightly Release Completed

- Published version: `2026.11.1-nightly.20261129.2342.46324733146`
- Release: [nightly prerelease](https://github.com/Eidolf/ER-PSScripter/releases/tag/v2026.11.1-nightly.20261129.2342.46324733146)
- Release commit: `cf4f97e7378b0ab2f67e854fa15316ce92c3f831`
- Backend image: `ghcr.io/eidolf/er-psscripter/backend:2026.11.1-nightly.20261129.2342.46324733146`
- Frontend image: `ghcr.io/eidolf/er-psscripter/frontend:2026.11.1-nightly.20261129.2342.46324733146`

The prerelease includes semantic validation notices, private typed knowledge
facts and review, scoped retrieval, regression tests and an offline benchmark.
See [the candidate review](RELEASE_CANDIDATE_REVIEW.md) and release notes for
verification details and migration precautions. This document was added after
the release tag and is not contained in the tagged image.

## Known limitations

- Generated scripts and mappings require independent review; validation is partial.
- Review and test references are not independently verified.
- Full PostgreSQL backup is required: the application backup omits knowledge
  and snippet versions, and the new migrations have destructive downgrades.
- No historical gold corpus or live GPT-4o mini quality or cost comparison exists.
- Local dependency installation reported high-severity advisories whose runtime
  applicability was not assessed.

## Next cycle

- Collect sanitized real-world feedback and regression cases from nightly use.
- Verify restore procedures and evaluate the reported dependency advisories.
- Measure model quality and token usage before making stable-release claims.
