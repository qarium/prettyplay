"""Execution of step code of the fixed form through the run primitive of the page handle."""

from contextlib import contextmanager

from playwright.sync_api import Page

from ..driver import PageFacade
from ..failures import PrettyplayError
from .renderer import DynamicBinding, StepMemory

#: The Playwright library default action timeout of a genuine page, in milliseconds —
#: the public API has no getter, so the baseline restore names the value explicitly.
_PLAYWRIGHT_DEFAULT_TIMEOUT_MS = 30_000.0


@contextmanager
def _temporary_timeout(page: PageFacade | Page, timeout_ms: float, baseline_ms: float):
    page.set_default_timeout(timeout_ms)

    try:
        yield
    finally:
        # unconditional restore — the probe bound never outlives its candidate
        page.set_default_timeout(baseline_ms)


def resolve_dynamics(
    bindings: list[DynamicBinding], vars: dict[str, object] | None, memory: StepMemory
) -> dict[str, object]:
    """Resolve the current value of every dynamic binding of one step execution.

    One call per execution of the step code — the caller (:func:`run_step_code`)
    owns the timing, so every execution — first run, settle retry, cached
    replay, healing, recovery row, steering turn — observes freshly resolved
    values. A ``vars``-source binding reads its call input and invokes it once
    when the value is callable; a ``memory``-source binding reads the latest
    published capture. The resolved values are exactly what the execution
    writes into the module-level ``DYNAMICS`` dict of the code; no log record,
    event or request ever sees them.

    Args:
        bindings: The dynamic bindings of the prepared step, in first-reach
            order; empty — nothing resolves.
        vars: The call-local input bindings as passed at the original call —
            the source the ``vars`` bindings resolve through; None — none.
        memory: The test memory — the source the ``memory`` bindings resolve
            through, read as of this execution.

    Returns:
        The resolved values keyed by the runtime key of each binding —
        ``vars.`` plus the input name for a call input, the capture name for a
        memory reference — in binding order.

    Raises:
        PrettyplayError: A binding names a value absent from its source — the
            defensive direct-caller branch; the executor paths check
            availability at render time. A callable that raised — the failure
            names the input and chains the original exception as its cause.
    """
    values: dict[str, object] = {}
    inputs = {} if vars is None else vars
    snapshot: dict[str, str] | None = None

    for binding in bindings:
        if binding.source == "vars":
            if binding.name not in inputs:
                raise PrettyplayError(f"the dynamic reference 'vars.{binding.name}' is not a call input of this step")

            value = inputs[binding.name]

            try:
                values[binding.key] = value() if callable(value) else value
            except Exception as error:
                # the input is named — the failure reaches the history, the classification and the engineer
                raise PrettyplayError(f"the dynamic input '{binding.name}' failed to resolve: {error}") from error

            continue

        if snapshot is None:
            snapshot = memory.snapshot()

        if binding.name not in snapshot:
            raise PrettyplayError(f"the dynamic reference '{binding.name}' is not a published capture of this test")

        values[binding.key] = snapshot[binding.name]

    return values


def run_step_code(  # noqa: PLR0913 — the signature is fixed by the engine cell contract
    code: str,
    page: PageFacade,
    *,
    action_timeout_ms: float | None = None,
    baseline_timeout_ms: float = _PLAYWRIGHT_DEFAULT_TIMEOUT_MS,
    dynamics: list[DynamicBinding] | None = None,
    vars: dict[str, object] | None = None,
    memory: StepMemory | None = None,
) -> dict[str, str] | None:
    """Execute step code of the fixed form against the page handle of the test.

    Args:
        code: the step code text produced by generation or loaded from the
            cache — compiled and resolved on the calling thread, Playwright
            untouched.
        page: the page handle of the current test — the whole step call
            crosses the worker boundary as one unit, the step receives the
            genuine sync Page.
        action_timeout_ms: the probe bound of a candidate execution — the
            page default action timeout set inside the worker right before
            the step call, so a wrong locator fails fast instead of burning
            the page default; None — the page default stays untouched.
        baseline_timeout_ms: the restore target of the probe bound, in
            milliseconds — the page default the finally of the probe head
            re-establishes after the candidate; the default — the Playwright
            library default (30 s); the calling loops pass the configured
            browser timeout baseline.
        dynamics: the dynamic bindings of the prepared step — each execution
            resolves the current values and writes them into the module-level
            ``DYNAMICS`` dict of the code before the step call under the
            runtime key of each binding — ``vars.`` plus the input name for a
            call input, the capture name for a memory reference — replacing
            the dict's whole content (never merging into it; created and bound
            when the code defines none); None or empty — no runtime reads,
            the execution is identical to a dynamics-free step.
        vars: the call-local input bindings of the step, values of any type
            as passed — the source the ``vars`` bindings resolve through; a
            callable value fires once per execution; None — none.
        memory: the test memory — the source the ``memory`` bindings resolve
            through, read as of this execution; None — no memory bindings.

    Returns:
        The step function's return as-is — the dictionary of declared names
        to observed strings for a step with declarations, None for a
        declaration-free step; plain data only.

    Raises:
        Exception: whatever the step code raises propagates as-is — never
            swallowed, translated or retried here; the engine classifies it.
            A dynamic callable that raised arrives as a ``PrettyplayError``
            naming its input, the original exception chained as the cause.
    """
    namespace: dict[str, object] = {}  # self-contained code: the page argument and the allowed imports only

    # the engine contract: compile and resolve on the calling thread, Playwright untouched
    exec(compile(code, "<prettyplay-step>", "exec"), namespace)

    step_fn = namespace["step"]

    if dynamics:
        # the per-execution value channel: resolve now, replace (never merge) the module dict
        values = resolve_dynamics(dynamics, vars, memory)

        module_dynamics = namespace.get("DYNAMICS")

        if not isinstance(module_dynamics, dict):
            module_dynamics = {}
            namespace["DYNAMICS"] = module_dynamics

        module_dynamics.clear()
        module_dynamics.update(values)

    target = step_fn

    if action_timeout_ms is not None:

        def probe(page: object) -> object:
            with _temporary_timeout(page, action_timeout_ms, baseline_timeout_ms):
                return step_fn(page)

        target = probe

    # the engine contract: one worker unit — the whole step against the genuine sync Page
    return page.run(target)
