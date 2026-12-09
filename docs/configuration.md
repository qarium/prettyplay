# Configuration

PrettyPlay settings. For integrators configuring a test project and CI.

The immutable part of the settings lives in the `[tool.prettyplay]` section of
pyproject.toml. Load it once per test; a test can instead pass a fully
assembled `PrettyConfig` — taken verbatim, the file layer never loads for it
(see [The programmatic configuration](#the-programmatic-configuration)).

```toml
[tool.prettyplay]
provider = "openai"              # openai | anthropic
model = "gpt-5"
generation_model = ""            # optional: empty -> model
classification_model = ""        # optional: empty -> model
base_url = ""
cache_root = ""                  # empty -> <cwd>/.prettyplay/cache/
generation_prompt = ""           # user instructions for generation; empty -> no instructions block
generation_approve = true        # the two-dimension compliance gate (instructions + step adequacy) before caching; false -> the gate never runs (the old behavior)
classification_prompt = ""       # user instructions for classification; empty -> no instructions block
strict = false                   # true -> replay-only mode (no generation, no healing)
interactive = false              # true -> the steering dialog on a terminally stuck step (local sessions)
generation_attempts = 3
healing_attempts = 2
probe_timeout = 0                # candidate probe bound, seconds; 0 -> off (the page default applies)
llm_request_attempts = 3       # total sends per LLM request; 1 disables request retries
request_max_tokens = 16384     # anthropic completion cap (max_tokens); sized so a reasoning model never truncates
polling_timeout = 6.0            # settle window seconds; omit -> off, 0.0 -> explicit disable
polling_delay = 0.5              # pause between settle re-executions
send_screenshots = false
send_structure = true           # structural element registry (PAGE STRUCTURE) in LLM requests

[tool.prettyplay.browser]
name = "chromium"                # chromium | firefox | webkit | chrome | msedge
screen = ""                      # "" | WxH | fullscreen | Playwright device name
headless = true                  # false -> run with a visible browser window
endpoint = ""                    # remote browser endpoint; ws/wss -> Playwright server, http/https -> CDP (chromium family); empty -> local launch
accept_dialogs = false           # true -> accept (else dismiss) dialogs no in-step capture claims
speed = 100                      # pace of the run: 0-100 %, 100 — full speed (default)
timeout = 30                     # page default action timeout, seconds; explicitly applied; 0 disables the timeout, not auto-wait
ignore_https_errors = false      # true -> open pages behind self-signed/invalid certificates; a context parameter in every start mode

[tool.prettyplay.site]
base_url = ""                    # root URL of the environment under test; empty -> unset; http/https with a host, kept verbatim
```

The browser group settings — engines, screen modes, remote endpoints — are
covered in detail in [Browser setup](guides/browser-setup.md).

## Environment overrides

Every setting has an override for CI — env variable `PRETTYPLAY_<SETTING>` in
upper case; the browser group keeps flat env names:

| Setting | Env override |
|---|---|
| provider | `PRETTYPLAY_PROVIDER` |
| browser.name | `PRETTYPLAY_BROWSER_NAME` |
| browser.screen | `PRETTYPLAY_BROWSER_SCREEN` |
| browser.headless | `PRETTYPLAY_BROWSER_HEADLESS` |
| browser.endpoint | `PRETTYPLAY_BROWSER_ENDPOINT` |
| browser.accept_dialogs | `PRETTYPLAY_BROWSER_ACCEPT_DIALOGS` |
| browser.speed | `PRETTYPLAY_BROWSER_SPEED` |
| browser.timeout | `PRETTYPLAY_BROWSER_TIMEOUT` |
| browser.ignore_https_errors | `PRETTYPLAY_BROWSER_IGNORE_HTTPS_ERRORS` |
| site.base_url | `PRETTYPLAY_SITE_BASE_URL` |
| model | `PRETTYPLAY_MODEL` |
| generation_model | `PRETTYPLAY_GENERATION_MODEL` |
| classification_model | `PRETTYPLAY_CLASSIFICATION_MODEL` |
| base_url | `PRETTYPLAY_BASE_URL` |
| cache_root | `PRETTYPLAY_CACHE_ROOT` |
| generation_attempts | `PRETTYPLAY_GENERATION_ATTEMPTS` |
| healing_attempts | `PRETTYPLAY_HEALING_ATTEMPTS` |
| probe_timeout | `PRETTYPLAY_PROBE_TIMEOUT` |
| llm_request_attempts | `PRETTYPLAY_LLM_REQUEST_ATTEMPTS` |
| request_max_tokens | `PRETTYPLAY_REQUEST_MAX_TOKENS` |
| polling_timeout | `PRETTYPLAY_POLLING_TIMEOUT` |
| polling_delay | `PRETTYPLAY_POLLING_DELAY` |
| interactive | `PRETTYPLAY_INTERACTIVE` |
| send_screenshots | `PRETTYPLAY_SEND_SCREENSHOTS` |
| send_structure | `PRETTYPLAY_SEND_STRUCTURE` |
| strict | `PRETTYPLAY_STRICT` |
| generation_prompt | `PRETTYPLAY_GENERATION_PROMPT` |
| generation_approve | `PRETTYPLAY_GENERATION_APPROVE` |
| classification_prompt | `PRETTYPLAY_CLASSIFICATION_PROMPT` |

Env values parse by the field type: booleans accept `true/false/1/0`
case-insensitively, integers parse as decimals, floats (the polling
settings, `probe_timeout` and `browser.timeout`)
parse as decimal floats, and an unparseable value fails
loudly with a `ConfigurationError` naming the setting, the received value and
the accepted form. A set-but-empty variable overrides the file value with
the empty form — unset for string settings (the `site.base_url` case), a
parse error for typed ones. `browser.name` has no empty form at all: an
empty name from the file or env layer fails the load naming the five
allowed engines — empty means unset only in the programmatic overlay.

## Old flat keys are gone — hard break

`browser`, `headless` and `browser_endpoint` at the `[tool.prettyplay]` level
no longer exist (pre-1.0 break). A config carrying them fails loudly at load:
the error names each old key and its new home — `browser` →
`[tool.prettyplay.browser] name`, `headless` → `[tool.prettyplay.browser]
headless`, `browser_endpoint` → `[tool.prettyplay.browser] endpoint`. The
removed legacy env name `PRETTYPLAY_BROWSER` fails the same way with a hint to
use `PRETTYPLAY_BROWSER_NAME`. Migrate before upgrading.

## The programmatic configuration

`PrettyConfig` is the public name of the full settings model. A config passed
to the test object is the complete effective configuration — taken verbatim;
pyproject.toml and the `PRETTYPLAY_*` environment never load for it, and
fields left at their defaults keep the model defaults:

```python
from prettyplay import BrowserConfig, PrettyConfig, PrettyPlay

test = PrettyPlay(
    cache_key="login-flow",
    config=PrettyConfig(
        model="gpt-5",
        strict=True,
        browser=BrowserConfig(screen="fullscreen", headless=False),
    ),
)
```

- A passed config needs no pyproject.toml anywhere — construction never
  searches the filesystem and never fails with `FileNotFoundError`
- Every field of the passed model is the effective value; unset fields keep
  the model defaults (empty strings, `0`, `False`, `None`) — nothing
  back-fills from pyproject or env
- The file layer is the `config=None` path: everything resolves from
  pyproject+env, as before
- `polling_timeout=None` means polling off; disable it explicitly per test
  with `0.0` — the same values as in the file layer
- One model — one place of validation: the constructor validates the
  assembled model exactly like the loaded one; an invalid value fails loudly
  at construction

Migration from the removed overlay semantics: a partial `PrettyConfig` that
relied on pyproject/env back-fill must either fill the missing fields itself
or keep `config=None` and use the file layer.

## The PrettyConfig API

`PrettyConfig` is the canonical validated settings model, exported from
`prettyplay.config` and re-exported from the package root without an alias,
together with the nested browser and site groups:

```python
from prettyplay import BrowserConfig, PrettyConfig, SiteConfig
```

All three models are pydantic v2 with keyword-only construction; every field
carries an empty or neutral default — an empty string means unset for string
fields, the convention behind the loader's layered resolution.

### PrettyConfig

| Field | Type | Default | Meaning |
|---|---|---|---|
| `provider` | str | `"openai"` | LLM provider: `openai` or `anthropic` |
| `browser` | BrowserConfig | neutral group | the nested browser settings group |
| `site` | SiteConfig | neutral group | the nested site settings group (the environment under test) |
| `model` | str | `""` | the main LLM model name |
| `generation_model` | str | `""` | generation-only override; empty → `model` |
| `classification_model` | str | `""` | classification-only override; empty → `model` |
| `base_url` | str | `""` | custom LLM API endpoint |
| `cache_root` | str | `""` | empty → `<cwd>/.prettyplay/cache/` resolved at load |
| `generation_prompt` | str | `""` | user instructions for generation requests; empty → no block |
| `generation_approve` | bool | `True` | run the two-dimension compliance gate (instructions + step adequacy) before caching a generated step; `False` — the gate never runs |
| `classification_prompt` | str | `""` | user instructions for classification requests; empty → no block |
| `strict` | bool | `False` | replay-only mode: no generation, no healing |
| `interactive` | bool | `False` | arm the steering dialog for terminally stuck steps (local sessions) |
| `generation_attempts` | int | `3` | generation attempt budget per step per test |
| `healing_attempts` | int | `2` | healing attempt budget per step per test |
| `probe_timeout` | float | `0` | the probe bound of candidate executions inside the generation and healing loops, in seconds (int or float); `0` — off (the page default applies); a positive value makes a wrong locator fail fast during generation — after every candidate the page default restores to the baseline (the browser `timeout` setting, default 30 s); replayed cached code and steering always run under the baseline |
| `llm_request_attempts` | int | `3` | total sends per LLM request, including the first; `1` disables retries; must be positive |
| `request_max_tokens` | int | `16384` | the completion cap of one anthropic request (`max_tokens`); a reasoning model spends the budget on thinking blocks before the text block — a cap-truncated response has no text block at all (an empty completion), so the default is sized for a reasoning model; raise it for models that think longer; the openai side sends no cap; must be positive |
| `polling_timeout` | float \| None | `None` | settle window seconds per step execution; `None`/`0` — polling off |
| `polling_delay` | float | `0.5` | pause between settle re-executions |
| `send_screenshots` | bool | `False` | attach screenshots to LLM requests |
| `send_structure` | bool | `True` | capture the structural element registry and attach it to LLM requests — the generated code anchors on verified selectors (test-id, id, name, aria-label, class, CSS, structural XPath) instead of element text; `False` — never captured, the snapshot-only behavior |

Read-only effective-model properties resolve the per-operation fallback:

```python
config.effective_generation_model  # generation_model when non-empty, otherwise model
config.effective_classification_model  # classification_model when non-empty, otherwise model
```

### BrowserConfig

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | str | `"chromium"` | `chromium`, `firefox`, `webkit`, `chrome`, `msedge` |
| `screen` | str | `""` | `""` — Playwright default; WxH — fixed viewport; `fullscreen`; Playwright device name |
| `headless` | bool | `True` | windowless local launch; ignored on a remote connect |
| `endpoint` | str | `""` | remote browser endpoint; ws/wss — a Playwright server endpoint, http/https — a CDP endpoint of the chromium family; empty — local launch |
| `accept_dialogs` | bool | `False` | accept (else dismiss) dialogs no in-step stock dialog capture claims, at the run-unit tail |
| `speed` | int | `100` | pace of the run, 0–100 inclusive; 100 — full speed (the default behavior), lower values slow the run linearly, 0 — the slowest supported pace |
| `timeout` | float | `30` | page default action timeout in seconds (int or float), explicitly applied at the creation of every page; `30` — the Playwright library default made visible; `0` disables the timeout without disabling auto-wait; an unready action can wait indefinitely; the baseline the probe bound restores to |
| `ignore_https_errors` | bool | `False` | open pages behind self-signed or otherwise invalid certificates — staging grids and CI; applied as a Playwright context parameter in every start mode identically, never a launch argument; `False` (the default) keeps certificate checking untouched |

### SiteConfig

| Field | Type | Default | Meaning |
|---|---|---|---|
| `base_url` | str | `""` | root URL of the environment under test; empty — unset; a non-empty value must be an http/https URL with a host, kept verbatim (no trailing-slash normalization); read in tests through the `t.site_base_url` property; not wired into Playwright navigation — rendering it into a sentence makes it part of the step address, so staging and production keep separate cache entries |

Fields inside the group carry no `browser_` prefix — the group name scopes
them; env overrides stay flat (`PRETTYPLAY_BROWSER_NAME`, ...). Validation:
`name` against the five-value set, a non-empty `endpoint` as a ws/wss or
http/https URL,
positive integers for the attempts, `screen` at format level only (a WxH-shaped
value must carry positive integers; everything else — including `fullscreen`
and device names — passes through unresolved, because the device registry
belongs to the running Playwright).

### load_config

```python
from prettyplay.config import load_config

config = load_config(pyproject_path=None, overrides=None)
```

- `pyproject_path` — optional explicit path to pyproject.toml; `None` — the
  first pyproject.toml found upwards from the current directory
- `overrides` — programmatically passed values, the same full model; `None` —
  no programmatic layer, the file layer resolves everything
- returns the fully resolved and validated `PrettyConfig`

Resolution order: TOML file → environment overrides (`PRETTYPLAY_*`) →
explicitly set fields of `overrides` — the merge reaches inside the browser
and site groups. `load_config` keeps the layered merge for file-based
resolution; a config passed to the test object itself adopts verbatim (see
[The programmatic configuration](#the-programmatic-configuration)).

### Examples

```python
from prettyplay import BrowserConfig, PrettyConfig, PrettyPlay

# no programmatic layer — everything resolves from pyproject+env
t1 = PrettyPlay("smoke")

# per-test: strict replay with a visible fullscreen window
t2 = PrettyPlay(
    "login-flow",
    config=PrettyConfig(
        strict=True,
        browser=BrowserConfig(screen="fullscreen", headless=False),
    ),
)

# a fully assembled config — firefox for this test, every other field at its model default
t3 = PrettyPlay("login-flow", config=PrettyConfig(browser=BrowserConfig(name="firefox")))

# dedicated models per operation, one main fallback
cfg = PrettyConfig(
    model="claude-sonnet-4-5",
    generation_model="claude-opus-4-7",  # generation requests only
    classification_model="claude-haiku-4-5-20251001",  # classification requests only
)
```

Inspecting the effective config of a project:

```python
from prettyplay.config import load_config

config = load_config()  # locates pyproject.toml upwards from the current directory
print(config.browser.name, config.browser.screen, config.strict)
print(config.effective_generation_model, config.effective_classification_model)
```

### ConfigurationError

An invalid configuration never surfaces as a raw pydantic error: the loader
wraps it into `ConfigurationError` (`from prettyplay.config import
ConfigurationError` — derives from `PrettyplayError`, so the single library
except clause catches it; a configuration failure is not a step failure and
never carries a verdict). The message is actionable — one line per invalid
setting: the setting name, the received value and the allowed values; the
original pydantic `ValidationError` stays chained for debugging.

## Instructions

A non-empty `generation_prompt` is sent verbatim as a `USER INSTRUCTIONS`
block with every generation and regeneration request — it steers the style of
the generated code, never the failure classification.

A non-empty `classification_prompt` works the same way for classification
requests only — it steers the verdict explanations (e.g. `answer in Russian`),
never generation.

The generation instructions are binding, not advisory — see
[The compliance gate](#the-compliance-gate) below.

Neither ever invalidates cached steps — a cached step runs unchanged.

## The compliance gate

The user instructions of `generation_prompt` are binding for generated step
code: every successfully executed candidate passes an independent compliance
check before it is cached. The check judges two dimensions in one verdict
request — instruction compliance (the code against the `generation_prompt`
instructions) and step adequacy (the code must accomplish what the step
sentence says for its step type — an action step whose code only checks an
already-achieved state fails it, judged from the step type and the verbatim
per-step attempt history of what was already tried; adequacy also fails
dead weight — a binding the code assigns but never reads — and actions on
elements the sentence never names, while the sentence's values embedded in
the code as literals are correct, never a finding). The gate is the
default — the deliberate opt-out default keeps loud errors instead of
silent ignoring; switch it off consciously when the extra LLM call per
successful generation matters more than the enforcement.

```toml
[tool.prettyplay]
generation_prompt = "Prefer id attributes for locating elements"
generation_approve = true   # default; false -> the gate never runs (the old behavior)
```

Env override — booleans parse `true/false/1/0` case-insensitively; an
unparseable value fails loudly with a `ConfigurationError` naming the setting,
the received value and the accepted form:

```bash
export PRETTYPLAY_GENERATION_APPROVE=false
```

Per-test override — an explicit `False` wins over the file layer (the
`strict`/`interactive` pattern):

```python
config = PrettyConfig(generation_approve=False)
scenario = PrettyPlay(cache_key="smoke", config=config)
```

While the gate is on:

- every successful generation costs one extra LLM call — the verdict request,
  through the effective classification model
- a `high` finding in either dimension fails the attempt — the violation
  text (`instruction violation: …` / `adequacy violation: …`) joins the
  attempt record's error and the retry carries the grown attempt history,
  so the model fixes it targeted
- `medium` and `low` findings pass with a `WARNING` naming the instructions
- a JSON syntax glitch of the verdict answer is salvaged once before the
  validation — a model dropping a quote, a comma or a bracket does not fail
  the run; a verdict that stays unparsable after the salvage and one bounded
  re-ask degrades to a loud unchecked pass (`WARNING` in the log) — a green
  step never dies on verdict quality; provider unavailability stays the hard
  failure it always was — nothing is cached on an outage
- the gate never runs on replayed cached code: the instructions take no part
  in the step address, so changing them requires a manual cache purge
- the gate never runs when `generation_prompt` is empty, regardless of the
  switch

See [Step cache](reference/step-cache.md) for the gate-before-caching
invariant across all caching paths.

## Dialogs

`accept_dialogs` of the browser group controls how the resolver of last
resort settles unclaimed dialogs:

- `true` — every dialog that no in-step stock dialog capture claims is
  accepted
- `false` (default) — unclaimed dialogs are dismissed (the Playwright
  default outcome)
- The resolution runs at the tail of the driver-thread run unit, not at
  the moment the dialog fires: a dialog unclaimed by the step blocks the
  page until the unit ends, which can fail the remainder of the step
- A dialog claimed by a step's in-step stock capture is accepted or
  dismissed by the step itself — the setting does not apply to captured
  dialogs

## Insecure TLS

`ignore_https_errors` of the browser group (default false, env
`PRETTYPLAY_BROWSER_IGNORE_HTTPS_ERRORS`, programmatically assembled config)
opens pages behind self-signed or otherwise invalid certificates — staging
grids and CI:

```toml
[tool.prettyplay.browser]
ignore_https_errors = true
```

- The switch applies as a Playwright **context parameter** in every start
  mode identically — local launch, ws/wss remote connect (the Playwright
  protocol), http/https remote connect (CDP); never a launch argument
- `false` (the default) keeps Playwright's certificate checking untouched
- Enabling is silent — an explicit configuration is not a suspicious state,
  nothing is logged
- Booleans parse `true/false/1/0` case-insensitively; anything else fails
  loudly naming the setting, the received value and the accepted form

## Site base URL

The nested `site` group holds the single `base_url` field — the root URL of
the environment under test, set once instead of being hardcoded in every
step sentence:

```toml
[tool.prettyplay.site]
base_url = "https://staging.example.com"
```

```python
from prettyplay import PrettyConfig, PrettyPlay, SiteConfig

test = PrettyPlay(
    cache_key="login-flow",
    config=PrettyConfig(site=SiteConfig(base_url="https://staging.example.com")),
)
test.step(f"open the page {test.site_base_url}/login")
```

- The layered merge of `load_config` is symmetric to the browser group: an
  explicitly passed value wins, an empty field never overwrites the file
  layer; the env override is `PRETTYPLAY_SITE_BASE_URL` (a set-but-empty
  variable clears the file value); a config passed to the test object takes
  the group verbatim instead
- A non-empty value must be an http/https URL — scheme and host present;
  anything else fails loudly at load naming the setting, the received value
  and the allowed form; an empty value means unset
- The value is kept verbatim — no trailing-slash normalization; the author
  composes URL strings
- Tests read it through the facade property `site_base_url` — an empty
  string when unset
- No collision with the top-level `base_url` (the LLM API endpoint): the
  group scopes the field, exactly as the browser group scopes `name`
- The URL is not wired into Playwright navigation: rendering it into a
  sentence makes it part of the step address — staging and production keep
  separate cache entries (rendered values are data)

## Pace

`speed` of the browser group (a percentage, 0–100 inclusive, default 100)
controls how fast the browser executes the run: 100 — full speed, exactly the
default behavior; lower values slow the run down linearly — 0 is the slowest
supported pace. The mapping is Playwright's native `slow_mo`: the browser
inserts `int((100 − speed) × 30)` ms between its operations. It is an
ordinary layered setting — file, env (`PRETTYPLAY_BROWSER_SPEED`), per-test
override:

```python
from prettyplay import BrowserConfig, PrettyConfig, PrettyPlay

test = PrettyPlay(
    "demo",
    config=PrettyConfig(browser=BrowserConfig(speed=40)),
)
```

- One value per test, fixed for the whole run — it applies at browser start
  in every launch mode (local headed, local headless, remote connect);
  replays and strict runs take it identically
- The fixed-delays rule for generated step code is untouched: `slow_mo` is a
  browser-process start parameter, not a code wait; group blocks slow down
  through their own library-level pauses instead — see
  [Groups](reference/groups.md)
- An out-of-range or malformed value fails at configuration load — the error
  names the dotted setting `browser.speed`, the received value and the
  accepted form (an integer 0-100 inclusive); never a silent ignore

## Strict mode

`strict = true` (env `PRETTYPLAY_STRICT`, programmatically assembled config) switches the run
to replay-only: cached code executes honestly and nothing is ever
(re)generated. A cache miss fails as an incurable step; a failed cached step
is at most classified — never regenerated. Classification is the only LLM call
strict mode makes; without LLM access the failure raises immediately by step
type — see [Failure taxonomy](reference/failure-taxonomy.md) and
[Getting started](getting-started.md#strict-mode-replay-only-ci-runs).

## Rules

- LLM API keys are never stored in the config file — secrets come only from
  environment variables: `OPENAI_API_KEY` for openai, `ANTHROPIC_API_KEY` or
  `ANTHROPIC_AUTH_TOKEN` for anthropic (the Bearer credential; the API key
  wins when both are set)
- Invalid configuration fails loudly: `ConfigurationError` names the setting,
  the received value and the allowed values; the raw pydantic error stays
  chained for debugging
- The provider set: `openai`, `anthropic`; the browser name set: `chromium`,
  `firefox`, `webkit`, `chrome`, `msedge`
- A non-empty `browser.endpoint` must be a valid ws/wss or http/https URL —
  http/https is a CDP endpoint of the chromium family only
- A non-empty `site.base_url` is an http/https URL with a host — violations
  fail loudly at load
- The cache root default: `<cwd>/.prettyplay/cache/` — anchored at the working
  directory of the run, wherever the pyproject.toml was found
