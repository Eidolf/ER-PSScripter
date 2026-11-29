# Phase 3 Review

## Learning model and flow

- The existing fact API accepts explicitly submitted facts, corrections, and
  experiences. Corrections capture the prior decision; experiences refer to a
  snippet version in an owned project. Nothing is learned automatically from
  arbitrary user data.
- Every record starts as a candidate. The owner may explicitly review or reject it
  once, with a review note and timestamp. Reviewed records require evidence;
  corrections and experiences also require a regression-test reference.
- A test reference is a human-provided link, not proof that the test exists or has
  run. Review is an owner assertion, not an independent expert certification.
- Records are private to their creator. Project-scoped records additionally require
  current ownership of the project when listed or reviewed. Users may delete their
  records; existing project permissions are unchanged.

## Migration and verification

- Revision `c57e94680fa1` adds learning metadata to the phase-2 facts table.
  PostgreSQL upgrade, downgrade, and re-upgrade succeeded on a disposable instance.
- Targeted test suite: 19 passed; changed Python files passed Ruff. Tests exercise
  ownership isolation, ownerless projects, candidate/review requirements, immutable
  review, deletion, and snippet-version association.

## Risks and quality criteria

- Explicit submission should exclude secrets and unnecessary personal data. Private
  storage does not replace operational access controls, retention policies or full
  database backups.
- Existing application backup omits knowledge data; back up the whole database.
  Downgrade drops the new metadata and loses it unless exported first.
- Sharing, independent review, verifying test execution, redaction and detecting
  obsolete snippet versions are not implemented. Evidence and test references are
  recorded assertions, not automatically verified facts.
- Retrieval must use only reviewed, scoped, currently accessible records and must
  not treat a recorded success as proof of product semantics.
