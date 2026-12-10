# Compatibility Report — `dynamic-vars`

Records the compatibility analysis of the `dynamic-vars` change set (the
`{% dynamic %}` runtime value channel and the any-typed `vars` widening) for
the compatibility guard. One dimension is breaking by design and carries the
owner approval below.

## Checklist Results

### API Compatibility
| Question | Answer | Evidence |
|----------|--------|----------|
| Function signature unchanged for existing callers? | **NO** | `render_step(text, step_type, memory, vars=None)`, `run_step_code(code, page, *, action_timeout_ms=None, baseline_timeout_ms=30000, dynamics=None, vars=None, memory=None)`, `step`/`expect`/`execute` keep `vars: dict[str, object] | None = None` — unchanged, names, kinds and defaults preserved. But `generate_step_code`/`check_instruction_compliance` gain `dynamics: list[DynamicBinding]` after `declarations` in both providers as a **required positional-or-keyword parameter (no default)** — the port contract mandated by the plan's Task 4: an existing keyword-only caller that never passes `dynamics` still works only because every in-repo call site was updated to pass it, while a positional caller that passed `snapshot`/`code` in that slot now binds it to `dynamics`, and a downstream `LLMProvider` subclass overriding either method with the old signature raises `TypeError` on the first engine call |
| Return type unchanged? | YES | `render_step` still returns `PreparedStep` (one new field `dynamics`, default `[]`); `run_step_code`/`resolve_dynamics` return dicts; provider methods return the same shapes; `GroupStepOutcome.render()` keeps its exact three-line form |
| Default parameter values preserved? | YES | All new parameters default to `None`/empty; a dynamics-free call renders, requests, executes and addresses byte-identically to the pre-change behavior (pinned by `test_no_dynamics_end_to_end_is_byte_identical` and the byte-identical regression checks of Tasks 3–10) |

### Semantic Compatibility
| Question | Answer | Evidence |
|----------|--------|----------|
| Same arguments produce same behavior? | **NO** | The owner-approved relaxation (below): a `step`/`expect`/`execute` call with a `vars` mapping carrying non-string values — rejected before the change with a loud `PrettyplayError` («invalid vars … every value must be a string») — is now accepted and passed through verbatim. String-only calls behave identically (strings are a subset of `dict[str, object]`) |
| Output format unchanged? | YES | Cache file format, log event names, hook payloads and request text without dynamics are unchanged; the `step_inputs` event keeps its shape (a dynamic name maps to the `"<dynamic>"` string) |
| File paths unchanged? | YES | No module moves; the single new import edge `prettyplay/llm → prettyplay/engine/renderer` adds no user-visible path |
| Error messages and codes unchanged? | YES | Existing error texts untouched; the change only adds new authoring errors (dynamic grammar, availability, cross-source collision) and widens the `invalid vars` message to the mapping-only form |

### Algorithmic Compatibility
| Question | Answer | Evidence |
|----------|--------|----------|
| Manifest-defined algorithm steps preserved? | YES | Render, execution, generation, healing, compliance, recovery and steering keep their step sequences; the change adds the DYNAMICS write (execution step 3) and the render-time availability check (renderer steps 5–10) per the reviewed contracts |
| Execution order unchanged? | YES | request → execute → validate → gate → publish → store, unchanged on every path; the DYNAMICS write lands before the step call inside the same execution |
| Side effects unchanged? | YES | Cache writes, memory publication, hook events and logging keep their points; resolved dynamic values reach none of them (hygiene pinned by the observability tests) |

### Consumer Compatibility
| Question | Answer | Evidence |
|----------|--------|----------|
| Existing tests pass without modification? | YES | Full suite green after the change (1728 passed, 3 skipped); only shape-pinning assertions that pinned the OLD four-field `PreparedStep`, the string-only annotations and the old mirror texts were updated in their tasks — never deleted |
| Usage recipes remain valid? | YES | Every string-only `vars` recipe, capture-tag sentence and static interpolation behaves exactly as documented; the docs pages gained the dynamic-reference sections |
| Downstream consumers unaffected? | YES* | Committed caches replay unchanged (the address of a dynamics-free step is byte-identical); a dynamic template addresses value-independently, so existing cache entries never collide with the new grammar. *Exception: downstream `LLMProvider` subclasses overriding the two widened port methods — see the API row above |

## Verdict

**BREAKING (owner-approved)** — two dimensions fail:

1. Semantic Compatibility / «Same arguments produce same behavior»:
   previously rejected `vars` values (non-string mapping values) become
   accepted — the owner-approved relaxation below.
2. API Compatibility / «Function signature unchanged for existing callers?»:
   the provider port methods `generate_step_code`/`check_instruction_compliance`
   gain the required positional-or-keyword `dynamics` parameter (no default) —
   the port contract of the plan's Task 4. This breaks downstream
   `LLMProvider` subclasses that override either method with the old
   signature (`TypeError: unexpected keyword argument 'dynamics'` on the
   first engine call) and any positional caller into the shifted slot. No
   default was introduced because the parameter is part of the reviewed port
   contract; subclasses must add the parameter to stay conformant.

Every other checkbox is YES.

## Owner Approval

The relaxation is **approved by the owner (2026-12-09)**: the any-typed
`vars` widening proceeds as designed — a `vars` mapping of input names to
values of any type passes the facade validation (mapping-only; the per-value
string check is deleted), a callable value resolves fresh at every execution
of the step's code, and the resolved values never reach a request, a log
record, an event, a failure message or the steering dialog. The
string-only-strict alternative was previously the standing behavior and was
explicitly relaxed by this decision.

## Breaking Change Details

Two breaking dimensions.

First, the facade validation ring loosens. Calls the old
`_validate_vars` rejected at the call — `vars={"otp": fetch_otp, "n": 7}` —
now pass through verbatim and reach the renderer, the executor and the
DYNAMICS channel. This is the intended capability (runtime value resolution
for one-time codes and live totals), not a regression: string-only callers
are a strict subset of the accepted input space and observe no difference.
The compatibility guard flags exactly this class of change — a previously
rejected call becoming accepted — when auditing downstream suites that relied
on the rejection (e.g. tests asserting the old `PrettyplayError`); such tests
pin the old shape and must be updated, not the contract.

Second, the LLM port widens: both provider implementations of
`generate_step_code` and `check_instruction_compliance` declare
`dynamics: list[DynamicBinding]` right after `declarations` — a required
positional-or-keyword parameter with no default, exactly as the plan's
Task 4 contract fixes it. In-repo callers all pass it by keyword, so the
library itself is consistent, but a downstream `LLMProvider` subclass that
overrides either method with the pre-change signature breaks on the first
generation or compliance call, and a positional caller that previously
passed `snapshot` (generate) or `code` (compliance) in that slot now binds
the value to `dynamics`. The migration is mechanical: add the parameter to
the override and forward it.
