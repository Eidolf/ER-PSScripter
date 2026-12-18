# Minimal feedback learning review

## Existing state

- The Generator calls `/api/v1/generator/generate` and can pass its result to the Editor. AI Edit calls the same endpoint directly from the Editor. Previously neither flow retained a generation reference for feedback.
- `KnowledgeFact` already represents private learning candidates with `review_status=candidate`. Facts require an existing `KnowledgeEntity`; review requires evidence, and corrections and experiences additionally require a test reference. There is no fact-review UI in the existing Knowledge Explorer.
- Retrieval selects only reviewed, visible, appropriately scoped facts. Semantic validation and benchmarking operate separately; user edits were not evidence for either.
- Snippet versions and the existing Monaco comparison show saved versions, but they do not reliably identify the generated output or capture unsaved user corrections.

## Implemented flow

1. A generation response includes a random generation ID and a server-signed proof binding that ID, the authenticated user, the requested project scope and a hash of the generated output. No generation history is stored merely by generating.
2. The Generator passes the generation context to the Editor; AI Edit also sets it. Only the latest result is available for feedback. Clearing the editor or loading another version discards that context. Feedback context is transient and may be lost on navigation or reload.
3. The user marks the result usable or corrected. Corrected feedback optionally includes a category and short reason. On explicit opt-in, the user pastes the complete corrected code into a separate feedback field without changing the main editor. The browser sends the generated output and that correction; the server verifies the generated snapshot and stores a unified diff, not the two snapshots. This compares the generated result with the supplied correction, not the pre-generation input with the output.
4. The authenticated endpoint stores a private `GenerationFeedback` record. A correction atomically creates an unlinked, private `KnowledgeFact` candidate with a reference to that record. Usable feedback creates no candidate. One submission is allowed per generation.
5. Feedback is an unverified observation, not a fact. An unlinked candidate can be rejected but cannot be approved. A reviewer must inspect the feedback, identify an existing entity and create a separate typed fact with appropriate evidence and, for corrections, a regression-test reference, then explicitly review it through the existing knowledge API. The candidate can then be rejected or removed. Retrieval never uses the unlinked candidate.

## Changes and reuse

- The existing generator, Editor, authenticated user, project ownership checks, `KnowledgeFact`, fact listing/review/deletion and reviewed-only retrieval are reused. The small feedback table records both positive and negative outcomes, their generation ID and optional diff; it is not a new knowledge platform.
- Migration `d402f6a1e72b` makes `knowledgefact.entity_id` nullable for unlinked candidates and adds `generationfeedback`. Apply the normal Alembic upgrade before deploying the code. Downgrade refuses to proceed while unlinked candidates exist; dropping the feedback table also removes remaining feedback records.
- `GET /api/v1/generator/feedback` lists visible records, `GET /api/v1/generator/feedback/{id}` retrieves one, and `DELETE /api/v1/generator/feedback/{id}` removes it and its linked candidate. The existing `/api/v1/knowledge/facts` lists the candidate and points to its feedback. These APIs require authentication; project-scoped reads also require current project ownership. Owners can delete their feedback after project ownership changes.
- The signed reference prevents submitting another user's generation, changing its project scope or substituting a different generated snapshot. It does not prove that the user's corrected code is correct. Signatures depend on the configured application secret; rotating it invalidates unsent feedback contexts.

## Risks and privacy

- Feedback is optional and user-supplied; a thumbs-up is not validation and a diff can reflect unrelated edits, incomplete corrections or malicious content. Reviewers must verify claims independently. Candidate creation does not update entities, validators, benchmarks or retrieval.
- The reason and diff can contain personal data, proprietary code or secrets. Diff submission is off by default and the UI warns users before sharing. A unified diff can include unchanged context lines; inspect it before using it as evidence. Prompts are not stored by this feature. Both code snapshots transit the backend when the diff is enabled; infrastructure or request logs must not capture request bodies.
- Feedback is owner-scoped and project-scoped where applicable. There is no automatic expiration or dedicated review/deletion UI; owners can inspect and delete via the authenticated API. Backups and operational logs need their own retention/access policy. Deleting a feedback record does not erase independently created facts or copies in backups.
- Code snapshots and the resulting diff are limited to 50,000 characters each. The correction field preserves oversized input and prevents diff submission until it is shortened; feedback can still be submitted without the diff. There is no automatic redaction. Avoid entering sensitive content in the reason.
- Only the latest generation is tracked in the current editor session. A new AI Edit replaces its previous context; opening a different script or version resets it. AI Edit currently has no project scope even when editing a saved snippet. These limitations avoid guessing provenance.
- At the time of the original review, the profile and affected Knowledge-Platform views were not updated because private project profile access required explicit approval.
