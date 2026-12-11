# Rendering step sentences

Domain: preparing a step sentence into a plain-text instruction with capture declarations. Audience: library internals — the step executor and the recovery engine calling the render point.

## Render a step

```python
from prettyplay.engine.renderer import StepMemory, render_step

memory = StepMemory()
memory.publish({"name": "Book"})  # a previously accepted observation

prepared = render_step(
    text="For the item named {{ name }}, read its tags into {% var tags %}",
    step_type="action",
    memory=memory,
    vars=None,
)
prepared.instruction  # "For the item named Book, read its tags into " — plain text, actual values
prepared.inputs  # {} — the call's vars
prepared.declarations  # ["tags"] — reached capture tags only
```

- The render starts from a snapshot: later publications never change a taken render
- `{{ name }}` reads memory; `{{ vars.expected }}` reads the call input — separate namespaces, neither overwrites the other
- A reached `{% var name %}` renders to empty text and declares a result slot; an inactive branch declares nothing
- Capture declarations are invalid for assertion steps (`expect`)

## The addressing text

The same render produces a second text — the addressing text the cache identity is built from:

```python
prepared = render_step(
    text="For the item named {{ name }}, read its tags into {% var tags %}",
    step_type="action",
    memory=memory,
    vars=None,
)
prepared.instruction  # "For the item named Book, read its tags into " — tag-stripped
prepared.addressing_text  # "For the item named Book, read its tags into {% var tags %}" — tags verbatim
```

- `{{ ... }}` interpolations substitute the actual values in both texts — the addressing text carries real values, so different values address different steps
- a reached `{% var name %}` tag renders to empty text in the instruction and stays verbatim in the addressing text
- a tag inside an inactive branch contributes nothing to either text
- both texts observe one snapshot and one set of branch decisions — they never disagree
- substituted values are data and never re-rendered; `{% raw %}` blocks stay literal in both texts

## Dynamic references — the `{% dynamic %}` tag

```python
prepared = render_step(
    text="open the item named {% dynamic item %} and enter the code {% dynamic vars.otp %}",
    step_type="action",
    memory=memory,  # item published by an earlier accepted step
    vars={"otp": fetch_otp},  # a callable: resolved at every execution, never here
)
prepared.instruction  # "open the item named <dynamic:item> and enter the code <dynamic:vars.otp>"
prepared.addressing_text  # "open the item named {% dynamic item %} and enter the code {% dynamic vars.otp %}"
prepared.dynamics  # [DynamicBinding(name="item", source="memory", shape="str"),
#  DynamicBinding(name="otp", source="vars", shape="callback")]
prepared.dynamic_names  # ["item", "vars.otp"] — the runtime keys the pre-flight gate checks the code against
```

- The value never enters either text: the address never depends on it — one template, one
  cache entry, any values across runs
- Availability is checked at render against the same snapshot as `{{ }}`: an absent `vars`
  entry or an unpublished capture fails loudly naming the reference, before any code runs
- A repeated reference to one name from the same source is allowed — a read, not a slot; valid in `expect` too
- Every binding carries a runtime key — `vars.` plus the name for a call input, the bare name
  for a capture: the instruction placeholder `<dynamic:KEY>` and the `DYNAMICS` entry of the
  step code share it, so one name may be reached through both sources
  (`{% dynamic name %}` and `{% dynamic vars.name %}`) in one step
- `vars` values may be of any type; a callable is never called by the renderer — the executor
  resolves it at every execution and writes the value into the `DYNAMICS` dict of the step code
- The bindings list is the render-time contract: engines render it as the request DYNAMICS
  block (keys, sources, value shapes, access forms — never values) and the executor resolves
  it per execution
- Every binding carries the shape of its value as seen at render — a type name, `dict` with
  its string key names, `list`, `None` or `callback` — metadata, never a value
- `{% static expr %}` is the plain `{{ expr }}` interpolation in tag form: any Jinja expression,
  its value entering both texts — it binds nothing and addresses exactly like `{{ expr }}`

## Authoring errors

Raised as the loud actionable `PrettyplayError` before any step-code execution. The facade has already resolved or opened its page before calling the renderer; rendering itself touches no browser:

- a duplicate capture name within one render
- the reserved capture name `vars` or a non-Jinja-identifier name
- an unavailable ordinary reference — the message names it; author-written `| default(...)` and `is defined` behave as authored
- a capture declaration in an assertion step
- a dynamic tag of the wrong grammar shape — a non-identifier name, an attribute chain, a literal
- a dynamic reference to an unavailable name — an absent vars entry, an unpublished capture

## Literal Jinja in a sentence

```python
t.expect("The page contains {% raw %}{{ name }}{% endraw %}")
```

Use standard `raw` blocks to output literal Jinja syntax.
