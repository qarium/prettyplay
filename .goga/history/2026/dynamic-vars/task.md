# Dynamic step parameters — the `{% dynamic %}` tag

## Current State

The task area is the prettyplay package (the Playwright-driven step-scenario
library). Derived from the code analysis:

- **Inputs are strings only.** `_validate_vars` (`prettyplay/groups.py:61`)
  rejects every non-string value of `vars` at the facade call, before any
  render — `invalid vars value ... — every value must be a string`.
- **Every value is baked into the address.** `render_step`
  (`prettyplay/engine/renderer/render.py:391`) renders the sentence once with
  the memory snapshot and `vars`; a `{{ vars.x }}` / `{{ name }}`
  interpolation writes the current value into both texts, and the cache
  identity is `normalize_step_text(prepared.addressing_text)`
  (`prettyplay/executor.py`). Two runs with different values are two steps:
  the second regenerates its own code. A captured value read through
  `{{ name }}` multiplies cache entries per captured value; a value that
  changes between runs (a one-time code, a timestamp) defeats replay
  entirely.
- **Generated code is self-contained.** The generation request carries the
  INPUTS block — `name = value` lines rendered by the providers
  (`prettyplay/llm/openai_provider.py`, `prettyplay/llm/anthropic_provider.py`)
  — and the produced code embeds the values as literals inside
  `def step(page)`. `run_step_code` (`prettyplay/engine/execution.py:36`)
  compiles the code into a fresh namespace and calls `step(page)` in the
  driver worker thread; no runtime value channel exists.
- **The tag machinery exists for one tag kind.** The `{% var name %}`
  capture extension (`VarExtension` / `_MarkedVarExtension`) already
  demonstrates the full discipline: tag grammar, loud authoring errors, the
  marker-carrying single render, tag sources restored verbatim into the
  addressing text while the instruction strips them.
- **The gates assume literal values.** `check_step_code` enforces the
  binding economy (every bound name is used, imports global-only); the
  compliance prompt judges the candidate against the STEP, INPUTS and
  RESULTS blocks. Neither knows a runtime value channel.

## Description

Dynamic step parameters: a value the step code reads at execution time
instead of the sentence carrying it at render time. One cached step replays
with any value — including values captured from the page and values that
change between executions.

1. **The `{% dynamic X %}` tag.** `X` is either `vars.name` — a call-local
   input — or a bare `name` — a memory capture of this test. Valid in both
   step kinds (action and assertion): it is a read, not a capture. A
   repeated reference to one name within one render is allowed. The tag
   grammar mirrors the capture tag: a single Jinja identifier per source,
   the `vars.` prefix selecting the inputs namespace.
2. **Availability is a render-time check.** A reference to a name absent
   from `vars`, or never published to memory, fails the render with the loud
   authoring error naming the reference — before any page or LLM
   involvement, symmetric to `StrictUndefined` on `{{ }}`. The value itself
   is never rendered into either text.
3. **Addressing.** A reached `{% dynamic ... %}` tag stays in the addressing
   text verbatim — exactly like a capture tag — so the cache address never
   depends on the value: all runs of one template share one cache entry. The
   instruction carries a clearly delimited placeholder at the tag position,
   identical for every provider.
4. **Values of any type, both kinds.** `vars` accepts values of any type for
   static and dynamic references alike (the string-only rule is lifted).
   Static interpolation stringifies through Jinja as it does today. A
   dynamic value reaches the step code as-is: an int stays an int, a float
   stays a float. Memory references are strings — captures stay strings.
5. **The `DYNAMICS` channel.** The generated step file defines a module-level
   `DYNAMICS = {}` dict. Before every execution of `step(page)` — first run,
   retry inside the settle window, cached replay, healing and steering
   candidates alike — the executor writes the current values into it:
   - a callable input is invoked with no arguments per execution and its
     result placed under the name (a fresh one-time code on every retry);
   - a non-callable input is placed as-is;
   - a memory reference reads the latest published capture.
   The step code reads `DYNAMICS["name"]` / `DYNAMICS.get("name")`.
6. **Requests carry names, never values.** The generation request gains a
   DYNAMICS block listing each dynamic name, its source and its code-access
   form; dynamic values themselves never enter any LLM request, log record
   or failure message — the property that keeps secrets and one-time codes
   out of providers and logs.
7. **Unification.** One tag-parameter subsystem — one Jinja extension family
   — owns both tag kinds, the existing `{% var %}` capture and the new
   `{% dynamic %}` reference. The static `{{ ... }}` interpolation is
   untouched: same grammar, same semantics, full backward compatibility.

**Target example:**

```python
def test_checkout(web):
    web.step("read the first item name into {% var item %}")
    web.step("open the item named {% dynamic item %}")          # memory dynamic: tag in address, latest capture at run
    web.step("enter the one-time code {% dynamic vars.otp %}",
             vars={"otp": fetch_fresh_otp})                     # callable: re-resolved on every execution/retry
    web.expect("the total shows {% dynamic vars.total %}",
               vars={"total": 199.95})                          # non-string constant reaches code as float
```

All four steps keep stable cache addresses across runs with different
values.

## Scope

**In scope:**

- The `{% dynamic %}` tag: grammar, availability checks, authoring errors,
  placeholder and addressing-text handling in the renderer cell
- Any-typed `vars` values: the `_validate_vars` relaxation on the facade and
  group surfaces
- The `DYNAMICS` dict in generated code and the executor-side value
  resolution (callables per execution, literals as-is, latest memory
  captures) threaded through cache replay, generation, healing, steering
  and group traces
- The value-hygiene adaptation of the existing request and log surfaces:
  dynamically referenced names leave the INPUTS request block (the DYNAMICS
  block carries them) and leave the `inputs:` log line and the `step_inputs`
  event — names only, never resolved values
- The generation prompt and its frozen mirrors, the compliance prompt
  copies — teaching the dynamic placeholder, the DYNAMICS block and its
  code-access form, edited in lockstep
- The pre-flight binding-economy rule covering `DYNAMICS` (a module defining
  it without reading it is a violation)
- The `PreparedStep` contract extension carrying the dynamic bindings
- Documentation: `docs/guides/writing-steps.md`, `docs/reference/step-cache.md`,
  `docs/reference/llm-providers.md`
- Unit and integration tests per the project conventions

**Out of scope:**

- Changing the `{% var %}` capture semantics: non-string captures,
  publication before acceptance, capture ordering
- Changing the static `{{ ... }}` interpolation semantics
- Implicit injection of dynamic values into navigation or URLs
- Descriptors with page side effects — a dynamic value resolves outside the
  browser
- Any new configuration settings

## Acceptance Criteria

- One template with `{% dynamic ... %}` run twice with different values
  produces one cache entry — the second run replays without a model call
  (verified through the cache identity and the absence of a generation
  request)
- A callable dynamic is invoked once per execution: a retry inside the
  settle window and a healed re-run each observe a fresh value (verified
  with an invocation counter)
- A memory dynamic reads the latest published capture at execution time
- A non-string dynamic value reaches the step code with its native type
  (int / float / dict), and a static non-string value renders through
  Jinja stringification
- A reference to an unavailable name fails at render with the loud error
  naming the reference, before any page, cache or LLM involvement
- Dynamic values appear in no LLM request and no log record; the requests
  carry the DYNAMICS block with names and access forms only
- The pre-flight gate rejects a candidate defining `DYNAMICS` without
  reading it; the compliance gate stays coherent with the new block
- `vars` accepting non-string values is a deliberate, user-approved behavior
  change; previously passing string-only calls behave identically
- All existing tests pass unchanged; new coverage follows the project test
  conventions; the compatibility floor is Python 3.10

## Stack

- **Frameworks:** pytest (tests), ruff (lint)
- **Libraries:** jinja2 `>=3.1` (the tag extension mechanism), pydantic v2
  (`PreparedStep` and related models), playwright (unchanged — the channel
  is browser-independent)
- **Infrastructure:** none

## External Dependencies

| Component | Usage file                        | Status  |
|-----------|-----------------------------------|---------|
| jinja2    | `.goga/usages/cooks/jinja.md`     | updated |
| playwright | `.goga/usages/cooks/playwright.md` | existing |
| pydantic  | `.goga/usages/cooks/pydantic.md`  | existing |

Synced usage files are managed by `goga usages sync` — reference them read-only, never create or update them in the task.

## Risks and Constraints

- **Behavior change, user-approved.** Lifting the string-only `vars` rule
  turns previously rejected calls into accepted ones; the compatibility
  guard will flag it. The owner approved the change during task grooming
  (2026-12-09) — the approval must be recorded in the compatibility report.
- **Frozen prompt mirrors.** The generation prompt exists in three copies
  and the compliance prompt in two; all copies change in lockstep with the
  taught DYNAMICS rules, or the gates drift from the generation.
- **Positive-only prompt rules — owner decision.** The prompt sections
  teaching the dynamic channel are written purely positively — no clause
  names a forbidden alternative channel (e.g. never "don't embed the dynamic
  value as a literal"); naming the wrong way teaches it. Confirmed by the
  owner during grooming (2026-12-09).
- **Secret hygiene.** Resolved dynamic values must never be logged or sent
  to providers (log content restrictions); the DYNAMICS block carries names
  and access forms only.
- **Marker safety.** The placeholder mechanism extends the existing
  marker-carrying single render; a rendered sentence colliding with a
  placeholder must stay impossible (opaque unguessable markers).
- **Python 3.10 floor.** The oldest CI interpreter is the compatibility
  floor; every fix is verified there.

## Scope Estimate

Single task, no decomposition. The mechanism is one semantic whole — tag,
addressing, channel, prompts, gates — whose parts carry no independent
value; the scale is comparable to prior single tasks of the project
(new-reworks, step-group-and-step-params).

## Existing Architecture

Affected cells (from `goga schema`):

- `prettyplay/engine/renderer` — the core: the tag family, `PreparedStep`,
  availability checks, both texts of one render
- `prettyplay/engine` — `run_step_code` (the DYNAMICS write),
  `check_step_code` (binding economy), the generator request building, the
  compliance gate inputs
- `prettyplay/llm` — the request rendering of the DYNAMICS block, openai and
  anthropic providers in full parity
- `prettyplay` (root) — the facade `step`/`expect` and the group surface
  (`_validate_vars`), `executor.py` threading the dynamic bindings through
  every path
- `prettyplay/engine/steering` — the dialog's direct `run_step_code` call
  (`steering.py`) threads the DYNAMICS write; its `generate_step_code` request
  carries the DYNAMICS block
- `prettyplay/engine/groups` — the `GroupStepOutcome.vars` trace typing widens
  to any-typed values; the row re-render (`recovery.py`) re-runs the dynamic
  availability check
- Documentation pages under `docs/`

Integration requirements: the `PreparedStep` extension flows renderer →
executor → engine unchanged in direction (acyclic topology); `StepIdentity`
and the cache format do not change — the addressing text simply carries the
tag sources; no new cells — the parameter-tag knowledge stays inside the
renderer cell that already owns it.

## Notes

- The owner's original sketch named the dict `DINAMICS`; the task fixes the
  English spelling `DYNAMICS`.
- Decisions confirmed by the owner during grooming (2026-12-09): values of
  `vars` may be of any type for both reference kinds; a callable is
  re-evaluated on every execution while a non-callable is placed as-is;
  dynamic references read both `vars` and memory; the target example is
  part of the task.
- The strict-mode path is unaffected in its shape: a cache miss still fails
  immediately; the render-time availability check runs before the strict
  miss, as every authoring error does.
