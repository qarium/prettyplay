"""Tests for the StepExecutor of the prettyplay root cell."""

import inspect
import logging
import time
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest
from playwright.sync_api import Error as PlaywrightError
from prettyplay import StepExecutor
from prettyplay.cache import CachedStep, RunBudgets, StepCache, StepIdentity, normalize_step_text
from prettyplay.config import PrettyConfig
from prettyplay.engine import StepAttempt
from prettyplay.engine.attempts import OUTCOME_ORIGINAL
from prettyplay.engine.groups import GroupStepOutcome
from prettyplay.engine.polling import SettleWindow, settle
from prettyplay.engine.renderer import PreparedStep, StepMemory, render_step
from prettyplay.failures import (
    FailureVerdict,
    IncurableStepError,
    LLMUnavailableError,
    PrettyplayError,
    ProductDefectError,
)
from prettyplay.llm import FailureClassification, LLMProvider, ScenarioStep
from prettyplay.reporting import StepHooks, StepReporter

CACHED_CODE = "def step(page) -> None:\n    page.goto('https://example.com')\n"
BROKEN_CODE = "def step(page) -> None:\n    page.get_by_role('button', name='Войти').click()\n"
CAPTURING_CODE = 'def step(page):\n    return {"name": "Dune"}\n'
BLANK_CODE = 'def step(page):\n    return {"name": ""}\n'
DYNAMICS_CODE = 'DYNAMICS = {}\n\n\ndef step(page):\n    page.goto("https://example.com/otp-" + DYNAMICS["vars.otp"])\n'
TEMPLATE_STEP = "Read {{ kind }} into {% var name %}"
READY_STEP = "Read novel into {% var name %}"  # the same sentence rendered — the value embedded, the capture tag kept


class FakePage:
    """Fake page handle in the hand-built shape: ``run``/``aria_snapshot``/``screenshot``/``url``.

    The fake doubles as the handle and the raw page it hands out — the run
    primitive executes the action against the fake itself, so the step code
    drives the ``goto``/``get_by_role`` surface directly. Records calls; every
    lookup fails with the scripted error. The ``url`` property serves the
    bracket reads: the next value of the scripted sequence (the last one
    repeats), or the scripted raise, or the empty string with no script.
    """

    def __init__(
        self,
        lookup_error: Exception | None = None,
        urls: list[str] | None = None,
        url_error: Exception | None = None,
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._lookup_error = lookup_error if lookup_error is not None else AssertionError("element not found")
        self._urls = list(urls) if urls else []
        self._url_error = url_error

    @property
    def url(self) -> str:
        """The page URL as the bracket reads see it: scripted value, scripted raise, or empty."""
        if self._url_error is not None:
            raise self._url_error
        if len(self._urls) > 1:
            return self._urls.pop(0)
        return self._urls[0] if self._urls else ""

    def goto(self, url: str) -> None:
        self.calls.append(("goto", url))

    def get_by_role(self, role: str, name: str) -> object:
        self.calls.append(("get_by_role", role, name))
        raise self._lookup_error

    def run(self, action: Callable[[object], object]) -> object:
        """The run primitive: executes the action against the fake itself, as a hand-built handle does."""
        return action(self)

    def aria_snapshot(self) -> str:
        return "- button 'Войти'"

    def screenshot(self) -> bytes:
        return b"png"


class RecordingGenerator:
    """Stub generation engine: records generate requests, returns a canned step."""

    def __init__(self, step: CachedStep | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.step = step

    def generate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: FakePage,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: object = None,
    ) -> CachedStep | None:
        self.calls.append(
            {
                "identity": identity,
                "prepared": prepared,
                "step_type": step_type,
                "previous_steps": list(previous_steps),  # snapshot: the live list grows after the call
                "group_prompt": group_prompt,
                "page": page,
                "attempt_history": attempt_history,  # live reference: the per-step identity check needs it
                "window": window,
                "memory": memory,
            }
        )
        return self.step


class RaisingGenerator:
    """Stub generation engine whose generate raises the scripted failure."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def generate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[str],
        group_prompt: str | None,
        page: FakePage,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: object = None,
    ) -> CachedStep:
        self.calls += 1
        raise self.error


class FlakyGenerator:
    """Stub generation engine: a canned step for the first call, the scripted failure after."""

    def __init__(self, step: CachedStep | None, error: Exception) -> None:
        self.step = step
        self.error = error
        self.calls = 0

    def generate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[str],
        group_prompt: str | None,
        page: FakePage,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: object = None,
    ) -> CachedStep | None:
        self.calls += 1
        if self.calls == 1:
            return self.step
        raise self.error


class RecordingHealer:
    """Stub healing engine: records heal requests, returns a canned healed step."""

    def __init__(self, step: CachedStep | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.step = step

    def heal(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        step: CachedStep,
        error: str,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        page: FakePage,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep | None:
        self.calls.append(
            {
                "step": step,
                "error": error,
                "prepared": prepared,
                "step_type": step_type,
                "previous_steps": list(previous_steps),  # snapshot: the live list grows after the call
                "page": page,
                "attempt_history": attempt_history,  # live reference: record 0 is asserted through it
                "window": window,
                "memory": memory,
            }
        )
        return self.step


class RaisingHealer:
    """Stub healing engine whose heal raises the scripted failure."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def heal(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        step: CachedStep,
        error: str,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[str],
        page: FakePage,
        attempt_history: list[StepAttempt],
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep:
        self.calls += 1
        raise self.error


class RecordingSteering:
    """Stub steering dialog: records steer requests, returns the scripted outcome."""

    def __init__(self, healed: CachedStep | None = None, error: BaseException | None = None) -> None:
        self.healed = healed
        self.error = error
        self.calls: list[dict[str, object]] = []

    def steer(  # noqa: PLR0913, PLR0917 — the signature is fixed by the steering contract
        self,
        failure: IncurableStepError,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        page: FakePage,
        attempt_history: list[StepAttempt],
        memory: StepMemory,
    ) -> CachedStep | None:
        self.calls.append(
            {
                "failure": failure,
                "identity": identity,
                "prepared": prepared,
                "step_type": step_type,
                "previous_steps": list(previous_steps),  # snapshot: the live list grows after the call
                "group_prompt": group_prompt,
                "page": page,
                "attempt_history": list(attempt_history),  # snapshot: the dialog joins the grown history
                "memory": memory,
            }
        )
        if self.error is not None:
            raise self.error
        return self.healed


class RecordingRecovery:
    """Stub group recovery engine: records recover requests, returns the scripted outcome."""

    def __init__(self, healed: CachedStep | None = None, error: BaseException | None = None) -> None:
        self.healed = healed
        self.error = error
        self.calls: list[dict[str, object]] = []

    def recover(  # noqa: PLR0913, PLR0917 — the signature is fixed by the groups cell contract
        self,
        group_prompt: str,
        traces: list[GroupStepOutcome],
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[ScenarioStep],
        identity: StepIdentity,
        attempt_history: list[StepAttempt],
        page: FakePage,
        window: SettleWindow,
        memory: StepMemory,
    ) -> CachedStep | None:
        self.calls.append(
            {
                "group_prompt": group_prompt,
                "traces": list(traces),  # snapshot: the failed record rides the list at the call
                "prepared": prepared,
                "step_type": step_type,
                "previous_steps": list(previous_steps),  # snapshot: the live list grows after the call
                "identity": identity,
                "attempt_history": attempt_history,  # live reference: record 0 is asserted through it
                "page": page,
                "window": window,
                "memory": memory,
            }
        )
        if self.error is not None:
            raise self.error
        return self.healed


class FakeGroup:
    """Duck-typed authoring group: the prompt and the traces list the executor brackets and appends."""

    def __init__(self, prompt: str = "the flow") -> None:
        self.prompt = prompt
        self.traces: list[GroupStepOutcome] = []


class ScriptedProvider(LLMProvider):
    """Stub LLM boundary: a scripted classification verdict, recorded requests, no generation."""

    def __init__(self, verdict: FailureClassification | None = None) -> None:
        self.verdict = verdict
        self.generation_calls = 0
        self.classification_calls = 0
        self.classification_requests: list[dict[str, object]] = []

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        step_type: str = "",
        previous_steps: list[str] | None = None,
        group_prompt: str | None = None,
        snapshot: str = "",
        structure: str = "",
        page_url: str | None = None,
        screenshot: bytes | None = None,
        skill: str = "",
        attempt_history: list[str] | None = None,
        recommendation: str | None = None,
        guidance: str | None = None,
    ) -> str:
        self.generation_calls += 1
        raise AssertionError("provider must not generate: strict mode replays cached code only")

    def classify_step_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        code: str = "",
        error: str = "",
        snapshot: str = "",
        screenshot: bytes | None = None,
    ) -> FailureClassification:
        self.classification_calls += 1
        self.classification_requests.append(
            {"step_text": step_text, "code": code, "error": error, "snapshot": snapshot, "screenshot": screenshot}
        )
        return self.verdict


class UnavailableProvider(LLMProvider):
    """Stub LLM boundary failing every classification as an infrastructure outage."""

    def __init__(self) -> None:
        self.generation_calls = 0

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        step_type: str = "",
        previous_steps: list[str] | None = None,
        group_prompt: str | None = None,
        snapshot: str = "",
        structure: str = "",
        page_url: str | None = None,
        screenshot: bytes | None = None,
        skill: str = "",
        attempt_history: list[str] | None = None,
        recommendation: str | None = None,
        guidance: str | None = None,
    ) -> str:
        self.generation_calls += 1
        raise AssertionError("provider must not generate: strict mode replays cached code only")

    def classify_step_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        code: str = "",
        error: str = "",
        snapshot: str = "",
        screenshot: bytes | None = None,
    ) -> FailureClassification:
        raise LLMUnavailableError("llm unavailable: openai request failed")


class CrashingProvider(LLMProvider):
    """Stub LLM boundary whose classification fails with a non-infrastructure error."""

    def __init__(self) -> None:
        self.generation_calls = 0
        self.classification_calls = 0

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        step_type: str = "",
        previous_steps: list[str] | None = None,
        group_prompt: str | None = None,
        snapshot: str = "",
        structure: str = "",
        page_url: str | None = None,
        screenshot: bytes | None = None,
        skill: str = "",
        attempt_history: list[str] | None = None,
        recommendation: str | None = None,
        guidance: str | None = None,
    ) -> str:
        self.generation_calls += 1
        raise AssertionError("provider must not generate: strict mode replays cached code only")

    def classify_step_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str = "",
        user_instructions: str = "",
        step_text: str = "",
        code: str = "",
        error: str = "",
        snapshot: str = "",
        screenshot: bytes | None = None,
    ) -> FailureClassification:
        self.classification_calls += 1
        raise RuntimeError("classification crashed")


class RecorderHook(StepHooks):
    """Hook recording step cycle events into a shared ``events`` list for assertions."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, str | int]]] = []

    def on_step_started(self, step_text: str, step_type: str) -> None:
        self.events.append(("on_step_started", {"step_text": step_text, "step_type": step_type}))

    def on_step_passed(self, step_text: str, step_type: str) -> None:
        self.events.append(("on_step_passed", {"step_text": step_text, "step_type": step_type}))

    def on_step_failed(self, step_text: str, step_type: str, error: str) -> None:
        self.events.append(("on_step_failed", {"step_text": step_text, "step_type": step_type, "error": error}))

    def on_step_verdict(self, step_text: str, category: str, explanation: str, recommendation: str) -> None:
        self.events.append(
            (
                "on_step_verdict",
                {
                    "step_text": step_text,
                    "category": category,
                    "explanation": explanation,
                    "recommendation": recommendation,
                },
            )
        )

    def on_step_finished(self, step_text: str, step_type: str, outcome: str) -> None:
        self.events.append(("on_step_finished", {"step_text": step_text, "step_type": step_type, "outcome": outcome}))


class BudgetSpy:
    """Budget registry spy: wraps RunBudgets and records every pool draw."""

    def __init__(self) -> None:
        self.inner = RunBudgets(3, 2)
        self.draws: list[str] = []

    def try_generation(self, identity: object) -> bool:
        self.draws.append("generation")

        return self.inner.try_generation(identity)

    def try_healing(self, identity: object) -> bool:
        self.draws.append("healing")

        return self.inner.try_healing(identity)


class ExecutorFixture:
    """Executor assembled on a tmp cache with recording visibility, for logic tests."""

    def __init__(  # noqa: PLR0913, PLR0917 — the assembly inputs of the fixture
        self,
        tmp_path: Path,
        generator: object,
        healer: object,
        cache_key: str = "login-flow",
        config: PrettyConfig | None = None,
        provider: LLMProvider | None = None,
        steering: object | None = None,
        recovery: object | None = None,
        budgets: RunBudgets | BudgetSpy | None = None,
    ) -> None:
        self.recorder = RecorderHook()
        self.reporter = StepReporter(hooks=[self.recorder])
        self.config = config if config is not None else PrettyConfig(cache_root=str(tmp_path))
        self.cache = StepCache(self.config, None, self.reporter)
        self.budgets = budgets if budgets is not None else RunBudgets(3, 2)
        self.generator = generator
        self.healer = healer
        self.steering = steering if steering is not None else RecordingSteering()
        self.recovery = recovery if recovery is not None else RecordingRecovery()
        self.provider = provider if provider is not None else ScriptedProvider()
        self.executor = StepExecutor(
            cache_key,
            self.cache,
            generator,
            healer,
            self.steering,
            self.recovery,
            self.budgets,
            self.reporter,
            self.config,
            self.provider,
        )


def events_named(recorder: RecorderHook, name: str) -> list[dict[str, str | int]]:
    """Collect the payloads of the recorded events with the given name."""
    return [payload for event, payload in recorder.events if event == name]


def seed_cached_step(
    fixture: ExecutorFixture,
    step_text: str,
    code: str = BROKEN_CODE,
    step_type: str = "action",
    vars: dict[str, str] | None = None,
) -> None:
    """Save a cached step under the fixture cache key, so a run takes the cache-hit path.

    The seed addresses the step the way the executor does — by the rendered
    addressing text of the sentence against the executor's current memory and
    the given call-local vars.
    """
    prepared = render_step(step_text, step_type, fixture.executor._memory, vars)
    identity = StepIdentity(
        cache_key="login-flow",
        step_type=step_type,
        normalized_text=normalize_step_text(prepared.addressing_text),
    )
    fixture.cache.save(
        CachedStep(identity=identity, addressing_text=identity.normalized_text, code=code, created_at="2026-09-08")
    )


def strict_fixture(
    tmp_path: Path,
    generator: object,
    healer: object,
    provider: LLMProvider,
    recovery: object | None = None,
) -> ExecutorFixture:
    """Assemble an executor in strict replay-only mode over the given LLM boundary."""
    return ExecutorFixture(
        tmp_path,
        generator,
        healer,
        config=PrettyConfig(cache_root=str(tmp_path), strict=True),
        provider=provider,
        recovery=recovery,
    )


class TestStepExecutorContract:
    """Contract tests: facade import, constructor and method signatures."""

    def test_step_executor_is_importable_from_facade(self) -> None:
        assert isinstance(StepExecutor, type)

    def test_constructor_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(StepExecutor.__init__).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == [
            "cache_key",
            "cache",
            "generator",
            "healer",
            "steering",
            "recovery",
            "budgets",
            "reporter",
            "config",
            "provider",
        ]

    def test_execute_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(StepExecutor.execute).parameters.values())[1:]
        defaults = {parameter.name: parameter.default for parameter in parameters}

        assert [parameter.name for parameter in parameters] == [
            "step_text",
            "step_type",
            "page",
            "group",
            "tries",
            "delay",
            "vars",
            "scope",
        ]
        assert defaults["group"] is None  # the ordinary step — every path byte-identical to today
        assert defaults["tries"] is None  # the time-bounded settle mode of the polling settings
        assert defaults["delay"] is None  # no quiet start pause
        assert defaults["vars"] is None  # no call-local inputs rendered into the step
        assert defaults["scope"] is None  # unscoped — None and the empty string address alike
        vars_parameter = parameters[6]
        assert vars_parameter.annotation == "dict[str, object] | None"  # vars — values of any type

    def test_execute_accepts_scope_the_cache_double_records_the_scoped_identity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """execute accepts the scope keyword; the cache load records the scoped identity."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        load = mock.Mock(side_effect=fixture.cache.load)
        monkeypatch.setattr(fixture.cache, "load", load)

        fixture.executor.execute("open the dashboard", "action", FakePage(), scope="pages/dashboard")

        recorded_identity = load.call_args.args[0]
        assert isinstance(recorded_identity, StepIdentity)
        assert recorded_identity.scope == "pages/dashboard"
        assert recorded_identity.address_key == "pages/dashboard"  # for a scoped step the scope is the address key

    def test_constructor_builds_one_memory_per_executor(self, tmp_path: Path) -> None:
        """One StepMemory per test execution — constructed in __init__, owned for the test's life."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        other = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())

        assert isinstance(fixture.executor._memory, StepMemory)
        assert isinstance(other.executor._memory, StepMemory)
        assert fixture.executor._memory is not other.executor._memory  # tests never share memory

    def test_execute_renders_the_step_before_addressing_from_the_render_product(self, tmp_path: Path) -> None:
        """The render product rides every engine call; the identity addresses the rendered sentence."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        fixture.executor._memory.publish({"kind": "novel"})

        fixture.executor.execute("Read {{ kind }} into {% var name %}", "action", FakePage())

        call = generator.calls[0]
        assert call["prepared"].instruction == "Read novel into "  # rendered — never raw Jinja
        assert call["prepared"].declarations == ["name"]
        assert call["prepared"].inputs == {}
        assert call["memory"] is fixture.executor._memory  # the per-test memory threads by identity
        assert call["identity"] == StepIdentity(
            cache_key="login-flow",
            step_type="action",
            normalized_text=normalize_step_text("Read novel into {% var name %}"),
        )  # addressing rides the render product's addressing text — the reached tag kept verbatim

    def test_execute_grows_the_typed_scenario_context(self, tmp_path: Path) -> None:
        """The scenario context holds typed records — the sentence plus the permanent group membership."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())

        fixture.executor.execute("шаг один", "action", FakePage())
        fixture.executor.execute("шаг два", "action", FakePage())

        assert fixture.executor._scenario == [
            ScenarioStep(sentence="шаг один", instruction="шаг один", group_prompt=""),
            ScenarioStep(sentence="шаг два", instruction="шаг два", group_prompt=""),
        ]

    @pytest.mark.parametrize(
        "failure",
        [
            ProductDefectError(
                "open the dashboard",
                "expected the total 100, observed 90",
                "",
                FailureVerdict("product_defect", "the banner is gone", "file a bug"),
            ),
            IncurableStepError(
                "open the dashboard",
                "the step text no longer matches reality",
                "",
                verdict=FailureVerdict("incurable", "the step is ambiguous", "reword the step"),
            ),
            IncurableStepError(
                "open the dashboard",
                "the step text no longer matches reality",
                "",
                verdict=FailureVerdict("fixable", "the locator is ambiguous", "regenerate with a precise locator"),
            ),
        ],
        ids=["product-defect", "incurable", "fixable"],
    )
    def test_execute_emits_verdict_event_for_verdict_carrying_errors(self, tmp_path: Path, failure: Exception) -> None:
        healer = RaisingHealer(failure)
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="open the dashboard")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-08"
            )
        )

        with pytest.raises(type(failure)):
            fixture.executor.execute("open the dashboard", "action", FakePage())

        verdict_events = events_named(fixture.recorder, "on_step_verdict")
        assert len(verdict_events) == 1
        assert verdict_events[0] == {
            "step_text": "open the dashboard",
            "category": failure.verdict.category,
            "explanation": failure.verdict.explanation,
            "recommendation": failure.verdict.recommendation,
        }

    def test_execute_emits_no_verdict_event_for_llm_unavailable(self, tmp_path: Path) -> None:
        healer = RaisingHealer(LLMUnavailableError("llm unavailable: openai request failed"))
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="open the dashboard")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-08"
            )
        )

        with pytest.raises(LLMUnavailableError):
            fixture.executor.execute("open the dashboard", "action", FakePage())

        assert not events_named(fixture.recorder, "on_step_verdict")

    def test_executor_delegates_with_the_contract_call_shapes(self, tmp_path: Path) -> None:
        """generate, heal and steer receive exactly the contract inputs — the raw sentence, the type, the history."""
        generator = RecordingGenerator()
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, generator, healer)

        # cache miss — generate(identity, prepared, step_type, scenario, group_prompt, page, history, window, memory)
        fixture.executor.execute("open the page", "action", FakePage())
        assert set(generator.calls[0]) == {
            "identity",
            "prepared",
            "step_type",
            "previous_steps",
            "group_prompt",
            "page",
            "attempt_history",
            "window",
            "memory",
        }
        assert generator.calls[0]["group_prompt"] is None  # the ordinary step — no framing

        # failed cached hit — heal(cached, error_text, prepared, step_type, scenario, page, history, window, memory)
        seed_cached_step(fixture, "нажать Войти")
        fixture.executor.execute("нажать Войти", "action", FakePage())
        assert set(healer.calls[0]) == {
            "step",
            "error",
            "prepared",
            "step_type",
            "previous_steps",
            "page",
            "attempt_history",
            "window",
            "memory",
        }

        # terminal failure, interactive — steer(…, scenario, group_prompt, page, history)
        failure = IncurableStepError("нажать войти", "budget exhausted", "Timeout …", verdict=None)
        steering = RecordingSteering(healed=None)  # declined — the shape is recorded before the decline
        interactive = interactive_fixture(
            tmp_path, RaisingGenerator(failure), RaisingHealer(failure), steering=steering
        )
        seed_cached_step(interactive, "нажать Войти")

        with pytest.raises(IncurableStepError):
            interactive.executor.execute("нажать Войти", "action", FakePage())

        assert set(steering.calls[0]) == {
            "failure",
            "identity",
            "prepared",
            "step_type",
            "previous_steps",
            "group_prompt",
            "page",
            "attempt_history",
            "memory",
        }
        assert steering.calls[0]["prepared"].instruction == "нажать Войти"  # the render product — verbatim sentence
        assert steering.calls[0]["group_prompt"] is None  # the ordinary cycle carries no group context


class TestStepExecutorLogic:
    """Logic tests: hit and miss paths, scenario context, failures, healing delegation."""

    def test_execute_builds_identity_from_addressing_text(self, tmp_path: Path) -> None:
        """The identity derives from the render product's addressing text — the rendered value, not the raw sentence."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        fixture.executor._memory.publish({"name": "Book"})

        fixture.executor.execute("Open the item named {{ name }}", "action", FakePage())

        recorded = generator.calls[0]["identity"]  # the address the cache miss stored under
        assert isinstance(recorded, StepIdentity)
        assert recorded.normalized_text == "Open the item named Book"
        assert (
            recorded.filename
            == StepIdentity(
                cache_key="login-flow", step_type="action", normalized_text="Open the item named Book"
            ).filename
        )

    def test_executor_none_scope_becomes_empty_scope(self, tmp_path: Path) -> None:
        """scope=None addresses unscoped — the record's empty scope, the cache key the address key."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        fixture.executor.execute("plain sentence", "action", page, scope=None)

        recorded_identity = generator.calls[0]["identity"]
        assert recorded_identity.scope == ""
        assert recorded_identity.address_key == fixture.executor.cache_key

    def test_hit_path_runs_cached_code_without_engines(self, tmp_path: Path) -> None:
        generator = RecordingGenerator()
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, generator, healer)
        identity = StepIdentity(
            cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("  Открыть   страницу ")
        )
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=CACHED_CODE, created_at="2026-09-07"
            )
        )
        page = FakePage()

        # the saved identity matches the executed sentence's NFC+trim normalization
        fixture.executor.execute("  Открыть   страницу ", "action", page)

        assert page.calls == [("goto", "https://example.com")]
        assert generator.calls == []
        assert healer.calls == []
        assert events_named(fixture.recorder, "on_step_started") == [
            {"step_text": "  Открыть   страницу ", "step_type": "action"}
        ]
        assert events_named(fixture.recorder, "on_step_passed") == [
            {"step_text": "  Открыть   страницу ", "step_type": "action"}
        ]
        assert not events_named(fixture.recorder, "on_step_failed")

    def test_miss_path_generates_with_growing_scenario_context(self, tmp_path: Path) -> None:
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        fixture.executor.execute("шаг один", "action", page)
        fixture.executor.execute("шаг два", "action", page)

        assert len(generator.calls) == 2
        assert generator.calls[0]["previous_steps"] == []
        assert generator.calls[0]["prepared"].instruction == "шаг один"
        assert generator.calls[0]["identity"] == StepIdentity(
            cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("шаг один")
        )
        assert generator.calls[1]["previous_steps"] == [ScenarioStep(sentence="шаг один", instruction="шаг один")]
        passed = events_named(fixture.recorder, "on_step_passed")
        assert len(passed) == 2
        assert not events_named(fixture.recorder, "on_step_failed")

    def test_execute_seeds_record_zero_on_failed_cached_hit(self, tmp_path: Path) -> None:
        """Record 0 — the original cached code, the replay error, the replay URL pair — precedes the heal."""
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        seed_cached_step(fixture, "Click the «Sign in» button")
        page = FakePage(urls=["https://a.example", "https://b.example"])

        fixture.executor.execute("Click the «Sign in» button", "action", page)

        call = healer.calls[0]
        history = call["attempt_history"]
        assert isinstance(history, list)
        assert len(history) == 1  # exactly one record before the heal runs
        record = history[0]
        assert isinstance(record, StepAttempt)
        assert record.outcome == OUTCOME_ORIGINAL
        assert record.code.rstrip("\n") == BROKEN_CODE.rstrip("\n")  # the cached code, exactly as stored
        assert record.error == "element not found"  # the formatted replay error
        assert record.url_before == "https://a.example"
        assert record.url_after == "https://b.example"
        assert (
            call["prepared"].instruction == "Click the «Sign in» button"
        )  # the render product — a non-template sentence renders verbatim, casing untouched
        assert call["step_type"] == "action"

    def test_execute_degrades_a_dead_replay_url_read_to_the_empty_pair(self, tmp_path: Path) -> None:
        """A dead page URL read brackets record 0 with the truthfully empty pair — the replay still heals."""
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        seed_cached_step(fixture, "Click the «Sign in» button")
        page = FakePage(url_error=PlaywrightError("page crashed"))

        fixture.executor.execute("Click the «Sign in» button", "action", page)

        record = healer.calls[0]["attempt_history"][0]
        assert record.outcome == OUTCOME_ORIGINAL
        assert record.url_before == ""  # both sides degrade honestly — the pair stays visible, truthfully empty
        assert record.url_after == ""
        assert record.error == "element not found"  # the replay error itself is untouched by the dead read

    def test_execute_passes_empty_history_and_raw_sentence_to_generate(self, tmp_path: Path) -> None:
        """A cache miss hands the generator an empty history and the raw sentence — normalization stays addressing."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        fixture.executor.execute("Open the LOGIN page", "action", page)

        call = generator.calls[0]
        assert call["prepared"].instruction == "Open the LOGIN page"  # raw, not casefolded
        assert call["step_type"] == "action"
        assert call["attempt_history"] == []
        assert call["identity"].normalized_text == "Open the LOGIN page"  # addressing is NFC+trim only — case kept

    def test_execute_creates_history_per_step_and_never_carries_it_across_steps(self, tmp_path: Path) -> None:
        """Every execution owns a fresh history — one step's records never leak into the next step's requests."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        fixture.executor.execute("open the page", "action", page)
        fixture.executor.execute("click the button", "action", page)

        first, second = generator.calls[0]["attempt_history"], generator.calls[1]["attempt_history"]
        assert first == []  # a fresh list, not one grown by the first step
        assert second == []
        assert first is not second  # distinct objects — the histories never share identity

    def test_executor_reports_verdict_after_failed(self, tmp_path: Path) -> None:
        failure = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))
        healer = RaisingHealer(failure)
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="s")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-08"
            )
        )

        with pytest.raises(IncurableStepError):
            fixture.executor.execute("s", "action", FakePage())

        names = [event for event, _payload in fixture.recorder.events]
        assert names.index("on_step_failed") < names.index("on_step_verdict")
        assert events_named(fixture.recorder, "on_step_verdict") == [
            {"step_text": "s", "category": "incurable", "explanation": "e", "recommendation": "rec"}
        ]

    def test_verdict_event_absent_without_verdict(self, tmp_path: Path) -> None:
        healer = RaisingHealer(LLMUnavailableError("down"))
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="s")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-08"
            )
        )

        with pytest.raises(LLMUnavailableError):
            fixture.executor.execute("s", "action", FakePage())

        assert "on_step_verdict" not in [event for event, _ in fixture.recorder.events]
        assert "on_step_failed" in [event for event, _ in fixture.recorder.events]

    def test_verdict_event_logged_at_info(self, tmp_path: Path, caplog) -> None:
        failure = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))
        healer = RaisingHealer(failure)
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="s")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-08"
            )
        )
        page = FakePage()

        with caplog.at_level(logging.INFO, logger="prettyplay"), pytest.raises(IncurableStepError):
            fixture.executor.execute("s", "action", page)

        verdict_records = [record for record in caplog.records if record.msg == "on_step_verdict"]
        assert len(verdict_records) == 1
        assert verdict_records[0].levelno == logging.INFO

    def test_generator_failure_reports_and_propagates_by_kind(self, tmp_path: Path) -> None:
        failure = IncurableStepError("шаг", "generation attempt budget exhausted")
        generator = RaisingGenerator(failure)
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("шаг", "action", page)

        assert excinfo.value.reason == "generation attempt budget exhausted"
        assert events_named(fixture.recorder, "on_step_failed") == [
            {
                "step_text": "шаг",
                "step_type": "action",
                "error": str(failure),  # the render, verbatim — never re-composed
            }
        ]
        assert not events_named(fixture.recorder, "on_step_passed")
        assert fixture.executor._scenario == []  # failure does not grow the scenario context

    def test_failed_step_error_is_the_full_render_uncut(self, tmp_path: Path) -> None:
        generator = RaisingGenerator(ValueError(f"first {'x' * 300}\nsecond line"))
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        with pytest.raises(ValueError, match="first"):
            fixture.executor.execute("шаг", "action", page)

        failed = events_named(fixture.recorder, "on_step_failed")
        assert len(failed) == 1
        error = failed[0]["error"]
        assert error == f"first {'x' * 300}\nsecond line"  # str(error): the full text
        assert len(error) > 200  # no truncation at the old 200-char cut
        assert "second line" in error

    def test_messageless_cached_failure_flows_to_healing_without_crash(self, tmp_path: Path) -> None:
        generator = RecordingGenerator()
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, generator, healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="проверить")
        bare_assert_code = "def step(page) -> None:\n    assert 1 == 2\n"  # assert with no message
        fixture.cache.save(
            CachedStep(
                identity=identity,
                addressing_text=identity.normalized_text,
                code=bare_assert_code,
                created_at="2026-09-08",
            )
        )
        page = FakePage()

        fixture.executor.execute("проверить", "action", page)

        assert len(healer.calls) == 1
        assert healer.calls[0]["error"] == ""  # empty failure description, not an IndexError
        assert not events_named(fixture.recorder, "on_step_failed")  # healed — step passed

    def test_messageless_generator_failure_reports_empty_error(self, tmp_path: Path) -> None:
        generator = RaisingGenerator(AssertionError())  # bare assert: str(exc) == ''
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        page = FakePage()

        with pytest.raises(AssertionError):
            fixture.executor.execute("шаг", "action", page)

        failed = events_named(fixture.recorder, "on_step_failed")
        assert failed == [{"step_text": "шаг", "step_type": "action", "error": ""}]

    def test_cached_failure_heals_with_scenario_context(self, tmp_path: Path) -> None:
        generator = RecordingGenerator()
        healed_step = CachedStep(
            identity=StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать Войти"),
            addressing_text="нажать Войти",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        healer = RecordingHealer(healed_step)
        fixture = ExecutorFixture(tmp_path, generator, healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать Войти")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-07"
            )
        )
        page = FakePage()

        fixture.executor.execute("шаг один", "action", page)
        fixture.executor.execute("нажать Войти", "action", page)

        assert len(healer.calls) == 1
        assert healer.calls[0]["step"].code.rstrip("\n") == BROKEN_CODE.rstrip("\n")  # serializer appends \n
        assert "element not found" in healer.calls[0]["error"]
        assert healer.calls[0]["previous_steps"] == [ScenarioStep(sentence="шаг один", instruction="шаг один")]
        assert healer.calls[0]["page"] is page
        assert len(generator.calls) == 1  # generation for the first step only, healing for the second
        assert len(events_named(fixture.recorder, "on_step_passed")) == 2
        assert not events_named(fixture.recorder, "on_step_failed")
        assert fixture.executor._scenario == [
            ScenarioStep(sentence="шаг один", instruction="шаг один"),
            ScenarioStep(sentence="нажать Войти", instruction="нажать Войти"),
        ]

    @pytest.mark.parametrize(
        "failure",
        [
            ProductDefectError("нажать войти", "ожидание не оправдалось"),
            IncurableStepError("нажать войти", "текст шага не соответствует реальности"),
            LLMUnavailableError("llm unavailable: openai request failed"),
        ],
    )
    def test_healer_failure_propagates_by_kind_with_event(self, tmp_path: Path, failure: Exception) -> None:
        # no verdict — only on_step_failed; no verdict event
        healer = RaisingHealer(failure)
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать Войти")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=BROKEN_CODE, created_at="2026-09-07"
            )
        )
        page = FakePage()

        with pytest.raises(type(failure)) as excinfo:
            fixture.executor.execute("нажать Войти", "action", page)

        assert excinfo.value is failure  # re-raised as the same object, unwrapped
        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_failed",
            "on_step_finished",
        ]
        assert events_named(fixture.recorder, "on_step_finished") == [
            {"step_text": "нажать Войти", "step_type": "action", "outcome": "failed"}
        ]
        assert not events_named(fixture.recorder, "on_step_passed")
        assert fixture.executor._scenario == []  # failure does not grow the scenario context

    def test_executor_events_carry_full_render_and_verdict_fields(self, tmp_path: Path) -> None:
        verdict = FailureVerdict("product_defect", "expl", "rec")
        failure = ProductDefectError("step", "msg", "err-text", verdict)
        healer = RaisingHealer(failure)
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        seed_cached_step(fixture, "step")
        page = FakePage()

        with pytest.raises(ProductDefectError) as excinfo:
            fixture.executor.execute("step", "action", page)

        render = str(excinfo.value)
        assert "---" in render  # the full structured render
        assert "recommendation:" in render
        assert events_named(fixture.recorder, "on_step_failed") == [
            {"step_text": "step", "step_type": "action", "error": render}  # str(exc), never re-composed
        ]
        assert events_named(fixture.recorder, "on_step_verdict") == [
            {"step_text": "step", "category": "product_defect", "explanation": "expl", "recommendation": "rec"}
        ]


class TestStepExecutorStrictMode:
    """Logic tests: the strict replay-only cycle — cached code only, classification at most."""

    def test_executor_strict_cache_miss_raises_without_generation(self, tmp_path: Path) -> None:
        generator = RecordingGenerator()
        healer = RecordingHealer()
        fixture = strict_fixture(tmp_path, generator, healer, ScriptedProvider())
        page = FakePage()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("Нажать «Войти»", "action", page)

        exc = excinfo.value
        assert exc.reason == "strict mode forbids generation — the step is missing from the cache"
        assert exc.error == ""
        assert exc.verdict is None
        assert generator.calls == []  # strict never delegates to the engines
        assert healer.calls == []
        assert fixture.budgets._generation_used == {}  # generation budget never consumed
        assert "step: Нажать «Войти»" in str(exc)
        assert "recommendation:" in str(exc)  # the render-only fallback verdict
        assert events_named(fixture.recorder, "on_step_failed") == [
            {"step_text": "Нажать «Войти»", "step_type": "action", "error": str(exc)}  # one render
        ]
        names = [event for event, _payload in fixture.recorder.events]
        assert "on_generation_started" not in names
        assert "on_healing_started" not in names

    @pytest.mark.parametrize(
        ("category", "expected"),
        [
            ("product_defect", ProductDefectError),
            ("rot", IncurableStepError),
            ("incurable", IncurableStepError),
        ],
        ids=["product-defect", "rot", "incurable"],
    )
    def test_executor_strict_failed_cached_step_classifies_only(
        self, tmp_path: Path, category: str, expected: type[Exception]
    ) -> None:
        generator = RecordingGenerator()
        healer = RecordingHealer()
        provider = ScriptedProvider(
            verdict=FailureClassification(category=category, explanation="expl", recommendation="rec")
        )
        fixture = strict_fixture(tmp_path, generator, healer, provider)
        seed_cached_step(fixture, "нажать Войти", step_type="assertion")
        page = FakePage()

        with pytest.raises(expected) as excinfo:
            fixture.executor.execute("нажать Войти", "assertion", page)

        assert excinfo.value.verdict is not None
        assert excinfo.value.verdict.category == category
        assert provider.generation_calls == 0  # the classification is the only LLM call
        assert provider.classification_calls == 1
        assert generator.calls == []  # engines never invoked
        assert healer.calls == []
        assert fixture.budgets._healing_used == {}  # healing budget never consumed
        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_failed",
            "on_step_verdict",
            "on_step_finished",
        ]

    def test_executor_strict_error_field_full_text_by_exception_kind(self, tmp_path: Path) -> None:
        """The error field carries the typed prefix for action errors, none for assertion checks."""
        provider = ScriptedProvider(
            verdict=FailureClassification(category="product_defect", explanation="expl", recommendation="rec")
        )
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), provider)
        seed_cached_step(fixture, "нажать Войти", step_type="assertion")

        timing_out_page = FakePage(TimeoutError("locator.click: Timeout 30000ms exceeded"))
        with pytest.raises(ProductDefectError) as typed:
            fixture.executor.execute("нажать Войти", "assertion", timing_out_page)

        assert typed.value.error == "TimeoutError: locator.click: Timeout 30000ms exceeded"

        with pytest.raises(ProductDefectError) as bare:
            fixture.executor.execute("нажать Войти", "assertion", FakePage())

        assert bare.value.error == "element not found"  # no "AssertionError" prefix
        assert "AssertionError" not in bare.value.error

    @pytest.mark.parametrize(
        ("step_type", "expected", "reason_field"),
        [
            ("assertion", ProductDefectError, "message"),
            ("action", IncurableStepError, "reason"),
        ],
        ids=["assertion", "action"],
    )
    def test_executor_strict_llm_unavailable_skips_verdict_quietly(
        self,
        tmp_path: Path,
        step_type: str,
        expected: type[Exception],
        reason_field: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        provider = UnavailableProvider()
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), provider)
        seed_cached_step(fixture, "нажать Войти", step_type=step_type)
        page = FakePage()

        with caplog.at_level(logging.WARNING, logger="prettyplay"), pytest.raises(expected) as excinfo:
            fixture.executor.execute("нажать Войти", step_type, page)

        exc = excinfo.value
        assert exc.verdict is None  # the failure never waits for a verdict
        assert getattr(exc, reason_field) == "the step failed in strict mode without an llm verdict"
        assert exc.error == "element not found"  # the full failure text travels on
        assert not events_named(fixture.recorder, "on_step_verdict")
        skipped = [record for record in caplog.records if record.levelno == logging.WARNING]
        assert [record.message for record in skipped] == ["verdict skipped: llm unavailable"]
        assert skipped[0].event == "verdict_skipped"
        assert skipped[0].instruction == "нажать Войти"
        assert skipped[0].reason == "llm_unavailable"
        assert provider.generation_calls == 0

    def test_incurable_fallback_verdict_never_fires_the_event(self, tmp_path: Path) -> None:
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), ScriptedProvider())
        page = FakePage()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("шаг", "action", page)  # strict cache miss

        failed = events_named(fixture.recorder, "on_step_failed")
        assert "recommendation: reword the step or refresh the cache" in failed[0]["error"]
        assert not events_named(fixture.recorder, "on_step_verdict")
        assert excinfo.value.verdict is None  # render-only fallback: no verdict event for it

    def test_executor_strict_classification_crash_propagates_raw(self, tmp_path: Path) -> None:
        """A non-infrastructure classification crash escapes raw — never masked as a step verdict."""
        provider = CrashingProvider()
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), provider)
        seed_cached_step(fixture, "нажать Войти", step_type="action")
        page = FakePage()

        with pytest.raises(RuntimeError, match="classification crashed"):
            fixture.executor.execute("нажать Войти", "action", page)

        assert provider.classification_calls == 1
        assert provider.generation_calls == 0
        assert events_named(fixture.recorder, "on_step_failed") == [
            {"step_text": "нажать Войти", "step_type": "action", "error": "classification crashed"}
        ]
        assert not events_named(fixture.recorder, "on_step_verdict")  # no verdict for a crashed classification

    def test_strict_mode_availability_precedes_the_strict_miss(self, tmp_path: Path) -> None:
        """An unavailable dynamic reference is the authoring error — the strict miss never fires."""
        generator = RecordingGenerator()
        fixture = strict_fixture(tmp_path, generator, RecordingHealer(), ScriptedProvider())

        with pytest.raises(PrettyplayError) as excinfo:
            fixture.executor.execute("enter {% dynamic vars.otp %}", "action", FakePage())

        assert "vars.otp" in str(excinfo.value)  # the loud availability error names the reference
        assert not isinstance(excinfo.value, IncurableStepError)  # not the strict-miss terminal kind
        assert "strict mode" not in str(excinfo.value)  # the strict-miss reason never fires
        assert generator.calls == []  # the render error precedes every engine path
        assert fixture.provider.generation_calls == 0
        assert fixture.provider.classification_calls == 0
        failed = events_named(fixture.recorder, "on_step_failed")
        assert failed == [
            {
                "step_text": "enter {% dynamic vars.otp %}",  # the authored template — no ready layer exists
                "step_type": "action",
                "error": str(excinfo.value),
            }
        ]


class TestStepExecutorRenderAndMemory:
    """Logic tests: the render point, replay publication and the memory ownership."""

    def test_template_cache_replays_each_rendered_value_entry(self, tmp_path: Path) -> None:
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        sentence = "Read {{ vars.item }} into {% var name %}"
        seed_cached_step(fixture, sentence, code='def step(page):\n    return {"name": "A"}\n', vars={"item": "A"})
        # a distinct value — a distinct address carrying its own self-contained code
        seed_cached_step(fixture, sentence, code='def step(page):\n    return {"name": "B"}\n', vars={"item": "B"})

        fixture.executor.execute(sentence, "action", FakePage(), vars={"item": "A"})
        assert fixture.executor._memory.snapshot() == {"name": "A"}
        fixture.executor.execute(sentence, "action", FakePage(), vars={"item": "B"})

        assert fixture.executor._memory.snapshot() == {"name": "B"}
        assert [record.instruction for record in fixture.executor._scenario] == ["Read A into ", "Read B into "]

    def test_replay_closure_carries_dynamics(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """A cached dynamic step replays per value: the closure resolves the current inputs at every execution."""
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        sentence = "open the otp page {% dynamic vars.otp %}"
        code = (
            "DYNAMICS = {}\n\ndef step(page) -> None:\n"
            '    page.goto("https://example.com/?otp=" + DYNAMICS["vars.otp"])\n'
        )
        seed_cached_step(fixture, sentence, code=code, vars={"otp": "111"})  # one entry — the tag stays verbatim

        first_page, second_page = FakePage(), FakePage()

        with caplog.at_level(logging.INFO, logger="prettyplay"):
            fixture.executor.execute(sentence, "action", first_page, vars={"otp": "111"})
            fixture.executor.execute(sentence, "action", second_page, vars={"otp": "222"})

        assert first_page.calls == [("goto", "https://example.com/?otp=111")]  # replay one — its own value
        assert second_page.calls == [("goto", "https://example.com/?otp=222")]  # replay two — the fresh value
        assert generator.calls == []  # both replays run the cached code — no provider call
        assert fixture.provider.generation_calls == 0
        assert fixture.provider.classification_calls == 0
        assert fixture.executor._memory.snapshot() == {}  # the declaration-free step publishes nothing
        for record in caplog.records:  # hygiene: the resolved value never reaches a log record
            assert "111" not in record.getMessage()
            assert "222" not in record.getMessage()
        for _event, payload in fixture.recorder.events:  # …and never an event payload
            assert "111" not in str(payload)
            assert "222" not in str(payload)

    def test_invalid_non_strict_replay_heals_before_publishing(self, tmp_path: Path) -> None:
        healer = RecordingHealer()
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), healer)
        fixture.executor._memory.publish({"kind": "novel"})
        seed_cached_step(fixture, TEMPLATE_STEP, code=BLANK_CODE)

        def heal_after_violation(*args: object) -> None:
            memory = args[-1]
            assert isinstance(memory, StepMemory)
            assert memory.snapshot() == {"kind": "novel"}
            assert args[1] == "the result value of 'name' is blank"
            memory.publish({"name": "Dune"})

        healer.heal = mock.Mock(side_effect=heal_after_violation)
        fixture.executor.execute(TEMPLATE_STEP, "action", FakePage())

        history = healer.heal.call_args.args[6]
        assert history[0].error == "the result value of 'name' is blank"
        assert fixture.executor._memory.snapshot() == {"kind": "novel", "name": "Dune"}

    def test_executor_publishes_validated_captures_on_cached_replay(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A validated cached replay publishes its captures — the prior memory values survive."""
        gate = mock.Mock(return_value=[])
        monkeypatch.setattr("prettyplay.engine.generator.check_step_compliance", gate)
        generator = RecordingGenerator()
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer())
        fixture.executor._memory.publish({"kind": "novel"})
        seed_cached_step(fixture, TEMPLATE_STEP, code=CAPTURING_CODE)
        page = FakePage()

        fixture.executor.execute(TEMPLATE_STEP, "action", page, vars=None)

        assert fixture.executor._memory.snapshot() == {"kind": "novel", "name": "Dune"}  # kind survives the publish
        assert fixture.executor._scenario == [
            ScenarioStep(sentence=TEMPLATE_STEP, instruction="Read novel into ", group_prompt="")
        ]  # the record holds both texts — the raw template and the prepared instruction
        assert generator.calls == []  # a cached replay runs no engine
        assert fixture.provider.generation_calls == 0
        assert fixture.provider.classification_calls == 0  # no LLM calls whatsoever
        assert gate.call_count == 0  # the gate never runs on replay
        assert events_named(fixture.recorder, "on_step_started") == [
            {"step_text": READY_STEP, "step_type": "action"}
        ]  # the hook surface carries the ready layer — values embedded, capture tags kept
        assert events_named(fixture.recorder, "on_step_passed") == [{"step_text": READY_STEP, "step_type": "action"}]

    def test_executor_strict_template_step_validates_and_publishes_on_replay(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Strict replay accepts and publishes valid captures without regeneration or compliance gating."""
        gate = mock.Mock(return_value=[])
        monkeypatch.setattr("prettyplay.engine.generator.check_step_compliance", gate)
        provider = ScriptedProvider()
        generator = RecordingGenerator()
        fixture = strict_fixture(tmp_path, generator, RecordingHealer(), provider)
        fixture.executor._memory.publish({"kind": "novel"})
        seed_cached_step(fixture, TEMPLATE_STEP, code=CAPTURING_CODE)

        fixture.executor.execute(TEMPLATE_STEP, "action", FakePage(), vars=None)

        assert fixture.executor._memory.snapshot() == {"kind": "novel", "name": "Dune"}  # publish + retain
        assert provider.generation_calls == 0  # the only LLM call strict mode may make is a classification
        assert provider.classification_calls == 0  # a green replay classifies nothing
        assert generator.calls == []
        assert gate.call_count == 0  # acceptance is the validated successful execution — never the gate
        assert fixture.executor._scenario[-1].instruction == "Read novel into "

    def test_executor_strict_template_result_violation_stays_unpublished(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A result-contract violation on cached strict replay is a failed check: memory untouched, no generation."""
        gate = mock.Mock(return_value=[])
        monkeypatch.setattr("prettyplay.engine.generator.check_step_compliance", gate)
        provider = ScriptedProvider(
            verdict=FailureClassification(
                category="incurable", explanation="capture is blank", recommendation="inspect the page"
            )
        )
        generator = RecordingGenerator()
        fixture = strict_fixture(tmp_path, generator, RecordingHealer(), provider)
        fixture.executor._memory.publish({"kind": "novel"})
        seed_cached_step(fixture, TEMPLATE_STEP, code=BLANK_CODE)

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute(TEMPLATE_STEP, "action", FakePage(), vars=None)

        assert "name" in str(excinfo.value)  # the deterministic violation text rides the render
        assert excinfo.value.verdict.category == "incurable"
        assert fixture.executor._memory.snapshot() == {"kind": "novel"}  # the violation publishes nothing
        assert provider.classification_calls == 1  # the classification is the only LLM call
        assert provider.classification_requests[0]["step_text"] == "Read novel into "  # prepared, never raw Jinja
        assert provider.classification_requests[0]["error"] == "the result value of 'name' is blank"  # no prefix
        assert generator.calls == []
        assert gate.call_count == 0

    def test_declared_delay_sleeps_before_the_render(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The numbered contract order: the pause passes, then the render surfaces the authoring error."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        recorded: list[tuple[str, float | str]] = []

        def recording_sleep(seconds: float) -> None:
            recorded.append(("sleep", seconds))

        def spying_render(text: str, step_type: str, memory: StepMemory, vars: dict[str, str] | None) -> PreparedStep:
            recorded.append(("render", text))

            return render_step(text, step_type, memory, vars)

        load = mock.Mock(side_effect=fixture.cache.load)
        monkeypatch.setattr(time, "sleep", recording_sleep)
        monkeypatch.setattr("prettyplay.executor.render_step", spying_render)
        monkeypatch.setattr(fixture.cache, "load", load)

        with pytest.raises(PrettyplayError, match="missing"):
            fixture.executor.execute("Open {{ missing }}", "action", FakePage(), delay=0.5)

        assert recorded == [
            ("sleep", 0.5),  # the declared pause passes first — the contract's numbered order
            ("render", "Open {{ missing }}"),  # then the render raises the authoring error
        ]
        assert load.call_count == 0  # the authoring error precedes cache access — the address is never built
        assert fixture.executor._memory.snapshot() == {}  # nothing rendered in, nothing published

    def test_authoring_error_events_carry_the_authored_template(self, tmp_path: Path) -> None:
        """A render that never succeeded has one layer only — the authored template carries the events."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())

        with pytest.raises(PrettyplayError, match="missing"):
            fixture.executor.execute("Open {{ missing }}", "action", FakePage())

        assert events_named(fixture.recorder, "on_step_started") == [
            {"step_text": "Open {{ missing }}", "step_type": "action"}
        ]
        failed = events_named(fixture.recorder, "on_step_failed")
        assert len(failed) == 1
        assert failed[0]["step_text"] == "Open {{ missing }}"
        assert events_named(fixture.recorder, "on_step_finished") == [
            {"step_text": "Open {{ missing }}", "step_type": "action", "outcome": "failed"}
        ]

    def test_executor_renders_exactly_once_per_step_execution(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One render per execution — a failed replay routed through the heal never re-renders the sentence."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        seed_cached_step(fixture, "нажать Войти")  # the broken cached code — the replay fails into the heal
        renders: list[str] = []

        def spying_render(text: str, step_type: str, memory: StepMemory, vars: dict[str, str] | None) -> PreparedStep:
            renders.append(text)

            return render_step(text, step_type, memory, vars)

        monkeypatch.setattr("prettyplay.executor.render_step", spying_render)

        fixture.executor.execute("нажать Войти", "action", FakePage())

        assert renders == ["нажать Войти"]  # the heal re-executes code; only recovery re-renders rows

    def test_group_trace_records_the_prepared_instruction_and_call_vars(self, tmp_path: Path) -> None:
        """The group trace carries both texts and the call-local vars — the row re-render inputs."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        group = FakeGroup(prompt="the flow")

        fixture.executor.execute("Check {{ vars.code }}", "action", FakePage(), group=group, vars={"code": "A1"})

        assert len(group.traces) == 1
        record = group.traces[0]
        assert record.sentence == "Check {{ vars.code }}"  # the re-render source
        assert record.instruction == "Check A1"  # the rendered unit the diagnosis quotes
        assert record.vars == {"code": "A1"}  # the recorded re-render input
        assert record.outcome == "passed"

    def test_group_trace_records_callable_vars_verbatim_through_the_replay(self, tmp_path: Path) -> None:
        """The real replay path keeps an any-typed var by identity — the callable fires once, never for the record."""
        fired: list[int] = []

        def otp() -> str:
            fired.append(1)
            return "111"

        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        seed_cached_step(fixture, "Fill {% dynamic vars.otp %}", DYNAMICS_CODE, vars={"otp": otp})
        group = FakeGroup(prompt="the flow")
        page = FakePage()

        fixture.executor.execute("Fill {% dynamic vars.otp %}", "action", page, group=group, vars={"otp": otp})

        record = group.traces[0]
        assert record.vars["otp"] is otp  # by identity — never invoked or stringified for the record
        assert fired == [1]  # fired for the one replay execution only — not for the trace write
        assert ("goto", "https://example.com/otp-111") in page.calls  # the code read the freshly resolved value
        assert record.outcome == "passed"


def interactive_fixture(  # noqa: PLR0913, PLR0917 — the assembly inputs of the fixture
    tmp_path: Path,
    generator: object,
    healer: object,
    steering: object | None = None,
    provider: LLMProvider | None = None,
    budgets: RunBudgets | BudgetSpy | None = None,
    recovery: object | None = None,
) -> ExecutorFixture:
    """Assemble a non-strict interactive executor — the steering gate is open."""
    return ExecutorFixture(
        tmp_path,
        generator,
        healer,
        config=PrettyConfig(cache_root=str(tmp_path), strict=False, interactive=True, polling_timeout=None),
        provider=provider,
        steering=steering,
        budgets=budgets,
        recovery=recovery,
    )


class TestStepExecutorSteeringAndClosingEvent:
    """Logic tests: the steering intercept, the settle wiring and the closing event."""

    def test_execute_steering_intercept_healed_continues_as_success(self, tmp_path: Path) -> None:
        failure = IncurableStepError("нажать войти", "budget exhausted", "Timeout …", verdict=None)
        healed = CachedStep(
            identity=StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать войти"),
            addressing_text="нажать войти",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        steering = RecordingSteering(healed=healed)
        fixture = interactive_fixture(tmp_path, RecordingGenerator(), RaisingHealer(failure), steering=steering)
        seed_cached_step(fixture, "нажать Войти")
        page = FakePage()

        fixture.executor.execute("нажать Войти", "action", page)  # healed — no raise

        assert len(steering.calls) == 1
        assert steering.calls[0]["failure"] is failure  # the exact instance the healer raised
        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_passed",
            "on_step_finished",
        ]
        assert events_named(fixture.recorder, "on_step_finished") == [
            {"step_text": "нажать Войти", "step_type": "action", "outcome": "passed"}
        ]
        assert not events_named(fixture.recorder, "on_step_failed")  # healed before any failure event fires

    def test_execute_generation_path_steering_healed_continues_as_success(self, tmp_path: Path) -> None:
        """A never-generated step the dialog heals continues as a success — the miss-path intercept."""
        failure = IncurableStepError("click Pay", "generation attempt budget exhausted", "Timeout …", verdict=None)
        healed = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("click Pay")
            ),
            addressing_text="click Pay",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        steering = RecordingSteering(healed=healed)
        generator = FlakyGenerator(None, failure)  # the first step generates, the second misses terminally
        fixture = interactive_fixture(tmp_path, generator, RecordingHealer(), steering=steering)
        page = FakePage()

        fixture.executor.execute("шаг один", "action", page)
        fixture.executor.execute("click Pay", "action", page)  # generation failed — the dialog healed it

        assert len(steering.calls) == 1
        assert steering.calls[0]["failure"] is failure
        assert steering.calls[0]["identity"] == StepIdentity(
            cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("click Pay")
        )  # the cache write-back address of the healed step
        assert steering.calls[0]["previous_steps"] == [
            ScenarioStep(sentence="шаг один", instruction="шаг один")
        ]  # the scenario context of the guided requests
        assert steering.calls[0]["page"] is page
        assert fixture.executor._scenario == [
            ScenarioStep(sentence="шаг один", instruction="шаг один"),
            ScenarioStep(sentence="click Pay", instruction="click Pay"),
        ]  # the healed step joined the scenario
        assert events_named(fixture.recorder, "on_step_finished")[-1] == {
            "step_text": "click Pay",
            "step_type": "action",
            "outcome": "passed",
        }
        assert not events_named(fixture.recorder, "on_step_failed")

    def test_execute_steering_attempts_consume_no_budgets(self, tmp_path: Path) -> None:
        """A steering-healed step draws from neither pool — the human in the loop is not a budgeted attempt."""
        failure = IncurableStepError("нажать войти", "budget exhausted", "Timeout …", verdict=None)
        healed = CachedStep(
            identity=StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать войти"),
            addressing_text="нажать войти",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        budgets = BudgetSpy()
        steering = RecordingSteering(healed=healed)
        fixture = interactive_fixture(
            tmp_path, RecordingGenerator(), RaisingHealer(failure), steering=steering, budgets=budgets
        )
        seed_cached_step(fixture, "нажать Войти")

        fixture.executor.execute("нажать Войти", "action", FakePage())  # healed — no raise

        assert budgets.draws == []  # the healed execution and the dialog itself draw nothing

    def test_execute_reports_on_step_finished_last_on_failure_with_verdict(self, tmp_path: Path) -> None:
        failure = IncurableStepError(
            "open the docs",
            "generation attempt budget exhausted",
            "",
            verdict=FailureVerdict("incurable", "the page moved", "reword the step"),
        )
        fixture = ExecutorFixture(tmp_path, RaisingGenerator(failure), RecordingHealer())
        page = FakePage()

        with pytest.raises(IncurableStepError):
            fixture.executor.execute("open the docs", "action", page)

        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_failed",
            "on_step_verdict",
            "on_step_finished",
        ]
        assert fixture.recorder.events[-1] == (
            "on_step_finished",
            {"step_text": "open the docs", "step_type": "action", "outcome": "failed"},
        )

    @pytest.mark.parametrize(
        "case",
        ["product-defect", "llm-unavailable", "strict", "interactive-off"],
    )
    def test_execute_steering_intercept_never_on_product_defect_llm_strict_or_off(
        self, tmp_path: Path, case: str
    ) -> None:
        healed = CachedStep(
            identity=StepIdentity(cache_key="login-flow", step_type="action", normalized_text="s"),
            addressing_text="s",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        steering = RecordingSteering(healed=healed)  # the dialog would heal — the gate must refuse first

        if case == "product-defect":
            failure = ProductDefectError("s", "the banner is gone", "", FailureVerdict("product_defect", "e", "r"))
            fixture = interactive_fixture(tmp_path, RecordingGenerator(), RaisingHealer(failure), steering=steering)
            seed_cached_step(fixture, "s")
            expected = ProductDefectError
        elif case == "llm-unavailable":
            failure = LLMUnavailableError("llm unavailable: openai request failed")
            fixture = interactive_fixture(tmp_path, RaisingGenerator(failure), RecordingHealer(), steering=steering)
            expected = LLMUnavailableError
        elif case == "strict":
            provider = ScriptedProvider(
                verdict=FailureClassification(category="rot", explanation="e", recommendation="r")
            )
            fixture = ExecutorFixture(
                tmp_path,
                RecordingGenerator(),
                RecordingHealer(),
                config=PrettyConfig(cache_root=str(tmp_path), strict=True, interactive=True),
                provider=provider,
                steering=steering,
            )
            seed_cached_step(fixture, "s")
            expected = IncurableStepError
        else:  # interactive-off
            failure = IncurableStepError("s", "budget exhausted", "Timeout …", verdict=None)
            fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RaisingHealer(failure), steering=steering)
            seed_cached_step(fixture, "s")
            expected = IncurableStepError

        with pytest.raises(expected):
            fixture.executor.execute("s", "action", FakePage())

        assert steering.calls == []  # the gate never opens the dialog
        assert events_named(fixture.recorder, "on_step_finished")[-1]["outcome"] == "failed"

    @pytest.mark.parametrize(
        ("seed", "expected_code"),
        [("cached-failure", "cached"), ("cache-miss", "")],
    )
    def test_strict_failure_carries_cached_code_and_miss_carries_empty(
        self, tmp_path: Path, seed: str, expected_code: str
    ) -> None:
        provider = ScriptedProvider(
            verdict=FailureClassification(category="rot", explanation="expl", recommendation="rec")
        )
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), provider)
        page = FakePage()

        if seed == "cached-failure":
            identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="нажать Войти")
            seed_cached_step(fixture, "нажать Войти")
            expected_code = fixture.cache.load(identity).code  # the cached code, exactly as stored

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("нажать Войти", "action", page)

        assert excinfo.value.code == expected_code

    def test_execute_steering_declined_propagates_the_original_failure(self, tmp_path: Path) -> None:
        """A declined dialog propagates the original failure object — unwrapped, fields intact, closing event last."""
        failure = IncurableStepError(
            "нажать войти",
            "budget exhausted",
            "Timeout …",
            code=BROKEN_CODE,
            verdict=FailureVerdict("incurable", "the page moved", "reword the step"),
        )
        steering = RecordingSteering(healed=None)  # quit, EOF or a dead provider — the dialog declined
        fixture = interactive_fixture(tmp_path, RecordingGenerator(), RaisingHealer(failure), steering=steering)
        seed_cached_step(fixture, "нажать войти")
        page = FakePage()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("нажать войти", "action", page)

        assert excinfo.value is failure  # the identical object — never re-wrapped
        assert excinfo.value.code == BROKEN_CODE  # the fields survive the decline
        assert len(steering.calls) == 1
        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_failed",
            "on_step_verdict",
            "on_step_finished",
        ]
        assert events_named(fixture.recorder, "on_step_finished") == [
            {"step_text": "нажать войти", "step_type": "action", "outcome": "failed"}
        ]
        assert not events_named(fixture.recorder, "on_step_passed")
        assert fixture.executor._scenario == []  # the declined step never joins the scenario context

    def test_execute_step_finished_fires_on_keyboard_interrupt(self, tmp_path: Path) -> None:
        failure = IncurableStepError("click Pay", "budget exhausted", "Timeout …", verdict=None)
        steering = RecordingSteering(error=KeyboardInterrupt())  # a SIGINT inside the dialog
        fixture = interactive_fixture(tmp_path, RaisingGenerator(failure), RecordingHealer(), steering=steering)
        page = FakePage()

        with pytest.raises(KeyboardInterrupt):
            fixture.executor.execute("click Pay", "action", page)

        assert fixture.recorder.events[-1] == (
            "on_step_finished",
            {"step_text": "click Pay", "step_type": "action", "outcome": "failed"},
        )
        assert not events_named(fixture.recorder, "on_step_failed")  # the interrupt is not a step failure

    def test_strict_replay_settle_absorbs_transient_cached_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = ScriptedProvider()
        fixture = ExecutorFixture(
            tmp_path,
            RecordingGenerator(),
            RecordingHealer(),
            config=PrettyConfig(cache_root=str(tmp_path), strict=True, polling_timeout=10.0, polling_delay=0),
            provider=provider,
        )
        seed_cached_step(fixture, "нажать Войти")
        page = FakePage()

        transient = PlaywrightError("Timeout 10000ms exceeded")
        monkeypatch.setattr(
            "prettyplay.executor.run_step_code",
            mock.Mock(side_effect=[transient, None]),  # fails once, passes on the re-execution
        )

        with caplog.at_level(logging.INFO, logger="prettyplay"):
            fixture.executor.execute("нажать Войти", "action", page)  # absorbed — no raise

        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_passed",
            "on_step_finished",
        ]
        retries = [record for record in caplog.records if record.getMessage() == "settle_retry"]
        assert len(retries) == 1  # exactly one repetition of the cached execution
        assert provider.generation_calls == 0
        assert provider.classification_calls == 0  # a cached step executes with no LLM involvement

    def test_one_window_per_execution_is_shared_by_cached_run_heal_and_generate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The one settle window built from the polling settings threads into the heal and the generation."""
        healer = RecordingHealer()
        fixture = ExecutorFixture(
            tmp_path,
            RecordingGenerator(),
            healer,
            config=PrettyConfig(cache_root=str(tmp_path), polling_timeout=10.0, polling_delay=0),
        )
        seed_cached_step(fixture, "s")
        page = FakePage(ValueError("boom"))  # a Python-level error never polls — one execution, straight to the heal

        captured: list[SettleWindow] = []

        def spying_settle(execute: object, code: str, target_page: object, window: SettleWindow) -> None:
            captured.append(window)
            settle(execute, code, target_page, window)  # type: ignore[arg-type] — the spy passes the call through

        monkeypatch.setattr("prettyplay.executor.settle", spying_settle)

        fixture.executor.execute("s", "action", page)

        assert len(captured) == 1  # the cached execution settled inside the window
        assert healer.calls[0]["window"] is captured[0]  # the heal shares the exact window of this execution
        assert captured[0].timeout == 10.0  # built from the polling settings
        assert captured[0].delay == 0

        miss = ExecutorFixture(
            tmp_path,
            RecordingGenerator(),
            RecordingHealer(),
            config=PrettyConfig(cache_root=str(tmp_path), polling_timeout=10.0, polling_delay=0),
        )
        miss.executor.execute("другой шаг", "action", FakePage())  # a cache miss — the generator gets the window

        assert miss.generator.calls[0]["window"].timeout == 10.0
        assert miss.generator.calls[0]["window"].delay == 0

    def test_incurable_code_field_absent_from_render_and_hook_payload(self, tmp_path: Path) -> None:
        failed_code = "def step(page): boom()"
        failure = IncurableStepError("click Pay", "budget exhausted", "Timeout …", code=failed_code, verdict=None)
        fixture = ExecutorFixture(tmp_path, RaisingGenerator(failure), RecordingHealer())
        page = FakePage()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.executor.execute("click Pay", "action", page)

        assert excinfo.value.code == failed_code  # programmatic consumers read it here
        assert failed_code not in str(excinfo.value)  # never rendered
        failed = events_named(fixture.recorder, "on_step_failed")
        assert failed == [{"step_text": "click Pay", "step_type": "action", "error": str(failure)}]
        assert failed_code not in failed[0]["error"]  # never carried by the hook payload


class EventNameHook(StepHooks):
    """Hook appending bare event names into a shared recording list of one interleaving test."""

    def __init__(self, recorded: list[tuple[str, float | str]]) -> None:
        self.recorded = recorded

    def on_step_started(self, step_text: str, step_type: str) -> None:
        self.recorded.append(("event", "on_step_started"))

    def on_step_passed(self, step_text: str, step_type: str) -> None:
        self.recorded.append(("event", "on_step_passed"))

    def on_step_failed(self, step_text: str, step_type: str, error: str) -> None:
        self.recorded.append(("event", "on_step_failed"))

    def on_step_verdict(self, step_text: str, category: str, explanation: str, recommendation: str) -> None:
        self.recorded.append(("event", "on_step_verdict"))

    def on_step_finished(self, step_text: str, step_type: str, outcome: str) -> None:
        self.recorded.append(("event", "on_step_finished"))


class TestStepExecutorGroupCycle:
    """Logic tests: the group routing, the quiet pause, the tries window, the trace records."""

    def test_executor_routes_group_failure_to_recovery_before_steering(self, tmp_path: Path) -> None:
        """The routing precedence — recovery before steering, strict before both."""
        # case 1 — the recovery heals: the steering gate never opens
        healed = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow",
                step_type="assertion",
                normalized_text=normalize_step_text("the status shows order confirmed"),
            ),
            addressing_text="the status shows order confirmed",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        recovery = RecordingRecovery(healed=healed)
        steering = RecordingSteering(healed=healed)
        fixture = ExecutorFixture(
            tmp_path, RecordingGenerator(), RecordingHealer(), steering=steering, recovery=recovery
        )
        seed_cached_step(fixture, "the status shows order confirmed", code=BROKEN_CODE, step_type="assertion")
        group = FakeGroup(prompt="the flow")
        page = FakePage(urls=["https://a.example", "https://b.example"])

        fixture.executor.execute(
            "the status shows order confirmed", "assertion", page, group=group, tries=None, delay=None
        )

        assert len(recovery.calls) == 1
        call = recovery.calls[0]
        assert call["group_prompt"] == "the flow"
        assert len(call["traces"]) == 1  # the failed record rides the group's traces, last
        failed_trace = call["traces"][0]
        assert isinstance(failed_trace, GroupStepOutcome)
        assert failed_trace.sentence == "the status shows order confirmed"
        assert failed_trace.step_type == "assertion"
        assert failed_trace.outcome == "failed"
        assert failed_trace.url_before == "https://a.example"
        assert failed_trace.url_after == "https://b.example"
        assert failed_trace.identity == call["identity"]  # the row resolves identities from the record
        assert call["prepared"].instruction == "the status shows order confirmed"
        assert isinstance(call["memory"], StepMemory)  # the per-test memory threads into the delegation
        assert call["step_type"] == "assertion"
        assert call["previous_steps"] == []  # the first step of the test — no context yet
        assert call["page"] is page
        assert isinstance(call["window"], SettleWindow)  # this execution's window threads into the delegation
        history = call["attempt_history"]
        assert len(history) == 1  # record 0 anchored before the delegation
        assert history[0].outcome == OUTCOME_ORIGINAL
        assert history[0].code.rstrip("\n") == BROKEN_CODE.rstrip("\n")  # the cached code, exactly as stored
        assert history[0].url_before == "https://a.example"
        assert history[0].url_after == "https://b.example"
        assert steering.calls == []  # the recovery healed — the terminal gate never opens
        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_passed",
            "on_step_finished",
        ]
        assert fixture.executor._scenario == [
            ScenarioStep(
                sentence="the status shows order confirmed",
                instruction="the status shows order confirmed",
                group_prompt="the flow",
            )
        ]  # the healed group step joined the scenario with its permanent membership
        assert len(group.traces) == 1  # one record per executed step — the healed step keeps its failed record

        # case 2 — a terminal recovery failure reaches the steering gate with the group context
        terminal = IncurableStepError("the status shows order confirmed", "the group recovery decided")
        steering = RecordingSteering(healed=healed)  # the dialog heals — the step continues as a success
        recovery = RecordingRecovery(error=terminal)
        fixture = interactive_fixture(
            tmp_path, RecordingGenerator(), RecordingHealer(), steering=steering, recovery=recovery
        )
        seed_cached_step(fixture, "the status shows order confirmed", code=BROKEN_CODE, step_type="assertion")
        group = FakeGroup(prompt="the flow")

        fixture.executor.execute(
            "the status shows order confirmed", "assertion", FakePage(), group=group, tries=None, delay=None
        )

        assert len(steering.calls) == 1
        assert steering.calls[0]["failure"] is terminal  # the recovery's failure — the gate decides on it
        assert steering.calls[0]["group_prompt"] == "the flow"  # the dialog receives the group context
        assert not events_named(fixture.recorder, "on_step_failed")  # healed — the step passed

    @pytest.mark.parametrize("case", ["product-defect", "llm-unavailable"])
    def test_group_routing_never_steers_on_product_defect_or_llm_unavailable(self, tmp_path: Path, case: str) -> None:
        """A diagnosed product defect and a provider outage skip the dialog — the group twin of the gate rule."""
        healed = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow",
                step_type="assertion",
                normalized_text=normalize_step_text("the status shows order confirmed"),
            ),
            addressing_text="the status shows order confirmed",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        steering = RecordingSteering(healed=healed)  # the dialog would heal — the gate must refuse first

        if case == "product-defect":
            failure = ProductDefectError("s", "the banner is gone", "", FailureVerdict("product_defect", "e", "r"))
            expected = ProductDefectError
        else:  # llm-unavailable
            failure = LLMUnavailableError("llm unavailable: openai request failed")
            expected = LLMUnavailableError

        recovery = RecordingRecovery(error=failure)
        fixture = interactive_fixture(
            tmp_path, RecordingGenerator(), RecordingHealer(), steering=steering, recovery=recovery
        )
        seed_cached_step(fixture, "the status shows order confirmed", code=BROKEN_CODE, step_type="assertion")
        group = FakeGroup(prompt="the flow")

        with pytest.raises(expected):
            fixture.executor.execute(
                "the status shows order confirmed", "assertion", FakePage(), group=group, tries=None, delay=None
            )

        assert steering.calls == []  # the intercept wraps exactly IncurableStepError — the kinds propagate raw
        assert len(recovery.calls) == 1  # the recovery decided; its failure reached the runner untouched
        assert events_named(fixture.recorder, "on_step_finished")[-1]["outcome"] == "failed"

    def test_strict_group_step_takes_the_classification_path_not_the_recovery(self, tmp_path: Path) -> None:
        """Strict mode wins over the group routing — the classification-only path as today (SC7's strict half)."""
        healed = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow",
                step_type="assertion",
                normalized_text=normalize_step_text("the status shows order confirmed"),
            ),
            addressing_text="the status shows order confirmed",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        provider = ScriptedProvider(
            verdict=FailureClassification(category="rot", explanation="expl", recommendation="rec")
        )
        recovery = RecordingRecovery(healed=healed)  # would heal — strict must never ask
        fixture = strict_fixture(tmp_path, RecordingGenerator(), RecordingHealer(), provider, recovery=recovery)
        seed_cached_step(fixture, "the status shows order confirmed", code=BROKEN_CODE, step_type="assertion")
        group = FakeGroup(prompt="the flow")

        with pytest.raises(IncurableStepError):
            fixture.executor.execute(
                "the status shows order confirmed", "assertion", FakePage(), group=group, tries=None, delay=None
            )

        assert recovery.calls == []  # the strict branch wins — no recovery, no framing
        assert provider.classification_calls == 1  # the classification is the only LLM call, as today
        assert group.traces == []  # the strict failure path never traces

    def test_step_delay_pauses_quietly_before_the_started_event(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """SC5: the declared delay passes quietly — the seconds, the started event, then the code runs."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="open the inbox")
        fixture.cache.save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=CACHED_CODE, created_at="2026-09-08"
            )
        )
        page = FakePage()

        recorded: list[tuple[str, float | str]] = []
        fixture.reporter.hooks.append(EventNameHook(recorded))

        def recording_sleep(seconds: float) -> None:
            recorded.append(("sleep", seconds))

        monkeypatch.setattr(time, "sleep", recording_sleep)

        with caplog.at_level(logging.INFO, logger="prettyplay"):
            fixture.executor.execute("open the inbox", "action", page, group=None, tries=None, delay=1.5)

        assert recorded == [
            ("sleep", 1.5),  # the only sleep — the pause sits before the render and the started event
            ("event", "on_step_started"),
            ("event", "on_step_passed"),
            ("event", "on_step_finished"),
        ]
        assert [record.msg for record in caplog.records] == [
            "on_step_started",
            "cached code (replay):\n%s",
            "on_step_passed",
            "on_step_finished",
        ]  # the lifecycle events plus the code visibility record — the pause leaves no log record

    def test_the_replay_observability_lines_of_a_capturing_step(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A capturing replay logs the saves into line, the cached code and the captured line."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        fixture.executor._memory.publish({"kind": "novel"})
        seed_cached_step(fixture, TEMPLATE_STEP, code=CAPTURING_CODE)
        page = FakePage()

        with caplog.at_level(logging.INFO, logger="prettyplay"):
            fixture.executor.execute(TEMPLATE_STEP, "action", page, vars=None)

        assert [record.msg for record in caplog.records] == [
            "on_step_started",
            "saves into: %s",
            "cached code (replay):\n%s",
            "captured: %s",
            "on_step_passed",
            "on_step_finished",
        ]  # the replay names its captures, its code and its observed values — log-only, never hook events
        assert caplog.records[1].getMessage() == "saves into: name"  # exactly when the step declares captures
        assert caplog.records[3].getMessage() == "captured: name = 'Dune'"

        context_records = [caplog.records[index] for index in (1, 2, 3)]
        assert [record.event for record in context_records] == [
            "step_results_declared",
            "step_cached_code",
            "step_captured",
        ]
        assert all(record.step_text == "Read novel into {% var name %}" for record in context_records)
        assert caplog.records[1].declarations == ("name",)
        assert caplog.records[2].code == caplog.records[2].args[0]  # the loaded code, verbatim in both channels
        assert caplog.records[2].code.startswith(CAPTURING_CODE)
        assert caplog.records[3].captures == {"name": "Dune"}

    def test_tries_threads_into_the_cached_replay_and_generation_windows(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A declared tries owns the window: the cached replay gets its own full count, the generation shares it."""
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer())
        seed_cached_step(fixture, "нажать войти")
        page = FakePage()

        transient = PlaywrightError("Timeout 10000ms exceeded")
        monkeypatch.setattr(
            "prettyplay.executor.run_step_code",
            mock.Mock(side_effect=[transient, None]),  # fails once, passes on the counted re-execution
        )

        with caplog.at_level(logging.INFO, logger="prettyplay"):
            fixture.executor.execute("нажать войти", "action", page, tries=2)  # the count-bounded window

        assert [event for event, _payload in fixture.recorder.events] == [
            "on_step_started",
            "on_step_passed",
            "on_step_finished",
        ]
        retries = [record for record in caplog.records if record.getMessage() == "settle_retry"]
        assert len(retries) == 1  # the second execution of the declared count went green

        generator = RecordingGenerator()
        miss = ExecutorFixture(tmp_path, generator, RecordingHealer())
        # a cache miss — the generator gets the window
        miss.executor.execute("новый шаг", "action", FakePage(), tries=3)

        assert miss.generator.calls[0]["window"].tries == 3  # the declared count built the window
        assert miss.generator.calls[0]["window"].count_bounded

    def test_group_step_trace_records_bracket_every_group_step(self, tmp_path: Path) -> None:
        """A failed group step traces the URL pair read on the failure; a passed one the closing read."""
        recovery = RecordingRecovery(
            healed=CachedStep(
                identity=StepIdentity(
                    cache_key="login-flow", step_type="assertion", normalized_text=normalize_step_text("the status")
                ),
                addressing_text="the status",
                code=CACHED_CODE,
                created_at="2026-09-08",
            )
        )
        fixture = ExecutorFixture(tmp_path, RecordingGenerator(), RecordingHealer(), recovery=recovery)
        seed_cached_step(fixture, "the status", step_type="assertion")
        group = FakeGroup(prompt="the flow")

        # the failed group step — the pair brackets the failed replay
        fixture.executor.execute(
            "the status", "assertion", FakePage(urls=["https://before.example", "https://after.example"]), group=group
        )

        assert len(group.traces) == 1
        failed = group.traces[0]
        assert failed.outcome == "failed"
        assert failed.url_before == "https://before.example"
        assert failed.url_after == "https://after.example"
        assert failed.tries is None  # the declared parameters ride the record
        assert failed.delay is None

        # the passed group step — the closing read lands after the execution; no failed record was appended
        fixture.cache.save(
            CachedStep(
                identity=StepIdentity(
                    cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("open the tool")
                ),
                addressing_text="open the tool",
                code=CACHED_CODE,
                created_at="2026-09-08",
            )
        )
        fixture.executor.execute(
            "open the tool", "action", FakePage(urls=["https://one.example", "https://two.example"]), group=group
        )

        assert len(group.traces) == 2  # one record per executed group step
        passed = group.traces[1]
        assert passed.sentence == "open the tool"
        assert passed.outcome == "passed"
        assert passed.url_before == "https://one.example"
        assert passed.url_after == "https://two.example"

        # an ordinary step never touches the group's trace list
        fixture.executor.execute("an ordinary step", "action", FakePage())

        assert len(group.traces) == 2

    def test_group_generation_failure_routes_to_the_recovery_without_record_zero(self, tmp_path: Path) -> None:
        """A group step that fails generation traces itself and delegates — nothing was cached to anchor."""
        # the engine's unclassified group verdict — the recovery decides
        terminal = IncurableStepError(
            "click Pay", "group step generation budget exhausted — the group recovery decides"
        )
        generator = FlakyGenerator(None, terminal)  # the first step generates, the second misses terminally
        healed = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow", step_type="action", normalized_text=normalize_step_text("click Pay")
            ),
            addressing_text="click Pay",
            code=CACHED_CODE,
            created_at="2026-09-08",
        )
        recovery = RecordingRecovery(healed=healed)
        fixture = ExecutorFixture(tmp_path, generator, RecordingHealer(), recovery=recovery)
        group = FakeGroup(prompt="the flow")
        page = FakePage(urls=["https://x.example", "https://y.example", "https://z.example", "https://w.example"])

        fixture.executor.execute("шаг один", "action", page, group=group)
        fixture.executor.execute("click Pay", "action", page, group=group, tries=2, delay=0.25)

        assert len(recovery.calls) == 1
        call = recovery.calls[0]
        assert call["group_prompt"] == "the flow"
        assert len(call["traces"]) == 2  # the passed first step, then the failed generation — the failed record last
        assert [trace.outcome for trace in call["traces"]] == ["passed", "failed"]
        failed = call["traces"][1]
        assert failed.sentence == "click Pay"
        assert failed.tries == 2  # the declared parameters ride the failed record
        assert failed.delay == 0.25
        assert failed.url_before == "https://z.example"  # the bracket opened before the cycle
        assert failed.url_after == "https://w.example"  # and closed on the failure
        assert call["attempt_history"] == []  # no record 0 — the generation loop grew nothing on the fake
        assert call["previous_steps"] == [
            ScenarioStep(sentence="шаг один", instruction="шаг один", group_prompt="the flow")
        ]
        assert fixture.executor._scenario == [
            ScenarioStep(sentence="шаг один", instruction="шаг один", group_prompt="the flow"),
            ScenarioStep(sentence="click Pay", instruction="click Pay", group_prompt="the flow"),
        ]
