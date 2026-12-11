"""Tests for the two-dimension compliance gate of the prettyplay.engine cell."""

import inspect
import logging
import re
import textwrap
from pathlib import Path

import pytest
from prettyplay.config import PrettyConfig
from prettyplay.engine.attempts import OUTCOME_FAILED_CHECK, OUTCOME_ORIGINAL, StepAttempt
from prettyplay.engine.compliance import COMPLIANCE_PROMPT, check_step_compliance
from prettyplay.engine.renderer import DynamicBinding, PreparedStep
from prettyplay.failures import ComplianceVerdictError, LLMUnavailableError
from prettyplay.llm import ComplianceFinding
from prettyplay.llm._request import build_compliance_fields

ENGINE_CODEMANIFEST = Path(__file__).resolve().parents[2] / "prettyplay" / "engine" / "CODEMANIFEST"

GATE_CONFIG = PrettyConfig(generation_prompt="Prefer id attributes")

STEP_CODE = "def step(page) -> None:\n    page.goto('https://example.com')\n"


def prepared_step(
    instruction: str = "open the page",
    inputs: dict[str, str] | None = None,
    declarations: list[str] | None = None,
    dynamics: list[DynamicBinding] | None = None,
) -> PreparedStep:
    """Build the render product the gate receives from the calling loops."""
    return PreparedStep(
        instruction=instruction,
        inputs=inputs or {},
        declarations=declarations or [],
        dynamics=dynamics or [],
    )


class ComplianceStubProvider:
    """Stub LLM provider boundary for the gate routine: recorded verdicts, scripted answers."""

    def __init__(self, verdicts: list[list[ComplianceFinding] | Exception] | None = None) -> None:
        self.compliance_calls: list[dict[str, object]] = []
        self._verdicts = list(verdicts) if verdicts is not None else None

    def check_instruction_compliance(self, **kwargs: object) -> list[ComplianceFinding]:
        self.compliance_calls.append(dict(kwargs))
        outcome = self._verdicts.pop(0) if self._verdicts else []
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class ComposingStubProvider:
    """Stub LLM port composing the verdict request through the shared builder, like both real ports."""

    def __init__(self) -> None:
        self.compliance_calls: list[dict[str, object]] = []
        self.request_texts: list[str] = []

    def check_instruction_compliance(self, **kwargs: object) -> list[ComplianceFinding]:
        self.compliance_calls.append(dict(kwargs))
        self.request_texts.append(
            build_compliance_fields(
                kwargs["user_instructions"],
                kwargs["instruction"],
                kwargs["step_type"],
                kwargs["inputs"],
                kwargs["declarations"],
                kwargs["dynamics"],
                kwargs["attempt_history"],
                kwargs["structure"],
                kwargs["code"],
            )
        )
        return []


class TestComplianceGateContract:
    """Contract tests: facade import, prompt constant, routine signature."""

    def test_check_step_compliance_is_importable_from_facade(self) -> None:
        from prettyplay.engine import check_step_compliance as facade_routine  # noqa: PLC0415 — facade check

        assert facade_routine is check_step_compliance

    def test_check_step_compliance_signature(self) -> None:
        parameters = list(inspect.signature(check_step_compliance).parameters.values())

        assert [parameter.name for parameter in parameters] == [
            "config",
            "provider",
            "prepared",
            "step_type",
            "code",
            "attempt_history",
            "structure",
        ]

    def test_check_step_compliance_threads_the_render_product(self) -> None:
        provider = ComplianceStubProvider()
        prepared = prepared_step("Read novel into ", inputs={"expected": "Details"}, declarations=["name"])

        findings = check_step_compliance(GATE_CONFIG, provider, prepared, "action", STEP_CODE, [])

        assert findings == []
        assert len(provider.compliance_calls) == 1  # keyword-callable with the render product
        call = provider.compliance_calls[0]
        assert call["instruction"] == "Read novel into "
        assert call["inputs"] == {"expected": "Details"}
        assert call["declarations"] == ["name"]
        assert "step_text" not in call  # the raw text channel is gone — the render product replaced it

    def test_check_step_compliance_passes_dynamics_to_the_port(self) -> None:
        provider = ComplianceStubProvider()
        dynamics = [DynamicBinding(name="otp", source="vars"), DynamicBinding(name="item", source="memory")]
        prepared = prepared_step("enter <dynamic:vars.otp>", inputs={"otp": "s3cret"}, dynamics=dynamics)

        findings = check_step_compliance(GATE_CONFIG, provider, prepared, "action", STEP_CODE, [])

        assert findings == []
        call = provider.compliance_calls[0]
        assert call["dynamics"] == dynamics  # the render product's bindings ride the verdict request
        assert call["dynamics"] == prepared.dynamics


class TestComplianceGateResilience:
    """Logic tests: a verdict-quality flake never kills a green candidate."""

    def test_an_unparsable_verdict_is_re_asked_once(self) -> None:
        findings = [
            ComplianceFinding(
                instruction="Prefer id attributes",
                priority="high",
                explanation="locates by text",
                dimension="instruction",
            )
        ]
        provider = ComplianceStubProvider(
            [ComplianceVerdictError("compliance verdict unparsable — received fragment: nope"), findings]
        )

        result = check_step_compliance(GATE_CONFIG, provider, prepared_step(), "action", STEP_CODE, [])

        assert result == findings  # the fresh sample parsed — the finding blocks as it would
        assert len(provider.compliance_calls) == 2  # the initial ask plus the one bounded re-ask

    def test_a_persistently_unparsable_verdict_degrades_to_the_unchecked_pass(self, caplog) -> None:
        outage = ComplianceVerdictError("compliance verdict unparsable — received fragment: nope")
        provider = ComplianceStubProvider([outage, outage])

        with caplog.at_level(logging.WARNING, logger="prettyplay"):
            result = check_step_compliance(GATE_CONFIG, provider, prepared_step(), "action", STEP_CODE, [])

        assert result == []  # compliant — the degraded unchecked pass
        assert len(provider.compliance_calls) == 2
        degraded = [
            record
            for record in caplog.records
            if record.getMessage()
            == "compliance verdict unparsable after a retry — the green candidate passes unchecked"
        ]
        assert len(degraded) == 1  # loud, never silent

    def test_a_provider_outage_still_propagates(self) -> None:
        provider = ComplianceStubProvider([LLMUnavailableError("llm unavailable: openai request failed")])

        with pytest.raises(LLMUnavailableError):
            check_step_compliance(GATE_CONFIG, provider, prepared_step(), "action", STEP_CODE, [])

        assert len(provider.compliance_calls) == 1  # an outage is never re-asked at the gate level

    def test_compliance_prompt_is_a_frozen_constant(self) -> None:
        assert COMPLIANCE_PROMPT.startswith("You verify generated step code on two dimensions")
        assert "- STEP TYPE: action or assertion" in COMPLIANCE_PROMPT
        assert "- STEP: the prepared instruction of the step" in COMPLIANCE_PROMPT
        assert "- INPUTS: the call input bindings" in COMPLIANCE_PROMPT
        assert "- RESULTS: the declared result names" in COMPLIANCE_PROMPT
        assert "- ATTEMPT HISTORY: the verbatim record of every attempt of this step so far" in COMPLIANCE_PROMPT
        assert '"dimension": "instruction|adequacy"' in COMPLIANCE_PROMPT
        assert "Output only the JSON list, no other text" in COMPLIANCE_PROMPT

    def test_compliance_prompt_carries_the_instruction_high_calibration(self) -> None:
        assert "for instruction: a material violation evident" in COMPLIANCE_PROMPT
        assert "plainly skipped or contradicted" in COMPLIANCE_PROMPT
        assert "without any fallback attempt" in COMPLIANCE_PROMPT

    def test_compliance_prompt_carries_the_overreach_calibration(self) -> None:
        assert "does not match what the step says" in COMPLIANCE_PROMPT  # adequacy — both directions
        assert "material behavior the step never asked for" in COMPLIANCE_PROMPT
        assert "changes page state (a navigation, a click, a fill)" in COMPLIANCE_PROMPT
        assert "only confirms the action's own completion" in COMPLIANCE_PROMPT
        assert "the step sentence never names" in COMPLIANCE_PROMPT
        assert "falling short of the step and exceeding" in COMPLIANCE_PROMPT

    def test_compliance_prompt_carries_the_results_return_contract_rule(self) -> None:
        assert "Treat RESULTS as the exact-key return contract" in COMPLIANCE_PROMPT
        assert "the declared names to non-blank strings observed on the page" in COMPLIANCE_PROMPT
        assert "code that cannot produce it" in COMPLIANCE_PROMPT

    def test_compliance_prompt_treats_embedded_step_values_as_correct(self) -> None:
        """The values of the STEP sentence embedded in the code are correct — never a finding."""
        assert "The code uses the values of the STEP sentence exactly as the step states them" in COMPLIANCE_PROMPT
        assert "embedding" in COMPLIANCE_PROMPT
        assert "them in the code is correct, never a finding" in COMPLIANCE_PROMPT
        assert "step_inputs" not in COMPLIANCE_PROMPT  # the gate is not aware of any execution context

    def test_compliance_prompt_blocks_dead_weight(self) -> None:
        """A binding the code assigns and never reads is a blocking adequacy finding."""
        flat = " ".join(COMPLIANCE_PROMPT.split())  # wrap-agnostic — the constant hard-wraps its lines
        assert "dead weight — a binding the code assigns and never reads serves no part of the step" in flat
        # the clause sits inside the high calibration — dead weight blocks the candidate
        dead_weight = COMPLIANCE_PROMPT.index("dead weight")
        only_high = COMPLIANCE_PROMPT.index("only high blocks the candidate")
        assert dead_weight < only_high
        # the adequacy dimension names it in the same class as extra actions and checks
        assert "so is dead weight: a binding the code assigns and never reads" in flat


class TestCheckStepComplianceLogic:
    """Logic tests: the off switch, the empty-instructions guard, the request shape."""

    def test_check_step_compliance_returns_empty_with_zero_calls_when_off(self) -> None:
        provider = ComplianceStubProvider()
        config = PrettyConfig(generation_approve=False, generation_prompt="Prefer id attributes")

        findings = check_step_compliance(config, provider, prepared_step(), "action", STEP_CODE, [])

        assert findings == []
        assert provider.compliance_calls == []  # the off switch makes zero provider calls

    def test_check_step_compliance_returns_empty_when_instructions_empty(self) -> None:
        provider = ComplianceStubProvider()
        config = PrettyConfig(generation_approve=True, generation_prompt="")

        findings = check_step_compliance(config, provider, prepared_step(), "action", STEP_CODE, [])

        assert findings == []
        assert provider.compliance_calls == []  # empty instructions and no registry — nothing to check against

    def test_check_step_compliance_runs_on_the_registry_alone(self) -> None:
        provider = ComplianceStubProvider()
        config = PrettyConfig(generation_approve=True, generation_prompt="")
        registry = '- button "Sign in" -> #login-submit (testid)'

        findings = check_step_compliance(config, provider, prepared_step(), "action", STEP_CODE, [], registry)

        assert findings == []
        assert len(provider.compliance_calls) == 1  # the captured registry alone keeps the gate on
        call = provider.compliance_calls[0]
        assert call["user_instructions"] == ""  # no INSTRUCTIONS block — the structural priority judges alone
        assert call["structure"] == registry  # the gate judges against the very registry the request carried

    def test_check_step_compliance_passes_practice_prompt_and_instructions(self) -> None:
        provider = ComplianceStubProvider()
        prepared = prepared_step("open the page", inputs={"expected": "Details"}, declarations=["name"])

        findings = check_step_compliance(GATE_CONFIG, provider, prepared, "action", STEP_CODE, [])

        assert findings == []
        assert len(provider.compliance_calls) == 1
        call = provider.compliance_calls[0]
        assert call["prompt"] == COMPLIANCE_PROMPT  # the practice prompt, byte-equal
        assert call["user_instructions"] == "Prefer id attributes"  # the effective generation_prompt
        assert call["instruction"] == "open the page"
        assert call["inputs"] == {"expected": "Details"}
        assert call["declarations"] == ["name"]
        assert call["code"] == STEP_CODE

    def test_check_step_compliance_passes_step_type_and_rendered_history(self) -> None:
        provider = ComplianceStubProvider()
        record0 = StepAttempt(
            code="def step(page) -> None:\n    page.click('#sign-in-old')\n",
            error="old rot — the selector no longer resolves",
            outcome=OUTCOME_ORIGINAL,
            url_before="https://a.example",
            url_after="https://b.example",
        )
        record1 = StepAttempt(
            code="def step(page) -> None:\n    page.click('#sign-in-old')\n    page.wait_for_selector('#x')\n",
            error="AssertionError: #x not visible",
            outcome=OUTCOME_FAILED_CHECK,
            url_before="https://b.example",
            url_after="https://b.example",
        )

        findings = check_step_compliance(
            GATE_CONFIG, provider, prepared_step("click the «Sign in» button"), "action", STEP_CODE, [record0, record1]
        )

        assert findings == []
        call = provider.compliance_calls[0]
        assert call["step_type"] == "action"
        assert call["attempt_history"] == [record0.render(), record1.render()]  # rendered, verbatim records
        assert call["prompt"] == COMPLIANCE_PROMPT

    def test_check_step_compliance_returns_the_providers_findings(self) -> None:
        finding = ComplianceFinding(
            instruction="Prefer id attributes",
            priority="high",
            explanation="locates by text",
            dimension="instruction",
        )
        provider = ComplianceStubProvider(verdicts=[[finding]])

        findings = check_step_compliance(GATE_CONFIG, provider, prepared_step(), "action", "code", [])

        assert findings == [finding]

    def test_compliance_request_carries_dynamics_block(self) -> None:
        """The gate request renders the DYNAMICS block after RESULTS — coherent with the generation request."""
        provider = ComposingStubProvider()
        prepared = prepared_step(
            "enter <dynamic:vars.otp>",
            inputs={"otp": "s3cret", "mode": "fast"},
            declarations=["name"],
            dynamics=[DynamicBinding(name="otp", source="vars")],
        )

        findings = check_step_compliance(GATE_CONFIG, provider, prepared, "action", STEP_CODE, [], "reg")

        assert findings == []
        assert len(provider.request_texts) == 1
        text = provider.request_texts[0]
        assert (
            text.index("INSTRUCTIONS:")
            < text.index("STEP TYPE:")
            < text.index("STEP:")
            < text.index("INPUTS:")
            < text.index("RESULTS:")
            < text.index("DYNAMICS:")
            < text.index("PAGE STRUCTURE:")
            < text.index("CODE:")
        )  # the fixed compliance request order with the dynamics block in place
        assert "mode = fast" in text  # the static binding keeps its INPUTS line
        assert "s3cret" not in text  # the resolved value never reaches the request
        assert '- vars.otp — a call input resolved fresh at every execution; read it as DYNAMICS["vars.otp"]' in text


class TestCompliancePromptMirror:
    """Mirror test: the constant is the byte-equal copy of the CODEMANIFEST practice."""

    def test_compliance_prompt_mirror_matches_the_code_manifest_practice(self) -> None:
        manifest = ENGINE_CODEMANIFEST.read_text(encoding="utf-8")
        block = re.search(r"^  compliance_prompt: \|\n((?:    .*\n|\n)+)", manifest, flags=re.MULTILINE)
        assert block is not None  # the practice block exists

        practice = textwrap.dedent(block.group(1)).strip()

        assert practice == COMPLIANCE_PROMPT  # the frozen mirror — the constant changes only together with the manifest

    def test_compliance_prompt_carries_the_dynamics_input_and_the_key_read_rule(self) -> None:
        """The dynamics rule of the mirror — the equality alone would hide a both-sides edit."""
        results_input = COMPLIANCE_PROMPT.index("- RESULTS: the declared result names")
        dynamics_input = COMPLIANCE_PROMPT.index("- DYNAMICS: the dynamic references of the step")
        assert results_input < dynamics_input  # the input line rides right after RESULTS
        assert "one line per key with its source and its code-access form" in COMPLIANCE_PROMPT
        assert (
            '- The code reads a dynamic value through DYNAMICS["key"] — the DYNAMICS block lists every\n'
            "  key with its source and access form; the value resolves at execution"
        ) in COMPLIANCE_PROMPT
        assert 'DYNAMICS["name"]' not in COMPLIANCE_PROMPT  # the rule reads through the key, never the bare name
