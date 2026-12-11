"""Tests for the StepHealer of the prettyplay.engine cell."""

import inspect
from collections.abc import Callable
from pathlib import Path

import pytest
from prettyplay.cache import CachedStep, RunBudgets, StepCache, StepIdentity
from prettyplay.config import PrettyConfig
from prettyplay.engine import StepAttempt, StepGenerator, StepHealer
from prettyplay.engine.attempts import OUTCOME_ORIGINAL
from prettyplay.engine.classification import CLASSIFICATION_PROMPT
from prettyplay.engine.polling import SettleWindow
from prettyplay.engine.renderer import DynamicBinding, PreparedStep, StepMemory, render_step
from prettyplay.failures import (
    FailureVerdict,
    IncurableStepError,
    LLMUnavailableError,
    PrettyplayError,
    ProductDefectError,
)
from prettyplay.llm import ComplianceFinding, FailureClassification, ScenarioStep
from prettyplay.reporting import StepHooks, StepReporter

FAILED_CODE = "def step(page) -> None:\n    page.get_by_role('button', name='Sign in').click()\n"
HEALED_CODE = "def step(page) -> None:\n    page.get_by_text('Sign in').click()\n"
TIMEOUT_CODE = "def step(page) -> None:\n    page.get_by_role('button', name='Submit').click()\n"
CHECK_CODE = "def step(page) -> None:\n    page.get_by_text('Welcome back').expect_visible()\n"
CAPTURING_CODE = 'def step(page) -> dict[str, str] | None:\n    return {"name": "Dune"}\n'
STEP_SENTENCE = "click the sign in button"

#: the typed scenario records of the heal tests — one ordinary entry, one group member
SCENARIO_RECORDS = [
    ScenarioStep(sentence="open the page"),
    ScenarioStep(sentence="accept the cookie banner", group_prompt="the checkout flow"),
]

#: the high compliance finding that blocks a green regenerated candidate
GATE_FINDING = ComplianceFinding(
    instruction="prefer role locators",
    priority="high",
    explanation="the locator strategy skips the mandated role form",
    dimension="instruction",
)


def prepared(instruction: str = STEP_SENTENCE, declarations: list[str] | None = None) -> PreparedStep:
    """Build the render product of the heal tests with the given instruction and declarations."""
    return PreparedStep(instruction=instruction, addressing_text=instruction, declarations=declarations or [])


class FakePage:
    """Fake page facade boundary: snapshot for the classification request and a scripted URL."""

    def __init__(self, url: str | Exception | Callable[[], str] = "https://example.com") -> None:
        """Keep the URL script of the attempt brackets.

        Args:
            url: the scripted page URL — a fixed value, a zero-arg callable returning
                successive values, or an exception instance raised on every read (a dead page).
        """
        self._url = url

    @property
    def url(self) -> str:
        """The scripted page URL: a value, a callable's answer, or the scripted failure."""
        if isinstance(self._url, Exception):
            raise self._url
        if callable(self._url):
            return self._url()
        return self._url

    def run(self, action: Callable[[object], object]) -> object:
        """Minimal page-handle shim: the run primitive executes the action against the fake itself."""
        return action(self)

    def aria_snapshot(self) -> str:
        return "- snapshot"

    def structure_registry(self) -> list[dict[str, str]]:
        return [{"tag": "button", "text": "Войти", "selector": "#login", "via": "id"}]

    def screenshot(self) -> bytes:
        return b"png"


class TimeoutPage(FakePage):
    """Fake page where every regenerated candidate fails with a TimeoutError."""

    def get_by_role(self, role: str, name: str) -> None:
        raise TimeoutError("waiting for the element timed out")


class FailingLocator:
    """Fake element boundary: the expectation fails with the scripted message."""

    def expect_visible(self) -> None:
        raise AssertionError("banner missing")


class CheckFailingPage(FakePage):
    """Fake page where the candidate check fails with an AssertionError."""

    def get_by_text(self, text: str) -> FailingLocator:
        return FailingLocator()


class ClickableLocator:
    """Fake element boundary: records the click of the healed candidate."""

    def __init__(self, clicks: list[str]) -> None:
        self._clicks = clicks

    def click(self) -> None:
        self._clicks.append("click")


class RecoveringCheckPage(FakePage):
    """Fake page where the candidate check fails once, then the healed code runs."""

    def __init__(self) -> None:
        super().__init__()
        self.clicks: list[str] = []

    def get_by_text(self, text: str) -> object:
        if text == "Welcome back":
            return FailingLocator()  # the check candidate fails
        return ClickableLocator(self.clicks)  # the healed candidate works


class FakeProvider:
    """Fake provider boundary: scripted verdicts and candidates with recorded requests."""

    def __init__(
        self,
        classifications: list[FailureClassification | Exception],
        answers: list[str] | None = None,
        compliance_verdicts: list[list[ComplianceFinding]] | None = None,
    ) -> None:
        self.classifications = list(classifications)
        self.answers = list(answers or [])
        self.compliance_verdicts = list(compliance_verdicts) if compliance_verdicts is not None else None
        self.classify_step_failure_calls: list[dict[str, object]] = []
        self.generate_step_code_calls: list[dict[str, object]] = []
        self.compliance_calls: list[dict[str, object]] = []

    @property
    def classify_step_failure_call_count(self) -> int:
        return len(self.classify_step_failure_calls)

    @property
    def generate_step_code_call_count(self) -> int:
        return len(self.generate_step_code_calls)

    def classify_step_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        step_text: str,
        code: str,
        error: str,
        snapshot: str,
        screenshot: bytes | None,
    ) -> FailureClassification:
        self.classify_step_failure_calls.append(
            {
                "prompt": prompt,
                "user_instructions": user_instructions,
                "step_text": step_text,
                "code": code,
                "error": error,
                "snapshot": snapshot,
                "screenshot": screenshot,
            }
        )
        verdict = self.classifications.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    @staticmethod
    def _serve(scripted: str | Exception) -> str:
        """Serve one scripted answer — a scripted exception raises, the convention of the classifications."""
        if isinstance(scripted, Exception):
            raise scripted
        return scripted

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str = "",
        instruction: str = "",
        step_type: str = "",
        previous_steps: list[object] | None = None,
        group_prompt: str | None = None,
        inputs: dict[str, str] | None = None,
        declarations: list[str] | None = None,
        dynamics: list[DynamicBinding] | None = None,
        snapshot: str = "",
        structure: str = "",
        page_url: str | None = None,
        screenshot: bytes | None = None,
        skill: str = "",
        attempt_history: list[str] | None = None,
        recommendation: str | None = None,
        guidance: str | None = None,
    ) -> str:
        self.generate_step_code_calls.append(
            {
                "prompt": prompt,
                "user_instructions": user_instructions,
                "instruction": instruction,
                "step_type": step_type,
                "previous_steps": previous_steps,
                "group_prompt": group_prompt,
                "inputs": inputs,
                "declarations": declarations,
                "snapshot": snapshot,
                "structure": structure,
                "page_url": page_url,
                "screenshot": screenshot,
                "skill": skill,
                "attempt_history": attempt_history,
                "recommendation": recommendation,
                "guidance": guidance,
            }
        )
        return self._serve(self.answers.pop(0))

    def check_instruction_compliance(self, **kwargs: object) -> list[ComplianceFinding]:
        self.compliance_calls.append(dict(kwargs))
        if self.compliance_verdicts is None:  # the gate-off default of the heal tests
            return []
        return self.compliance_verdicts.pop(0)


class SpyGenerator:
    """Generator spy: records regenerate calls, returns the healed step or raises the scripted failure."""

    def __init__(self, healed: CachedStep, failure: IncurableStepError | None = None) -> None:
        self.healed = healed
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def regenerate(  # noqa: PLR0913, PLR0917 — the signature is fixed by the engine contract
        self,
        identity: StepIdentity,
        prepared: PreparedStep,
        step_type: str,
        previous_steps: list[object],
        group_prompt: str | None = None,
        page: FakePage = None,
        attempt_history: list[StepAttempt] | None = None,
        recommendation: str = "",
        window: object = None,
        memory: object = None,
    ) -> CachedStep:
        self.calls.append(
            {
                "identity": identity,
                "prepared": prepared,
                "step_type": step_type,
                "previous_steps": previous_steps,
                "group_prompt": group_prompt,
                "page": page,
                "attempt_history": attempt_history,
                "recommendation": recommendation,
                "window": window,
                "memory": memory,
            }
        )
        if self.failure is not None:
            raise self.failure
        return self.healed


class SpyCache:
    """Cache spy: records save calls; the healer itself must never write."""

    def __init__(self) -> None:
        self.save_calls: list[CachedStep] = []

    def save(self, step: CachedStep) -> None:
        self.save_calls.append(step)


class RecorderHook(StepHooks):
    """Hook recording healing events into a shared ``events`` list for assertions."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, str]]] = []

    def on_healing_started(self, step_text: str, category: str) -> None:
        self.events.append(("on_healing_started", {"step_text": step_text, "category": category}))

    def on_healed(self, step_text: str, explanation: str) -> None:
        self.events.append(("on_healed", {"step_text": step_text, "explanation": explanation}))


def anchored_history(code: str = FAILED_CODE, error: str = "element not found") -> list[StepAttempt]:
    """Build the per-step attempt history as the executor seeds it before the heal delegation."""
    return [
        StepAttempt(
            code=code,
            error=error,
            outcome=OUTCOME_ORIGINAL,
            url_before="https://example.com",
            url_after="https://example.com",
        )
    ]


class TestStepHealerContract:
    """Contract tests: facade import, constructor and method signatures, verdict building."""

    def test_step_healer_is_importable_from_facade(self) -> None:
        assert isinstance(StepHealer, type)

    def test_constructor_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(StepHealer.__init__).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == [
            "config",
            "provider",
            "generator",
            "cache",
            "budgets",
            "reporter",
        ]

    def test_heal_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(StepHealer.heal).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == [
            "step",
            "error",
            "prepared",
            "step_type",
            "previous_steps",
            "page",
            "attempt_history",
            "window",
            "memory",
        ]

    def test_heal_is_keyword_callable_with_the_contract_inputs(self, tmp_path: Path) -> None:
        provider = FakeProvider([FailureClassification(category="rot", explanation="e", recommendation="r")])
        fixture = HealerFixture(provider, tmp_path)

        fixture.healer.heal(
            step=fixture.failed_step,
            error="err",
            prepared=prepared(),
            step_type="action",
            previous_steps=[],
            page=FakePage(),
            attempt_history=[],
            window=SettleWindow(None, 0.5),
            memory=fixture.memory,
        )

        assert len(fixture.generator.calls) == 1  # the call above succeeded through the whole branch

    def test_classification_prompt_names_all_four_category_labels(self) -> None:
        rot = CLASSIFICATION_PROMPT.index("- rot — ")
        product_defect = CLASSIFICATION_PROMPT.index("- product_defect — ")
        fixable = CLASSIFICATION_PROMPT.index("- fixable — ")
        incurable = CLASSIFICATION_PROMPT.index("- incurable — ")

        assert rot < product_defect < fixable < incurable
        assert (
            "- fixable — the step code is at fault (an ambiguous or wrong locator or strategy) "
            "while the intent stays satisfiable; regeneration for the same intent can help" in CLASSIFICATION_PROMPT
        )

    def test_healer_builds_verdict_value_objects(self, tmp_path: Path) -> None:
        provider = FakeProvider([FailureClassification(category="incurable", explanation="e", recommendation="r")])
        fixture = HealerFixture(provider, tmp_path)

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "err",
                prepared(),
                "action",
                [],
                FakePage(),
                [],
                SettleWindow(None, 0.5),
                fixture.memory,
            )

        verdict = excinfo.value.verdict
        assert isinstance(verdict, FailureVerdict)  # the verdict object, not a string recommendation
        assert (verdict.category, verdict.explanation, verdict.recommendation) == ("incurable", "e", "r")


class HealerFixture:
    """Healer assembled with stubs and spies, plus the failed step under healing."""

    def __init__(
        self,
        provider: object,
        tmp_path: Path,
        real_generator: bool = False,
        limits: tuple[int, int] = (3, 2),
        config: PrettyConfig | None = None,
    ) -> None:
        self.recorder = RecorderHook()
        self.reporter = StepReporter(hooks=[self.recorder])
        self.config = config if config is not None else PrettyConfig(cache_root=str(tmp_path))
        self.memory = StepMemory()
        self.window = SettleWindow(None, 0.5)  # disabled window — one execution per candidate
        self.cache = SpyCache()
        self.budgets = RunBudgets(*limits)
        self.failed_step = CachedStep(
            identity=StepIdentity(
                cache_key="login-flow",
                step_type="action",
                normalized_text="click the sign in button",
            ),
            addressing_text="click the sign in button",
            code=FAILED_CODE,
            created_at="2026-09-07",
        )
        self.healed_step = CachedStep(
            identity=self.failed_step.identity,
            addressing_text=self.failed_step.identity.normalized_text,
            code=HEALED_CODE,
            created_at="2026-09-08",
        )
        if real_generator:
            self.generator = StepGenerator(self.config, provider, self.cache, self.budgets, self.reporter)
        else:
            self.generator = SpyGenerator(self.healed_step)
        self.healer = StepHealer(self.config, provider, self.generator, self.cache, self.budgets, self.reporter)


class TestStepHealerLogic:
    """Logic tests: classification branching, verdict reuse, event visibility, error propagation."""

    def test_heal_rot_regenerates_and_reports_healed(self, tmp_path: Path) -> None:
        provider = FakeProvider(
            [
                FailureClassification(
                    category="rot",
                    explanation="the button was renamed",
                    recommendation="refresh the cache",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)
        page = FakePage()
        history = anchored_history()

        healed = fixture.healer.heal(
            step=fixture.failed_step,
            error="element not found",
            prepared=prepared(),
            step_type="action",
            previous_steps=SCENARIO_RECORDS,
            page=page,
            attempt_history=history,
            window=fixture.window,
            memory=fixture.memory,
        )

        assert healed is fixture.healed_step
        assert len(fixture.generator.calls) == 1
        call = fixture.generator.calls[0]
        assert call["attempt_history"] is history  # threaded by reference — the loop grows the same list
        assert call["previous_steps"] is SCENARIO_RECORDS  # the typed records thread through verbatim
        assert call["identity"] == fixture.failed_step.identity
        assert history[0].code == FAILED_CODE  # record 0 intact
        assert history[0].outcome == OUTCOME_ORIGINAL
        assert fixture.recorder.events == [
            ("on_healing_started", {"step_text": STEP_SENTENCE, "category": "rot"}),
            ("on_healed", {"step_text": STEP_SENTENCE, "explanation": "the button was renamed"}),
        ]
        assert fixture.cache.save_calls == []  # the cache is written by generator after successful execution

    def test_heal_events_carry_the_ready_layer_not_the_instruction(self, tmp_path: Path) -> None:
        """The healing events address the ready layer — the addressing text with the capture tag kept."""
        provider = FakeProvider(
            [
                FailureClassification(
                    category="rot",
                    explanation="the button was renamed",
                    recommendation="refresh the cache",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)

        fixture.healer.heal(
            step=fixture.failed_step,
            error="element not found",
            prepared=PreparedStep(
                instruction="read the title",  # the clean sentence the requests carry
                addressing_text="read the title into {% var title %}",  # the ready layer — the tag kept
            ),
            step_type="action",
            previous_steps=SCENARIO_RECORDS,
            page=FakePage(),
            attempt_history=anchored_history(),
            window=fixture.window,
            memory=fixture.memory,
        )

        assert fixture.recorder.events == [
            ("on_healing_started", {"step_text": "read the title into {% var title %}", "category": "rot"}),
            (
                "on_healed",
                {"step_text": "read the title into {% var title %}", "explanation": "the button was renamed"},
            ),
        ]  # never the instruction, never the raw template — the ready layer alone

    def test_heal_passes_prepared_instruction_and_anchored_history_into_regenerate(self, tmp_path: Path) -> None:
        """The prepared instruction reaches classification and regeneration — the render product threads verbatim."""
        provider = FakeProvider(
            [
                FailureClassification(
                    category="rot",
                    explanation="the button was renamed",
                    recommendation="use role locators",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)
        history = anchored_history()
        product = PreparedStep(instruction="Click the «Sign IN» button")

        fixture.healer.heal(
            fixture.failed_step,
            "element not found",
            product,
            "action",
            [],
            FakePage(),
            history,
            fixture.window,
            fixture.memory,
        )

        assert (
            provider.classify_step_failure_calls[0]["step_text"] == "Click the «Sign IN» button"
        )  # the prepared instruction, never the raw template sentence
        call = fixture.generator.calls[0]
        assert call["prepared"] is product  # the same render product object — threaded, never re-rendered
        assert call["memory"] is fixture.memory  # the test memory of the executor — threaded, never rebuilt
        assert call["step_type"] == "action"
        assert call["attempt_history"] is history  # the same list object — threaded, never copied
        assert history[0].code == FAILED_CODE  # record 0 never re-seeded
        assert history[0].outcome == OUTCOME_ORIGINAL

    def test_heal_classification_sees_the_prepared_instruction_of_a_template_step(self, tmp_path: Path) -> None:
        """The classification STEP input carries the rendered instruction — never the raw Jinja sentence."""
        provider = FakeProvider([FailureClassification(category="rot", explanation="e", recommendation="r")])
        fixture = HealerFixture(provider, tmp_path)
        product = PreparedStep(instruction="Read novel into ", inputs={}, declarations=["name"])

        fixture.healer.heal(
            fixture.failed_step, "err", product, "action", [], FakePage(), [], fixture.window, fixture.memory
        )

        step_text = provider.classify_step_failure_calls[0]["step_text"]
        assert step_text == "Read novel into "  # the prepared instruction of the render product
        assert "{{" not in step_text  # the raw template sentence never reaches the request
        assert "{%" not in step_text

    def test_heal_publishes_nothing_on_a_failed_regeneration(self, tmp_path: Path) -> None:
        """A regeneration that never accepts a candidate publishes nothing — publication lives in the loop."""
        provider = FakeProvider(
            [FailureClassification(category="rot", explanation="the selector rotted", recommendation="refresh")]
        )
        inner = IncurableStepError(STEP_SENTENCE, "healing attempt budget exhausted", "TimeoutError: boom")
        fixture = HealerFixture(provider, tmp_path)
        fixture.generator = SpyGenerator(fixture.healed_step, failure=inner)  # type: ignore[assignment]
        fixture.healer = StepHealer(
            fixture.config, provider, fixture.generator, fixture.cache, fixture.budgets, fixture.reporter
        )
        fixture.memory.publish({"kind": "novel"})  # the memory of the earlier steps of the test

        with pytest.raises(IncurableStepError):
            fixture.healer.heal(
                fixture.failed_step,
                "element not found",
                prepared(declarations=["name"]),
                "action",
                [],
                FakePage(),
                anchored_history(),
                fixture.window,
                fixture.memory,
            )

        assert fixture.memory.snapshot() == {"kind": "novel"}  # the earlier captures survive, nothing new publishes

    def test_heal_publishes_nothing_on_a_gate_blocked_regeneration(self, tmp_path: Path) -> None:
        """A gate-blocked green candidate never publishes — the retry loop owns the acceptance point."""
        provider = FakeProvider(
            classifications=[FailureClassification(category="rot", explanation="e", recommendation="r")],
            answers=[CAPTURING_CODE],
            compliance_verdicts=[[GATE_FINDING]],
        )
        fixture = HealerFixture(
            provider,
            tmp_path,
            real_generator=True,
            limits=(3, 1),
            config=PrettyConfig(cache_root=str(tmp_path), generation_prompt="prefer role locators"),
        )
        fixture.memory.publish({"kind": "novel"})

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "element not found",
                prepared(declarations=["name"]),
                "action",
                [],
                RecoveringCheckPage(),
                anchored_history(),
                fixture.window,
                fixture.memory,
            )

        assert excinfo.value.verdict is not None
        assert excinfo.value.verdict.category == "rot"  # the entry verdict of the heal classification
        assert len(provider.compliance_calls) == 1  # the gate ran on the green candidate and blocked it
        assert fixture.memory.snapshot() == {"kind": "novel"}  # no captures of the blocked candidate
        assert fixture.cache.save_calls == []  # nothing cached

    def test_heal_threads_typed_records_and_no_group_prompt_into_regeneration(self, tmp_path: Path) -> None:
        """The typed scenario records ride the regeneration request; group steps never reach the healer."""
        provider = FakeProvider(
            [
                FailureClassification(
                    category="rot",
                    explanation="the button was renamed",
                    recommendation="use role locators",
                )
            ],
            answers=[HEALED_CODE],
        )
        fixture = HealerFixture(provider, tmp_path, real_generator=True)
        history = anchored_history()

        healed = fixture.healer.heal(
            fixture.failed_step,
            "element not found",
            prepared(),
            "action",
            SCENARIO_RECORDS,
            RecoveringCheckPage(),
            history,
            fixture.window,
            fixture.memory,
        )

        assert healed.code == HEALED_CODE
        request = provider.generate_step_code_calls[0]
        assert request["previous_steps"] is SCENARIO_RECORDS  # the typed records reach the request verbatim
        assert request["group_prompt"] is None  # the ordinary heal carries no group framing — never a group step
        assert request["instruction"] == STEP_SENTENCE  # the prepared instruction of the render product

    def test_heal_retains_render_addressing_text_not_old_metadata(self, tmp_path: Path) -> None:
        """The healed write-back carries the current render's addressing text — never the loaded entry's metadata."""
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=["def step(page) -> None:\n    pass\n"],
        )
        recorder = RecorderHook()
        reporter = StepReporter(hooks=[recorder])
        config = PrettyConfig(cache_root=str(tmp_path))
        cache = StepCache(config, None, reporter)
        memory = StepMemory()
        generator = StepGenerator(config, provider, cache, RunBudgets(3, 2), reporter)
        healer = StepHealer(config, provider, generator, cache, RunBudgets(3, 2), reporter)
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="Open Book")

        memory.publish({"name": "Book "})  # the earlier steps captured the trailing space
        stale = render_step("Open {{ name }}", "action", memory, None)
        assert stale.addressing_text == "Open Book "
        cache.save(
            CachedStep(identity=identity, addressing_text="Open Book ", code=FAILED_CODE, created_at="2026-09-07")
        )

        memory.publish({"name": "Book"})  # the replay-time capture lost the trailing space
        fresh = render_step("Open {{ name }}", "action", memory, None)
        assert fresh.addressing_text == "Open Book"

        loaded = cache.load(identity)  # both metadata texts normalize to "Open Book" — the legacy entry loads
        assert loaded is not None
        assert loaded.addressing_text == "Open Book "

        healed = healer.heal(
            loaded,
            "element not found",
            fresh,
            "action",
            [],
            FakePage(),
            anchored_history(),
            SettleWindow(None, 0.5),
            memory,
        )

        assert healed.addressing_text == "Open Book"  # the current render's text, not the old entry's
        assert healed.addressing_text != loaded.addressing_text
        file_text = (tmp_path / identity.filename).read_text(encoding="utf-8")
        assert "STEP_TEXT = 'Open Book'" in file_text  # the digest filename is unchanged — same address

    def test_heal_fixable_category_regenerates_with_recommendation(self, tmp_path: Path) -> None:
        """The fixable verdict takes the rot path — the code is at fault, the intent stands."""
        provider = FakeProvider(
            [
                FailureClassification(
                    category="fixable",
                    explanation="the locator is ambiguous",
                    recommendation="use an unambiguous role locator",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)
        ambiguous_step = CachedStep(
            identity=fixture.failed_step.identity,
            addressing_text=fixture.failed_step.identity.normalized_text,
            code="old",
            created_at="2026-09-07",
        )
        window = SettleWindow(None, 0.5)
        history = anchored_history(code="old", error="strict mode violation: locator resolved to 2 elements")

        healed = fixture.healer.heal(
            ambiguous_step,
            "strict mode violation: locator resolved to 2 elements",
            prepared(),
            "action",
            [],
            FakePage(),
            history,
            window,
            fixture.memory,
        )

        assert healed is fixture.healed_step  # the regenerated one
        assert len(fixture.generator.calls) == 1
        call = fixture.generator.calls[0]
        assert call["attempt_history"] is history
        assert history[0].code == "old"  # record 0 anchors the old code
        assert history[0].outcome == OUTCOME_ORIGINAL
        assert call["recommendation"] == "use an unambiguous role locator"
        assert call["window"] is window  # the window of the current step execution, threaded through
        assert fixture.recorder.events == [
            ("on_healing_started", {"step_text": STEP_SENTENCE, "category": "fixable"}),
            ("on_healed", {"step_text": STEP_SENTENCE, "explanation": "the locator is ambiguous"}),
        ]
        assert provider.generate_step_code_call_count == 0  # the spy generator holds the request

    def test_heal_sends_prompt_and_step_context_to_classification(self, tmp_path: Path) -> None:
        provider = FakeProvider([FailureClassification(category="rot", explanation="e", recommendation="r")])
        fixture = HealerFixture(provider, tmp_path)

        fixture.healer.heal(
            fixture.failed_step,
            "element not found",
            prepared("Click the «Sign in» button"),
            "action",
            SCENARIO_RECORDS,
            FakePage(),
            anchored_history(),
            fixture.window,
            fixture.memory,
        )

        request = provider.classify_step_failure_calls[0]
        assert request["prompt"] == CLASSIFICATION_PROMPT
        assert request["step_text"] == "Click the «Sign in» button"  # the prepared instruction, not the template
        assert request["code"] == FAILED_CODE
        assert request["error"] == "element not found"
        assert request["snapshot"] == "- snapshot"
        assert request["screenshot"] is None  # send_screenshots defaults to False

    def test_heal_attaches_screenshot_when_enabled(self, tmp_path: Path) -> None:
        provider = FakeProvider([FailureClassification(category="rot", explanation="e", recommendation="r")])
        recorder = RecorderHook()
        reporter = StepReporter(hooks=[recorder])
        config = PrettyConfig(cache_root=str(tmp_path), send_screenshots=True)
        failed_step = CachedStep(
            identity=StepIdentity(cache_key="k", step_type="action", normalized_text="click submit"),
            addressing_text="click submit",
            code=FAILED_CODE,
            created_at="2026-09-07",
        )
        healer = StepHealer(
            config,
            provider,
            SpyGenerator(failed_step),
            SpyCache(),
            RunBudgets(3, 2),
            reporter,
        )

        healer.heal(
            failed_step,
            "err",
            prepared("click submit"),
            "action",
            [],
            FakePage(),
            [],
            SettleWindow(None, 0.5),
            StepMemory(),
        )

        assert provider.classify_step_failure_calls[0]["screenshot"] == b"png"

    def test_heal_product_defect_carries_full_verdict(self, tmp_path: Path) -> None:
        provider = FakeProvider(
            [
                FailureClassification(
                    category="product_defect",
                    explanation="expected the total 100, observed 90",
                    recommendation="file a bug",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)

        with pytest.raises(ProductDefectError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "text mismatch",
                prepared(),
                "action",
                SCENARIO_RECORDS,
                FakePage(),
                anchored_history(error="text mismatch"),
                fixture.window,
                fixture.memory,
            )

        rendered = str(excinfo.value)
        assert isinstance(excinfo.value.verdict, FailureVerdict)
        assert excinfo.value.verdict.recommendation == "file a bug"
        assert rendered.startswith("ProductDefectError: expected the total 100, observed 90")
        assert rendered.count("expected the total 100, observed 90") == 2  # message + verdict-render explanation
        assert "recommendation: file a bug" in rendered
        assert fixture.recorder.events == [
            ("on_healing_started", {"step_text": STEP_SENTENCE, "category": "product_defect"})
        ]
        assert provider.generate_step_code_call_count == 0  # a product defect is not regenerated
        assert fixture.generator.calls == []
        assert fixture.cache.save_calls == []  # cache untouched

    def test_heal_incurable_carries_verdict_and_skips_regeneration(self, tmp_path: Path) -> None:
        provider = FakeProvider(
            [
                FailureClassification(
                    category="incurable",
                    explanation="the step text no longer matches reality",
                    recommendation="reword the step",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step, "err", prepared(), "action", [], FakePage(), [], fixture.window, fixture.memory
            )

        rendered = str(excinfo.value)
        assert isinstance(excinfo.value, PrettyplayError)  # a single except at the suite boundary
        assert excinfo.value.reason == "the step text no longer matches reality"
        assert excinfo.value.code == FAILED_CODE  # the cached step code travels with the verdict
        assert excinfo.value.verdict.category == "incurable"
        assert excinfo.value.recommendation == "reword the step"  # from the verdict, not the fallback
        assert rendered.endswith("recommendation: reword the step")
        assert provider.generate_step_code_call_count == 0  # healing requests no regeneration
        assert fixture.generator.calls == []
        assert fixture.cache.save_calls == []

    def test_heal_rot_exhaustion_reuses_verdict_without_second_request(self, tmp_path: Path) -> None:
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=[TIMEOUT_CODE],
        )
        fixture = HealerFixture(provider, tmp_path, real_generator=True, limits=(1, 1))
        history = anchored_history()

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "element not found",
                prepared(),
                "action",
                [],
                TimeoutPage(),
                history,
                fixture.window,
                fixture.memory,
            )

        assert excinfo.value.verdict.category == "rot"  # the step 1 verdict, no second LLM request
        assert excinfo.value.reason.startswith("healing attempt budget exhausted")
        assert excinfo.value.error == "TimeoutError: waiting for the element timed out"  # the inner candidate
        assert excinfo.value.code == FAILED_CODE  # the cached step code, not the inner candidate
        assert isinstance(excinfo.value.__cause__, IncurableStepError)  # raise … from incurable
        assert provider.classify_step_failure_call_count == 1
        assert provider.generate_step_code_call_count == 1
        assert provider.generate_step_code_calls[0]["attempt_history"] == [history[0].render()]  # record 0 anchors
        assert len(history) == 2  # the failed attempt appended after record 0
        assert history[0].outcome == OUTCOME_ORIGINAL
        assert fixture.cache.save_calls == []  # no proven candidate — cache untouched

    def test_heal_exhaustion_rewrite_carries_entry_verdict_and_step_code(self, tmp_path: Path) -> None:
        """The rewrite of a scripted regeneration exhaustion keeps the entry verdict and code."""
        provider = FakeProvider(
            [
                FailureClassification(
                    category="fixable",
                    explanation="the locator is ambiguous",
                    recommendation="use an unambiguous role locator",
                )
            ]
        )
        identity = StepIdentity(cache_key="login-flow", step_type="action", normalized_text="click the sign in button")
        inner = IncurableStepError(STEP_SENTENCE, "healing attempt budget exhausted", "TimeoutError: boom")
        generator = SpyGenerator(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code="new", created_at="2026-09-08"
            ),
            failure=inner,
        )
        recorder = RecorderHook()
        reporter = StepReporter(hooks=[recorder])
        healer = StepHealer(
            PrettyConfig(cache_root=str(tmp_path)), provider, generator, SpyCache(), RunBudgets(3, 2), reporter
        )
        rotted_step = CachedStep(
            identity=identity, addressing_text=identity.normalized_text, code="old", created_at="2026-09-07"
        )

        with pytest.raises(IncurableStepError) as excinfo:
            healer.heal(
                rotted_step,
                "element not found",
                prepared(),
                "action",
                [],
                FakePage(),
                anchored_history(code="old"),
                SettleWindow(None, 0.5),
                StepMemory(),
            )

        assert excinfo.value.verdict is not None
        assert excinfo.value.verdict.category == "fixable"  # the entry verdict of this classification
        assert excinfo.value.reason == "healing attempt budget exhausted"  # the inner reason verbatim
        assert excinfo.value.error == "TimeoutError: boom"  # the inner candidate failure
        assert excinfo.value.code == "old"  # the cached step code, never the inner failed candidate
        assert excinfo.value.__cause__ is inner  # raise … from inner
        assert recorder.events == [
            ("on_healing_started", {"step_text": STEP_SENTENCE, "category": "fixable"})
        ]  # no on_healed — nothing healed
        assert provider.classify_step_failure_call_count == 1  # no second LLM request

    def test_healer_and_strict_error_fields_end_to_end(self, tmp_path: Path) -> None:
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="product_defect",
                    explanation="the total is wrong",
                    recommendation="file a bug",
                )
            ]
        )
        fixture = HealerFixture(provider, tmp_path)

        with pytest.raises(ProductDefectError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "TimeoutError: click timeout",
                prepared(),
                "action",
                [],
                FakePage(),
                [],
                fixture.window,
                fixture.memory,
            )

        assert excinfo.value.error == "TimeoutError: click timeout"  # the full underlying error
        assert "error: TimeoutError: click timeout" in str(excinfo.value)

        rot_provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=[TIMEOUT_CODE],
        )
        rot_fixture = HealerFixture(rot_provider, tmp_path, real_generator=True, limits=(1, 1))

        with pytest.raises(IncurableStepError) as rot:
            rot_fixture.healer.heal(
                rot_fixture.failed_step,
                "element not found",
                prepared(),
                "action",
                [],
                TimeoutPage(),
                anchored_history(),
                rot_fixture.window,
                rot_fixture.memory,
            )

        assert rot.value.verdict is not None
        assert rot.value.verdict.category == "rot"  # the outer verdict is the rot classification verdict
        assert rot.value.error == "TimeoutError: waiting for the element timed out"  # the inner last candidate

    def test_classification_prompt_documents_user_instructions_input(self) -> None:
        # the USER INSTRUCTIONS input line sits right after the SCREENSHOT input line
        screenshot_input = CLASSIFICATION_PROMPT.index("- SCREENSHOT: an image of the page, when attached")
        user_instructions_input = CLASSIFICATION_PROMPT.index(
            "- USER INSTRUCTIONS: the project's binding classification guidance, when configured — follow it; "
            "it never overrides the fixed answer format above"
        )
        answer_line = CLASSIFICATION_PROMPT.index("Answer with exactly one line")
        assert screenshot_input < user_instructions_input < answer_line

    def test_heal_classification_unavailable_is_infrastructure_failure(self, tmp_path: Path) -> None:
        provider = FakeProvider([LLMUnavailableError("anthropic down")])
        fixture = HealerFixture(provider, tmp_path)

        with pytest.raises(LLMUnavailableError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step, "err", prepared(), "action", [], FakePage(), [], fixture.window, fixture.memory
            )

        assert "anthropic" in str(excinfo.value)
        assert provider.classify_step_failure_call_count == 1
        assert fixture.generator.calls == []
        assert fixture.cache.save_calls == []

    def test_heal_regeneration_request_unavailable_is_infrastructure_failure(self, tmp_path: Path) -> None:
        """A provider outage of the regeneration request itself escapes the healing loop — never a terminal kind."""
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=[LLMUnavailableError("llm unavailable: openai request failed")],
        )
        fixture = HealerFixture(provider, tmp_path, real_generator=True)
        history = anchored_history()

        with pytest.raises(LLMUnavailableError):
            fixture.healer.heal(
                fixture.failed_step,
                "element not found",
                prepared(),
                "action",
                [],
                FakePage(),
                history,
                fixture.window,
                fixture.memory,
            )

        # the outage is not swallowed into an IncurableStepError budget exhaustion — no steering intercept bait
        assert provider.generate_step_code_call_count == 1  # the request that died — no retry
        assert len(history) == 1  # record 0 alone — no candidate ever executed
        assert fixture.cache.save_calls == []  # nothing cached

    def test_heal_failed_check_inside_regeneration_retries_with_fresh_error(self, tmp_path: Path) -> None:
        """A failed check inside the regeneration loop retries — no per-attempt classification."""
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=[CHECK_CODE, HEALED_CODE],
        )
        fixture = HealerFixture(provider, tmp_path, real_generator=True)
        page = RecoveringCheckPage()
        history = anchored_history()

        healed = fixture.healer.heal(
            fixture.failed_step,
            "element not found",
            prepared(),
            "action",
            [],
            page,
            history,
            fixture.window,
            fixture.memory,
        )

        assert healed.code == HEALED_CODE
        assert provider.generate_step_code_call_count == 2  # the failed check retried, never classified
        assert provider.classify_step_failure_call_count == 1  # the entry classification only
        retry_request = provider.generate_step_code_calls[1]
        assert retry_request["attempt_history"] == [history[0].render(), history[1].render()]  # the grown history
        assert history[1].error == "banner missing"  # the fresh failure description of the check
        assert retry_request["page_url"] == "https://example.com"  # the engine-driven request carries the page URL
        assert retry_request["recommendation"] == "refresh the cache"  # the entry diagnosis carries on
        assert page.clicks == ["click"]  # the healed candidate actually ran
        assert len(fixture.cache.save_calls) == 1  # only the proven healed code is stored

    def test_heal_failed_check_inside_regeneration_exhaustion_keeps_entry_verdict(self, tmp_path: Path) -> None:
        """Exhaustion after a failed check carries the entry verdict — the rewrite branch."""
        provider = FakeProvider(
            classifications=[
                FailureClassification(
                    category="rot",
                    explanation="the selector rotted",
                    recommendation="refresh the cache",
                )
            ],
            answers=[CHECK_CODE],
        )
        fixture = HealerFixture(provider, tmp_path, real_generator=True, limits=(3, 1))

        with pytest.raises(IncurableStepError) as excinfo:
            fixture.healer.heal(
                fixture.failed_step,
                "element not found",
                prepared(),
                "action",
                [],
                CheckFailingPage(),
                anchored_history(),
                fixture.window,
                fixture.memory,
            )

        assert excinfo.value.verdict is not None
        assert excinfo.value.verdict.category == "rot"  # the entry verdict, never a fresh one
        assert excinfo.value.reason.startswith("healing attempt budget exhausted")
        assert excinfo.value.error == "banner missing"  # the last candidate failure — the failed check
        assert excinfo.value.code == FAILED_CODE  # the cached step code
        assert isinstance(excinfo.value.__cause__, IncurableStepError)  # raise … from incurable
        assert provider.classify_step_failure_call_count == 1  # no second LLM request
        assert provider.generate_step_code_call_count == 1
        assert fixture.cache.save_calls == []


class TestEngineCellFacade:
    """The engine cell facade is complete after the healer joins it."""

    def test_engine_facade_reexports_all_entities(self) -> None:
        from prettyplay import engine  # noqa: PLC0415 — cell facade check

        assert sorted(engine.__all__) == [
            "StepAttempt",
            "StepGenerator",
            "StepHealer",
            "check_step_code",
            "check_step_compliance",
            "classify_step_failure",
            "format_step_error",
            "resolve_dynamics",
            "run_step_code",
        ]


def test_real_cache_spy_not_needed_for_healer(tmp_path: Path) -> None:
    """The healer composes over the real cache cell unchanged: a smoke wiring check."""
    recorder = RecorderHook()
    reporter = StepReporter(hooks=[recorder])
    config = PrettyConfig(cache_root=str(tmp_path))
    cache = StepCache(config, None, reporter)
    failed_step = CachedStep(
        identity=StepIdentity(cache_key="k", step_type="action", normalized_text="click submit"),
        addressing_text="click submit",
        code=FAILED_CODE,
        created_at="2026-09-07",
    )
    provider = FakeProvider([FailureClassification(category="rot", explanation="e", recommendation="r")])
    healer = StepHealer(config, provider, SpyGenerator(failed_step), cache, RunBudgets(3, 2), reporter)
    history = anchored_history()

    healed = healer.heal(
        failed_step,
        "err",
        prepared("click submit"),
        "action",
        [],
        FakePage(),
        history,
        SettleWindow(None, 0.5),
        StepMemory(),
    )

    assert healed.code == FAILED_CODE  # the generator stub returned the same object
    assert healer._generator.calls[0]["attempt_history"] is history  # regenerate actually requested, threaded
    assert cache.load(failed_step.identity) is None  # cache not written directly by the healer
