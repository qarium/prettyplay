# Design Document: `dynamic-vars`

Topic directory: `.goga/history/2026/dynamic-vars/`
Source of the change set: `arch.md` (the approved architecture plan), materialized into the six
CODEMANIFESTs by the apply stage (working tree, branch `dynamic-vars`).
Base comparison: `git diff HEAD` — HEAD equals `0.0.x`, all contract changes are uncommitted
working-tree modifications.

---

## Contract Changes

### Changed CODEMANIFEST Files

- `prettyplay/engine/renderer/CODEMANIFEST` — new `DynamicBinding` type; `PreparedStep` gains
  any-typed `inputs` and `dynamics: list[DynamicBinding]`; `render_step` gains the
  `{% dynamic %}` grammar (Algorithm 5–10): render-time availability check, the
  `<dynamic:NAME>` instruction placeholder, the verbatim tag in the addressing text,
  first-reach bindings, repeats allowed, valid in `expect`; footer Description rewritten.
- `prettyplay/llm/CODEMANIFEST` — new import edge `DynamicBinding` from
  `prettyplay/engine/renderer`; `generate_step_code` and `check_instruction_compliance` gain
  `dynamics: list[DynamicBinding]` and any-typed `inputs`; INPUTS renders static bindings only;
  new DYNAMICS block after RESULTS (after INPUTS when no declarations); both providers'
  Algorithm step-1 scenario-part lines rewritten identically; footer Description rewritten.
- `prettyplay/engine/CODEMANIFEST` — renderer import extended with `DynamicBinding`; new
  `resolve_dynamics` routine; `run_step_code` gains keyword-only `dynamics`/`vars`/`memory`
  with the per-execution DYNAMICS write; `check_step_code` step 6a (defined-but-unread
  DYNAMICS); `compliance_prompt` practice gains the DYNAMICS input line and read rule;
  generate/regenerate/compliance Algorithm rewrites; observability `name = <dynamic>` rule;
  footer Description rewritten.
- `prettyplay/engine/groups/CODEMANIFEST` — `GroupStepOutcome.vars` widens to
  `dict[str, object]`; row re-render re-runs the availability check; row regeneration carries
  the fresh dynamics; global annotations extended.
- `prettyplay/engine/steering/CODEMANIFEST` — the dialog threads the dynamic channel: guided
  requests carry `dynamics`, the turn execution passes the dynamic inputs, value-hygiene
  Requirement added.
- `prettyplay/CODEMANIFEST` (root) — any-typed `vars` on `PrettyPlay.step/expect`,
  `StepGroup.step/expect`, `StepExecutor.execute`; non-mapping-only validation; the
  dynamic-parameters paragraph; authoring-error enumeration extended; executor replay
  resolves dynamics per execution; footer Description rewritten.

### New Entities

- `DynamicBinding(name: str, source: str)` — `prettyplay/engine/renderer`, `render.py`.
  One dynamic reference reached during one render: `name` (the referenced name), `source`
  (closed set `vars` | `memory`). pydantic v2, kw_only, empty defaults, frozen carrier.
- `resolve_dynamics(bindings, vars, memory) -> values` — `prettyplay/engine`, `execution.py`.
  Resolves the current value of every binding, one call per execution of step code.

### Changed Entities

- `PreparedStep` — `inputs: dict[str, object]`; new `dynamics: list[DynamicBinding]`
  (first-reach order); `instruction` carries `<dynamic:NAME>` placeholders;
  `addressing_text` keeps dynamic tag sources verbatim.
- `render_step` — `vars: dict[str, object] | None`; the `{% dynamic %}` tag family; the
  render-time availability check; static interpolation of any-typed values through Jinja.
- `run_step_code` — keyword-only `dynamics: list[DynamicBinding] | None = None`,
  `vars: dict[str, object] | None = None`, `memory: StepMemory | None = None`; Algorithm
  step 3 writes the resolved values into the module-level `DYNAMICS` dict before the step
  call, per invocation.
- `check_step_code` — Algorithm step 6a: a module-level binding of `DYNAMICS` never loaded is
  a violation.
- `StepGenerator.generate` / `.regenerate` — requests carry `dynamics`; the settle run closure
  carries the dynamic inputs; the inputs observability line and `step_inputs` event render a
  dynamic name as `name = <dynamic>`.
- `check_step_compliance` — passes `dynamics` to the provider port.
- `LLMProvider.generate_step_code` / `.check_instruction_compliance` (and both provider
  implementations) — `dynamics` parameter, static-only INPUTS, DYNAMICS block.
- `GroupStepOutcome` — `vars: dict[str, object]`, never rendered into requests.
- `GroupRecovery.recover` — row step 5 re-runs the availability check, threads the fresh
  dynamics into `regenerate`.
- `StepSteering.steer` — step 4 carries `dynamics`; step 6 executes with the dynamic inputs;
  value-hygiene Requirement.
- `PrettyPlay.step` / `.expect`, `StepGroup.step` / `.expect`, `StepExecutor.execute` —
  `vars: dict[str, object] | None`.

### Deleted Entities

None.

### Usages and Annotations Changes

- `.goga/usages/prompts/step_generation.md` (the `system_prompt` practice) — three additions:
  the DYNAMICS input line, the with-DYNAMICS output-form line, the positive-only read rule.
- `.goga/usages/cooks/jinja.md` — synced by `goga usages sync` (read-only for this task):
  the `{% dynamic %}` section, the any-typed vars notes, the addressing-render bullet.
- Engine `compliance_prompt` inline practice — the DYNAMICS input line and the
  `DYNAMICS["name"]` read rule.
- Cell `.usages/` files updated by the apply stage: `rendering.md` (Dynamic references
  section), `memory.md` (Dynamic reads at execution), `providers.md` (dynamics parity
  paragraph + compliance block list), `generation.md` (DYNAMICS channel section + pre-flight
  extension), `recovery.md` (cycle item 3 rewrite), `steering.md` (bullet rewrite + dynamics
  bullet), `steps.md` (3 rewrites + Dynamic step parameters section).

## Applied Fixes

### Fixed CODEMANIFEST Defects

- **Cross-source dynamic name collision (design review, 2026-12-09).** One name reached
  through both sources in one render (`{% dynamic item %}` + `{% dynamic vars.item %}`)
  previously produced two bindings and a silent last-wins overwrite in
  `resolve_dynamics` (the channel keys by name alone). Owner decision: the loud authoring
  error. Edits: `prettyplay/engine/renderer/CODEMANIFEST` — `render_step` Algorithm steps
  5–6 (same-source repeats allowed; a name reached through both sources is an authoring
  error) and the `PreparedStep.dynamics` property annotation (at most one binding per
  name); `prettyplay/CODEMANIFEST` — the facade authoring-error enumeration gains the
  collision; `prettyplay/engine/renderer/.usages/rendering.md` — the repeat rule scoped
  to the same source plus the collision bullet. The design traces, the `_record`
  algorithm, the Edge Cases and the negative test
  `test_dynamic_same_name_from_two_sources_fails_at_render` updated accordingly.

Validation evidence of the clean state:

- `goga lint` — 13 cells, 0 errors.
- `goga schema` — the single new edge `prettyplay/llm → prettyplay/engine/renderer`
  (`DynamicBinding`, no usages); no cycles; renderer exports `DynamicBinding`; all other
  edges unchanged.
- Consistency audit (four dimensions) — see the checkpoint summaries of the traces below;
  every interface change type-flows correctly and no annotation references dangle.

---

## Entity Interaction and Data Flow

### Interaction Diagram

```
                          authoring surface (values never rendered)
  ┌────────────────────────────────────────────────────────────────────────────┐
  │ PrettyPlay.step/expect(vars: dict[str, object])     StepGroup.step/expect   │
  │   │ _validate_vars: non-mapping → PrettyplayError   (same, + _scope rule)   │
  │   ▼                                                                        │
  │ StepExecutor.execute(vars)                                                 │
  │   │ render_step(text, type, memory, vars) ──► PreparedStep                 │
  │   │      • {% dynamic X %} grammar + availability (render-time)            │
  │   │      • instruction: <dynamic:NAME>     addressing: tag verbatim         │
  │   │      • dynamics: [DynamicBinding(name, source)] first-reach            │
  │   │                                                                        │
  │   ├─ replay hit ──► settle(run_step_code†, cached.code, page, window)       │
  │   ├─ miss, strict ─► IncurableStepError (availability check ran BEFORE)    │
  │   ├─ miss ──► StepGenerator.generate ─┐                                    │
  │   └─ failure ─► StepHealer.heal ───────┤                                   │
  │                                         ▼                                   │
  │                    provider.generate_step_code(…, inputs, declarations,     │
  │                                              dynamics, …)                  │
  │                      • INPUTS block: static bindings only                   │
  │                      • DYNAMICS block: name, source, DYNAMICS["name"]       │
  │                                         │                                   │
  │                    settle(run_step_code†, code, page, window)               │
  │                                         │                                   │
  │   group failure ─► GroupRecovery.recover ─┐                                │
  │       row: render_step(trace.sentence, …, trace.vars) — availability       │
  │       re-runs; fresh.dynamics ─► regenerate                               │
  │                                           │                                │
  │   terminal, interactive ─► StepSteering.steer ─┐                           │
  │       guided request carries dynamics; turn runs run_step_code†            │
  └───────────────────────────────────────────────┼───────────────────────────┘
                                                  ▼
  † run_step_code(code, page, *, dynamics, vars, memory)
        1. exec(code) → namespace {step, DYNAMICS?}
        2. resolve_dynamics(dynamics, vars, memory)   ← per invocation:
        3. namespace["DYNAMICS"] ← values               callable called anew,
        4. page.run(step) inside the worker thread      memory re-read
```

### Data Flows

**Render flow** (`render_step`): the memory snapshot plus `vars` (None — empty) feed one Jinja
environment carrying both marked extensions (`{% var %}` and `{% dynamic %}`). A reached
dynamic tag checks availability against the same snapshot, records a `DynamicBinding` on first
reach, and emits an opaque marker; the post-render pass replaces capture markers (instruction:
removed / addressing: verbatim span) and dynamic markers (instruction: `<dynamic:NAME>` /
addressing: verbatim span). Both texts leave one render. The value never enters either text.

**Execution flow** (every path — cached replay, generation candidate, settle retry, healing
regeneration, recovery row, steering turn): the caller builds a run closure of `run_step_code`
carrying `dynamics` (the render product's), `vars` (`prepared.inputs`) and the test `memory`.
Each invocation — including every settle re-execution, because `settle` re-calls the closure —
compiles the code into a fresh namespace, resolves the current values through
`resolve_dynamics`, writes them into the module-level `DYNAMICS` dict, then runs `step(page)`
inside the driver worker thread. A callable input fires once per invocation; a memory binding
reads the latest published capture.

**Request flow** (generation, regeneration, compliance, guided steering): the render product's
`dynamics` rides the port call. `_request.build_fields_text` / `build_compliance_fields`
filter the INPUTS block to the static bindings (every dynamic name excluded) and render the
DYNAMICS block after RESULTS (after INPUTS when no declarations) — one line per binding:
name, source phrase, access form. Resolved values never appear.

**Observability flow**: the inputs log line and the `step_inputs` event iterate
`prepared.inputs` in order — a dynamic name renders `name = <dynamic>`, a static name keeps
`name = {value!r}`; the event copies static values as-is and maps dynamic names to the
`"<dynamic>"` string.

### Entity Dependencies

- `renderer` imports only `failures` (unchanged leaf).
- `llm` imports `DynamicBinding` from `engine/renderer` — the single new edge; at the Python
  level `prettyplay/engine/renderer/__init__` imports only `.memory`/`.render`/`.validation`
  (which import `failures`, jinja2, pydantic), so the edge terminates at a leaf package and
  no import cycle can form under any entry order (`import prettyplay`, `import
  prettyplay.llm`, `import prettyplay.engine.renderer` — all verified: the parent package
  `prettyplay` always initializes first through the root facade, and `renderer/__init__`
  never re-enters `engine` or `llm`).
- `engine` (`execution.py`) imports `DynamicBinding` and `StepMemory` from `.renderer`
  (extends the existing dependency).
- `groups`, `steering`, root — unchanged edges, widened value types only.
- Initialization order of the change: renderer → llm → engine → groups → steering → root
  (leaves first; matches the plan's implementation order).

---

## Code Stack Trace

### Trace: `render_step` (dynamic references)

#### Chain
1. **Input**: `text` with `{% dynamic X %}` tags, `step_type`, `memory`, any-typed `vars`.
2. Snapshot: `memory.snapshot() ∪ {vars: inputs}` — one dict pair. → checkpoint: the
   availability oracle uses exactly this snapshot — same data as `{{ }}`. **passed**
3. Scanner `_tag_spans(text)` collects verbatim spans of `{% var … %}` and
   `{% dynamic … %}` in source order (raw blocks and comments skipped, quoted strings inside
   tags stepped over — the existing scan discipline parameterized by tag word).
   → checkpoint: spans match what the single-pass Jinja parser reaches. **passed** (the
   existing `_var_tag_spans` discipline already mirrors the lexer; the dynamic tag reuses it)
4. Compile through one environment with `extensions=[_MarkedVarExtension,
   _MarkedDynamicExtension]`, `StrictUndefined`, `autoescape=False`.
   → checkpoint: two extensions, one environment, one render — both texts observe the same
   branch decisions. **passed**
5. A reached dynamic tag parses its grammar in `parse()`: exactly one Jinja identifier,
   optionally under the `vars.` prefix (`name` / `vars.name` token shape); anything else
   (`vars.a.b`, a literal, a filter) → `PrettyplayError` mirroring the capture-tag grammar
   error. → checkpoint: grammar identical to the approved plan. **passed**
6. At reach, `_record` checks availability: `vars`-source → `name in inputs`; `memory`-source
   → `name in snapshot`; a miss raises `PrettyplayError` naming the reference and its source
   (`'vars.otp' is not a call input of this step` / `'item' is not a published capture of
   this test`). A name already recorded from a **different** source raises the loud
   authoring error naming the name and both sources — the runtime channel keys by name
   alone, so the sources must not collide (same-source repeats stay allowed). First reach
   appends `DynamicBinding(name, source)`; repeats emit fresh
   markers but add no duplicate binding. An inactive branch never reaches the tag — no
   check, no binding. → checkpoint: render-time, before any page/cache/LLM involvement;
   first-reach order; same-source repeats allowed; at most one binding per name. **passed**
7. Post-render restore: capture markers → (instruction: removed / addressing: verbatim span);
   dynamic markers → (instruction: `<dynamic:NAME>` / addressing: verbatim span); each marker
   must occur exactly once in the output (the opaque-marker collision guard).
   → checkpoint: the cache address never depends on the value; the marker is
   `dynamic {occurrence} {secrets.token_hex(8)}` — unguessable. **passed**
8. Assertion gate: unchanged (`declarations` only); dynamic references stay valid in `expect`.
   → checkpoint: contract Algorithm 9. **passed**
9. **Output**: `PreparedStep(instruction, addressing_text, inputs=vars as passed,
   declarations, dynamics)` — the callable never invoked here, non-strings keep their types.

#### Checkpoint Summary
- Snapshot parity with `{{ }}`: passed.
- Span/parser agreement: passed (same scanner family).
- One-render two-texts invariant: passed (single environment, single evaluation).
- Marker collision safety: passed (opaque hex markers; count guard per marker).
- Value independence of both texts: passed (placeholder + verbatim span only).

### Trace: `resolve_dynamics`

#### Chain
1. **Input**: `bindings` (first-reach order), `vars` (None — empty), `memory`.
2. Per binding, by source:
   - `vars`: a missing name (defensive, unreachable on executor paths) raises the loud
     `PrettyplayError` naming `'vars.{name}'` — symmetric with the memory branch; otherwise
     `value = vars[name]`; `callable(value)` → `value()` (a `TypeError`/any exception
     from the callable propagates as-is); a non-callable is placed as-is with the native type.
   - `memory`: read `memory.snapshot()[name]` — a string (captures stay strings). A missing
     name (unreachable on executor paths — render checked availability and no publication
     intervenes before the step's own acceptance) raises the loud `PrettyplayError` naming the
     reference — the defensive direct-caller branch.
   → checkpoint: one invocation per execution of step code — the caller (`run_step_code`)
   owns the timing. **passed**
3. **Output**: `dict[str, object]` keyed by name — exactly what the execution writes into
   `DYNAMICS`. No logging, no events, no requests see these values.

#### Checkpoint Summary
- Callable-per-execution semantics: passed (resolution happens inside `run_step_code`, which
  every execution path and every settle retry re-invokes).
- Exception honesty: passed (never swallowed, retried or translated).
- Value hygiene: passed (pure function, no I/O of its own).

### Trace: `run_step_code` (with dynamics)

#### Chain
1. **Input**: `code`, `page`, keyword-only `dynamics`/`vars`/`memory` (all default `None`).
2. `exec(compile(code, "<prettyplay-step>", "exec"), namespace)` on the calling thread —
   `namespace["step"]`, optionally `namespace["DYNAMICS"]` (the code's module-level dict).
   → checkpoint: calling thread, Playwright untouched. **passed**
3. `dynamics` non-empty: `values = resolve_dynamics(dynamics, vars, memory)`; obtain the
   module dict — `namespace.get("DYNAMICS")` when it is a `dict`, else create and bind it
   (the code did not define it); `dict.clear(); dict.update(values)` — create-or-replace.
   → checkpoint: the write lands before the step call; a settle retry re-enters this routine
   with a fresh namespace and fresh values. **passed**
4. Probe head (unchanged) when `action_timeout_ms` is not None.
5. `page.run(target)` — the whole step call inside the driver worker thread; the step
   function reads `DYNAMICS["name"]` at its points of use.
   → checkpoint: the dict is written before `page.run` and only read inside it — no
   concurrent mutation. **passed**
6. **Output**: the step function's return as-is; exceptions propagate as-is.

#### Checkpoint Summary
- `dynamics` empty/None → the execution is byte-identical to today (steps 3 skipped).
- The DYNAMICS write is the sole runtime value channel of step code.

### Trace: `StepExecutor.execute` (replay with dynamics)

#### Chain
1. **Input**: `vars: dict[str, object] | None` from the facade/group (validated: mapping
   only).
2. `render_step` — the availability check runs here, with the other authoring errors, before
   the cache lookup and the strict miss. → checkpoint: contract Algorithm step 2 extension.
   **passed**
3. Identity from `prepared.addressing_text` (dynamic tags verbatim → value-independent
   address). → checkpoint: one cache entry per template across values. **passed**
4. Replay hit: `settle(partial(run_step_code, dynamics=prepared.dynamics or None,
   vars=prepared.inputs or None, memory=self._memory), cached.code, page, window)` — every
   settle re-execution resolves the current values anew. → checkpoint: closure carries the
   dynamic inputs; callable re-invoked per retry; memory reads the latest capture. **passed**
5. **Output**: validated captures publish through `self._memory`; failures route unchanged.

#### Checkpoint Summary
- Strict mode shape unchanged: a miss still fails immediately; the authoring error precedes
  it.

### Trace: `StepGenerator` loops (request + execution)

#### Chain
1. `_request` passes `dynamics=prepared.dynamics` to `provider.generate_step_code` beside
   `inputs=prepared.inputs`, `declarations=prepared.declarations`.
   → checkpoint: port signature (llm CODEMANIFEST) matches the call. **passed**
2. `_timed_settle(code, page, window, prepared, attempt, memory)` logs the observability
   lines (hygiene rendering, below) and runs `settle(self._runner(prepared, memory), code,
   page, window)`.
3. `_runner(prepared, memory)` builds the per-execution closure: keyword-only
   `dynamics`/`vars`/`memory`, plus the probe bounds when `probe_timeout` is configured
   (replacing the constructor-built `self._execute_candidate`, which cannot carry per-step
   dynamics). → checkpoint: probe semantics preserved; closure rebuilt per candidate;
   settle retries re-invoke it. **passed**
4. `check_step_compliance(...)` passes `prepared` — the gate renders the DYNAMICS block from
   `prepared.dynamics` through the port. → checkpoint: gate/request coherence. **passed**

#### Checkpoint Summary
- Observability hygiene: the inputs line and `step_inputs` event render
  `name = <dynamic>` for dynamic names; static names keep today's `name = {value!r}`.
- All three loop bodies (`_generation_loop`, `_healing_loop`, `_funded_regeneration`) thread
  `memory` into `_timed_settle` — already in scope at every call site.

### Trace: providers (`generate_step_code` / `check_instruction_compliance`)

#### Chain
1. **Input**: `inputs: dict[str, object]`, `dynamics: list[DynamicBinding]` (port ABC, both
   implementations, identical signatures).
2. `build_fields_text` / `build_compliance_fields` (shared `_request.py` — parity by
   construction): `dynamic_names = {b.name for b in dynamics}`;
   `static_inputs = {k: v for k, v in inputs.items() if k not in dynamic_names}`.
3. Sections: `STEP TYPE` + `STEP`, `INPUTS` (static only — omitted when empty or
   all-dynamic), `RESULTS` (when declarations), `DYNAMICS` (when dynamics) — immediately
   after RESULTS, after INPUTS when no declarations; in the compliance request before
   ATTEMPT HISTORY. Block line: `- {name} — {source phrase}; read it as DYNAMICS["{name}"]`
   with the source phrase `a call input resolved fresh at every execution` (vars) or
   `a memory capture` (memory).
   → checkpoint: identical text in both providers (one shared builder). **passed**
4. `python-level import`: `from ..engine.renderer import DynamicBinding` in `provider.py`,
   `openai_provider.py`, `anthropic_provider.py`, `_request.py` — the runtime mirror of the
   contract edge. → checkpoint: cycle-safe (see Entity Dependencies). **passed**
5. **Output**: the composed user content; no resolved value appears anywhere in it.

#### Checkpoint Summary
- Parity: passed (shared builders, identical signatures).
- Static-only INPUTS + DYNAMICS placement: passed.

### Trace: `check_step_code` (rule 6a)

#### Chain
1. Parse; existing checks 1–6 unchanged.
2. New 6a: scan `tree.body` (module level only) for `Assign`/`AnnAssign`/`AugAssign` targets
   that are `ast.Name` with id `DYNAMICS` — `defined`; collect `ast.Name` Load ids anywhere —
   `loaded`. `defined and "DYNAMICS" not in loaded` → violation. A load bound nowhere is
   already covered by the flat name-resolution rule of step 7; a candidate that neither
   defines nor reads `DYNAMICS` is judged by the compliance gate alone.
   → checkpoint: one-directional exactly as the plan approved. **passed**
3. **Output**: the violation text
   `preflight violation: the module defines DYNAMICS but never reads it — remove the dict or read it as DYNAMICS["name"]`,
   or `None`.

### Trace: `GroupRecovery.recover` (row with dynamics)

#### Chain
1. Row step: `render_step(trace.sentence, trace.step_type, memory, trace.vars)` — any-typed
   `vars` recorded verbatim at the original call; the availability check re-runs against the
   current memory; a `PrettyplayError` from an unpublished capture surfaces as that step's
   loud failure (never silently skipped). → checkpoint: contract Algorithm step 5. **passed**
2. `fresh.dynamics` threads into `generator.regenerate` with the fresh identity; every
   candidate execution resolves values inside `run_step_code` (the `_runner` closure of the
   healing loop). → checkpoint: identical channel as every generation path. **passed**
3. `GroupStepOutcome.vars` carries the original any-typed bindings; `render()` outputs
   instruction/outcome/URL only — callables never render. → checkpoint: trace typing.
   **passed**

### Trace: `StepSteering.steer` (dialog with dynamics)

#### Chain
1. Guided request: `dynamics=prepared.dynamics` beside inputs/declarations (step 4).
2. Turn execution (step 6): `run_step_code(code, page, dynamics=prepared.dynamics or None,
   vars=prepared.inputs or None, memory=memory)` — the current values resolve before the
   step call; the settle window never re-arms (unchanged).
3. The banner carries `prepared.instruction` — a dynamic position shows `<dynamic:NAME>`;
   a resolved value is never shown, logged or sent. → checkpoint: value-hygiene Requirement.
   **passed**

### Trace: facade validation (`_validate_vars`)

#### Chain
1. `vars` non-None: `isinstance(vars, dict)` else the loud `PrettyplayError` naming the
   parameter, the received value and the allowed form (`a mapping of input names to values,
   keyword-only`). The per-value string check is deleted.
2. Values of any type pass through untouched — a callable is never invoked by the facade;
   dynamic references resolve it at every execution.
   → checkpoint: previously passing string-only calls behave identically (strings are a
   subset); the owner-approved behavior change is the relaxation itself. **passed**

---

## Algorithm Design

### `DynamicExtension` / `_MarkedDynamicExtension` (render.py)

**Responsibility**: the `{% dynamic X %}` half of the one tag family — grammar, reach-time
availability, binding recording, marker emission.

**Algorithm:**
```
parse(parser):
  expect token "name:dynamic"
  read the token stream up to the block end:
    shape A: NAME                          → source = memory, name = NAME
    shape B: NAME 'vars' + '.' + NAME      → source = vars,   name = NAME
    any other shape → PrettyplayError (grammar, mirrors the capture-tag wording)
  bind the verbatim span from the pre-collected span queue (parse order = source order)
  emit Output(call _record(name, source, span))

_record(name, source, span):                     # reach time, render thread
  IF source = vars  AND name NOT IN vars_inputs:   → PrettyplayError naming 'vars.{name}'
  IF source = memory AND name NOT IN memory_snapshot: → PrettyplayError naming '{name}'
  IF name recorded with a DIFFERENT source:        → PrettyplayError naming the name and both
                                                     sources (the channel keys by name alone)
  IF (name, source) not recorded: bindings.append(DynamicBinding(name, source))
  marker = "dynamic {occurrence} {secrets.token_hex(8)}"
  markers[marker] = (name, span)
  return marker
```

**Errors:**
- `PrettyplayError` (grammar / unavailable) → propagates out of `template.render`, re-raised
  by `render_step` as-is (the `except PrettyplayError: raise` arm) — before any page, cache
  or LLM involvement.

**Edge Cases:**
- Repeated reference to one name (same source): allowed — new marker per reach, one binding.
- One name reached through both sources (`{% dynamic item %}` and `{% dynamic vars.item %}`
  in one render, both available): the loud authoring error naming the name and both sources —
  the DYNAMICS channel keys by name alone; review fix 2026-12-09, variant A.
- `{% dynamic vars %}` (lone `vars`): parses as memory-source name `vars`; memory can never
  hold it (the capture name `vars` is reserved) → the loud unavailable error naming the
  reference and its source.
- Tag inside `{% raw %}` or a comment: never reached — literal data in both texts, no
  binding, no check.
- Tag in an inactive branch: no reach, no binding, no check (symmetric to declarations).

### `render_step` (changed)

**Responsibility**: one render producing both texts plus the binding list.

**Algorithm:**
```
snapshot = memory.snapshot(); inputs = dict(vars) if vars else {}
environment = Environment(StrictUndefined, autoescape=False,
                          extensions=[_MarkedVarExtension, _MarkedDynamicExtension])
var_ext.spans, dynamic_ext.spans = _tag_spans(text)          # both queues, source order
dynamic_ext.vars_inputs = inputs; dynamic_ext.memory_snapshot = snapshot
output = environment.from_string(text).render(snapshot, vars=inputs)
instruction, addressing = _restore_tag_sources(output, var_ext.markers)
instruction, addressing = _restore_dynamic_sources(output, dynamic_ext.markers,
                                                   instruction, addressing)
declarations = var_ext.declarations; dynamics = dynamic_ext.bindings
IF step_type = assertion AND declarations: authoring error (unchanged)
return PreparedStep(instruction, addressing, inputs, declarations, dynamics)
```

**Errors:** unchanged family — malformed template, capture grammar/reserved/duplicate,
unavailable `{{ }}` name, assertion-with-declarations; plus the dynamic grammar and
availability errors.

**Edge Cases:** static `{{ vars.x }}` with a non-string value stringifies through Jinja
(float `199.95` → `"199.95"`) — no code change; a callable value referenced only statically
embeds its `str()` form (the author's footgun, documented); an authored literal
`<dynamic:item>` in the sentence coexisting with a real tag renders both placeholder
occurrences in the instruction — the addressing text keeps them unambiguous (one is the
verbatim tag).

### `resolve_dynamics` (new, execution.py)

**Algorithm:**
```
snapshot = memory.snapshot() if memory is not None else {}
values = {}
FOR binding IN bindings (first-reach order):
  IF binding.source = vars:
      IF vars is None OR binding.name NOT IN vars:  → loud PrettyplayError naming
                                                       'vars.{name}' (defensive)
      value = vars[binding.name]
      values[name] = value() if callable(value) else value
  ELSE:
      values[name] = snapshot[binding.name]      # a string; missing → loud error
return values
```

**Errors:** a callable's exception propagates as-is; a missing memory name (defensive,
unreachable on executor paths) raises the loud `PrettyplayError` naming the reference; a
missing vars name (defensive, unreachable on executor paths) raises the loud
`PrettyplayError` naming `'vars.{name}'` — symmetric with the memory branch
(review fix 2026-12-09).

**Edge Cases:** `vars` None — empty; a callable returning another callable — placed as-is
(never invoked recursively); non-string non-callable values keep their native types.

### `run_step_code` (changed)

**Algorithm:**
```
namespace = {}; exec(compile(code), namespace)
step_fn = namespace["step"]
IF dynamics:
    values = resolve_dynamics(dynamics, vars, memory)
    module_dict = namespace.get("DYNAMICS")
    IF not isinstance(module_dict, dict):
        module_dict = {}; namespace["DYNAMICS"] = module_dict
    module_dict.clear(); module_dict.update(values)
IF action_timeout_ms is not None: wrap step_fn with the probe head (unchanged)
return page.run(target)
```

**Errors / Edge Cases:** see the trace. The written values are never logged. Without
`dynamics` the routine is byte-identical to today.

### `check_step_code` step 6a (changed)

See the trace. One-directional by design: defined-but-unread is dead weight; read-but-
undefined is already the step-7 name-resolution violation.

### `StepGenerator` (changed)

- `_request(...)` → `provider.generate_step_code(..., inputs=prepared.inputs,
  declarations=prepared.declarations, dynamics=prepared.dynamics, ...)`.
- `_runner(prepared, memory)` replaces `self._execute_candidate`: builds
  `partial(run_step_code, dynamics=prepared.dynamics or None, vars=prepared.inputs or None,
  memory=memory)` and adds the probe bounds when configured.
- `_timed_settle(code, page, window, prepared, attempt, memory)`: hygiene rendering then
  `settle(self._runner(prepared, memory), code, page, window)`.
- Hygiene: `dynamic_names = {b.name for b in prepared.dynamics}`; the line renders each
  binding of `prepared.inputs` in order — `name = <dynamic>` for dynamic names,
  `name = {value!r}` otherwise; the event's `inputs` mapping copies static values and maps
  dynamic names to `"<dynamic>"`. Fires under the unchanged `if prepared.inputs:`.
- `SYSTEM_PROMPT` (frozen mirror) gains the three practice additions, byte-identical.

### `check_step_compliance` (changed)

Passes `dynamics=prepared.dynamics` to `provider.check_instruction_compliance`; the
`COMPLIANCE_PROMPT` mirror gains the DYNAMICS input line and the read rule, byte-identical
with the engine CODEMANIFEST `compliance_prompt` practice.

### `LLMProvider` + both providers + `_request.py` (changed)

- Signatures: `dynamics: list[DynamicBinding]` after `declarations`; `inputs:
  dict[str, object]`.
- `build_fields_text` / `build_compliance_fields`: static-only INPUTS filtering +
  `_format_dynamics` block (exact line form in the trace).
- `_format_inputs` widens to `dict[str, object]` (line form `f"{name} = {value}"` — the
  stringified form).
- Import `DynamicBinding` from `..engine.renderer` (cycle-safe, verified).

### `StepExecutor` (changed)

- `vars: dict[str, object] | None` (annotation + docstring).
- Replay: `settle(partial(run_step_code, dynamics=..., vars=..., memory=self._memory),
  cached.code, page, window)` (`functools.partial` import).
- `_append_group_trace` unchanged in code — `vars=prepared.inputs` now any-typed by the
  widened models.

### `GroupStepOutcome` (changed)

`vars: dict[str, object] = {}`; `render()` untouched (vars never render).

### Facade / group surface (changed)

`scenario.py` and `groups.py`: signature widenings + docstring rewrites;
`_validate_vars` keeps only the mapping check with the widened message.

### `StepSteering` (changed)

Request carries `dynamics`; turn execution passes the dynamic inputs; the `SYSTEM_PROMPT`
mirror gains the three practice additions.

---

## Cross-cutting Concerns

- **Error handling**: dynamic authoring errors (grammar, availability) are
  `PrettyplayError`s of the existing loud family — raised at render, before the cache lookup
  and the strict miss; callable exceptions propagate as-is through `run_step_code` into the
  existing classify/heal/recover/steer routing; `resolve_dynamics` never swallows or
  translates.
- **Logging / value hygiene**: resolved dynamic values never reach a log record, an event, a
  request or a failure message. The request surfaces carry names, sources and access forms
  only (the DYNAMICS block); the inputs line and `step_inputs` event render
  `name = <dynamic>`. `step_captured` and all other records are untouched (captures are
  observed page strings, not dynamic values).
- **Validation**: render-time availability (vars membership / published capture); the
  non-mapping `vars` facade check; the result contract unchanged (`validate_step_result`
  reads declarations only — dynamics take no part in result validation); pre-flight rule 6a.
- **Caching**: the addressing text keeps the dynamic tag source verbatim — one cache entry
  per template across values; `StepIdentity`, the cache format and the strict-miss shape are
  untouched; replay resolves values per execution.
- **Concurrency**: the DYNAMICS write happens on the calling thread before `page.run` and is
  only read inside the worker thread — no concurrent mutation; each execution compiles a
  fresh namespace, so retries and healed re-runs observe fresh values by construction.

---

## Usages Analysis

### `conventions` (`.goga/usages/conventions.md`)
- **What it provides**: Python 3.10 floor, relative intra-package imports, pydantic v2
  kw_only models with empty defaults, logging discipline, test conventions.
- **Where used**: every changed file; `DynamicBinding`, `PreparedStep` and
  `GroupStepOutcome` field additions follow kw_only + empty defaults.
- **Why chosen**: mandatory base practice of every CODEMANIFEST.
- **How exactly**: pydantic `ConfigDict(kw_only=True, frozen=True)`; relative imports
  (`from .renderer import DynamicBinding` in engine; `from ..engine.renderer import
  DynamicBinding` in llm); tests mirror the source tree.

### `jinja` (`.goga/usages/cooks/jinja.md` — synced, read-only)
- **What it provides**: the extension mechanism, StrictUndefined policy, namespaces, the
  addressing render, and now the `{% dynamic %}` tag semantics.
- **Where used**: `render.py` (the extension family, the scanner, the restore pass).
- **Why chosen**: the tag machinery must extend the existing marker-carrying single render.
- **How exactly**: one `Environment` with both marked extensions; the availability check at
  tag reach; opaque markers restored into placeholder / verbatim span.

### `system_prompt` (`.goga/usages/prompts/step_generation.md`)
- **What it provides**: the generation system prompt — the single source.
- **Where used**: `generator.SYSTEM_PROMPT`, `steering.SYSTEM_PROMPT` (frozen mirrors).
- **Why chosen / how**: already carries the three DYNAMICS additions; the mirrors copy it
  byte-identically (lockstep rule).

### `compliance_prompt` (engine CODEMANIFEST inline practice)
- **What it provides**: the verdict system prompt.
- **Where used**: `compliance.COMPLIANCE_PROMPT` (frozen mirror).
- **How**: the mirror copies the two DYNAMICS lines byte-identically.

### `taxonomy`, `memory`, `validation`, `rendering`, `generation`, `healing`, `recovery`, `group_framing`, `addressing`, `hooks`
- Unchanged imported/declared practices of the affected cells; every one is still referenced
  by at least one annotation of its cell (lint-verified). The imported usages create the
  traceable cross-cell links documented in the traces above (e.g. `rendering` drives the row
  re-render patterns; `generation` documents the DYNAMICS channel for engine consumers).

---

## `.usages/` Update

Applied by the apply stage from the approved plan; verified consistent with the CODEMANIFESTs
during this design (every described API matches the changed signatures; no outdated
descriptions remain). Status per file:

- `prettyplay/engine/renderer/.usages/rendering.md` — current (new "Dynamic references"
  section matches `render_step` Algorithm 5–10 and the `DynamicBinding` shape; the Authoring
  errors list carries the three dynamic error kinds — grammar, availability, the cross-source
  name collision; review fix 2026-12-09).
- `prettyplay/engine/renderer/.usages/memory.md` — current ("Dynamic reads at execution"
  matches `resolve_dynamics` memory semantics).
- `prettyplay/engine/renderer/.usages/validation.md` — untouched by design (result contract
  unchanged).
- `prettyplay/llm/.usages/providers.md` — current (dynamics parity paragraph and the
  compliance block list match the builders' behavior).
- `prettyplay/engine/.usages/generation.md` — current (DYNAMICS channel section + pre-flight
  extension match the generator and pre-flight designs).
- `prettyplay/engine/.usages/healing.md` — untouched by design (no INPUTS/RESULTS
  enumerations).
- `prettyplay/engine/groups/.usages/recovery.md` — current (cycle item 3 matches the row
  design).
- `prettyplay/engine/steering/.usages/steering.md` — current (both bullets match the dialog
  design).
- `prettyplay/.usages/steps.md` — current (the authoring section matches the facade surface);
  `lifecycle.md` untouched.

No new `.usages/` files: the dynamics content belongs to the existing functional domains.

---

## Test Stack Trace

### General Setup

- Python 3.10+ venv (per the global requirement, the project venv lives outside the
  repository, under `/opt/project`); `pytest tests/ -x`, `ruff check prettyplay/`.
- Fake `PageFacade` double with a `run(fn)` that calls `fn(sync_page_double)` inline (the
  existing engine test discipline); fake provider doubles recording the composed request
  text; `StepMemory()` fixtures publish strings directly; `caplog` at INFO with the
  `prettyplay` logger for event assertions.

### Source File Registry

`prettyplay/engine/renderer/render.py`, `prettyplay/engine/renderer/__init__.py`,
`prettyplay/engine/execution.py`, `prettyplay/engine/__init__.py`,
`prettyplay/engine/preflight.py`,
`prettyplay/engine/generator.py`, `prettyplay/engine/compliance.py`,
`prettyplay/engine/groups/outcome.py`, `prettyplay/engine/groups/recovery.py`,
`prettyplay/engine/steering/steering.py`, `prettyplay/executor.py`,
`prettyplay/scenario.py`, `prettyplay/groups.py`, `prettyplay/llm/provider.py`,
`prettyplay/llm/openai_provider.py`, `prettyplay/llm/anthropic_provider.py`,
`prettyplay/llm/_request.py`.

---

### Positive Tests

#### `test_dynamic_reference_renders_placeholder_and_verbatim_tag`

**Setup**: `StepMemory` with `publish({"item": "Book"})`; no vars.
**Input**: `render_step("open the item named {% dynamic item %}", "action", memory, None)`.
**Trace**:
```
render_step(text, "action", memory, None)
  → snapshot {"item": "Book"}; inputs {}
  → scanner collects the span "{% dynamic item %}"
  → tag reached: memory-source "item" ∈ snapshot ✓; binding appended; marker emitted
  → restore: instruction ← placeholder; addressing ← span
```
**Assertions**: `prepared.instruction == "open the item named <dynamic:item>"`;
`prepared.addressing_text == "open the item named {% dynamic item %}"`;
`prepared.dynamics == [DynamicBinding(name="item", source="memory")]`.
**Sufficiency**: pins the core render contract — the value-independent instruction
placeholder and the verbatim addressing tag (one cache entry across values).

#### `test_dynamic_bindings_recorded_in_first_reach_order_with_dedup`

**Setup**: memory publishes `{"item": "Book"}`; `vars={"otp": fetch_otp, "total": 199.95}`.
**Input**: `"enter {% dynamic vars.otp %} for {% dynamic item %} then {% dynamic vars.otp %}"`.
**Trace**: three reaches — `otp` (vars), `item` (memory), `otp` again (new marker, no new
binding).
**Assertions**: `[(b.name, b.source) for b in prepared.dynamics] == [("otp", "vars"),
("item", "memory")]`; the instruction carries three placeholders (two `<dynamic:otp>`).
**Sufficiency**: first-reach order + repeat tolerance — the DYNAMICS block renders one line
per name.

#### `test_dynamic_reference_valid_in_assertion`

**Setup**: `vars={"total": 199.95}`.
**Input**: `render_step("the total shows {% dynamic vars.total %}", "assertion", memory, vars)`.
**Trace**: reach → vars-source membership ✓ → placeholder; the assertion gate inspects
`declarations` only (empty) → no error.
**Assertions**: no raise; `prepared.dynamics` has one vars binding.
**Sufficiency**: a read is not a capture — assertions accept dynamic references.

#### `test_static_non_string_interpolation_stringifies`

**Setup**: `vars={"total": 199.95}`.
**Input**: `render_step("the total shows {{ vars.total }}", "assertion", memory, vars)`.
**Trace**: ordinary Jinja interpolation of the float.
**Assertions**: `prepared.instruction == "the total shows 199.95"`;
`prepared.addressing_text == "the total shows 199.95"`.
**Sufficiency**: the any-typed widening keeps static semantics byte-identical through Jinja.

#### `test_render_never_invokes_callable_inputs`

**Setup**: `calls: list[int] = []; probe = lambda: calls.append(1) or "111"`;
`vars={"otp": probe}`.
**Input**: `render_step("enter {% dynamic vars.otp %} and see {{ vars.otp }}", "action",
memory, vars)` — one dynamic reference and one static interpolation of the same callable
value.
**Trace**: the dynamic tag checks membership (`otp in inputs` ✓), records the binding,
emits the placeholder; the static `{{ vars.otp }}` interpolates the stringified
`str(probe)` form through Jinja; neither branch invokes the callable.
**Assertions**: `calls == []` after the render;
`prepared.dynamics == [DynamicBinding(name="otp", source="vars")]`; the instruction
carries `<dynamic:otp>` and the `str(probe)` text, never `"111"`.
**Sufficiency**: pins the single invocation point — `resolve_dynamics` at execution;
a renderer that (wrongly) calls a callable input is caught by the counter
(review fix 2026-12-09).

#### `test_facade_accepts_any_typed_vars`

**Setup**: `PrettyPlay` double with a recording executor; a call-local sentinel callable.
**Input**: `web.step("fill the code {% dynamic vars.otp %}", vars={"otp": sentinel, "n": 7})`.
**Trace**: `_validate_vars` — mapping ✓, no value checks → `execute(..., vars=...)` receives
the mapping untouched.
**Assertions**: the executor saw `vars["otp"] is sentinel` and `vars["n"] == 7`; no raise.
**Sufficiency**: the owner-approved relaxation — previously rejected calls now pass through
verbatim (the callable never invoked by the facade).

#### `test_run_step_code_writes_resolved_values_before_the_step_call`

**Setup**: fake `PageFacade`; `memory.publish({"item": "Book"})`; code
`DYNAMICS = {"item": "stale", "junk": "leftover"}\ndef step(page):\n    return {"seen": DYNAMICS["item"], "residue": "junk" in DYNAMICS}`;
bindings `[DynamicBinding("item", "memory")]`.
**Input**: `run_step_code(code, page, dynamics=bindings, vars=None, memory=memory)`.
**Trace**: exec → namespace holds the pre-seeded `DYNAMICS` and `step`; resolve →
`{"item": "Book"}`; clear+update replaces the whole content; `page.run(step)` → the
function reads the written dict.
**Assertions**: the return is `{"seen": "Book", "residue": False}` — the stale value is
gone (update) and the unmentioned key too (clear): replace, not merge.
**Sufficiency**: the DYNAMICS write lands before the call with create-or-replace semantics
— the only test distinguishing replace from merge (review fix 2026-12-09).

#### `test_callable_dynamic_fires_once_per_execution`

**Setup**: fake page; a counter closure `make = lambda: values.pop(0) if values else "x"`;
code reading `DYNAMICS["otp"]` once; a `SettleWindow` whose pollable failure forces exactly
one settle retry — simpler: call `run_step_code` twice through one closure and assert the
counter.
**Input**: two invocations of `partial(run_step_code, dynamics=[otp_binding],
vars={"otp": counter}, memory=memory)` with the same code.
**Trace**: invocation 1 resolves `counter()` → `values[0]`; invocation 2 (the settle retry
shape) resolves anew → `values[1]`.
**Assertions**: counter fired twice; each execution's observed value matches the respective
sample.
**Sufficiency**: per-execution freshness — the acceptance-criteria invocation-counter check.

#### `test_memory_dynamic_reads_latest_published_capture`

**Setup**: memory; code returning `DYNAMICS["item"]`.
**Input**: execute (capture `"Book"`); `memory.publish({"item": "Tome"})`; execute again.
**Trace**: second `resolve_dynamics` snapshots the memory anew.
**Assertions**: first return `"Book"`, second `"Tome"`.
**Sufficiency**: a republished capture is what a subsequent execution observes.

#### `test_non_string_dynamic_keeps_native_type`

**Setup**: `vars={"total": 199.95}`; code `return {"t": type(DYNAMICS["total"]).__name__}`.
**Input**: execution with the vars binding.
**Assertions**: `result["t"] == "float"`.
**Sufficiency**: an int stays an int, a float stays a float — no stringification on the
dynamic channel.

#### `test_one_cache_entry_across_different_values`

**Setup**: engine-level integration with a fake provider counting `generate_step_code`
calls and a real `StepCache` in `tmp_path`.
**Input**: `web.step("enter {% dynamic vars.otp %}", vars={"otp": "111"})` then the same
template with `vars={"otp": "222"}`.
**Trace**: render 1 == render 2 addressing text (tag verbatim) → one identity → run 2 loads
the cached step.
**Assertions**: one provider call total; the cache directory holds one step file; run 2's
executed code is the cached code.
**Sufficiency**: the headline acceptance criterion — replay without a model call.

#### `test_generation_request_carries_dynamics_and_static_inputs_only`

**Setup**: fake provider recording the composed user content;
`PreparedStep(instruction="code <dynamic:otp>", inputs={"otp": "s3cret", "mode": "fast"},
declarations=[], dynamics=[DynamicBinding("otp", "vars")])`.
**Input**: `generator._request(...)` (or the provider method directly).
**Trace**: `build_fields_text` filters `otp` out of INPUTS; renders the DYNAMICS block.
**Assertions**: the text contains `INPUTS:\nmode = fast` and not `s3cret`; contains
`DYNAMICS:` with the `otp` line naming `a call input resolved fresh at every execution` and
`DYNAMICS["otp"]`; block order STEP → INPUTS → DYNAMICS.
**Sufficiency**: request hygiene — names and access forms, never values.

#### `test_compliance_request_carries_dynamics_block`

**Setup**: fake provider; `prepared` with declarations and dynamics.
**Input**: `check_step_compliance(config_with_gate, provider, prepared, "action", code, [], "reg")`.
**Trace**: port call receives `dynamics=prepared.dynamics`; the builder places DYNAMICS
after RESULTS and before ATTEMPT HISTORY.
**Assertions**: the recorded text block order — INSTRUCTIONS, STEP TYPE+STEP, INPUTS,
RESULTS, DYNAMICS, PAGE STRUCTURE, CODE.
**Sufficiency**: gate coherence with the generation request.

#### `test_provider_dynamics_block_parity`

**Setup**: identical inputs to both providers (fake SDK clients capturing the user text).
**Input**: `generate_step_code(...)` on `OpenAIProvider` and `AnthropicProvider`.
**Assertions**: the user-content text parts are byte-identical (both use the shared
builders).
**Sufficiency**: the parity requirement, enforced as a test.

#### `test_replay_closure_carries_dynamics`

**Setup**: executor with real cache holding a step whose code reads `DYNAMICS["otp"]`;
`vars={"otp": "111"}`; the sentence carries `{% dynamic vars.otp %}`.
**Input**: `executor.execute(...)` twice with different otp values.
**Trace**: replay builds the partial closure; each execution resolves the current value.
**Assertions**: both replays succeed with their own value; no provider call; the executor's
`step_inputs`-family records never contain `"111"` (see the hygiene test).
**Sufficiency**: the executor-side threading of the channel into cached replay.

#### `test_inputs_line_renders_dynamic_marker`

**Setup**: generator with `prepared.inputs = {"mode": "fast", "otp": "s3cret"}`,
`dynamics=[otp]`; `caplog` at INFO on `prettyplay`.
**Input**: `_timed_settle(...)` runs.
**Assertions**: the `inputs:` line is exactly `mode = 'fast', otp = <dynamic>` (inputs
order — the setup inserts mode first); the `step_inputs` event's `inputs` is
`{"mode": "fast", "otp": "<dynamic>"}`; the
string `s3cret` appears in neither record.
**Sufficiency**: observability hygiene — the resolved value never appears.

#### `test_row_regeneration_carries_dynamics`

**Setup**: recovery with a fake generator recording `prepared`; a trace whose sentence
carries `{% dynamic item %}` and memory holding `item`.
**Input**: a recoverable diagnosis reaches the row step.
**Trace**: `render_step(trace.sentence, ..., memory, trace.vars)` → fresh render with
bindings → `regenerate(prepared=fresh, ...)`.
**Assertions**: the recorded `prepared.dynamics` equals the fresh render's bindings; the
fresh identity derives from the fresh addressing text.
**Sufficiency**: the group recovery threads the dynamic channel exactly as generation does.

#### `test_steering_turn_resolves_dynamics`

**Setup**: steering with scripted stdin (`guidance\ny\nquit`), fake provider returning code
that reads `DYNAMICS["otp"]`, `vars={"otp": "111"}`, memory.
**Input**: `steering.steer(failure, identity, prepared_with_dynamics, ...)`.
**Trace**: guided request carries `dynamics`; the approved turn executes
`run_step_code(..., dynamics=..., vars=..., memory=...)`.
**Assertions**: the turn succeeds; the recorded request text contains the DYNAMICS block and
not `"111"`; the banner shows `<dynamic:otp>`.
**Sufficiency**: the dialog's own execution and request surfaces.

---

### Negative Tests

#### `test_dynamic_reference_to_absent_vars_entry_fails_at_render`

**Setup**: empty vars; no memory.
**Input**: `render_step("enter {% dynamic vars.otp %}", "action", memory, None)`.
**Trace**: reach → vars-source membership check fails → `PrettyplayError`.
**Assertions**: the message names `'vars.otp'` and the call-input source; raised before any
cache access (no cache object involved at all in the render-level call).
**Sufficiency**: the loud availability error — symmetric to `StrictUndefined`.

#### `test_dynamic_reference_to_unpublished_capture_fails_at_render`

**Setup**: empty memory.
**Input**: `render_step("open {% dynamic item %}", "action", memory, None)`.
**Assertions**: `PrettyplayError` naming `'item'` and the memory source.
**Sufficiency**: the memory half of the availability rule.

#### `test_strict_mode_availability_precedes_the_strict_miss`

**Setup**: strict executor with an empty cache; the unavailable dynamic sentence.
**Input**: `execute(...)`.
**Trace**: `render_step` raises before the cache load and the strict raise.
**Assertions**: `PrettyplayError` (not `IncurableStepError`); the strict-miss reason never
fires.
**Sufficiency**: the ordering guarantee of the root contract (authoring errors first).

#### `test_non_mapping_vars_fails_loudly`

**Setup**: facade double.
**Input**: `web.step("x {{ vars.a }}", vars=["not", "a", "mapping"])`.
**Assertions**: `PrettyplayError` naming the parameter, the received value and the allowed
form; the executor is never reached.
**Sufficiency**: the surviving validation ring of the relaxation.

#### `test_preflight_rejects_dynamics_defined_not_read`

**Setup**: candidate `DYNAMICS = {}\ndef step(page):\n    page.locator("#x").click()`.
**Input**: `check_step_code(code)`.
**Assertions**: the violation names `DYNAMICS`; outcome preflight blocked in the loop (the
candidate never executes).
**Sufficiency**: rule 6a — the dead-weight channel definition.

#### `test_preflight_allows_dynamics_defined_and_read`

**Input**: the same code plus a `DYNAMICS["otp"]` read.
**Assertions**: `check_step_code` returns `None` (other rules satisfied).
**Sufficiency**: the rule is one-directional — legitimate use passes.

#### `test_preflight_read_without_definition_stays_the_name_rule`

**Input**: code reading `DYNAMICS["x"]` with no module-level definition.
**Assertions**: the existing undefined-name violation fires (step 7), not 6a.
**Sufficiency**: no double-jeopardy drift between the two rules.

#### `test_dynamic_tag_grammar_rejects_non_identifier`

**Input**: `{% dynamic vars.otp.extra %}` and `{% dynamic "otp" %}`.
**Assertions**: `PrettyplayError` of the capture-tag grammar family naming the expected
form.
**Sufficiency**: the tag grammar mirrors the capture tag.

#### `test_dynamic_same_name_from_two_sources_fails_at_render`

**Setup**: `StepMemory` with `publish({"item": "Book"})`; `vars={"item": "token"}` — both
namespaces hold `item`.
**Input**: `render_step("open {% dynamic item %} then type {% dynamic vars.item %}", "action", memory, vars)`.
**Trace**: first reach — memory-source `item` available → binding appended; second reach —
vars-source `item` available, but the name is already recorded from memory → the loud
authoring error naming `item` and both sources; raised inside `template.render`, re-raised
by the `except PrettyplayError: raise` arm.
**Assertions**: `PrettyplayError` naming `'item'` and both sources (memory and vars); no
`PreparedStep` produced; nothing cached (render-level call, no cache object involved).
**Sufficiency**: pins the cross-source collision rule — the DYNAMICS channel keys by name
alone, so a silent last-wins overwrite must stay impossible (review fix 2026-12-09).

#### `test_callable_exception_propagates_as_is`

**Setup**: a callable raising `RuntimeError("boom")`; bindings referencing it.
**Input**: `run_step_code(...)` with the dynamics.
**Assertions**: `RuntimeError("boom")` propagates unchanged (no wrapping, no translation).
**Sufficiency**: the honesty requirement of `resolve_dynamics`.

#### `test_lone_vars_dynamic_name_is_the_unavailable_memory_error`

**Setup**: empty memory; `vars={"x": 1}` (unused by the sentence).
**Input**: `render_step("read {% dynamic vars %}", "action", memory, vars)`.
**Trace**: grammar shape A — name `vars`, source memory; the membership check
`"vars" in snapshot` misses (the capture name `vars` is reserved, memory can never hold
it) → the availability error, not a grammar error.
**Assertions**: `PrettyplayError` of the unavailable-family text naming `vars` and the
memory source; not the capture-tag grammar message.
**Sufficiency**: pins that a lone `vars` parses as a memory-source reference and fails on
availability — a later grammar "fix" rejecting the bare name must not silently change the
error family (review fix 2026-12-09).

---

### Edge Case Tests

#### `test_inactive_branch_contributes_no_binding`

**Input**: `"{% if false %}{% dynamic vars.otp %}{% endif %}done"` with `vars={"otp": 1}`.
**Assertions**: `prepared.dynamics == []`; the instruction is `"done"`; the addressing text
carries no tag.
**Sufficiency**: branch symmetry with declarations; the one-render invariant.

#### `test_raw_block_keeps_dynamic_tag_literal`

**Input**: `"{% raw %}{% dynamic vars.otp %}{% endraw %}"`.
**Assertions**: both texts carry the literal tag text; no bindings; no availability check
(the absent otp never errors).
**Sufficiency**: the scanner/parser agreement over raw blocks.

#### `test_no_dynamics_execution_is_byte_identical`

**Setup**: existing `run_step_code` tests (fake page, plain code).
**Input**: `run_step_code(code, page)` — no keyword arguments.
**Assertions**: all pre-existing execution tests pass unchanged (regression net).
**Sufficiency**: the None-defaults contract.

#### `test_dynamics_dict_created_when_code_defines_none`

**Input**: code without any `DYNAMICS` definition executed with dynamics.
**Assertions**: the step function still reads the written values (the executor created and
bound the dict).
**Sufficiency**: create-or-replace covers the taught and the untaught forms.

#### `test_all_dynamic_inputs_omit_the_inputs_block`

**Setup**: `prepared.inputs = {"otp": "s3cret"}`, `dynamics=[otp]`.
**Input**: the provider request.
**Assertions**: no `INPUTS:` block; the DYNAMICS block present; `s3cret` absent.
**Sufficiency**: "empty or all-dynamic — no block".

#### `test_authored_placeholder_literal_coexists_with_real_tag`

**Input**: sentence containing the literal text `<dynamic:item>` and a real
`{% dynamic item %}` tag (memory holds `item`).
**Assertions**: no marker-restore failure; the instruction carries two placeholder
occurrences; the addressing text keeps exactly one verbatim tag beside the literal.
**Sufficiency**: the opaque-marker discipline tolerates authored collisions; the address
stays unambiguous.

#### `test_group_trace_records_any_typed_vars_verbatim`

**Setup**: a group step with `vars={"otp": sentinel_callable}` executed (fake engine).
**Input**: the trace record inspection.
**Assertions**: `trace.vars["otp"] is sentinel_callable`; `trace.render()` output contains
no `otp` text.
**Sufficiency**: trace widening without request leakage.

#### `test_row_re_render_unpublished_capture_fails_as_that_steps_failure`

**Setup**: recovery row where an earlier step's sentence references a memory capture that
the current memory no longer guarantees (fresh memory without the name).
**Input**: the row reaches that step.
**Assertions**: `PrettyplayError` naming the reference — raised as that step's own failure,
never silently skipped, never a group-level swallow.
**Sufficiency**: the loud row-availability rule.

---

## Additional Instructions for the Implementation Agent

- **Lockstep mirrors (Verification item 8 of the plan).** `.goga/usages/prompts/
  step_generation.md` is already updated. Copy its section byte-identically into
  `generator.SYSTEM_PROMPT` and `steering.SYSTEM_PROMPT`; copy the engine CODEMANIFEST
  `compliance_prompt` value byte-identically into `compliance.COMPLIANCE_PROMPT`. All four
  artifacts teach the `<dynamic:NAME>` placeholder, the DYNAMICS block and the
  `DYNAMICS["name"]` access form; no clause names a forbidden alternative channel
  (positive-only, owner decision 2026-12-09).
- **Import edge.** Add `DynamicBinding` to `prettyplay/engine/renderer/__init__.py`
  (`__all__` gains it) and import it in the four llm modules from `..engine.renderer`. The
  edge is cycle-safe (verified above); do not route it through `prettyplay.engine`'s facade.
- **Engine facade export (review fix 2026-12-09).** `prettyplay/engine/__init__.py` gains
  `from .execution import resolve_dynamics` and the matching `__all__` entry — the facade
  exports every routine of the cell contract, uniform with `DynamicBinding` in the renderer
  facade; nothing imports it today, the export keeps the facade complete.
- **Byte-identical paths.** `run_step_code` without `dynamics`, `render_step` without
  dynamic tags, string-only `vars` calls, and the request text of steps without dynamics
  must behave exactly as before — the None/empty defaults and the static-only filtering
  guarantee it; keep it that way.
- **Existing contract-shape tests that legitimately change** (they pin the OLD shape, not
  behavior): `PreparedStep` field-count/listing tests (four → five fields, `dynamics`), the
  renderer facade `__all__` listing test (gains `DynamicBinding`), any
  `GroupStepOutcome`/`vars` typing assertions. Behavioral tests must pass unchanged.
- **Marker safety.** Dynamic markers follow the capture-marker discipline:
  `dynamic {occurrence} {secrets.token_hex(8)}` — opaque, unguessable, count-guarded.
- **Conventions.** Python 3.10 floor; pydantic v2 kw_only with empty defaults; relative
  intra-package imports; tests mirror the source tree under `tests/engine/renderer/`,
  `tests/engine/`, `tests/llm/`, `tests/engine/groups/`, `tests/engine/steering/`, `tests/`;
  docstrings in the project style (Args/Returns/Raises); `pytest tests/ -x` green;
  `ruff check prettyplay/` clean.
- **Docs pages** (task scope, not DSL artifacts): `docs/guides/writing-steps.md` (the target
  example, tag grammar, availability errors, any-typed vars, callable inputs, cache-address
  stability), `docs/reference/step-cache.md` (the verbatim tag in the address — one entry
  per template; replay resolves values at execution), `docs/reference/llm-providers.md`
  (the DYNAMICS block placement, line form, INPUTS static-only filtering, value hygiene).
- **Compatibility report.** Record the owner approval (2026-12-09) of the any-typed `vars`
  relaxation — the compatibility guard will flag previously rejected calls becoming
  accepted.
- **Out of scope** (unchanged by design): `{% var %}` capture semantics, static `{{ }}`
  interpolation semantics, navigation/URL injection, page-side descriptors, any new
  configuration settings.
