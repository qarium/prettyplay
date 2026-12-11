"""Tests for the PrettyPlay scenario object of the prettyplay root cell."""

import contextlib
import inspect
import logging
import threading
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import prettyplay
import pytest
from playwright.sync_api import Error
from prettyplay import BrowserConfig, PrettyPlay
from prettyplay.cache import CachedStep, StepCache, StepIdentity, normalize_step_text
from prettyplay.config import PrettyConfig, SiteConfig
from prettyplay.driver import PageFacade
from prettyplay.driver.session import PlaywrightWorker
from prettyplay.engine.groups import GroupRecovery
from prettyplay.engine.renderer import DynamicBinding
from prettyplay.engine.steering import StepSteering
from prettyplay.executor import StepExecutor
from prettyplay.failures import (
    ComplianceVerdictError,
    FailureVerdict,
    IncurableStepError,
    LLMUnavailableError,
    PrettyplayError,
)
from prettyplay.groups import StepGroup
from prettyplay.llm import ComplianceFinding, FailureClassification, LLMProvider
from prettyplay.reporting import StepHooks, StepReporter

CACHE_KEY = "k"
STEP_TEXT = "шаг"
CACHED_CODE = "def step(page) -> None:\n    page.goto('https://example.com')\n"


class FakePage:
    """Fake page boundary in the handle shape: ``run``/``aria_snapshot``/``screenshot``/``close``.

    The fake doubles as the handle and the raw page it hands out — the run
    primitive executes the action against the fake itself, so the cached step
    code drives the ``goto`` surface directly. Records navigation, snapshots,
    screenshots and how many times it was closed.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.close_count = 0
        self.screenshot_count = 0

    def goto(self, url: str) -> None:
        self.calls.append(("goto", url))

    def run(self, action: Callable[[object], object]) -> object:
        """The run primitive: executes the action against the fake itself, as a hand-built handle does."""
        return action(self)

    def aria_snapshot(self) -> str:
        self.calls.append(("aria_snapshot",))
        return "- snapshot"

    def close(self) -> None:
        self.close_count += 1

    def screenshot(self) -> bytes:
        self.screenshot_count += 1
        return b"png-bytes"

    @property
    def closed(self) -> bool:
        """Whether the page context was closed at least once."""
        return self.close_count > 0


class FakeIsolatedContext:
    """Fake isolated browser context behind a worker-backed handle; records ``close``."""

    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


class WorkerRecordingRawPage:
    """Fake genuine page of a worker-backed handle: ``goto`` records the thread it ran on."""

    def __init__(self) -> None:
        self.context = FakeIsolatedContext()
        self.goto_threads: list[int] = []

    def goto(self, url: str) -> None:
        self.goto_threads.append(threading.get_ident())


class RecordingProvider(LLMProvider):
    """Stub LLM boundary recording generation requests; any call fails the acceptance run."""

    def __init__(self) -> None:
        self.generate_calls = 0

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        previous_steps: list[str],
        group_prompt: str | None,
        inputs: dict[str, str] | None,
        declarations: list[str] | None,
        dynamics: list[DynamicBinding] | None,
        snapshot: str,
        structure: str,
        page_url: str | None,
        screenshot: bytes | None,
        skill: str,
        attempt_history: list[str],
        recommendation: str | None,
        guidance: str | None,
    ) -> str:
        self.generate_calls += 1
        raise AssertionError("provider must not be called: the cached step runs without a generation request")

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
        raise AssertionError("provider must not be called: the cached step runs without classification")


#: the scripted hard failure of the compliance gate — the strict-parse message shape
GATE_FAILURE_MESSAGE = (
    "compliance verdict unparsable — expected a JSON list of findings with "
    "instruction, priority high|medium|low, explanation and dimension instruction|adequacy; "
    "received fragment: not json at all"
)


class GateHardFailingProvider(LLMProvider):
    """Fake provider: green generation answers; every compliance verdict request fails hard."""

    def __init__(self, outage: Exception | None = None) -> None:
        self.generate_calls: list[dict[str, object]] = []
        self.compliance_calls: list[dict[str, object]] = []
        self._outage = outage if outage is not None else ComplianceVerdictError(GATE_FAILURE_MESSAGE)

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        previous_steps: list[str],
        group_prompt: str | None,
        inputs: dict[str, str] | None,
        declarations: list[str] | None,
        dynamics: list[DynamicBinding] | None,
        snapshot: str,
        structure: str,
        page_url: str | None,
        screenshot: bytes | None,
        skill: str,
        attempt_history: list[str],
        recommendation: str | None,
        guidance: str | None,
    ) -> str:
        self.generate_calls.append(
            {
                "prompt": prompt,
                "user_instructions": user_instructions,
                "instruction": instruction,
                "step_type": step_type,
                "previous_steps": previous_steps,
                "inputs": inputs,
                "declarations": declarations,
                "snapshot": snapshot,
                "page_url": page_url,
                "screenshot": screenshot,
                "skill": skill,
                "attempt_history": attempt_history,
                "recommendation": recommendation,
                "guidance": guidance,
            }
        )
        return CACHED_CODE  # a candidate that executes green on the fake page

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
        raise AssertionError("provider must not be called: the gate hard failure precedes any classification")

    def check_instruction_compliance(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        inputs: dict[str, str],
        declarations: list[str],
        dynamics: list[DynamicBinding] | None,
        code: str,
        attempt_history: list[str],
        structure: str = "",
    ) -> list[ComplianceFinding]:
        self.compliance_calls.append(
            {
                "prompt": prompt,
                "user_instructions": user_instructions,
                "instruction": instruction,
                "step_type": step_type,
                "inputs": inputs,
                "declarations": declarations,
                "code": code,
                "attempt_history": attempt_history,
            }
        )
        raise self._outage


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


class GroupRecorderHook(StepHooks):
    """Hook recording the group lifecycle events into a shared ``events`` list for assertions."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, str]]] = []

    def on_group_started(self, group_prompt: str) -> None:
        self.events.append(("on_group_started", {"group_prompt": group_prompt}))

    def on_group_passed(self, group_prompt: str) -> None:
        self.events.append(("on_group_passed", {"group_prompt": group_prompt}))

    def on_group_failed(self, group_prompt: str) -> None:
        self.events.append(("on_group_failed", {"group_prompt": group_prompt}))

    def on_group_finished(self, group_prompt: str) -> None:
        self.events.append(("on_group_finished", {"group_prompt": group_prompt}))


class CycleRecorderHook(StepHooks):
    """Hook recording the closing events of the step cycle: failed, verdict, finished."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, str]]] = []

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


@contextlib.contextmanager
def scenario_on_tmp_cache(tmp_path: Path) -> Iterator[None]:
    """Point the scenario layer at a tmp cache root, bypassing the real pyproject of the repo."""
    with mock.patch("prettyplay.scenario.load_config", return_value=PrettyConfig(cache_root=str(tmp_path))):
        yield


def seed_cache(
    tmp_path: Path,
    cache_key: str = CACHE_KEY,
    step_text: str = STEP_TEXT,
    step_type: str = "action",
) -> None:
    """Pre-write a working cached step, so tests run the cache-hit path without the LLM."""
    identity = StepIdentity(cache_key=cache_key, step_type=step_type, normalized_text=normalize_step_text(step_text))
    StepCache(PrettyConfig(cache_root=str(tmp_path)), None, StepReporter(hooks=[])).save(
        CachedStep(
            identity=identity, addressing_text=identity.normalized_text, code=CACHED_CODE, created_at="2026-09-08"
        )
    )


def write_untouched_step(cache_root: Path, cache_key: str, sentence: str = "open the login page") -> str:
    """Hand-write one untouched step file of the key through a foreign store; return its filename.

    The file carries valid metadata under its digest name but no step of the
    test object ever loads or saves it — the shape the close-time sweep
    deletes when the cleanup switch is on.
    """
    identity = StepIdentity(cache_key=cache_key, step_type="action", normalized_text=normalize_step_text(sentence))
    StepCache(PrettyConfig(cache_root=str(cache_root)), None, StepReporter(hooks=[])).save(
        CachedStep(
            identity=identity,
            addressing_text=identity.normalized_text,
            code="def step(page) -> None:\n    pass\n",
            created_at="2026-10-11",
        )
    )

    return identity.filename


@contextlib.contextmanager
def scenario_with_differing_instructions(
    tmp_path: Path,
    page: FakePage,
    provider: LLMProvider,
) -> Iterator[PrettyPlay]:
    """Build one PrettyPlay whose instructions differ from whatever generated the cached code.

    The effective config carries a tmp cache root and a non-empty
    ``generation_prompt`` passed through the ``config`` parameter; the provider
    factory and the page are patched on the runtime of this one test, per the
    established integration style of the suite.
    """
    config = PrettyConfig(cache_root=str(tmp_path), generation_prompt="new instructions")
    with (
        mock.patch("prettyplay.scenario.load_config", return_value=config),
        mock.patch("prettyplay.runtime.create_provider", return_value=provider),
    ):
        test = PrettyPlay(CACHE_KEY, config=config)
        with mock.patch.object(test._runtime, "open_page", return_value=page):
            yield test


class TestPrettyPlayContract:
    """Contract tests: facade import, constructor, surface and the context-manager protocol."""

    def test_pretty_play_is_importable_from_facade(self) -> None:
        assert isinstance(PrettyPlay, type)

    def test_facade_reexports_browser_config(self) -> None:
        assert BrowserConfig is prettyplay.config.models.BrowserConfig
        assert "BrowserConfig" in prettyplay.__all__

    def test_facade_reexports_site_config(self) -> None:
        assert prettyplay.SiteConfig is SiteConfig
        assert "SiteConfig" in prettyplay.__all__

    def test_facade_reexports_step_hooks(self) -> None:
        assert prettyplay.StepHooks is StepHooks
        assert "StepHooks" in prettyplay.__all__

    def test_constructor_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(PrettyPlay.__init__).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == ["cache_key", "cache_path", "cleanup", "hooks", "config"]
        assert parameters[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD  # cache_key stays positional
        assert parameters[1].default is None
        assert parameters[2].default is True
        assert parameters[2].kind is inspect.Parameter.KEYWORD_ONLY  # cleanup — keyword-only, default True
        assert parameters[3].default is None
        assert parameters[3].kind is inspect.Parameter.KEYWORD_ONLY  # hooks — keyword-only
        assert parameters[4].default is None
        assert parameters[4].kind is inspect.Parameter.KEYWORD_ONLY  # config — keyword-only, as before

    def test_constructor_accepts_cleanup_false(self, tmp_path: Path) -> None:
        """The keyword-only cleanup switch constructs both ways; close stays declared on the surface."""
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, cleanup=False)

        assert test._cleanup is False  # the persistence mode of the committed-cache workflow

    def test_surface_matches_contract(self) -> None:
        assert isinstance(PrettyPlay.cache_key, property)
        assert isinstance(PrettyPlay.site_base_url, property)

        for name in (
            "step",
            "expect",
            "group",
            "run_on_page",
            "get_screenshot",
            "save_screenshot",
            "add_hooks",
            "close",
            "__enter__",
            "__exit__",
        ):
            assert callable(getattr(PrettyPlay, name)), name

    def test_step_method_signatures_match_contract(self) -> None:
        for method in (PrettyPlay.step, PrettyPlay.expect):
            parameters = list(inspect.signature(method).parameters.values())[1:]

            assert [parameter.name for parameter in parameters] == ["text", "tries", "delay", "vars", "_scope"]
            assert parameters[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD  # text stays positional
            for parameter in parameters[1:]:  # tries/delay/vars/_scope — keyword-only, None defaults
                assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
                assert parameter.default is None
            assert parameters[3].annotation == "dict[str, object] | None"  # vars — values of any type

    def test_group_method_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(PrettyPlay.group).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == ["prompt", "speed", "delay", "_scope"]
        assert parameters[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD  # prompt stays positional
        for parameter in parameters[1:]:  # speed/delay/_scope — keyword-only, None defaults
            assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
            assert parameter.default is None

    def test_run_on_page_signature_matches_contract(self) -> None:
        assert list(inspect.signature(PrettyPlay.run_on_page).parameters) == ["self", "action"]

    def test_run_on_page_sits_between_expect_and_get_screenshot(self) -> None:
        names = list(PrettyPlay.__dict__)

        assert names.index("expect") < names.index("run_on_page") < names.index("get_screenshot")

    def test_add_hooks_and_close_signatures_match_contract(self) -> None:
        assert list(inspect.signature(PrettyPlay.add_hooks).parameters) == ["self", "hooks"]
        assert list(inspect.signature(PrettyPlay.close).parameters) == ["self"]

    def test_screenshot_method_signatures_match_contract(self) -> None:
        assert list(inspect.signature(PrettyPlay.get_screenshot).parameters) == ["self"]
        assert list(inspect.signature(PrettyPlay.save_screenshot).parameters) == ["self", "filepath"]

    def test_constructor_composes_step_steering(self, tmp_path: Path) -> None:
        """The constructor threads a composed StepSteering into the executor."""
        config = PrettyConfig(interactive=True, cache_root=str(tmp_path))

        with mock.patch("prettyplay.scenario.load_config", return_value=config):
            test = PrettyPlay(CACHE_KEY, config=config)

        assert isinstance(test._executor._steering, StepSteering)


class TestStepGroupContract:
    """Contract tests: the StepGroup facade entity — import, constructor, surface, signatures."""

    def test_step_group_is_importable_from_facade(self) -> None:
        assert isinstance(StepGroup, type)
        assert prettyplay.StepGroup is StepGroup
        assert "StepGroup" in prettyplay.__all__

    def test_step_group_constructor_signature_matches_contract(self) -> None:
        parameters = list(inspect.signature(StepGroup.__init__).parameters.values())[1:]

        assert [parameter.name for parameter in parameters] == [
            "prompt",
            "speed",
            "delay",
            "scope",
            "executor",
            "reporter",
        ]
        assert all(parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for parameter in parameters)

    def test_step_group_surface_matches_contract(self) -> None:
        assert isinstance(StepGroup.prompt, property)
        assert isinstance(StepGroup.scope, property)
        assert isinstance(StepGroup.traces, property)

        for name in ("step", "expect", "__enter__", "__exit__"):
            assert callable(getattr(StepGroup, name)), name

    def test_step_group_step_and_expect_signatures_match_contract(self) -> None:
        for method in (StepGroup.step, StepGroup.expect):
            parameters = list(inspect.signature(method).parameters.values())[1:]

            assert [parameter.name for parameter in parameters] == ["text", "tries", "delay", "vars", "_scope"]
            assert parameters[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD  # text stays positional
            for parameter in parameters[1:]:  # tries/delay/vars/_scope — keyword-only, None defaults
                assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
                assert parameter.default is None
            assert parameters[3].annotation == "dict[str, object] | None"  # vars — values of any type


class TestPrettyPlayLogic:
    """Logic tests: page lifecycle, laziness, hooks registration and error pass-through."""

    def test_step_and_expect_delegate_step_types(self, tmp_path: Path) -> None:
        seed_cache(tmp_path, step_type="action")
        seed_cache(tmp_path, step_type="assertion")
        page = FakePage()
        hook = RecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.add_hooks(hook)
                test.step(STEP_TEXT)
                test.expect(STEP_TEXT)
                test.close()

        assert ("on_step_started", {"step_text": STEP_TEXT, "step_type": "action"}) in hook.events
        assert ("on_step_passed", {"step_text": STEP_TEXT, "step_type": "assertion"}) in hook.events
        assert not [payload for event, payload in hook.events if event == "on_step_failed"]

    def test_constructor_hooks_seed_the_reporter(self, tmp_path: Path) -> None:
        """The keyword-only hooks parameter seeds the reporter — no add_hooks needed."""
        seed_cache(tmp_path)
        page = FakePage()
        hook = RecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)
                test.close()

        assert ("on_step_started", {"step_text": STEP_TEXT, "step_type": "action"}) in hook.events
        assert ("on_step_passed", {"step_text": STEP_TEXT, "step_type": "action"}) in hook.events

        with scenario_on_tmp_cache(tmp_path):
            silent = PrettyPlay(CACHE_KEY, hooks=None)  # None — an empty hooks list, steps still run

            with mock.patch.object(silent._runtime, "open_page", return_value=page):
                silent.step(STEP_TEXT)
                silent.close()

    def test_scenario_site_base_url_property(self, tmp_path: Path) -> None:
        """The property returns the verbatim site.base_url of the effective config; empty string when unset."""
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay("k", config=PrettyConfig(site=SiteConfig(base_url="https://staging.example.com")))

            assert test.site_base_url == "https://staging.example.com"
            assert PrettyPlay("k2", config=PrettyConfig()).site_base_url == ""

    def test_scenario_builds_own_runtime_per_test(self, tmp_path: Path) -> None:
        """ADR-1 core acceptance: two tests hold two runtimes with two registries, no singleton."""
        with mock.patch(
            "prettyplay.scenario.load_config", return_value=PrettyConfig(model="gpt-5")
        ) as load_config_mock:
            t1 = PrettyPlay("k1")
            t2 = PrettyPlay("k2")

            assert t1._runtime is not t2._runtime
            assert t1._runtime.budgets is not t2._runtime.budgets
            assert load_config_mock.call_args_list == [mock.call(), mock.call()]

    def test_scenario_takes_passed_config_verbatim(
        self, tmp_path: Path, write_pyproject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The ``config`` parameter is the complete effective config: the pyproject layer never back-fills it."""
        for name in (
            "PRETTYPLAY_MODEL",
            "PRETTYPLAY_BROWSER_NAME",
            "PRETTYPLAY_BROWSER_SCREEN",
            "PRETTYPLAY_BROWSER_HEADLESS",
            "PRETTYPLAY_BROWSER_ENDPOINT",
            "PRETTYPLAY_STRICT",
            "PRETTYPLAY_CLASSIFICATION_PROMPT",
            "PRETTYPLAY_CACHE_ROOT",
            "PRETTYPLAY_GENERATION_PROMPT",
        ):
            monkeypatch.delenv(name, raising=False)

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            '[tool.prettyplay]\nmodel = "gpt-4o"\ngeneration_prompt = "file instructions"\n'
            '\n[tool.prettyplay.browser]\nname = "firefox"\n',
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)  # a pyproject with a [tool.prettyplay] section sits right here

        test = PrettyPlay(CACHE_KEY, config=PrettyConfig(generation_prompt="per-test instructions"))

        effective = test._runtime.config
        assert effective.generation_prompt == "per-test instructions"  # the passed value survives verbatim
        assert effective.model == ""  # unset fields stay at model defaults — the file never back-fills
        assert effective.browser.name == "chromium"
        assert effective.cache_root == str(tmp_path / ".prettyplay" / "cache")  # the empty default resolves

    def test_scenario_constructs_with_config_without_any_pyproject(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: a passed config needs no pyproject.toml upward — no FileNotFoundError."""
        monkeypatch.chdir(tmp_path)  # tmp_path: no pyproject.toml here or upward

        test = PrettyPlay(CACHE_KEY, config=PrettyConfig(cache_root=str(tmp_path)))

        assert test._runtime.config.cache_root == str(tmp_path)

    def test_scenario_ignores_env_overrides_for_passed_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The PRETTYPLAY_* environment never mutates a config passed programmatically."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("PRETTYPLAY_MODEL", "env-model")
        monkeypatch.setenv("PRETTYPLAY_STRICT", "true")

        test = PrettyPlay(CACHE_KEY, config=PrettyConfig(model="claude-sonnet-4-5", cache_root=str(tmp_path)))

        assert test._runtime.config.model == "claude-sonnet-4-5"
        assert test._runtime.config.strict is False

    def test_default_cache_root_anchors_at_run_cwd_below_pyproject(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Launched from a directory below the pyproject, the cache roots at the run's directory."""
        for name in ("PRETTYPLAY_CACHE_ROOT", "PRETTYPLAY_MODEL"):
            monkeypatch.delenv(name, raising=False)

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text('[tool.prettyplay]\nmodel = "gpt-4o"\n', encoding="utf-8")
        run_dir = tmp_path / "example"
        run_dir.mkdir()
        monkeypatch.chdir(run_dir)  # the suite runs below the pyproject, as from example/

        test = PrettyPlay(CACHE_KEY)

        assert test._runtime.config.model == "gpt-4o"  # settings still load from the pyproject above
        assert test._runtime.config.cache_root == str(run_dir / ".prettyplay" / "cache")

    def test_pretty_test_wires_config_and_provider_into_executor(self, tmp_path: Path) -> None:
        """The runtime config and the runtime provider reach the executor; no browser launched."""
        config = PrettyConfig(
            cache_root=str(tmp_path),
            strict=True,
            browser=BrowserConfig(screen="fullscreen", headless=False),
        )

        with mock.patch("prettyplay.scenario.load_config", return_value=config):
            test = PrettyPlay(CACHE_KEY)

        executor = test._executor
        assert executor._config is test._runtime.config  # the wired executor reads the runtime settings
        assert executor._config.strict is True
        assert executor._config.browser.screen == "fullscreen"
        assert executor._config.browser.headless is False
        assert executor._provider is test._runtime.provider  # the runtime provider instance, lazily built
        assert test._runtime._driver is None  # construction stays browser-free

    def test_prettyplay_composes_steering_and_threads_it_into_the_executor(self, tmp_path: Path) -> None:
        """StepSteering is composed from the runtime config, provider, cache and reporter, then threaded in."""
        config = PrettyConfig(interactive=True, cache_root=str(tmp_path))

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=config),
            mock.patch("prettyplay.scenario.StepExecutor", wraps=StepExecutor) as executor_spy,
        ):
            test = PrettyPlay(CACHE_KEY, config=config)

        steering = test._executor._steering
        assert isinstance(steering, StepSteering)
        assert isinstance(test._executor, StepExecutor)  # the spy delegates to the real constructor
        assert executor_spy.call_args.args[4] is steering  # contract position: after the healer, before the budgets
        assert steering._config is test._runtime.config  # the same runtime settings the engines read
        assert steering._provider is test._runtime.provider  # one provider object per test
        assert steering._cache is test._cache  # one write-back store per test
        assert steering._reporter is test._healer._reporter  # one visibility point per test
        assert test._runtime._driver is None  # construction stays browser-free

    def test_prettyplay_composes_recovery_and_threads_it_into_the_executor(self, tmp_path: Path) -> None:
        """GroupRecovery is composed from the runtime collaborators, then threaded into the executor."""
        config = PrettyConfig(cache_root=str(tmp_path))

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=config),
            mock.patch("prettyplay.scenario.StepExecutor", wraps=StepExecutor) as executor_spy,
        ):
            test = PrettyPlay(CACHE_KEY, config=config)

        recovery = test._executor._recovery
        assert isinstance(recovery, GroupRecovery)
        assert isinstance(test._executor, StepExecutor)  # the spy delegates to the real constructor
        assert executor_spy.call_args.args[5] is recovery  # contract position: after steering, before the budgets
        assert recovery._config is test._runtime.config  # the same runtime settings the engines read
        assert recovery._provider is test._runtime.provider  # one provider object per test
        assert recovery._generator is test._generator  # the row regenerates through the test's own engine
        assert recovery._cache is test._cache  # one write-back store per test
        assert recovery._budgets is test._runtime.budgets  # the cycle cap and the per-cycle refresh
        assert recovery._reporter is test._reporter  # one visibility point per test
        assert test._runtime._driver is None  # construction stays browser-free

    def test_scenario_close_stops_page_and_runtime(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            runtime = test._runtime
            driver_mock = mock.Mock(name="driver")
            runtime._driver = driver_mock  # a started driver: the test close must stop it

            with mock.patch.object(runtime, "open_page", return_value=page) as open_page_mock:
                test.step(STEP_TEXT)
                open_page_mock.assert_called_once()

                test.close()
                test.close()  # idempotent: neither the page nor the driver closes twice

        assert page.close_count == 1
        driver_mock.close.assert_called_once()  # plan: «the driver close recorded once»
        assert runtime._driver is None  # stopped session no longer held by the runtime

    def test_scenario_close_stops_runtime_when_page_close_fails(self, tmp_path: Path) -> None:
        """A failing page close (a crashed browser) never keeps the runtime alive."""
        seed_cache(tmp_path)

        class CrashingPage(FakePage):
            def close(self) -> None:
                self.close_count += 1
                raise RuntimeError("page close failed")

        page = CrashingPage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            runtime = test._runtime
            driver_mock = mock.Mock(name="driver")
            runtime._driver = driver_mock

            with mock.patch.object(runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)

                with pytest.raises(RuntimeError, match="page close failed"):
                    test.close()

                driver_mock.close.assert_called_once()  # runtime stopped even though the page close failed
                test.close()  # failed page close is not retried

        assert page.close_count == 1
        assert test._page is None

    def test_scenario_close_before_first_step_is_safe(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)

        with scenario_on_tmp_cache(tmp_path):
            # cleanup=False: nothing executed yet, so the default close-time sweep would
            # delete the seeded (untouched) file and turn the post-close step into a miss
            test = PrettyPlay(CACHE_KEY, cleanup=False)
            test.close()  # nothing started — close does not raise

            with mock.patch.object(test._runtime, "open_page", return_value=FakePage()) as open_page_mock:
                test.step(STEP_TEXT)  # page still opens lazily after close

                open_page_mock.assert_called_once()

    def test_context_manager_closes_page_and_test(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        pages: list[FakePage] = []

        def fresh_page() -> FakePage:
            page = FakePage()
            pages.append(page)
            return page

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", side_effect=fresh_page):
                with test as running:
                    running.step(STEP_TEXT)

                assert len(pages) == 1
                assert pages[0].closed is True

            with PrettyPlay(CACHE_KEY):
                pass

        assert len(pages) == 1  # page two opens on the first step, not on construction

    def test_construction_is_lazy_and_returns_cache_key(self, tmp_path: Path) -> None:
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            assert test.cache_key == CACHE_KEY
            assert test._page is None  # page opens lazily on the first step
            assert test._runtime._driver is None  # browser not started on construction

        assert isinstance(test._runtime._provider, object)  # provider is cheap: a client without a key

    def test_cache_path_participates_in_addressing(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        checkout_code = "def step(page) -> None:\n    page.goto('https://checkout.example.com')\n"
        identity = StepIdentity(cache_key=CACHE_KEY, step_type="action", normalized_text=normalize_step_text(STEP_TEXT))
        StepCache(PrettyConfig(cache_root=str(tmp_path)), "checkout", StepReporter(hooks=[])).save(
            CachedStep(
                identity=identity, addressing_text=identity.normalized_text, code=checkout_code, created_at="2026-09-08"
            )
        )
        shared = StepCache(PrettyConfig(cache_root=str(tmp_path)), None, StepReporter(hooks=[]))
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, cache_path="checkout")

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)
                test.close()

            # the same identity triple resolves to different addresses: the subdirectory
            # step runs, and neither store sees the copy of the other
        assert page.calls == [("goto", "https://checkout.example.com")]
        assert shared.load(identity) is not None
        assert test._cache.load(identity).code.rstrip("\n") == checkout_code.rstrip("\n")
        assert shared.load(identity).code != test._cache.load(identity).code

    def test_exit_closes_page_and_never_suppresses(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()

        def failing_scenario() -> None:
            """Open the page through a step, then fail the scenario block."""
            with scenario_on_tmp_cache(tmp_path), PrettyPlay(CACHE_KEY) as test:
                with mock.patch.object(test._runtime, "open_page", return_value=page):
                    test.step(STEP_TEXT)
                raise RuntimeError("scenario failure")

        with pytest.raises(RuntimeError, match="scenario failure"):
            failing_scenario()

        assert page.closed is True

    def test_close_twice_is_noop(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)
                test.close()
                test.close()

        assert page.close_count == 1

    def test_expect_folds_traceback_to_boundary(self, tmp_path: Path) -> None:
        page = FakePage()
        error = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))

        def engine_depth_two() -> None:
            """Innermost library frame: raise through two nested helpers."""

            def engine_depth_one() -> None:
                raise error

            engine_depth_one()

        class FailingExecutor:
            """Stub executor raising through nested frames, simulating engine depth."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                engine_depth_two()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = FailingExecutor()  # step-loop stub

                with pytest.raises(IncurableStepError) as excinfo:
                    test.expect("s")

        frames = [entry.filename for entry in traceback.extract_tb(excinfo.value.__traceback__)]
        assert frames[-1].endswith("scenario.py")  # inner frame — the library boundary
        assert not any(f.endswith(("generator.py", "healer.py", "executor.py")) for f in frames)

    def test_folded_error_keeps_identity_and_context(self, tmp_path: Path) -> None:
        page = FakePage()
        error = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))

        class FailingExecutor:
            """Stub executor raising the scripted terminal error."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                raise error

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = FailingExecutor()  # step-loop stub

                with pytest.raises(IncurableStepError) as excinfo:
                    test.step("s")

        assert excinfo.value is error  # same object — never a copy
        assert excinfo.value.__context__ is None  # re-raise does not nest context

    def test_folded_error_folds_chained_tracebacks(self, tmp_path: Path) -> None:
        """The context/cause chains survive for debugging, their internal frames do not."""
        page = FakePage()
        terminal = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))
        original = TimeoutError("waiting for the element timed out")
        inner = IncurableStepError("s", "inner reason", "", verdict=FailureVerdict("rot", "e2", "r2"))

        class ChainingExecutor:
            """Stub executor raising the terminal error from an except handler."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                try:
                    raise original
                except TimeoutError:
                    # how the healer raises from the executor's except handler: context + cause
                    raise terminal from inner

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = ChainingExecutor()  # step-loop stub

                with pytest.raises(IncurableStepError) as excinfo:
                    test.step("s")

        assert excinfo.value is terminal
        assert excinfo.value.__context__ is original  # chain preserved for debugging
        assert excinfo.value.__cause__ is inner
        assert original.__traceback__ is None  # chained frames collapsed — the runner won't show them
        assert inner.__traceback__ is None

    def test_folded_chain_trims_chained_aria_snapshot_messages(self, tmp_path: Path) -> None:
        """Chained raw step exceptions keep their identity but lose the page-state section."""
        page = FakePage()
        terminal = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))
        original = AssertionError("Actual value: hidden\n\nAria snapshot:\n- navigation:\n  - alert")
        inner = TimeoutError("wait_for_selector: timeout 3000ms exceeded\nAria snapshot:\n- banner:\n  - img")

        class ChainingExecutor:
            """Stub executor raising the terminal error from an except handler."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                try:
                    raise original
                except AssertionError:
                    # how the engine raises from the executor's except handler: context + cause
                    raise terminal from inner

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = ChainingExecutor()  # step-loop stub

                with pytest.raises(IncurableStepError) as excinfo:
                    test.step("s")

        assert excinfo.value is terminal
        assert excinfo.value.__context__ is original  # the chain itself survives the trim
        assert excinfo.value.__cause__ is inner
        assert str(original) == "Actual value: hidden"  # the page-state tail is gone
        assert str(inner) == "wait_for_selector: timeout 3000ms exceeded"

    def test_folded_chain_leaves_non_string_argument_shapes_untouched(self, tmp_path: Path) -> None:
        """A chained exception with structured or no arguments never rewrites them."""
        page = FakePage()
        terminal = IncurableStepError("s", "r", "", verdict=FailureVerdict("incurable", "e", "rec"))
        structured = ValueError("code", 42)
        bare = AssertionError()

        class ChainingExecutor:
            """Stub executor raising the terminal error over structured-argument causes."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                try:
                    raise structured
                except ValueError:
                    raise terminal from bare

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = ChainingExecutor()  # step-loop stub

                with pytest.raises(IncurableStepError) as excinfo:
                    test.step("s")

        assert excinfo.value.__context__ is structured
        assert excinfo.value.__cause__ is bare
        assert structured.args == ("code", 42)  # two arguments — not a message rewrite target
        assert bare.args == ()  # message-less check stays message-less

    def test_non_library_exception_passes_through_untouched(self, tmp_path: Path) -> None:
        page = FakePage()

        class FailingExecutor:
            """Stub executor raising a non-library exception."""

            cache_key = CACHE_KEY

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page_: FakePage,
                group=None,
                tries=None,
                delay=None,
                vars=None,
                scope=None,
            ) -> None:
                raise RuntimeError("hook bug")

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test._executor = FailingExecutor()  # step-loop stub

                with pytest.raises(RuntimeError) as excinfo:
                    test.step("s")

        frames = [entry.filename for entry in traceback.extract_tb(excinfo.value.__traceback__)]
        assert any(f.endswith("test_scenario.py") for f in frames)  # frames not collapsed
        assert frames[-1].endswith("test_scenario.py")

    def test_get_and_save_screenshot(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()
        (tmp_path / "artifacts").mkdir()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)

                assert test.get_screenshot() == b"png-bytes"
                test.save_screenshot(str(tmp_path / "artifacts" / "home.png"))

        assert (tmp_path / "artifacts" / "home.png").read_bytes() == b"png-bytes"

    def test_screenshot_before_first_step_raises_library_failure(self, tmp_path: Path) -> None:
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page") as open_page_mock:
                with pytest.raises(PrettyplayError) as excinfo:
                    test.get_screenshot()
                assert "run a step first" in str(excinfo.value)

                with pytest.raises(PrettyplayError):
                    test.save_screenshot("x.png")

        open_page_mock.assert_not_called()

    def test_save_screenshot_write_failure_wraps_oserror(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()
        filepath = tmp_path / "missing-dir" / "x.png"

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)

                with pytest.raises(PrettyplayError) as excinfo:
                    test.save_screenshot(str(filepath))

        assert isinstance(excinfo.value.__cause__, OSError)
        assert str(excinfo.value).startswith("cannot write the screenshot to")
        assert not filepath.exists()  # nothing created silently

    def test_scenario_close_then_screenshot_raises(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step(STEP_TEXT)
                test.close()

                with pytest.raises(PrettyplayError):
                    test.get_screenshot()

    def test_run_on_page_delegates_to_the_run_primitive(self, tmp_path: Path) -> None:
        class FakeRawPage:
            """The genuine-page stand-in the handle hands to the author action."""

            route_marker = "plain-data"

        class FakeHandle:
            """Page-handle stand-in: the run primitive executes the action and records the unit."""

            def __init__(self) -> None:
                self.units: list[Callable[[object], object]] = []
                self._raw = FakeRawPage()

            def run(self, action: Callable[[object], object]) -> object:
                self.units.append(action)
                return action(self._raw)

        handle = FakeHandle()
        seen: list[object] = []

        def read_marker(page: FakeRawPage) -> str:
            seen.append(page)
            return page.route_marker

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._page = handle  # type: ignore[assignment] — the handle stand-in plays the opened page

            assert test.run_on_page(read_marker) == "plain-data"

        assert handle.units == [read_marker]  # exactly one run unit — the author callable itself
        assert seen == [handle._raw]  # the action received the raw fake page

    def test_run_on_page_requires_an_opened_page(self, tmp_path: Path) -> None:
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with mock.patch.object(test._runtime, "open_page") as open_page_mock:
                with pytest.raises(PrettyplayError, match="no test page yet") as excinfo:
                    test.run_on_page(lambda _page: None)
                assert "run a step first" in str(excinfo.value)

        open_page_mock.assert_not_called()  # the loud failure precedes any page opening

    def test_run_on_page_propagates_action_exceptions_as_is(self, tmp_path: Path) -> None:
        class ReRaisingHandle:
            """Page-handle stand-in: the run primitive re-raises the action failure as-is."""

            def run(self, action: Callable[[object], object]) -> object:
                return action(object())

        failure = Error("route failed")

        def failing_action(page: object) -> object:
            raise failure

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._page = ReRaisingHandle()  # type: ignore[assignment] — the handle stand-in plays the opened page

            with pytest.raises(Error) as excinfo:
                test.run_on_page(failing_action)

        assert excinfo.value is failure  # the same object — no copy
        assert not isinstance(excinfo.value, PrettyplayError)  # no library wrapping
        assert str(excinfo.value) == "route failed"  # the actionable cause stays readable

    def test_run_on_page_rejects_a_callback_into_the_test_object(self, tmp_path: Path) -> None:
        worker = PlaywrightWorker()
        worker.start()
        handle = PageFacade(object(), FakeIsolatedContext())  # the raw page is never touched on this path
        handle._worker = worker
        try:
            with scenario_on_tmp_cache(tmp_path):
                test = PrettyPlay(CACHE_KEY)
                test._page = handle  # the worker-backed handle plays the opened page

                # the documented page-API-only rule: get_screenshot from inside the action
                # marshals into the same worker the action runs on — rejected, not deadlocked
                with pytest.raises(Error, match="re-entrant crossing"):
                    test.run_on_page(lambda _page: test.get_screenshot())

            assert handle.run(lambda _page: "ok") == "ok"  # the worker keeps serving after the rejection
        finally:
            worker.close()

    def test_run_on_page_action_serializes_with_steps_on_the_worker(self, tmp_path: Path) -> None:
        worker = PlaywrightWorker()
        worker.start()
        raw = WorkerRecordingRawPage()
        handle = PageFacade(raw, raw.context)
        handle._worker = worker
        action_threads: list[int] = []

        def author_action(page: object) -> str:
            action_threads.append(threading.get_ident())
            return "done"

        try:
            seed_cache(tmp_path)
            with scenario_on_tmp_cache(tmp_path):
                test = PrettyPlay(CACHE_KEY)
                test._page = handle  # the worker-backed handle plays the opened page

                test.step(STEP_TEXT)  # the cached step code runs as one worker unit
                assert test.run_on_page(author_action) == "done"
        finally:
            worker.close()

        assert len(raw.goto_threads) == 1  # the step ran once, through the worker
        assert action_threads == raw.goto_threads  # the action serialized with the step — the same pump thread
        assert action_threads[0] != threading.get_ident()  # never the calling thread


class TestCacheLifecycleOnClose:
    """The close-time cache sweep: the per-test working set by default, the guarded best-effort form."""

    def test_close_sweeps_untouched_entries_by_default(self, tmp_path: Path) -> None:
        """The default close deletes the untouched files of its key; the foreign-key neighbor survives."""
        cfg = PrettyConfig(cache_root=str(tmp_path))
        filename = write_untouched_step(tmp_path, "login-flow")
        foreign_filename = write_untouched_step(tmp_path, "other-flow")

        with mock.patch("prettyplay.scenario.load_config", return_value=cfg):
            test = PrettyPlay("login-flow", cache_path=None, config=cfg)
            test.close()  # no step ever executed — no page, no browser

        assert not (tmp_path / filename).exists()
        assert (tmp_path / foreign_filename).exists()  # the foreign-key neighbor survives

    def test_cleanup_false_keeps_every_file(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """``cleanup=False`` keeps every file — the persistence mode of the committed-cache workflow."""
        cfg = PrettyConfig(cache_root=str(tmp_path))
        filename = write_untouched_step(tmp_path, "login-flow")

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=cfg),
            caplog.at_level(logging.INFO, logger="prettyplay"),
        ):
            test = PrettyPlay("login-flow", cleanup=False, config=cfg)
            test.close()

        assert (tmp_path / filename).exists()  # after close
        assert not [record for record in caplog.records if record.getMessage() == "cache file swept"]

    def test_close_sweep_never_masks_teardown_and_never_raises(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A raising sweep is swallowed with a WARNING; a teardown error propagates and skips the sweep."""
        cfg = PrettyConfig(cache_root=str(tmp_path))

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=cfg),
            caplog.at_level(logging.WARNING, logger="prettyplay"),
        ):
            test = PrettyPlay("login-flow", config=cfg)
            sweep = mock.Mock(name="sweep_untouched", side_effect=RuntimeError("sweep exploded"))
            test._cache.sweep_untouched = sweep  # type: ignore[method-assign] — the forced sweep failure

            test.close()  # returns normally

            failing = PrettyPlay("login-flow", config=cfg)
            never_reached = mock.Mock(name="sweep_untouched_of_the_failing_test")
            failing._cache.sweep_untouched = never_reached
            with (
                mock.patch.object(failing._runtime, "close", side_effect=RuntimeError("driver teardown failed")),
                pytest.raises(RuntimeError, match="driver teardown failed"),
            ):
                failing.close()

        assert sweep.call_args_list == [mock.call("login-flow")]  # this test's key, exactly once
        never_reached.assert_not_called()  # the teardown error skips the sweep

        warnings = [record for record in caplog.records if record.getMessage() == "cache sweep failed on close"]
        assert len(warnings) == 1
        assert warnings[0].exc_info is not None  # the traceback travels with the record
        assert warnings[0].event == "cache_sweep_failed"
        assert warnings[0].cleanup is True


class TestInstructionsIndependentCacheAddress:
    """ADR-3 acceptance: the cache address ignores the instructions setting.

    The instructions never enter ``StepIdentity``, so a cached step executes
    through ``run_step_code`` with zero provider involvement even when
    ``generation_prompt`` differs from whatever generated the cached code —
    the cache is never invalidated by an instructions change.
    """

    def test_cached_step_runs_without_provider_when_instructions_differ(self, tmp_path: Path) -> None:
        seed_cache(tmp_path)
        page = FakePage()
        provider = RecordingProvider()

        with scenario_with_differing_instructions(tmp_path, page, provider) as test:
            test.step(STEP_TEXT)
            test.close()

        assert page.calls == [("goto", "https://example.com")]  # cached code executed as-is
        assert provider.generate_calls == 0  # zero generation requests — cache not regenerated

    def test_shared_root_reuses_cached_step_across_independent_budgets(self, tmp_path: Path) -> None:
        """Two tests with one cache_key share the cached step while their budgets stay per-test."""
        seed_cache(tmp_path)
        first_page = FakePage()
        second_page = FakePage()
        provider = RecordingProvider()

        with scenario_with_differing_instructions(tmp_path, first_page, provider) as first:
            first.step(STEP_TEXT)
            first.close()

        with scenario_with_differing_instructions(tmp_path, second_page, provider) as second:
            second.step(STEP_TEXT)
            second.close()

        # both tests execute the same cached step from the shared root
        assert first_page.calls == [("goto", "https://example.com")]
        assert second_page.calls == [("goto", "https://example.com")]
        assert provider.generate_calls == 0

        # per-test budget registries: one test's attempts never spend the other's budget
        assert first._runtime.budgets is not second._runtime.budgets
        assert first._runtime.budgets._generation_used == {}  # cache hit spends no attempts
        assert second._runtime.budgets._generation_used == {}
        assert (
            first._runtime.budgets.try_generation(
                StepIdentity(cache_key=CACHE_KEY, step_type="action", normalized_text=normalize_step_text(STEP_TEXT))
            )
            is True
        )


class TestComplianceGateLoudSurface:
    """End-to-end: a compliance gate hard failure leaves the runner boundary loud and folded.

    The gate is on (``generation_approve=True``) with non-empty instructions;
    the provider returns a green candidate and then fails the verdict request
    with ``ComplianceVerdictError`` — the failure must leave ``step`` as
    itself, fire ``on_step_failed`` with the render and never
    ``on_step_verdict`` (the kind carries no verdict), finish the step
    "failed", fold every engine frame out of the traceback, and cache nothing.
    """

    def test_step_surfaces_gate_provider_outage(self, tmp_path: Path) -> None:
        """A provider outage of the gate stays the hard failure it always was — loud, folded, nothing cached."""
        outage_message = "llm unavailable: openai request failed after 3 attempts"
        page = FakePage()
        hook = CycleRecorderHook()
        provider = GateHardFailingProvider(LLMUnavailableError(outage_message))
        config = PrettyConfig(
            cache_root=str(tmp_path), generation_prompt="Prefer id attributes", generation_approve=True
        )

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=config),
            mock.patch("prettyplay.runtime.create_provider", return_value=provider),
        ):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])

            with (
                mock.patch.object(test._runtime, "open_page", return_value=page),
                pytest.raises(LLMUnavailableError) as excinfo,
            ):
                test.step("open example.com")

            test.close()

        assert isinstance(excinfo.value, PrettyplayError)  # a library failure — the boundary folds it
        assert str(excinfo.value) == outage_message

        # one generation request reached a green candidate; the gate fired on it exactly once
        assert len(provider.generate_calls) == 1
        assert len(provider.compliance_calls) == 1
        assert provider.compliance_calls[0]["code"] == CACHED_CODE
        assert provider.compliance_calls[0]["user_instructions"] == "Prefer id attributes"
        assert page.calls == [("aria_snapshot",), ("goto", "https://example.com")]  # candidate executed green

        # the runner-visible events: failed with the verbatim render, never a verdict, finished failed
        assert hook.events == [
            ("on_step_failed", {"step_text": "open example.com", "step_type": "action", "error": outage_message}),
            ("on_step_finished", {"step_text": "open example.com", "step_type": "action", "outcome": "failed"}),
        ]

        # the traceback folds to the scenario boundary: no engine, executor or gate frames
        frames = [entry.filename for entry in traceback.extract_tb(excinfo.value.__traceback__)]
        assert frames[-1].endswith("scenario.py")
        assert not any(f.endswith(("executor.py", "generator.py", "compliance.py", "healer.py")) for f in frames)

        # the unchecked candidate never reaches the cache
        identity = StepIdentity(
            cache_key=CACHE_KEY, step_type="action", normalized_text=normalize_step_text("open example.com")
        )
        assert StepCache(config, None, StepReporter(hooks=[])).load(identity) is None

    def test_step_degrades_an_unparsable_verdict_to_an_unchecked_pass(self, tmp_path: Path, caplog) -> None:
        """A persistently unparsable verdict never kills the green step — it passes unchecked, loudly."""
        page = FakePage()
        hook = CycleRecorderHook()
        provider = GateHardFailingProvider()  # every verdict request raises the unparsable error
        config = PrettyConfig(
            cache_root=str(tmp_path), generation_prompt="Prefer id attributes", generation_approve=True
        )

        with (
            mock.patch("prettyplay.scenario.load_config", return_value=config),
            mock.patch("prettyplay.runtime.create_provider", return_value=provider),
        ):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])

            with (
                mock.patch.object(test._runtime, "open_page", return_value=page),
                caplog.at_level(logging.WARNING, logger="prettyplay"),
            ):
                test.step("open example.com")

            test.close()

        assert len(provider.generate_calls) == 1
        assert len(provider.compliance_calls) == 2  # the initial ask plus the one bounded re-ask
        assert hook.events[-1] == (
            "on_step_finished",
            {"step_text": "open example.com", "step_type": "action", "outcome": "passed"},
        )  # the green step passed — no terminal failure ever raised

        degraded = [
            record
            for record in caplog.records
            if record.getMessage()
            == "compliance verdict unparsable after a retry — the green candidate passes unchecked"
        ]
        assert len(degraded) == 1  # the unchecked pass is loud
        assert degraded[0].instruction == "open example.com"

        identity = StepIdentity(
            cache_key=CACHE_KEY, step_type="action", normalized_text=normalize_step_text("open example.com")
        )
        loaded = StepCache(config, None, StepReporter(hooks=[])).load(identity)
        assert loaded is not None  # the green candidate is cached — unchecked, loudly


class RecordingGroupExecutor:
    """Fake executor recording delegated steps; appends one trace record per group step.

    The facade-level stand-in for the step cycle: every ``execute`` call is
    recorded with its full parameter set, and a group step grows its group's
    traces — the append the real executor owns.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
        self,
        step_text: str,
        step_type: str,
        page: object,
        group: object | None = None,
        tries: int | None = None,
        delay: float | None = None,
        vars: dict[str, str] | None = None,
        scope: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "step_text": step_text,
                "step_type": step_type,
                "group": group,
                "tries": tries,
                "delay": delay,
                "vars": vars,
                "scope": scope,
            }
        )

        if group is not None:
            group.traces.append(("executed", step_text))


class TestStepParametersValidation:
    """The loud shared validation of the keyword-only step parameters — no executor involvement."""

    def test_step_parameters_validate_loudly(self, tmp_path: Path) -> None:
        """Every malformed parameter fails at the call, before any page or LLM involvement."""
        executor = mock.Mock(name="executor")

        def group_step_with_zero_tries(test: PrettyPlay) -> None:
            test.group("p").step("x", tries=0)

        def group_step_with_non_mapping_vars(test: PrettyPlay) -> None:
            test.group("p").step("x", vars=[("a", "b")])

        cases: list[tuple[Callable[[PrettyPlay], None], tuple[str, ...]]] = [
            (lambda t: t.step("x", tries=0), ("tries", "0", "a positive integer")),
            (lambda t: t.step("x", tries=-1), ("tries", "-1", "a positive integer")),
            (lambda t: t.step("x", tries=True), ("tries", "True", "a positive integer")),
            (lambda t: t.step("x", tries="3"), ("tries", "'3'", "a positive integer")),
            (lambda t: t.step("x", delay=-0.5), ("delay", "-0.5", "a non-negative number of seconds")),
            (lambda t: t.step("x", delay="slow"), ("delay", "'slow'", "a non-negative number of seconds")),
            (lambda t: t.step("x", vars=[("a", "b")]), ("vars", "[('a', 'b')]", "a mapping of input names")),
            (lambda t: t.expect("x", tries=0), ("tries", "0", "a positive integer")),
            (lambda t: t.expect("x", delay=-1), ("delay", "-1", "a non-negative number of seconds")),
            (lambda t: t.expect("x", vars="expected=3"), ("vars", "'expected=3'", "a mapping of input names")),
            (lambda t: t.group(""), ("group prompt", "empty")),
            (lambda t: t.group("p", speed=101), ("speed", "101", "0-100")),
            (lambda t: t.group("p", speed="fast"), ("speed", "'fast'", "0-100")),
            (lambda t: t.group("p", delay=-1), ("delay", "-1", "a non-negative number of seconds")),
            (group_step_with_zero_tries, ("tries", "0", "a positive integer")),
            (group_step_with_non_mapping_vars, ("vars", "[('a', 'b')]", "a mapping of input names")),
        ]

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            for call, expected_fragments in cases:
                with pytest.raises(PrettyplayError) as excinfo:
                    call(test)

                for fragment in expected_fragments:  # the parameter, repr(value) and the allowed form
                    assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        executor.execute.assert_not_called()  # a bad value never reaches the executor

    def test_facade_accepts_any_typed_vars(self, tmp_path: Path) -> None:
        """A call-local sentinel callable and an int ride the delegation verbatim — the owner-approved relaxation."""
        executor = mock.Mock(name="executor")
        bindings: dict[str, object] = {"otp": lambda: "111", "n": 7}

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with mock.patch.object(test._runtime, "open_page", return_value=FakePage()):
                test.step("fill the code {% dynamic vars.otp %}", vars=bindings)

        executor.execute.assert_called_once()  # no raise — previously rejected calls now pass through
        delegated = executor.execute.call_args.kwargs["vars"]
        assert delegated is bindings  # the same mapping — never copied
        assert delegated["n"] == 7  # the int keeps its type
        assert delegated["otp"] is bindings["otp"]  # the callable — never invoked by the facade

    def test_non_mapping_vars_fails_loudly(self, tmp_path: Path) -> None:
        """A non-mapping vars value fails at the call — no executor, no render, no page."""
        executor = mock.Mock(name="executor")
        opener = mock.Mock(name="open_page", return_value=FakePage())

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with (
                mock.patch.object(test._runtime, "open_page", opener),
                pytest.raises(PrettyplayError) as excinfo,
            ):
                test.step("x {{ vars.a }}", vars=["not", "a", "mapping"])

            for fragment in ("vars", "['not', 'a', 'mapping']", "a mapping of input names"):  # param, value, form
                assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        executor.execute.assert_not_called()  # the executor — render included — is never invoked
        opener.assert_not_called()  # no page opens for a rejected call

    def test_facade_passes_non_string_vars_values_through(self, tmp_path: Path) -> None:
        """Non-string vars values pass to the executor untouched — the facade never stringifies or invokes."""
        executor = mock.Mock(name="executor")
        opener = mock.Mock(name="open_page", return_value=FakePage())
        bindings: dict[str, object] = {"expected": 42, "on": True}

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with mock.patch.object(test._runtime, "open_page", opener):
                test.step("open the page", vars=bindings)

        executor.execute.assert_called_once()  # the call proceeds — the values are the author's business
        assert executor.execute.call_args.kwargs["vars"] is bindings
        opener.assert_called_once()  # the page opens — the call was accepted

    def test_valid_vars_reach_the_executor_delegation_unchanged(self, tmp_path: Path) -> None:
        """Valid bindings ride the delegation by identity; ``None`` is the default."""
        executor = mock.Mock(name="executor")
        bindings = {"expected": "D"}
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step("open the page", vars=bindings)
                test.expect("check {{ vars.expected }}", vars=bindings)
                test.step("plain")
                test.group("p").step("one", vars=bindings)

        step_call, expect_call, plain_call, group_call = executor.execute.call_args_list

        assert step_call.args == ("open the page", "action", page)
        assert step_call.kwargs == {"tries": None, "delay": None, "vars": bindings, "scope": None}
        assert expect_call.args == ("check {{ vars.expected }}", "assertion", page)
        assert expect_call.kwargs["vars"] is bindings  # the same object — never copied
        assert plain_call.kwargs["vars"] is None  # the default — no validation error
        assert isinstance(group_call.kwargs["group"], StepGroup)  # the delegation carries the group context
        assert group_call.kwargs["vars"] is bindings
        assert group_call.kwargs["scope"] is None  # the unscoped group delegates its None scope

    def test_validation_error_carries_the_folded_traceback(self, tmp_path: Path) -> None:
        """A validation failure leaving step carries its traceback folded to the facade boundary."""
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = mock.Mock(name="executor")

            with pytest.raises(PrettyplayError) as excinfo:
                test.step("x", tries=0)

        frames = [entry.filename for entry in traceback.extract_tb(excinfo.value.__traceback__)]
        assert frames[-1].endswith("scenario.py")  # the folded head link — the facade frame
        assert not any(frame.endswith(("groups.py", "executor.py")) for frame in frames)


class TestStepScopeRing1:
    """Ring 1 at the facade call site: the scope validates before any page, render or execution."""

    def test_scenario_step_scope_ring1_validates_before_execution(self, tmp_path: Path) -> None:
        """An invalid step _scope fails at the call — no page opens, no browser starts, nothing renders."""
        opener = mock.Mock(name="open_page")
        config = PrettyConfig(strict=True, cache_root=str(tmp_path))

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, config=config)

            with (
                mock.patch.object(test._runtime, "open_page", opener),
                pytest.raises(PrettyplayError) as excinfo,
            ):
                test.step("open the dashboard", _scope="pages/../escape")

        for fragment in ("_scope", "pages/../escape", "1..N segments"):  # the parameter, value, allowed form
            assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        opener.assert_not_called()  # ring 1 fired before _ensure_page() — no browser start
        assert test._page is None  # the validation preceded everything

    def test_scenario_group_invalid_scope_rejected_at_entry(self, tmp_path: Path) -> None:
        """An invalid group _scope fails at entry — before the StepGroup construction, no lifecycle event."""
        hook = GroupRecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])

            with (
                mock.patch("prettyplay.scenario.StepGroup") as step_group,
                pytest.raises(PrettyplayError) as excinfo,
            ):
                test.group("the user signs in", _scope="bad scope")

        for fragment in ("_scope", "bad scope", "1..N segments"):  # the parameter, value, allowed form
            assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        step_group.assert_not_called()  # the rejection precedes the StepGroup construction
        assert hook.events == []  # on_group_started can never fire for an invalid scope

    def test_scenario_expect_scope_ring1_validates_before_execution(self, tmp_path: Path) -> None:
        """An invalid expect _scope fails at the call — expect rejects exactly as step, before the page opens."""
        opener = mock.Mock(name="open_page")
        config = PrettyConfig(strict=True, cache_root=str(tmp_path))

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, config=config)

            with (
                mock.patch.object(test._runtime, "open_page", opener),
                pytest.raises(PrettyplayError) as excinfo,
            ):
                test.expect("the dashboard is visible", _scope="pages/../escape")

        for fragment in ("_scope", "pages/../escape", "1..N segments"):  # the parameter, value, allowed form
            assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        opener.assert_not_called()  # ring 1 fired before _ensure_page() — no browser start
        assert test._page is None  # the validation preceded everything

    def test_scenario_step_non_string_scope_fails_loudly_at_the_call(self, tmp_path: Path) -> None:
        """A non-string _scope raises the loud PrettyplayError — never a raw AttributeError from the split."""
        executor = mock.Mock(name="executor")

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with pytest.raises(PrettyplayError) as excinfo:
                test.step("open the dashboard", _scope=123)  # type: ignore[arg-type]

        for fragment in ("_scope", "123", "segments"):  # the parameter, value, allowed form
            assert fragment in str(excinfo.value), f"{fragment!r} missing from: {excinfo.value}"

        executor.execute.assert_not_called()  # a bad value never reaches the executor

    def test_scenario_valid_scope_threads_into_the_executor_delegation(self, tmp_path: Path) -> None:
        """A valid _scope rides the delegation of both step kinds; None stays the unscoped default."""
        executor = mock.Mock(name="executor")
        page = FakePage()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with mock.patch.object(test._runtime, "open_page", return_value=page):
                test.step("open the dashboard", _scope="pages/dashboard")
                test.expect("the dashboard is visible", _scope="pages/dashboard")
                test.step("plain sentence")

        step_call, expect_call, plain_call = executor.execute.call_args_list

        assert step_call.kwargs["scope"] == "pages/dashboard"  # the scoped action addresses under the scope
        assert expect_call.kwargs["scope"] == "pages/dashboard"  # the assertion step threads it identically
        assert plain_call.kwargs["scope"] is None  # no _scope — the unscoped default, unchanged addressing


class TestGroupAuthoringBlock:
    """The group block: the lazy entry pause, the between-step pace, the framing records, the traces."""

    def test_group_authoring_block_pauses_and_traces(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        executor = RecordingGroupExecutor()
        page = FakePage()
        sleeps: list[float] = []
        monkeypatch.setattr("prettyplay.groups.time", SimpleNamespace(sleep=sleeps.append))

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with (
                mock.patch.object(test._runtime, "open_page", return_value=page),
                caplog.at_level(logging.INFO, logger="prettyplay"),
            ):
                with test.group("the checkout flow", speed=50, delay=2) as group:
                    group.step("accept the cookie banner")
                    group.step("fill the email field", delay=0.5)

                with test.group("the quiet block") as quiet:
                    pass

                test.step("outside")

        # the entry pause then the between-step pace — both slept by StepGroup, never slow_mo;
        # the step's own declared delay belongs to the real executor cycle this test replaces
        assert sleeps == [2.0, 1.5]

        first, second, outside = executor.calls
        assert [call["step_text"] for call in executor.calls] == [
            "accept the cookie banner",
            "fill the email field",
            "outside",
        ]
        assert first["group"] is group  # the delegation carries the group as the context
        assert first["group"] is second["group"]
        assert first["tries"] is None
        assert first["delay"] is None
        assert second["delay"] == 0.5
        assert outside["group"] is None  # no ambient rerouting of the test object

        assert len(group.traces) == 2  # the traces grew per executed group step
        assert [record[1] for record in group.traces] == ["accept the cookie banner", "fill the email field"]
        assert quiet.traces == []  # a zero-step group is a quiet no-op

        started = [record for record in caplog.records if record.getMessage() == "on_group_started"]
        finished = [record for record in caplog.records if record.getMessage() == "on_group_finished"]
        assert [record.group_prompt for record in started] == ["the checkout flow", "the quiet block"]
        assert [record.group_prompt for record in finished] == ["the checkout flow", "the quiet block"]

    def test_group_without_speed_and_delay_never_pauses(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        executor = RecordingGroupExecutor()
        sleeps: list[float] = []
        monkeypatch.setattr("prettyplay.groups.time", SimpleNamespace(sleep=sleeps.append))

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with (
                mock.patch.object(test._runtime, "open_page", return_value=FakePage()),
                test.group("the plain block") as group,
            ):
                group.step("one")
                group.step("two")

        assert sleeps == []  # speed=None/delay=None — no pauses at all
        assert len(executor.calls) == 2
        assert len(group.traces) == 2

    @pytest.mark.parametrize(
        ("speed", "expected_pace"),
        [(100, 0.0), (0, 3.0)],
    )
    def test_group_speed_only_paces_between_steps_never_before_the_first(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, speed: int, expected_pace: float
    ) -> None:
        """A speed-only group: no entry pause, the mapped pace before every following step."""
        executor = RecordingGroupExecutor()
        sleeps: list[float] = []
        monkeypatch.setattr("prettyplay.groups.time", SimpleNamespace(sleep=sleeps.append))

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor

            with (
                mock.patch.object(test._runtime, "open_page", return_value=FakePage()),
                test.group("the paced block", speed=speed) as group,
            ):
                group.step("one")
                group.step("two")
                group.step("three")

        assert sleeps == [expected_pace, expected_pace]  # the boundary speeds, never before the first step
        assert len(executor.calls) == 3
        assert len(group.traces) == 3

    def test_group_rejects_a_bool_speed_loudly(self, tmp_path: Path) -> None:
        """A bool speed is never coerced to 0/1 — the loud validation names the received value."""
        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)

            with pytest.raises(PrettyplayError, match="invalid speed True"):
                test.group("the paced block", speed=True)

    def test_group_exit_logs_finished_on_the_exception_path(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        class FailingExecutor:
            """Stub executor failing every delegated step."""

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page: object,
                group: object | None = None,
                tries: int | None = None,
                delay: float | None = None,
                vars: dict[str, str] | None = None,
                scope: str | None = None,
            ) -> None:
                raise RuntimeError("step exploded")

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = FailingExecutor()

            with (
                mock.patch.object(test._runtime, "open_page", return_value=FakePage()),
                caplog.at_level(logging.INFO, logger="prettyplay"),
                pytest.raises(RuntimeError, match="step exploded"),
                test.group("the failing block") as block,
            ):
                block.step("one")

        events = [record.getMessage() for record in caplog.records if record.getMessage().startswith("on_group_")]
        assert events == ["on_group_started", "on_group_failed", "on_group_finished"]

        finished = [record for record in caplog.records if record.getMessage() == "on_group_finished"]
        assert [record.group_prompt for record in finished] == ["the failing block"]  # unconditional once entry logged

    def test_group_lifecycle_events_dispatch_to_hooks_in_order(self, tmp_path: Path) -> None:
        """A green group and a zero-step group: started, passed, finished — exactly once each, in order."""
        executor = RecordingGroupExecutor()
        hook = GroupRecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])
            test._executor = executor

            with mock.patch.object(test._runtime, "open_page", return_value=FakePage()):
                with test.group("the checkout flow") as group:
                    group.step("accept the cookie banner")

                with test.group("the quiet block"):
                    pass

        assert hook.events == [
            ("on_group_started", {"group_prompt": "the checkout flow"}),
            ("on_group_passed", {"group_prompt": "the checkout flow"}),
            ("on_group_finished", {"group_prompt": "the checkout flow"}),
            ("on_group_started", {"group_prompt": "the quiet block"}),
            ("on_group_passed", {"group_prompt": "the quiet block"}),
            ("on_group_finished", {"group_prompt": "the quiet block"}),
        ]
        assert len(group.traces) == 1  # the zero-step block executed nothing — only its lifecycle events fired

    def test_recovered_group_reports_passed_despite_the_failed_trace(self, tmp_path: Path) -> None:
        """A recovery-healed step leaves a failed trace record, never an exception — the group reports passed."""

        class RecoveringExecutor:
            """Fake executor standing in for a recovery-healed step: the verbatim failed
            trace record lands, no exception leaves the step — the block continues."""

            def execute(  # noqa: PLR0913, PLR0917 — the signature is fixed by the root cell contract
                self,
                step_text: str,
                step_type: str,
                page: object,
                group: object | None = None,
                tries: int | None = None,
                delay: float | None = None,
                vars: dict[str, str] | None = None,
                scope: str | None = None,
            ) -> None:
                if group is not None:
                    group.traces.append(("failed", step_text))

        hook = GroupRecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY, hooks=[hook])
            test._executor = RecoveringExecutor()

            with (
                mock.patch.object(test._runtime, "open_page", return_value=FakePage()),
                test.group("the flaky block") as group,
            ):
                group.step("one")

        assert hook.events == [
            ("on_group_started", {"group_prompt": "the flaky block"}),
            ("on_group_passed", {"group_prompt": "the flaky block"}),
            ("on_group_finished", {"group_prompt": "the flaky block"}),
        ]
        assert group.traces == [("failed", "one")]  # verbatim record stays failed — the verdict never rewrites traces

    def test_hooks_added_after_group_creation_receive_the_group_events(self, tmp_path: Path) -> None:
        """The group holds the test's reporter by reference — add_hooks after group() still reaches the block."""
        executor = RecordingGroupExecutor()
        hook = GroupRecorderHook()

        with scenario_on_tmp_cache(tmp_path):
            test = PrettyPlay(CACHE_KEY)
            test._executor = executor
            block = test.group("the late block")
            test.add_hooks(hook)

            with mock.patch.object(test._runtime, "open_page", return_value=FakePage()), block:
                block.step("one")

        assert hook.events == [
            ("on_group_started", {"group_prompt": "the late block"}),
            ("on_group_passed", {"group_prompt": "the late block"}),
            ("on_group_finished", {"group_prompt": "the late block"}),
        ]
