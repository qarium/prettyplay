"""Tests for the LLMProvider port and the create_provider factory of the prettyplay.llm cell."""

import inspect
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

import pytest
from prettyplay.config import PrettyConfig
from prettyplay.engine.renderer import DynamicBinding
from prettyplay.llm import AnthropicProvider, LLMProvider, OpenAIProvider, ScenarioStep, create_provider

GENERATE_STEP_CODE_PARAMS = [
    "self",
    "prompt",
    "user_instructions",
    "instruction",
    "step_type",
    "previous_steps",
    "group_prompt",
    "inputs",
    "declarations",
    "dynamics",
    "snapshot",
    "structure",
    "page_url",
    "screenshot",
    "skill",
    "attempt_history",
    "recommendation",
    "guidance",
]
CLASSIFY_STEP_FAILURE_PARAMS = [
    "self",
    "prompt",
    "user_instructions",
    "step_text",
    "code",
    "error",
    "snapshot",
    "screenshot",
]
CLASSIFY_GROUP_FAILURE_PARAMS = [
    "self",
    "prompt",
    "user_instructions",
    "group_prompt",
    "group_steps",
    "previous_steps",
    "step_text",
    "attempt_history",
    "snapshot",
    "screenshot",
]
CHECK_INSTRUCTION_COMPLIANCE_PARAMS = [
    "self",
    "prompt",
    "user_instructions",
    "instruction",
    "step_type",
    "inputs",
    "declarations",
    "dynamics",
    "code",
    "attempt_history",
    "structure",
]


class TestLLMProviderContract:
    """Contract tests: facade import, exact port signatures, base bodies raise."""

    def test_port_importable_from_facade(self) -> None:
        assert isinstance(LLMProvider, type)

    def test_factory_importable_from_facade(self) -> None:
        assert callable(create_provider)

    def test_generate_step_code_signature(self) -> None:
        signature = inspect.signature(LLMProvider.generate_step_code)

        assert list(signature.parameters) == GENERATE_STEP_CODE_PARAMS
        assert signature.return_annotation is str

    def test_classify_step_failure_signature(self) -> None:
        signature = inspect.signature(LLMProvider.classify_step_failure)

        assert list(signature.parameters) == CLASSIFY_STEP_FAILURE_PARAMS
        assert signature.return_annotation is not inspect.Signature.empty

    def test_classify_group_failure_signature(self) -> None:
        signature = inspect.signature(LLMProvider.classify_group_failure)

        assert list(signature.parameters) == CLASSIFY_GROUP_FAILURE_PARAMS
        assert signature.return_annotation is not inspect.Signature.empty

    def test_check_instruction_compliance_signature(self) -> None:
        signature = inspect.signature(LLMProvider.check_instruction_compliance)

        assert list(signature.parameters) == CHECK_INSTRUCTION_COMPLIANCE_PARAMS
        assert signature.return_annotation is not inspect.Signature.empty

    def test_check_instruction_compliance_signature_on_every_implementation(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            assert list(inspect.signature(owner.check_instruction_compliance).parameters) == (
                CHECK_INSTRUCTION_COMPLIANCE_PARAMS
            ), owner.__name__

    def test_classify_step_failure_signature_on_every_implementation(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            assert list(inspect.signature(owner.classify_step_failure).parameters) == (CLASSIFY_STEP_FAILURE_PARAMS), (
                owner.__name__
            )

    def test_classify_group_failure_signature_on_every_implementation(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            assert list(inspect.signature(owner.classify_group_failure).parameters) == (
                CLASSIFY_GROUP_FAILURE_PARAMS
            ), owner.__name__

    def test_the_port_exposes_exactly_the_four_operations(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            for operation in (
                "generate_step_code",
                "classify_step_failure",
                "classify_group_failure",
                "check_instruction_compliance",
            ):
                assert callable(getattr(owner, operation)), (owner.__name__, operation)

    def test_the_old_classify_failure_name_is_gone_everywhere(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            with pytest.raises(AttributeError):
                getattr(owner, "classify_" + "failure")  # the dead name, assembled — no literal

    def test_classify_step_failure_signature_carries_user_instructions(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.classify_step_failure).parameters
            names = list(parameters)

            assert names[names.index("prompt") + 1] == "user_instructions", owner.__name__
            assert parameters["user_instructions"].annotation is str, owner.__name__

    def test_generate_step_code_signature_carries_the_new_inputs(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.generate_step_code).parameters
            names = list(parameters)

            expected_tail = ["attempt_history", "recommendation", "guidance"]
            assert names[names.index("skill") + 1 :] == expected_tail, owner.__name__
            assert parameters["step_type"].annotation is str, owner.__name__
            assert parameters["previous_steps"].annotation == list[ScenarioStep], owner.__name__
            assert parameters["group_prompt"].annotation == parameters["page_url"].annotation, owner.__name__
            assert parameters["recommendation"].annotation == parameters["page_url"].annotation, owner.__name__
            assert parameters["guidance"].annotation == parameters["page_url"].annotation, owner.__name__
            assert names[names.index("previous_steps") + 1] == "group_prompt", owner.__name__
            assert names[names.index("group_prompt") + 1] == "inputs", owner.__name__
            assert names[names.index("inputs") + 1] == "declarations", owner.__name__
            assert names[names.index("declarations") + 1] == "dynamics", owner.__name__
            assert names[names.index("dynamics") + 1] == "snapshot", owner.__name__
            for name in ("step_type", "group_prompt", "attempt_history", "recommendation", "guidance"):
                assert parameters[name].default is inspect.Signature.empty, (owner.__name__, name)

    def test_generate_step_code_signature_carries_the_prepared_step_primitives(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.generate_step_code).parameters
            names = list(parameters)

            assert parameters["instruction"].annotation is str, owner.__name__
            assert parameters["inputs"].annotation == dict[str, object], owner.__name__
            assert parameters["declarations"].annotation == list[str], owner.__name__
            assert "step" + "_text" not in names, owner.__name__  # the dead slot name, assembled — no literal
            for name in ("instruction", "inputs", "declarations"):
                assert parameters[name].default is inspect.Signature.empty, (owner.__name__, name)

    def test_generate_step_code_signature_carries_dynamics_after_declarations(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.generate_step_code).parameters

            assert parameters["dynamics"].annotation == list[DynamicBinding], owner.__name__
            assert parameters["dynamics"].default is inspect.Signature.empty, owner.__name__

    def test_generate_step_code_signature_drops_the_removed_regeneration_inputs(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            names = list(inspect.signature(owner.generate_step_code).parameters)

            assert "existing_code" not in names, owner.__name__  # the removed inputs are gone, not optional
            assert "error" not in names, owner.__name__
            assert "guidance_history" not in names, owner.__name__

    def test_check_instruction_compliance_signature_carries_the_new_inputs(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.check_instruction_compliance).parameters
            names = list(parameters)

            assert parameters["instruction"].annotation is str, owner.__name__
            assert parameters["step_type"].annotation is str, owner.__name__
            assert parameters["inputs"].annotation == dict[str, object], owner.__name__
            assert parameters["declarations"].annotation == list[str], owner.__name__
            assert parameters["attempt_history"].annotation == list[str], owner.__name__
            assert names[names.index("step_type") + 1] == "inputs", owner.__name__
            assert names[names.index("inputs") + 1] == "declarations", owner.__name__
            assert names[names.index("declarations") + 1] == "dynamics", owner.__name__
            assert names[names.index("dynamics") + 1] == "code", owner.__name__
            for name in ("step_type", "code", "attempt_history", "instruction", "inputs", "declarations"):
                assert parameters[name].default is inspect.Signature.empty, (owner.__name__, name)

    def test_check_instruction_compliance_signature_carries_dynamics_after_declarations(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.check_instruction_compliance).parameters

            assert parameters["dynamics"].annotation == list[DynamicBinding], owner.__name__
            assert parameters["dynamics"].default is inspect.Signature.empty, owner.__name__

    def test_classify_group_failure_signature_carries_previous_steps(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.classify_group_failure).parameters
            names = list(parameters)

            assert parameters["previous_steps"].annotation == list[ScenarioStep], owner.__name__
            assert names[names.index("group_steps") + 1] == "previous_steps", owner.__name__
            assert names[names.index("previous_steps") + 1] == "step_text", owner.__name__
            assert parameters["previous_steps"].default is inspect.Signature.empty, owner.__name__

    def test_generate_step_code_signature_carries_skill_after_screenshot(self) -> None:
        for owner in (LLMProvider, OpenAIProvider, AnthropicProvider):
            parameters = inspect.signature(owner.generate_step_code).parameters
            names = list(parameters)

            assert "skill" in names, owner.__name__
            assert ("page" + "_api") not in names, owner.__name__  # the dead slot name, assembled — no literal
            assert names[names.index("screenshot") + 1] == "skill", owner.__name__
            assert names[names.index("skill") + 1] == "attempt_history", owner.__name__
            assert parameters["skill"].annotation is str, owner.__name__

    def test_base_methods_raise_not_implemented(self) -> None:
        port = LLMProvider()

        with pytest.raises(NotImplementedError):
            port.generate_step_code(
                prompt="p",
                user_instructions="",
                instruction="s",
                step_type="action",
                previous_steps=[],
                group_prompt=None,
                inputs={},
                declarations=[],
                dynamics=[],
                snapshot="- snap",
                structure="",
                page_url=None,
                screenshot=None,
                skill="expect(locator).to_be_visible()",
                attempt_history=[],
                recommendation=None,
                guidance=None,
            )

        with pytest.raises(NotImplementedError):
            port.classify_step_failure(
                prompt="p",
                user_instructions="",
                step_text="s",
                code="c",
                error="e",
                snapshot="- snap",
                screenshot=None,
            )

        with pytest.raises(NotImplementedError):
            port.classify_group_failure(
                prompt="p",
                user_instructions="",
                group_prompt="the checkout flow",
                group_steps=["trace record"],
                previous_steps=[],
                step_text="s",
                attempt_history=[],
                snapshot="- snap",
                screenshot=None,
            )

        with pytest.raises(NotImplementedError):
            port.check_instruction_compliance(
                prompt="p",
                user_instructions="i",
                instruction="s",
                step_type="action",
                inputs={},
                declarations=[],
                dynamics=[],
                code="c",
                attempt_history=[],
                structure="",
            )


class TestSkeletonImplementationsContract:
    """Contract tests: both skeletons subclass the port and store the config."""

    def test_openai_provider_is_an_llm_provider(self) -> None:
        assert issubclass(OpenAIProvider, LLMProvider)

    def test_anthropic_provider_is_an_llm_provider(self) -> None:
        assert issubclass(AnthropicProvider, LLMProvider)

    def test_constructors_take_config_without_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)

        OpenAIProvider(PrettyConfig())  # constructs without exceptions
        AnthropicProvider(PrettyConfig())


class TestCreateProviderLogic:
    """Logic tests: factory selection by config; unknown value fails loudly."""

    def test_create_provider_selects_by_config(self) -> None:
        anthropic = create_provider(PrettyConfig(provider="anthropic", model="claude-sonnet-4-5"))
        openai = create_provider(PrettyConfig(provider="openai", model="gpt-5"))

        assert isinstance(anthropic, AnthropicProvider)
        assert isinstance(anthropic, LLMProvider)  # port contract

        assert isinstance(openai, OpenAIProvider)  # symmetric case
        assert isinstance(openai, LLMProvider)

    def test_create_provider_returns_fresh_instance(self) -> None:
        first = create_provider(PrettyConfig(provider="openai"))
        second = create_provider(PrettyConfig(provider="openai"))

        assert first is not second

    def test_create_provider_unknown_fails_loudly(self) -> None:
        config = PrettyConfig.model_construct(provider="groq")  # validation bypassed intentionally:
        # Literal would otherwise reject the value

        with pytest.raises(ValueError, match="unsupported provider") as excinfo:
            create_provider(config)

        assert "openai" in str(excinfo.value)
        assert "anthropic" in str(excinfo.value)


class TestInitialismRenames:
    """Contract tests: the initialism renames are total — no old spellings survive."""

    def test_provider_renames_are_total(self) -> None:
        import prettyplay.failures  # noqa: PLC0415 — cell facade checks
        import prettyplay.llm  # noqa: PLC0415 — cell facade checks

        assert hasattr(prettyplay.failures, "LLMUnavailableError")
        with pytest.raises(AttributeError):
            getattr(prettyplay.failures, "Llm" + "UnavailableError")

        assert hasattr(prettyplay.llm, "LLMProvider")
        assert hasattr(prettyplay.llm, "OpenAIProvider")
        assert hasattr(prettyplay.llm, "create_provider")
        with pytest.raises(AttributeError):
            getattr(prettyplay.llm, "Llm" + "Provider")
        with pytest.raises(AttributeError):
            getattr(prettyplay.llm, "OpenAi" + "Provider")

        provider = create_provider(PrettyConfig(provider="openai"))
        assert isinstance(provider, prettyplay.llm.OpenAIProvider)
        assert isinstance(provider, prettyplay.llm.LLMProvider)


CLASSIFICATION_ANSWER = "rot | explanation | recommendation"
GENERATION_ANSWER = "def step(page) -> None:\n    pass\n"


def _openai_client(answer: str) -> tuple[object, list[dict]]:
    """Build a fake openai SDK client capturing every request payload.

    Returns:
        The fake client and the list the request payloads get appended to.
    """
    requests: list[dict] = []
    message = SimpleNamespace(content=answer)
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
    create = mock.MagicMock(return_value=response, side_effect=lambda **kwargs: requests.append(kwargs) or response)
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), requests


def _anthropic_client(answer: str) -> tuple[object, list[dict]]:
    """Build a fake anthropic SDK client capturing every request payload.

    Returns:
        The fake client and the list the request payloads get appended to.
    """
    requests: list[dict] = []
    response = SimpleNamespace(content=[SimpleNamespace(type="text", text=answer)])
    create = mock.MagicMock(return_value=response, side_effect=lambda **kwargs: requests.append(kwargs) or response)
    return SimpleNamespace(messages=SimpleNamespace(create=create)), requests


class TestClassificationInstructionsPlacement:
    """Logic tests: the USER INSTRUCTIONS block reaches classification requests identically."""

    def test_provider_classification_instructions_placement_parity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        cases = (
            (OpenAIProvider(PrettyConfig(model="gpt-5")), _openai_client),
            (AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5")), _anthropic_client),
        )

        for provider, make_client in cases:
            # classification with instructions: the block is the last section of the user content
            client, requests = make_client(CLASSIFICATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=client):
                classification = provider.classify_step_failure(
                    prompt="sys",
                    user_instructions="be terse",
                    step_text="s",
                    code="c",
                    error="e",
                    snapshot="snap",
                    screenshot=None,
                )

            assert classification.category == "rot"
            user_content = requests[0]["messages"][-1]["content"]
            assert user_content.endswith("USER INSTRUCTIONS:\nbe terse")
            assert user_content.index("PAGE SNAPSHOT:") < user_content.index("USER INSTRUCTIONS:")

            # classification without instructions: byte-identical to the old request form
            empty_client, empty_requests = make_client(CLASSIFICATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=empty_client):
                provider.classify_step_failure(
                    prompt="sys",
                    user_instructions="",
                    step_text="s",
                    code="c",
                    error="e",
                    snapshot="snap",
                    screenshot=None,
                )

            assert "USER INSTRUCTIONS" not in empty_requests[0]["messages"][-1]["content"]

            # generation placement: after the skill block, before the HISTORY block
            gen_client, gen_requests = make_client(GENERATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=gen_client):
                provider.generate_step_code(
                    prompt="sys",
                    user_instructions="be terse",
                    instruction="s",
                    step_type="action",
                    previous_steps=[],
                    group_prompt=None,
                    inputs={},
                    declarations=[],
                    dynamics=[],
                    snapshot="snap",
                    structure="",
                    page_url=None,
                    screenshot=None,
                    skill="expect(locator).to_be_visible()",
                    attempt_history=["execution failed\nurl: https://a.example -> https://b.example"],
                    recommendation=None,
                    guidance=None,
                )

            gen_user = gen_requests[0]["messages"][-1]["content"]
            assert (
                gen_user.index("PLAYWRIGHT SKILL:") < gen_user.index("USER INSTRUCTIONS:") < gen_user.index("HISTORY:")
            )


class TestNewInputsParity:
    """Logic tests: both providers render identical user content for the new inputs."""

    PAGE_URL = "https://www.google.com/sorry?continuation=token"
    ATTEMPT_RECORDS: ClassVar[list[str]] = [
        (
            "original cached code\n"
            "url: https://a.example -> https://a.example\n"
            "code:\ndef step(page) -> None:\n    ...\n"
            "error:\nAssertionError: Locator expected to be visible"
        ),
        (
            "execution failed\n"
            "url: https://a.example -> https://b.example\n"
            "code:\ndef step(page) -> None:\n    ...\n"
            "error:\nRuntimeError: click timed out"
        ),
    ]
    VERDICT_ANSWER = (
        '[{"instruction": "Prefer id attributes", "priority": "high", "explanation": "locates by text",'
        ' "dimension": "instruction"}]'
    )

    def test_providers_render_identical_user_content_for_the_new_inputs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        generation_texts = []
        compliance_texts = []

        for provider, make_client in (
            (OpenAIProvider(PrettyConfig(model="gpt-5")), _openai_client),
            (AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5")), _anthropic_client),
        ):
            gen_client, gen_requests = make_client(GENERATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=gen_client):
                provider.generate_step_code(
                    prompt="sys",
                    user_instructions="be terse",
                    instruction="s",
                    step_type="assertion",
                    previous_steps=[ScenarioStep(sentence="step one", instruction="step one")],
                    group_prompt=None,
                    inputs={},
                    declarations=[],
                    dynamics=[],
                    snapshot="snap",
                    structure="",
                    page_url=self.PAGE_URL,
                    screenshot=None,
                    skill="expect(locator).to_be_visible()",
                    attempt_history=self.ATTEMPT_RECORDS,
                    recommendation="use a role locator",
                    guidance="dismiss the modal first",
                )

            generation_texts.append(gen_requests[0]["messages"][-1]["content"])

            gate_client, gate_requests = make_client(self.VERDICT_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=gate_client):
                provider.check_instruction_compliance(
                    prompt="gate",
                    user_instructions="be terse",
                    instruction="s",
                    step_type="assertion",
                    inputs={},
                    declarations=[],
                    dynamics=[],
                    code="def step(page) -> None:\n    ...\n",
                    attempt_history=self.ATTEMPT_RECORDS,
                    structure="",
                )

            compliance_texts.append(gate_requests[0]["messages"][-1]["content"])

        # parity: one shared builder — identical inputs render identical user text, field for field
        assert generation_texts[0] == generation_texts[1]
        assert compliance_texts[0] == compliance_texts[1]

        for text in generation_texts:
            assert "STEP TYPE: assertion\nSTEP:\ns" in text
            assert f"HISTORY:\n{self.ATTEMPT_RECORDS[0]}\n{self.ATTEMPT_RECORDS[1]}" in text
            assert text.index("USER INSTRUCTIONS:") < text.index("HISTORY:") < text.index("RECOMMENDATION:")
            assert "RECOMMENDATION:\nuse a role locator" in text
            assert "USER GUIDANCE:\ndismiss the modal first" in text
            assert f"PAGE URL: {self.PAGE_URL}" in text
            assert text.index("PAGE SNAPSHOT:\nsnap") < text.index(f"PAGE URL: {self.PAGE_URL}")
            assert text.index(f"PAGE URL: {self.PAGE_URL}") < text.index("PLAYWRIGHT SKILL:")

        for text in compliance_texts:
            assert "STEP TYPE: assertion\nSTEP:\ns" in text
            assert f"ATTEMPT HISTORY:\n{self.ATTEMPT_RECORDS[0]}\n{self.ATTEMPT_RECORDS[1]}" in text
            assert (
                text.index("INSTRUCTIONS:")
                < text.index("STEP TYPE:")
                < text.index("ATTEMPT HISTORY:")
                < text.index("CODE:")
            )


class TestPreparedInputsParity:
    """Logic tests: the INPUTS and RESULTS blocks ride the provider requests in the fixed order."""

    def test_provider_renders_inputs_and_results_blocks_in_fixed_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        texts = []

        for provider, make_client in (
            (OpenAIProvider(PrettyConfig(model="gpt-5")), _openai_client),
            (AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5")), _anthropic_client),
        ):
            client, requests = make_client(GENERATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=client):
                provider.generate_step_code(
                    prompt="p",
                    user_instructions="",
                    instruction="Read novel into ",
                    step_type="action",
                    previous_steps=[],
                    group_prompt=None,
                    inputs={"expected": "Details"},
                    declarations=["name"],
                    dynamics=[],
                    snapshot="snap",
                    structure="",
                    page_url="https://x",
                    screenshot=None,
                    skill="cs",
                    attempt_history=[],
                    recommendation=None,
                    guidance=None,
                )

            texts.append(requests[0]["messages"][-1]["content"])

        for text in texts:
            assert (
                text.index("STEP TYPE: action")
                < text.index("STEP:\nRead novel into ")
                < text.index("INPUTS:\nexpected = Details")
                < text.index("RESULTS:")
                < text.index("PAGE SNAPSHOT:")
                < text.index("PAGE URL: https://x")
                < text.index("PLAYWRIGHT SKILL:")
            )  # the defect D1 lock — the prepared blocks directly after the STEP line

        assert texts[0] == texts[1]  # parity: the shared builder renders both providers identical


class TestDynamicsRequestHygiene:
    """Logic tests: the DYNAMICS block rides the requests, resolved values never."""

    def test_generation_request_carries_dynamics_and_static_inputs_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")

        provider = OpenAIProvider(PrettyConfig(model="gpt-5"))
        client, requests = _openai_client(GENERATION_ANSWER)

        with mock.patch.object(provider, "_get_client", return_value=client):
            provider.generate_step_code(
                prompt="p",
                user_instructions="",
                instruction="enter <dynamic:vars.otp> for mode fast",
                step_type="action",
                previous_steps=[],
                group_prompt=None,
                inputs={"otp": "s3cret", "mode": "fast"},
                declarations=[],
                dynamics=[DynamicBinding(name="otp", source="vars")],
                snapshot="snap",
                structure="",
                page_url=None,
                screenshot=None,
                skill="cs",
                attempt_history=[],
                recommendation=None,
                guidance=None,
            )

        text = requests[0]["messages"][-1]["content"]
        assert "INPUTS:\nmode = fast" in text  # the static binding alone renders
        assert "s3cret" not in text  # the resolved value never reaches the request
        assert '- vars.otp — a call input resolved fresh at every execution; read it as DYNAMICS["vars.otp"]' in text
        assert text.index("STEP:\n") < text.index("INPUTS:") < text.index("DYNAMICS:")  # the fixed order

    def test_all_dynamic_inputs_omit_the_inputs_block(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")

        provider = OpenAIProvider(PrettyConfig(model="gpt-5"))
        client, requests = _openai_client(GENERATION_ANSWER)

        with mock.patch.object(provider, "_get_client", return_value=client):
            provider.generate_step_code(
                prompt="p",
                user_instructions="",
                instruction="enter <dynamic:vars.otp>",
                step_type="action",
                previous_steps=[],
                group_prompt=None,
                inputs={"otp": "s3cret"},
                declarations=[],
                dynamics=[DynamicBinding(name="otp", source="vars")],
                snapshot="snap",
                structure="",
                page_url=None,
                screenshot=None,
                skill="cs",
                attempt_history=[],
                recommendation=None,
                guidance=None,
            )

        text = requests[0]["messages"][-1]["content"]
        assert "INPUTS:" not in text  # empty or all-dynamic — no block at all
        assert "DYNAMICS:" in text
        assert "s3cret" not in text

    def test_provider_dynamics_block_parity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        texts = []

        for provider, make_client in (
            (OpenAIProvider(PrettyConfig(model="gpt-5")), _openai_client),
            (AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5")), _anthropic_client),
        ):
            client, requests = make_client(GENERATION_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=client):
                provider.generate_step_code(
                    prompt="p",
                    user_instructions="",
                    instruction="open <dynamic:item> paying <dynamic:vars.otp>",
                    step_type="action",
                    previous_steps=[],
                    group_prompt=None,
                    inputs={"otp": "s3cret", "mode": "fast"},
                    declarations=["name"],
                    dynamics=[
                        DynamicBinding(name="otp", source="vars", shape="callback"),
                        DynamicBinding(name="item", source="memory", shape="str"),
                    ],
                    snapshot="snap",
                    structure="",
                    page_url=None,
                    screenshot=None,
                    skill="cs",
                    attempt_history=[],
                    recommendation=None,
                    guidance=None,
                )

            texts.append(requests[0]["messages"][-1]["content"])

        # parity: one shared builder — identical inputs render identical user text, field for field
        assert texts[0] == texts[1]

        for text in texts:
            assert text.index("RESULTS:") < text.index("DYNAMICS:") < text.index("PREVIOUS STEPS:")
            assert (
                "- vars.otp — a call input resolved fresh at every execution (callback); "
                'read it as DYNAMICS["vars.otp"]'
            ) in text  # the shape rides the line identically in both providers
            assert '- item — a memory capture (str); read it as DYNAMICS["item"]' in text
            assert "s3cret" not in text


DIAGNOSIS_ANSWER = (
    '{"category": "recoverable", "root_cause": "the fill step used a stale locator", '
    '"earliest_step": "fill the email field", "recommendation": "regenerate the row from the fill step"}'
)
GARBAGE_DIAGNOSIS_ANSWER = "the app is broken"


class TestGroupDiagnosisParity:
    """Logic tests: the diagnosis operation routes identically in both providers."""

    GROUP_STEPS: ClassVar[list[str]] = [
        "accept the cookie banner\noutcome: passed\nurl: https://a.example -> https://a.example",
        "the status shows order confirmed\noutcome: failed\nurl: https://a.example -> https://b.example",
    ]
    ATTEMPT_HISTORY: ClassVar[list[str]] = [
        "execution failed\nurl: https://a.example -> https://b.example\ncode:\n...\nerror:\nboom"
    ]

    def test_diagnosis_routes_through_the_classification_model_in_both_providers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        diagnosis_texts = []

        for provider, make_client in (
            (OpenAIProvider(PrettyConfig(model="gpt-5", classification_model="the-classifier")), _openai_client),
            (
                AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5", classification_model="the-classifier")),
                _anthropic_client,
            ),
        ):
            client, requests = make_client(DIAGNOSIS_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=client):
                verdict = provider.classify_group_failure(
                    prompt="diagnosis system prompt",
                    user_instructions="be terse",
                    group_prompt="the checkout flow",
                    group_steps=self.GROUP_STEPS,
                    previous_steps=[ScenarioStep(sentence="open the shop", instruction="open the shop")],
                    step_text="the status shows order confirmed",
                    attempt_history=self.ATTEMPT_HISTORY,
                    snapshot="- snap",
                    screenshot=None,
                )

            assert len(requests) == 1  # one request per diagnosis
            assert requests[0]["model"] == "the-classifier"  # effective classification model, both providers
            assert verdict.category == "recoverable"
            assert verdict.degraded is False
            assert verdict.earliest_step == "fill the email field"
            diagnosis_texts.append(requests[0]["messages"][-1]["content"])

        # parity: one shared builder — identical inputs render identical user text, field for field
        assert diagnosis_texts[0] == diagnosis_texts[1]

        for text in diagnosis_texts:
            assert (
                text.index("GROUP PROMPT:\nthe checkout flow")
                < text.index("PREVIOUS STEPS:\n- open the shop")
                < text.index("GROUP STEPS:\n")
                < text.index("STEP:\nthe status shows order confirmed")
                < text.index("HISTORY:\n")
                < text.index("PAGE SNAPSHOT:\n- snap")
                < text.index("USER INSTRUCTIONS:\nbe terse")
            )  # the fixed diagnosis order, previous steps before group steps, instructions last

    def test_garbage_diagnosis_answer_degrades_inside_the_provider(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

        for provider, make_client in (
            (OpenAIProvider(PrettyConfig(model="gpt-5")), _openai_client),
            (AnthropicProvider(PrettyConfig(model="claude-sonnet-4-5")), _anthropic_client),
        ):
            client, requests = make_client(GARBAGE_DIAGNOSIS_ANSWER)

            with mock.patch.object(provider, "_get_client", return_value=client):
                verdict = provider.classify_group_failure(  # never raises across the port
                    prompt="diagnosis system prompt",
                    user_instructions="",
                    group_prompt="the checkout flow",
                    group_steps=self.GROUP_STEPS,
                    previous_steps=[],
                    step_text="the status shows order confirmed",
                    attempt_history=[],
                    snapshot="- snap",
                    screenshot=None,
                )

            assert verdict.category == "incurable"
            assert verdict.degraded is True
            assert verdict.root_cause == GARBAGE_DIAGNOSIS_ANSWER  # the raw answer rides the verdict
            assert len(requests) == 1  # one request per diagnosis — the degradation adds no retry
