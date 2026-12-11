# Providers

Domain: LLM provider selection and parity. Audience: integrators choosing a provider and setting models.

## Select a provider

```python
from prettyplay.config import PrettyConfig
from prettyplay.llm import create_provider

config = PrettyConfig(provider="anthropic", model="claude-sonnet-4-5")
provider = create_provider(config)
```

The provider is a project setting: openai or anthropic; env override PRETTYPLAY_PROVIDER. Credentials come only from environment variables: OPENAI_API_KEY for openai; ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN (the Bearer credential) for anthropic — the API key wins when both are set, exactly one credential reaches the SDK client, and both missing raises LLMUnavailableError on the first request.

## Models

| Setting | Purpose | Fallback |
|---|---|---|
| model | the default model for all four operations | — |
| generation_model | code generation only | model |
| classification_model | failure classification, group diagnosis and the compliance gate | model |

The instruction compliance gate runs on the effective classification model (classification_model
or model). Set classification_model to a different model when the verdict should come from
a model other than the one that wrote the candidate; the defaults can select the same model.

base_url overrides the provider endpoint when set.

## Parity

Both providers expose the same four operations — generate_step_code, classify_step_failure, classify_group_failure and check_instruction_compliance — with identical inputs, identical output shapes and the identical failure taxonomy: a provider transport failure resends the identical request inside one logical attempt (bounded transport retries) and raises LLMUnavailableError only on exhaustion, a permanent rejection or an over-cap Retry-After; cached step code never depends on the provider. One logical attempt per engine attempt; attempt budgets belong to the calling engine and are never consumed by transport retries.

The classification operation is named `classify_step_failure` — the former `classify_failure`, a nominal rename.

User instructions parity: each operation carries its own instructions — generation requests render the generation_prompt setting, classification requests render the classification_prompt setting — as a verbatim USER INSTRUCTIONS block with identical placement semantics in both providers. A parity requirement, not a capability difference.

Scenario-context parity: the previous steps of a generation request arrive as typed records — each carrying the raw sentence, prepared instruction and permanent group membership — and render their instruction fields as the PREVIOUS STEPS block with the group entries marked; the group prompt of the current step renders as the GROUP PROMPT block before PREVIOUS STEPS. A parity requirement, not a capability difference.

Step-type parity: every generation request and every compliance verdict request renders the STEP TYPE line — action or assertion — immediately before the STEP line, identically in both providers. A parity requirement, not a capability difference.

Attempt-history parity: a generation request may carry the attempt history of the step — attempt_history, a list of complete multi-line records composed by the calling engine (the attempt outcome, the URL before -> after line, the complete candidate code, the complete error; the original cached code anchors the list as record 0 when it exists). Non-empty — rendered as the HISTORY block after the USER INSTRUCTIONS block, every record verbatim, never collapsed, never size-limited; the block replaces the former CODE/ERROR request pair and the former steering-only history. The request tail order is fixed: HISTORY, RECOMMENDATION (the classification diagnosis), USER GUIDANCE (the engineer message of the interactive steering). Both providers render every non-empty block identically at the same position. A parity requirement, not a capability difference.

Structure parity: a generation request with a non-empty structural element registry — structure, the rendered records of the runtime collector — renders it as its own PAGE STRUCTURE block immediately after the PAGE SNAPSHOT block, and a compliance verdict request renders the carried registry immediately before the CODE section — identically in both providers. The registry reaches every generation and regeneration request of the engine and the guided requests of the steering whenever the send_structure setting captures it. A parity requirement, not a capability difference.

Page-URL parity: a generation request with a non-empty page URL renders it as its own PAGE URL line immediately after the PAGE STRUCTURE block — after the PAGE SNAPSHOT block when no registry was captured — identically in both providers. The URL reaches every generation and regeneration request of the engine and the guided requests of the steering. A parity requirement, not a capability difference.

Skill parity: every generation request renders the PLAYWRIGHT SKILL block after the scenario inputs and
immediately before the USER INSTRUCTIONS block — the packaged Playwright skill supplied by the
calling engine; guidance, not an allowlist. Both providers render it identically at the same position.

Prepared-instruction parity: every generation request renders the prepared instruction — the plain-text sentence with actual values produced by rendering — as the STEP block; the raw template sentence never appears. Scenario records render their instruction field; the model never sees raw Jinja. A parity requirement, not a capability difference.

Input-bindings and result-declarations parity: a non-empty inputs mapping renders as the INPUTS block immediately after the STEP line (one name = value line per binding); a non-empty declarations list renders as the RESULTS block immediately after INPUTS stating the result contract — the code returns a dictionary of exactly the declared names to non-blank observed page strings; empty inputs — no INPUTS block, empty declarations — no RESULTS block and the success-without-result form. Both providers render the blocks identically at the same positions. A parity requirement, not a capability difference.

Dynamics parity: a generation or compliance request with a non-empty dynamics list renders it as
its own DYNAMICS block immediately after the RESULTS block (after the INPUTS block when no
results are declared) — one line per binding: the key (vars. plus the input name for a call input,
the capture name for a memory reference), the source (a call input resolved fresh at every execution,
or a memory capture), the shape of the value in parentheses and the code-access form DYNAMICS["key"].
The INPUTS
block renders the static bindings only — every dynamic call input is excluded from it and lives in the
DYNAMICS block alone (a memory-source binding excludes nothing: a same-named static input keeps its
line); the stringified value form of a static binding stays as it was. The builders never render a
resolved dynamic value. A parity requirement, not a capability difference.

Compliance parity: the gate request uses the same prepared instruction, INPUTS and RESULTS representation in both providers. The reviewer sees the exact result contract next to the STEP line before ATTEMPT HISTORY, the optional PAGE STRUCTURE block of the registry the generation request carried and CODE; it never sees the raw template sentence.

Classification parity: ordinary classification renders its `step_text` input as the prepared instruction in the STEP block, identically in both providers. Group diagnosis renders prior scenario and group trace instruction fields, plus the prepared failed STEP. Raw template sentences stay local to cache addressing and re-rendering.

The one transport-level asymmetry: the anthropic Messages API requires `max_tokens` on every request, so every anthropic request carries a completion cap — the `request_max_tokens` setting (default 16384, sized so a reasoning model never truncates: thinking blocks spend the same budget before the text block, and a cap-truncated response carries no text block at all — an empty completion); the openai side sends no cap and the model maximum applies. A transport requirement of the SDK, not a capability difference of the port.

## Transport retries

Transient provider outages no longer kill a logical attempt: every SDK call of all four
operations passes through the shared bounded retry mechanism inside the port.

- Retryable: connection failures, timeouts, HTTP 408/429 and any 5xx — the identical request is
  resent after a computed pause (base 1, 2, 4, 8, 10, 10… s + 0–25% jitter, cap 10 s — the fixed
  sequence alone sizes the pause, a wait hint never extends it)
- Permanent — authentication, authorization, invalid request, an explicitly exhausted quota —
  fails immediately; an explicit permanent cause wins over a retryable status
- Retry-After above 10 s terminates with an actionable LLMUnavailableError — never an early
  resend, never a cap-breaking wait
- The send budget per logical attempt: llm_request_attempts (default 3, initial send included,
  1 disables retries); SDK built-in retries are off (max_retries=0) — the budget is also the
  maximum number of physical sends
- Each retry logs one WARNING (provider, operation, attempt, category, delay) to the logger
  prettyplay — no secrets, no payloads; KeyboardInterrupt during a wait stops the retrying
- Generation, healing and group budgets are untouched: one logical LLM attempt per budget
  attempt, with or without transport retries

## The compliance operation

check_instruction_compliance is the verdict request of the two-dimension gate — instruction
compliance and step adequacy judged in one request: the engine calls it once per successfully
executed candidate before caching — never for replayed cached code, never when generation_approve
is off or generation_prompt is empty (zero calls).

The request carries the gate system prompt and INSTRUCTIONS, STEP (with its STEP TYPE line),
optional INPUTS (static bindings only) and RESULTS, the optional DYNAMICS block, ATTEMPT HISTORY
and CODE blocks; the answer is a JSON list of findings:

[{"instruction": "...", "priority": "high", "explanation": "...", "dimension": "instruction"}]

- the dimension is instruction or adequacy: instruction findings quote the violated project
  instruction; adequacy findings quote the fragment of the step sentence the code fails to
  accomplish, or — for behavior exceeding the step — the code line performing it — judged
  from the step type and the attempt history
- the priority is high, medium or low; only high blocks the candidate, in either dimension —
  the calling engine owns that decision
- the model behind the call is the effective classification model (classification_model or model)
- a JSON syntax glitch of the answer is salvaged once (the json-repair library) before the
  strict validation — a model dropping a quote, a comma or a bracket does not fail the run; an
  answer that still is not the required shape — including an old-shaped finding without a
  dimension, or an emptiness reached only through the salvage — raises
  ComplianceVerdictError; a provider failure raises LLMUnavailableError. The port never
  accepts a malformed verdict. The built-in engine catches ComplianceVerdictError, re-asks
  once and permits an unchecked pass with a WARNING after a second malformed answer;
  LLMUnavailableError remains a hard failure with no candidate acceptance

## The group diagnosis operation

The fourth port operation `classify_group_failure` — one logical request per diagnosis, with
bounded resends of the identical SDK request inside it, through the
effective classification model, both providers in full parity:

- inputs: the group prompt (verbatim), prior scenario instructions with group membership, the
  group step traces (prepared instruction, outcome, URL transition — one per step), the failed
  step's prepared instruction, its rendered attempt history, the page snapshot and
  the optional screenshot; the classification instructions of the project reach it exactly as a
  classification request
- the answer parses strictly through `parse_group_failure_classification`: JSON with the four
  fields, one json-repair salvage of a syntax glitch, the closed label set
  recoverable | product_defect | incurable
- a garbage or incomplete answer degrades conservatively to incurable with the raw answer logged —
  never a granted regeneration
- provider unavailability raises LLMUnavailableError; one logical request per diagnosis, with
  bounded resends of the identical SDK request inside it, budgets belong to
  the calling engine

## Answer shape

generate_step_code returns step code of the fixed form. Models often answer with a fenced python block (```python … ```); the provider unwraps the first fenced block before returning, so the engine receives clean code either way — an answer with no closed fence is returned verbatim and, if unparsable, keeps failing downstream in execution.
