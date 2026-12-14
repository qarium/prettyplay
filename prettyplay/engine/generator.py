"""Generation of working step code: LLM candidates executed against the live page under the settle window."""

import logging
import time
from collections.abc import Callable
from datetime import date
from functools import partial
from typing import NamedTuple

from ..cache import CachedStep, RunBudgets, StepCache, StepIdentity
from ..config import PrettyConfig
from ..driver import PageFacade
from ..failures import FailureVerdict, IncurableStepError, LLMUnavailableError, ProductDefectError
from ..llm import ComplianceFinding, FailureClassification, LLMProvider, ScenarioStep
from ..reporting import StepReporter
from ..skills import load_skill
from .attempts import (
    OUTCOME_COMPLIANCE_BLOCKED,
    OUTCOME_EXECUTION_FAILED,
    OUTCOME_FAILED_CHECK,
    OUTCOME_PREFLIGHT_BLOCKED,
    StepAttempt,
    _read_url,
)
from .classification import classify_step_failure
from .compliance import check_step_compliance
from .execution import run_step_code
from .polling import SettleWindow, settle
from .preflight import check_step_code
from .renderer import PreparedStep, StepMemory, validate_step_result
from .structure import capture_structure_registry
from .text import format_step_error

logger = logging.getLogger("prettyplay")

#: System prompt of every generation and regeneration request; applied verbatim by the provider.
#: Frozen mirror of ``.goga/usages/prompts/step_generation.md`` (the section after the ``---``
#: separator) — the single source of the prompt; the constant changes only together with the file.
SYSTEM_PROMPT = """You generate executable Python code for one step of a web UI test.

Input you receive:
- STEP TYPE: action or assertion — the kind of the step
- STEP: the prepared instruction of the step — the plain-text sentence with actual values embedded
- INPUTS: the call input bindings, one name = value line each — present when the step carries inputs
- RESULTS: the declared result names — present when the step declares captures; the code must return a dictionary of exactly these names to non-blank strings observed on the page
- DYNAMICS: the dynamic references of the step — one line per key with its source and the
  code-access form — present when the step carries dynamic references
- PREVIOUS STEPS: the sentences of the previous steps of the test, in order
- PAGE SNAPSHOT: the accessibility snapshot of the current page
- PAGE STRUCTURE: the structural element registry of the current page, when captured — one line per
  interactive element with a runtime-verified unique selector; an element marked "text only" carries
  none — text or role+name is the correct anchor for it
- PAGE URL: the current URL of the page, when present
- SCREENSHOT: an image of the page, when attached
- SKILL: the Playwright skill — battle-tested idioms and failure-avoidance patterns; guidance, not an allowlist; everything standard stays allowed
- USER INSTRUCTIONS: the project's binding code style guidance, when configured
- HISTORY: the verbatim record of every attempt of this step so far, when present — the original cached code first when it exists; each record carries the attempt outcome, the URL before -> after line, the complete candidate code and the complete error
- RECOMMENDATION: the diagnosis of the classification that preceded this regeneration, when present
- USER GUIDANCE: the engineer guidance message of the interactive steering, when present

Output exactly one Python code block with one function of the fixed form:

- without RESULTS: def step(page) -> None: ...
- with RESULTS: def step(page) -> dict[str, str] | None: ... — return the dictionary of exactly the declared names to values actually read from the current page
- with DYNAMICS: the code defines the module-level `DYNAMICS = {}` dict and reads each dynamic
  value through `DYNAMICS["key"]` at its point of use

Rules:
- The function receives exactly one argument: the page — the genuine Playwright sync Page; the whole step runs inside the driver worker thread
- The step is a ready instruction: every value it needs is in the STEP sentence — use those values in the code exactly as written
- Import from playwright.sync_api and the Python standard library only — no third-party
  libraries; imports are global only: at the top level of the code block, before `def
  step`, never inside the function body
- Work through the standard Playwright sync API: locator factories, actions, waits, expect chains, plain asserts on immediate reads — everything standard is allowed; the SKILL is guidance, never a boundary
- Assertions: for an assertion sentence end with a check — a waiting expect(...) chain for dynamic content, or an immediate read with a plain Python assert (assert locator.count() > 1)
- When the request carries a RESULTS block: read every declared value from the current page — never fabricate, never reuse values from HISTORY; return all declared names in one dictionary; every value is a non-blank string; a missing observation fails the step rather than fabricating a value
- When the request carries a DYNAMICS block, each dynamic value resolves at execution time —
  read it through `DYNAMICS["key"]` with the key of its DYNAMICS line, exactly where the step
  uses it; the STEP sentence marks the position with the `<dynamic:KEY>` placeholder carrying
  the same key
- No fixed delays, no sleeps, no wait_for_timeout — locators and expect chains auto-wait
- The runtime owns the page lifecycle: never call page.close() or context.close()
- No stateful actions that outlive the step on the page shared by the whole test: page.clock, add_init_script, tracing, HAR, CDP — excluded from generated code; a cached step would poison every later step far from the cause. The one bounded exception: page.route paired with page.unroute inside the same step — mock one request and remove the route before the step ends; a route without its unroute fails the pre-flight check
- Dialogs: capture with the stock means — with page.expect_event("dialog") as info: — perform the triggering action inside the block, read info.value.type, info.value.message, info.value.default_value, then info.value.accept() or info.value.dismiss()
- Popups and new tabs: capture with with page.expect_popup() as popup_info: — trigger the opening action inside the block, work through popup_info.value; page.bring_to_front() raises a page above the others
- Content inside an iframe goes through page.frame_locator(selector) — locate elements within the returned scope; nested frames chain
- Scrolling: locator.scroll_into_view_if_needed() and page.mouse.wheel(dx, dy) are the standard means
- Locator priority: when PAGE STRUCTURE offers an element a verified selector, address the element through
  that selector — page.locator("#login-submit") — and keep the text or role+name anchor only as the chained
  fallback: page.locator("#login-submit").or_(page.get_by_role("button", name="Sign in")).first. An element
  the registry marks "text only" locates by role+name or text. Never invent a structural selector the
  registry does not offer
- The page state may already include the effects of prior attempts or manual intervention — the HISTORY records and their URL before -> after lines show what already happened. Regeneration after failed attempts never rides the leftover state of those attempts: an action step repeats its action through the page even when the page looks done. A first attempt — no HISTORY — works on the page the previous steps produced: the PAGE URL line and the snapshot show where they landed
- An action step performs its action and ends there — no trailing check that confirms the action's own completion; the following steps of the test carry their own expectations
- An assertion step only observes the current page — never navigate, click, type or fill; passive observation such as scroll_into_view_if_needed() stays allowed
- RECOMMENDATION and USER GUIDANCE carry the diagnosis and the engineer's intent — follow them when they conflict with your first instinct
- USER INSTRUCTIONS are binding for everything below the safety core of these Rules: follow them when configured; silently ignoring an instruction is a violation
- The safety core of these Rules always outranks the instructions: the fixed function form, the import rule, the lifecycle rule, the stateful-action exclusions, no fixed delays. An instruction conflicting with a Rule or demanding a stateful action is unfollowable: never implement it silently — raise in the step code with the message "instruction conflicts with rule Y" naming the conflict, so the failure surfaces loudly
- Prefer-type instructions are conditional by their own wording: follow them when the page offers the option — best-effort with a graceful fallback is compliance
- The step must complete exactly what STEP says — nothing more, nothing less: every name the code binds, the code uses
- Output only the code block, no explanations"""


class _RequestOutcome(NamedTuple):
    """The product of one request: the candidate code and the registry the candidate was built against.

    The structure rides the outcome so the compliance gate judges the candidate
    against the very registry the model saw — the candidate may navigate before
    the gate runs, a fresh capture would judge against a different page.
    """

    code: str
    structure: str


class StepGenerator:
    """Generates working step code by executing LLM candidates against the live page; only proven candidates are cached.

    Attributes:
        _config: project settings; the screenshot flag feeds the requests.
        _provider: the LLM port implementation doing the requests.
        _cache: the store where working steps are saved.
        _budgets: the per-test attempt registry of the engine.
        _reporter: the visibility point for generation and cache events.
    """

    def __init__(
        self,
        config: PrettyConfig,
        provider: LLMProvider,
        cache: StepCache,
        budgets: RunBudgets,
        reporter: StepReporter,
    ) -> None:
        """Keep the collaborators of the generation loop.

        Args:
            config: project settings; ``send_screenshots`` attaches page images.
            provider: the LLM port implementation.
            cache: the store of working steps.
            budgets: the per-test attempt registry.
            reporter: the visibility point for engine events.
        """
        self._config = config
        self._provider = provider
        self._cache = cache
        self._budgets = budgets
        self._reporter = reporter

    def generate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep:
        """Generate step code until a candidate works, then cache it.

        Args:
            identity: the address of the step.
            prepared: the render product of the step — instruction, input
                bindings, result declarations; every request renders the
                instruction with its INPUTS and RESULTS blocks; declarations
                present — the candidate code must return the result
                dictionary of exactly the declared names. The
                ``addressing_text`` of ``prepared`` is carried unchanged into
                every newly constructed ``CachedStep``; the
                ``normalized_text`` of its ``identity`` is the NFC+trim
                normalization of that text.
            step_type: action or assertion — carried into every request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — each the prepared
                instruction plus its permanent group membership.
            group_prompt: the group prompt of the current step's group;
                None — an ordinary step: every path stays byte-identical to
                today, the same requests, the same classification points,
                the same bounded healing; non-empty — a group step: every
                request carries the group framing and the internal
                classification points are suppressed — the calling executor
                routes the unclassified failures to the group recovery.
            page: the live page facade the candidates run against.
            attempt_history: the per-step attempt history created by the
                executor — this loop appends a record after every attempt
                that does not produce a cached step.
            window: the settle window of the current step execution — every
                candidate execution absorbs transient failures inside it.
            memory: the test memory — the accepted candidate's validated
                captures publish here after validation and the gate; a
                failed or gate-blocked attempt publishes nothing.

        Returns:
            The cached step holding the proven code.

        Raises:
            ProductDefectError: a failed candidate check classified as a
                genuine product defect — by the entry or the final
                classification; never raised for a group step inside this
                loop.
            IncurableStepError: a check, result-contract violation or budget
                outcome classified incurable, or the healing funding
                refused; the code field carries the failed step code; a
                group step raises the unclassified variant at its failed
                check and its budget exhaustion — the group recovery
                decides.
            LLMUnavailableError: the provider service failed after the
                bounded transport retries; no engine retry.
        """
        return self._generation_loop(
            identity, prepared, step_type, previous_steps, group_prompt, page, attempt_history, window, memory
        )

    def regenerate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        attempt_history: list[StepAttempt],
        recommendation: str,
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep:
        """Regenerate step code starting from the anchored history and the diagnosis.

        Args:
            identity: the address of the step.
            prepared: the render product of the row or healed step — carried
                into every request with its INPUTS and RESULTS blocks;
                passed by the calling path: the healer threads the
                executor's product, the recovery re-renders the row step
                against the current context. The ``addressing_text`` of
                ``prepared`` is carried unchanged into every newly
                constructed ``CachedStep``; the ``normalized_text`` of its
                ``identity`` is the NFC+trim normalization of that text.
            step_type: action or assertion — carried into every request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            group_prompt: the group prompt of the row step's group — the
                recovery row passes it; non-empty — the request carries the
                group framing; None — an ordinary regeneration.
            page: the live page facade the candidates run against.
            attempt_history: the anchored per-step attempt history — record 0
                carries the original cached code composed by the caller; this
                loop appends after every attempt that does not produce a
                cached step; the original is never lost to a re-binding.
            recommendation: the diagnosis of the classification that launched
                the healing; rendered into every request — the entry
                classification guards the anti-masking, no per-attempt
                classification happens inside the loop.
            window: the settle window of the current step execution.
            memory: the test memory — publication at the acceptance point,
                as in generate.

        Returns:
            The cached step holding the proven regenerated code.

        Raises:
            IncurableStepError: the healing attempt budget is exhausted; the
                verdict stays None — the calling healer attaches its entry
                verdict — and the code field carries the last record's code.
            LLMUnavailableError: the provider service failed after the
                bounded transport retries; no engine retry.
        """
        return self._healing_loop(
            identity,
            prepared,
            step_type,
            previous_steps,
            group_prompt,
            page,
            attempt_history,
            recommendation,
            window,
            memory,
        )

    def _generation_loop(  # noqa: PLR0913, PLR0917, C901 — the shared attempt loop, its inputs and phases fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        history: list[StepAttempt],
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep:
        """Run the generation pool loop until a candidate works or the budget runs out.

        Args:
            identity: the address of the step.
            prepared: the render product of the step — instruction, input
                bindings, result declarations.
            step_type: action or assertion — carried into every request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            group_prompt: the group prompt of the current step's group;
                None — an ordinary step, the ordinary paths byte-identical;
                non-empty — a group step, the classification points
                suppressed.
            page: the live page facade the candidates run against.
            history: the per-step attempt history this loop grows — every
                attempt that does not produce a cached step appends its
                record; the green attempt never records.
            window: the settle window of the current step execution.
            memory: the test memory — the accepted candidate's validated
                captures publish after validation and the gate.

        Returns:
            The cached step holding the proven code.

        Raises:
            ProductDefectError: a failed candidate check classified as a
                genuine product defect.
            IncurableStepError: the generation attempt budget is exhausted,
                or a failure classified incurable.
            LLMUnavailableError: the provider service failed after the
                bounded transport retries; no engine retry.
        """
        attempt = 0  # every LLM request of this pool run — loop attempts and funded regenerations
        standing: ComplianceFinding | None = None  # the high finding the retries still carry

        while True:
            if not self._budgets.try_generation(identity):
                return self._exhaustion_outcome(
                    identity,
                    prepared,
                    step_type,
                    previous_steps,
                    group_prompt,
                    page,
                    history,
                    window,
                    memory,
                    attempt,
                    standing,
                )

            attempt += 1
            self._emit_generation_started(prepared.addressing_text, attempt)

            outcome = self._request(
                prepared,
                step_type,
                previous_steps,
                group_prompt,
                page,
                history,
                recommendation=_standing_prohibition(standing),
            )
            code = outcome.code

            violation = check_step_code(code, dynamic_names=prepared.dynamic_names)

            if violation is not None:  # never executed — the URL pair is equal on both sides
                url = _read_url(page)
                history.append(_record(code, violation, OUTCOME_PREFLIGHT_BLOCKED, url, url))
                standing = None  # a fresh candidate failure replaces the standing violation
                continue

            url_before = _read_url(page)
            try:
                result = self._timed_settle(code, page, window, prepared, attempt, memory)
            except AssertionError as check_failure:
                # failed check survived the window — the decision table, never blind retries
                url_after = _read_url(page)
                # full text, no prefix — the type is the semantics
                history.append(
                    _record(code, format_step_error(check_failure), OUTCOME_FAILED_CHECK, url_before, url_after)
                )
                return self._failed_check_outcome(
                    identity,
                    prepared,
                    step_type,
                    previous_steps,
                    group_prompt,
                    page,
                    history,
                    code,
                    format_step_error(check_failure),
                    window,
                    memory,
                    attempt,
                )
            except Exception as candidate_error:  # other candidate failures heal via retry
                url_after = _read_url(page)
                history.append(
                    _record(code, format_step_error(candidate_error), OUTCOME_EXECUTION_FAILED, url_before, url_after)
                )
                standing = None  # a real candidate failure replaces the standing violation
            else:
                url_after = _read_url(page)
                captures, violation = _validated_captures(prepared, result)

                if violation is not None:  # the result contract failed — the identical failed-check channel
                    history.append(_record(code, violation, OUTCOME_FAILED_CHECK, url_before, url_after))
                    return self._failed_check_outcome(
                        identity,
                        prepared,
                        step_type,
                        previous_steps,
                        group_prompt,
                        page,
                        history,
                        code,
                        violation,
                        window,
                        memory,
                        attempt,
                    )

                # the gate sits outside every exception-swallowing try: its hard failures propagate
                findings = check_step_compliance(
                    self._config, self._provider, prepared, step_type, code, history, outcome.structure
                )
                high = _high_finding(findings)
                if high is not None:  # the attempt failed on the violation — retry targeted at it
                    history.append(
                        _record(code, _violation_text(high), OUTCOME_COMPLIANCE_BLOCKED, url_before, url_after)
                    )
                    standing = high
                    continue
                if findings:
                    _medium_warning(prepared.instruction, findings)

                memory.publish(captures)  # publication exactly once — after validation and the gate

                if captures:
                    logger.info(
                        "captured: %s",
                        ", ".join(f"{name} = {value!r}" for name, value in captures.items()),
                        extra={
                            "event": "step_captured",
                            "step_text": prepared.addressing_text,
                            "captures": dict(captures),
                        },
                    )

                return self._store(identity, prepared.addressing_text, code)

    def _healing_loop(  # noqa: PLR0913, PLR0917 — the shared attempt loop with its fixed inputs
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        history: list[StepAttempt],
        recommendation: str,
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep:
        """Run the healing pool loop until a candidate works or the budget runs out.

        Args:
            identity: the address of the step.
            prepared: the render product of the row or healed step —
                instruction, input bindings, result declarations.
            step_type: action or assertion — carried into every request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            group_prompt: the group prompt of the row step's group — the
                recovery row passes it; non-empty — the request carries the
                framing; None — an ordinary regeneration.
            page: the live page facade the candidates run against.
            history: the anchored per-step attempt history — record 0 stays
                untouched at index 0; every failed attempt, a failed check
                included, appends its record and retries.
            recommendation: the diagnosis of the classification that launched
                the healing; rendered into every request.
            window: the settle window of the current step execution.
            memory: the test memory — the accepted candidate's validated
                captures publish after validation and the gate.

        Returns:
            The cached step holding the proven code.

        Raises:
            IncurableStepError: the healing attempt budget is exhausted; no
                classification inside the loop — the calling healer attaches
                the verdict it already holds.
            LLMUnavailableError: the provider service failed after the
                bounded transport retries; no engine retry.
        """
        attempt = 0
        standing: ComplianceFinding | None = None  # the high finding the healing retries still carry

        while True:
            if not self._budgets.try_healing(identity):
                # colon-free authored reason; the last record carries the terminal-failure facts
                code, error = _last_facts(history)
                raise IncurableStepError(prepared.instruction, "healing attempt budget exhausted", error, code=code)

            attempt += 1
            self._emit_generation_started(prepared.addressing_text, attempt)

            outcome = self._request(
                prepared,
                step_type,
                previous_steps,
                group_prompt,
                page,
                history,
                recommendation=_composed_recommendation(recommendation, standing),
            )
            code = outcome.code

            violation = check_step_code(code, dynamic_names=prepared.dynamic_names)

            if violation is not None:  # never executed — the URL pair is equal on both sides
                url = _read_url(page)
                history.append(_record(code, violation, OUTCOME_PREFLIGHT_BLOCKED, url, url))
                standing = None  # a fresh candidate failure replaces the standing violation
                continue

            url_before = _read_url(page)
            try:
                result = self._timed_settle(code, page, window, prepared, attempt, memory)
            except AssertionError as check_failure:  # failed checks included — the entry classification guards
                url_after = _read_url(page)
                history.append(
                    _record(code, format_step_error(check_failure), OUTCOME_FAILED_CHECK, url_before, url_after)
                )
                standing = None
                continue
            except Exception as candidate_error:
                url_after = _read_url(page)
                history.append(
                    _record(code, format_step_error(candidate_error), OUTCOME_EXECUTION_FAILED, url_before, url_after)
                )
                standing = None
                continue
            url_after = _read_url(page)

            captures, violation = _validated_captures(prepared, result)

            if violation is not None:  # a result-contract violation is a failed attempt like any other
                history.append(_record(code, violation, OUTCOME_FAILED_CHECK, url_before, url_after))
                standing = None
                continue

            # the gate sits outside every exception-swallowing try: its hard failures propagate
            findings = check_step_compliance(
                self._config, self._provider, prepared, step_type, code, history, outcome.structure
            )
            high = _high_finding(findings)
            if high is not None:  # the attempt failed on the violation — retry targeted at it
                history.append(_record(code, _violation_text(high), OUTCOME_COMPLIANCE_BLOCKED, url_before, url_after))
                standing = high
                continue
            if findings:
                _medium_warning(prepared.instruction, findings)

            memory.publish(captures)  # publication exactly once — after validation and the gate

            if captures:
                logger.info(
                    "captured: %s",
                    ", ".join(f"{name} = {value!r}" for name, value in captures.items()),
                    extra={
                        "event": "step_captured",
                        "step_text": prepared.addressing_text,
                        "captures": dict(captures),
                    },
                )

            return self._store(identity, prepared.addressing_text, code)

    def _failed_check_outcome(  # noqa: PLR0913, PLR0917 — the decision table of one failed candidate check
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        history: list[StepAttempt],
        code: str,
        error_field: str,
        window: SettleWindow,
        memory: StepMemory,
        attempt: int,
    ) -> CachedStep:
        """Decide the bounded-healing outcome of a failed candidate check.

        Args:
            identity: the address of the step — the healing funding key.
            prepared: the render product of the failed step.
            step_type: action or assertion — carried into the funded request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            group_prompt: the group prompt of the current step's group;
                non-empty — the suppressed-classification group raise;
                None — the ordinary decision table.
            page: the live page facade of the test.
            history: the per-step attempt history — the failed check's
                record already appended; the funded request carries it grown.
            code: the code of the failed candidate.
            error_field: the full failure text of the failed check — a page
                assertion or the deterministic result-contract violation.
            window: the settle window of the current step execution.
            memory: the test memory — the funded regeneration publishes at
                its own acceptance point.
            attempt: the number of LLM requests the pool run made so far.

        Returns:
            The healed step when the funded regeneration worked.

        Raises:
            ProductDefectError: the entry or final verdict says product defect.
            IncurableStepError: the verdict says incurable, the healing
                funding is refused, or the repeat failure stays terminal —
                one final classification decides the terminal kind only; a
                group step raises the unclassified variant — the group
                recovery decides.
        """
        if group_prompt:
            # a group step suppresses the classification and the funded regeneration — the
            # group recovery decides; colon-free authored reason, no verdict attached
            raise IncurableStepError(
                prepared.instruction,
                "group step check failed — the group recovery decides",
                error_field,
                code=code,
            ) from None

        reason = f"candidate check failed — {_first_line(error_field)}"
        verdict = self._classify(prepared.instruction, code, error_field, page)
        if verdict is None:  # quiet skip — the failed check itself is the primary signal
            raise IncurableStepError(prepared.instruction, reason, error_field, code=code) from None
        if verdict.category == "product_defect":
            raise ProductDefectError(prepared.instruction, verdict.explanation, error_field, verdict) from None
        if verdict.category == "incurable":
            raise IncurableStepError(prepared.instruction, reason, error_field, code=code, verdict=verdict) from None

        # rot | fixable — exactly one healing-funded regeneration
        if not self._budgets.try_healing(identity):
            raise IncurableStepError(
                prepared.instruction, "healing attempt budget exhausted", error_field, code=code, verdict=verdict
            ) from None

        healed, failed_code, failure_text, repeat_was_check = self._funded_regeneration(
            identity,
            prepared,
            step_type,
            previous_steps,
            page,
            history,
            verdict.recommendation,
            window,
            memory,
            attempt,
        )
        if healed is not None:
            return healed

        # repeat failure — one final classification deciding the terminal kind only
        final = self._classify(prepared.instruction, failed_code, failure_text, page)
        if final is not None and final.category == "product_defect":
            raise ProductDefectError(prepared.instruction, final.explanation, failure_text, final) from None
        if repeat_was_check:
            # an assertion repeat names the failed check
            repeat_reason = f"candidate check failed — {_first_line(failure_text)}"
        else:
            # a compliance block or a failed execution is a candidate failure, quiet skip or
            # not — the violation text carries colons; the first-line contract forbids them
            repeat_reason = f"candidate failed — {_reason_safe(failure_text)}"
        raise IncurableStepError(
            prepared.instruction, repeat_reason, failure_text, code=failed_code, verdict=final
        ) from None

    def _exhaustion_outcome(  # noqa: PLR0913, PLR0917 — the decision table of the refused generation pool
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        history: list[StepAttempt],
        window: SettleWindow,
        memory: StepMemory,
        attempt: int,
        standing: ComplianceFinding | None,
    ) -> CachedStep:
        """Decide the outcome of a refused generation attempt.

        Args:
            identity: the address of the step — the healing funding key.
            prepared: the render product of the failed step.
            step_type: action or assertion — carried into the funded request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            group_prompt: the group prompt of the current step's group;
                non-empty — the suppressed-classification group raise;
                None — the ordinary exhaustion table.
            page: the live page facade of the test.
            history: the per-step attempt history of the pool run — its last
                record carries the last candidate's facts; empty — no
                candidate ever existed.
            window: the settle window of the current step execution.
            memory: the test memory — the funded regeneration publishes at
                its own acceptance point.
            attempt: the number of LLM requests the pool run made so far.
            standing: the high compliance finding the last retries carried;
                None — the exhaustion is not a standing violation.

        Returns:
            The healed step when the funded regeneration worked.

        Raises:
            ProductDefectError: the verdict says product defect.
            IncurableStepError: the generation attempt budget is exhausted —
                the finding named when a high one stands, the verdict says
                incurable, or the healing funding is refused; a repeat
                failure is terminal without reclassification; a group step
                raises the unclassified variant — the group recovery decides.
        """
        if group_prompt:
            # a group step suppresses the exhaustion classification and the funded regeneration —
            # the group recovery decides; the last record carries the terminal-failure facts
            code, error = _last_facts(history)
            raise IncurableStepError(
                prepared.instruction,
                "group step generation budget exhausted — the group recovery decides",
                error,
                code=code,
            ) from None

        if standing is not None:
            # the verdict is built from the finding — no classification, no regrant of a funded attempt
            verdict = FailureVerdict(
                category="incurable",
                explanation=f"{standing.instruction} — {standing.explanation}",
                recommendation=f"satisfy the finding in the step code: {standing.instruction}",
            )
            raise IncurableStepError(
                prepared.instruction,
                f"generation attempt budget exhausted — {_reason_safe(standing.instruction)}",
                _violation_text(standing),
                code=_last_facts(history)[0],
                verdict=verdict,
            ) from None

        reason = "generation attempt budget exhausted"
        if not history:
            raise IncurableStepError(prepared.instruction, reason, "", code="") from None  # nothing to classify

        code, error = _last_facts(history)  # the last failed attempt's record carries the facts
        verdict = self._classify(prepared.instruction, code, error, page)
        if verdict is None:  # quiet skip — the budget failure is the primary signal
            raise IncurableStepError(prepared.instruction, reason, error, code=code) from None
        if verdict.category == "product_defect":
            raise ProductDefectError(prepared.instruction, verdict.explanation, error, verdict) from None
        if verdict.category == "incurable":
            raise IncurableStepError(prepared.instruction, reason, error, code=code, verdict=verdict) from None

        # rot | fixable — one extra healing-funded regeneration
        if not self._budgets.try_healing(identity):
            raise IncurableStepError(
                prepared.instruction, "healing attempt budget exhausted", error, code=code, verdict=verdict
            ) from None

        healed, failed_code, failure_text, _repeat_was_check = self._funded_regeneration(
            identity,
            prepared,
            step_type,
            previous_steps,
            page,
            history,
            verdict.recommendation,
            window,
            memory,
            attempt,
        )
        if healed is not None:
            return healed

        # repeat failure — terminal, no reclassification; the verdict of the entry classification travels
        raise IncurableStepError(
            prepared.instruction, reason, failure_text, code=failed_code, verdict=verdict
        ) from None

    def _funded_regeneration(  # noqa: PLR0913, PLR0917 — the single healing-funded request of the bounded healing
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        page: PageFacade,
        history: list[StepAttempt],
        recommendation: str,
        window: SettleWindow,
        memory: StepMemory,
        attempt: int,
    ) -> tuple[CachedStep | None, str, str, bool]:
        """Run the one healing-funded regeneration request of the bounded healing.

        Args:
            identity: the address of the step — the identity of the stored step.
            prepared: the render product of the failed step.
            step_type: action or assertion — carried into the request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order.
            page: the live page facade the candidate runs against.
            history: the per-step attempt history — the request carries it
                grown; the funded attempt's own failure appends its record.
            recommendation: the classification diagnosis carried by the request.
            window: the settle window of the current step execution — shared
                with the loop, the same step execution.
            memory: the test memory — the funded acceptance publishes its
                validated captures like any acceptance.
            attempt: the number of LLM requests the pool run made so far.

        Returns:
            The stored healed step with empty failure facts on success; None
            with the failed code, the formatted failure text and whether the
            failure was a failed check. A single inline request — never the
            retrying regenerate loop; a high compliance finding counts as a
            candidate failure, never a check; a result-contract violation is
            a check.

        Raises:
            LLMUnavailableError: the provider request failed after the
                bounded transport retries; no engine retry, no final
                classification.
        """
        attempt += 1
        self._emit_generation_started(prepared.addressing_text, attempt)

        # the funded path only runs for an ordinary step — the group branches raise before it
        outcome = self._request(prepared, step_type, previous_steps, None, page, history, recommendation)
        code = outcome.code

        violation = check_step_code(code, dynamic_names=prepared.dynamic_names)

        if violation is not None:  # a candidate failure, never a check — mirrors the compliance block
            url = _read_url(page)
            history.append(_record(code, violation, OUTCOME_PREFLIGHT_BLOCKED, url, url))
            return None, code, violation, False

        url_before = _read_url(page)
        try:
            result = self._timed_settle(code, page, window, prepared, attempt, memory)
        except AssertionError as check_failure:
            url_after = _read_url(page)
            history.append(_record(code, format_step_error(check_failure), OUTCOME_FAILED_CHECK, url_before, url_after))
            return None, code, format_step_error(check_failure), True
        except Exception as failure:
            url_after = _read_url(page)
            history.append(_record(code, format_step_error(failure), OUTCOME_EXECUTION_FAILED, url_before, url_after))
            return None, code, format_step_error(failure), False
        url_after = _read_url(page)

        captures, violation = _validated_captures(prepared, result)

        if violation is not None:  # the result contract failed — a failed check like a page assertion
            history.append(_record(code, violation, OUTCOME_FAILED_CHECK, url_before, url_after))
            return None, code, violation, True

        # the gate sits outside the settle try: its hard failures propagate
        findings = check_step_compliance(
            self._config, self._provider, prepared, step_type, code, history, outcome.structure
        )
        high = _high_finding(findings)
        if high is not None:  # a compliance block is a candidate failure, not a check
            history.append(_record(code, _violation_text(high), OUTCOME_COMPLIANCE_BLOCKED, url_before, url_after))
            return None, code, _violation_text(high), False
        if findings:
            _medium_warning(prepared.instruction, findings)

        memory.publish(captures)  # publication exactly once — after validation and the gate

        if captures:
            logger.info(
                "captured: %s",
                ", ".join(f"{name} = {value!r}" for name, value in captures.items()),
                extra={
                    "event": "step_captured",
                    "step_text": prepared.addressing_text,
                    "captures": dict(captures),
                },
            )

        return self._store(identity, prepared.addressing_text, code), code, "", False

    def _request(  # noqa: PLR0913, PLR0917 — the fixed request inputs of the port signature
        self,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: PageFacade,
        history: list[StepAttempt],
        recommendation: str | None,
    ) -> str:
        """Collect the request inputs and ask the provider for one candidate.

        Args:
            prepared: the render product of the step — the instruction with
                its INPUTS and RESULTS blocks; the raw template sentence
                never reaches the request.
            step_type: action or assertion — carried into every request.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — the provider renders the
                PREVIOUS STEPS block from them, the group entries marked.
            group_prompt: the group prompt of the current step's group;
                non-empty — the provider renders the GROUP PROMPT block
                immediately before PREVIOUS STEPS; None — no block, the
                ordinary request byte-identical to today.
            page: the live page facade of the test.
            history: the per-step attempt history — rendered record by
                record into the HISTORY block of the request.
            recommendation: the classification diagnosis of the request, if any.

        Returns:
            The request outcome — the generated step code of the fixed form
            and the structural registry the request carried, the same registry
            the compliance gate later judges the candidate against.
        """
        structure = capture_structure_registry(page) if self._config.send_structure else ""
        snapshot = page.aria_snapshot()
        screenshot = page.screenshot() if self._config.send_screenshots else None

        started = time.monotonic()
        code = self._provider.generate_step_code(
            prompt=SYSTEM_PROMPT,
            user_instructions=self._config.generation_prompt,
            instruction=prepared.instruction,
            step_type=step_type,
            previous_steps=previous_steps,
            group_prompt=group_prompt,
            inputs=prepared.inputs,
            declarations=prepared.declarations,
            dynamics=prepared.dynamics,
            snapshot=snapshot,
            structure=structure,
            page_url=_read_url(page),  # the guarded read — an empty string renders no PAGE URL line
            screenshot=screenshot,
            skill=load_skill("playwright"),
            attempt_history=[record.render() for record in history],
            recommendation=recommendation,
            guidance=None,  # steering-only input — the engine never carries guidance
        )
        self._reporter.log_event(
            "generation_request",
            {"step_text": prepared.addressing_text, "request_ms": round((time.monotonic() - started) * 1000)},
        )

        return _RequestOutcome(code, structure)

    def _runner(self, prepared: PreparedStep, memory: StepMemory) -> Callable[[str, PageFacade], dict[str, str] | None]:
        """Build the per-candidate run closure of ``run_step_code`` carrying the dynamic channel.

        Args:
            prepared: the render product of the candidate — its dynamics and
                inputs ride every execution of the closure, so a callable
                input fires anew and a memory binding reads the latest
                published capture at each settle re-execution.
            memory: the test memory — the source the memory bindings resolve
                through, read as of each execution.

        Returns:
            The execution closure of the settle window — ``run_step_code``
            with the dynamic inputs and, when configured, the probe bounds;
            every probe restores the page default to the configured browser
            timeout baseline. Rebuilt per candidate; replayed cached code
            never runs through it, the executor's plain run primitive stays.
        """
        keywords: dict[str, object] = {
            "dynamics": prepared.dynamics or None,
            "vars": prepared.inputs or None,
            "memory": memory,
        }

        if self._config.probe_timeout != 0:
            keywords["action_timeout_ms"] = self._config.probe_timeout * 1000
            keywords["baseline_timeout_ms"] = self._config.browser.timeout * 1000

        return partial(run_step_code, **keywords)

    def _timed_settle(  # noqa: PLR0913, PLR0917 — the fixed observability inputs of every candidate execution
        self,
        code: str,
        page: PageFacade,
        window: SettleWindow,
        prepared: PreparedStep,
        attempt: int,
        memory: StepMemory,
    ) -> dict[str, str] | None:
        """Run the settle window under execution timing — the record brackets the whole window.

        Args:
            code: the candidate code to execute.
            page: the live page facade the candidate runs against.
            window: the settle window of the current step execution.
            prepared: the render product — instruction, declarations, inputs;
                the inputs observability renders a dynamic name as
                ``name = <dynamic>``, never its resolved value.
            attempt: the 1-based ordinal of the LLM request whose candidate executes.
            memory: the test memory — the run closure resolves the memory
                bindings through it at every execution.

        Returns:
            The step function's result, as the settle window returns it.
        """
        if prepared.declarations:
            logger.info(
                "saves into: %s",
                ", ".join(prepared.declarations),
                extra={
                    "event": "step_results_declared",
                    "step_text": prepared.addressing_text,
                    "declarations": tuple(prepared.declarations),
                },
            )
        if prepared.inputs:
            # a memory binding shares nothing with the inputs — only a dynamic call input hides its value
            dynamic_names = {binding.name for binding in prepared.dynamics if binding.source == "vars"}

            logger.info(
                "inputs: %s",
                ", ".join(
                    f"{name} = <dynamic>" if name in dynamic_names else f"{name} = {value!r}"
                    for name, value in prepared.inputs.items()
                ),
                extra={
                    "event": "step_inputs",
                    "step_text": prepared.addressing_text,
                    "inputs": {
                        name: "<dynamic>" if name in dynamic_names else value for name, value in prepared.inputs.items()
                    },
                },
            )
        logger.info(
            "candidate code (attempt %d):\n%s",
            attempt,
            code,
            extra={
                "event": "step_candidate_code",
                "step_text": prepared.addressing_text,
                "attempt": attempt,
                "code": code,
            },
        )

        started = time.monotonic()

        try:
            return settle(self._runner(prepared, memory), code, page, window)
        finally:
            self._reporter.log_event(
                "step_execution",
                {
                    "step_text": prepared.addressing_text,
                    "attempt": attempt,
                    "execution_ms": round((time.monotonic() - started) * 1000),
                },
            )

    def _emit_generation_started(self, step_text: str, attempt: int) -> None:
        """Report the start of one LLM attempt — once per provider request, never per settle re-execution.

        Args:
            step_text: the ready layer of the step — the addressing text, values
                embedded and capture tags kept.
            attempt: the 1-based ordinal of the LLM request in the pool run.
        """
        self._reporter.emit("on_generation_started", {"step_text": step_text, "attempt": attempt})

    def _store(self, identity: StepIdentity, addressing_text: str, code: str) -> CachedStep:
        """Save the proven candidate as the cached step of the identity.

        Args:
            identity: the address of the step — its ``normalized_text`` is the
                NFC+trim normalization of ``addressing_text``.
            addressing_text: the verbatim rendered sentence of the prepared
                product — carried unchanged, never normalized at storage.
            code: the proven step code.

        Returns:
            The stored cached step.
        """
        step = CachedStep(
            identity=identity,
            addressing_text=addressing_text,
            code=code,
            created_at=date.today().isoformat(),  # noqa: DTZ011 — calendar date of step creation
        )
        self._cache.save(step)

        return step

    def _classify(self, step_text: str, code: str, error: str, page: PageFacade) -> FailureVerdict | None:
        """Classify a failure through the shared routine with the quiet skip.

        Args:
            step_text: the sentence of the failed step.
            code: the code of the last candidate.
            error: the failure description of the candidate.
            page: the live page facade of the test.

        Returns:
            The verdict of the classification, or ``None`` when the LLM was
            unavailable — the quiet skip logs a WARNING; an already-decided
            failure never waits for the LLM.
        """
        try:
            classification = classify_step_failure(self._config, self._provider, step_text, code, error, page)
        except LLMUnavailableError:
            logger.warning(
                "verdict skipped: llm unavailable",
                extra={
                    "event": "verdict_skipped",
                    "instruction": step_text,
                    "reason": "llm_unavailable",
                },
            )
            return None

        return _verdict(classification)


def _first_line(text: str) -> str:
    """Return the first line of a failure text — the authored-reason tail.

    Args:
        text: the full failure text.

    Returns:
        The text up to the first newline; the whole text when single-line.
    """
    return text.partition("\n")[0]


def _reason_safe(instruction: str) -> str:
    """Make an instruction quote safe for an authored reason — the first-line contract.

    Args:
        instruction: the violated instruction text, quoted from the project's
            user configuration; may contain colons and newlines.

    Returns:
        The first line of the instruction with every colon replaced by a
        space — the reason line stays colon-free.
    """
    return _first_line(instruction).replace(":", " ")


def _high_finding(findings: list[ComplianceFinding]) -> ComplianceFinding | None:
    """Return the first high finding of a compliance verdict — either dimension blocks.

    Args:
        findings: the findings of the verdict, in the verdict's own ordering.

    Returns:
        The first finding of priority high, or ``None`` when the verdict
        holds none — the gate re-runs on the next candidate and catches any
        remaining violation.
    """
    return next((finding for finding in findings if finding.priority == "high"), None)


def _violation_text(finding: ComplianceFinding) -> str:
    """Render the violation text of a high finding — the record's error field.

    Args:
        finding: the high finding of either dimension that blocked the candidate.

    Returns:
        The dimension, the named instruction or step fragment, and its
        explanation in the fixed violation wording.
    """
    return f"{finding.dimension} violation: {finding.instruction} — {finding.explanation}"


def _standing_prohibition(finding: ComplianceFinding | None) -> str | None:
    """Render the standing gate violation as the imperative guidance of the next request.

    Args:
        finding: the high finding that blocked the previous attempt; ``None`` —
            the first attempt or a superseded finding.

    Returns:
        The prohibition text; ``None`` — nothing stands, no RECOMMENDATION
        block renders, the first attempt stays byte-identical.
    """
    if finding is None:
        return None

    return f"Do not repeat the violation that blocked the previous attempt — {_violation_text(finding)}"


def _composed_recommendation(recommendation: str, standing: ComplianceFinding | None) -> str:
    """Compose the entry diagnosis with the standing prohibition — never replace the diagnosis.

    Args:
        recommendation: the diagnosis of the classification that launched the healing.
        standing: the high finding that blocked the previous attempt; ``None`` —
            the diagnosis alone renders.

    Returns:
        The composed recommendation text.
    """
    prohibition = _standing_prohibition(standing)
    return recommendation if prohibition is None else f"{recommendation}\n{prohibition}"


def _medium_warning(step_text: str, findings: list[ComplianceFinding]) -> None:
    """Log the medium and low findings a green candidate passed with.

    Args:
        step_text: the sentence of the gated step.
        findings: the non-blocking findings of both dimensions of the verdict.
    """
    logger.warning(
        "compliance findings passed",
        extra={
            "step_text": step_text,
            "findings": [
                f"{finding.priority} {finding.dimension}: {finding.instruction} — {finding.explanation}"
                for finding in findings
            ],
        },
    )


def _validated_captures(prepared: PreparedStep, result: object) -> tuple[dict[str, str], str | None]:
    """Validate the settled result of a green candidate against the render product.

    Args:
        prepared: the render product of the step — the declaration set the
            returned result must satisfy.
        result: the step function's return, passed through by the run
            primitive and the settle window.

    Returns:
        The validated captures with no violation; an empty captures with the
        formatted deterministic violation text when the result contract
        failed — the violation joins the failed-check channel of the loops.
    """
    try:
        return validate_step_result(prepared, result), None
    except AssertionError as violation:
        return {}, format_step_error(violation)


def _record(code: str, error: str, outcome: str, url_before: str, url_after: str) -> StepAttempt:
    """Compose one verbatim attempt record — the shape every append site of the loops shares.

    Args:
        code: the complete candidate code of the attempt.
        error: the complete failure text of the attempt; empty on no error.
        outcome: the outcome label constant of the attempt.
        url_before: the page URL read immediately before the attempt's execution.
        url_after: the page URL read immediately after the attempt's execution.

    Returns:
        The immutable record appended to the per-step attempt history.
    """
    return StepAttempt(code=code, error=error, outcome=outcome, url_before=url_before, url_after=url_after)


def _last_facts(history: list[StepAttempt]) -> tuple[str, str]:
    """Derive the terminal-failure facts from the last record of the history.

    Args:
        history: the per-step attempt history of the exhausted pool run.

    Returns:
        The code and the error of the last record; the empty pair when the
        history holds no record — no candidate ever existed.
    """
    if not history:
        return "", ""
    return history[-1].code, history[-1].error


def _verdict(classification: FailureClassification) -> FailureVerdict:
    """Build the verdict value object carried by the terminal errors.

    Args:
        classification: the classification verdict of the provider.

    Returns:
        The frozen verdict of the terminal failure.
    """
    return FailureVerdict(
        category=classification.category,
        explanation=classification.explanation,
        recommendation=classification.recommendation,
    )
