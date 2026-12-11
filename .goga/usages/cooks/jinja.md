# Jinja — Step Templates and Capture Declarations

Practices for `jinja2` within prettyplay. Target audience: implementing agents building the step-template rendering — the Jinja environment, the `{% var %}` capture extension, and the render contract of step sentences.

`jinja2>=3.1` is declared in `pyproject.toml`; project conventions (`.goga/usages/conventions.md`) apply.

## Environment — plain text, no autoescape

```python
from jinja2 import Environment, StrictUndefined

environment = Environment(autoescape=False, undefined=StrictUndefined, extensions=[VarExtension])
template = environment.from_string(step_text)
instruction = template.render(memory, vars=inputs)
```

Rules:

- Templates come from ordinary Python strings via `from_string`; no loader infrastructure
- `autoescape=False` always — the instruction is plain text, not HTML
- Substituted values are data and are never re-rendered: a captured string containing `{{ x }}` stays literal
- Standard Jinja features stay available — filters, conditions, loops, `set`; no restricted subset; ordinary `set` stays local to the template and publishes nothing

## Capture declarations — the `{% var %}` extension

Capture tags come through the standard extension mechanism (subclass `Extension`, declare the tag, parse the name token, emit an output node that renders to nothing and records the name when reached):

- `{% var name %}` renders to an empty string — it declares a result slot, it supplies no value
- Names are case-sensitive Jinja identifiers; the reserved name `vars` is rejected
- A repeated declaration of one name within one render is an authoring error raised before browser execution
- Only tags reached during rendering create expected results — a declaration inside an inactive branch declares nothing
- Capture tags are invalid in `expect` — rejected before execution rendering

## Dynamic references — the `{% dynamic %}` tag

- `{% dynamic vars.name %}` references a call input; `{% dynamic name %}` references a memory capture
- Availability is checked at render — an absent vars entry or an unpublished capture fails loudly naming the reference, before any code runs
- The value is never rendered into either text: the instruction carries a clearly delimited placeholder; the addressing text keeps the tag source verbatim — the address never depends on the value
- A repeated reference to one name within one render is allowed — it is a read, not a slot
- A call input occupies the `vars.`-qualified key of the runtime channel, a memory capture its bare name — one name may be referenced from both sources in one render
- Valid in both step kinds — action and assertion
- vars values may be of any type; a callable is never called by the renderer — execution resolves it
- At each execution the engine writes the current values into the `DYNAMICS` dict of the generated module under the key of each reference: a callable is re-evaluated, a plain value is placed as-is, a memory reference reads the latest published capture
- `{% static expr %}` is the plain interpolation in tag form — any Jinja expression rendered into both texts exactly as `{{ expr }}` renders it; it binds nothing

## Separate namespaces — memory and call inputs

```python
template.render(memory, vars={"expected": "Details"})
```

- `{{ name }}` reads memory; `{{ vars.expected }}` reads the call input
- Neither namespace overwrites the other; call inputs never establish memory
- Rendering starts from a snapshot of memory and inputs — a step's own new captures are invisible to its template
- `vars` accepts values of any type; static interpolation stringifies through Jinja, dynamic references pass the value to the code as-is

## Missing values — loud failure, authored absence handling

```python
from jinja2 import UndefinedError

try:
    instruction = template.render(memory, vars=inputs)
except UndefinedError as error:
    ...  # the message names the unavailable name
```

- `StrictUndefined` raises on ordinary interpolation and names the unavailable variable; Jinja's default `Undefined` would silently render it as an empty string
- a dynamic reference to an unavailable name fails identically — availability is a render-time check even though the value resolves at execution
- Author-written `| default(...)` and `is defined` keep standard behavior; generation and healing never add fallbacks
- No silent guessing and no re-reading the page to fill a missing name

## Literal Jinja in existing sentences

```python
t.expect("The page contains {% raw %}{{ name }}{% endraw %}")
```

## Addressing render — the second text of one render

Besides the plain-text instruction, one render produces the addressing text — the rendered
sentence the cache identity is built from:

- `{{ ... }}` interpolations substitute the actual values from the same snapshot (memory + vars)
- an active `{% var name %}` tag stays in the output verbatim — `{% var name %}` as written
- a reached `{% dynamic ... %}` tag stays in the addressing text verbatim, exactly like a capture tag
- an inactive branch contributes nothing — its tags disappear with the branch
- substituted values are data: a captured string containing `{{ x }}` stays literal here too

Rules:

- One render carries one snapshot: the instruction and the addressing text observe the same
  values and the same branch decisions — they never disagree
- The instruction keeps the tag-stripped form (a capture tag renders to empty); the addressing
  text keeps the tag source
- `{% raw %}` blocks stay literal in both texts
