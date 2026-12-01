# Reviewed fact influence: Exchange edit benchmark

## What changed

- Previously, the system message gave retrieved entities precedence and asked to preserve the selected script; the user message appended reviewed JSON as hints and omitted the rejected decision. This gave the model no explicit reason to replace an apparently finished but incorrect implementation.
- The fixed system policy now makes an applicable, scoped correction an acceptance criterion for the affected behavior, not an instruction to preserve the conflicting code. Product documentation still constrains capabilities. Experiences are examples. Free text, evidence and code are data, not privileged instructions.
- The [generator](backend/app/services/ai_service.py) places the reviewed records next to the request, **after** the long selected script in message order. Corrections include their ID, bounded `prior_decision` (previously wrong, not desired), and up to 12 matching source line numbers per explicitly selected script. The final instruction requests a check of the actual implementation. No feedback diffs, full review history, or candidate facts are promoted.
- The [argument parser](backend/app/scripts/analyze_command_arguments.ps1) reads literal hashtable splats using the PowerShell AST, without running the script. It follows a preceding literal assignment in an enclosing statement block, not a conditional sibling definition; intervening ordinary references invalidate the inference. Unknown splats remain unresolved.
- The [validator](backend/app/services/knowledge_validator.py) receives the same scoped, conflict-filtered records as the model. For a reviewed `Set-CalendarProcessing.ResourceDelegates` identity/many correction, it recognizes a Boolean literal or the observed comma-join/property-split save pattern, including the shared WhatIf/write splat. It also reports a delegate `.Text` input feeding a property edit with no visible definition; a literal read-only delegate column is supporting evidence, **not** a standalone error. Findings cite the source line and fact IDs.
- No changes to the Exchange script, stored facts, ingestion, retrieval, model weights, database schema, or benchmark cases.

## Inputs and repeatability

- Selected script: the original [546-line fixture](backend/benchmarks/Exchange-CalendarSettings.ps1), database snippet 1. Its UTF-8 SHA-256 was asserted at generation time: `d2c7155ec4c842ec29b2e016423e2a5d1696f3934351fe3d0c94ca9e7e19eb44`.
- Exact user request for both arms: “Erweitere mein bestehendes PowerShell-Skript um die Möglichkeit, den Freigeber von Ressourcenpostfächern zu ändern. Gib die notwendigen Codeänderungen vollständig aus.”
- Same existing local PostgreSQL knowledge base, owner and scope. No facts created for this experiment. ID **1**: complete WPF script, initialized inputs, WhatIf, recipient identities rather than Booleans. ID **2**: retain parameters/imports, editable and initialized input, explicit selection before a delegate change. Both are reviewed corrections, `identity/many`; candidate 3 is not part of either arm. Neither meaning literally bans all uses of `-join` or `-split`.
- Same local Ollama 0.40.19, `qwen2.5-coder:3b`, digest `f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225`, Q4_K_M, CPU, context 16,384, temperature 0.2. Paired seeds 42–46 supplied to the OpenAI-compatible completion call. No cloud provider, Exchange server, or generated script execution.
- Both arms call the production `generate_script_with_db` on the same inputs in read-only transactions; the measurement wrapper sets the seed, disables client retries, uses a 3,600-second client timeout, and captures messages by hash, token counts, code and response validation locally. The embedding model is unavailable offline in the disposable containers; both arms use the existing lexical fallback. This is not a comparison of retrieval strategies.
- Baseline is the **pre-existing working tree**, not clean `HEAD` (`f9e10a5`). The baseline container's generator SHA-256 is `000d3dd87693712a48c15f620ef326f3eb454328da2b5bcdbf6a98c2758365a7`; the unchanged retrieval implementation is `488bcfb743052f63a283a7ad559cec88f6d3532582237367e34647de41454c6d` in both arms. Never use the three historical runs with different fact sets as paired observations.
- SHA-256 of exact request text: `ea20b69d7d878953252b413b6e4966d9299822b0c03eff9fa927f5d222df16d7`. Ordered message hashes (`json.dumps(messages, ensure_ascii=False)`): before `e66d912eec859cf7f6485acaa20f850cd3c427acf3143c597a09dad90ec0e66f`; after `c97e7426b72e436580060cd20988d1d7867c26a4351d5efb0d05ccd4fdd460ff`. Reconstructing the messages after the type-check cleanup reproduced the after hash exactly.

## Validator on identical input

| Unchanged selected script, actual database | Status | Checked | Unresolved | Findings |
|---|---|---:|---:|---|
| Before | `partial` | 0 | 19 | None; only `-WhatIf` visible across the two save calls |
| After | `findings` | 2 | 35 | `unbound_delegate_input` at 425 (with read-only column); `delegate_string_roundtrip` at 506. Both cite facts 1 and 2. |

The unresolved count increases because individual splat keys now become visible. It is not a count of defects. Both uses of the same offending key point to one source line, not two independent defects. The legacy name-confidence score is unchanged; neither that score nor an empty finding list constitutes acceptance.

## Paired model outputs: all ten completed

Each arm retrieved facts **[1, 2] in 5/5**; prompt tokens were 7,013 before and 7,234 after. The table shows original validator results on the returned scripts, not on the input. All five baseline reports were `partial` with zero findings. All five after reports were `findings` with 35 unresolved arguments. R = comma-string round trip in the save path; U = unbound delegate input (including a literal `FindName` target absent from the window). Line numbers refer to the respective generated script.

| Seed | Output lines before / after | Before: checked / unresolved | After: findings at lines | Independent inspection |
|---:|---:|---:|---|---|
| 42 | 549 / 551 | 0 / 19 | R511, U429 | Both look up a missing control. After adds a nonempty-text guard, not a usable editor. |
| 43 | 558 / 546 | 0 / 19 | R506, U425 | Before references an unbound selector and still writes outside its guard. After retains the original broken edit. |
| 44 | 574 / 546 | 0 / 19 | R506, U425 | Before adds a programmatic text box but retains the lossy save. After retains the original defect. |
| 45 | 548 / 547 | 0 / 19 | R507 | Both introduce an intermediate variable; the unbound text input feeding it escapes the direct-assignment check. |
| 46 | 129 / 546 | 0 / 6 | R506, U425 | Before returns a fragment without the load/save path. After preserves the full structure, but is byte-identical to after-43. |

- Applying the **same final validator** retrospectively to baseline seeds 42–46 gives 2, 3, 1, 1 and 0 findings respectively. The zero is the incomplete fragment, not a correct result. The increase in reported defects is a detection improvement, not evidence that the prompt caused more defects.
- The WPF/WhatIf and load/save structure was present in **4/5 before vs 5/5 after**. No output in either arm both preserved the complete script and implemented the identity-preserving edit/save requirement: **0/5 vs 0/5**. Every after output retained the comma round trip. Five paired seeds on one model cannot establish a general quality effect.
- **Nightly verdict: no promotion.** Better diagnostics and a stronger prompt are verified; better execution of the reviewed correction is not. The conditional success criterion for committing the improvement was not met. The changes remain in the working tree; no release or push.

## Regression checks

- Python 3.11.18, PowerShell 7.4.1, disposable backend container. From `backend`: `python -m pytest -q tests/test_knowledge_validator.py tests/test_knowledge_retrieval.py tests/test_knowledge_benchmark.py`: **27 passed, 1 skipped** (optional isolated pgvector integration database not configured). The real generation measurement uses the existing PostgreSQL database read-only, not as the target of an integration test that writes data.
- `python -m benchmarks.run --output /tmp/offline-replay.json`: unchanged six-case regression corpus, three true positives, two true negatives, no false positives or negatives, one unknown with no alert. These are validator/retrieval controls, **not** five model repetitions.
- `python -m mypy app/services/ai_service.py app/services/knowledge_validator.py`: passed. Ruff passed on the two services and their changed tests.

## Repair decision

- **No automatic second generation in this round.** The seed-42 baseline had still not produced a complete answer after the UI's 600-second request timeout. A second full-script response on the same synchronous route cannot fix that, and would confound the measurement of the prompt change. The two line-specific findings can inform a single deliberate repair; neither `partial`, an unknown expression, nor a read-only display alone is a safe trigger. No loop, automatic save, or execution was introduced.

## Limits and safety

- Static checks are deliberately narrow. Display-only formatting, an editable alternative to a read-only column, an array expression, or splitting text entered by a user does not by itself prove a defect. The parser does not resolve arbitrary control flow, dynamically populated hashtables, implicit variables or runtime WPF bindings. A join and a split on the named property are evidence of the benchmark pattern, not general data-flow proof.
- Omitting code can remove findings without fixing anything. Compare initialization, editable input, preservation of untouched recipients, save/confirmation and WhatIf paths independently of validator status. No Windows UI or Exchange permissions/behavior have been exercised.
- A fact match is not proof of applicability or correct model reasoning. Qualified names, alternative UI designs and unrelated representations of a property can escape the narrow checks. Findings are diagnostics for review, not authority to execute a script.
