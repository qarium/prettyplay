# Architecture Plan — Dynamic Step Parameters: the `{% dynamic %}` tag

- **Topic:** `dynamic-vars`
- **Plan path:** `.goga/history/2026/dynamic-vars/arch.md`
- **Task file:** `.goga/history/2026/dynamic-vars/task.md`
- **Language:** python (per `.goga/config.yml`)
- **Base practice:** `conventions: .goga/usages/conventions.md` — mandatory in every CODEMANIFEST
- **Scope:** single task, no decomposition; **no new cells**; 6 modified CODEMANIFESTs, 8 modified cell usage files, 1 modified prompt practice, 3 modified docs pages

---

## Task Summary

A value the step code reads at **execution time** instead of the sentence carrying it at **render
time**: the `{% dynamic X %}` tag (`X` = `vars.name` — a call-local input, or a bare `name` — a
memory capture of this test), the render-time availability check, the value-independent
instruction placeholder, the verbatim tag in the addressing text (one cached step replays with
any value), the module-level `DYNAMICS` dict of generated code written by the executor before
every execution, any-typed `vars` on the facade/group surfaces, the request-level DYNAMICS block
(names, sources, access forms — never values), the pre-flight binding-economy rule, and the
lockstep prompt teaching.

## Approved Design Decisions

1. **Resolution lives in `run_step_code`.** Three keyword-only parameters (`dynamics`, `vars`,
   `memory`), all defaulting to `None` — without them the execution is byte-identical to today.
   Every execution path (first run, settle retry, cached replay, healing, steering) passes through
   `run_step_code`, so per-execution freshness and value hygiene hold by construction; `settle`
   re-invokes the run closure per repetition, so a retry resolves anew.
2. **Placeholder form:** the instruction carries `<dynamic:NAME>` at the tag position — delimited,
   value-independent, identical for every provider. The addressing text keeps the tag source
   verbatim (`{% dynamic NAME %}` / `{% dynamic vars.NAME %}`).
3. **INPUTS hygiene split:** the request INPUTS block renders **static bindings only** (dynamic
   names excluded — they live in the DYNAMICS block alone); the `inputs:` log line and the
   `step_inputs` event render a dynamic name as `name = <dynamic>` — name visible, value never.
4. **DYNAMICS block position:** immediately after the RESULTS block (after the INPUTS block when
   no declarations). One line per binding: name, source (a call input resolved fresh at every
   execution / a memory capture), access form `DYNAMICS["name"]`.
5. **Pre-flight is one-directional per the task:** defining `DYNAMICS` without reading it is a
   violation (dead weight); reading `DYNAMICS` without defining it is already caught by the
   existing name-resolution rule; a candidate that neither defines nor reads it is judged by the
   compliance gate on adequacy. The executor write is create-or-replace regardless.
6. **Availability check:** render-time, against the same snapshot as `{{ }}`; runs with the other
   authoring errors — before the cache lookup and the strict miss.
7. **Bindings order:** first-reach order; an inactive branch contributes no binding (symmetric to
   declarations).
8. **`vars` relaxation:** values of any type; the loud facade error remains only for a
   non-mapping `vars` (naming the parameter, the received value, the allowed form).
9. **Positive-only prompt rules** (owner decision, 2026-12-09): no clause names a forbidden
   alternative channel.

## Implementation Order

Leaves → root; each cell's contract depends only on already-finalized cells:

| # | Cell | Rationale |
|---|---|---|
| 1 | `prettyplay/engine/renderer` | Leaf of the change set: imports only `prettyplay/failures`; produces `DynamicBinding` and the render-product extension everything else consumes |
| 2 | `prettyplay/llm` | Depends on renderer (the single NEW import edge: `DynamicBinding`); its port signatures must be final before engine requests are contracted |
| 3 | `prettyplay/engine` | Depends on renderer + llm; owns `resolve_dynamics`, the DYNAMICS write, the pre-flight rule, the request building and the compliance gate inputs |
| 4 | `prettyplay/engine/groups` | Depends on engine + renderer (row re-render, trace typing) |
| 5 | `prettyplay/engine/steering` | Depends on engine + renderer + llm (direct `run_step_code` call, guided requests) |
| 6 | `prettyplay` (root) | Depends on all of the above; the facade surface and the executor threading |

---

## Artifacts

All six cells are **MODIFIED** (per the approved Artifact Resolution — no new cells). For each
CODEMANIFEST the delta below is exact: ADD = insert the block; REWRITE = replace the named block
with the given text (current state, not a changelog); EXTEND = append the given sentences to the
existing block. Footers (`Author`/`CreatedAt`/`Description`) of existing manifests stay as they
are except where a Description is explicitly rewritten.

### Cell 1: `prettyplay/engine/renderer` — CODEMANIFEST [MODIFIED]

#### Header

**Annotations (global) — REWRITE the `jinja` usage line to:**

```
Use `jinja` for the Jinja environment, the `{% var %}` capture extension, the `{% dynamic %}` reference extension, the namespaces, the missing-value policy, the addressing render.
```

**Annotations (global) — ADD after the "Substituted values are data, never templates…" paragraph:**

```
The tag machinery is one family: one extension set owns both tag kinds — the `{% var %}` capture declaration and the `{% dynamic %}` runtime reference. A dynamic reference is a read, never a capture: the value never enters either text of the render; availability is a render-time check naming the reference and its source; the instruction carries a delimited value-independent placeholder at the tag position while the addressing text keeps the tag source verbatim — the cache address never depends on the value.
Call inputs (`vars`) accept values of any type: static interpolation stringifies through Jinja as it always did; a dynamic reference hands the value to the execution-time channel as-is — an int stays an int, a callable is never invoked here. Memory captures remain strings.
```

#### Body

**ADD the new type (place before `PreparedStep`):**

```yaml
"DynamicBinding(name: str, source: str)":
  location: render.py
  annotations: |
    One dynamic reference reached during one render — the unit the render product carries,
    requests render and the execution-time resolution consumes.

    `name`: the referenced name — a call input name when `source` is vars, a memory capture
    name when `source` is memory.
    `source`: one of the closed set vars, memory — the namespace the name resolves against.

    Requirements:
    - pydantic v2, kw_only, empty defaults (see `conventions`)
    - Immutable data carrier: produced by `render_step` once per preparation
  properties:
    "name -> str": |
      The referenced name.
    "source -> str": |
      The namespace label: vars or memory.
```

**REWRITE the `PreparedStep` type:**

```yaml
"PreparedStep(instruction: str, addressing_text: str, inputs: dict[str, object], declarations: list[str], dynamics: list[DynamicBinding])":
  location: render.py
  annotations: |
    The render product of one step sentence — what the whole agent cycle works with after preparation.

    `instruction`: the prepared plain-text instruction — the rendered sentence with actual values embedded, capture tags stripped and dynamic references carried as delimited placeholders; what generation requests receive and failures carry.
    `addressing_text`: the addressing text — the same rendered sentence with actual values embedded, the reached capture tags and dynamic tag sources kept verbatim; what the caller builds the cache identity from.
    `inputs`: the call-local input bindings of this step (vars), values of any type as passed — a callable stays uninvoked here; empty when none — separate from memory, never establishing memory.
    `declarations`: the names of the capture tags reached during rendering, in execution order; empty — the step has no memory writes.
    `dynamics`: the dynamic references reached during rendering, in first-reach order; empty — the step has no runtime reads.

    Requirements:
    - pydantic v2, kw_only, empty defaults (see `conventions`)
    - Immutable data carrier: rendering produces it once per preparation
    - Both texts observe one snapshot and one set of branch decisions — they never disagree about a value or a branch
  properties:
    "instruction -> str": |
      The prepared plain-text instruction with actual values embedded, capture tags stripped,
      dynamic references as delimited placeholders.
    "addressing_text -> str": |
      The addressing text: the rendered sentence with actual values embedded and the reached
      capture tags and dynamic tag sources kept verbatim; the addressing artifact the caller
      derives the step identity from.
    "inputs -> dict[str, object]": |
      The call-local input bindings of this step, values of any type as passed; empty — none.
    "declarations -> list[str]": |
      The reached capture-tag names, in execution order; empty — no memory writes.
    "dynamics -> list[DynamicBinding]": |
      The reached dynamic references, in first-reach order; empty — no runtime reads.
    "has_declarations -> bool": |
      Whether the step declared any result captures.
```

**REWRITE the `render_step` type:**

```yaml
"render_step(text: str, step_type: str, memory: StepMemory, vars: dict[str, object] | None) -> prepared: PreparedStep":
  location: render.py
  annotations: |
    Render one step sentence from a snapshot of memory and call inputs into a `PreparedStep` — the render point of every step execution and every recovery re-invocation.

    `text`: the raw step sentence as written by the engineer — the template source, verbatim.
    `step_type`: action or assertion — an assertion with reached capture declarations is an authoring error.
    `memory`: the test memory — the render reads its snapshot; the step's own new captures stay invisible to its template.
    `vars`: the call-local inputs, values of any type; None — none. `vars` is a reserved namespace beside memory: neither overwrites the other.
    `prepared`: the render product — the instruction and the addressing text of one render.

    Algorithm:
    1. Take the snapshot: the `StepMemory` snapshot plus `vars` (None — empty); standard Jinja scope applies, ordinary set stays local to the template
    2. Compile through the Jinja environment of `jinja`: StrictUndefined, autoescape=False, the `{% var %}` and `{% dynamic %}` extensions of one family
    3. Render: a reached capture tag records its name and renders to empty text in the instruction while its tag source stays in the addressing text; a duplicate name within one render fails as an authoring error; the reserved name `vars` and non-Jinja-identifier capture names fail as authoring errors
    4. An unavailable name fails ordinary interpolation with the unavailable name in the message; author-written default and is defined keep standard behavior
    5. A reached `{% dynamic X %}` tag parses per the grammar of `jinja`: a single Jinja identifier, the `vars.` prefix selecting the inputs namespace; valid in both step kinds; a repeated reference to one name within one render is allowed — it is a read, not a slot
    6. Dynamic availability is a render-time check against the same snapshot: an absent `vars` entry or an unpublished memory capture raises the loud authoring error naming the reference and its source — before any page, cache or LLM involvement
    7. The dynamic value is never rendered: the instruction carries the delimited value-independent placeholder `<dynamic:NAME>` at the tag position; the addressing text keeps the tag source verbatim; the binding records name and source in first-reach order; an inactive branch contributes no binding
    8. Static interpolation stringifies any-typed values through Jinja as today; captures stay strings
    9. `step_type` assertion with non-empty declarations — the authoring error: capture declarations are invalid in expect; an inactive branch declares nothing; dynamic references stay valid in expect
    10. Build and return `PreparedStep` — instruction (the tag-stripped rendered text), addressing_text (the rendered sentence keeping the reached capture and dynamic tags verbatim), inputs (`vars`), declarations, dynamics — one render produces both texts per the addressing render of `jinja`

    Requirements:
    - All authoring errors raise the loud actionable `PrettyplayError` naming the problem and the offending name — before any step-code execution; this renderer never opens or touches the page
    - Substituted data is never rendered again; the instruction is plain text
    - A same-step read observes the previous value or fails — new captures publish only after acceptance
    - The instruction and the addressing text come from one render: the same values, the same branch decisions — an inactive branch contributes neither declarations, nor dynamics, nor addressing-text tags

    Constraints:
    - No browser, LLM or page access; no mutation of `memory` — the snapshot is read-only
```

`StepMemory` and `validate_step_result` blocks stay unchanged.

**REWRITE the footer Description:**

```
Description: |
  The step-sentence preparation of prettyplay: rendering Jinja step templates with the `{% var %}`
  capture and `{% dynamic %}` reference extensions of one family from a snapshot of memory and
  any-typed call inputs into prepared instructions with input bindings, result declarations and
  dynamic bindings — carrying both texts of one render, the instruction and the addressing text —
  the per-test memory of captured observations with atomic publication, and the deterministic
  validation of returned step results.
```

#### `.usages/` files

**File: `prettyplay/engine/renderer/.usages/rendering.md` — ADD the section after "The addressing text" (before "Authoring errors"):**

```md
## Dynamic references — the `{% dynamic %}` tag

```python
prepared = render_step(
    text="open the item named {% dynamic item %} and enter the code {% dynamic vars.otp %}",
    step_type="action",
    memory=memory,           # item published by an earlier accepted step
    vars={"otp": fetch_otp}, # a callable: resolved at every execution, never here
)
prepared.instruction       # "open the item named <dynamic:item> and enter the code <dynamic:otp>"
prepared.addressing_text   # "open the item named {% dynamic item %} and enter the code {% dynamic vars.otp %}"
prepared.dynamics          # [DynamicBinding(name="item", source="memory"),
                           #  DynamicBinding(name="otp", source="vars")]
```

- The value never enters either text: the address never depends on it — one template, one
  cache entry, any values across runs
- Availability is checked at render against the same snapshot as `{{ }}`: an absent `vars`
  entry or an unpublished capture fails loudly naming the reference, before any code runs
- A repeated reference to one name is allowed — a read, not a slot; valid in `expect` too
- `vars` values may be of any type; a callable is never called by the renderer — the executor
  resolves it at every execution and writes the value into the `DYNAMICS` dict of the step code
- The bindings list is the render-time contract: engines render it as the request DYNAMICS
  block (names, sources, access forms — never values) and the executor resolves it per execution
```

**File: `prettyplay/engine/renderer/.usages/memory.md` — ADD the section at the end:**

```md
## Dynamic reads at execution

A `{% dynamic name %}` reference checks availability at render but reads the value at execution:
the resolution reads the latest published capture — a capture republished by a later accepted
step is what a subsequent execution of the dynamic step observes.
```

`validation.md` — unchanged.

---

### Cell 2: `prettyplay/llm` — CODEMANIFEST [MODIFIED]

#### Header

**ADD the import (a new `Imports` entry):**

```yaml
  - Types:
      - DynamicBinding
    From: prettyplay/engine/renderer
```

**Annotations (global) — ADD after "The input-bindings input participates…" paragraph:**

```
The dynamics input participates in both provider implementations with identical semantics: a non-empty dynamics list of a generation or compliance request renders as its own DYNAMICS block — one line per binding: the name, its source (a call input resolved fresh at every execution, or a memory capture) and the code-access form DYNAMICS["name"] — placed immediately after the RESULTS block, after the INPUTS block when no results are declared; empty — no block; the resolved values never enter any request; a parity requirement, not a capability difference.
```

**REWRITE the existing "The input-bindings input participates…" paragraph itself (the any-typed widening and the static-only filtering land in the paragraph, not beside it):**

```
The input-bindings input participates in both provider implementations with identical semantics: values of any type; a non-empty inputs mapping of a generation request renders as its own INPUTS block — one name = value line per static binding through its stringified form, excluding every name the dynamics list carries — placed immediately after the STEP line of the user content; empty or all-dynamic — no block; a parity requirement, not a capability difference.
```

#### Body

**REWRITE the `generate_step_code` signature and the `inputs`, `dynamics`, `code` parameter docs (all other parameters unchanged):**

```yaml
    "generate_step_code(prompt: str, user_instructions: str, instruction: str, step_type: str, previous_steps: list[ScenarioStep], group_prompt: str | None, inputs: dict[str, object], declarations: list[str], dynamics: list[DynamicBinding], snapshot: str, structure: str, page_url: str | None, screenshot: bytes | None, skill: str, attempt_history: list[str], recommendation: str | None, guidance: str | None) -> code: str":
```

```
      `inputs`: the call-local input bindings of the step, values of any type; the INPUTS block renders the static bindings — one name = value line each through the stringified form — excluding every name present in `dynamics`; empty or all-dynamic — no block.
      `dynamics`: the dynamic references of the step from its render product; non-empty — rendered as the DYNAMICS block immediately after the RESULTS block (after the INPUTS block when no declarations), one line per binding: the name, the source — a call input resolved fresh at every execution, or a memory capture — and the code-access form DYNAMICS["name"]; empty — no block. The resolved values never enter the request.
      `code`: the generated step code of the fixed form — def step(page) -> None without result declarations, def step(page) -> dict[str, str] | None with them, working through the standard Playwright sync API — imports from playwright.sync_api and the Python standard library only, global at the top level of the code block; a request carrying a DYNAMICS block produces code that defines the module-level DYNAMICS = {} dict and reads its values through DYNAMICS["name"]; the first markdown-fenced block of the answer is unwrapped — an answer with no closed fence returns verbatim.
```

**REWRITE the block-order requirement of `generate_step_code`:**

```
      - The block order of the scenario part is fixed: the STEP TYPE line, the STEP line, then the INPUTS block (static bindings only, when non-empty), the RESULTS block (when non-empty) and the DYNAMICS block (when non-empty) immediately after it; the remaining scenario blocks keep their current order and positions — GROUP PROMPT immediately before PREVIOUS STEPS, the PAGE STRUCTURE block (when captured) immediately after the PAGE SNAPSHOT block, the PAGE URL line immediately after it; the fixed order of the regeneration tail (HISTORY, RECOMMENDATION, USER GUIDANCE) is unchanged; a non-empty input renders its named block, identically in both implementations
```

**REWRITE the `check_instruction_compliance` signature and the `inputs`, `dynamics` parameter docs + its block-order requirement:**

```yaml
    "check_instruction_compliance(prompt: str, user_instructions: str, instruction: str, step_type: str, inputs: dict[str, object], declarations: list[str], dynamics: list[DynamicBinding], code: str, attempt_history: list[str], structure: str) -> verdict: list[ComplianceFinding]":
```

```
      `inputs`: current call bindings, values of any type; the static bindings render INPUTS after STEP, one name = value line each; dynamic names are excluded — as in generation; empty — omit the block.
      `dynamics`: the dynamic references of the step; non-empty — render the DYNAMICS block after RESULTS (after INPUTS when no declarations) and before ATTEMPT HISTORY; the reviewer judges the candidate's dynamic reads coherently with the block the generation request carried.

      Requirements:
      - Both provider implementations render the same block order: INSTRUCTIONS (when configured), STEP TYPE and STEP, optional INPUTS (static bindings only), optional RESULTS, optional DYNAMICS, ATTEMPT HISTORY, the optional PAGE STRUCTURE and CODE sections
```

**REWRITE the generation/compliance scenario-part line inside both providers' Algorithm step 1 (identical text in `OpenAIProvider` and `AnthropicProvider`):**

```
    generation and compliance scenario parts render the STEP TYPE line, the prepared-instruction STEP line, the INPUTS block (static bindings only, one name = value line each), the RESULTS block and the DYNAMICS block (when non-empty) immediately after it — identically in both implementations
```

**REWRITE the footer Description (append the dynamics clause):**

```
Description: |
  The LLM port of prettyplay: one contract, the openai and anthropic SDK implementations in full parity — generation (carrying the prepared instruction with input bindings, result declarations and the DYNAMICS block of dynamic references), classification and the two-dimension compliance verdict with identical user-instructions, skill, step-type and attempt-history semantics — the failure classification verdict and the instruction-compliance and step-adequacy findings, the typed scenario records (raw sentence + prepared instruction), the group diagnosis operation and its verdict, and the shared bounded transport retry mechanism.
```

#### `.usages/` files

**File: `prettyplay/llm/.usages/providers.md` — ADD the parity paragraph after "Input-bindings and result-declarations parity":**

```md
Dynamics parity: a generation or compliance request with a non-empty dynamics list renders it as
its own DYNAMICS block immediately after the RESULTS block (after the INPUTS block when no
results are declared) — one line per binding: the name, the source (a call input resolved fresh
at every execution, or a memory capture) and the code-access form DYNAMICS["name"]. The INPUTS
block renders the static bindings only — every dynamic name is excluded from it and lives in the
DYNAMICS block alone; the stringified value form of a static binding stays as it was. Resolved
dynamic values never enter any request. A parity requirement, not a capability difference.
```

**File: `prettyplay/llm/.usages/providers.md` — REWRITE the block list in "The compliance operation":**

```md
The request carries the gate system prompt and INSTRUCTIONS, STEP (with its STEP TYPE line),
optional INPUTS (static bindings only) and RESULTS, the optional DYNAMICS block, ATTEMPT HISTORY
and CODE blocks; the answer is a JSON list of findings:
```

`classification.md`, `transport.md` — unchanged.

---

### Cell 3: `prettyplay/engine` — CODEMANIFEST [MODIFIED]

#### Header

**Imports — EXTEND the renderer import entry (add `DynamicBinding` to its Types):**

```yaml
  - Types:
      - PreparedStep
      - StepMemory
      - DynamicBinding
      - validate_step_result
    Usages:
      - memory
      - validation
    From: prettyplay/engine/renderer
```

**Usages — REWRITE the `compliance_prompt` value (only the changed lines shown; the rest of the prompt text stays verbatim):**

```
  compliance_prompt: |
    You verify generated step code on two dimensions: the project's user instructions and what the step says.

    Input you receive:
    ... (existing lines unchanged) ...
    - RESULTS: the declared result names — present when the step declares captures; the code must return a dictionary of exactly these names to non-blank strings observed on the page
    - DYNAMICS: the dynamic references of the step — one line per name with its source and its code-access form — present when the step carries dynamic references
    ... (existing lines unchanged) ...

    Rules:
    ... (existing rules unchanged) ...
    - The code reads a dynamic value through DYNAMICS["name"] — the DYNAMICS block lists every
      name with its source and access form; the value resolves at execution
    ... (existing rules unchanged) ...
```

**Annotations (global):**

**EXTEND the fixed-form paragraph — append after "…the whole step executes inside the driver worker thread through the run primitive of `PageFacade` — the calling thread never touches Playwright":**

```
; a step whose request carried a DYNAMICS block additionally defines the module-level DYNAMICS = {} dict and reads each dynamic value through DYNAMICS["name"] at its point of use — the sole runtime value channel of step code
```

**ADD the channel paragraph (after the fixed-form paragraph):**

```
  The dynamic value channel: every execution of step code — first run, settle retry inside the window, cached replay, healing and steering candidates alike — resolves the current values of the step's dynamic references and writes them into the module-level DYNAMICS dict before the step call; a callable input is invoked with no arguments once per execution, a non-callable input is placed as-is with its native type, a memory reference reads the latest published capture. The resolution lives inside run_step_code — every execution path passes through it, so per-execution freshness and value hygiene hold by construction. Resolved dynamic values never reach a request, a log record, an event or a failure message: the request surfaces carry names, sources and access forms only (the DYNAMICS block), the inputs line and the step_inputs event render a dynamic name as name = <dynamic> — never its value.
```

**REWRITE the inputs-line sentence inside the observability paragraph:**

```
  ... the inputs line (the static call bindings, one name = value each; a dynamic name renders as name = <dynamic>) and the complete candidate code ...
```

#### Body

**ADD the new type (place before `run_step_code`):**

```yaml
"resolve_dynamics(bindings: list[DynamicBinding], vars: dict[str, object] | None, memory: StepMemory) -> values: dict[str, object]":
  location: execution.py
  annotations: |
    Resolve the current values of a step's dynamic references — one call per execution of the step code.

    `bindings`: the dynamic references from the step's render product, first-reach order.
    `vars`: the call-local input bindings; None — empty.
    `memory`: the test memory — the source of the latest published captures.
    `values`: the current value of every binding, keyed by name — what the execution writes into DYNAMICS.

    Algorithm:
    1. A vars-source binding: read `vars[name]`; a callable — invoke it with no arguments and place its result; any other value — place as-is with its native type
    2. A memory-source binding: read the latest published capture of `name` from the `memory` snapshot — a string
    3. Return the values keyed by name

    Requirements:
    - One invocation per execution of the step code — the caller owns the timing (see `run_step_code`)
    - An exception raised by a callable input propagates as-is — never swallowed, retried or translated here
    - The resolved values never reach a log record, an event or a request

    Constraints:
    - No page access, no LLM, no I/O of its own beyond what a callable input itself performs
```

**REWRITE the `run_step_code` type:**

```yaml
"run_step_code(code: str, page: PageFacade, action_timeout_ms: float | None = None, baseline_timeout_ms: float = 30000, dynamics: list[DynamicBinding] | None = None, vars: dict[str, object] | None = None, memory: StepMemory | None = None) -> result: dict[str, str] | None":
  location: execution.py
  annotations: |
    Execute step code of the fixed form: compile and resolve on the calling thread, run the whole step inside the driver worker thread against the genuine sync Page — and return the step function's result.

    `code`: the step code text.
    `page`: the page handle of the current test — the carrier of the worker boundary.
    `action_timeout_ms`: keyword-only — the optional probe bound, the page default action timeout set on the genuine Page inside the worker right before the step call, so a wrong locator fails fast instead of burning the page default; None — the page default stays untouched. Carried by the generator loops from the probe_timeout setting (seconds converted to milliseconds); replayed cached code and steering never carry it.
    `baseline_timeout_ms`: keyword-only — the restore target of the probe bound, in milliseconds: the finally of the probe head re-establishes this page default after the candidate, on every path — success and failure alike; the default — the Playwright library default (30 s) for direct callers; the generator loops always pass the configured browser timeout baseline.
    `dynamics`: keyword-only — the dynamic references of the step from its render product; None or empty — no dynamic channel, the execution byte-identical to today.
    `vars`: keyword-only — the call-local input bindings of the vars-source bindings; None — empty.
    `memory`: keyword-only — the test memory of the memory-source bindings.
    `result`: the step function's return as-is — the dictionary of declared names to observed strings for a step with declarations, None for a declaration-free step; plain data only.

    Algorithm:
    1. Compile and load `code` as a module in an isolated namespace — on the calling thread, Playwright untouched
    2. Resolve the step function of the fixed form — the single callable receiving the page
    3. `dynamics` non-empty: resolve the current values through `resolve_dynamics` and write them into the module-level DYNAMICS dict of the loaded module — creating the dict when the code did not define it, replacing its initial content; every invocation of this routine resolves anew — a settle retry and a healed re-run each observe fresh values
    4. A non-None action_timeout_ms wraps the step function with a probe head setting the page default timeout and restoring `baseline_timeout_ms` in its finally — one worker unit still, the probe bound never outlives its candidate
    5. Execute the whole step-function call inside the driver worker thread as one unit through the run primitive of `page` — the step function receives the genuine sync Page and works through the standard Playwright sync API
    6. An exception raised by the step code propagates to the caller as-is; a return value passes back as-is — plain data

    Requirements:
    - A failure inside the step code reaches the caller untouched: the engine classifies it, this routine never swallows, translates or retries
    - The DYNAMICS write lands before the step call on every execution path; the written values are never logged
    - Executing step code loads no LLM provider and touches no network beyond the page itself
    - The calling thread never touches Playwright: the worker boundary is crossed only by the run primitive

    Constraints:
    - Execute only step code produced by generation or loaded from the cache — never arbitrary file content
```

**EXTEND the `check_step_code` Algorithm — ADD step 6a between steps 6 and 7:**

```
    6a. A module-level binding of the name DYNAMICS never loaded in the module is a violation — the dynamic channel defined and ignored is dead weight; a load of DYNAMICS bound nowhere is already covered by the name-resolution rule of step 7
```

**EXTEND `StepGenerator.generate`:**

- Algorithm step 2 — REWRITE the request-inputs sentence fragment `prepared` — the instruction with its INPUTS and RESULTS blocks:

```
`prepared` — the instruction with its INPUTS (static bindings only), RESULTS and DYNAMICS blocks
```

- Algorithm step 4 — REWRITE the settle sentence:

```
Read the page URL, execute the candidate under the settle window: `settle` with the run closure of `run_step_code` carrying the candidate code, `page`, `window` and the dynamic inputs — the render product's `dynamics` and `inputs`, and `memory`; read the page URL again — the pair brackets the whole attempt
```

- Requirements — ADD:

```
      - Every generation and regeneration request of a dynamic-carrying step renders the DYNAMICS block from the render product's `dynamics` — names, sources and access forms only
      - The inputs observability line and the step_inputs event render a dynamic name as name = <dynamic> — the resolved value never appears
```

**EXTEND `StepGenerator.regenerate`:**

- Algorithm step 1 — the same two rewrites as generate (request inputs sentence; settle sentence with the dynamic inputs).

**EXTEND `check_step_compliance`:**

- Algorithm step 2 — REWRITE:

```
2. Ask the provider port check_instruction_compliance passing `compliance_prompt` as the system prompt, the effective config generation_prompt as the user instructions, `prepared` (instruction, inputs, declarations, dynamics), `step_type`, `code`, the rendered `attempt_history` and `structure`
```

**REWRITE the footer Description (append the dynamics clause):**

```
Description: |
  The agent engine of prettyplay: step code generation against the standard Playwright API with execution in the loop, prepared instructions with input bindings, result declarations and dynamic bindings in every request, deterministic result validation and capture publication at the acceptance point, the DYNAMICS value channel resolved per execution inside the fixed-form execution routine, one continuous verbatim per-step attempt history, honest request inputs, the two-dimension instruction compliance and step adequacy gate before caching, the shared classification call, the error-text policy shared with the executor, and healing with anti-masking and verdicts on terminal failures, the typed scenario context and the group-framing input of generation.
```

#### `.usages/` files

**File: `prettyplay/engine/.usages/generation.md` — ADD the section after "The pre-flight gate":**

```md
## Dynamic references — the DYNAMICS channel

A step prepared with `{% dynamic %}` references carries them end to end:

- every generation and regeneration request renders the DYNAMICS block — one line per name with
  its source (a call input resolved fresh at every execution, or a memory capture) and the
  code-access form `DYNAMICS["name"]`; the INPUTS block carries the static bindings only
- every candidate execution — first run, settle retry, cached replay, healing and steering
  alike — resolves the current values inside `run_step_code` and writes them into the module
  `DYNAMICS` dict before the step call: a callable input is invoked once per execution, a plain
  value is placed as-is, a memory reference reads the latest published capture
- the candidate code defines the module-level `DYNAMICS = {}` dict and reads
  `DYNAMICS["name"]` — taught by the system prompt, economized by the pre-flight gate (defined
  but never read is a violation)
- resolved values never reach a request, log record or event: the inputs line and the
  step_inputs event render a dynamic name as `name = <dynamic>`
```

**File: `prettyplay/engine/.usages/generation.md` — EXTEND "The pre-flight gate" paragraph — ADD after "no unused import and name resolution":**

```
, no module-level `DYNAMICS` dict the code never reads
```

**File: `prettyplay/engine/.usages/healing.md` — unchanged (the file carries no INPUTS/RESULTS block enumerations).**

**Stale enumerations — REWRITE `with its INPUTS and RESULTS blocks` → `with its INPUTS (static bindings only), RESULTS and DYNAMICS blocks` in five places of this CODEMANIFEST: the global annotation paragraph "The honest inputs of a step request carry the prepared instruction…", the `prepared` parameter docs of `StepGenerator.generate`, `StepGenerator.regenerate` and `StepHealer.heal`, and the `check_step_compliance` type annotation.**

---

### Cell 4: `prettyplay/engine/groups` — CODEMANIFEST [MODIFIED]

#### Header

**Annotations (global) — ADD after the "Honest inputs:" paragraph:**

```
The trace input typing widens: vars of a trace record carries the call-local bindings of the step's original call with values of any type — callables included — exactly as passed; they are re-render inputs of the row mechanics and never render into any request: the GROUP STEPS block renders the prepared instruction, the outcome and the URL pair only.
The row re-render re-runs the dynamic availability check: a row step whose dynamic reference names a memory capture unpublished at the re-render surfaces as that step's loud failure — never silently skipped; the fresh render's dynamics thread into the row regeneration exactly as on every generation path.
```

#### Body

**REWRITE the `GroupStepOutcome` signature line and the `vars` parameter + property docs:**

```yaml
"GroupStepOutcome(sentence: str, instruction: str, step_type: str, tries: int | None, delay: float | None, vars: dict[str, object], outcome: str, url_before: str, url_after: str, identity: StepIdentity)":
```

```
    `vars`: the call-local input bindings of the step's original call, values of any type as passed — the re-render input of the row mechanics; never rendered into requests.
```

```
    "vars -> dict[str, object]": |
      The call-local input bindings of the original call, values of any type as passed.
```

**EXTEND `GroupRecovery.recover` Algorithm step 5 — REWRITE the row-step sentence:**

```
sequentially: the step's declared delay passes quietly; re-render the step through `render_step` from Imports — the trace's sentence, step type, recorded vars (any-typed as recorded) and the current `memory` produce a fresh `PreparedStep` against the current context; the dynamic availability check re-runs against that memory — a row step referencing an unpublished capture fails loudly as its own failure; build the fresh identity from the fresh render's addressing text — `normalize_step_text`, then `StepIdentity` with the trace identity's cache_key AND scope and the step type — a scoped group's rows re-address under the group's scope (see `addressing` from Imports); refresh the step's healing counter via budgets refresh_healing for this cycle; the step regenerates via the generator regenerate carrying the fresh prepared step — its dynamics included — the diagnosis recommendation, the group framing per `group_framing`, the recovery-local scenario view, the grown attempt history, the step's own window built from its declared tries and the fresh identity, and `memory`; every candidate execution of the row resolves the dynamic values inside `run_step_code` as on every path; the candidate executes immediately on the current page inside the regeneration loop; the returned result validates; the two-dimension compliance gate guards the write-back; the captures publish through `memory` at the step's acceptance; the cache stores the step under the fresh identity; update that step occurrence's instruction in the local scenario and trace views before the next row request; report on_healing_started and on_healed for the recovered step; a structured log record names the diagnosis and the row composition
```

#### `.usages/` files

**REWRITE the `prepared` parameter doc of `GroupRecovery.recover` — the enumeration widens:**

```
      `prepared`: the render product of the failed step — threaded from the executor; its requests and failures carry the prepared instruction with its INPUTS (static bindings only), RESULTS and DYNAMICS blocks.
```

**File: `prettyplay/engine/groups/.usages/recovery.md` — REWRITE item 3 of "The cycle":**

```md
3. `recoverable`: the row runs from the earliest affected group step through the failed step —
   each step is re-rendered against the current context (its template sentence, its recorded
   inputs — any-typed as recorded — and the current memory; a dynamic reference to a capture
   unpublished at the re-render fails loudly as that step's own failure), regenerates as its own
   unit (the diagnosis recommendation + the group framing + the DYNAMICS block of dynamic
   references ride the request), re-executes immediately on the current page with the dynamic
   values resolved fresh inside `run_step_code`, validates its returned result, passes the
   two-dimension compliance gate, publishes its captures to the test memory and writes back to
   the cache per step.
```

---

### Cell 5: `prettyplay/engine/steering` — CODEMANIFEST [MODIFIED]

#### Header

**Annotations (global) — ADD after the paragraph "The dialog works on the prepared instruction…":**

```
The dialog threads the dynamic channel: every guided regeneration request carries the stuck step's render product — instruction, input bindings, result declarations and dynamic references (the DYNAMICS block); the dialog's own execution of a candidate resolves the current dynamic values inside `run_step_code` exactly as the engine loops do — a callable input re-resolves per turn execution; the banner carries the prepared instruction, so a dynamic position shows its placeholder — a resolved value is never shown in the dialog, logged or sent.
```

#### Body

**EXTEND `StepSteering.steer`:**

- Algorithm step 4 — REWRITE the request sentence fragment:

```
`prepared` (instruction, inputs, declarations, dynamics) with `step_type` and `previous_steps` as the scenario context
```

- Algorithm step 6 — REWRITE:

```
6. Read the page URL, execute the candidate via `run_step_code` against `page` passing the dynamic inputs — the render product's `dynamics` and `inputs`, and `memory` — the current values resolve before the step call; the whole step runs inside the driver worker thread and returns its result; the settle window never re-arms inside the dialog; read the page URL again — the pair brackets the turn
```

- Requirements — ADD:

```
      - A resolved dynamic value never appears in the dialog, a log record or a request — the DYNAMICS block carries names, sources and access forms only
```

#### `.usages/` files

**REWRITE the `prepared` parameter doc of `StepSteering.steer` — the enumeration widens:**

```
      `prepared`: the render product of the stuck step — threaded from the executor; the banner and every guided request carry the prepared instruction with its INPUTS (static bindings only), RESULTS and DYNAMICS blocks.
```

**File: `prettyplay/engine/steering/.usages/steering.md` — REWRITE the INPUTS/RESULTS bullet of "The dialog" section:**

```md
- The banner and every guided request carry the prepared instruction — with INPUTS, RESULTS and
  DYNAMICS blocks when the step carries inputs, declarations or dynamic references; the model never
  sees raw Jinja
```

**File: `prettyplay/engine/steering/.usages/steering.md` — ADD the bullet at the end of "The dialog" section:**

```md
- a step with dynamic references carries its DYNAMICS block in every guided request — names,
  sources and access forms only; the executed candidate reads the current values through the
  module `DYNAMICS` dict, resolved fresh inside `run_step_code` per turn execution; the banner
  shows the prepared instruction, so a dynamic position appears as its `<dynamic:NAME>`
  placeholder — never a resolved value
```

---

### Cell 6: `prettyplay` (root) — CODEMANIFEST [MODIFIED]

#### Header

**Annotations (global):**

**REWRITE the authoring-surface paragraph ("The authoring surface: step and expect accept the keyword-only retry count, start pause and the string input mapping vars…"):**

```
  The authoring surface: step and expect accept the keyword-only retry count, start pause and the input mapping vars; values of vars may be of any type — a callable is never invoked by the facade, dynamic references resolve it at every execution; a non-mapping vars value raises the loud actionable `PrettyplayError` naming the parameter, the received value and the allowed form; sentences render to prepared instructions every request carries, and their rendered form — the addressing text — addresses the cache.
```

**ADD the dynamic paragraph (after the render-point paragraph):**

```
  Dynamic step parameters: a `{% dynamic X %}` reference in a sentence reads its value at execution time — X is `vars.name` (a call-local input) or a bare `name` (a memory capture of this test); the reference is valid in both step kinds and repeats are allowed; availability is checked at render with the loud authoring error naming the reference — before the cache lookup and the strict miss, as every authoring error; the value never enters the sentence, the cache address or any request — one cached step replays with any value, values captured from the page and values that change between executions included (see `rendering` from Imports).
```

**EXTEND the render-point paragraph — REWRITE the authoring-error enumeration:**

```
authoring errors (a duplicate capture declaration, the reserved name vars, an invalid capture name, a capture tag in an expect, an unavailable name, a dynamic reference to an unavailable name) raise the loud actionable `PrettyplayError` before any step-code execution
```

**EXTEND the honest-inputs paragraph — append:**

```
; dynamic references ride engine and LLM requests as the DYNAMICS block — names, sources and access forms, never resolved values
```

#### Body

**REWRITE the signatures of `PrettyPlay.step`, `PrettyPlay.expect`, `StepGroup.step` and
`StepGroup.expect` — the `vars` parameter type widens, every other parameter unchanged:**

```yaml
"step(text: str, tries: int | None, delay: float | None, vars: dict[str, object] | None, _scope: str | None)"
"expect(text: str, tries: int | None, delay: float | None, vars: dict[str, object] | None, _scope: str | None)"
```

**REWRITE the `vars` parameter doc of `PrettyPlay.step` (and mirror it in `expect`):**

```
      `vars`: keyword-only — the call-local inputs, values of any type; `{{ vars.name }}` interpolates the stringified value into the sentence; `{% dynamic vars.name %}` hands the raw value to the step code at every execution — a callable is invoked once per execution, a non-string keeps its native type; a non-mapping value raises the loud actionable `PrettyplayError` naming the parameter, the received value and the allowed form; a separate namespace from memory — call inputs never establish memory.
```

**REWRITE the `vars` parameter docs of `StepGroup.step` (and `expect`) the same way, plus EXTEND their annotation:**

```
      ... records the step trace — the sentence, the prepared instruction, the step type, the declared tries/delay/vars (any-typed as passed), the outcome and the URL pair bracketing the step
```

**REWRITE the validation fragment of the `StepGroup.step` annotation — the string-only wording is gone:**

```
      ... the ordinary step surface with the group context: validates like the facade methods (including the `vars` validation), delegates to the executor execute with this group, ...
```

**REWRITE the signature of `StepExecutor.execute` — the `vars` parameter type widens, every
other parameter unchanged:**

```yaml
"execute(step_text: str, step_type: str, page: PageFacade, group: StepGroup | None, tries: int | None, delay: float | None, vars: dict[str, object] | None, scope: str | None)"
```

**REWRITE the `vars` parameter doc of `StepExecutor.execute`:**

```
      `vars`: the call-local inputs, values of any type — passed by the facade/group methods; rendered into the step's `PreparedStep`, never published to memory.
```

**EXTEND `StepExecutor.execute` Algorithm:**

- Step 2 — append:

```
; the render-time availability check of a dynamic reference runs with the other authoring errors — before the cache lookup and the strict miss
```

- Step 3 — REWRITE the hit-execution sentence:

```
A hit: read the page URL, execute its code under the settle window — `settle` with the run closure of `run_step_code` returning the step's result, `page` and the window, the closure carrying the dynamic inputs (the render product's `dynamics` and `inputs`, and the memory): the current values resolve before every execution of the cached code — a callable input re-invoked, a memory reference reading the latest capture; read the page URL again — the pair brackets the replay
```

**REWRITE the footer Description (append the dynamics clause):**

```
Description: |
  The facade of prettyplay: the per-test scenario object with screenshot abilities and the author escape hatch onto the genuine page, the step cycle executor as the render point of step templates — building the step identity from the addressing text — with the per-test memory and atomic capture publication, the dynamic step parameters ({% dynamic %} references resolved per execution through the DYNAMICS channel, any-typed vars), the strict replay-only path, the per-step attempt history and the honest-inputs threading, verdict reporting, the per-test composition root, the keyword-only cleanup switch and the close-time cache sweep, the re-exported settings models — PrettyConfig and BrowserConfig, the step parameters (tries, delay, vars), the site base URL property and the step scope authoring surface (`_scope` on step/expect/group with the two validation rings), the group authoring block and the group recovery routing.
```

#### `.usages/` files

**File: `prettyplay/.usages/steps.md`:**

- REWRITE line 54 to:

```md
- step(text, vars={"expected": "Details"}) — the call-local inputs, values of any type; separate namespace from memory
```

- REWRITE line 58 to:

```md
- The optional tries, delay and vars parameters are keyword-only and accepted by both step kinds; invalid values (zero/negative
  tries, negative delay) and a non-mapping vars value fail loudly at the call
```

- REWRITE line 88 to:

```md
  other; call inputs never establish memory; values may be of any type — static interpolation
  stringifies, dynamic references pass the raw value to the step code
```

- ADD the section after "Templates and step memory":

```md
## Dynamic step parameters — `{% dynamic %}`

```python
def test_checkout(web):
    web.step("read the first item name into {% var item %}")
    web.step("open the item named {% dynamic item %}")          # memory dynamic: tag in address, latest capture at run
    web.step("enter the one-time code {% dynamic vars.otp %}",
             vars={"otp": fetch_fresh_otp})                     # callable: re-resolved on every execution/retry
    web.expect("the total shows {% dynamic vars.total %}",
               vars={"total": 199.95})                          # non-string constant reaches code as float
```

- `{% dynamic X %}` reads the value at execution time instead of the sentence carrying it at
  render time: `vars.name` references a call input, a bare `name` a memory capture of this test
- All four steps keep stable cache addresses across runs with different values — one cached
  step replays with any value
- Availability is checked at render: a reference to an absent `vars` entry or an unpublished
  capture fails loudly naming the reference, before any page, cache or LLM involvement
- `vars` values may be of any type: a static `{{ vars.x }}` interpolates the stringified form;
  a dynamic value reaches the step code as-is — an int stays an int, a float stays a float
- A callable input is invoked once per execution — retries inside the settle window and healed
  re-runs each observe a fresh value; a memory dynamic reads the latest published capture
- Dynamic values never enter LLM requests, logs or failure messages — requests carry the
  DYNAMICS block with names and access forms only
```

`lifecycle.md` — unchanged.

---

### Prompt practice artifact

**File: `.goga/usages/prompts/step_generation.md` [MODIFIED] — the single source of the generation system prompt. Changes:**

1. ADD to the "Input you receive" list after the RESULTS line:

```
- DYNAMICS: the dynamic references of the step — one line per name with its source and the
  code-access form — present when the step carries dynamic references
```

2. ADD to the output-form list:

```
- with DYNAMICS: the code defines the module-level `DYNAMICS = {}` dict and reads each dynamic
  value through `DYNAMICS["name"]` at its point of use
```

3. ADD to the Rules (positive-only phrasing — no clause names a forbidden alternative channel):

```
- When the request carries a DYNAMICS block, each dynamic value resolves at execution time —
  read it through `DYNAMICS["name"]` exactly where the step uses it; the STEP sentence marks
  the position with the `<dynamic:NAME>` placeholder
```

**Lockstep rule:** the frozen local mirrors of this prompt (the engine cell's mirror and the
steering cell's mirror) change together with the practice — identical bytes; the compliance
prompt copies (the engine inline `compliance_prompt` and its frozen mirror) change together with
the DYNAMICS teaching above.

### Non-DSL artifacts (task scope, documented for the apply stage)

| Path | Required content |
|---|---|
| `docs/guides/writing-steps.md` | The dynamic step parameters guide: the target example, tag grammar, availability errors, any-typed vars, callable inputs, cache-address stability |
| `docs/reference/step-cache.md` | The dynamic tag in the addressing rules: the tag source stays verbatim in the address — one cache entry per template across values; replay resolves values at execution |
| `docs/reference/llm-providers.md` | The DYNAMICS request block: placement after RESULTS, line form (name, source, access form), INPUTS static-only filtering, value hygiene |

---

## Dependency Map

```
failures ──→ renderer ──(DynamicBinding)──→ llm ──→ engine ──→ groups
   │            │                            │        ├──→ steering
   │            │                            │        │       │
   │            └──(PreparedStep, StepMemory, render_step, usages)──→ engine, groups, steering, root
   └────────────────────────────────────────────────→ (all cells: PrettyplayError)
config / reporting / driver / skills / cache / polling ──→ engine, root, groups, steering (unchanged edges)
engine + renderer + llm + groups + steering ──→ prettyplay (root)
```

- The single NEW import edge: `prettyplay/llm` imports `DynamicBinding` from
  `prettyplay/engine/renderer` (Types only, no usages).
- No cycles: renderer imports only `failures`; the PreparedStep flow keeps its direction
  renderer → executor → engines.

## Verification Checklist

Per artifact, after implementation:

1. **`goga lint`** passes on all six modified CODEMANIFESTs (DSL syntax, casing, locations).
2. **Renderer:** `render_step` renders the target example — placeholder `<dynamic:NAME>` in the
   instruction, tag verbatim in the addressing text, `dynamics` in first-reach order; an
   unavailable reference raises `PrettyplayError` naming it; a repeated reference is legal;
   an inactive branch contributes nothing; `{% raw %}` stays literal in both texts; the
   placeholder marker is opaque and collision-proof against rendered sentence content.
3. **Engine:** `run_step_code` without `dynamics` behaves byte-identically (existing tests
   green); with `dynamics` — the module `DYNAMICS` dict carries the resolved values before the
   step call; a callable fires once per execution (invocation counter across a settle retry and
   a healed re-run); `check_step_code` flags `DYNAMICS` defined-but-unread; the request building
   renders the DYNAMICS block; the inputs line/`step_inputs` event show `name = <dynamic>`.
4. **LLM:** both providers render the DYNAMICS block at the same position with the same line
   form (parity test); INPUTS excludes dynamic names; no resolved value appears in any request
   payload (assert on the composed request text).
5. **Root:** any-typed `vars` accepted on facade and group surfaces; a non-mapping `vars` fails
   loudly; previously passing string-only calls behave identically; strict mode keeps its shape
   (availability check before the strict miss).
6. **Groups:** trace records carry any-typed vars; the row re-render re-runs the availability
   check; row regeneration carries the DYNAMICS block.
7. **Steering:** the dialog's execution resolves dynamics; guided requests carry the DYNAMICS
   block; the banner shows the placeholder, never a value.
8. **Prompts:** the practice and both frozen generation mirrors are identical; the compliance
   prompt copies are identical; all teach the placeholder, the DYNAMICS block and the access
   form; positive-only wording — no clause names a forbidden alternative channel.
9. **Docs:** the three pages cover their required content (table above).
10. **Conventions:** Python 3.10 floor; pydantic v2 kw_only models; relative intra-package
    imports; tests mirror the source structure (`tests/engine/test_execution.py` etc.); new
    coverage for every criterion of the task's Acceptance Criteria section; `pytest tests/ -x`
    green; `ruff check prettyplay/` clean.

## Acceptance Criteria Traceability

| Task criterion | Covered by |
|---|---|
| One cache entry across different values; replay without a model call | render_step Algorithm 7 (tag verbatim in the addressing text); StepIdentity/cache unchanged |
| Callable invoked once per execution; retry and healed re-run see fresh values | resolve_dynamics Requirements; run_step_code Algorithm 3 (per-invocation resolution); settle re-invokes the closure |
| Memory dynamic reads the latest published capture | resolve_dynamics Algorithm 2 |
| Non-string dynamic keeps its native type; static non-string renders via Jinja | resolve_dynamics Algorithm 1; render_step Algorithm 8 |
| Unavailable name fails at render, loud, before page/cache/LLM | render_step Algorithm 6; StepExecutor.execute step 2 (before the strict miss) |
| No dynamic values in requests/logs; DYNAMICS block = names + access forms | llm parity paragraphs; engine observability rewrite; root event rule |
| Pre-flight rejects DYNAMICS defined-without-read; compliance coherent | check_step_code 6a; compliance_prompt delta; check_step_compliance step 2 |
| Any-typed vars approved behavior change; string-only calls identical | root facade rewrites; run_step_code None-defaults; recorded below |
| Existing tests green; conventions; Python 3.10 | conventions base practice; Verification Checklist items 3, 10 |

## Risks & Compatibility Notes

- **User-approved behavior change (2026-12-09, recorded for the compatibility report):** lifting
  the string-only `vars` rule turns previously rejected calls into accepted ones; the
  compatibility guard will flag it; the owner approval must be cited in the compatibility
  report of the change workflow.
- **Frozen prompt mirrors:** the generation prompt exists as the practice + two frozen mirrors
  (engine, steering); the compliance prompt as the engine inline practice + its frozen mirror —
  all copies change in lockstep (Verification item 8).
- **Marker safety:** the placeholder mechanism extends the existing marker-carrying single
  render; a rendered sentence colliding with `<dynamic:NAME>` or internal markers must stay
  impossible (opaque unguessable markers).
- **Secret hygiene:** resolved dynamic values must never be logged or sent (log content
  restrictions of `conventions`).
- **Synced cooks are read-only:** `.goga/usages/cooks/jinja.md` is already updated for
  `{% dynamic %}` and managed by `goga usages sync` — reference only, never edit in this task.
