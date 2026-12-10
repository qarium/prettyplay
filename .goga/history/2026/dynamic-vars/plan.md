# Plan: `dynamic-vars` — the `{% dynamic %}` runtime value channel and any-typed `vars`

Result of compiling `.goga/history/2026/dynamic-vars/design.md` (verified by the design-review
stage, 8 remarks applied) into ralphex-compatible tasks, plus the mandatory rules extracted from
`.goga/usages/conventions.md` (the `conventions` practice every changed CODEMANIFEST binds).

---

## Purpose

Implement the `dynamic-vars` change set across the six changed cells: the `{% dynamic X %}`
reference grammar of the renderer (render-time availability check, `<dynamic:NAME>` instruction
placeholder, verbatim tag in the addressing text, first-reach `DynamicBinding` list), the
execution-time DYNAMICS value channel (`resolve_dynamics` + the per-execution DYNAMICS write in
`run_step_code`), the any-typed `vars` widening end to end (facade → executor → renderer →
providers), the DYNAMICS request block (static-only INPUTS filtering) in the LLM port, and the
threading of the channel through generation, compliance, group recovery, steering and cached
replay.

After implementation:
- a sentence with `{% dynamic vars.otp %}` renders a value-independent instruction and a
  value-independent cache address — one cached step replays with any value;
- every execution of step code — first run, settle retry, cached replay, healing, recovery row,
  steering turn — resolves the current values into the module-level `DYNAMICS` dict before the
  step call; a callable input fires once per execution;
- resolved values never reach a request, a log record, an event, a failure message or the
  steering dialog;
- steps without dynamics are byte-identical to today.

Strategy: leaf cells first (renderer → llm → engine → groups → steering → root), TDD per task
(contract tests first), REPL-cycle development inside every coding task (see Mandatory Rules),
ruff gate on every task and every local commit.

---

## Mandatory Rules

Extracted from `.goga/usages/conventions.md` (the `conventions` practice) and the project
configuration (`pyproject.toml`). **Binding for every task of this plan.** When a rule here and
a CODEMANIFEST annotation disagree, the order is: contract first, facade obligations second,
these conventions next, language idioms last (conventions.md "Rule Types").

### Coding Style Rules (M-C)

- **M-C1** — Python 3.10 and above only (`pyproject.toml` `requires-python = ">=3.10"`;
  ruff `target-version = "py310"`). No syntax newer than 3.10.
- **M-C2** — All configuration through `pyproject.toml`.
- **M-C3** — Relative imports for ALL intra-package references
  (`from .renderer import DynamicBinding`; `from ..engine.renderer import DynamicBinding` in
  llm). Absolute imports only for stdlib and third-party
  (`import secrets`, `from pydantic import BaseModel`).
- **M-C4** — pydantic v2 for all data models; every model class uses `kw_only=True`; empty
  defaults for all fields (`""`, `0`, `[]`, `{}`); `None` only for fields representing the
  explicit absence of a value. `DynamicBinding`, `PreparedStep` and `GroupStepOutcome` follow
  this (`ConfigDict`, frozen carriers where the contract says "Immutable data carrier").
- **M-C5** — Logging through `logging` with module loggers
  (`logger = logging.getLogger(__name__)`; the library's stable logger name is `prettyplay`).
  Messages: lowercase, concise operational wording, stable log event names, structured
  contextual metadata. Log levels per the convention (INFO — lifecycle/observable operations;
  WARNING — recoverable abnormalities; ERROR — operation cannot complete). **No secrets,
  credentials, tokens or personal data in any log output — resolved dynamic values are such
  data: they never reach a log record.**
- **M-C6** — Inside function and method bodies, logical blocks are separated by one blank line
  (initialization vs conditionals/loops; data preparation vs processing; processing vs return).
- **M-C7** — Google-style docstrings on ALL public functions, methods and classes: first line
  starts with a capital letter and ends with a period; `Args` when parameters exist, `Returns`
  when a value returns, `Raises` for exceptions beyond built-ins. Match the existing docstring
  style of the touched files.
- **M-C8** — Every third-party library in `pyproject.toml` with a minimum version; test
  libraries under `[project.optional-dependencies]` → `test`.
- **M-C9** — All code executes inside the project virtualenv at `/opt/project` (outside the
  repository; create it if missing — Task 1). Every validation command in this plan uses it.
- **M-C10** — Engineering principles: readable explicit code, predictable straightforward
  control flow, stable abstractions, operational stability and maintainability.

### Test Writing Rules (M-T)

- **M-T1** — pytest; tests mirror the source tree directly:
  `prettyplay/engine/renderer/render.py` → `tests/engine/renderer/test_render.py`;
  `prettyplay/engine/execution.py` → `tests/engine/test_execution.py`; llm request builders →
  `tests/llm/test_request.py`; root modules → directly in `tests/`.
- **M-T2** — Every test directory contains `__init__.py`; local fixtures in
  `tests/<package>/conftest.py`, shared fixtures in `tests/conftest.py`; cross-package
  integration tests directly in `tests/` (e.g. `tests/test_groups_integration.py`).
- **M-T3** — Naming: files `test_<module>.py`; functions `test_<what>_<scenario>`
  (e.g. `test_complexity_with_empty_input`); grouping `class Test<Component>:`.
- **M-T4** — Unit tests for every public function/method/class: main scenario and typical data;
  edge cases — empty inputs (`None`, `""`, `[]`, `{}`), boundary values (`0`, negative, very
  large), invalid types, expected exceptions via `pytest.raises`.
- **M-T5** — Integration tests only for interaction between modules/packages; they never
  replace contract and logic tests per entity.
- **M-T6** — Boundary tests (thresholds, ranges, state transitions) via
  `@pytest.mark.parametrize` with a table of values including each boundary.
- **M-T7** — Mocks only at external boundaries: pure logic tests are mock-free; file I/O uses
  `tmp_path` exclusively; external dependencies `mock.patch`ed at the import point. The
  existing discipline holds: fake `PageFacade` doubles with inline `run(fn)`, fake provider
  doubles recording the composed request text, `StepMemory()` fixtures publishing strings
  directly, `caplog` at INFO on the `prettyplay` logger. No live LLM, no live browser.
- **M-T8** — Test docstrings: a single-line scenario description is sufficient; self-documenting
  names may omit docstrings entirely; `Args`/`Returns`/`Raises` optional; never restate
  implementation details. Production docstring rules (M-C7) MUST NOT be applied to test code.
- **M-T9** — Use self-documenting test names, minimal comments; skip integration tests with
  unavailable external dependencies via `pytest.mark.skipif` (this suite uses fakes — nothing
  to skip).

### Lint and Format Enforcement (M-L)

- **M-L1** — ruff is the project linter AND formatter (conventions.md Testing tools;
  `[tool.ruff]` in `pyproject.toml`): rules `E,W,F,I,N,UP,B,SIM,PL,PLR,C4,DTZ,PT,ARG,RUF,PTH,C90`,
  `line-length = 120`, format — double quotes, space indent, LF endings, magic trailing comma
  kept.
- **M-L2** — Every coding task's STEP 7 runs `/opt/project/bin/ruff check prettyplay/` and the
  touched test files — zero findings before the task completes.
- **M-L3** — `/opt/project/bin/ruff format --check` on the files the task touched; if it fails,
  apply `/opt/project/bin/ruff format` to those files and re-run the tests. (Task 1 records the
  pre-existing format state of untouched files; the format gate applies to changed files.)
- **M-L4** — No local commit unless: the full test suite is green AND `ruff check` is clean AND
  `ruff format --check` passes on the changed files.
- **M-L5** — The prompt-constant files (`generator.py`, `steering.py`, `compliance.py`) carry
  configured `E501` ignores because their constants are verbatim contract texts — never rewrap
  the frozen mirrors.

### REPL Cycle Workflow (M-R)

Every coding task develops through REPL cycles — continuous interactive evaluation, hot
reloading, and migration of verified code into source files:

- **M-R1 (interactive evaluation)** — Before writing each implementation increment, exercise
  the current behavior in the live interpreter (`/opt/project/bin/python`, interactive or
  `python -i`): render a sample sentence, exec a step through the fake page double, inspect
  the composed request text of the fake provider. The session is the feedback loop — the test
  suite is the pin, the REPL is the eyes.
- **M-R2 (hot reloading)** — After every source edit, reload the changed module in the session
  before evaluating again (`importlib.reload(prettyplay.engine.renderer.render)` or a fresh
  interpreter); never evaluate against a stale import. A REPL result from stale code is not a
  result.
- **M-R3 (migration to source files)** — Code proven in the REPL migrates verbatim into the
  target source file (never re-typed from memory); after migration the same REPL check repeats
  against the reloaded module.
- **M-R4 (the REPL never replaces tests)** — Nothing counts as done on REPL evidence alone;
  every verified behavior is pinned by a contract or logic test before the task completes.
- **M-R5** — REPL sessions run inside the `/opt/project` venv interpreter only.

### Commit Gate (M-G)

- **M-G1** — Work stays on the `dynamic-vars` branch; one local commit per task, created only
  after the task's review approval.
- **M-G2** — The commit gate is exactly M-L4: green `pytest tests/ -x`, clean `ruff check`,
  clean `ruff format --check` on changed files — verified in the same session as the commit.
- **M-G3** — Commit messages: concise imperative summary lines consistent with the repository
  history; never amend or rewrite published history.

---

## Context

### Contract Surface

The changed contracts (all six CODEMANIFESTs are **read-only** for the implementation agent):

**Entity: `DynamicBinding(name: str, source: str)`** — NEW
- Type: class (pydantic v2 model)
- Declared `location`: `prettyplay/engine/renderer/render.py`
- Facade obligation: importable from `prettyplay.engine.renderer` (`__all__` gains it)
- Properties: `name -> str` (the referenced name — a call input name for `vars`, a memory
  capture name for `memory`); `source -> str` (the namespace label: one of the closed set
  `vars` | `memory`)
- Requirements: pydantic v2, kw_only, empty defaults (see `conventions`); immutable data
  carrier — produced by `render_step` once per preparation.

**Entity: `PreparedStep(instruction, addressing_text, inputs, declarations, dynamics)`** — CHANGED
- Type: class (pydantic v2 model); `location`: `prettyplay/engine/renderer/render.py`
- Facade obligation: importable from `prettyplay.engine.renderer` (already listed)
- Field changes: `inputs: dict[str, object]` (values of any type as passed — a callable stays
  uninvoked here; empty when none); NEW `dynamics: list[DynamicBinding]` (first-reach order;
  at most one binding per name — a name reached through both sources is an authoring error;
  empty — no runtime reads)
- Requirements: pydantic v2, kw_only, empty defaults; immutable; both texts observe one
  snapshot and one set of branch decisions.

**Routine: `render_step(text, step_type, memory, vars: dict[str, object] | None) -> prepared: PreparedStep`** — CHANGED
- `location`: `prettyplay/engine/renderer/render.py`
- Contract Algorithm steps 5–10 (the `{% dynamic %}` grammar, availability, placeholder,
  verbatim tag, first-reach bindings, one render producing both texts) — transferred verbatim
  into Task 3.

**Routine: `resolve_dynamics(bindings: list[DynamicBinding], vars: dict[str, object] | None, memory: StepMemory) -> values: dict[str, object]`** — NEW
- `location`: `prettyplay/engine/execution.py`
- Facade obligation: importable from `prettyplay.engine` (`__all__` gains it — review fix 7)
- Resolves the current value of every binding, one call per execution of step code; the caller
  (`run_step_code`) owns the timing.

**Routine: `run_step_code(code, page, *, action_timeout_ms=None, baseline_timeout_ms=30000, dynamics: list[DynamicBinding] | None = None, vars: dict[str, object] | None = None, memory: StepMemory | None = None) -> result`** — CHANGED
- `location`: `prettyplay/engine/execution.py`
- Keyword-only `dynamics`/`vars`/`memory`; Algorithm step 3 writes the resolved values into
  the module-level `DYNAMICS` dict before the step call — create-or-replace, per invocation.

**Routine: `check_step_code(code) -> violation: str | None`** — CHANGED (rule 6a)
- `location`: `prettyplay/engine/preflight.py`
- New Algorithm step 6a: a module-level binding of `DYNAMICS` never loaded is a violation;
  exact violation text in Task 6.

**Entity: `StepGenerator(config, provider, cache, budgets, reporter)`** — CHANGED methods
- `location`: `prettyplay/engine/generator.py`
- `generate`/`regenerate`: requests carry `prepared.dynamics`; candidate executions run under
  `settle` with the run closure of `run_step_code` carrying the dynamic inputs and `memory`;
  the inputs observability line and `step_inputs` event render a dynamic name as
  `name = <dynamic>`; `SYSTEM_PROMPT` mirror gains the three practice additions byte-identically.

**Routine: `check_step_compliance(config, provider, prepared, step_type, code, attempt_history, structure)`** — CHANGED
- `location`: `prettyplay/engine/compliance.py`
- Passes `dynamics=prepared.dynamics` to the provider port; `COMPLIANCE_PROMPT` mirror gains
  the DYNAMICS input line and read rule byte-identically.

**Entity: `LLMProvider()`** — CHANGED methods `generate_step_code` / `check_instruction_compliance`
- `location`: `prettyplay/llm/provider.py` (port ABC), implementations
  `openai_provider.py` / `anthropic_provider.py`, shared builders `_request.py`
- Both methods gain `dynamics: list[DynamicBinding]` (after `declarations`) and widen
  `inputs: dict[str, object]`; INPUTS renders static bindings only; the DYNAMICS block renders
  after RESULTS (after INPUTS when no declarations); block line form in Task 4.

**Entity: `GroupStepOutcome(...)`** — CHANGED
- `location`: `prettyplay/engine/groups/outcome.py`
- `vars: dict[str, object]` (values of any type as passed; never rendered into requests);
  `render()` untouched.

**Entity: `GroupRecovery(...)`** — CHANGED method `recover`
- `location`: `prettyplay/engine/groups/recovery.py`
- Row step 5: re-render re-runs the availability check against the current memory;
  `fresh.dynamics` threads into `regenerate`.

**Entity: `StepSteering(...)`** — CHANGED method `steer`
- `location`: `prettyplay/engine/steering/steering.py`
- Guided request carries `dynamics` (step 4); turn execution passes the dynamic inputs
  (step 6); value-hygiene Requirement: a resolved value never shown, logged or sent.

**Entity: `PrettyPlay(...)` / `StepGroup(...)` / `StepExecutor(...)`** — CHANGED (root)
- `location`: `prettyplay/scenario.py`, `prettyplay/groups.py`, `prettyplay/executor.py`
- `step`/`expect`/`execute` gain `vars: dict[str, object] | None`; non-mapping-only
  validation (`_validate_vars`); executor replay resolves dynamics per execution through the
  partial closure.

### Re-exports

- `->PrettyConfig: {}`, `->BrowserConfig: {}`, `->SiteConfig: {}`, `->StepHooks: {}` —
  unchanged, already importable from `prettyplay` (no work).
- NEW facade exports of this change (entities, not re-export blocks):
  `DynamicBinding` from `prettyplay.engine.renderer` (Task 2);
  `resolve_dynamics` from `prettyplay.engine` (Task 5).

### Usages Context

- **`conventions`** (`.goga/usages/conventions.md`) — mandatory base practice of every changed
  CODEMANIFEST; fully extracted into **Mandatory Rules** above. Relevant everywhere.
- **`jinja`** (`.goga/usages/cooks/jinja.md` — synced by `goga usages sync`, read-only) — the
  Jinja environment, the `{% var %}` capture extension, the `{% dynamic %}` reference extension
  (the tag grammar, the availability semantics, the addressing render). Drives Task 3.
- **`system_prompt`** (`.goga/usages/prompts/step_generation.md`) — already carries the three
  DYNAMICS additions (the DYNAMICS input line, the with-DYNAMICS output-form line, the
  positive-only read rule); Tasks 7 and 9 copy it byte-identically into the frozen mirrors.
- **`compliance_prompt`** (engine CODEMANIFEST inline practice) — already carries the DYNAMICS
  input line and the `DYNAMICS["name"]` read rule; Task 7 copies it byte-identically into
  `COMPLIANCE_PROMPT`.
- **`openai` / `anthropic`** (`.goga/usages/cooks/`) — the SDK call patterns of the two
  providers; Task 4.
- **`json_repair`** (`.goga/usages/cooks/json_repair.md`) — verdict salvage; unchanged by this
  change; context of Task 4.
- **`playwright`** (imported from `prettyplay/skills`) — the packaged skill connection note;
  unchanged; context of Task 7.
- **`taxonomy`** (from `prettyplay/failures`) — `PrettyplayError` is the loud authoring-error
  kind of Tasks 3, 5, 10.
- **`memory`, `validation`, `rendering`** (from `prettyplay/engine/renderer/.usages/`) — the
  render/availability patterns (Task 3), the dynamic-read-at-execution semantics (Task 5), the
  row re-render patterns (Task 8), the result contract (unchanged; Tasks 7, 9).
- **`generation`, `healing`** (from `prettyplay/engine/.usages/`) — the DYNAMICS channel
  documentation for engine consumers; Tasks 7, 11.
- **`recovery`** (from `prettyplay/engine/groups/.usages/`) — the row cycle; Tasks 8, 10.
- **`group_framing`** (`.goga/usages/prompts/group_framing.md`) — unchanged framing of group
  requests; context of Tasks 8, 9.
- **`addressing`** (from `prettyplay/cache/.usages/`) — the value-independent address; Tasks
  10, 11.
- **`hooks`** (from `prettyplay/reporting`) — events stay untouched; context of Task 7 (the
  `step_inputs` event is log-only structured metadata, never a hook).
- **`classification`** (from `prettyplay/llm/.usages/`) — unchanged classification paths;
  context of Task 7.

### Imported Usages

The single new tracked import edge: `prettyplay/llm` imports `DynamicBinding` from
`prettyplay/engine/renderer` (`goga schema`: no cycles — renderer is a true leaf; verified for
every entry order in the design's Entity Dependencies section).

### Local Usages

No new `.usages/` files — the dynamics content belongs to the existing functional domains; the
apply stage already updated them and the design-review verified them current:
`rendering.md`, `memory.md`, `providers.md`, `generation.md`, `recovery.md`, `steering.md`,
`steps.md` (root). Nothing to create in this plan; do not modify them (they are consistent
with the contracts).

### External Dependencies

- jinja2 (the extension machinery — `Extensions` API, `StrictUndefined`)
- pydantic v2 (models)
- pytest / pytest-cov / pytest-mock / ruff (test extra)
- No new third-party dependencies — the change adds none (M-C8 unaffected).

### Entity Interaction and Data Flow

The interaction diagram from the design (verbatim):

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
  └───────────────────────────────────────────────┼──────────────────────────┘
                                                  ▼
  † run_step_code(code, page, *, dynamics, vars, memory)
        1. exec(code) → namespace {step, DYNAMICS?}
        2. resolve_dynamics(dynamics, vars, memory)   ← per invocation:
        3. namespace["DYNAMICS"] ← values               callable called anew,
        4. page.run(step) inside the worker thread      memory re-read
```

The data flows from the design (verbatim):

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

Initialization order of the change (dependency order — the plan's task order):
renderer → llm → engine → groups → steering → root (leaves first).

### Facts

- `goga lint` — 13 cells, 0 errors; `goga schema` — single new edge
  `prettyplay/llm → prettyplay/engine/renderer`, no cycles.
- Current code state (verified in the working tree):
  `render_step(text, step_type, memory, vars: dict[str, str] | None)` — string-only vars, no
  dynamics; `run_step_code(code, page, *, action_timeout_ms, baseline_timeout_ms)` — no
  dynamics/vars/memory; `engine/__init__.py` lacks `resolve_dynamics`;
  `renderer/__init__.py` lacks `DynamicBinding`; the llm port and both providers take
  `inputs: dict[str, str]` and no `dynamics`; `_request.py` `_format_inputs(inputs:
  dict[str, str])`; `_validate_vars` in `groups.py` checks mapping AND per-value strings;
  `GroupStepOutcome.vars: dict[str, str]`; `generator.py` builds `self._execute_candidate`
  in the constructor (line ~144) and `settle(self._execute_candidate, ...)` at line ~1014;
  `steering.py` calls `run_step_code(code, page)` bare (line ~238); recovery already calls
  `render_step(trace.sentence, trace.step_type, memory, trace.vars)` (line ~341).
- The renderer marker discipline: `capture {occurrence} {secrets.token_hex(8)}` opaque markers,
  one marker map per render, exactly-once restore guard — the dynamic markers follow it as
  `dynamic {occurrence} {secrets.token_hex(8)}`.
- Cycle safety re-derived in the design: `prettyplay/engine/renderer/__init__` imports only
  `.memory`/`.render`/`.validation` (which import failures, jinja2, pydantic) — the new edge
  terminates at a leaf package; parents always initialize first.
- The frozen mirrors lag the practices by exactly the DYNAMICS additions — the lockstep copy
  is planned (Tasks 7, 9).
- Owner approval (2026-12-09): the any-typed `vars` relaxation (previously rejected non-string
  values become accepted) — recorded in Task 12 for the compatibility guard.
- Out of scope (unchanged by design): `{% var %}` capture semantics, static `{{ }}`
  interpolation semantics, navigation/URL injection, page-side descriptors, any new
  configuration settings.

### Gap Analysis

- Missing contract entities: `DynamicBinding` (renderer), `resolve_dynamics` (engine).
- Missing facade exposure: `DynamicBinding` on `prettyplay.engine.renderer`; `resolve_dynamics`
  on `prettyplay.engine`.
- API mismatches: `render_step` vars string-only; `PreparedStep` lacks `dynamics` and
  any-typed `inputs`; `run_step_code` lacks the dynamic channel; llm port + both providers +
  builders lack `dynamics` and any-typed `inputs`; facade/group/executor `vars` string-only;
  `GroupStepOutcome.vars` string-only; `_validate_vars` per-value string check must go;
  generator `_execute_candidate` cannot carry per-step dynamics (must become
  `_runner(prepared, memory)`); steering request/turn lack the channel; preflight lacks 6a;
  the three prompt mirrors lack the DYNAMICS lines.
- Behavioral gaps: render-time availability check; cross-source collision authoring error;
  per-execution DYNAMICS write (create-or-replace); static-only INPUTS + DYNAMICS block;
  observability hygiene (`name = <dynamic>`); executor replay closure; recovery availability
  re-run.
- Existing code to reuse: the whole `_MarkedVarExtension`/`_var_tag_spans`/marker-restore
  family (the dynamic extension mirrors it); `send_with_retries` (untouched);
  `build_fields_text`/`build_compliance_fields` (extended); the existing fake-page/fake-
  provider test doubles; `tests/conftest.py` shared fixtures.
- Test coverage gaps: every scenario of the design's Test Stack Trace (transferred into the
  tasks below); existing contract-shape tests that legitimately change:
  `test_declares_exactly_four_fields` (four → five fields), the renderer facade `__all__`
  listing test (gains `DynamicBinding`), any `GroupStepOutcome`/vars typing assertions —
  they pin the OLD shape, not behavior, and are updated (never deleted) in their tasks.
- No visibility issues: all source files exist in the working tree on branch `dynamic-vars`.

---

## Tasks

> **Package ordering rule**: coding tasks for each package are completed before starting the
> next. Within each coding task, contract tests are written first (TDD workflow). Package
> order: `prettyplay/engine/renderer` → `prettyplay/llm` → `prettyplay/engine` →
> `prettyplay/engine/groups` → `prettyplay/engine/steering` → `prettyplay` (root) →
> integration → docs/closure.

> Every task below obeys the **Mandatory Rules** (M-C, M-T, M-L, M-R, M-G). REPL-cycle steps
> (M-R) are explicit checkboxes inside STEP 2 of each coding task.

### Task 1: Project venv and verified baseline (infrastructure)

The project virtualenv lives outside the repository at `/opt/project` (M-C9, global
requirement); it does not exist yet. This task creates it, installs the project with the test
extra, and records the pre-change baseline (test count, lint state, format state) that every
later task compares against. No product code changes.

**Usages relevant to this task:**
- `conventions`: "Execute all code within a virtualenv environment — create it if missing";
  validation-command table (`pytest tests/ -x`, `ruff check <src>/`, facade check via
  `python -c "from package import Entity"`).

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] Create the venv: `python3 -m venv /opt/project` (interpreter ≥ 3.10; available system
  python is 3.12)
  (done: `/opt` is root-owned and not creatable — venv bootstrapped at
  `/home/goga/venvs/project`, Python 3.12.16, per the repo precedent of `89ac345`: a
  user-writable location outside the repository, substituted consistently wherever
  `/opt/project/bin/...` appears in this plan)
- [x] Install: `/opt/project/bin/pip install -e '.[test]'` (run from `/workspace`)
  (done via `/home/goga/venvs/project/bin/pip install -e '.[test]'` — prettyplay
  `0.0.6.dev1` editable plus the test extra)
- [x] Facade smoke: `/opt/project/bin/python -c "import prettyplay; from prettyplay.engine.renderer import PreparedStep; from prettyplay.llm import LLMProvider; print('ok')"`
  (done: prints `ok`)
- [x] Baseline tests: `/opt/project/bin/python -m pytest tests/ -x` — all green; record the
      passed-test count in the session log (the regression net of every later task)
  (done: baseline recorded — 1648 passed, 3 skipped, 4 failed; the 4 failures are the
  pre-existing prompt-mirror lockstep lag — generator `SYSTEM_PROMPT`, compliance
  `COMPLIANCE_PROMPT`, steering `SYSTEM_PROMPT`, the `test_groups_integration` aggregate —
  exactly the lag documented in Facts and closed by Tasks 7/9; no other failures)
- [x] Baseline lint: `/opt/project/bin/ruff check prettyplay/` — clean (0 findings expected)
  (done: 0 findings)
- [x] Baseline format: `/opt/project/bin/ruff format --check prettyplay/` — record the result;
      if pre-existing violations exist in files this plan does not touch, they stay untouched
      and M-L3's changed-files scope applies; if violations exist in files this plan touches,
      note them for the touching task
  (done: 73 `.py` files clean; 2 markdown usages artifacts would be reformatted —
  `prettyplay/.usages/steps.md`, `prettyplay/engine/renderer/.usages/rendering.md` —
  apply-stage docs untouched by every task of this plan → they stay untouched; the M-L3
  changed-files scope applies)
- [x] Contract hygiene: `goga lint` (expect 13 cells, 0 errors) and `goga schema` (expect the
      single new edge `prettyplay/llm → prettyplay/engine/renderer`, no cycles)
  (done: 13 cells, 0 errors; the edge present; no cycles)
- [x] Lint (nothing changed — confirm clean): `/opt/project/bin/ruff check prettyplay/`
  (done: clean)

### Task 2: `DynamicBinding` model, `PreparedStep` widening and the renderer facade

Package `prettyplay/engine/renderer`. Contract entities: `DynamicBinding` (new,
`render.py`), `PreparedStep.inputs` widening + new `dynamics` field, facade export
(`renderer/__init__.py`). This task creates the data carriers only — `render_step` still
produces four-field products until Task 3; its contract tests here pin the model shape.

The `conventions` practice governs the models (M-C4): pydantic v2, `kw_only=True`, empty
defaults, frozen carriers. `DynamicBinding(name, source)` — `name` is the referenced name, `source`
one of the closed set `vars` | `memory`. `PreparedStep` gains `dynamics: list[DynamicBinding]`
(default `[]`) and `inputs` widens to `dict[str, object]` (default `{}`).

**Usages relevant to this task:**
- `conventions` (M-C4): pydantic v2 kw_only models with empty defaults — the contract's
  Requirements lines say "see `conventions`" verbatim.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 2 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/renderer/test_render.py` (extend
      `TestPreparedStepContract`; add `TestDynamicBindingContract`): `DynamicBinding`
  - [x] `DynamicBinding` importable from `prettyplay.engine.renderer` and listed in its
        `__all__`
  - [x] it is a pydantic v2 `BaseModel`, kw_only (construction with keywords works,
        positional does not), frozen (mutation raises `ValidationError`)
  - [x] field set exactly `{name, source}`, both `str`, both with empty-string defaults
  - [x] `PreparedStep` declares exactly five fields:
        `{instruction, addressing_text, inputs, declarations, dynamics}` — UPDATE the existing
        `test_declares_exactly_four_fields` to five (it pins the old shape, not behavior);
        `inputs` annotation accepts a non-string value (e.g. `{"n": 7}` constructs); `dynamics`
        defaults to `[]` and accepts `[DynamicBinding(name="otp", source="vars")]`;
        update the existing facade `__all__` listing test to include `DynamicBinding`
      (expected to fail at this stage — the model does not exist yet)
- [x] **STEP 2 (Implementation)**:
  - [x] **REPL cycle (M-R1–M-R3)**: in `/opt/project/bin/python` construct
        `DynamicBinding(name="otp", source="vars")`, inspect `.model_fields`,
        `model_config`; try `binding.source = "memory"` (frozen → error); reload
        (`importlib.reload`) after each edit; migrate the verified model into `render.py`
  - [x] Define `DynamicBinding` in `prettyplay/engine/renderer/render.py` per M-C4 (pydantic
        v2, kw_only, empty defaults, frozen), Google-style docstring (M-C7)
  - [x] Widen `PreparedStep.inputs` to `dict[str, object]`; add
        `dynamics: list[DynamicBinding] = []`; update the class docstring (Args per M-C7)
  - [x] Add `DynamicBinding` to the imports and `__all__` of
        `prettyplay/engine/renderer/__init__.py`
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/renderer/test_render.py -v` — the contract tests pass
- [x] **STEP 4 (Logic tests)**:
  - [x] `test_dynamic_binding_is_an_immutable_value_carrier`: two constructions with equal
        keywords compare equal; mutation raises; `source` keeps the closed-set values as plain
        strings (no enum machinery — the contract's closed set is a convention, mirrored by
        the render grammar)
  - [x] `test_prepared_step_inputs_keep_native_types`: `PreparedStep(instruction="i",
        addressing_text="a", inputs={"otp": object(), "n": 7})` keeps identity and type
        (no stringification at the model layer)
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/renderer/
      test_render.py tests/engine/renderer/ -x` — fix implementation (never tests) until green
- [x] **STEP 6 (Contract re-verification)**: facade import
      `from prettyplay.engine.renderer import DynamicBinding, PreparedStep, StepMemory,
      render_step, validate_step_result` works; `__all__` lists all five names
- [x] **STEP 7 (Lint)**: `/opt/project/bin/ruff check prettyplay/engine/renderer/` and
      `/opt/project/bin/ruff format --check prettyplay/engine/renderer/
      tests/engine/renderer/` — fix per M-L3
- [x] **STEP 8 (Completion)**: mark checkboxes; full-suite check
      (`/opt/project/bin/python -m pytest tests/ -x`, count ≥ baseline); → REVIEW → APPROVAL
      → commit (M-G2) → NEXT TASK

### Task 3: `render_step` — the `{% dynamic %}` tag family

Package `prettyplay/engine/renderer`. Contract entity: `render_step` (changed, `render.py`).
This is the core render task: the dynamic tag joins the one extension family of the capture
tag — grammar, reach-time availability, binding recording, opaque markers, the two-text
restore — all inside the single existing render.

Verified trace from the design (transfer, verified against the actual source):

```
1. Input: text with {% dynamic X %} tags, step_type, memory, any-typed vars.
2. Snapshot: memory.snapshot() ∪ {vars: inputs} — one dict pair. The availability oracle uses
   exactly this snapshot — same data as {{ }}.
3. Scanner _tag_spans(text) collects verbatim spans of {% var … %} and {% dynamic … %} in
   source order (raw blocks and comments skipped, quoted strings inside tags stepped over —
   the existing scan discipline parameterized by tag word). Spans match what the single-pass
   Jinja parser reaches.
4. Compile through one environment with extensions=[_MarkedVarExtension,
   _MarkedDynamicExtension], StrictUndefined, autoescape=False. Two extensions, one
   environment, one render — both texts observe the same branch decisions.
5. A reached dynamic tag parses its grammar in parse(): exactly one Jinja identifier,
   optionally under the vars. prefix (name / vars.name token shape); anything else
   (vars.a.b, a literal, a filter) → PrettyplayError mirroring the capture-tag grammar error.
6. At reach, _record checks availability: vars-source → name in inputs; memory-source →
   name in snapshot; a miss raises PrettyplayError naming the reference and its source
   ('vars.otp' is not a call input of this step / 'item' is not a published capture of this
   test). A name already recorded from a DIFFERENT source raises the loud authoring error
   naming the name and both sources — the runtime channel keys by name alone, so the sources
   must not collide (same-source repeats stay allowed). First reach appends
   DynamicBinding(name, source); repeats emit fresh markers but add no duplicate binding. An
   inactive branch never reaches the tag — no check, no binding. Render-time, before any
   page/cache/LLM involvement; first-reach order; at most one binding per name.
7. Post-render restore: capture markers → (instruction: removed / addressing: verbatim span);
   dynamic markers → (instruction: <dynamic:NAME> / addressing: verbatim span); each marker
   must occur exactly once in the output (the opaque-marker collision guard). The marker is
   `dynamic {occurrence} {secrets.token_hex(8)}` — unguessable; the cache address never
   depends on the value.
8. Assertion gate: unchanged (declarations only); dynamic references stay valid in expect.
9. Output: PreparedStep(instruction, addressing_text, inputs=vars as passed, declarations,
   dynamics) — the callable never invoked here, non-strings keep their types.
```

The `_record` algorithm (design, verbatim — includes review fix 1):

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

The `render_step` algorithm (design, verbatim):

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

Errors: the `PrettyplayError` family — grammar, unavailable (`vars`/`memory` sources),
cross-source collision — propagates out of `template.render`, re-raised by `render_step`
as-is (the `except PrettyplayError: raise` arm), before any page, cache or LLM involvement.

Edge cases (design, verbatim): repeated reference to one name (same source) allowed — new
marker per reach, one binding; one name reached through both sources — the loud authoring
error; `{% dynamic vars %}` (lone `vars`) parses as memory-source name `vars`; memory can
never hold it (the capture name `vars` is reserved) → the unavailable error; tag inside
`{% raw %}` or a comment never reached — literal data in both texts; tag in an inactive
branch — no reach, no binding, no check (symmetric to declarations); static `{{ vars.x }}`
with a non-string value stringifies through Jinja (float `199.95` → `"199.95"`) — no code
change; a callable value referenced only statically embeds its `str()` form (the author's
footgun, documented); an authored literal `<dynamic:item>` beside a real tag renders both
placeholder occurrences in the instruction — the addressing text keeps them unambiguous.

**Usages relevant to this task:**
- `jinja`: the extension mechanism, StrictUndefined policy, the namespaces, the addressing
  render, the `{% dynamic %}` tag semantics — the tag machinery extends the existing
  marker-carrying single render (one `Environment`, both marked extensions; availability at
  tag reach; opaque markers restored into placeholder / verbatim span).
- `taxonomy` (from `prettyplay/failures`): `PrettyplayError` — the authoring-error kind.
- `rendering` (cell practice, already current): the Dynamic references section documents this
  exact surface.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 3 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/renderer/test_render.py` (new class
      `TestDynamicReferencesContract`): `render_step` accepts a four-argument call with
      any-typed `vars` (`{"otp": object(), "n": 7}`) and returns a `PreparedStep` whose
      `dynamics` is a `list[DynamicBinding]`; the signature annotation of `vars` is
      `dict[str, object] | None` (inspect the function signature); a reached
      `{% dynamic vars.otp %}` appends `DynamicBinding(name="otp", source="vars")`; a reached
      `{% dynamic item %}` (published capture) appends `DynamicBinding(name="item",
      source="memory")` (expected to fail — the grammar does not exist yet)
- [x] **STEP 2 (Implementation)** in `prettyplay/engine/renderer/render.py`:
  - [x] **REPL cycle (M-R1–M-R3)**: with a `StepMemory` publishing `{"item": "Book"}`, evaluate
        `render_step("open the item named {% dynamic item %}", "action", memory, None)` in the
        REPL after each increment — first the grammar (placeholder appears), then availability
        (unpublished name fails loudly), then the collision; reload the module after every
        edit (`importlib.reload`); migrate verified code into `render.py`
  - [x] Parameterize the existing span scanner (`_var_tag_spans` family) by tag word —
        `_tag_spans(text)` returns both the `{% var %}` and `{% dynamic %}` verbatim span
        queues in source order (raw blocks and comments skipped; the existing scan
        discipline)
  - [x] Implement `_MarkedDynamicExtension` mirroring `_MarkedVarExtension`: per-render span
        queue, vars-inputs/memory-snapshot references, `bindings` list (first-reach, deduped
        per (name, source)), `markers` map, the `parse()` grammar (shapes A/B above) and the
        `_record` availability + collision + first-reach logic
  - [x] Dynamic marker: `dynamic {occurrence} {secrets.token_hex(8)}` (the capture-marker
        discipline)
  - [x] Implement `_restore_dynamic_sources(output, markers, instruction, addressing)`:
        instruction ← `<dynamic:NAME>` at each marker position; addressing ← the verbatim
        span; exactly-once occurrence guard per marker (mirroring the capture restore)
  - [x] Wire `render_step`: one `Environment` with both marked extensions; pass the snapshot
        and inputs to the dynamic extension; second restore pass; build the five-field
        `PreparedStep` (`inputs=vars as passed` — the callable never invoked, non-strings
        keep types); keep the `except PrettyplayError: raise` routing; the assertion gate
        inspects `declarations` only (dynamic references valid in `expect`)
  - [x] Widen the `vars` parameter annotation to `dict[str, object] | None`; update the
        docstring (M-C7)
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/renderer/test_render.py -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** in `tests/engine/renderer/test_render.py` — the design's test
      scenarios, verbatim:
  - [x] `test_dynamic_reference_renders_placeholder_and_verbatim_tag` — Setup:
        `StepMemory` with `publish({"item": "Book"})`; no vars. Input:
        `render_step("open the item named {% dynamic item %}", "action", memory, None)`.
        Assertions: `prepared.instruction == "open the item named <dynamic:item>"`;
        `prepared.addressing_text == "open the item named {% dynamic item %}"`;
        `prepared.dynamics == [DynamicBinding(name="item", source="memory")]`. Sufficiency:
        pins the core render contract — the value-independent instruction placeholder and the
        verbatim addressing tag (one cache entry across values)
  - [x] `test_dynamic_bindings_recorded_in_first_reach_order_with_dedup` — Setup: memory
        publishes `{"item": "Book"}`; `vars={"otp": fetch_otp, "total": 199.95}`. Input:
        `"enter {% dynamic vars.otp %} for {% dynamic item %} then {% dynamic vars.otp %}"`.
        Assertions: `[(b.name, b.source) for b in prepared.dynamics] == [("otp", "vars"),
        ("item", "memory")]`; the instruction carries three placeholders (two
        `<dynamic:otp>`). Sufficiency: first-reach order + repeat tolerance — the DYNAMICS
        block renders one line per name
  - [x] `test_dynamic_reference_valid_in_assertion` — Setup: `vars={"total": 199.95}`.
        Input: `render_step("the total shows {% dynamic vars.total %}", "assertion", memory,
        vars)`. Assertions: no raise; `prepared.dynamics` has one vars binding. Sufficiency:
        a read is not a capture — assertions accept dynamic references
  - [x] `test_static_non_string_interpolation_stringifies` — Setup: `vars={"total": 199.95}`.
        Input: `render_step("the total shows {{ vars.total }}", "assertion", memory, vars)`.
        Assertions: `prepared.instruction == "the total shows 199.95"` and the same
        addressing text. Sufficiency: the any-typed widening keeps static semantics
        byte-identical through Jinja
  - [x] `test_render_never_invokes_callable_inputs` — Setup:
        `calls: list[int] = []; probe = lambda: calls.append(1) or "111"`;
        `vars={"otp": probe}`. Input: `render_step("enter {% dynamic vars.otp %} and see
        {{ vars.otp }}", "action", memory, vars)`. Assertions: `calls == []` after the
        render; `prepared.dynamics == [DynamicBinding(name="otp", source="vars")]`; the
        instruction carries `<dynamic:otp>` and the `str(probe)` text, never `"111"`.
        Sufficiency: pins the single invocation point — `resolve_dynamics` at execution
        (review fix 5)
  - [x] `test_dynamic_reference_to_absent_vars_entry_fails_at_render` — Setup: empty vars; no
        memory. Input: `render_step("enter {% dynamic vars.otp %}", "action", memory, None)`.
        Assertions: `PrettyplayError` naming `'vars.otp'` and the call-input source; raised
        at render (no cache object involved at all). Sufficiency: the loud availability
        error — symmetric to `StrictUndefined`
  - [x] `test_dynamic_reference_to_unpublished_capture_fails_at_render` — Setup: empty
        memory. Input: `render_step("open {% dynamic item %}", "action", memory, None)`.
        Assertions: `PrettyplayError` naming `'item'` and the memory source. Sufficiency: the
        memory half of the availability rule
  - [x] `test_dynamic_tag_grammar_rejects_non_identifier` — Input: `{% dynamic vars.otp.extra
        %}` and `{% dynamic "otp" %}`. Assertions: `PrettyplayError` of the capture-tag
        grammar family naming the expected form. Sufficiency: the tag grammar mirrors the
        capture tag
  - [x] `test_dynamic_same_name_from_two_sources_fails_at_render` — Setup: `StepMemory` with
        `publish({"item": "Book"})`; `vars={"item": "token"}` — both namespaces hold `item`.
        Input: `render_step("open {% dynamic item %} then type {% dynamic vars.item %}",
        "action", memory, vars)`. Assertions: `PrettyplayError` naming `'item'` and both
        sources (memory and vars); no `PreparedStep` produced; nothing cached (render-level
        call). Sufficiency: pins the cross-source collision rule — the DYNAMICS channel keys
        by name alone, so a silent last-wins overwrite must stay impossible (review fix 1)
  - [x] `test_lone_vars_dynamic_name_is_the_unavailable_memory_error` — Setup: empty memory;
        `vars={"x": 1}` (unused). Input: `render_step("read {% dynamic vars %}", "action",
        memory, vars)`. Assertions: `PrettyplayError` of the unavailable-family text naming
        `vars` and the memory source; NOT the capture-tag grammar message. Sufficiency: pins
        that a lone `vars` parses as a memory-source reference and fails on availability
        (review fix 4)
  - [x] `test_inactive_branch_contributes_no_binding` — Input: `"{% if false %}{% dynamic
        vars.otp %}{% endif %}done"` with `vars={"otp": 1}`. Assertions:
        `prepared.dynamics == []`; the instruction is `"done"`; the addressing text carries
        no tag. Sufficiency: branch symmetry with declarations; the one-render invariant
  - [x] `test_raw_block_keeps_dynamic_tag_literal` — Input: `"{% raw %}{% dynamic vars.otp %}
        {% endraw %}"`. Assertions: both texts carry the literal tag text; no bindings; no
        availability check (the absent otp never errors). Sufficiency: the scanner/parser
        agreement over raw blocks
  - [x] `test_authored_placeholder_literal_coexists_with_real_tag` — Input: sentence
        containing the literal text `<dynamic:item>` and a real `{% dynamic item %}` tag
        (memory holds `item`). Assertions: no marker-restore failure; the instruction carries
        two placeholder occurrences; the addressing text keeps exactly one verbatim tag beside
        the literal. Sufficiency: the opaque-marker discipline tolerates authored collisions;
        the address stays unambiguous
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/renderer/ -x`
      — fix implementation until green; then the full suite — the pre-existing render tests
      (capture tags, static interpolation) must pass unchanged
- [x] **STEP 6 (Contract re-verification)**: renderer facade imports; `render_step` renders a
      capture-tag sentence byte-identically to the baseline (regression: the capture family is
      untouched semantically)
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/renderer/` and
      `tests/engine/renderer/`
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 4: LLM port — `dynamics` in the signatures, static-only INPUTS, the DYNAMICS block

Package `prettyplay/llm`. Contract entities: `LLMProvider.generate_step_code` and
`.check_instruction_compliance` (port ABC `provider.py`), `LLMProvider::OpenAIProvider`
(`openai_provider.py`), `LLMProvider::AnthropicProvider` (`anthropic_provider.py`), the shared
builders (`_request.py`). The parity is by construction: both providers delegate to the shared
`build_fields_text` / `build_compliance_fields` — one builder, identical text.

Verified trace from the design (transfer):

```
1. Input: inputs: dict[str, object], dynamics: list[DynamicBinding] (port ABC, both
   implementations, identical signatures).
2. build_fields_text / build_compliance_fields (shared _request.py — parity by construction):
   dynamic_names = {b.name for b in dynamics};
   static_inputs = {k: v for k, v in inputs.items() if k not in dynamic_names}.
3. Sections: STEP TYPE + STEP, INPUTS (static only — omitted when empty or all-dynamic),
   RESULTS (when declarations), DYNAMICS (when dynamics) — immediately after RESULTS, after
   INPUTS when no declarations; in the compliance request before ATTEMPT HISTORY. Block line:
   `- {name} — {source phrase}; read it as DYNAMICS["{name}"]` with the source phrase
   `a call input resolved fresh at every execution` (vars) or `a memory capture` (memory).
4. python-level import: `from ..engine.renderer import DynamicBinding` in provider.py,
   openai_provider.py, anthropic_provider.py, _request.py — the runtime mirror of the contract
   edge. Cycle-safe (renderer is a leaf; verified for every entry order).
5. Output: the composed user content; no resolved value appears anywhere in it.
```

Contract requirements carried into the code: `dynamics` sits AFTER `declarations` in both
method signatures; `inputs: dict[str, object]` (the INPUTS line form widens to
`f"{name} = {value}"` — the stringified form); the fixed block order of the scenario part:
STEP TYPE line, STEP line, INPUTS (static only, when non-empty), RESULTS (when non-empty),
DYNAMICS immediately after; the compliance request order: INSTRUCTIONS (when configured),
STEP TYPE + STEP, optional INPUTS, optional RESULTS, optional DYNAMICS, ATTEMPT HISTORY, the
optional PAGE STRUCTURE and CODE sections; a request carrying a DYNAMICS block produces code
that defines the module-level `DYNAMICS = {}` dict (that is the prompt's business — the port
only renders the block). The new inputs take no part in step addressing.

**Usages relevant to this task:**
- `openai` / `anthropic`: the SDK call patterns — unchanged by this task; the request
  composition is the change surface.
- `json_repair`: unchanged verdict parsing context.
- `conventions` (M-C3): the import is relative — `from ..engine.renderer import
  DynamicBinding` — the runtime mirror of the contract edge; never through
  `prettyplay.engine`'s facade (cycle safety).

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 4 in the session
- [x] **STEP 1 (Contract tests)** in `tests/llm/test_provider.py`, `tests/llm/
      test_request.py`: the abstract `LLMProvider.generate_step_code` and
      `.check_instruction_compliance` signatures declare `dynamics: list[DynamicBinding]`
      after `declarations` and `inputs: dict[str, object]` (inspect signatures);
      `OpenAIProvider` and `AnthropicProvider` expose the identical parameter lists
      (parameter-name tuple equality) (expected to fail)
- [x] **STEP 2 (Implementation)**:
  - [x] **REPL cycle (M-R1–M-R3)**: with fake SDK clients capturing the composed user text,
        call `generate_step_code` with `inputs={"mode": "fast", "otp": "s3cret"},
        dynamics=[DynamicBinding("otp", "vars")]` — inspect the recorded text: `INPUTS`
        carries only `mode = fast`; the DYNAMICS block names `otp`; `s3cret` absent; reload
        after each edit; migrate verified code
  - [x] `provider.py`: add `dynamics: list[DynamicBinding]` after `declarations` to both
        abstract methods; widen `inputs` to `dict[str, object]`; add the relative import
  - [x] `_request.py`: `build_fields_text` / `build_compliance_fields` gain `dynamics`;
        compute `dynamic_names`; filter `static_inputs`; render the DYNAMICS block via a new
        `_format_dynamics(dynamics)` (exact line form above, placement per the trace);
        `_format_inputs` widens to `dict[str, object]` with the `f"{name} = {value}"` line
        form; add the relative import
  - [x] `openai_provider.py`, `anthropic_provider.py`: thread `dynamics`/`inputs` through
        their builder calls; add the relative import
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest tests/llm/ -v`
      — contract tests pass
- [x] **STEP 4 (Logic tests)** in `tests/llm/test_request.py` / `tests/llm/test_provider.py`:
  - [x] `test_generation_request_carries_dynamics_and_static_inputs_only` — Setup: fake
        provider recording the composed user content; inputs `{"otp": "s3cret", "mode":
        "fast"}`, `declarations=[]`, `dynamics=[DynamicBinding("otp", "vars")]`. Assertions:
        the text contains `INPUTS:\nmode = fast` and not `s3cret`; contains `DYNAMICS:` with
        the `otp` line naming `a call input resolved fresh at every execution` and
        `DYNAMICS["otp"]`; block order STEP → INPUTS → DYNAMICS. Sufficiency: request hygiene
        — names and access forms, never values
  - [x] `test_all_dynamic_inputs_omit_the_inputs_block` — Setup: `prepared.inputs = {"otp":
        "s3cret"}`, `dynamics=[otp]`. Assertions: no `INPUTS:` block; the DYNAMICS block
        present; `s3cret` absent. Sufficiency: "empty or all-dynamic — no block"
  - [x] `test_provider_dynamics_block_parity` — Setup: identical inputs to both providers
        (fake SDK clients capturing the user text). Assertions: the user-content text parts
        are byte-identical (both use the shared builders). Sufficiency: the parity
        requirement, enforced as a test
  - [x] `test_compliance_request_carries_dynamics_block` (builder level here; the engine gate
        level is Task 7): `build_compliance_fields` with declarations and dynamics renders
        INPUTS, RESULTS, DYNAMICS in that order — DYNAMICS after RESULTS, before ATTEMPT
        HISTORY; the memory-source line reads `a memory capture`
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/llm/ -x` — fix the
      implementation until green; the pre-existing llm tests (transport retries, verdict
      parsing, block order without dynamics) must pass unchanged
- [x] **STEP 6 (Contract re-verification)**: the block order of a request WITHOUT dynamics is
      byte-identical to the baseline (static-only filtering is a no-op when `dynamics` is
      empty)
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/llm/` and `tests/llm/`
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 5: `resolve_dynamics` + the DYNAMICS write of `run_step_code`

Package `prettyplay/engine`. Contract entities: `resolve_dynamics` (new, `execution.py`),
`run_step_code` (changed, `execution.py`), the engine facade export
(`engine/__init__.py` — review fix 7). The runtime value channel: every execution of step code
resolves the current values and writes them into the module-level `DYNAMICS` dict before the
step call.

Verified traces from the design (transfer):

`resolve_dynamics`:
```
1. Input: bindings (first-reach order), vars (None — empty), memory.
2. Per binding, by source:
   - vars: a missing name (defensive, unreachable on executor paths) raises the loud
     PrettyplayError naming 'vars.{name}' — symmetric with the memory branch; otherwise
     value = vars[name]; callable(value) → value() (a TypeError/any exception from the
     callable propagates as-is); a non-callable is placed as-is with the native type.
   - memory: read memory.snapshot()[name] — a string (captures stay strings). A missing name
     (unreachable on executor paths — render checked availability and no publication
     intervenes before the step's own acceptance) raises the loud PrettyplayError naming the
     reference — the defensive direct-caller branch.
   One invocation per execution of the step code — the caller (run_step_code) owns the timing.
3. Output: dict[str, object] keyed by name — exactly what the execution writes into DYNAMICS.
   No logging, no events, no requests see these values.
```

`run_step_code` (with dynamics):
```
1. Input: code, page, keyword-only dynamics/vars/memory (all default None).
2. exec(compile(code, "<prettyplay-step>", "exec"), namespace) on the calling thread —
   namespace["step"], optionally namespace["DYNAMICS"] (the code's module-level dict).
3. dynamics non-empty: values = resolve_dynamics(dynamics, vars, memory); obtain the module
   dict — namespace.get("DYNAMICS") when it is a dict, else create and bind it (the code did
   not define it); dict.clear(); dict.update(values) — create-or-replace. The write lands
   before the step call; a settle retry re-enters this routine with a fresh namespace and
   fresh values.
4. Probe head (unchanged) when action_timeout_ms is not None.
5. page.run(target) — the whole step call inside the driver worker thread; the step function
   reads DYNAMICS["name"] at its points of use. The dict is written before page.run and only
   read inside it — no concurrent mutation.
6. Output: the step function's return as-is; exceptions propagate as-is.
dynamics empty/None → the execution is byte-identical to today (step 3 skipped).
```

**Usages relevant to this task:**
- `memory` (from `prettyplay/engine/renderer/.usages/`): "Dynamic reads at execution" — the
  memory branch reads the latest published capture (a string).
- `taxonomy`: `PrettyplayError` for the defensive missing-name errors.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 5 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/test_execution.py`: `resolve_dynamics`
      importable from `prettyplay.engine` and listed in `__all__`; its signature is
      `(bindings: list[DynamicBinding], vars: dict[str, object] | None, memory: StepMemory)
      -> dict[str, object]` (inspect); `run_step_code` declares keyword-only parameters
      `dynamics`, `vars`, `memory` all defaulting to `None` (inspect) (expected to fail)
- [x] **STEP 2 (Implementation)** in `prettyplay/engine/execution.py`:
  - [x] **REPL cycle (M-R1–M-R3)**: with the fake page double and a `StepMemory` publishing
        `{"item": "Book"}`, exec `DYNAMICS = {"item": "stale", "junk": "leftover"}\ndef
        step(page): ...` through `run_step_code` with `dynamics=[DynamicBinding("item",
        "memory")]` — observe the return: `"Book"` seen, `"junk"` gone (clear+update); call
        the closure twice with a callable counter — two fires; reload after each edit;
        migrate verified code
  - [x] Implement `resolve_dynamics` per the trace (relative imports:
        `from .renderer import DynamicBinding, StepMemory` — M-C3); Google docstring (M-C7)
  - [x] Extend `run_step_code` with the keyword-only `dynamics`/`vars`/`memory` and the
        create-or-replace DYNAMICS write (algorithm above); `dynamics` empty/None → the
        routine is byte-identical to today; update the docstring
  - [x] `prettyplay/engine/__init__.py`: `from .execution import resolve_dynamics` + the
        `__all__` entry (the facade exports every routine of the cell contract)
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/test_execution.py -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** in `tests/engine/test_execution.py` — the design's scenarios,
      verbatim:
  - [x] `test_run_step_code_writes_resolved_values_before_the_step_call` — Setup: fake
        `PageFacade`; `memory.publish({"item": "Book"})`; code
        `DYNAMICS = {"item": "stale", "junk": "leftover"}\ndef step(page):\n    return
        {"seen": DYNAMICS["item"], "residue": "junk" in DYNAMICS}`; bindings
        `[DynamicBinding("item", "memory")]`. Input: `run_step_code(code, page,
        dynamics=bindings, vars=None, memory=memory)`. Assertions: the return is
        `{"seen": "Book", "residue": False}` — the stale value is gone (update) and the
        unmentioned key too (clear): replace, not merge. Sufficiency: the DYNAMICS write
        lands before the call with create-or-replace semantics — the only test
        distinguishing replace from merge (review fix 3)
  - [x] `test_callable_dynamic_fires_once_per_execution` — Setup: fake page; a counter
        closure `make = lambda: values.pop(0) if values else "x"`; code reading
        `DYNAMICS["otp"]` once. Input: two invocations of `partial(run_step_code,
        dynamics=[otp_binding], vars={"otp": counter}, memory=memory)` with the same code.
        Assertions: counter fired twice; each execution's observed value matches the
        respective sample. Sufficiency: per-execution freshness
  - [x] `test_memory_dynamic_reads_latest_published_capture` — Setup: memory; code returning
        `DYNAMICS["item"]`. Input: execute (capture `"Book"`); `memory.publish({"item":
        "Tome"})`; execute again. Assertions: first return `"Book"`, second `"Tome"`.
        Sufficiency: a republished capture is what a subsequent execution observes
  - [x] `test_non_string_dynamic_keeps_native_type` — Setup: `vars={"total": 199.95}`; code
        `return {"t": type(DYNAMICS["total"]).__name__}`. Assertions:
        `result["t"] == "float"`. Sufficiency: no stringification on the dynamic channel
  - [x] `test_callable_exception_propagates_as_is` — Setup: a callable raising
        `RuntimeError("boom")`; bindings referencing it. Assertions: `RuntimeError("boom")`
        propagates unchanged (no wrapping, no translation). Sufficiency: the honesty
        requirement of `resolve_dynamics`
  - [x] `test_dynamics_dict_created_when_code_defines_none` — Input: code without any
        `DYNAMICS` definition executed with dynamics. Assertions: the step function still
        reads the written values (the executor created and bound the dict). Sufficiency:
        create-or-replace covers the taught and the untaught forms
  - [x] `test_resolve_dynamics_missing_vars_name_raises_loudly` (defensive branch, design
        Errors section): direct call with a vars-source binding whose name is absent from
        `vars` → `PrettyplayError` naming `'vars.{name}'`
  - [x] `test_resolve_dynamics_missing_memory_name_raises_loudly` (defensive branch): direct
        call with a memory-source binding unpublished in memory → `PrettyplayError` naming the
        reference (review fix 6 — symmetric with the vars branch)
  - [x] `test_no_dynamics_execution_is_byte_identical` — all pre-existing `run_step_code`
        tests (fake page, plain code, no keyword arguments) pass unchanged (the regression
        net; the None-defaults contract)
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/test_execution.py
      tests/engine/ -x` — fix the implementation until green
- [x] **STEP 6 (Contract re-verification)**: `from prettyplay.engine import
      resolve_dynamics, run_step_code` works; the probe-head behavior (probe bounds, finally
      restore) is unchanged
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/execution.py`,
      `prettyplay/engine/__init__.py`, `tests/engine/test_execution.py`
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 6: `check_step_code` rule 6a — DYNAMICS defined but never read

Package `prettyplay/engine`. Contract entity: `check_step_code` (changed, `preflight.py`).
One-directional dead-weight rule, non-overlapping with the step-7 name-resolution rule.

Verified trace from the design (transfer):

```
1. Parse; existing checks 1–6 unchanged.
2. New 6a: scan tree.body (module level only) for Assign/AnnAssign/AugAssign targets that
   are ast.Name with id DYNAMICS — defined; collect ast.Name Load ids anywhere — loaded.
   defined and "DYNAMICS" not in loaded → violation. A load bound nowhere is already covered
   by the flat name-resolution rule of step 7; a candidate that neither defines nor reads
   DYNAMICS is judged by the compliance gate alone.
3. Output: the violation text
   `preflight violation: the module defines DYNAMICS but never reads it — remove the dict or read it as DYNAMICS["name"]`,
   or None.
```

**Usages relevant to this task:**
- `generation` (from `prettyplay/engine/.usages/`): the pre-flight extension is documented
  there (already current).
- `conventions` (M-C6/M-C7): the new branch follows the blank-line and docstring rules.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 6 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/test_preflight.py`: `check_step_code`
      returns the exact violation text above for a candidate defining module-level `DYNAMICS`
      without reading it (expected to fail)
- [x] **STEP 2 (Implementation)**:
  - [x] **REPL cycle (M-R1–M-R3)**: evaluate `check_step_code` in the REPL on the three
        shapes — defined+unread (violates), defined+read (passes), read-only (the step-7
        name rule fires, not 6a) — before migrating the branch into `preflight.py`
  - [x] Implement rule 6a in `prettyplay/engine/preflight.py` per the trace: module-level
        binding scan (`tree.body` only — `Assign`/`AnnAssign`/`AugAssign` targets that are
        `ast.Name` with id `DYNAMICS`), Load-id collection anywhere, the one-directional
        verdict, the exact violation text
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/test_preflight.py -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** — the design's scenarios, verbatim:
  - [x] `test_preflight_rejects_dynamics_defined_not_read` — Setup: candidate
        `DYNAMICS = {}\ndef step(page):\n    page.locator("#x").click()`. Assertions: the
        violation names `DYNAMICS`; outcome preflight blocked in the loop (the candidate
        never executes). Sufficiency: rule 6a — the dead-weight channel definition
  - [x] `test_preflight_allows_dynamics_defined_and_read` — Input: the same code plus a
        `DYNAMICS["otp"]` read. Assertions: `check_step_code` returns `None` (other rules
        satisfied). Sufficiency: the rule is one-directional — legitimate use passes
  - [x] `test_preflight_read_without_definition_stays_the_name_rule` — Input: code reading
        `DYNAMICS["x"]` with no module-level definition. Assertions: the existing
        undefined-name violation fires (step 7), not 6a. Sufficiency: no double-jeopardy
        drift between the two rules
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/test_preflight.py
      -x` then the full engine set — fix until green
- [x] **STEP 6 (Contract re-verification)**: rules 1–6 and 7–8 unchanged (the pre-existing
      preflight tests pass untouched); the gate still fails open on analysis errors
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/preflight.py` and
      `tests/engine/test_preflight.py`
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 7: `StepGenerator` threading + `check_step_compliance` + the frozen prompt mirrors

Package `prettyplay/engine`. Contract entities: `StepGenerator.generate`/`.regenerate`
(changed, `generator.py`), `check_step_compliance` (changed, `compliance.py`), the
`SYSTEM_PROMPT` and `COMPLIANCE_PROMPT` frozen mirrors. The generator's constructor-built
`self._execute_candidate` partial cannot carry per-step dynamics — it is replaced by a
per-candidate `_runner(prepared, memory)` closure.

Verified trace from the design (transfer):

```
1. _request passes dynamics=prepared.dynamics to provider.generate_step_code beside
   inputs=prepared.inputs, declarations=prepared.declarations. Port signature (llm
   CODEMANIFEST, Task 4) matches the call.
2. _timed_settle(code, page, window, prepared, attempt, memory) logs the observability lines
   (hygiene rendering, below) and runs settle(self._runner(prepared, memory), code, page,
   window).
3. _runner(prepared, memory) builds the per-execution closure: keyword-only
   dynamics/vars/memory, plus the probe bounds when probe_timeout is configured (replacing
   the constructor-built self._execute_candidate, which cannot carry per-step dynamics).
   Probe semantics preserved; closure rebuilt per candidate; settle retries re-invoke it.
4. check_step_compliance(...) passes prepared — the gate renders the DYNAMICS block from
   prepared.dynamics through the port. Gate/request coherence.
```

Hygiene rendering (design, verbatim): `dynamic_names = {b.name for b in prepared.dynamics}`;
the line renders each binding of `prepared.inputs` in order — `name = <dynamic>` for dynamic
names, `name = {value!r}` otherwise; the event's `inputs` mapping copies static values and
maps dynamic names to the `"<dynamic>"` string; fires under the unchanged
`if prepared.inputs:`. All three loop bodies (`_generation_loop`, `_healing_loop`,
`_funded_regeneration`) thread `memory` into `_timed_settle` — already in scope at every call
site.

Lockstep mirrors (design's Additional Instructions, verbatim): `.goga/usages/prompts/
step_generation.md` is already updated — copy its section byte-identically into
`generator.SYSTEM_PROMPT` and `steering.SYSTEM_PROMPT`; copy the engine CODEMANIFEST
`compliance_prompt` value byte-identically into `compliance.COMPLIANCE_PROMPT`. All four
artifacts teach the `<dynamic:NAME>` placeholder, the DYNAMICS block and the
`DYNAMICS["name"]` access form; no clause names a forbidden alternative channel
(positive-only, owner decision 2026-12-09). M-L5: never rewrap the constants (configured
E501 ignores).

**Usages relevant to this task:**
- `system_prompt`: the single source of the generation system prompt — the mirrors copy it
  byte-identically (lockstep rule).
- `compliance_prompt`: the verdict system prompt — the mirror copies the two DYNAMICS lines
  byte-identically.
- `playwright` (from `prettyplay/skills`): the packaged skill threading — unchanged.
- `generation` / `healing` (engine practices): the DYNAMICS channel documentation for engine
  consumers.
- `classification`: the classification paths are unchanged by this task.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 7 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/test_generator.py`,
      `tests/engine/test_compliance.py`: `_request` (or the provider double's recorded call)
      receives `dynamics=prepared.dynamics` beside `inputs`/`declarations`;
      `check_step_compliance` passes `dynamics` to the provider port (fake port records the
      kwargs) (expected to fail)
- [x] **STEP 2 (Implementation)** in `prettyplay/engine/generator.py` and
      `prettyplay/engine/compliance.py`:
  - [x] **REPL cycle (M-R1–M-R3)**: with the fake provider and fake page, drive one
        generation through the loop — observe the recorded request text (DYNAMICS block
        present), the INFO inputs line (`otp = <dynamic>`), the `step_inputs` event payload
        (`"<dynamic>"` string); after each edit reload and re-run; migrate verified code
  - [x] `_request(...)`: pass `dynamics=prepared.dynamics` to
        `provider.generate_step_code`
  - [x] Replace the constructor-built `self._execute_candidate` with
        `_runner(prepared, memory)` — `partial(run_step_code, dynamics=prepared.dynamics or
        None, vars=prepared.inputs or None, memory=memory)` plus the probe bounds when
        configured; delete the constructor partial
  - [x] `_timed_settle(code, page, window, prepared, attempt, memory)`: hygiene rendering
        then `settle(self._runner(prepared, memory), code, page, window)`; update the three
        call sites (`_generation_loop`, `_healing_loop`, `_funded_regeneration`) to thread
        `memory`
  - [x] Hygiene rendering per the verbatim spec above (the inputs line and the
        `step_inputs` event; `caplog`-assertable at INFO on the `prettyplay` logger)
  - [x] `check_step_compliance`: pass `dynamics=prepared.dynamics` to
        `provider.check_instruction_compliance`
  - [x] `SYSTEM_PROMPT` mirror: copy the `system_prompt` practice section byte-identically
        (the three DYNAMICS additions); `COMPLIANCE_PROMPT` mirror: copy the engine
        CODEMANIFEST `compliance_prompt` value byte-identically (the DYNAMICS input line and
        the `DYNAMICS["name"]` read rule)
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/test_generator.py tests/engine/test_compliance.py -v` — contract tests
      pass
- [x] **STEP 4 (Logic tests)** — the design's scenarios, verbatim:
  - [x] `test_inputs_line_renders_dynamic_marker` — Setup: generator with
        `prepared.inputs = {"mode": "fast", "otp": "s3cret"}` (insertion order — mode
        first), `dynamics=[otp]`; `caplog` at INFO on `prettyplay`. Input: `_timed_settle`
        runs. Assertions: the `inputs:` line is exactly `mode = 'fast', otp = <dynamic>`;
        the `step_inputs` event's `inputs` is `{"mode": "fast", "otp": "<dynamic>"}`; the
        string `s3cret` appears in neither record. Sufficiency: observability hygiene — the
        resolved value never appears (review fix 2 pins the order)
  - [x] `test_compliance_request_carries_dynamics_block` (engine gate level) — Setup: fake
        provider; `prepared` with declarations and dynamics. Input:
        `check_step_compliance(config_with_gate, provider, prepared, "action", code, [],
        "reg")`. Assertions: the recorded text block order — INSTRUCTIONS, STEP TYPE+STEP,
        INPUTS, RESULTS, DYNAMICS, PAGE STRUCTURE, CODE. Sufficiency: gate coherence with
        the generation request
  - [x] `test_generation_request_carries_dynamics_through_the_generator` — the generator's
        `_request` path threads `prepared.dynamics` into the recorded provider call (the
        port-level text was pinned in Task 4; this pins the engine-side threading)
  - [x] Regression: the pre-existing generator/compliance/healer tests pass (the loop
        semantics without dynamics are unchanged; the constructor partial removal keeps the
        probe behavior)
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/ -x` — fix the
      implementation until green
- [x] **STEP 6 (Contract re-verification)**: the provider unavailability paths, budget
      accounting, compliance-gate re-ask/degrade semantics are untouched; a request without
      dynamics renders byte-identically to the baseline
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/generator.py`,
      `prettyplay/engine/compliance.py` and the touched test files (M-L5 — the mirrors are
      never rewrapped)
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 8: Groups — any-typed trace `vars` and the recovery row dynamics

Package `prettyplay/engine/groups`. Contract entities: `GroupStepOutcome.vars` (changed,
`outcome.py`), `GroupRecovery.recover` row step 5 (changed, `recovery.py`).

Verified trace from the design (transfer):

```
1. Row step: render_step(trace.sentence, trace.step_type, memory, trace.vars) — any-typed
   vars recorded verbatim at the original call; the availability check re-runs against the
   current memory; a PrettyplayError from an unpublished capture surfaces as that step's
   loud failure (never silently skipped). Contract Algorithm step 5.
2. fresh.dynamics threads into generator.regenerate with the fresh identity; every candidate
   execution resolves values inside run_step_code (the _runner closure of the healing loop).
   Identical channel as every generation path.
3. GroupStepOutcome.vars carries the original any-typed bindings; render() outputs
   instruction/outcome/URL only — callables never render.
```

The recovery already calls `render_step(trace.sentence, trace.step_type, memory,
trace.vars)` (line ~341) — after Tasks 3, 5 and 7 the availability check, the any-typed
bindings and the dynamics threading hold by construction; this task widens the model,
verifies the surfacing rule and pins the behavior with tests.

**Usages relevant to this task:**
- `rendering` (from `prettyplay/engine/renderer/.usages/`): the row re-render patterns.
- `recovery` (the cell's own practice, already current): cycle item 3 documents the row
  design.
- `memory` / `validation`: per-step capture publication and result acceptance of the row —
  unchanged.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 8 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/groups/test_outcome.py`: the
      `GroupStepOutcome` field annotation of `vars` is `dict[str, object]` (inspect
      `model_fields`); update any existing `vars` typing assertion that pins the old
      string-only shape (expected to fail)
- [x] **STEP 2 (Implementation)**:
  - [x] **REPL cycle (M-R1–M-R3)**: construct a `GroupStepOutcome` with
        `vars={"otp": sentinel_callable}`; render it (`render()`) — no `otp` text in the
        output; reload after the edit; migrate
  - [x] `prettyplay/engine/groups/outcome.py`: widen `vars` to `dict[str, object]` (docstring
        update; `render()` untouched — vars never render)
  - [x] Verify `recovery.py` row step: the re-render call passes `trace.vars` (already
        present); the availability error propagates as that step's loud failure (no swallow
        anywhere in the row loop); `regenerate` receives the fresh `prepared` (dynamics ride
        it after Task 7) — adjust only if the verification shows a gap
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/groups/ -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** in `tests/engine/groups/test_recovery.py` /
      `test_outcome.py` — the design's scenarios, verbatim:
  - [x] `test_row_regeneration_carries_dynamics` — Setup: recovery with a fake generator
        recording `prepared`; a trace whose sentence carries `{% dynamic item %}` and memory
        holding `item`. Input: a recoverable diagnosis reaches the row step. Assertions: the
        recorded `prepared.dynamics` equals the fresh render's bindings; the fresh identity
        derives from the fresh addressing text. Sufficiency: the group recovery threads the
        dynamic channel exactly as generation does
  - [x] `test_group_trace_records_any_typed_vars_verbatim` — Setup: a group step with
        `vars={"otp": sentinel_callable}` executed (fake engine). Assertions:
        `trace.vars["otp"] is sentinel_callable`; `trace.render()` output contains no `otp`
        text. Sufficiency: trace widening without request leakage
  - [x] `test_row_re_render_unpublished_capture_fails_as_that_steps_failure` — Setup:
        recovery row where an earlier step's sentence references a memory capture that the
        current memory no longer guarantees (fresh memory without the name). Assertions:
        `PrettyplayError` naming the reference — raised as that step's own failure, never
        silently skipped, never a group-level swallow. Sufficiency: the loud row-
        availability rule
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/groups/ -x`
      then the full suite — fix until green
- [x] **STEP 6 (Contract re-verification)**: the row scope/addressing rules, cycle bounds
      and verdict mapping are untouched; `render()` keeps its exact three-line form
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/groups/` and
      `tests/engine/groups/`
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 9: Steering — the dialog threads the dynamic channel

Package `prettyplay/engine/steering`. Contract entity: `StepSteering.steer` (changed,
`steering.py`).

Verified trace from the design (transfer):

```
1. Guided request: dynamics=prepared.dynamics beside inputs/declarations (step 4).
2. Turn execution (step 6): run_step_code(code, page, dynamics=prepared.dynamics or None,
   vars=prepared.inputs or None, memory=memory) — the current values resolve before the step
   call; the settle window never re-arms (unchanged).
3. The banner carries prepared.instruction — a dynamic position shows <dynamic:NAME>; a
   resolved value is never shown, logged or sent. Value-hygiene Requirement.
```

The `SYSTEM_PROMPT` mirror of `steering.py` gains the three practice additions byte-identically
(same lockstep copy as Task 7 — the practice file is already updated).

**Usages relevant to this task:**
- `system_prompt`: the mirror lockstep copy (byte-identical; M-L5 never rewrap).
- `group_framing`: the group framing of guided requests — unchanged.
- `memory` / `validation`: the publication point and result validation of an accepted turn —
  unchanged.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 9 in the session
- [x] **STEP 1 (Contract tests)** in `tests/engine/steering/test_steering.py`: the guided
      request recorded by the fake provider receives `dynamics=prepared.dynamics`; the turn
      execution reaches `run_step_code` with the dynamic inputs (mock/patch the call and
      record kwargs) (expected to fail)
      (done: `test_guided_request_carries_the_dynamic_bindings` +
      `test_turn_execution_carries_the_dynamic_inputs`; the FakeProvider double now records
      the `dynamics` kwarg; the turn test failed red on the bare call before the fix — the
      guided-request half already threaded with Task 7's port alignment and is now pinned)
- [x] **STEP 2 (Implementation)** in `prettyplay/engine/steering/steering.py`:
  - [x] **REPL cycle (M-R1–M-R3)**: drive the dialog with scripted stdin
        (`guidance\ny\nquit`), the fake provider returning code that reads
        `DYNAMICS["otp"]`, `vars={"otp": "111"}` — observe the recorded request (DYNAMICS
        block, no `"111"`), the banner (`<dynamic:otp>`), the successful turn; reload after
        each edit; migrate
  - [x] Step 4 (guided request): pass `dynamics=prepared.dynamics` beside
        inputs/declarations
        (already present from Task 7's port alignment — verified in the REPL drive and
        pinned by the new contract test)
  - [x] Step 6 (turn execution): `run_step_code(code, page, dynamics=prepared.dynamics or
        None, vars=prepared.inputs or None, memory=memory)` — replaces the bare call; the
        settle window never re-arms (unchanged)
  - [x] `SYSTEM_PROMPT` mirror: copy the practice section byte-identically (three additions)
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/engine/steering/ -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** — the design's scenario, verbatim:
  - [x] `test_steering_turn_resolves_dynamics` — Setup: steering with scripted stdin
        (`guidance\ny\nquit`), fake provider returning code that reads `DYNAMICS["otp"]`,
        `vars={"otp": "111"}`, memory. Input: `steering.steer(failure, identity,
        prepared_with_dynamics, ...)`. Assertions: the turn succeeds; the recorded request
        text contains the DYNAMICS block and not `"111"`; the banner shows `<dynamic:otp>`.
        Sufficiency: the dialog's own execution and request surfaces
        (request-surface pin: the recorded call carries the bindings and the placeholder
        instruction — the composed block text is the port layer's Task 4 pin; hygiene
        asserted on banner, stdout and caplog)
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/engine/steering/ -x`
      then the full suite — fix until green
      (done: 66 steering tests; full suite 1721 passed, 3 skipped, 0 failed — the two
      remaining pre-existing baseline failures, the steering mirror lockstep and the
      `test_groups_integration` aggregate, closed with this task)
- [x] **STEP 6 (Contract re-verification)**: the dialog's exit paths, history records, gate
      and write-back semantics are untouched; a stuck step without dynamics behaves
      byte-identically
      (done: all pre-existing steering tests pass — one shape-pinning update: the recorded
      request key set gains `dynamics`, the double's recording, not behavior)
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/engine/steering/` and
      `tests/engine/steering/` (M-L5)
      (done: ruff check clean, format clean on both paths)
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 10: Root facade — any-typed `vars`, mapping-only validation, executor replay closure

Package `prettyplay` (root). Contract entities: `PrettyPlay.step`/`.expect` (`scenario.py`),
`StepGroup.step`/`.expect` (`groups.py`), `StepExecutor.execute` (`executor.py`), the shared
`_validate_vars` (`groups.py`).

Verified traces from the design (transfer):

`_validate_vars`:
```
1. vars non-None: isinstance(vars, dict) else the loud PrettyplayError naming the parameter,
   the received value and the allowed form (a mapping of input names to values,
   keyword-only). The per-value string check is deleted.
2. Values of any type pass through untouched — a callable is never invoked by the facade;
   dynamic references resolve it at every execution. Previously passing string-only calls
   behave identically (strings are a subset); the owner-approved behavior change is the
   relaxation itself.
```

`StepExecutor.execute` (replay with dynamics):
```
1. Input: vars: dict[str, object] | None from the facade/group (validated: mapping only).
2. render_step — the availability check runs here, with the other authoring errors, before
   the cache lookup and the strict miss. Contract Algorithm step 2 extension.
3. Identity from prepared.addressing_text (dynamic tags verbatim → value-independent
   address). One cache entry per template across values.
4. Replay hit: settle(partial(run_step_code, dynamics=prepared.dynamics or None,
   vars=prepared.inputs or None, memory=self._memory), cached.code, page, window) — every
   settle re-execution resolves the current values anew. Closure carries the dynamic inputs;
   callable re-invoked per retry; memory reads the latest capture.
5. Output: validated captures publish through self._memory; failures route unchanged.
Strict mode shape unchanged: a miss still fails immediately; the authoring error precedes it.
```

Implementation notes: `functools.partial` import in `executor.py`; `_append_group_trace`
unchanged in code — `vars=prepared.inputs` now any-typed by the widened models; signature
widenings + docstring rewrites in `scenario.py` and `groups.py`.

**Usages relevant to this task:**
- `rendering` / `memory` / `validation` (from `prettyplay/engine/renderer/.usages/`): the
  render point, the test memory and the result acceptance of the executor.
- `taxonomy`: `PrettyplayError` — the facade authoring-error enumeration now includes the
  dynamic-reference-to-unavailable-name and the cross-source collision (root CODEMANIFEST).
- `addressing` (from `prettyplay/cache/.usages/`): the value-independent address — the
  verbatim tag in the addressing text.
- `recovery` / `generation` / `healing`: the delegation paths — unchanged.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] **STEP 0 (Declaration)**: declare Task 10 in the session
- [x] **STEP 1 (Contract tests)** in `tests/test_scenario.py`, `tests/test_executor.py`: the
      `step`/`expect` signatures (facade and group) and `execute` declare
      `vars: dict[str, object] | None` (inspect); a non-mapping `vars` raises
      `PrettyplayError` naming the parameter, the received value and the allowed form
      (expected to fail)
- [x] **STEP 2 (Implementation)**:
  - [x] **REPL cycle (M-R1–M-R3)**: with the recording-executor double, call
        `web.step("fill the code {% dynamic vars.otp %}", vars={"otp": sentinel, "n": 7})` —
        observe the executor receiving the mapping untouched; call with `vars=["not", "a",
        "mapping"]` — the loud error; reload after each edit; migrate
  - [x] `prettyplay/groups.py` `_validate_vars`: keep only the mapping check with the
        widened message (the per-value string check is deleted); widen the `step`/`expect`
        signatures and docstrings
  - [x] `prettyplay/scenario.py`: widen `step`/`expect` `vars` annotations + docstrings
        (the dynamic-parameters paragraph of the contract)
  - [x] `prettyplay/executor.py`: widen `execute`'s `vars` annotation + docstring; the
        replay hit builds `partial(run_step_code, dynamics=prepared.dynamics or None,
        vars=prepared.inputs or None, memory=self._memory)` for the settle call
        (`functools.partial` import); the render and identity steps unchanged (Task 3 made
        them dynamic-aware)
- [x] **STEP 3 (Interface verification)**: `/opt/project/bin/python -m pytest
      tests/test_scenario.py tests/test_executor.py -v` — contract tests pass
- [x] **STEP 4 (Logic tests)** — the design's scenarios, verbatim:
  - [x] `test_facade_accepts_any_typed_vars` — Setup: `PrettyPlay` double with a recording
        executor; a call-local sentinel callable. Input:
        `web.step("fill the code {% dynamic vars.otp %}", vars={"otp": sentinel, "n": 7})`.
        Assertions: the executor saw `vars["otp"] is sentinel` and `vars["n"] == 7`; no
        raise. Sufficiency: the owner-approved relaxation — previously rejected calls now
        pass through verbatim (the callable never invoked by the facade)
  - [x] `test_non_mapping_vars_fails_loudly` — Setup: facade double. Input:
        `web.step("x {{ vars.a }}", vars=["not", "a", "mapping"])`. Assertions:
        `PrettyplayError` naming the parameter, the received value and the allowed form; the
        executor is never reached. Sufficiency: the surviving validation ring of the
        relaxation
  - [x] `test_strict_mode_availability_precedes_the_strict_miss` — Setup: strict executor
        with an empty cache; the unavailable dynamic sentence. Input: `execute(...)`.
        Assertions: `PrettyplayError` (not `IncurableStepError`); the strict-miss reason
        never fires. Sufficiency: the ordering guarantee of the root contract (authoring
        errors first)
  - [x] `test_replay_closure_carries_dynamics` — Setup: executor with real cache holding a
        step whose code reads `DYNAMICS["otp"]`; `vars={"otp": "111"}`; the sentence carries
        `{% dynamic vars.otp %}`. Input: `executor.execute(...)` twice with different otp
        values. Assertions: both replays succeed with their own value; no provider call;
        the executor's `step_inputs`-family records never contain `"111"` (see the hygiene
        test of Task 7). Sufficiency: the executor-side threading of the channel into
        cached replay
- [x] **STEP 5 (Debugging)**: `/opt/project/bin/python -m pytest tests/test_scenario.py
      tests/test_executor.py tests/test_groups_integration.py -x` then the full suite — fix
      until green; string-only `vars` calls behave identically (regression)
- [x] **STEP 6 (Contract re-verification)**: the facade `__all__` and re-exports unchanged;
      the traceback-folding guarantee and the scope rings untouched
- [x] **STEP 7 (Lint)**: M-L2 + M-L3 on `prettyplay/scenario.py`, `prettyplay/groups.py`,
      `prettyplay/executor.py` and the touched test files
- [x] **STEP 8 (Completion)**: checkboxes; full suite green; → REVIEW → APPROVAL → commit
      (M-G2) → NEXT TASK

### Task 11: Integration tests — the dynamic channel end to end

Cross-cell integration (M-T1/M-T2: directly in `tests/`): renderer → executor → cache →
generation/replay, with the fake provider and the fake page. The headline acceptance
criterion of the whole change lands here: one cache entry across different values.

**Usages relevant to this task:**
- `generation` (from `prettyplay/engine/.usages/`): the DYNAMICS channel documentation for
  engine consumers.
- `addressing` (from `prettyplay/cache/.usages/`): the verbatim tag in the address — one
  entry per template.
- `validation` / `memory`: the acceptance and publication flow of the executed steps.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] Create/extend the integration test file `tests/test_dynamics_integration.py`
      (mirroring the existing `tests/test_integration.py` fixture discipline: fake provider
      doubles, fake `PageFacade`, `StepMemory`, `caplog` at INFO on `prettyplay`)
      (done: local `RecordingProvider`/`FakePage` doubles and the `installed_test` helper
      mirror the parent file's discipline; the memory assertions ride the executor's
      `StepMemory` snapshot)
- [x] Test cross-entity interaction: `test_one_cache_entry_across_different_values` —
      Setup: engine-level integration with a fake provider counting `generate_step_code`
      calls and a real `StepCache` in `tmp_path` (M-T7 file I/O). Input:
      `web.step("enter {% dynamic vars.otp %}", vars={"otp": "111"})` then the same template
      with `vars={"otp": "222"}`. Assertions: one provider call total; the cache directory
      holds one step file; run 2's executed code is the cached code. Sufficiency: the
      headline acceptance criterion — replay without a model call
      (done: one generation request, exactly one step file under the tag-verbatim address,
      both values observed through `DYNAMICS`, the file loads back the generated code)
- [x] Test cross-entity interaction: `test_dynamic_channel_end_to_end` — a facade-level step
      with a callable `vars` input and a memory-capture dynamic reference: generation (fake
      provider taught to emit `DYNAMICS["..."]`-reading code) → execution (values resolved
      per execution) → capture publication → cached replay with a changed value — every
      stage observes the current value; no resolved value in any caplog record
      (done: capture reads its value off the fake page (`page.item_name()`), so the fixture
      code embeds no value; the callable fired once per execution, the replay re-resolved,
      and the only caplog record naming the captured value is the sanctioned
      `captured: name = 'Book'` publication — the otp samples appear nowhere)
- [x] Test edge case: `test_no_dynamics_end_to_end_is_byte_identical` — the pre-existing
      integration tests (the full-suite regression net of Tasks 3–10) pass unchanged; a
      dynamics-free template produces byte-identical requests and executions to the baseline
      recorded in Task 1
      (done: the composed `build_fields_text(..., dynamics=[])` output equals the pre-change
      section grammar byte for byte, no DYNAMICS block; the identical render replays without
      a provider call)
- [x] Run validation: `/opt/project/bin/python -m pytest tests/test_dynamics_integration.py
      -v` then `/opt/project/bin/python -m pytest tests/ -x` (full suite green)
      (done: 3 passed on the new file; full suite 1728 passed, 3 skipped, 0 failed)
- [x] Lint: M-L2 + M-L3 on `tests/test_dynamics_integration.py`
      (done: ruff check clean on `prettyplay/` and the file; format applied and re-verified;
      the two `.usages` markdown artifacts stay in the untouched Task 1 baseline)

### Task 12: Documentation, compatibility record and final validation (infrastructure)

The docs pages are task scope (not DSL artifacts). The compatibility record preserves the
owner approval for the compatibility guard. The final validation closes the plan.

**Usages relevant to this task:**
- `conventions` (M-L4): the commit gate of the final state.
- `rendering` / `generation` / `addressing` practices — the factual sources the docs pages
  restate for engineers.

**CRITICAL: `CODEMANIFEST` files — read-only contract definitions. Do NOT modify them. If implementation does not match the contract, fix the implementation — never fix the contract.**

- [x] `docs/guides/writing-steps.md`: the target example, the tag grammar, the availability
      errors, the any-typed vars, the callable inputs, the cache-address stability
      (done: the "Dynamic references — values that resolve at execution" section with the
      fetch_otp example, the grammar/availability/collision errors, the any-typed mapping-only
      `vars`, the once-per-execution callable rule and its static-interpolation footgun, the
      verbatim-tag address stability; the templates/`vars` paragraphs, the parameters bullet,
      "What you see" hygiene and the Limitations note updated to match)
- [x] `docs/reference/step-cache.md`: the verbatim tag in the address — one entry per
      template; replay resolves values at execution
      (done: the addressing-text bullet and the one-template-one-entry example; the
      self-contained-code paragraph gains the declared dynamic exception — the module-level
      `DYNAMICS` dict, fresh values per execution, nothing embedded or expired; the file
      format names the dict)
- [x] `docs/reference/llm-providers.md`: the DYNAMICS block placement, the line form, the
      INPUTS static-only filtering, the value hygiene
      (done: the dynamics-parity paragraph — placement after RESULTS (after INPUTS when no
      declarations), the `- otp — a call input resolved fresh at every execution; read it as
      DYNAMICS["otp"]` line form, the static-only/all-dynamic INPUTS filtering, the
      never-a-value rule, the empty-list byte-identity; the compliance block order and the
      example call gain `dynamics`)
- [x] Compatibility record: write `.goga/history/2026/dynamic-vars/compatibility.md`
      recording the owner approval (2026-12-09) of the any-typed `vars` relaxation — the
      compatibility guard will flag previously rejected calls becoming accepted
      (done: full checklist report — one breaking dimension, semantic-only, owner-approved;
      every other checkbox YES)
- [x] Full-suite validation: `/opt/project/bin/python -m pytest tests/ -x` — all green
      (done: 1728 passed, 3 skipped — the Task 11 count holds)
- [x] Lint and format gate: `/opt/project/bin/ruff check prettyplay/` and
      `/opt/project/bin/ruff format --check prettyplay/` (M-L3 scope) — clean
      (done: ruff check 0 findings; format --check — all 73 `.py` files clean, the only two
      flags are the pre-existing Task 1 baseline `.usages` markdown artifacts, untouched per
      the recorded scope; this task changed no file under `prettyplay/`)
- [x] Contract hygiene: `goga lint` (13 cells, 0 errors) and `goga schema` (single new edge,
      no cycles)
      (done: 13 cells, 0 errors; schema exits clean — the contracts are the read-only files
      Task 1 verified the edge on; the runtime mirror confirmed: the relative
      `from ..engine.renderer import DynamicBinding` present in all four llm modules)
- [x] Facade check: `/opt/project/bin/python -c "from prettyplay.engine.renderer import
      DynamicBinding; from prettyplay.engine import resolve_dynamics; import prettyplay;
      print('facades ok')"`
      (done: prints `facades ok`; the four root re-exports import too)
- [x] Final commit (M-G1/M-G2) on `dynamic-vars`
      (done: this commit, created after the green suite and the clean gates in this session)

---

## Validation Commands

All commands run inside the project venv (M-C9 — Task 1 bootstrapped it; `/opt` was not
creatable, so the venv lives at `/home/goga/venvs/project` — substitute
`/home/goga/venvs/project/bin/...` wherever `/opt/project/bin/...` appears):

- `/opt/project/bin/python -m pytest tests/ -x`: Run all tests (the full regression net)
- `/opt/project/bin/python -m pytest tests/<path>/test_<name>.py -v`: Run a specific test
  file (M-T1 mirror paths)
- `/opt/project/bin/ruff check prettyplay/`: Lint check (M-L2 — every task)
- `/opt/project/bin/ruff format --check prettyplay/`: Format check (M-L3 — changed-files
  scope; baseline recorded in Task 1)
- `/opt/project/bin/python -c "from prettyplay.engine.renderer import DynamicBinding; from prettyplay.engine import resolve_dynamics; import prettyplay"`:
  Facade accessibility of the new exports
- `goga lint`: Contract hygiene (13 cells, 0 errors)
- `goga schema`: Import-graph validation (the single new edge
  `prettyplay/llm → prettyplay/engine/renderer`, no cycles)

---

## Completion Criteria

- [x] Every contract entity is implemented in the correct `location` (`render.py`,
      `execution.py`, `preflight.py`, `generator.py`, `compliance.py`, `outcome.py`,
      `recovery.py`, `steering.py`, `executor.py`, `scenario.py`, `groups.py`,
      `provider.py`, `openai_provider.py`, `anthropic_provider.py`, `_request.py`,
      the two touched `__init__.py` facades)
- [x] Every contract entity is accessible from its facade (`DynamicBinding` from
      `prettyplay.engine.renderer`; `resolve_dynamics` from `prettyplay.engine`)
- [x] Properties and methods match the declared API (signatures verified by the contract
      tests of each task)
- [x] Descriptions are reflected in behavior (availability ordering, first-reach bindings,
      create-or-replace DYNAMICS write, static-only INPUTS, block placement, hygiene
      rendering, value independence of the address)
- [x] Contract dependencies are met (the single new import edge realized as relative
      Python imports in the four llm modules)
- [x] Re-exports are accessible from the facade (the four root re-exports unchanged and
      importable)
- [x] Every coding task followed the TDD workflow (contract tests → code → verification →
      logic tests → debugging → re-verification → lint)
- [x] Every coding task followed the REPL cycle (M-R1–M-R4) inside its implementation steps
- [x] Contract tests and logic tests cover facade, API and behavior within each coding task
- [x] Integration tests exist where cross-entity scenarios require them (Task 11)
- [x] The 40 planned test scenarios exist (37 from the design's Test Stack Trace + the 2
      defensive `resolve_dynamics` branch tests + the end-to-end channel integration test)
- [x] Byte-identical paths preserved: `run_step_code` without `dynamics`, `render_step`
      without dynamic tags, string-only `vars` calls, request text without dynamics
- [x] The three prompt mirrors carry the practice additions byte-identically (lockstep)
- [x] The three docs pages and the compatibility record are written
- [x] No package boundary was expanded; no new cells
- [x] `CODEMANIFEST` files were not modified (contract is read-only)
- [x] All validation commands pass (tests, ruff check, ruff format --check on changed
      files, `goga lint`, `goga schema`, facade check)
- [x] Every local commit passed the M-G2 gate (green tests + clean lint + clean format)
- [x] Every Usages entry is mentioned in at least one task
