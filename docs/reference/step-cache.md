# Step cache

Step identity, cache storage and attempt budgets. For engineers reasoning
about step reuse, inspecting the repository cache and tuning budgets.

The cache is a repository artifact: one `.py` file per step, addressed
deterministically; the cache is always read, writes are best-effort.

## Addressing

### Identity triple

| Component | Source | Effect on identity |
|---|---|---|
| cache_key | the main object constructor argument | a different key — a different step; replaced by the scope for a scoped step (see below) |
| step type | action vs assertion | the same sentence as action and as assertion — two steps |
| normalized sentence | the addressing text — the rendered sentence — after NFC + trim | «Click Sign in» and «click  sign in » are different steps; a plain sentence and a template producing the exact same text are one step |
| scope | the `_scope` of the step call or the group block | non-empty — the shared cache namespace of one page object: the scope becomes the key part of the address and routes the file to `root/<scope>/`; empty — unscoped, exactly the old triple |

A missing cache entry for the computed address is a cache miss — the step is
generated, not an error.

### The addressing text

Steps address the cache by their rendered sentence — the addressing text:

- `{{ ... }}` interpolations substitute the actual values from vars and
  memory — different values, different steps, no cross-value replay;
  `{% static expr %}` is the same interpolation in tag form and addresses
  exactly like it
- an active `{% var name %}` capture tag stays in the addressing text
  verbatim — `Read {% var a %}` and `Read {% var x %}` are different steps
- an active `{% dynamic name %}` reference tag stays verbatim too — and keeps
  the address value-independent: the referenced value resolves at every
  execution, never at render, so one template is one cache entry across
  values (see below)
- a capture tag inside an inactive branch contributes nothing — it disappears
  with the branch
- a plain sentence addresses as itself

```python
# one template — two renderings against different memory — two steps:
t.step("Open the item named {{ name }}")  # name = "Book" → addresses as "Open the item named Book"
t.step("Open the item named {{ name }}")  # name = "Film" → addresses as "Open the item named Film"

# one dynamic template — any number of values — one step:
t.step(
    "enter the code {% dynamic vars.otp %}", vars={"otp": "111"}
)  # addresses as "enter the code {% dynamic vars.otp %}"
t.step("enter the code {% dynamic vars.otp %}", vars={"otp": "222"})  # the same address — replays the cached code
```

Case and internal whitespace are significant: rendered values are data
(«Sign in» and «sign In» are different buttons). The instruction sent to the
LLM keeps the tag-stripped render — a dynamic position carries the
`<dynamic:NAME>` placeholder there. Generated code is self-contained: the
values of the rendered sentence are embedded in the code as literals, every
binding made by the code is used by it — a cached step depends on nothing
beyond its page argument and carries no dead weight. A dynamic step is the
one declared exception: its code defines the module-level `DYNAMICS` dict and
reads `DYNAMICS["name"]` at its points of use, and the runtime writes the
freshly resolved values into it before every execution — a cached replay
observes the current value (a callable call input fires again, a capture
reference reads the latest published capture), so replaying never embeds or
expires a value.

### The step scope

A scope is the shared cache namespace of one page object — the integrator
layer sets it per step or once per block:

```python
t.step("open the dashboard", _scope="pages/dashboard")  # per step on the facade
g = t.group("the user signs in", _scope="pages/login_page")  # once per block — inherited by every step
```

- For a scoped step the scope replaces exactly two things: the key part of
  the address (key = the scope) and the file routing (`root/<scope>/`); the
  full address stays (key, step type, normalized sentence)
- One step phrase under one scope is one cache entry for all tests: the
  first test generates through the LLM, the rest reuse the file without a
  model call; unscoped steps address exactly as before — no collisions
- The same phrase as an action and as an assertion remains two entries even
  under one scope
- The scope never enters the rendered sentence or the LLM requests — it
  addresses and routes only; the routing path never enters the digest file
  name
- Form: 1..N segments of `[A-Za-z0-9._-]+` joined by exactly one `/` (e.g.
  `pages/login_page`); a segment equal to exactly `..` is invalid — `.` and
  `...` pass, `..` never does; an invalid value fails loudly at the call
  naming `_scope`, the received value and the allowed form — the store
  re-enforces the same rule at addressing (`validate_step_scope`, exported
  from `prettyplay.cache`)

### Normalize and address

```python
from prettyplay.cache import StepIdentity, normalize_step_text

normalized = normalize_step_text("  Click Sign In ")
identity = StepIdentity(
    cache_key="login-flow",
    step_type="action",
    normalized_text=normalized,
    scope="pages/login",  # empty — unscoped (the default); non-empty — the scope IS the address key
)
# identity.address_key — "pages/login" here, the cache key otherwise: the digest and the file metadata key on it
# identity.filename — the deterministic digest of (address_key, step_type, normalized_text)
```

An empty scope keeps the digest byte-identical to the unscoped identity —
existing caches never change addresses.

### Layout

The cache root defaults to `<cwd>/.prettyplay/cache/` — the working directory
of the run — and is set by `cache_root`. The optional `cache_path` subdirectory
argument is part of the address: steps never leak across subdirectories;
without a subdirectory, equal cache keys are reused across tests. One `.py`
file per step. A scoped step routes to `root/<scope>/` — the optional
subdirectory argument never applies to scoped steps; unscoped steps keep the
old layout: the root plus the store subdirectory.

## Storage

### Read and write

```python
from prettyplay.cache import CachedStep, StepCache
from prettyplay.config import PrettyConfig
from prettyplay.reporting import StepReporter

cache = StepCache(config=PrettyConfig(), path="checkout", reporter=StepReporter(hooks=[]))

step = cache.load(identity)  # None on a cache miss
if step is None:
    # a miss means: generate the step's code, then store it
    step_code = "... the generated step code, verbatim ..."
    cache.save(
        CachedStep(
            identity=identity,
            addressing_text="  Click Sign In ",  # the rendered sentence, verbatim
            code=step_code,
            created_at="2026-09-07",
        )
    )
```

### File format

Each file carries the metadata fields (the step's addressing text — the
rendered sentence with actual values — the addressing key — the cache key,
or the scope for a scoped step — the step type, the creation date), then the
`# --- step code ---` sentinel line, then the generated step code — top-level
imports when present, the module-level `DYNAMICS = {}` dict of a dynamic step,
then the fixed-form `def step` function (see
[Driver facade](driver-facade.md)), restored verbatim on load. Files carry no library version: an
upgrade never invalidates them mechanically. The code inside targets the
standard Playwright sync API, so it keeps replaying across upgrades that
keep that API — two breaks are on record. The first is the switch to the
genuine page: caches written against the retired page facade call methods
that no longer exist (an `AttributeError` at replay, a hard failure in
strict mode), so purge the cache directory once when upgrading across that
change. The second is the addressing change: steps address by their
rendered sentence, so some existing addresses change — purge the cache
directory once after upgrading across it, or let the first default close
sweep the untouched legacy files of each test's key out of its scope.

### Write behavior

- `save` never fails the run: a read-only cache or a busy Windows target
  skips the write loudly
- writes are atomic: a unique temporary file in the target directory, then an
  atomic replace; the last writer wins, a partial file never becomes visible
- `load` always works, in every environment

### The per-test working set

The cache is a per-test working set by default: `close()` deletes every step
file of this test's `cache_key` in its cache scope that the test did not
successfully load or save — best-effort, logged, never failing the close.
Replayed and freshly generated steps survive (they were touched); strict
replays keep what they replay. Scoped files survive every sweep by
construction: their metadata key is the scope, not a test's `cache_key`, and
they live outside the swept directory — cleanup concerns the test's unscoped
steps only.

The store accumulates the touched set — the file names of every step it
successfully loaded or saved; misses, damaged entries and skipped or failed
writes touch nothing:

```python
removed = cache.sweep_untouched(cache_key="login-flow")
# deletes the untouched files of this cache key in this store's scope; returns their names
```

- the scope is this store's directory (cache root + subdirectory); only files
  whose metadata carries `cache_key` are considered — other tests' entries
  in a shared root survive
- a file with unreadable metadata is skipped with a WARNING — its ownership
  is unprovable
- deletions are log records, one per file; a per-file failure is logged and
  never raises; the call is idempotent

```python
from prettyplay import PrettyPlay

test = PrettyPlay("login-flow", cleanup=False)  # keep the cache directory after close
```

- `cleanup` is a keyword-only constructor parameter, default `True`; there is
  no config or env switch

### The compliance gate before caching

Every successfully executed candidate — generation, healing, funded
regeneration and the steering write-back alike — passes the two-dimension
compliance check (`check_step_compliance`) before the cache save: the code
against the project's user instructions and against the step sentence
itself (step adequacy, judged from the step type and the verbatim per-step
attempt history). A
`high` finding in either dimension fails the attempt and the retry carries
the violation text with the grown history; a
malformed verdict is re-asked once. If the second verdict is malformed, the
gate logs a WARNING and permits the successfully executed candidate to pass
unchecked and be stored. A provider failure remains a hard failure: nothing
is published or cached on that path.

Replayed cached code is never re-gated: the step address takes no part of the
instructions, so changing `generation_prompt` does not invalidate cached
steps — purge the cache manually when the instructions change. The
`generation_approve` switch (or an empty `generation_prompt`) restores the old
behavior with zero extra LLM calls. See
[Configuration](../configuration.md#the-compliance-gate).

## Attempt budgets

Generation and healing attempts are budgeted per step per test.

### Consume attempts

```python
from prettyplay.cache import RunBudgets

budgets = RunBudgets(generation_limit=3, healing_limit=2)

if budgets.try_generation(identity):
    ...  # attempt allowed; False — budget exhausted, the caller reports incurability
```

### Semantics

- Budgets are per step per test: every test owns its registry and starts with
  full limits — a step reused across tests gets a fresh budget in each test
  (N tests running one step in a process spend N × attempts in total); a
  scoped step is no exception — the generating test pays its attempts, a
  reusing test pays nothing (there is no shared scope budget)
- Defaults: 3 generation attempts, 2 healing attempts — configurable via
  `generation_attempts` / `healing_attempts` in the project settings
- An exhausted budget is the incurable failure, never an infinite loop
- Step groups add a per-group recovery-cycle cap — capped by
  `healing_attempts`, keyed by the group prompt — and grant each row step a
  fresh full healing pool per cycle; the ordinary per-step pools of non-group
  steps are never consumed by a group recovery (see
  [Groups](groups.md#budgets))
- Budgets exist only in the memory of the running process — nothing is
  persisted

## Team workflow and CI

Generate locally where the LLM is reachable → commit the cache directory → CI
runs the whole suite from the cache with no LLM keys at all — `strict = true`
turns that posture into a guarantee: a cache miss fails the run instead of
silently generating. Committed caches need `cleanup=False` on every
generating and replaying run — a partial run sweeps the committed entries it
never touched, while a strict replay keeps the entries it replays (they are
loaded, hence touched), so a committed strict run is self-preserving. See
[Configuration](../configuration.md).
