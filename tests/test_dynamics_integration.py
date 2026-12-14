"""Integration tests of the ``{% dynamic %}`` channel: render, value-independent address, execution, replay."""

import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import pytest
from prettyplay import PrettyPlay
from prettyplay.cache import StepCache, StepIdentity, normalize_step_text
from prettyplay.config import PrettyConfig
from prettyplay.engine.renderer import DynamicBinding
from prettyplay.llm import ComplianceFinding, FailureClassification, LLMProvider
from prettyplay.llm._request import build_fields_text
from prettyplay.reporting import StepReporter


class FakeLocator:
    """Fake locator boundary recording element calls into the log of the owning page."""

    def __init__(self, calls: list[tuple[str, ...]]) -> None:
        self._calls = calls

    def fill(self, value: str) -> None:
        self._calls.append(("fill", value))


class FakePage:
    """Fake page handle in the hand-built shape: ``run``/``aria_snapshot``/``screenshot``.

    The fake doubles as the handle and the raw page it hands out — the run
    primitive executes the action against the fake itself, so the step code
    drives the locator-factory surface directly and records every call.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.close_count = 0

    def goto(self, url: str) -> None:
        self.calls.append(("goto", url))

    def item_name(self) -> str:
        return "Book"  # the observed item name — the value a capturing step reads off the page

    def get_by_label(self, label: str) -> FakeLocator:
        self.calls.append(("get_by_label", label))

        return FakeLocator(self.calls)

    def run(self, action: Callable[[object], object]) -> object:
        """The run primitive: executes the action against the fake itself, as a hand-built handle does."""
        return action(self)

    def aria_snapshot(self) -> str:
        return "- textbox 'Код'"

    def structure_registry(self) -> list[dict[str, str]]:
        return [{"tag": "textbox", "text": "Код", "selector": "#otp", "via": "id"}]

    def screenshot(self) -> bytes:
        return b"png"

    @property
    def url(self) -> str:
        return "https://app.example.com"

    @property
    def closed(self) -> bool:
        return self.close_count > 0

    def close(self) -> None:
        self.close_count += 1


class RecordingProvider(LLMProvider):
    """Stub LLM boundary of the dynamics integrations: scripted answers, recorded requests.

    The dynamic channel must never classify a failure — the replay and
    generation paths of these scenarios stay green — so a classification call
    fails the run the moment it happens, exactly like the forbidden provider
    of the parent integration file.
    """

    def __init__(self, answers: list[str] | None = None) -> None:
        self.answers = list(answers or [])
        self.generation_requests: list[dict[str, object]] = []
        self.classification_requests: list[dict[str, object]] = []

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str = "",
        instruction: str = "",
        step_type: str = "",
        previous_steps: list | None = None,
        group_prompt: str | None = None,
        inputs: dict | None = None,
        declarations: list | None = None,
        dynamics: list[DynamicBinding] | None = None,
        snapshot: str = "",
        structure: str = "",
        page_url: str | None = None,
        screenshot: bytes | None = None,
        skill: str = "",
        attempt_history: list | None = None,
        recommendation: str | None = None,
        guidance: str | None = None,
    ) -> str:
        self.generation_requests.append(
            {
                "prompt": prompt,
                "user_instructions": user_instructions,
                "instruction": instruction,
                "step_type": step_type,
                "previous_steps": list(previous_steps),  # copy: the scenario context lives on
                "inputs": inputs,
                "declarations": declarations,
                "dynamics": dynamics,
                "snapshot": snapshot,
                "structure": structure,
                "page_url": page_url,
                "screenshot": screenshot,
                "skill": skill,
                "attempt_history": list(attempt_history or []),  # copy: the history lives on
                "recommendation": recommendation,
                "guidance": guidance,
            }
        )

        if not self.answers:
            raise AssertionError("recording provider has no generation answers left")

        return self.answers.pop(0)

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
        self.classification_requests.append(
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

        raise AssertionError("the dynamic channel must not classify a failure")

    def check_instruction_compliance(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        inputs: dict,
        declarations: list,
        dynamics: list[DynamicBinding] | None,
        code: str,
        attempt_history: list | None = None,
        structure: str = "",
    ) -> list[ComplianceFinding]:
        return []  # compliant by default — the gate passes, the channel assertions hold


@pytest.fixture(autouse=True)
def no_llm_credentials(monkeypatch):
    """Run without provider credentials: the wired cycle needs none of them."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def clean_prettyplay_env(monkeypatch):
    """Unset every PRETTYPLAY_* variable: the config layer each test loads stays deterministic."""
    for name in list(os.environ):
        if name.startswith("PRETTYPLAY_"):
            monkeypatch.delenv(name, raising=False)


@contextmanager
def installed_test(cache_root: Path, provider: LLMProvider, page: FakePage, cache_key: str) -> Iterator[PrettyPlay]:
    """Build one PrettyPlay on a tmp cache with stubbed provider and page boundaries.

    Per-test construction: the test resolves its config from the patched loader
    (never the real repo pyproject), owns its runtime, and both external
    boundaries — the provider factory and the page — are patched on that one
    runtime instance.
    """
    with (
        mock.patch("prettyplay.scenario.load_config", return_value=PrettyConfig(cache_root=str(cache_root))),
        mock.patch("prettyplay.runtime.create_provider", return_value=provider),
    ):
        test = PrettyPlay(cache_key)
        with mock.patch.object(test._runtime, "open_page", return_value=page):
            yield test


#: The module-level DYNAMICS dict of a taught candidate — defined and read, the prompt's form.
DYNAMICS_CODE = (
    'DYNAMICS = {}\n\n\ndef step(page) -> None:\n    page.get_by_label(DYNAMICS["vars.otp"]).fill(DYNAMICS["name"])\n'
)

#: The one-name variant of the taught candidate — the vars-only channel.
OTP_CODE = (
    "DYNAMICS = {}\n\n\ndef step(page) -> None:\n"
    '    page.get_by_label(DYNAMICS["vars.otp"]).fill(DYNAMICS["vars.otp"])\n'
)

#: The taught candidate of a step reading one name from both sources — the capture and the call input.
SAME_NAME_CODE = (
    'DYNAMICS = {}\n\n\ndef step(page) -> None:\n    page.get_by_label(DYNAMICS["name"]).fill(DYNAMICS["vars.name"])\n'
)


def test_one_cache_entry_across_different_values(tmp_path: Path) -> None:
    """The headline criterion: one cache entry across values — the replay resolves without a model call."""
    sentence = "enter {% dynamic vars.otp %}"
    provider = RecordingProvider(answers=[OTP_CODE])
    page = FakePage()

    with installed_test(tmp_path, provider, page, "otp-flow") as test:
        test.step(sentence, vars={"otp": "111"})
        test.step(sentence, vars={"otp": "222"})
        test.close()

    # one generation total — the second run replayed the cached code without a model call
    assert len(provider.generation_requests) == 1
    assert provider.classification_requests == []

    request = provider.generation_requests[0]
    assert request["instruction"] == "enter <dynamic:vars.otp>"  # the value never entered the request
    assert request["dynamics"] == [DynamicBinding(name="otp", source="vars", shape="str")]

    # the cache directory holds exactly one step file — the tag-verbatim address is value-independent
    assert len([path for path in tmp_path.iterdir() if path.is_file()]) == 1

    # run 2's executed code is the cached code: it observed its own value through DYNAMICS
    assert page.calls == [
        ("get_by_label", "111"),
        ("fill", "111"),
        ("get_by_label", "222"),
        ("fill", "222"),
    ]

    identity = StepIdentity(cache_key="otp-flow", step_type="action", normalized_text=normalize_step_text(sentence))
    cached = StepCache(PrettyConfig(cache_root=str(tmp_path)), None, StepReporter(hooks=[])).load(identity)

    assert cached is not None
    assert cached.code.rstrip("\n") == OTP_CODE.rstrip("\n")  # the file loads back the generated code


def test_dynamic_channel_end_to_end(tmp_path: Path, caplog) -> None:
    """The full channel end to end: callable input, memory capture, per-execution values, log hygiene."""
    caplog.set_level(logging.INFO, logger="prettyplay")

    capture_sentence = "read the item name into {% var name %}"
    dynamic_sentence = "open the item named {% dynamic name %} through {% dynamic vars.otp %}"
    capture_code = "def step(page):\n    return {'name': page.item_name()}\n"

    otp_samples = iter(("otp-alpha", "otp-beta"))
    otp_fired: list[str] = []

    def otp() -> str:
        sample = next(otp_samples)
        otp_fired.append(sample)

        return sample

    provider = RecordingProvider(answers=[capture_code, DYNAMICS_CODE])
    page = FakePage()

    with installed_test(tmp_path, provider, page, "channel-flow") as test:
        test.step(capture_sentence)  # generation publishes the capture the dynamic step reads
        test.step(dynamic_sentence, vars={"otp": otp})  # generation: values resolved at the execution
        test.step(dynamic_sentence, vars={"otp": otp})  # cached replay with a changed value
        test.close()

    # the capture step and the dynamic step generated once each; the replay generated nothing
    assert len(provider.generation_requests) == 2
    assert provider.classification_requests == []
    assert provider.generation_requests[1]["dynamics"] == [
        DynamicBinding(name="name", source="memory", shape="str"),
        DynamicBinding(name="otp", source="vars", shape="callback"),
    ]

    # the callable fired exactly once per execution; every stage observed the current value
    assert otp_fired == ["otp-alpha", "otp-beta"]
    assert page.calls == [
        ("get_by_label", "otp-alpha"),
        ("fill", "Book"),
        ("get_by_label", "otp-beta"),
        ("fill", "Book"),
    ]

    # the capture published at its acceptance and stayed published through the replay
    assert test._executor._memory.snapshot() == {"name": "Book"}

    # hygiene: no resolved dynamic value in any log record; the sanctioned capture
    # publication is the one and only record naming the captured value
    messages = [record.getMessage() for record in caplog.records]
    assert not any("otp-alpha" in message or "otp-beta" in message for message in messages)
    assert [message for message in messages if "Book" in message] == ["captured: name = 'Book'"]


def test_one_name_from_both_sources_end_to_end(tmp_path: Path, caplog) -> None:
    """A capture and a call input of one name ride one step: two keys, two placeholders, one cache entry."""
    caplog.set_level(logging.INFO, logger="prettyplay")

    capture_sentence = "read the item name into {% var name %}"
    same_name_sentence = "open the item named {% dynamic name %} and type {% dynamic vars.name %}"
    capture_code = "def step(page):\n    return {'name': page.item_name()}\n"

    provider = RecordingProvider(answers=[capture_code, SAME_NAME_CODE])
    page = FakePage()

    with installed_test(tmp_path, provider, page, "same-name-flow") as test:
        test.step(capture_sentence)  # generation publishes the capture the dynamic step reads
        test.step(same_name_sentence, vars={"name": "token"})  # generation
        test.step(same_name_sentence, vars={"name": "nonce"})  # the cached replay with another input
        test.close()

    # the capture step and the dynamic step generated once each; the replay generated nothing
    assert len(provider.generation_requests) == 2
    assert provider.classification_requests == []

    request = provider.generation_requests[1]
    assert request["instruction"] == "open the item named <dynamic:name> and type <dynamic:vars.name>"
    assert request["dynamics"] == [
        DynamicBinding(name="name", source="memory", shape="str"),
        DynamicBinding(name="name", source="vars", shape="str"),
    ]

    # the capture and the call input reach the code under their own keys — each execution its own input
    assert page.calls == [
        ("get_by_label", "Book"),
        ("fill", "token"),
        ("get_by_label", "Book"),
        ("fill", "nonce"),
    ]

    # two steps — the capture and the dynamic one — and one entry for both values of the dynamic step
    assert len([path for path in tmp_path.iterdir() if path.is_file()]) == 2

    # hygiene: the call input never reaches a log record; the capture publication names the capture alone
    messages = [record.getMessage() for record in caplog.records]
    assert not any("token" in message or "nonce" in message for message in messages)
    assert [message for message in messages if "Book" in message] == ["captured: name = 'Book'"]


def test_no_dynamics_end_to_end_is_byte_identical(tmp_path: Path) -> None:
    """A dynamics-free template composes the baseline request text and replays the baseline way."""
    sentence = "open the {{ vars.mode }} page"
    mode_code = "def step(page) -> None:\n    page.goto('https://app.example.com')\n"
    provider = RecordingProvider(answers=[mode_code])
    page = FakePage()

    with installed_test(tmp_path, provider, page, "plain-flow") as test:
        test.step(sentence, vars={"mode": "fast"})
        test.step(sentence, vars={"mode": "fast"})  # the identical render replays, baseline-style
        test.close()

    assert len(provider.generation_requests) == 1
    assert provider.classification_requests == []

    request = provider.generation_requests[0]
    assert request["instruction"] == "open the fast page"  # the static render embeds the value
    assert not request["dynamics"]  # nothing dynamic threads — the channel stays closed

    composed = build_fields_text(
        user_instructions="",
        instruction=request["instruction"],
        step_type="action",
        previous_steps=list(request["previous_steps"]),
        group_prompt=None,
        inputs=request["inputs"],
        declarations=request["declarations"],
        dynamics=[],
        snapshot=request["snapshot"],
        structure=request["structure"],
        page_url=request["page_url"],
        skill=request["skill"],
        attempt_history=[],
        recommendation=None,
        guidance=None,
    )

    # byte-identical to the pre-change section grammar: no DYNAMICS block, the INPUTS block
    # carries the static binding, and nothing else moved — the baseline recorded in Task 1
    assert "DYNAMICS" not in composed
    expected_sections = [
        "STEP TYPE: action\nSTEP:\nopen the fast page",
        "INPUTS:\nmode = fast",
        "PREVIOUS STEPS:\n(none)",
        f"PAGE SNAPSHOT:\n{request['snapshot']}",
        *([f"PAGE STRUCTURE:\n{request['structure']}"] if request["structure"] else []),
        *([f"PAGE URL: {request['page_url']}"] if request["page_url"] else []),
        f"PLAYWRIGHT SKILL:\n{request['skill']}",
    ]
    assert composed == "\n\n".join(expected_sections)

    # the baseline execution path: the identical render replayed without a provider call
    assert page.calls == [("goto", "https://app.example.com"), ("goto", "https://app.example.com")]


#: A self-contained candidate of a static step — the value embedded as a literal, no DYNAMICS.
STATIC_CODE = "def step(page) -> None:\n    page.get_by_label('Code').fill('111')\n"


def test_static_tag_addresses_by_value_like_the_plain_interpolation(tmp_path: Path) -> None:
    """The explicit static form is the plain interpolation end to end: the value is the address."""
    tagged = "enter {% static vars.code %}"
    plain = "enter {{ vars.code }}"
    provider = RecordingProvider(answers=[STATIC_CODE, STATIC_CODE])
    page = FakePage()

    with installed_test(tmp_path, provider, page, "static-flow") as test:
        test.step(tagged, vars={"code": "111"})  # generation
        test.step(tagged, vars={"code": "111"})  # the same value — the cached replay
        test.step(plain, vars={"code": "111"})  # the plain form addresses the same step
        test.step(tagged, vars={"code": "222"})  # a new value — a new step
        test.close()

    assert len(provider.generation_requests) == 2  # one generation per distinct value
    assert [request["dynamics"] for request in provider.generation_requests] == [[], []]
    assert [request["instruction"] for request in provider.generation_requests] == ["enter 111", "enter 222"]
    assert page.calls == [("get_by_label", "Code"), ("fill", "111")] * 4
