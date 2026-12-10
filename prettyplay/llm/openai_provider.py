"""The openai SDK implementation of the LLMProvider port."""

import os

from openai import OpenAI

from ..config import PrettyConfig
from ..engine.renderer import DynamicBinding
from ..failures import LLMUnavailableError
from ._request import (
    build_classification_fields,
    build_compliance_fields,
    build_fields_text,
    build_group_diagnosis_fields,
    classify_openai_failure,
    extract_code_block,
    openai_user_content,
    parse_classification_line,
    require_completion_text,
    send_with_retries,
    unparsable_classification,
)
from .models import (
    ComplianceFinding,
    FailureClassification,
    GroupFailureClassification,
    ScenarioStep,
    parse_compliance_verdict,
    parse_group_failure_classification,
)
from .provider import LLMProvider


def _first_choice_text(response: object) -> str | None:
    """Extract the message text of the first choice of an openai response.

    Args:
        response: the SDK response of a ``chat.completions.create`` call.

    Returns:
        The text of the first choice message, or ``None`` when the response
        carries no choice at all (empty or missing ``choices``/``message``).
    """
    choices = getattr(response, "choices", None) or []
    message = getattr(choices[0], "message", None) if choices else None

    return getattr(message, "content", None)


class OpenAIProvider(LLMProvider):
    """The LLMProvider implementation served by the openai SDK — full parity with :class:`AnthropicProvider`."""

    def __init__(self, config: PrettyConfig) -> None:
        """Keep the config; the SDK client stays unconstructed until the first request.

        Args:
            config: project settings; the effective models and the optional
                base_url endpoint override come from it. The API key is
                read from the environment only and never logged.
        """
        self._config = config
        self._client: OpenAI | None = None

    def _get_client(self) -> OpenAI:
        """Construct the SDK client on the first request.

        Returns:
            The lazily constructed openai SDK client.

        Raises:
            LLMUnavailableError: the OPENAI_API_KEY environment variable is
                missing or empty — all LLM operations are blocked.
        """
        if self._client is None:
            api_key = os.environ.get("OPENAI_API_KEY")

            if not api_key:
                raise LLMUnavailableError("llm unavailable: openai: OPENAI_API_KEY is not set")

            self._client = OpenAI(api_key=api_key, base_url=self._config.base_url or None, max_retries=0)
        return self._client

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        inputs: dict[str, object],
        declarations: list[str],
        dynamics: list[DynamicBinding],
        snapshot: str,
        structure: str,
        page_url: str | None,
        screenshot: bytes | None,
        skill: str,
        attempt_history: list[str],
        recommendation: str | None,
        guidance: str | None,
    ) -> str:
        """Generate step code of the fixed form working through the standard Playwright sync API.

        Args:
            prompt: the system prompt text supplied by the calling engine;
                applied verbatim as the system message.
            user_instructions: the project's code style instructions from the
                generation_prompt setting; empty — the request carries no
                instructions block, non-empty — rendered verbatim as a
                separate USER INSTRUCTIONS block of the user content,
                identically to the anthropic implementation.
            instruction: the prepared instruction of the step — the rendered
                plain-text sentence with actual values embedded; rendered as
                the STEP block; the raw template sentence never reaches the
                request.
            step_type: the type of the step; rendered as a STEP TYPE line
                immediately before the STEP line, identically to the
                anthropic implementation; takes no part in step addressing.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — each the prepared
                instruction recorded at the step's execution plus its
                permanent group membership; rendered as the PREVIOUS STEPS
                block with the group entries marked, identically to the
                anthropic implementation.
            group_prompt: the group prompt of the current step's group;
                None — an ordinary step, no GROUP PROMPT block; non-empty —
                rendered verbatim as a separate GROUP PROMPT block
                immediately before the PREVIOUS STEPS block, identically to
                the anthropic implementation; takes no part in step
                addressing.
            inputs: the call-local input bindings of the step; non-empty —
                rendered as the INPUTS block immediately after the STEP
                line, one ``name = value`` line per binding, identically to
                the anthropic implementation; a dynamic call input renders in the
                DYNAMICS block alone, never here; empty — no block.
            declarations: the declared result names of the step; non-empty —
                rendered as the RESULTS block immediately after the INPUTS
                block stating the result contract — the code returns a
                dictionary of exactly the declared names to non-blank
                strings observed on the page — identically to the anthropic
                implementation; empty — no block, the
                success-without-result code form.
            dynamics: the dynamic bindings of the step, in first-reach
                order; non-empty — rendered as the DYNAMICS block
                immediately after the RESULTS block (after the INPUTS block
                when no declarations), one line per binding naming the
                source phrase, the value shape and the ``DYNAMICS["name"]`` access form,
                identically to the anthropic implementation; the INPUTS
                block carries the static bindings only — the builders never
                render a resolved value; empty — no block, the
                request byte-identical to the dynamics-free form.
            snapshot: the accessibility snapshot of the current page.
            structure: the rendered structural element registry of the
                current page — one line per interactive element with its
                runtime-verified unique selector; non-empty — rendered as
                its own PAGE STRUCTURE block immediately after the PAGE
                SNAPSHOT block of the user content, identically to the
                anthropic implementation; empty — no block, the request
                identical to the snapshot-only one.
            page_url: the current URL of the page; non-empty — rendered as
                its own PAGE URL line immediately after the PAGE STRUCTURE
                block of the user content, identically to the anthropic
                implementation; None — no line; supplied by the engine and
                steering generation paths.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.
            skill: the packaged Playwright skill — battle-tested idioms and
                failure-avoidance patterns
                supplied by the calling engine — rendered as the PLAYWRIGHT SKILL
                block after the scenario inputs of the user content,
                identically to the anthropic implementation; guidance, not
                an allowlist — everything standard stays allowed.
            attempt_history: the rendered per-step attempt records — every
                record a complete multi-line verbatim record composed by the
                calling engine, the original cached code anchored as record 0
                when it exists, the last record the code being fixed;
                non-empty — rendered as a separate HISTORY block after the
                USER INSTRUCTIONS block, every record verbatim, no
                collapsing, no size limits; empty — no block; the list takes
                the place of the former existing_code, error and
                guidance_history inputs; rendered identically to the
                anthropic implementation.
            recommendation: the diagnosis of the classification that preceded
                the regeneration; non-empty — rendered as a separate
                RECOMMENDATION block after the HISTORY block, None — no
                block.
            guidance: the engineer guidance message of the interactive
                steering; non-empty — rendered as a separate USER GUIDANCE
                block, None — no block.

        Returns:
            The generated step code of the fixed form, working through the
            standard Playwright sync API — imports from playwright.sync_api
            and the Python standard library only, global at the top level of
            the code block.

        Raises:
            LLMUnavailableError: the SDK client is unavailable or the
                service request failed.
        """
        text = build_fields_text(
            user_instructions=user_instructions,
            instruction=instruction,
            step_type=step_type,
            previous_steps=previous_steps,
            group_prompt=group_prompt,
            inputs=inputs,
            declarations=declarations,
            dynamics=dynamics,
            snapshot=snapshot,
            structure=structure,
            page_url=page_url,
            skill=skill,
            attempt_history=attempt_history,
            recommendation=recommendation,
            guidance=guidance,
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": openai_user_content(text, screenshot)},
        ]

        client = self._get_client()
        request = {
            "model": self._config.effective_generation_model,
            "messages": messages,
        }

        answer = send_with_retries(
            "openai",
            "generation",
            self._config.llm_request_attempts,
            classify_openai_failure,
            lambda: require_completion_text(_first_choice_text(client.chat.completions.create(**request)), "openai"),
        )

        return extract_code_block(answer)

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
        """Classify a failed cached step — the former classify_failure, renamed nominally.

        Args:
            prompt: the system prompt text supplied by the calling engine;
                applied verbatim as the system message.
            user_instructions: the project's classification guidance from the
                classification_prompt setting; empty — the request carries no
                instructions block, non-empty — rendered verbatim as a
                separate USER INSTRUCTIONS block placed last of the user
                content, identically to the anthropic implementation.
            step_text: the sentence of the failed step — the prepared
                instruction, never the raw template sentence; a non-template
                step passes its sentence unchanged.
            code: the existing step code that failed.
            error: the human-readable description of the failure.
            snapshot: the accessibility snapshot of the current page.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.

        Returns:
            The classification verdict; an unparsable or unknown answer maps
            protectively to the incurable category.

        Raises:
            LLMUnavailableError: the SDK client is unavailable or the
                service request failed.
        """
        text = build_classification_fields(user_instructions, step_text, code, error, snapshot)
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": openai_user_content(text, screenshot)},
        ]

        client = self._get_client()
        request = {
            "model": self._config.effective_classification_model,
            "messages": messages,
        }

        answer = send_with_retries(
            "openai",
            "classification",
            self._config.llm_request_attempts,
            classify_openai_failure,
            lambda: require_completion_text(_first_choice_text(client.chat.completions.create(**request)), "openai"),
        )

        parsed = parse_classification_line(answer)

        if parsed is None:
            return FailureClassification(**unparsable_classification())

        category, explanation, recommendation = parsed
        return FailureClassification(category=category, explanation=explanation, recommendation=recommendation)

    def classify_group_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        group_prompt: str,
        group_steps: list[str],
        previous_steps: list[ScenarioStep],
        step_text: str,
        attempt_history: list[str],
        snapshot: str,
        screenshot: bytes | None,
    ) -> GroupFailureClassification:
        """Diagnose a failed group step with the whole interaction in view.

        Args:
            prompt: the group diagnosis system prompt supplied by the calling
                engine; applied verbatim as the system message.
            user_instructions: the project's classification guidance from
                the classification_prompt setting; empty — the request
                carries no instructions block, non-empty — rendered verbatim
                as a separate USER INSTRUCTIONS block placed last of the
                user content, identically to the anthropic implementation.
            group_prompt: the group prompt of the diagnosed group, verbatim.
            group_steps: the composed verbatim traces of the group's steps
                in execution order — each the prepared instruction, the
                outcome and the URL before -> after transition, supplied by
                the calling engine.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — each the prepared
                instruction recorded at the step's execution plus its
                permanent group membership; rendered as the PREVIOUS STEPS
                block immediately before the GROUP STEPS block with the
                group entries marked, identically to the anthropic
                implementation; empty — no block.
            step_text: the prepared instruction of the failed step — never
                the raw template sentence; a non-template step passes its
                sentence unchanged.
            attempt_history: the rendered verbatim records of the failed
                step's attempt history; non-empty — rendered as a separate
                HISTORY block, every record verbatim, no collapsing, no size
                limits; empty — no block.
            snapshot: the accessibility snapshot of the current page.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.

        Returns:
            The diagnosis verdict; a degraded answer carries the
            conservative incurable with the raw answer in root_cause — the
            block order GROUP PROMPT, optional PREVIOUS STEPS, GROUP STEPS,
            STEP, HISTORY, PAGE SNAPSHOT; an unusable answer degrades inside
            the provider, never raising across the port.

        Raises:
            LLMUnavailableError: the SDK client is unavailable or the
                service request failed.
        """
        text = build_group_diagnosis_fields(
            user_instructions=user_instructions,
            group_prompt=group_prompt,
            group_steps=group_steps,
            previous_steps=previous_steps,
            step_text=step_text,
            attempt_history=attempt_history,
            snapshot=snapshot,
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": openai_user_content(text, screenshot)},
        ]

        client = self._get_client()
        request = {
            "model": self._config.effective_classification_model,
            "messages": messages,
        }

        answer = send_with_retries(
            "openai",
            "group diagnosis",
            self._config.llm_request_attempts,
            classify_openai_failure,
            lambda: require_completion_text(_first_choice_text(client.chat.completions.create(**request)), "openai"),
        )

        return parse_group_failure_classification(answer)

    def check_instruction_compliance(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        inputs: dict[str, object],
        declarations: list[str],
        dynamics: list[DynamicBinding],
        code: str,
        attempt_history: list[str],
        structure: str,
    ) -> list[ComplianceFinding]:
        """Check the successfully executed candidate code in two dimensions.

        Args:
            prompt: the gate system prompt text supplied by the calling
                engine; applied verbatim as the system message.
            user_instructions: the project's generation instructions from
                the generation_prompt setting; empty — the request carries
                no instructions block, the verdict then judges the
                structural priority and adequacy dimensions alone.
            instruction: the prepared plain-text instruction of the generated
                step — rendered as the STEP block; the raw template sentence
                never reaches the request.
            step_type: the type of the step; rendered as a STEP TYPE line
                immediately before the STEP line, identically to the
                anthropic implementation.
            inputs: the call-local input bindings of the step; non-empty —
                rendered as the INPUTS block immediately after the STEP
                block, one ``name = value`` line per binding, identically to
                the anthropic implementation; a dynamic call input renders in the
                DYNAMICS block alone, never here; empty — no block.
            declarations: the reached capture names of the step; non-empty —
                rendered as the RESULTS block immediately after the INPUTS
                block stating the exact-key, observed non-blank string
                return contract, identically to the anthropic
                implementation; empty — no block, the
                success-without-result form.
            dynamics: the dynamic bindings of the step, in first-reach
                order; non-empty — rendered as the DYNAMICS block
                immediately after the RESULTS block (after the INPUTS block
                when no declarations) and before the ATTEMPT HISTORY block,
                one line per binding naming the source phrase and the
                ``DYNAMICS["name"]`` access form, identically to the
                anthropic implementation; the INPUTS block carries the
                static bindings only — the builders never render a resolved
                value; empty — no block, the request byte-identical to
                the dynamics-free form.
            code: the successfully executed candidate code.
            attempt_history: the rendered per-step attempt records — the
                ground truth of what was already tried; non-empty — rendered
                as a separate ATTEMPT HISTORY block, every record verbatim,
                no collapsing, no size limits; empty — no block; rendered
                identically to the anthropic implementation.
            structure: the rendered structural element registry the
                generation request carried — the runtime-verified selectors
                the gate checks the candidate's locators against;
                non-empty — rendered as its own PAGE STRUCTURE block
                immediately before the CODE section; empty — no block.

        Returns:
            The parsed findings; an empty list means compliant — the block
            order INSTRUCTIONS (when configured), STEP, the optional INPUTS,
            RESULTS and DYNAMICS sections, ATTEMPT HISTORY, the optional
            PAGE STRUCTURE and CODE sections; no fence unwrapping: a
            malformed verdict raises, never a silent pass.

        Raises:
            LLMUnavailableError: the SDK client is unavailable or the
                service request failed.
        """
        text = build_compliance_fields(
            user_instructions, instruction, step_type, inputs, declarations, dynamics, attempt_history, structure, code
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ]

        client = self._get_client()
        request = {
            "model": self._config.effective_classification_model,
            "messages": messages,
        }

        answer = send_with_retries(
            "openai",
            "compliance verdict",
            self._config.llm_request_attempts,
            classify_openai_failure,
            lambda: require_completion_text(_first_choice_text(client.chat.completions.create(**request)), "openai"),
        )

        return parse_compliance_verdict(answer)
