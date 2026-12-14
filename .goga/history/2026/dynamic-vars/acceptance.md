# Final Acceptance Report — dynamic-vars

Date: 10/12/26 · Branch: `dynamic-vars` · Base: `f8de6b7` (merge PR #2)

## Summary

Final acceptance of the dynamic step parameters functionality — the `{% dynamic %}`
reference family resolved per execution through the DYNAMICS channel with any-typed
`vars`. The triple consistency across CODEMANIFEST, implementation and `.usages/*.md`
was verified cell by cell: the linter and the drift/contract comparisons are clean on
every scoped cell, the usage examples were executed against the real facade, the frozen
prompt mirrors were proven byte-identical to their practices, and the full suite of
1736 tests passes with 99% line coverage on the changed modules. No critical or
warning findings; no contract updates were required during acceptance.

## Acceptance Scope

Resolved from `git diff f8de6b7...HEAD` (arguments empty, branch changes selected).

| Cell | Change types |
|---|---|
| `prettyplay/engine/renderer` | CODE, MANIFEST, USAGE, TEST |
| `prettyplay/llm` | CODE, MANIFEST, USAGE, TEST |
| `prettyplay/engine` | CODE, MANIFEST, USAGE, TEST |
| `prettyplay/engine/groups` | CODE, MANIFEST, USAGE, TEST |
| `prettyplay/engine/steering` | CODE, MANIFEST, USAGE, TEST |
| `prettyplay` (root facade) | CODE, MANIFEST, USAGE, TEST |

Project usages changed: `.goga/usages/cooks/jinja.md`,
`.goga/usages/prompts/step_generation.md` (documentation-only companions of the
manifests). All six cells carry a CODEMANIFEST and a `.usages/` directory.

Affected dependencies: none outside the scope — every dependent of a changed cell
(root facade, groups, steering) is itself a changed cell; the schema confirms no
external importer of the changed APIs.

## CODEMANIFEST Status

**CONSISTENT — 0 updates applied.**

- `goga lint`: 13 cells, 0 errors.
- `goga drift <cell>`: exit 0 on all six cells — declared and code-derived views agree.
- `goga contract <cell>`: exit 0 on all six cells. The 104 textual field deltas are
  extractor cosmetics, not contract violations:
  - semantic return labels (`-> code: str` vs `-> str`) — the DSL-mandated style;
  - pydantic field-based constructors reported as `()` — the kw_only mapping;
  - root-facade re-exports (`PrettyConfig`, `BrowserConfig`, `SiteConfig`, `StepHooks`)
    unresolvable in the codegraph — declared as embeddings `->T: {}` per DSL;
  - `baseline_timeout_ms = _PLAYWRIGHT_DEFAULT_TIMEOUT_MS` vs `= 30000` — the constant
    is `30_000.0` (execution.py:13); identical value.
  - Pre-existing minor defaults (`structure: str = ""` in `check_step_compliance`,
    facade `__init__` defaults) are unchanged by this branch — out of scope.
- Algorithm comparison of the dynamics channel against the implementation (renderer
  grammar/availability/collision/marker machinery, `resolve_dynamics`, the per-execution
  DYNAMICS write of `run_step_code`, pre-flight rule 6a, the generator `_runner`
  closure and static-only INPUTS, the compliance DYNAMICS block, the steering turn
  threading, the group row re-render, the executor replay closure, the mapping-only
  `vars` validation): **match on behavior, algorithm, flow, guarantees and practices**.
- Frozen mirrors verified: the generation prompt mirrors in `generator.py` and
  `steering.py` are identical to each other and to the `system_prompt` practice core;
  the `COMPLIANCE_PROMPT` mirror in `compliance.py` is identical to the manifest's
  inline `compliance_prompt` (modulo YAML block indentation).
- Baseline audit: `conventions` usage and the baseline annotation are present in all
  six manifests.

## Usages Status

**CONSISTENT — 0 updates applied.**

- Integrity: every local `Usages` file exists, every imported usage resolves to a
  provider cell file, every connected usage is referenced in at least one annotation
  (checked programmatically across the six cells).
- Example validity: the `rendering.md` dynamic-reference example was executed against
  the real facade — instruction `<dynamic:NAME>` placeholders, verbatim addressing
  text, first-reach bindings, callable resolution, per-execution freshness, module-dict
  creation and latest-capture reads all reproduce the documented output exactly.
- Loud-failure examples verified live: wrong grammar shape, unavailable vars entry,
  unpublished capture, one name through both sources.
- The `steps.md` consumer examples (callable OTP, float total, memory dynamic) match
  the facade signatures (`vars: dict[str, object] | None`, mapping-only validation).

## Test Coverage Assessment

**EXCELLENT.**

- Test run: **1736 passed, 3 skipped** (browser-only skips via `pytest.mark.skipif`,
  per conventions); `ruff check prettyplay/` — all checks passed.
- 81 new test functions plus the 363-line `tests/test_dynamics_integration.py`
  end-to-end file were added by the branch.
- Coverage of the changed modules: renderer/render.py 97%, execution.py 98%,
  preflight.py 97%, generator.py 100%, compliance.py 96%, groups/outcome.py 100%,
  groups/recovery.py 99%, steering.py 99%, llm/_request.py 99%, both providers 98–99%,
  executor.py 100%, groups.py 99%, scenario.py 99% — project total 99%.
- Contract points from the manifests map to named tests, including: grammar and
  whitespace-control spans, placeholder/verbatim duality, first-reach dedup, inactive
  branches, availability and collision authoring errors, callable-per-execution and
  settle-retry freshness, byte-identical dynamics-free requests, static-only INPUTS and
  the DYNAMICS block in both providers, compliance-signature ordering, pre-flight rule
  6a across binding forms, steering turn threading, group row re-render failures,
  strict-mode ordering (availability before the strict miss), one cache entry across
  different values.

## Critical Findings

None.

## Warnings

None.

## Applied Updates

None — acceptance modified no contract, usage or test file. The only repository change
of this stage is this report (plus the earlier plan-file move commit `9b87c73`).

## Risks

| Risk | Severity | Mitigation |
|---|---|---|
| `_DYNAMIC_SOURCE_PHRASES[binding.source]` would KeyError on a foreign source label | Low | The renderer enforces the closed set {vars, memory} at parse time; `DynamicBinding` is only produced by `render_step` |
| Dynamic values of exotic types (callables returning page objects) could cross the worker boundary | Low | The facade never invokes callables; resolution happens inside `run_step_code` on the calling thread and the value is consumed by step code in the worker — documented in `jinja` and `rendering` practices |
| Uncovered defensive lines (render.py 104–114, 578) | Info | Defensive authoring-error branches mirrored by the marked variants; covered paths assert the contract |

## Verdict

**ACCEPTED** — all pipeline steps passed with zero critical and zero warning findings;
test coverage is EXCELLENT (99% on the changed modules, full dynamics-channel mapping);
the triple consistency CODEMANIFEST ↔ implementation ↔ usages holds on every scoped
cell.
