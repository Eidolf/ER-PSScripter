# Offline knowledge benchmark

`Exchange-CalendarSettings.ps1` is the user's unchanged 546-line baseline.
It contains incomplete delegate-related changes and must not be used in
production as-is. The exact German request and this fixture exercise context-based
retrieval in `tests/test_knowledge_retrieval.py`; that mocked test does not
measure the quality of a real model's generated script. For measurements using
the actual selected script and reviewed corrections, see the
[fact influence comparison](../../FACT_INFLUENCE_IMPROVEMENT.md).

This benchmark compares the pre-evolution cmdlet-name verdict with the current
semantic validator and exercises the real fact creation, review and retrieval
paths. It can also score paired, separately captured generator responses. It
never calls an LLM or sends data over the network.

## Evidence and scope

- At the time this dataset was created, the exchange incident's original prompt,
  generated code, affected parameter names and correction were not supplied.
  The original baseline and a later request are now available separately, but
  the Exchange dataset examples remain **reconstructions**, not recorded failures.
  They use types and concepts from the pinned Microsoft Learn source in
  `cases.json`; positive and unknown controls are constructed examples.
- A second retrieval scenario is grounded in historical commit
  `403de0f547412a5a1b8a98ac29edbd81221828d7`, which discusses technical-term
  matching and mentions `DeviceTvmSoftwareVulnerabilities`. That commit belongs
  to another branch, not the current baseline. The particular prompt and data
  are reconstructed. With embeddings deliberately disabled, the replay
  reconstructs the pre-consolidation lexical path and compares it with the
  consolidated entity and reviewed-fact retrieval paths. These return different
  object types and the fixture does not establish general recall. The baseline
  is an in-harness reconstruction, not a historical application checkout.
- The replay has six cases: two reconstructed type errors, one reconstructed
  mapping error, two clean controls and one unresolved dynamic expression.
  They are narrow and not representative of a production workload. The mapping
  case tests explicit legacy mapping metadata, not an actual generated UI.
- Both validation arms see the same script and legacy metadata. The baseline uses
  the still-unchanged `is_valid` name-only result as a reconstruction of the
  previous validator; it does not run a historical application checkout. The
  current arm measures reported `type_mismatch` and `mapping_mismatch` findings.
  No-alert is an outcome, not proof of semantic correctness.
- Each replay case creates a private correction candidate using the actual
  endpoint functions, checks retrieval before and after explicit owner review,
  and probes a different owner and version. It also checks the fact's formatted
  model-context fields. This measures the learning workflow and fact fields,
  **not** whether a model uses the fact correctly. Both replay arms deliberately
  validate against legacy `structured_details` before fact creation. The generator
  additionally supplies its scoped reviewed corrections to the semantic validator.
- Labels, documentation and corrected facts share a source and should not be
  considered independent expert adjudication. This small corpus is useful for
  regression detection, not a statistically meaningful quality estimate.

## Run the replay

Use the backend dependencies and PowerShell (`pwsh`) on PATH. No database server,
credentials or model are needed; a new in-memory SQLite database is used for
each case. The parser reads but never executes the sample scripts.

```bash
cd backend
python -m benchmarks.run --output /tmp/er-knowledge-benchmark.json
python -m pytest tests/test_knowledge_benchmark.py -q
```

The report includes the dataset SHA-256, parser/Python/dependency versions,
relevant source hashes, case-level labels, findings, counts and review/retrieval
results. It omits elapsed time so identical environments and code produce
identical reports. Missing PowerShell or parser failure stops the run instead of
counting an unavailable check as success. Compare `recall` and
`false_positive_rate` with their numerators and denominators; the unknown case
is excluded, and unresolved labelled cases are reported separately. An incorrect
error class counts as a missed expected error. The baseline's non-alerts are not
validated correct results.

## Paired generator outputs

The optional capture mode can measure actual outputs obtained separately from a
baseline and the current application. It does **not** generate, capture or
authenticate those outputs; the operator is responsible for preserving them and
their provenance. Do not copy credentials, customer prompts or private code into
benchmark captures or send them to an external provider.

1. Make a template; it contains the exact user prompts and hashes:

   ```bash
   python -m benchmarks.run --template /tmp/er-pairs.json --repetitions 3
   ```

2. Run the pre-evolution application (baseline commit
   `cabf4a9b37c7ccba9365040ba15a502702afe353`, or an equivalent identified build) and the
   current application against **separate disposable databases**. Use identical
   synthetic legacy entities: a `cmdlet` named `Set-CalendarProcessing` with
   `structured_details.parameters` containing `BookInPolicy` and
   `ResourceDelegates` as `RecipientIdParameter[]`, and `AllBookInPolicy` as
   `Boolean`. Set the same source, description, trust, embeddings, snippets and
   provider configuration on both sides; do not use production knowledge or
   snippets. Disable unrelated ingestion and use the same user and project
   conditions. Exact setup and any unavailable embedding path must be recorded
   separately; the harness cannot prove environment parity.
3. Only in the current database, create and review one fact for each of the
   three parameters using the meaning, type, cardinality and pinned evidence in
   `cases.json`. Use `product=Exchange` and `product_version=benchmark` (a
   synthetic scope, not an Exchange release). For corrections, supply the
   prior decision and a regression-test reference. Generate with the same scope;
   the legacy request has no corresponding scope fields. The user must verify
   that the intended reviewed facts actually appear in the current `rag_info`.
4. Submit every template prompt once per arm and repetition, with the same
   provider, exact model, temperature and seed for each pair. The provider may
   still be nondeterministic. Capture the generated PowerShell **without Markdown
   fences** in `script` and the response's token counts when present. Record the
   build/commit plus dirty-tree identifier in `architecture_revision`; record a
   SHA-256 of the actual effective model messages in `context_sha256`. This
   requires instrumenting the provider adapter or a trusted local proxy: the
   generator API does not expose complete effective messages. Hash before
   discarding them; keep sensitive material out of captures.
5. Fill both arms of every pair. Leave unknown token counts as `null`, never zero
   by assumption. Keep the template's exact `user_prompt` and its SHA-256. The
   scorer rejects missing/duplicate cases, mismatched dataset or prompt hashes,
   unpaired provider/model/temperature/seed, and unequal repetition sets.

   ```bash
   python -m benchmarks.run --captures /tmp/er-pairs.json --output /tmp/er-paired-report.json
   ```

For each pair the report contains script hashes, recorded configuration, token
counts, and the transition between `kind_match`, `kind_mismatch`, `unknown` and
`invalid_syntax`. The independent label checks only the parsed outer literal
kind for the expected parameter. A `kind_match` does **not** establish correct
identity elements, booking policy, UI mapping, execution, or overall correctness.
Dynamic values, scalar identities and alternative implementations are `unknown`,
not correct or incorrect. Tokens are summed only over pairs with complete counts;
there is no assumed pricing or cost claim. The result is a capture comparison,
not proof that the claimed applications produced the submitted scripts.

## Extend the corpus

Add reviewed, sanitized historical artifacts only with permission: record their
origin, original prompt/output or a clear reconstruction label, expected behavior,
scope and independently verifiable evidence. Add clean and unknown controls,
hold out cases not used to author facts, and re-run with multiple paired samples.
Version the dataset and preserve the original capture/report hashes. Obtain
independent domain review before drawing a product-level quality conclusion.
