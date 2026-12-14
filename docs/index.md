# PrettyPlay

UI tests written as plain sentences. Each step sentence is turned into executable
code once — by an LLM, against the live page — and cached in the repository.
Every later run replays the cached code with no LLM involvement at all.

## Install

```bash
pip install prettyplay
playwright install            # browser binaries for the driver
```

Requires Python 3.10+.

## Quick start

```python
from prettyplay import PrettyPlay


def test_login():
    t = PrettyPlay("login-flow")
    t.step("open the login page")
    t.step("enter the login and password")
    t.step("click the Sign in button")
    t.expect("the Welcome message appears")
    t.close()
```

Or with the context manager:

```python
with PrettyPlay("login-flow") as t:
    t.step("open the login page")
```

Each `PrettyPlay` is fully self-contained: it owns its settings, its attempt
budgets and its own browser session. `close()` (or leaving the `with` block)
closes the page, stops the whole browser of that test and — by default —
sweeps the untouched cache entries of the test's key (steps running under a
`_scope` are never swept — see
[Step cache](reference/step-cache.md#the-step-scope)); pass `cleanup=False`
to keep every file (see [Step cache](reference/step-cache.md#the-per-test-working-set)).

## What happens on a step

- **cache hit** — the cached code runs; no LLM is contacted
- **cache miss** — the step code is generated (a candidate that must actually
  work on the page), then cached; only successes are cached — after the
  compliance gate
- **cached failure** — the failure is classified:
    - `rot` (the UI changed) — the step is regenerated and the cache rewritten
    - `fixable` (the step code is at fault, the intent stays satisfiable) — regenerated for the same intent
    - `product_defect` — the test fails loudly; nothing is regenerated
    - `incurable` — the step fails with an explanation and a recommendation

  A step inside a group block routes to the group recovery instead — one
  diagnosis of the whole group drives a group-scoped regeneration row (see
  [Groups](reference/groups.md)).

**Strict replay-only mode** (`strict = true`) never contacts the LLM for code:
a cache miss fails immediately, a failed cached step is at most classified, and
nothing is regenerated or healed. This is the natural CI posture: generate
locally, run strict in the pipeline — see [Configuration](configuration.md)
and [Step cache](reference/step-cache.md).

## Where to go next

- [Getting started](getting-started.md) — wiring the library into a test framework or CI
- [Writing steps](guides/writing-steps.md) — authoring tests as scenarios
- [Configuration](configuration.md) — pyproject.toml settings, env overrides, the PrettyConfig API
- [Browser setup](guides/browser-setup.md) — engines, screen modes, remote browsers
- [Failure taxonomy](reference/failure-taxonomy.md) — the five failure kinds and the structured message
- [Hooks and logging](reference/hooks.md) — event callbacks for custom reporting
- [Step cache](reference/step-cache.md) — addressing, storage, attempt budgets, CI workflow
- [LLM providers](reference/llm-providers.md) — openai and anthropic parity, model settings
- [Self-healing](reference/self-healing.md) — classification categories and healing paths
- [Groups](reference/groups.md) — authoring blocks that heal as a unit
- [Driver facade](reference/driver-facade.md) — the internal page handle, the worker boundary and the generated-code contour

!!! warning
    Step sentences land in the repository cache, the logs and the LLM requests:
    never put secrets or personal data into a step — values read through
    `{% dynamic %}` included: they stay out of the request blocks, but a
    failed comparison quotes the value in its error text.
